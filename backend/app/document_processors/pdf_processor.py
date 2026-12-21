import re
from pathlib import Path
from typing import Any

import pymupdf

from app.document_processors.base import (
    CandidateExtraction,
    DocumentChunkPayload,
    DocumentProcessor,
    OCRProvider,
    ParsedDocumentResult,
    UnavailableOCRProvider,
)
from app.engineering.member_taxonomy import normalize_member_type

# Dense vector CAD exports (e.g. AutoCAD plot PDFs) can have >100k vector lines per page;
# running vector-based find_tables() across all paths stalls PyMuPDF without finding real tables.
_MAX_DRAWINGS_FOR_VECTOR_TABLE_SCAN = 5000

_BROKEN_PDF_HEADER_FRAGMENTS: list[tuple[str, str]] = [
    (r"\bMAR\s+K\b", "MARK"),
    (r"\bSHAP\s+E\b", "SHAPE"),
    (r"\bLENG\s+TH\b", "LENGTH"),
    (r"\bMEM\s+BER\b", "MEMBER"),
    (r"\bTOTA\s+L\b", "TOTAL"),
    (r"\bEAC\s+H\b", "EACH"),
    (r"\bNO\.?\s*O\s+F\b", "NO. OF"),
    (r"\bDIAM\s+ETER\b", "DIAMETER"),
    (r"\bSPAC\s+ING\b", "SPACING"),
    (r"\bSTIR\s+RUP\b", "STIRRUP"),
    (r"\bCONC\s+RETE\b", "CONCRETE"),
    (r"\bFOOT\s+ING\b", "FOOTING"),
    (r"\bCOL\s+UMN\b", "COLUMN"),
]

_DIAMETER_CELL_RE = re.compile(r"^\s*(?:[TYRHØ]|DIA\.?)?\s*(\d{1,2}(?:\.\d+)?)\s*(?:mm)?\s*$", re.IGNORECASE)
_NUM_UNIT_CELL_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(mm|cm|m|in|ft)?\s*$", re.IGNORECASE)
_DIM_PAIR_CELL_RE = re.compile(r"^\s*(\d{2,5})\s*[xX×/]\s*(\d{2,5})\s*(?:[xX×/]\s*(\d{2,5}))?\s*(mm|cm|m)?\s*$", re.IGNORECASE)
_REBAR_AT_CELL_RE = re.compile(
    r"^\s*(?:(\d{1,2})\s*[-\s]*)?(?:(\d)L\s*[-\s]*)?(?:[TYRHØ]|DIA\.?)\s*(\d{1,2})\s*[@atAT]+\s*(\d{2,4})\s*(?:mm|c/c)?\s*$",
    re.IGNORECASE,
)
_BAR_COUNT_DIA_RE = re.compile(r"^\s*(\d{1,3})\s*[-\s@]*(?:[TYRHØ]|DIA\.?)\s*(\d{1,2})\s*$", re.IGNORECASE)


def _clean_pdf_cell(value: Any, *, is_header: bool = False) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    # Join hyphenated wrapped tokens like "COLUMN-\nC6#" -> "COLUMN-C6#"
    text = re.sub(r"-\s*\n\s*", "-", text)
    text = re.sub(r"\s*\n\s*", " ", text)
    text = re.sub(r"\s{2,}", " ", text).strip()
    if is_header:
        for pat, repl in _BROKEN_PDF_HEADER_FRAGMENTS:
            text = re.sub(pat, repl, text, flags=re.IGNORECASE)
    return text


def _normalize_header_token(header: str) -> str:
    cleaned = _clean_pdf_cell(header, is_header=True).lower()
    cleaned = cleaned.replace("ø", "dia").replace("Ø", "dia").replace("#", "no")
    cleaned = re.sub(r"[^a-z0-9]+", "_", cleaned).strip("_")
    return cleaned


