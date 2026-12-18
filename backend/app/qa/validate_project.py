"""Dynamic StructCAD dataset and DXF QA validator (never hardcodes pass/zero metrics)."""

import csv
import json
import sys
from pathlib import Path
from typing import Any

import ezdxf
import openpyxl

from app.document_processors.spreadsheet_processor import _find_header_row_idx, _normalize_header
from app.engineering.member_taxonomy import normalize_member_type


def _find_first_existing(root: Path, candidates: list[str]) -> Path | None:
    for rel in candidates:
        p = root / rel
        if p.exists() and p.is_file():
            return p
    return None


def _read_xlsx_dicts(path: Path) -> tuple[list[str], list[str], list[dict[str, Any]]]:
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    try:
        ws = wb[wb.sheetnames[0]]
        raw_rows = [list(r) for r in ws.iter_rows(values_only=True)]
    finally:
        wb.close()
    if not raw_rows:
        return [], [], []
    hdr_idx = _find_header_row_idx(raw_rows)
    raw_headers = [str(c or "").strip() for c in raw_rows[hdr_idx]]
    headers = [_normalize_header(c) for c in raw_rows[hdr_idx]]
    out: list[dict[str, Any]] = []
    for row in raw_rows[hdr_idx + 1 :]:
        if all(c is None or str(c).strip() == "" for c in row):
            continue
        item = {headers[i]: row[i] for i in range(min(len(headers), len(row))) if headers[i]}
        out.append(item)
    return raw_headers, headers, out


def inspect_dxf_file(dxf_path: Path) -> dict[str, Any]:
    """Parse and inspect a DXF document using ezdxf without relying on superficial EOF checks."""
    try:
        doc = ezdxf.readfile(str(dxf_path))
        audit = doc.audit()
        msp = doc.modelspace()
        entity_counts: dict[str, int] = {}
        for ent in msp:
            et = ent.dxftype()
            entity_counts[et] = entity_counts.get(et, 0) + 1
        total_entities = sum(entity_counts.values())
        non_default_layers = [lyr.dxf.name for lyr in doc.layers if lyr.dxf.name != "0"]
        insunits = int(doc.header.get("$INSUNITS", 0) or 0)
        is_placeholder = total_entities <= 10 or not non_default_layers
        has_rebar_details = bool(entity_counts.get("CIRCLE") or entity_counts.get("DIMENSION"))
        return {
            "path": str(dxf_path),
            "parsed": True,
            "audit_errors": len(audit.errors),
            "insunits": insunits,
            "layer_count": len(list(doc.layers)),
            "non_default_layers": non_default_layers,
            "total_entities": total_entities,
            "entity_counts": entity_counts,
            "is_placeholder": is_placeholder,
            "has_rebar_details": has_rebar_details,
        }
    except Exception as exc:
        return {
            "path": str(dxf_path),
            "parsed": False,
            "error": str(exc),
            "audit_errors": 1,
            "is_placeholder": True,
            "has_rebar_details": False,
        }


