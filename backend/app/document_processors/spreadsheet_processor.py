import csv
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

import openpyxl
import pandas as pd

from app.document_processors.base import (
    CandidateExtraction,
    DocumentChunkPayload,
    DocumentProcessor,
    ParsedDocumentResult,
)
from app.engineering.member_taxonomy import normalize_member_type

MEMBER_HEADERS = {"member", "member_id", "member_code", "footing", "footing_id", "mark", "id", "element"}
ARCH_MEMBER_HEADERS = {"ref", "opening_id", "door_window_id"} | MEMBER_HEADERS
TYPE_HEADERS = {"member_type", "member_subtype", "category", "element_type", "type"}
GROUP_HEADERS = {"group", "footing_group", "column_group", "type"}
NOTE_HEADERS = {
    "validation_note",
    "ga_ref_status",
    "conflict_status",
    "verification_status",
    "audit_flag",
    "status",
    "notes",
    "remarks",
}
NON_DESIGN_MATRIX_HEADERS = {
    "test_id",
    "expected_finding",
    "expected_gate_state",
    "conflict_id",
}
PLACEHOLDER_SENTINELS = {
    "",
    "missing",
    "missing_source_data",
    "n/a",
    "na",
    "none",
    "null",
    "tbd",
    "-",
    "--",
}

# Common non-BBS structural schedule headers -> (canonical_field, unit)
# Note: intentionally omits bare 'a', 'b', 'c', 'd', 'l', 'h' so BBS bending dimensions
# NEVER collide with structural member geometry.
STRUCTURAL_HEADER_MAP: dict[str, tuple[str, Optional[str]]] = {
    "width": ("width", "mm"),
    "width_mm": ("width", "mm"),
    "length": ("length", "mm"),
    "length_mm": ("length", "mm"),
    "span": ("span", "mm"),
    "span_mm": ("span", "mm"),
    "flight_span": ("length", "mm"),
    "flight_span_mm": ("length", "mm"),
    "depth": ("depth", "mm"),
    "depth_mm": ("depth", "mm"),
    "thickness": ("thickness", "mm"),
    "thickness_mm": ("thickness", "mm"),
    "waist": ("thickness", "mm"),
    "waist_slab": ("thickness", "mm"),
    "height": ("column_height", "mm"),
    "height_mm": ("column_height", "mm"),
    "depth_or_dia_mm": ("depth_or_dia", "mm"),
    "riser": ("riser_mm", "mm"),
    "tread": ("tread_mm", "mm"),
    "cover": ("clear_cover", "mm"),
    "cover_mm": ("clear_cover", "mm"),
    "clear_cover": ("clear_cover", "mm"),
    "clear_cover_mm": ("clear_cover", "mm"),
    "concrete": ("concrete_grade", None),
    "concrete_grade": ("concrete_grade", None),
    "steel_grade": ("steel_grade", None),
    "reinforcement_grade": ("steel_grade", None),
    "bottom_dia": ("bottom_bar_diameter", "mm"),
    "bottom_dia_mm": ("bottom_bar_diameter", "mm"),
    "bot_dia": ("bottom_bar_diameter", "mm"),
    "bottom_bar_diameter": ("bottom_bar_diameter", "mm"),
    "bar_dia": ("bottom_bar_diameter", "mm"),
    "bar_dia_mm": ("bottom_bar_diameter", "mm"),
    "main_dia": ("main_bar_diameter", "mm"),
    "dia": ("bottom_bar_diameter", "mm"),
    "diameter_mm": ("diameter", "mm"),
    "spacing": ("bottom_bar_spacing", "mm"),
    "spacing_mm": ("bottom_bar_spacing", "mm"),
    "bottom_spacing": ("bottom_bar_spacing", "mm"),
    "bot_spacing": ("bottom_bar_spacing", "mm"),
    "bottom_bar_spacing": ("bottom_bar_spacing", "mm"),
    "top_dia": ("top_bar_diameter", "mm"),
    "top_dia_mm": ("top_bar_diameter", "mm"),
    "top_spacing": ("top_bar_spacing", "mm"),
    "top_spacing_mm": ("top_bar_spacing", "mm"),
    "bars": ("bar_quantity", "nos"),
    "main_bars_qty": ("main_bar_quantity", "nos"),
    "longitudinal_bar_diameter": ("longitudinal_bar_diameter", "mm"),
    "longitudinal_bar_quantity": ("longitudinal_bar_quantity", "nos"),
    "tie_dia": ("tie_diameter", "mm"),
    "tie_sp": ("tie_spacing", "mm"),
    "tie_sp_schedule": ("tie_spacing", "mm"),
    "tie_sp_conf": ("confinement_spacing", "mm"),
    "confinement_zone": ("confinement_length", "mm"),
    "lap_length": ("lap_splice_length", "mm"),
    "lap_or_coupler": ("lap_or_coupler_length", "mm"),
    "lap_or_coupler_mm": ("lap_or_coupler_length", "mm"),
    "coupler_length": ("lap_or_coupler_length", "mm"),
    "anchorage_length": ("anchorage_length", "mm"),
    "bar_mark": ("bar_mark", None),
    "bar_mark_no": ("bar_mark", None),
    "cut_length": ("cut_length", "mm"),
    "cut_length_mm": ("cut_length", "mm"),
    "shape_code": ("shape_code", None),
    "quantity": ("bar_quantity", "nos"),
    "qty": ("bar_quantity", "nos"),
    "total_no_of_bars": ("bar_quantity", "nos"),
    "no_of_bars_each": ("bars_per_member", "nos"),
    "bottom_elev": ("bottom_elevation", "mm"),
    "top_elev": ("top_elevation", "mm"),
    "column_width": ("column_width", "mm"),
    "column_length": ("column_length", "mm"),
}