def _infer_member_type_from_label(member_label: str) -> str | None:
    low = member_label.lower()
    for token, canonical in [
        ("pile cap", "pile_cap"),
        ("bored pile", "bored_pile"),
        ("deck slab", "deck_slab"),
        ("cross beam", "cross_beam"),
        ("girder", "longitudinal_girder"),
        ("footing", "isolated_footing"),
        ("foundation", "isolated_footing"),
        ("column", "column"),
        ("pier", "pier"),
        ("beam", "beam"),
        ("slab", "deck_slab"),
        ("abutment", "abutment"),
        ("stair", "staircase"),
    ]:
        if token in low:
            return canonical
    norm = normalize_member_type(member_label)
    return norm if norm != "unknown" else None


def _clean_member_identifier(raw: str) -> str:
    cleaned = _clean_pdf_cell(raw)
    # Strip trailing quantity annotations like "COLUMN-C1 (2 NO'S)" -> keep readable member ID
    m = re.match(r"^(?:COLUMN|BEAM|FOOTING|SLAB|PIER|PILE\s*CAP)\s*[-:]\s*([A-Z0-9#*]+)", cleaned, re.IGNORECASE)
    if m:
        return m.group(1).upper()
    cleaned_no_paren = re.sub(r"\s*\([^)]*\)\s*", " ", cleaned).strip()
    return cleaned_no_paren or cleaned


