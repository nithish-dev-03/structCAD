import csv
import io
import re
from pathlib import Path

from app.document_processors.base import (
    CandidateExtraction,
    DocumentChunkPayload,
    DocumentProcessor,
    ParsedDocumentResult,
)

HEADER_TAG_RE = re.compile(r'^\[([A-Z0-9]+):(.*)\]$')
BAR_DIA_RE = re.compile(r'^([A-Za-z]+)?(\d+(?:\.\d+)?)$')


def _infer_member_info(raw_member: str) -> tuple[str | None, str | None]:
    cleaned = raw_member.strip()
    upper = cleaned.upper()

    member_type: str | None = None
    if "FOOTING" in upper or re.match(r"^(?:CF|F)\d+\b", upper):
        member_type = "isolated_footing"
    elif "COLUMN" in upper or re.match(r"^C\d+\b", upper):
        member_type = "column"
    elif "BEAM" in upper or re.match(r"^B\d+\b", upper):
        member_type = "beam"

    # Extract concise member code like F1, CF1, C1, C2A from strings like "FOOTING-F1 " or "COLUMN-C1 (2 NO'S)"
    match = re.search(r"\b(?:FOOTING|COLUMN|BEAM)[-_\s]+([A-Z0-9*#]+)", upper)
    if match:
        return match.group(1), member_type

    code_match = re.match(r"^([A-Z]+\d+[A-Z0-9*#]*)\b", upper)
    if code_match:
        return code_match.group(1), member_type

    return cleaned or None, member_type