# Separate Bar Bending Schedule column map: preserves bending dimensions A/B/C/D distinctly!
BBS_HEADER_MAP: dict[str, tuple[str, Optional[str]]] = {
    "bar_mark": ("bar_mark", None),
    "bar_mark_no": ("bar_mark", None),
    "diameter": ("bbs_bar_diameter", "mm"),
    "dia": ("bbs_bar_diameter", "mm"),
    "bar_dia": ("bbs_bar_diameter", "mm"),
    "bar_dia_mm": ("bbs_bar_diameter", "mm"),
    "shape_code": ("shape_code", None),
    "a": ("bend_a", "mm"),
    "bend_a": ("bend_a", "mm"),
    "b": ("bend_b", "mm"),
    "bend_b": ("bend_b", "mm"),
    "c": ("bend_c", "mm"),
    "bend_c": ("bend_c", "mm"),
    "d": ("bend_d", "mm"),
    "bend_d": ("bend_d", "mm"),
    "cutting_length": ("cut_length", "mm"),
    "cut_length": ("cut_length", "mm"),
    "cut_length_mm": ("cut_length", "mm"),
    "bar_length": ("cut_length", "mm"),
    "quantity": ("bar_quantity", "nos"),
    "qty": ("bar_quantity", "nos"),
    "total_no_of_bars": ("bar_quantity", "nos"),
    "no_of_bars_each": ("bars_per_member", "nos"),
    "unit_weight": ("bbs_unit_weight", "kg/m"),
    "total_weight": ("bbs_total_weight", "kg"),
    "lap_or_coupler": ("lap_or_coupler_length", "mm"),
    "lap_or_coupler_mm": ("lap_or_coupler_length", "mm"),
    "coupler_length": ("lap_or_coupler_length", "mm"),
}

ARCH_HEADER_MAP: dict[str, tuple[str, Optional[str]]] = {
    "width": ("arch_width", "mm"),
    "width_mm": ("arch_width", "mm"),
    "height": ("arch_height", "mm"),
    "height_mm": ("arch_height", "mm"),
    "qty": ("arch_quantity", "nos"),
    "quantity": ("arch_quantity", "nos"),
    "material": ("arch_material", None),
}