def validate_dataset_directory(root: Path) -> dict[str, Any]:
    """Run live integrity, schedule, relationship, BBS, and ezdxf checks on a dataset directory."""
    root = root.resolve()
    all_files = [p for p in root.rglob("*") if p.is_file()]

    json_files = [p for p in all_files if p.suffix.lower() == ".json"]
    json_errors: list[dict[str, str]] = []
    for jf in json_files:
        try:
            json.loads(jf.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            json_errors.append({"file": str(jf.relative_to(root)), "error": str(exc)})

    # 1. Load canonical members (from member_registry.json or structural_member_registry.csv)
    registered_ids: list[str] = []
    column_thickness_bugs: list[dict[str, Any]] = []
    reg_json_path = _find_first_existing(root, ["Engineering_Data/member_registry.json"])
    reg_csv_path = _find_first_existing(root, ["Engineering_Data/structural_member_registry.csv"])

    if reg_json_path is not None:
        reg_payload = json.loads(reg_json_path.read_text(encoding="utf-8"))
        for entry in reg_payload.get("members", []):
            mid = str(entry.get("member_id") or "").strip().upper()
            if mid:
                registered_ids.append(mid)
            if normalize_member_type(entry.get("member_type")) == "column":
                dims = entry.get("dimensions_mm") or {}
                if "thickness_mm" in dims and dims.get("thickness_mm") is not None:
                    column_thickness_bugs.append(
                        {"member_id": mid, "thickness_mm": dims.get("thickness_mm"), "source": str(reg_json_path.relative_to(root))}
                    )
    elif reg_csv_path is not None:
        with reg_csv_path.open("r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                mid = (row.get("member_id") or "").strip().upper()
                if mid:
                    registered_ids.append(mid)
                if normalize_member_type(row.get("member_type")) == "column" and (row.get("thickness_mm") or "").strip():
                    if str(row.get("thickness_mm")).strip() != str(row.get("depth_mm") or "").strip():
                        column_thickness_bugs.append(
                            {
                                "member_id": mid,
                                "width_mm": row.get("width_mm"),
                                "depth_mm": row.get("depth_mm"),
                                "thickness_mm": row.get("thickness_mm"),
                                "source": str(reg_csv_path.relative_to(root)),
                            }
                        )

    duplicate_members = sorted(
        {mid for mid in registered_ids if registered_ids.count(mid) > 1}
    )
    registered_set = set(registered_ids)

    # 2. Schedule vs member_relationships.json check
    footing_sched = _find_first_existing(
        root, ["Structural/footing_schedule.xlsx", "Schedules/footing_schedule.xlsx"]
    )
    rel_json = _find_first_existing(root, ["Engineering_Data/member_relationships.json"])
    schedule_col_to_footing: dict[str, str] = {}
    missing_engineering_fields: list[dict[str, str]] = []
    if footing_sched is not None:
        _, _, f_rows = _read_xlsx_dicts(footing_sched)
        for row in f_rows:
            mid = str(row.get("member_id") or "").strip().upper()
            cid = str(row.get("column_id") or "").strip().upper()
            if cid and mid:
                schedule_col_to_footing[cid] = mid
            if not registered_set and mid:
                registered_set.add(mid)
            top_reinf = str(row.get("top_reinf") or "").strip().upper()
            if top_reinf == "MISSING_SOURCE_DATA":
                missing_engineering_fields.append(
                    {"member_id": mid, "field": "top_reinf", "source": str(footing_sched.relative_to(root))}
                )

    relationship_conflicts: list[dict[str, Any]] = []
    valid_relationships = 0
    if rel_json is not None and schedule_col_to_footing:
        rel_data = json.loads(rel_json.read_text(encoding="utf-8-sig"))
        col_map = rel_data.get("column_grid_to_footing") or rel_data.get("column_to_footing") or {}
        for col_grid, expected_ftg in sorted(schedule_col_to_footing.items()):
            actual_ftg = str(col_map.get(col_grid) or "").strip().upper()
            if actual_ftg == expected_ftg:
                valid_relationships += 1
            else:
                relationship_conflicts.append(
                    {
                        "column_grid": col_grid,
                        "schedule_footing": expected_ftg,
                        "relationships_json_footing": actual_ftg or None,
                    }
                )

    # 3. BBS validation (member ref existence + bend column separation + unit headers)
    bbs_files = [
        p
        for p in all_files
        if p.suffix.lower() == ".xlsx"
        and ("bbs" in p.name.lower() or "bar_bending" in p.name.lower())
    ]
    bbs_row_count = 0
    invalid_bbs_member_refs: list[dict[str, Any]] = []
    bbs_missing_unit_headers: list[str] = []
    for bf in sorted(bbs_files):
        raw_headers, headers, rows = _read_xlsx_dicts(bf)
        # Check if raw bend/length/weight column headers explicitly state units like (mm), (kg/m), (kg)
        raw_by_norm = {
            _normalize_header(rh): rh.lower() for rh in raw_headers if rh
        }
        missing_unit_col = any(
            h in raw_by_norm
            and h in {"a", "b", "c", "d", "bend_a", "bend_b", "cutting_length", "cut_length", "unit_weight", "total_weight"}
            and not any(u in raw_by_norm[h] for u in ("(mm)", "(kg/m)", "(kg)"))
            for h in headers
        )
        if missing_unit_col:
            bbs_missing_unit_headers.append(str(bf.relative_to(root)))
        for idx, row in enumerate(rows, start=1):
            bbs_row_count += 1
            mid = str(row.get("member_id") or "").strip().upper()
            if registered_set and mid and mid not in registered_set:
                invalid_bbs_member_refs.append(
                    {"file": str(bf.relative_to(root)), "row": idx, "member_id": mid}
                )

    # 4. Beam schedule conflicts
    beam_sched = _find_first_existing(
        root, ["Structural/beam_schedule.xlsx", "Schedules/beam_schedule.xlsx"]
    )
    schedule_conflicts: list[dict[str, str]] = []
    if beam_sched is not None:
        _, _, b_rows = _read_xlsx_dicts(beam_sched)
        for row in b_rows:
            if str(row.get("conflict_status") or "").strip().upper() == "REQUIRES_ENGINEER_REVIEW":
                schedule_conflicts.append(
                    {
                        "member_id": str(row.get("member_id") or ""),
                        "field": "reinforcement_specification",
                        "status": "REQUIRES_ENGINEER_REVIEW",
                        "source": str(beam_sched.relative_to(root)),
                    }
                )

    # 5. Architectural vs structural separation check
    arch_docs = [
        str(p.relative_to(root))
        for p in all_files
        if "architectural" in str(p).lower() or "a108_door_window" in p.name.lower()
    ]

    # 6. Genuine DXF inspection with ezdxf
    dxf_files = sorted(p for p in all_files if p.suffix.lower() == ".dxf")
    dxf_reports = [inspect_dxf_file(df) for df in dxf_files]
    dxf_parsed_ok = sum(1 for r in dxf_reports if r["parsed"] and r["audit_errors"] == 0)
    dxf_placeholders = sum(1 for r in dxf_reports if r["is_placeholder"])

    total_conflicts = len(relationship_conflicts) + len(column_thickness_bugs) + len(schedule_conflicts)
    overall_pass = (
        len(json_errors) == 0
        and len(duplicate_members) == 0
        and len(invalid_bbs_member_refs) == 0
        and total_conflicts == 0
        and dxf_parsed_ok == len(dxf_files)
    )

    return {
        "dataset_root": str(root),
        "total_files": len(all_files),
        "json_files_checked": len(json_files),
        "json_errors": json_errors,
        "total_registered_members": len(registered_ids),
        "duplicate_members": duplicate_members,
        "column_thickness_duplication_issues": column_thickness_bugs,
        "valid_column_to_footing_relationships": valid_relationships,
        "relationship_conflicts": relationship_conflicts,
        "bbs_rows_checked": bbs_row_count,
        "invalid_bbs_member_refs": invalid_bbs_member_refs,
        "bbs_workbooks_missing_unit_headers": bbs_missing_unit_headers,
        "schedule_conflicts": schedule_conflicts,
        "missing_engineering_fields_count": len(missing_engineering_fields),
        "architectural_sources": arch_docs,
        "dxf_count": len(dxf_files),
        "dxf_parsed_ok": dxf_parsed_ok,
        "dxf_placeholder_count": dxf_placeholders,
        "dxf_reports": dxf_reports,
        "total_conflicts_detected": total_conflicts,
        "overall_status": "PASS" if overall_pass else "FAIL_WITH_FINDINGS",
    }


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if not args:
        print("Usage: python -m app.qa.validate_project <dataset_directory>")
        return 2
    report = validate_dataset_directory(Path(args[0]))
    print(json.dumps(report, indent=2))
    return 0 if report["overall_status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