class SDIProcessor(DocumentProcessor):
    """Parser for CADS RC / BS 8666 Bar Bending Schedule (.SDI) exchange files."""

    def process(self, file_path: Path, filename: str) -> ParsedDocumentResult:
        raw_text = file_path.read_text(encoding="utf-8-sig", errors="replace")
        lines = [line.strip() for line in raw_text.splitlines() if line.strip()]

        header_meta: dict[str, str] = {}
        current_member_raw: str | None = None
        current_member_id: str | None = None
        current_member_type: str | None = None
        current_sheet: str | None = None

        text_lines: list[str] = []
        candidates: list[CandidateExtraction] = []
        member_rows: list[dict[str, str | int]] = []

        for line_no, line in enumerate(lines, start=1):
            tag_match = HEADER_TAG_RE.match(line)
            if not tag_match:
                continue
            tag, payload = tag_match.group(1), tag_match.group(2).strip()
            unquoted = payload.strip().strip('"').strip()

            if tag in {"FHSYS", "CHSTD", "CHSRF", "DHDNO", "SRSRC", "SRCRB", "SRCHB", "FHVER"}:
                if unquoted:
                    header_meta[tag] = unquoted
            elif tag == "SRSNO":
                current_sheet = unquoted
            elif tag == "MHMEM":
                current_member_raw = unquoted
                current_member_id, current_member_type = _infer_member_info(unquoted)
                text_lines.append(f"Member: {unquoted} (ID={current_member_id})")
            elif tag == "LDDAT":
                try:
                    cols = next(csv.reader(io.StringIO(payload)))
                except Exception:
                    continue
                if len(cols) < 9:
                    continue

                bar_mark = cols[2].strip()
                bar_spec = cols[3].strip()
                member_count = cols[4].strip()
                bars_per_member = cols[5].strip()
                total_bars = cols[6].strip()
                cut_length = cols[7].strip()
                shape_code = cols[8].strip()

                src = f"{filename}#line={line_no}"
                summary = (
                    f"Member={current_member_id or current_member_raw or 'UNKNOWN'} | "
                    f"Mark={bar_mark} | Bar={bar_spec} | Qty={total_bars} "
                    f"({member_count}x{bars_per_member}) | CutLength={cut_length}mm | Shape={shape_code}"
                )
                text_lines.append(summary)

                dia_match = BAR_DIA_RE.match(bar_spec)
                steel_prefix = dia_match.group(1) if dia_match else None
                bar_dia = dia_match.group(2) if dia_match else None

                row_entry: dict[str, str | int] = {
                    "member": current_member_id or (current_member_raw or ""),
                    "bar_mark": bar_mark,
                    "bar_spec": bar_spec,
                    "total_bars": total_bars,
                    "cut_length_mm": cut_length,
                    "shape_code": shape_code,
                    "sheet": current_sheet or "",
                }
                member_rows.append(row_entry)

                if bar_mark:
                    candidates.append(
                        CandidateExtraction(
                            member_id=current_member_id,
                            member_type=current_member_type,
                            field_name="bar_mark",
                            field_value=bar_mark,
                            unit=None,
                            source_reference=src,
                            original_text=line,
                            extraction_method="deterministic_parser",
                            confidence=1.0,
                            is_inferred=False,
                        )
                    )
                if bar_dia:
                    candidates.append(
                        CandidateExtraction(
                            member_id=current_member_id,
                            member_type=current_member_type,
                            field_name="bottom_bar_diameter",
                            field_value=bar_dia,
                            unit="mm",
                            source_reference=src,
                            original_text=line,
                            extraction_method="deterministic_parser",
                            confidence=0.95,
                            is_inferred=False,
                        )
                    )
                if steel_prefix and steel_prefix.upper() == "T":
                    candidates.append(
                        CandidateExtraction(
                            member_id=current_member_id,
                            member_type=current_member_type,
                            field_name="steel_grade",
                            field_value="Fe500" if header_meta.get("CHSTD", "").startswith("8666") else "T",
                            unit=None,
                            source_reference=src,
                            original_text=f"{bar_spec} (STD {header_meta.get('CHSTD', '')})",
                            extraction_method="deterministic_parser",
                            confidence=0.85,
                            is_inferred=True,
                        )
                    )
                if total_bars:
                    candidates.append(
                        CandidateExtraction(
                            member_id=current_member_id,
                            member_type=current_member_type,
                            field_name="bar_quantity",
                            field_value=total_bars,
                            unit="nos",
                            source_reference=src,
                            original_text=line,
                            extraction_method="deterministic_parser",
                            confidence=1.0,
                            is_inferred=False,
                        )
                    )
                if cut_length:
                    candidates.append(
                        CandidateExtraction(
                            member_id=current_member_id,
                            member_type=current_member_type,
                            field_name="cut_length",
                            field_value=cut_length,
                            unit="mm",
                            source_reference=src,
                            original_text=line,
                            extraction_method="deterministic_parser",
                            confidence=1.0,
                            is_inferred=False,
                        )
                    )
                if shape_code:
                    candidates.append(
                        CandidateExtraction(
                            member_id=current_member_id,
                            member_type=current_member_type,
                            field_name="shape_code",
                            field_value=shape_code,
                            unit=None,
                            source_reference=src,
                            original_text=line,
                            extraction_method="deterministic_parser",
                            confidence=1.0,
                            is_inferred=False,
                        )
                    )

        header_summary = ", ".join(f"{k}={v}" for k, v in header_meta.items())
        full_text = "\n".join(([f"[SDI Header] {header_summary}"] if header_summary else []) + text_lines)

        chunks: list[DocumentChunkPayload] = []
        if full_text:
            # Chunk in manageable groups so vector search stays granular
            chunk_size = 25
            all_lines = full_text.splitlines()
            for idx in range(0, len(all_lines), chunk_size):
                part = "\n".join(all_lines[idx : idx + chunk_size])
                chunks.append(
                    DocumentChunkPayload(
                        source_reference=f"{filename}#lines={idx + 1}-{idx + len(all_lines[idx : idx + chunk_size])}",
                        content=part,
                    )
                )

        if not member_rows and not header_meta:
            return ParsedDocumentResult(
                parser_used="cads_rc_sdi_parser",
                support_level="partial",
                processing_status="failed",
                category_hint="bar_bending_schedule",
                warnings=["No CADS RC [MHMEM]/[LDDAT] records were detected in this .SDI file."],
            )

        return ParsedDocumentResult(
            parser_used="cads_rc_sdi_parser",
            support_level="full",
            processing_status="parsed",
            category_hint="bar_bending_schedule",
            extracted_text=full_text,
            chunks=chunks,
            structured_candidates=candidates,
            metadata={
                "format": "CADS RC SDI",
                "header": header_meta,
                "bar_rows_count": len(member_rows),
                "candidate_count": len(candidates),
                "sample_rows": member_rows[:15],
            },
        )