# Used for header-row scoring across all schedule families
ALL_KNOWN_HEADERS = (
    set(STRUCTURAL_HEADER_MAP)
    | set(BBS_HEADER_MAP)
    | set(ARCH_HEADER_MAP)
    | ARCH_MEMBER_HEADERS
    | TYPE_HEADERS
)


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
        score = sum(1 for h in normalized if h in ALL_KNOWN_HEADERS)
        if score > best_score:
            best_score = score
            best_idx = idx
    return best_idx if best_score >= 2 else 0


def _detect_worksheet_type(
    headers: list[str], source_prefix: str, title_text: str = ""
) -> str:
    """Classify worksheet semantics BEFORE interpreting columns."""
    src_low = source_prefix.lower()
    title_low = title_text.lower()
    header_set = set(headers)

    if (
        "test_case_matrix" in src_low
        or len(header_set & NON_DESIGN_MATRIX_HEADERS) >= 2
        or any(
            tok in src_low
            for tok in ("correction_log", "missing_data_report", "conflict_report", "validation_report")
        )
    ):
        return "non_design_matrix"

    # Architectural door/window/room schedules (must never map to structural member dimensions)
    has_rebar_col = bool(
        header_set
        & {
            "bar_mark",
            "cover",
            "clear_cover",
            "concrete_grade",
            "bottom_dia",
            "bot_dia",
            "dia",
            "tie_dia",
            "main_rebar",
            "reinforcement",
            "schedule_reinf_spec",
        }
    )
    if (
        any(tok in src_low or tok in title_low for tok in ("door_window", "door & window", "architectural", "a108"))
        or ({"ref", "location", "material"} <= header_set and not has_rebar_col)
    ):
        return "architectural_schedule"

    # Bar Bending Schedule (BBS)
    if (
        "bbs" in src_low
        or "bar_bending" in src_low
        or "bar bending" in title_low
        or "bbs" in title_low
        or (
            ("bar_mark" in header_set or "bar_mark_no" in header_set)
            and bool(
                header_set
                & {
                    "shape_code",
                    "a",
                    "b",
                    "bend_a",
                    "bend_b",
                    "cutting_length",
                    "cut_length",
                    "unit_weight",
                    "lap_or_coupler",
                }
            )
        )
    ):
        return "bar_bending_schedule"

    # Master summary table (member counts by category, not individual members)
    if "member_count" in header_set and "source_schedule" in header_set:
        return "master_summary"

    if "column_schedule" in src_low or ("tie_dia" in header_set or "main_bars_qty" in header_set):
        return "column_schedule"
    if "beam_schedule" in src_low or ("start_grid" in header_set and "span" in header_set):
        return "beam_schedule"
    if "footing_schedule" in src_low or ("column_id" in header_set and "bot_dia" in header_set):
        return "footing_schedule"
    if "staircase" in src_low or "waist" in header_set or "waist_slab" in header_set or "riser" in header_set:
        return "staircase_schedule"
    if "slab_schedule" in src_low or "grid_ref" in header_set:
        return "slab_schedule"
    if "structural_member_registry" in src_low or (
        "member_subtype" in header_set and "reinforcement_configuration" in header_set
    ):
        return "structural_registry"
    return "structural_schedule"


def _infer_member_type(
    member_id: str | None, source_prefix: str = "", worksheet_type: str = ""
) -> str | None:
    """Infer member type ONLY when corroborated by worksheet type, filename, or unambiguous pattern."""
    if worksheet_type == "architectural_schedule":
        return "architectural_element"
    if worksheet_type == "staircase_schedule":
        return "staircase"
    if worksheet_type == "column_schedule":
        return "column"
    if worksheet_type == "beam_schedule":
        return "beam"
    if worksheet_type == "footing_schedule":
        return "isolated_footing"
    if worksheet_type == "slab_schedule":
        return "deck_slab"

    if not member_id:
        return None
    upper = member_id.upper()
    ctx = source_prefix.lower()
    if upper.startswith(("ST-", "ST_")) and ("stair" in ctx or "schedule" in ctx):
        return "staircase"
    if "FOOTING" in upper or (
        re.match(r"^(?:CF|F)\d+(?:[\-_][A-Z]+\d+)?$", upper)
        and ("footing" in ctx or "f1" in ctx or "schedule" in ctx)
    ):
        return "isolated_footing"
    if "COLUMN" in upper and "column" in ctx:
        return "column"
    if "BEAM" in upper and "beam" in ctx:
        return "beam"
    return None


