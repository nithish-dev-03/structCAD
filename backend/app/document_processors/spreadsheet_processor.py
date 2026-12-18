import csv
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import openpyxl
import pandas as pd

from app.document_processors.base import (
    CandidateExtraction,
    DocumentChunkPayload,
    DocumentProcessor,
    ParsedDocumentResult,
)

MEMBER_HEADERS = {"member", "member_id", "footing", "footing_id", "mark", "id", "element"}
TYPE_HEADERS = {"member_type", "type", "element_type"}

HEADER_FIELD_MAP = {
    "width": ("width", "mm"),
    "b": ("width", "mm"),
    "length": ("length", "mm"),
    "l": ("length", "mm"),
    "depth": ("thickness", "mm"),
    "thickness": ("thickness", "mm"),
    "h": ("thickness", "mm"),
    "cover": ("clear_cover", "mm"),
    "clear_cover": ("clear_cover", "mm"),
    "concrete": ("concrete_grade", None),
    "concrete_grade": ("concrete_grade", None),
    "steel_grade": ("steel_grade", None),
    "bottom_dia": ("bottom_bar_diameter", "mm"),
    "bottom_bar_diameter": ("bottom_bar_diameter", "mm"),
    "bar_dia": ("bottom_bar_diameter", "mm"),
    "diameter": ("bottom_bar_diameter", "mm"),
    "spacing": ("bottom_bar_spacing", "mm"),
    "bottom_spacing": ("bottom_bar_spacing", "mm"),
    "bottom_bar_spacing": ("bottom_bar_spacing", "mm"),
    "top_dia": ("top_bar_diameter", "mm"),
    "top_spacing": ("top_bar_spacing", "mm"),
    "bar_mark": ("bar_mark", None),
    "bar_mark_no": ("bar_mark", None),
    "bar_length": ("cut_length", "mm"),
    "cut_length": ("cut_length", "mm"),
    "shape_code": ("shape_code", None),
    "quantity": ("bar_quantity", "nos"),
    "qty": ("bar_quantity", "nos"),
    "total_no_of_bars": ("bar_quantity", "nos"),
    "no_of_bars_each": ("bars_per_member", "nos"),
    "column_width": ("column_width", "mm"),
    "column_length": ("column_length", "mm"),
}


def _normalize_header(h: object) -> str:
    text = str(h or "").strip().lower()
    text = re.sub(r"\([^)]*\)", "", text).strip()
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    return text


def _find_header_row_idx(rows: list[list[object]]) -> int:
    """Locate the table header row, supporting spreadsheets with leading title blocks."""
    best_idx = 0
    best_score = 0
    for idx, row in enumerate(rows[:25]):
        normalized = {_normalize_header(col) for col in row if col is not None and str(col).strip()}
        if not normalized:
            continue
        score = sum(
            1 for h in normalized if h in HEADER_FIELD_MAP or h in MEMBER_HEADERS or h in TYPE_HEADERS
        )
        if score > best_score:
            best_score = score
            best_idx = idx
    return best_idx if best_score >= 2 else 0


def _infer_member_type(member_id: str | None) -> str | None:
    if not member_id:
        return None
    upper = member_id.upper()
    if "FOOTING" in upper or re.match(r"^(?:CF|F)\d+\b", upper):
        return "isolated_footing"
    if "COLUMN" in upper or re.match(r"^C\d+\b", upper):
        return "column"
    if "BEAM" in upper or re.match(r"^B\d+\b", upper):
        return "beam"
    return None


def _rows_to_candidates(
    rows: list[list[object]], source_prefix: str
) -> tuple[list[CandidateExtraction], str]:
    if not rows:
        return [], ""

    header_idx = _find_header_row_idx(rows)
    headers = [_normalize_header(col) for col in rows[header_idx]]
    candidates: list[CandidateExtraction] = []
    text_lines: list[str] = [
        ", ".join(str(c or "").strip() for c in row if c is not None and str(c).strip())
        for row in rows[: header_idx + 1]
        if any(c is not None and str(c).strip() for c in row)
    ]

    member_col_idx = next((idx for idx, h in enumerate(headers) if h in MEMBER_HEADERS), None)
    type_col_idx = next((idx for idx, h in enumerate(headers) if h in TYPE_HEADERS), None)
    last_member_id: str | None = None

    for row_num, row in enumerate(rows[header_idx + 1 :], start=header_idx + 2):
        if all(cell is None or str(cell).strip() == "" for cell in row):
            continue
        cleaned_cells = [str(c or "").strip() for c in row if c is not None and str(c).strip()]
        if not cleaned_cells:
            continue
        text_lines.append(", ".join(cleaned_cells))

        # Skip repeated header rows on multi-page BBS exports
        row_norm = {_normalize_header(c) for c in row if c is not None and str(c).strip()}
        if len(row_norm & (set(HEADER_FIELD_MAP) | MEMBER_HEADERS)) >= 3:
            continue

        raw_member = (
            str(row[member_col_idx]).strip()
            if member_col_idx is not None and member_col_idx < len(row) and row[member_col_idx]
            else ""
        )
        if raw_member and not raw_member.lower().startswith(("total", "sub-total", "page", "drg", "client")):
            last_member_id = raw_member
        member_id = raw_member or last_member_id

        member_type = (
            str(row[type_col_idx]).strip()
            if type_col_idx is not None and type_col_idx < len(row) and row[type_col_idx]
            else None
        ) or _infer_member_type(member_id)

        for col_idx, header in enumerate(headers):
            if col_idx >= len(row) or header not in HEADER_FIELD_MAP:
                continue
            val = row[col_idx]
            if val is None or str(val).strip() == "":
                continue
            canonical_field, default_unit = HEADER_FIELD_MAP[header]
            candidates.append(
                CandidateExtraction(
                    member_id=member_id,
                    member_type=member_type,
                    field_name=canonical_field,
                    field_value=str(val).strip(),
                    unit=default_unit,
                    source_reference=f"{source_prefix}:row={row_num}:col={header}",
                    original_text=str(val).strip(),
                    extraction_method="deterministic_parser",
                    confidence=1.0,
                    is_inferred=False,
                )
            )
    return candidates, "\n".join(text_lines)