def _format_markdown_table(rows: list[list[str]], title: str) -> str:
    if not rows:
        return ""
    col_count = max(len(r) for r in rows)
    padded = [r + [""] * (col_count - len(r)) for r in rows]
    headers = [c.replace("|", "/") or f"Col{i+1}" for i, c in enumerate(padded[0])]
    lines = [
        f"[{title}]",
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in padded[1:]:
        escaped = [c.replace("|", "/") for c in row]
        lines.append("| " + " | ".join(escaped) + " |")
    return "\n".join(lines)


def _extract_candidates_from_pdf_table(
    rows: list[list[str]],
    *,
    filename: str,
    page_num: int,
    table_num: int,
) -> list[CandidateExtraction]:
    """Extract deterministic schedule rows from recognized PDF tables without inventing data."""
    if len(rows) < 2:
        return []

    raw_headers = rows[0]
    norm_headers = [_normalize_header_token(h) for h in raw_headers]

    member_col: int | None = None
    for idx, nh in enumerate(norm_headers):
        if nh in {"member", "member_id", "member_code", "element", "beam", "beam_id", "column", "column_id", "footing", "footing_id", "mark", "id"}:
            member_col = idx
            break
    if member_col is None:
        return []

    is_bbs_table = any(
        nh in {"bar_mark", "bar_mark_no", "shape_code", "bar_length", "cut_length", "total_no_of_bars", "total_bars", "no_of_bars_each"}
        for nh in norm_headers
    )

    candidates: list[CandidateExtraction] = []
    active_member_raw = ""
    for r_idx, row in enumerate(rows[1:], start=1):
        if not any(cell.strip() for cell in row):
            continue
        raw_member = row[member_col].strip() if member_col < len(row) else ""
        if raw_member:
            active_member_raw = raw_member
        elif active_member_raw:
            raw_member = active_member_raw
        else:
            continue

        member_id = _clean_member_identifier(raw_member)
        member_type = _infer_member_type_from_label(raw_member)
        src_ref = f"{filename}#page={page_num}#table={table_num}#row={r_idx}"
        row_snippet = " | ".join(c for c in row if c)

        for c_idx, cell in enumerate(row):
            if c_idx == member_col or not cell.strip():
                continue
            nh = norm_headers[c_idx] if c_idx < len(norm_headers) else ""
            val = cell.strip()
            if not nh or nh in {"shape", "rev", "remarks", "notes"}:
                continue

            if is_bbs_table:
                if nh in {"bar_mark", "bar_mark_no", "mark_no"}:
                    candidates.append(
                        CandidateExtraction(
                            member_id=member_id,
                            member_type=member_type,
                            field_name="bar_mark",
                            field_value=val,
                            unit=None,
                            source_reference=src_ref,
                            original_text=row_snippet[:240],
                            extraction_method="deterministic_table_extraction",
                            confidence=0.95,
                        )
                    )
                elif nh in {"bar_dia", "bar_diameter", "dia", "diameter"}:
                    m_dia = _DIAMETER_CELL_RE.match(val)
                    if m_dia:
                        candidates.append(
                            CandidateExtraction(
                                member_id=member_id,
                                member_type=member_type,
                                field_name="bbs_bar_diameter",
                                field_value=m_dia.group(1),
                                unit="mm",
                                source_reference=src_ref,
                                original_text=row_snippet[:240],
                                extraction_method="deterministic_table_extraction",
                                confidence=0.95,
                            )
                        )
                elif nh in {"shape_code", "shape_no"}:
                    candidates.append(
                        CandidateExtraction(
                            member_id=member_id,
                            member_type=member_type,
                            field_name="shape_code",
                            field_value=val,
                            unit=None,
                            source_reference=src_ref,
                            original_text=row_snippet[:240],
                            extraction_method="deterministic_table_extraction",
                            confidence=0.95,
                        )
                    )
                elif nh in {"bar_length", "cut_length", "cutting_length", "length"}:
                    m_num = _NUM_UNIT_CELL_RE.match(val)
                    if m_num:
                        candidates.append(
                            CandidateExtraction(
                                member_id=member_id,
                                member_type=member_type,
                                field_name="cut_length",
                                field_value=m_num.group(1),
                                unit=m_num.group(2) or "mm",
                                source_reference=src_ref,
                                original_text=row_snippet[:240],
                                extraction_method="deterministic_table_extraction",
                                confidence=0.95,
                            )
                        )
                elif nh in {"total_no_of_bars", "total_bars", "total_qty", "qty"}:
                    m_num = _NUM_UNIT_CELL_RE.match(val)
                    if m_num:
                        candidates.append(
                            CandidateExtraction(
                                member_id=member_id,
                                member_type=member_type,
                                field_name="bar_quantity",
                                field_value=m_num.group(1),
                                unit="nos",
                                source_reference=src_ref,
                                original_text=row_snippet[:240],
                                extraction_method="deterministic_table_extraction",
                                confidence=0.95,
                            )
                        )
                elif nh in {"no_of_bars_each", "bars_each", "bars_per_member"}:
                    m_num = _NUM_UNIT_CELL_RE.match(val)
                    if m_num:
                        candidates.append(
                            CandidateExtraction(
                                member_id=member_id,
                                member_type=member_type,
                                field_name="bars_per_member",
                                field_value=m_num.group(1),
                                unit="nos",
                                source_reference=src_ref,
                                original_text=row_snippet[:240],
                                extraction_method="deterministic_table_extraction",
                                confidence=0.95,
                            )
                        )
                elif nh in {"weight_kgs", "weight_kg", "total_weight", "weight"}:
                    m_num = _NUM_UNIT_CELL_RE.match(val)
                    if m_num:
                        candidates.append(
                            CandidateExtraction(
                                member_id=member_id,
                                member_type=member_type,
                                field_name="bbs_total_weight",
                                field_value=m_num.group(1),
                                unit="kg",
                                source_reference=src_ref,
                                original_text=row_snippet[:240],
                                extraction_method="deterministic_table_extraction",
                                confidence=0.92,
                            )
                        )
                elif nh in {"kg_m", "unit_weight"}:
                    m_num = _NUM_UNIT_CELL_RE.match(val)
                    if m_num:
                        candidates.append(
                            CandidateExtraction(
                                member_id=member_id,
                                member_type=member_type,
                                field_name="bbs_unit_weight",
                                field_value=m_num.group(1),
                                unit="kg/m",
                                source_reference=src_ref,
                                original_text=row_snippet[:240],
                                extraction_method="deterministic_table_extraction",
                                confidence=0.92,
                            )
                        )
                continue

            # Non-BBS structural schedule columns
            if nh in {"size", "dimensions", "section", "b_x_d", "size_mm"}:
                m_dim = _DIM_PAIR_CELL_RE.match(val)
                if m_dim:
                    u = m_dim.group(4) or "mm"
                    f2 = "length" if member_type in {"isolated_footing", "pile_cap"} else "depth"
                    candidates.append(
                        CandidateExtraction(
                            member_id=member_id,
                            member_type=member_type,
                            field_name="width",
                            field_value=m_dim.group(1),
                            unit=u,
                            source_reference=src_ref,
                            original_text=row_snippet[:240],
                            extraction_method="deterministic_table_extraction",
                            confidence=0.94,
                        )
                    )
                    candidates.append(
                        CandidateExtraction(
                            member_id=member_id,
                            member_type=member_type,
                            field_name=f2,
                            field_value=m_dim.group(2),
                            unit=u,
                            source_reference=src_ref,
                            original_text=row_snippet[:240],
                            extraction_method="deterministic_table_extraction",
                            confidence=0.94,
                        )
                    )
                    if m_dim.group(3):
                        candidates.append(
                            CandidateExtraction(
                                member_id=member_id,
                                member_type=member_type,
                                field_name="thickness",
                                field_value=m_dim.group(3),
                                unit=u,
                                source_reference=src_ref,
                                original_text=row_snippet[:240],
                                extraction_method="deterministic_table_extraction",
                                confidence=0.94,
                            )
                        )
            elif nh in {"width", "width_mm", "b", "b_mm"}:
                m_num = _NUM_UNIT_CELL_RE.match(val)
                if m_num:
                    candidates.append(
                        CandidateExtraction(
                            member_id=member_id,
                            member_type=member_type,
                            field_name="width",
                            field_value=m_num.group(1),
                            unit=m_num.group(2) or "mm",
                            source_reference=src_ref,
                            original_text=row_snippet[:240],
                            extraction_method="deterministic_table_extraction",
                            confidence=0.94,
                        )
                    )
            elif nh in {"depth", "depth_mm", "d_mm"}:
                m_num = _NUM_UNIT_CELL_RE.match(val)
                if m_num:
                    candidates.append(
                        CandidateExtraction(
                            member_id=member_id,
                            member_type=member_type,
                            field_name="depth",
                            field_value=m_num.group(1),
                            unit=m_num.group(2) or "mm",
                            source_reference=src_ref,
                            original_text=row_snippet[:240],
                            extraction_method="deterministic_table_extraction",
                            confidence=0.94,
                        )
                    )
            elif nh in {"length", "length_mm", "span", "span_mm"}:
                m_num = _NUM_UNIT_CELL_RE.match(val)
                if m_num:
                    fname = "span" if "span" in nh else "length"
                    candidates.append(
                        CandidateExtraction(
                            member_id=member_id,
                            member_type=member_type,
                            field_name=fname,
                            field_value=m_num.group(1),
                            unit=m_num.group(2) or "mm",
                            source_reference=src_ref,
                            original_text=row_snippet[:240],
                            extraction_method="deterministic_table_extraction",
                            confidence=0.94,
                        )
                    )
            elif nh in {"thickness", "thickness_mm"}:
                m_num = _NUM_UNIT_CELL_RE.match(val)
                if m_num:
                    candidates.append(
                        CandidateExtraction(
                            member_id=member_id,
                            member_type=member_type,
                            field_name="thickness",
                            field_value=m_num.group(1),
                            unit=m_num.group(2) or "mm",
                            source_reference=src_ref,
                            original_text=row_snippet[:240],
                            extraction_method="deterministic_table_extraction",
                            confidence=0.94,
                        )
                    )
            elif nh in {"clear_cover", "clear_cover_mm", "cover", "cover_mm"}:
                m_num = _NUM_UNIT_CELL_RE.match(val)
                if m_num:
                    candidates.append(
                        CandidateExtraction(
                            member_id=member_id,
                            member_type=member_type,
                            field_name="clear_cover",
                            field_value=m_num.group(1),
                            unit=m_num.group(2) or "mm",
                            source_reference=src_ref,
                            original_text=row_snippet[:240],
                            extraction_method="deterministic_table_extraction",
                            confidence=0.94,
                        )
                    )
            elif nh in {"concrete_grade", "concrete"}:
                candidates.append(
                    CandidateExtraction(
                        member_id=member_id,
                        member_type=member_type,
                        field_name="concrete_grade",
                        field_value=val,
                        unit=None,
                        source_reference=src_ref,
                        original_text=row_snippet[:240],
                        extraction_method="deterministic_table_extraction",
                        confidence=0.94,
                    )
                )
            elif nh in {"steel_grade", "rebar_grade"}:
                candidates.append(
                    CandidateExtraction(
                        member_id=member_id,
                        member_type=member_type,
                        field_name="steel_grade",
                        field_value=val,
                        unit=None,
                        source_reference=src_ref,
                        original_text=row_snippet[:240],
                        extraction_method="deterministic_table_extraction",
                        confidence=0.94,
                    )
                )
            elif any(tok in nh for tok in ("top_reinf", "top_bars", "top_bar", "top_steel")):
                m_bar = _BAR_COUNT_DIA_RE.match(val)
                if m_bar:
                    candidates.append(
                        CandidateExtraction(
                            member_id=member_id,
                            member_type=member_type,
                            field_name="top_bar_quantity",
                            field_value=m_bar.group(1),
                            unit="nos",
                            source_reference=src_ref,
                            original_text=row_snippet[:240],
                            extraction_method="deterministic_table_extraction",
                            confidence=0.92,
                        )
                    )
                    candidates.append(
                        CandidateExtraction(
                            member_id=member_id,
                            member_type=member_type,
                            field_name="top_bar_diameter",
                            field_value=m_bar.group(2),
                            unit="mm",
                            source_reference=src_ref,
                            original_text=row_snippet[:240],
                            extraction_method="deterministic_table_extraction",
                            confidence=0.92,
                        )
                    )
            elif any(tok in nh for tok in ("bottom_reinf", "bot_reinf", "bottom_bars", "bottom_bar", "bottom_steel")):
                m_bar = _BAR_COUNT_DIA_RE.match(val)
                if m_bar:
                    candidates.append(
                        CandidateExtraction(
                            member_id=member_id,
                            member_type=member_type,
                            field_name="bottom_bar_quantity",
                            field_value=m_bar.group(1),
                            unit="nos",
                            source_reference=src_ref,
                            original_text=row_snippet[:240],
                            extraction_method="deterministic_table_extraction",
                            confidence=0.92,
                        )
                    )
                    candidates.append(
                        CandidateExtraction(
                            member_id=member_id,
                            member_type=member_type,
                            field_name="bottom_bar_diameter",
                            field_value=m_bar.group(2),
                            unit="mm",
                            source_reference=src_ref,
                            original_text=row_snippet[:240],
                            extraction_method="deterministic_table_extraction",
                            confidence=0.92,
                        )
                    )
            elif any(tok in nh for tok in ("main_reinf", "main_bar", "longitudinal")):
                is_col = member_type in {"column", "pier"}
                qty_field = "longitudinal_bar_quantity" if is_col else "main_bar_quantity"
                dia_field = "longitudinal_bar_diameter" if is_col else "main_bar_diameter"
                m_bar = _BAR_COUNT_DIA_RE.match(val)
                if m_bar:
                    candidates.append(
                        CandidateExtraction(
                            member_id=member_id,
                            member_type=member_type,
                            field_name=qty_field,
                            field_value=m_bar.group(1),
                            unit="nos",
                            source_reference=src_ref,
                            original_text=row_snippet[:240],
                            extraction_method="deterministic_table_extraction",
                            confidence=0.92,
                        )
                    )
                    candidates.append(
                        CandidateExtraction(
                            member_id=member_id,
                            member_type=member_type,
                            field_name=dia_field,
                            field_value=m_bar.group(2),
                            unit="mm",
                            source_reference=src_ref,
                            original_text=row_snippet[:240],
                            extraction_method="deterministic_table_extraction",
                            confidence=0.92,
                        )
                    )
            elif any(tok in nh for tok in ("stirrup", "links", "ties")):
                is_col = member_type in {"column", "pier"}
                dia_field = "tie_diameter" if is_col else "stirrup_diameter"
                sp_field = "tie_spacing" if is_col else "stirrup_spacing"
                m_st = _REBAR_AT_CELL_RE.match(val)
                if m_st:
                    candidates.append(
                        CandidateExtraction(
                            member_id=member_id,
                            member_type=member_type,
                            field_name=dia_field,
                            field_value=m_st.group(3),
                            unit="mm",
                            source_reference=src_ref,
                            original_text=row_snippet[:240],
                            extraction_method="deterministic_table_extraction",
                            confidence=0.92,
                        )
                    )
                    candidates.append(
                        CandidateExtraction(
                            member_id=member_id,
                            member_type=member_type,
                            field_name=sp_field,
                            field_value=m_st.group(4),
                            unit="mm",
                            source_reference=src_ref,
                            original_text=row_snippet[:240],
                            extraction_method="deterministic_table_extraction",
                            confidence=0.92,
                        )
                    )
    return candidates


class PDFProcessor(DocumentProcessor):
    def __init__(self, ocr_provider: OCRProvider | None = None) -> None:
        self.ocr_provider = ocr_provider or UnavailableOCRProvider()

    @staticmethod
    def _clean_extracted_table(raw_table: list[list[Any]]) -> list[list[str]]:
        cleaned_rows: list[list[str]] = []
        for r_idx, row in enumerate(raw_table):
            cleaned_row = [
                _clean_pdf_cell(cell, is_header=(r_idx == 0)) for cell in row
            ]
            if any(cleaned_row):
                cleaned_rows.append(cleaned_row)
        return cleaned_rows

    @staticmethod
    def _extract_page_tables(page: pymupdf.Page) -> tuple[list[list[list[str]]], bool, int]:
        """Extract bordered and borderless tables from a PDF page while avoiding CAD vector stalls."""
        drawings = page.get_drawings()
        is_cad_dense = len(drawings) > _MAX_DRAWINGS_FOR_VECTOR_TABLE_SCAN
        if is_cad_dense:
            return [], True, 0

        cleaned_tables: list[list[list[str]]] = []
        borderless_count = 0
        finder = page.find_tables()
        raw_tables = finder.tables if finder else []
        for tbl in raw_tables:
            cleaned_rows = PDFProcessor._clean_extracted_table(tbl.extract() or [])
            if len(cleaned_rows) >= 2:
                cleaned_tables.append(cleaned_rows)
                if len(drawings) == 0:
                    borderless_count += 1

        # Fallback: detect borderless schedules aligned in text columns when no vector-grid tables were found
        # Skip on vector-heavy CAD plots (>1500 drawings) to avoid stalling table heuristics.
        if not cleaned_tables and len(drawings) <= 1500:
            try:
                text_finder = page.find_tables(strategy="text")
                for tbl in (text_finder.tables if text_finder else []):
                    cleaned_rows = PDFProcessor._clean_extracted_table(tbl.extract() or [])
                    if len(cleaned_rows) >= 2 and max(len(r) for r in cleaned_rows) >= 3:
                        non_empty_headers = sum(1 for c in cleaned_rows[0] if c.strip())
                        if non_empty_headers >= 2:
                            cleaned_tables.append(cleaned_rows)
                            borderless_count += 1
            except Exception:
                pass

        return cleaned_tables, False, borderless_count

    @staticmethod
    def _compute_image_coverage_ratio(page: pymupdf.Page) -> tuple[int, float]:
        images = page.get_images(full=True)
        if not images:
            return 0, 0.0
        page_area = float(page.rect.get_area() or 1.0)
        covered_area = 0.0
        for img in images[:20]:
            xref = img[0]
            try:
                for rect in page.get_image_rects(xref):
                    clipped = rect & page.rect
                    if not clipped.is_empty:
                        covered_area += float(clipped.get_area())
            except Exception:
                continue
        return len(images), min(1.0, round(covered_area / page_area, 3))

    @staticmethod
    def _should_trigger_ocr(
        *,
        native_text: str,
        image_count: int,
        image_coverage_ratio: float,
        table_count: int,
    ) -> tuple[bool, str | None]:
        """Decide whether a page requires OCR using image coverage and extraction quality signals."""
        if image_count == 0:
            return False, None
        text_len = len(native_text.strip())
        if text_len < 40:
            return True, "minimal_native_text_with_images"
        alnum_chars = sum(1 for ch in native_text if ch.isalnum())
        alpha_density = alnum_chars / max(1, text_len)
        if image_coverage_ratio >= 0.35 and table_count == 0 and (text_len < 250 or alpha_density < 0.35):
            return True, f"high_image_coverage({image_coverage_ratio:.2f})_with_low_structured_text"
        return False, None

    @staticmethod
    def _extract_spatial_text(page: pymupdf.Page) -> str:
        """Reconstruct spatially sorted block text cleanly without altering drawing labels."""
        raw_text = (page.get_text("text") or "").strip()
        try:
            blocks = page.get_text("blocks", sort=True) or []
        except TypeError:
            blocks = page.get_text("blocks") or []
        if not blocks:
            return raw_text
        # Filter text blocks (block_type == 0) sorted top-to-bottom, left-to-right
        text_blocks = sorted(
            (b for b in blocks if len(b) >= 5 and (len(b) < 7 or b[6] == 0) and str(b[4]).strip()),
            key=lambda b: (round(float(b[1]) / 12.0), float(b[0])),
        )
        spatial = "\n".join(str(b[4]).strip() for b in text_blocks).strip()
        return spatial or raw_text

    def process(self, file_path: Path, filename: str) -> ParsedDocumentResult:
        chunks: list[DocumentChunkPayload] = []
        pages_text: list[str] = []
        scanned_pages: list[int] = []
        ocr_pages: list[int] = []
        ocr_methods_used: list[str] = []
        ocr_trigger_reasons: dict[int, str] = {}
        cad_dense_pages: list[int] = []
        table_references: list[str] = []
        structured_candidates: list[CandidateExtraction] = []
        tables_detected = 0
        tables_processed = 0
        borderless_tables_detected = 0

        with pymupdf.open(file_path) as doc:
            page_count = len(doc)
            pdf_meta = dict(doc.metadata or {})
            for idx, page in enumerate(doc, start=1):
                native_text = self._extract_spatial_text(page)
                page_tables, is_cad_dense, borderless_cnt = self._extract_page_tables(page)
                borderless_tables_detected += borderless_cnt
                if is_cad_dense:
                    cad_dense_pages.append(idx)

                tables_detected += len(page_tables)
                page_table_blocks: list[str] = []
                for t_idx, table_rows in enumerate(page_tables, start=1):
                    # Carry forward active member label on continuation rows in rendered Markdown
                    rendered_rows: list[list[str]] = [list(table_rows[0])]
                    active_first_col = ""
                    first_header_norm = _normalize_header_token(table_rows[0][0]) if table_rows[0] else ""
                    carry_member = first_header_norm in {
                        "member",
                        "member_id",
                        "member_code",
                        "element",
                        "beam",
                        "column",
                        "footing",
                    }
                    for row in table_rows[1:]:
                        r_copy = list(row)
                        if carry_member and r_copy:
                            if r_copy[0].strip():
                                active_first_col = r_copy[0].strip()
                            elif active_first_col:
                                r_copy[0] = active_first_col
                        rendered_rows.append(r_copy)

                    table_ref = f"{filename}#page={idx}#table={t_idx}"
                    table_references.append(table_ref)
                    md_table = _format_markdown_table(
                        rendered_rows,
                        title=f"Table {t_idx} | Page {idx} | {filename}",
                    )
                    if md_table:
                        tables_processed += 1
                        page_table_blocks.append(md_table)
                        chunks.append(
                            DocumentChunkPayload(
                                source_reference=table_ref,
                                content=md_table,
                            )
                        )
                    structured_candidates.extend(
                        _extract_candidates_from_pdf_table(
                            table_rows,
                            filename=filename,
                            page_num=idx,
                            table_num=t_idx,
                        )
                    )

                img_count, img_coverage = self._compute_image_coverage_ratio(page)
                is_ocr_page, ocr_reason = self._should_trigger_ocr(
                    native_text=native_text,
                    image_count=img_count,
                    image_coverage_ratio=img_coverage,
                    table_count=len(page_tables),
                )
                ocr_text = ""
                ocr_method_used = ""
                if is_ocr_page:
                    scanned_pages.append(idx)
                    if ocr_reason:
                        ocr_trigger_reasons[idx] = ocr_reason
                    if self.ocr_provider.is_available():
                        pix = page.get_pixmap(dpi=200)
                        ocr_text = (
                            self.ocr_provider.extract_text(
                                pix.tobytes("png"), f"{filename}#page-{idx}"
                            )
                            or ""
                        ).strip()
                        if ocr_text:
                            ocr_pages.append(idx)
                            ocr_method_used = getattr(
                                self.ocr_provider,
                                "last_provider_id",
                                getattr(self.ocr_provider, "provider_id", "ocr"),
                            )
                            ocr_methods_used.append(ocr_method_used)

                combined_parts: list[str] = []
                if native_text and is_ocr_page and ocr_text:
                    if ocr_text != native_text:
                        combined_parts.append(native_text)
                        combined_parts.append(f"[OCR Text | Method: {ocr_method_used}]\n{ocr_text}")
                    else:
                        combined_parts.append(native_text)
                elif ocr_text:
                    combined_parts.append(ocr_text)
                elif native_text:
                    combined_parts.append(native_text)

                if page_table_blocks:
                    combined_parts.append("[Structured Tables]\n" + "\n\n".join(page_table_blocks))

                page_body = "\n\n".join(part for part in combined_parts if part).strip()
                if page_body:
                    header_tag = (
                        f"[Page {idx} (OCR: {ocr_method_used})]"
                        if idx in ocr_pages
                        else f"[Page {idx}]"
                    )
                    pages_text.append(f"{header_tag}\n{page_body}")
                    chunks.append(
                        DocumentChunkPayload(
                            source_reference=f"{filename}#page={idx}",
                            content=page_body,
                        )
                    )

        warnings: list[str] = []
        status = "parsed"
        support_level = "full"
        if ocr_pages:
            warnings.append(
                f"Pages {ocr_pages} were extracted via OCR ({', '.join(sorted(set(ocr_methods_used)))}) and must be verified by an engineer."
            )
        unocr_scanned = [p for p in scanned_pages if p not in ocr_pages]
        if unocr_scanned and not self.ocr_provider.is_available():
            warnings.append(
                f"Pages {unocr_scanned} appear scanned/image-based and OCR provider is not configured."
            )
            if not pages_text:
                status = "ocr_required"
                support_level = "partial"
            else:
                status = "partial_support"
                support_level = "partial"
        elif unocr_scanned:
            warnings.append(
                f"Pages {unocr_scanned} appear scanned/image-based but OCR returned no readable text."
            )
            if not pages_text:
                status = "ocr_required"
                support_level = "partial"

        ocr_status = (
            "completed"
            if ocr_pages
            else (
                "ocr_required"
                if unocr_scanned
                else "not_needed"
            )
        )
        parser_used = "pymupdf+ocr" if ocr_pages else ("pymupdf+tables" if tables_processed else "pymupdf")

        return ParsedDocumentResult(
            parser_used=parser_used,
            support_level=support_level,
            processing_status=status,
            extracted_text="\n\n".join(pages_text),
            chunks=chunks,
            structured_candidates=structured_candidates,
            metadata={
                "page_count": page_count,
                "pages_processed": page_count,
                "tables_detected": tables_detected,
                "tables_processed": tables_processed,
                "borderless_tables_detected": borderless_tables_detected,
                "table_references": table_references[:40],
                "cad_dense_pages": cad_dense_pages,
                "scanned_pages": scanned_pages,
                "ocr_pages": ocr_pages,
                "ocr_trigger_reasons": {str(k): v for k, v in ocr_trigger_reasons.items()},
                "ocr_used": bool(ocr_pages),
                "ocr_status": ocr_status,
                "ocr_method": sorted(set(ocr_methods_used))[0] if ocr_methods_used else None,
                "pdf_metadata": {k: str(v) for k, v in pdf_meta.items() if v},
            },
            warnings=warnings,
        )