def _resolve_structural_field(
    raw_canonical: str,
    member_type: str | None,
    has_depth_col: bool,
    has_span_col: bool,
    has_thickness_col: bool,
    header_name: str = "",
) -> Optional[str]:
    """Resolve column semantics strictly by member type to avoid cross-dimension pollution."""
    mtype = normalize_member_type(member_type)

    if raw_canonical == "depth_or_dia":
        if mtype == "abutment":
            return "stem_height"
        if mtype in {"pile_cap", "pier", "column"}:
            return "length"
        if mtype == "bored_pile":
            return "length"
        return "thickness"

    if raw_canonical == "width" and mtype == "bored_pile":
        return "diameter"

    # Columns/piers use canonical `depth`, `longitudinal_bar_diameter`, `longitudinal_bar_quantity`,
    # `tie_diameter`, and `tie_spacing` (and `column_height` for story height).
    # They do NOT have a structural `thickness`; registry CSVs duplicating width into thickness_mm are skipped.
    if mtype in {"column", "pier"}:
        if raw_canonical == "thickness":
            return None
        if raw_canonical == "depth":
            return "depth"
        if raw_canonical == "length":
            return "column_height" if has_depth_col else "depth"
        if raw_canonical == "main_bar_diameter":
            return "longitudinal_bar_diameter"
        if raw_canonical == "main_bar_quantity":
            return "longitudinal_bar_quantity"
        if raw_canonical == "bottom_bar_diameter" and header_name in {"dia", "bar_dia", "bar_dia_mm"}:
            return "longitudinal_bar_diameter"
        if raw_canonical == "bar_quantity" and header_name in {"bars", "bars_qty", "qty"}:
            return "longitudinal_bar_quantity"
        return raw_canonical

    if raw_canonical == "main_bar_diameter":
        return "bottom_bar_diameter"
    if raw_canonical == "main_bar_quantity":
        return "bar_quantity"

    # Beams have span ('length'), web width ('width'), and overall depth ('thickness').
    if mtype in {"beam", "longitudinal_girder", "cross_beam"}:
        if raw_canonical == "span":
            return "length"
        if raw_canonical == "depth":
            return "thickness"
        if raw_canonical == "thickness" and has_depth_col:
            # registry CSV stores both depth_mm and thickness_mm with equal overall beam depth
            return "thickness"
        if raw_canonical == "length" and has_span_col:
            return None
        return raw_canonical

    # Footings, slabs, staircases: depth == thickness when both columns exist in unified CSVs
    if raw_canonical == "depth":
        if has_thickness_col:
            return None
        return "thickness"

    return raw_canonical


def _is_placeholder_cell(val: object) -> bool:
    if val is None:
        return True
    s = str(val).strip().lower()
    return s in PLACEHOLDER_SENTINELS