def _convert_xls_via_libreoffice(file_path: Path, out_dir: Path) -> Path | None:
    """Convert legacy binary .xls to .xlsx via headless LibreOffice when available."""
    soffice = shutil.which("libreoffice") or shutil.which("soffice")
    if not soffice:
        return None

    proc = subprocess.run(
        [soffice, "--headless", "--convert-to", "xlsx", "--outdir", str(out_dir), str(file_path)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        return None
    converted = out_dir / f"{file_path.stem}.xlsx"
    return converted if converted.exists() else None


class ExcelProcessor(DocumentProcessor):
    def _parse_xlsx(
        self, xlsx_path: Path, filename: str
    ) -> tuple[dict[str, int], list[str], list[DocumentChunkPayload], list[CandidateExtraction]]:
        sheets_meta: dict[str, int] = {}
        all_text: list[str] = []
        chunks: list[DocumentChunkPayload] = []
        candidates: list[CandidateExtraction] = []

        wb = openpyxl.load_workbook(xlsx_path, data_only=True, read_only=True)
        try:
            for sheet_name in wb.sheetnames:
                ws = wb[sheet_name]
                rows = [list(r) for r in ws.iter_rows(values_only=True)]
                sheets_meta[sheet_name] = len(rows)
                sheet_cands, sheet_text = _rows_to_candidates(rows, f"{filename}!{sheet_name}")
                candidates.extend(sheet_cands)
                if sheet_text:
                    all_text.append(f"[Sheet: {sheet_name}]\n{sheet_text}")
                    chunks.append(
                        DocumentChunkPayload(
                            source_reference=f"{filename}!sheet={sheet_name}",
                            content=sheet_text,
                        )
                    )
        finally:
            wb.close()
        return sheets_meta, all_text, chunks, candidates

    def process(self, file_path: Path, filename: str) -> ParsedDocumentResult:
        ext = file_path.suffix.lower()
        chunks: list[DocumentChunkPayload] = []
        candidates: list[CandidateExtraction] = []
        sheets_meta: dict[str, int] = {}
        all_text: list[str] = []
        warnings: list[str] = []

        if ext == ".xlsx":
            sheets_meta, all_text, chunks, candidates = self._parse_xlsx(file_path, filename)
            parser = "openpyxl"
        else:
            # Try pandas first, then fall back to headless LibreOffice conversion for legacy .xls
            try:
                excel_sheets = pd.read_excel(file_path, sheet_name=None)
                for sheet_name, df in excel_sheets.items():
                    rows = [list(df.columns)] + df.where(pd.notna(df), None).values.tolist()
                    sheets_meta[str(sheet_name)] = len(rows)
                    sheet_cands, sheet_text = _rows_to_candidates(rows, f"{filename}!{sheet_name}")
                    candidates.extend(sheet_cands)
                    if sheet_text:
                        all_text.append(f"[Sheet: {sheet_name}]\n{sheet_text}")
                        chunks.append(
                            DocumentChunkPayload(
                                source_reference=f"{filename}!sheet={sheet_name}",
                                content=sheet_text,
                            )
                        )
                parser = "pandas_excel"
            except Exception as exc:
                with tempfile.TemporaryDirectory() as tmpdir:
                    converted = _convert_xls_via_libreoffice(file_path, Path(tmpdir))
                    if converted is not None:
                        sheets_meta, all_text, chunks, candidates = self._parse_xlsx(
                            converted, filename
                        )
                        parser = "libreoffice_openpyxl"
                    else:
                        return ParsedDocumentResult(
                            parser_used="pandas_excel",
                            support_level="partial",
                            processing_status="failed",
                            metadata={"error": str(exc)},
                            warnings=[
                                f"Legacy .xls parsing requires xlrd/LibreOffice or conversion to .xlsx: {exc}"
                            ],
                        )

        combined_text = "\n\n".join(all_text)
        category_hint = (
            "bar_bending_schedule"
            if "bar bending" in combined_text.lower() or "bbs" in filename.lower()
            else "spreadsheet"
        )
        return ParsedDocumentResult(
            parser_used=parser,
            support_level="full",
            processing_status="parsed",
            category_hint=category_hint,
            extracted_text=combined_text,
            chunks=chunks,
            structured_candidates=candidates,
            metadata={"sheets": sheets_meta, "candidate_count": len(candidates)},
            warnings=warnings,
        )


class CSVProcessor(DocumentProcessor):
    def process(self, file_path: Path, filename: str) -> ParsedDocumentResult:
        with file_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
            rows = list(csv.reader(f))

        candidates, text = _rows_to_candidates(rows, filename)
        chunks = [DocumentChunkPayload(source_reference=filename, content=text)] if text else []
        return ParsedDocumentResult(
            parser_used="csv_stdlib",
            support_level="full",
            processing_status="parsed",
            category_hint="bar_bending_schedule"
            if "bar_mark" in text.lower() or "bbs" in filename.lower()
            else "spreadsheet",
            extracted_text=text,
            chunks=chunks,
            structured_candidates=candidates,
            metadata={"row_count": len(rows), "candidate_count": len(candidates)},
        )