def _parse_inline_rebar_specs(
    spec_text: str, member_type: str, source_prefix: str, row_num: int, col_header: str
) -> list[tuple[str, str, Optional[str]]]:
    """Extract explicit, non-fabricated reinforcement fields from structured schedule strings."""
    results: list[tuple[str, str, Optional[str]]] = []
    mtype = normalize_member_type(member_type)

    if mtype in {"beam", "longitudinal_girder", "cross_beam"}:
        # e.g. "B4: Top 4-20mm, Bot 3-20mm, Stir 10mm@100/150mm"
        top_m = re.search(r"Top\s+(\d+)\s*[-–x]\s*(\d+)\s*mm", spec_text, re.IGNORECASE)
        if top_m:
            results.append(("top_bar_quantity", top_m.group(1), "nos"))
            results.append(("top_bar_diameter", top_m.group(2), "mm"))
        bot_m = re.search(r"Bot(?:tom)?\s+(\d+)\s*[-–x]\s*(\d+)\s*mm", spec_text, re.IGNORECASE)
        if bot_m:
            results.append(("bottom_bar_quantity", bot_m.group(1), "nos"))
            results.append(("bottom_bar_diameter", bot_m.group(2), "mm"))
        stir_zone_m = re.search(
            r"Stir(?:rups?)?\s+(\d+)\s*mm\s*@\s*(\d+)\s*/\s*(\d+)\s*mm", spec_text, re.IGNORECASE
        )
        if stir_zone_m:
            results.append(("stirrup_diameter", stir_zone_m.group(1), "mm"))
            results.append(("stirrup_left_spacing", stir_zone_m.group(2), "mm"))
            results.append(("stirrup_spacing", stir_zone_m.group(3), "mm"))
        else:
            stir_m = re.search(r"Stir(?:rups?)?\s+(\d+)\s*mm\s*@\s*(\d+)\s*mm", spec_text, re.IGNORECASE)
            if stir_m:
                results.append(("stirrup_diameter", stir_m.group(1), "mm"))
                results.append(("stirrup_spacing", stir_m.group(2), "mm"))
    elif mtype == "deck_slab":
        # e.g. "S1: 10mm@150mm EW"
        slab_m = re.search(r"(\d+)\s*mm\s*@\s*(\d+)\s*mm(?:\s+(EW|EACH\s+WAY))?", spec_text, re.IGNORECASE)
        if slab_m:
            results.append(("bottom_bar_diameter", slab_m.group(1), "mm"))
            results.append(("bottom_bar_spacing", slab_m.group(2), "mm"))
            if slab_m.group(3):
                results.append(("reinforcement_direction", "EW", None))
    elif mtype == "staircase":
        # Main Rebar / Dist Rebar: "12mm@150mm"
        rebar_m = re.search(r"(\d+)\s*mm\s*@\s*(\d+)\s*mm", spec_text, re.IGNORECASE)
        if rebar_m:
            if "dist" in col_header:
                results.append(("distribution_bar_diameter", rebar_m.group(1), "mm"))
                results.append(("distribution_bar_spacing", rebar_m.group(2), "mm"))
            else:
                results.append(("bottom_bar_diameter", rebar_m.group(1), "mm"))
                results.append(("bottom_bar_spacing", rebar_m.group(2), "mm"))
    return results


def _resolve_bbs_field_for_location(
    raw_field: str, location_text: str, member_type: str | None
) -> str:
    """Keep BBS bending dimensions distinct and route top/bottom bar locations accurately."""
    loc = location_text.lower()
    mtype = normalize_member_type(member_type)
    if raw_field in {"bend_a", "bend_b", "bend_c", "bend_d", "bbs_unit_weight", "bbs_total_weight"}:
        return raw_field

    is_top = "top" in loc
    if raw_field == "bbs_bar_diameter":
        return "top_bar_diameter" if is_top else "bottom_bar_diameter"
    if raw_field == "cut_length":
        return "top_cut_length" if is_top else "cut_length"
    if raw_field == "shape_code":
        return "top_shape_code" if is_top else "shape_code"
    if raw_field == "bar_mark":
        return "top_bar_mark" if is_top else "bar_mark"
    if raw_field == "bar_quantity" and mtype in {"beam", "longitudinal_girder", "cross_beam"}:
        return "top_bar_quantity" if is_top else "bottom_bar_quantity"
    return raw_field


def _rows_to_candidates(
    rows: list[list[object]], source_prefix: str
) -> tuple[list[CandidateExtraction], str, str]:
    """Parse worksheet rows into structured candidates, text, and detected worksheet type."""
    if not rows:
        return [], "", "general"

    header_idx = _find_header_row_idx(rows)
    headers = [_normalize_header(col) for col in rows[header_idx]]
    leading_rows_text = [
        ", ".join(str(c or "").strip() for c in row if c is not None and str(c).strip())
        for row in rows[: header_idx + 1]
        if any(c is not None and str(c).strip() for c in row)
    ]
    title_text = " | ".join(leading_rows_text[:header_idx])
    ws_type = _detect_worksheet_type(headers, source_prefix, title_text=title_text)
    text_lines: list[str] = list(leading_rows_text)

    if ws_type in {"non_design_matrix", "master_summary"}:
        for row in rows[header_idx + 1 :]:
            cleaned_cells = [str(c or "").strip() for c in row if c is not None and str(c).strip()]
            if cleaned_cells:
                text_lines.append(", ".join(cleaned_cells))
        return [], "\n".join(text_lines), ws_type

    header_set = set(headers)
    has_depth_col = "depth" in header_set or "depth_mm" in header_set
    has_span_col = "span" in header_set or "span_mm" in header_set
    has_thickness_col = "thickness" in header_set or "thickness_mm" in header_set

    id_col_candidates = ARCH_MEMBER_HEADERS if ws_type == "architectural_schedule" else MEMBER_HEADERS
    member_col_idx = next((idx for idx, h in enumerate(headers) if h in id_col_candidates), None)
    # In member schedules, "type" is often a group label (F1, B4, S1) rather than canonical member_type
    type_col_idx = next(
        (
            idx
            for idx, h in enumerate(headers)
            if h in (TYPE_HEADERS if ws_type not in {"footing_schedule", "beam_schedule", "slab_schedule"} else {"member_type", "member_subtype", "category", "element_type"})
        ),
        None,
    )
    column_id_col_idx = next((idx for idx, h in enumerate(headers) if h == "column_id"), None)
    location_col_idx = next((idx for idx, h in enumerate(headers) if h in {"location", "bar_description"}), None)
    note_col_indices = [idx for idx, h in enumerate(headers) if h in NOTE_HEADERS]
    reinf_spec_indices = [
        idx
        for idx, h in enumerate(headers)
        if h in {"reinforcement", "schedule_reinf_spec", "reinforcement_spec", "main_rebar", "dist_rebar"}
    ]
    json_reinf_col_idx = next((idx for idx, h in enumerate(headers) if h == "json_reinf_spec"), None)

    active_map = (
        BBS_HEADER_MAP
        if ws_type == "bar_bending_schedule"
        else (ARCH_HEADER_MAP if ws_type == "architectural_schedule" else STRUCTURAL_HEADER_MAP)
    )

    candidates: list[CandidateExtraction] = []
    last_member_id: str | None = None

    for row_num, row in enumerate(rows[header_idx + 1 :], start=header_idx + 2):
        if all(cell is None or str(cell).strip() == "" for cell in row):
            continue
        cleaned_cells = [str(c or "").strip() for c in row if c is not None and str(c).strip()]
        if not cleaned_cells:
            continue
        text_lines.append(", ".join(cleaned_cells))

        row_norm = {_normalize_header(c) for c in row if c is not None and str(c).strip()}
        if len(row_norm & ALL_KNOWN_HEADERS) >= 3:
            continue

        raw_member = (
            str(row[member_col_idx]).strip()
            if member_col_idx is not None and member_col_idx < len(row) and row[member_col_idx]
            else ""
        )
        if raw_member and not raw_member.lower().startswith(("total", "sub-total", "page", "drg", "client")):
            last_member_id = raw_member
        member_id = (raw_member or last_member_id or "").strip().upper() or None

        raw_member_type = (
            str(row[type_col_idx]).strip()
            if type_col_idx is not None and type_col_idx < len(row) and row[type_col_idx]
            else None
        )
        norm_explicit = normalize_member_type(raw_member_type) if raw_member_type else "unknown"
        ws_inferred = _infer_member_type(member_id, source_prefix, ws_type)
        member_type = (
            ws_inferred
            if ws_type in {"architectural_schedule", "staircase_schedule", "column_schedule", "beam_schedule", "footing_schedule", "slab_schedule"} and ws_inferred
            else (
                norm_explicit
                if raw_member_type and norm_explicit != "unknown"
                else (ws_inferred or raw_member_type)
            )
        )

        row_notes_list = [
            str(row[i]).strip()
            for i in note_col_indices
            if i < len(row) and row[i] is not None and str(row[i]).strip()
        ]
        row_notes = " | ".join(row_notes_list)
        if (
            json_reinf_col_idx is not None
            and json_reinf_col_idx < len(row)
            and row[json_reinf_col_idx]
            and "REQUIRES_ENGINEER_REVIEW" in row_notes.upper()
        ):
            row_notes = f"{row_notes} | CONFLICT: json_reinf_spec={str(row[json_reinf_col_idx]).strip()}"

        loc_val = (
            str(row[location_col_idx]).strip()
            if location_col_idx is not None and location_col_idx < len(row) and row[location_col_idx]
            else ""
        )

        # Preserve explicit column-to-footing relationship from footing schedule
        if (
            ws_type == "footing_schedule"
            and column_id_col_idx is not None
            and column_id_col_idx < len(row)
            and not _is_placeholder_cell(row[column_id_col_idx])
            and member_id
        ):
            col_grid = str(row[column_id_col_idx]).strip().upper()
            candidates.append(
                CandidateExtraction(
                    member_id=f"SCOPE:REL:{col_grid}",
                    member_type="unknown",
                    field_name="footing_assignment",
                    field_value=member_id,
                    unit=None,
                    source_reference=f"{source_prefix}:row={row_num}:col=column_id",
                    original_text=f"column_id={col_grid} -> footing={member_id}",
                    extraction_method="deterministic_parser",
                    confidence=1.0,
                    is_inferred=False,
                )
            )

        for col_idx, header in enumerate(headers):
            if col_idx >= len(row) or header not in active_map:
                continue
            val = row[col_idx]
            if _is_placeholder_cell(val):
                continue

            raw_canonical, default_unit = active_map[header]
            if ws_type == "bar_bending_schedule":
                canonical_field = _resolve_bbs_field_for_location(raw_canonical, loc_val, member_type)
            elif ws_type == "architectural_schedule":
                canonical_field = raw_canonical
            else:
                resolved = _resolve_structural_field(
                    raw_canonical,
                    member_type,
                    has_depth_col=has_depth_col,
                    has_span_col=has_span_col,
                    has_thickness_col=has_thickness_col,
                    header_name=header,
                )
                if resolved is None:
                    continue
                canonical_field = resolved

            orig_parts = [f"{header}={str(val).strip()}"]
            if loc_val:
                orig_parts.append(f"location={loc_val}")
            if raw_member_type:
                orig_parts.append(f"type={raw_member_type}")
            if row_notes and row_notes.upper() not in {"OK", "OK_PARTIAL_COVERAGE", "VERIFIED", "VERIFIED_WITH_MISSING_DATA", "VERIFIED_WITH_INCOMPLETE_BBS"}:
                orig_parts.append(row_notes)

            candidates.append(
                CandidateExtraction(
                    member_id=member_id,
                    member_type=member_type,
                    field_name=canonical_field,
                    field_value=str(val).strip(),
                    unit=default_unit,
                    source_reference=f"{source_prefix}:row={row_num}:col={header}",
                    original_text=" | ".join(orig_parts),
                    extraction_method="deterministic_parser",
                    confidence=1.0,
                    is_inferred=False,
                )
            )

        # Parse inline structured reinforcement schedule columns (beams/slabs/staircases)
        if ws_type not in {"bar_bending_schedule", "architectural_schedule"} and member_id and member_type:
            for idx in reinf_spec_indices:
                if idx < len(row) and not _is_placeholder_cell(row[idx]):
                    spec_str = str(row[idx]).strip()
                    hdr_name = headers[idx]
                    parsed_specs = _parse_inline_rebar_specs(
                        spec_str, member_type, source_prefix, row_num, hdr_name
                    )
                    for fname, fval, funit in parsed_specs:
                        orig = f"{hdr_name}={spec_str}"
                        if "CONFLICT:" in row_notes.upper() or "REQUIRES_ENGINEER_REVIEW" in row_notes.upper():
                            orig = f"{orig} | {row_notes}"
                        candidates.append(
                            CandidateExtraction(
                                member_id=member_id,
                                member_type=member_type,
                                field_name=fname,
                                field_value=fval,
                                unit=funit,
                                source_reference=f"{source_prefix}:row={row_num}:col={hdr_name}",
                                original_text=orig,
                                extraction_method="deterministic_parser",
                                confidence=0.98,
                                is_inferred=False,
                            )
                        )

    return candidates, "\n".join(text_lines), ws_type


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
    ) -> tuple[dict[str, int], list[str], list[DocumentChunkPayload], list[CandidateExtraction], set[str]]:
        sheets_meta: dict[str, int] = {}
        all_text: list[str] = []
        chunks: list[DocumentChunkPayload] = []
        candidates: list[CandidateExtraction] = []
        ws_types: set[str] = set()

        wb = openpyxl.load_workbook(xlsx_path, data_only=True, read_only=True)
        try:
            for sheet_name in wb.sheetnames:
                ws = wb[sheet_name]
                rows = [list(r) for r in ws.iter_rows(values_only=True)]
                sheets_meta[sheet_name] = len(rows)
                sheet_cands, sheet_text, ws_type = _rows_to_candidates(
                    rows, f"{filename}!{sheet_name}"
                )
                ws_types.add(ws_type)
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
        return sheets_meta, all_text, chunks, candidates, ws_types

    def process(self, file_path: Path, filename: str) -> ParsedDocumentResult:
        ext = file_path.suffix.lower()
        chunks: list[DocumentChunkPayload] = []
        candidates: list[CandidateExtraction] = []
        sheets_meta: dict[str, int] = {}
        all_text: list[str] = []
        ws_types: set[str] = set()
        warnings: list[str] = []

        if ext == ".xlsx":
            sheets_meta, all_text, chunks, candidates, ws_types = self._parse_xlsx(
                file_path, filename
            )
            parser = "openpyxl"
        else:
            try:
                excel_sheets = pd.read_excel(file_path, sheet_name=None)
                for sheet_name, df in excel_sheets.items():
                    rows = [list(df.columns)] + df.where(pd.notna(df), None).values.tolist()
                    sheets_meta[str(sheet_name)] = len(rows)
                    sheet_cands, sheet_text, ws_type = _rows_to_candidates(
                        rows, f"{filename}!{sheet_name}"
                    )
                    ws_types.add(ws_type)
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
                        sheets_meta, all_text, chunks, candidates, ws_types = self._parse_xlsx(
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
        if "non_design_matrix" in ws_types or "test_case_matrix" in filename.lower():
            category_hint = "non_design_reference"
        elif "architectural_schedule" in ws_types:
            category_hint = "architectural_drawing"
        elif "bar_bending_schedule" in ws_types:
            category_hint = "bar_bending_schedule"
        else:
            category_hint = "spreadsheet"
        return ParsedDocumentResult(
            parser_used=parser,
            support_level="full",
            processing_status="parsed",
            category_hint=category_hint,
            extracted_text=combined_text,
            chunks=chunks,
            structured_candidates=candidates,
            metadata={
                "sheets": sheets_meta,
                "candidate_count": len(candidates),
                "worksheet_types": sorted(ws_types),
            },
            warnings=warnings,
        )


class CSVProcessor(DocumentProcessor):
    def process(self, file_path: Path, filename: str) -> ParsedDocumentResult:
        with file_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
            rows = list(csv.reader(f))

        candidates, text, ws_type = _rows_to_candidates(rows, filename)
        chunks = [DocumentChunkPayload(source_reference=filename, content=text)] if text else []
        if ws_type == "non_design_matrix" or "test_case_matrix" in filename.lower():
            cat_hint = "non_design_reference"
        elif ws_type == "architectural_schedule":
            cat_hint = "architectural_drawing"
        elif ws_type == "bar_bending_schedule":
            cat_hint = "bar_bending_schedule"
        else:
            cat_hint = "spreadsheet"
        return ParsedDocumentResult(
            parser_used="csv_stdlib",
            support_level="full",
            processing_status="parsed",
            category_hint=cat_hint,
            extracted_text=text,
            chunks=chunks,
            structured_candidates=candidates,
            metadata={
                "row_count": len(rows),
                "candidate_count": len(candidates),
                "worksheet_type": ws_type,
            },
        )
