from collections import defaultdict
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.engineering import ExtractedRecord, MissingInformation, ValidationResult
from app.models.project import Document

TASK_REQUIRED_FIELDS: dict[str, list[tuple[str, str]]] = {
    "footing_reinforcement_detail": [
        ("width", "Footing plan width (mm) is required."),
        ("length", "Footing plan length (mm) is required."),
        ("thickness", "Footing depth/thickness (mm) is required."),
        ("clear_cover", "Concrete clear cover (mm) is required for reinforcement detailing."),
        ("bottom_bar_diameter", "Bottom mesh bar diameter (mm) is required."),
        ("bottom_bar_spacing", "Bottom mesh bar spacing (mm) is required."),
    ],
    "beam_reinforcement_detail": [
        ("width", "Beam web width (mm) is required."),
        ("thickness", "Beam overall depth (mm) is required."),
        ("length", "Beam clear span / length (mm) is required."),
        ("clear_cover", "Beam clear cover (mm) is required."),
        ("bottom_bar_diameter", "Bottom longitudinal bar diameter (mm) is required."),
        ("bottom_bar_quantity", "Bottom longitudinal bar quantity is required."),
        ("top_bar_diameter", "Top longitudinal bar diameter (mm) is required."),
        ("top_bar_quantity", "Top longitudinal bar quantity is required."),
        ("stirrup_diameter", "Beam stirrup diameter (mm) is required."),
        ("stirrup_spacing", "Beam stirrup spacing (mm) is required."),
    ],
    "column_reinforcement_detail": [
        ("width", "Column section width (mm) is required."),
        ("length", "Column section depth (mm) is required."),
        ("clear_cover", "Column clear cover (mm) is required."),
        ("bottom_bar_diameter", "Longitudinal bar diameter (mm) is required."),
        ("bar_quantity", "Longitudinal bar count (>= 4) is required."),
        ("tie_diameter", "Column tie/stirrup diameter (mm) is required."),
        ("tie_spacing", "Column tie/stirrup spacing (mm) is required."),
    ],
    "architectural_plan_review": [
        ("width", "Plan width dimension is required."),
        ("length", "Plan length dimension is required."),
    ],
}

STANDARD_BAR_DIAMETERS_MM = {6.0, 8.0, 10.0, 12.0, 16.0, 20.0, 25.0, 28.0, 32.0, 36.0, 40.0}
MULTI_VALUE_SCHEDULE_FIELDS = {
    "bar_mark",
    "cut_length",
    "bar_quantity",
    "bars_per_member",
    "shape_code",
}
ELIGIBLE_VERIFICATION_STATUSES = {"verified"}


def _to_mm(value_str: str | None, unit: str | None) -> float | None:
    if value_str is None:
        return None
    try:
        val = float(str(value_str).strip())
    except ValueError:
        return None
    u = (unit or "mm").strip().lower()
    if u == "m":
        return val * 1000.0
    if u == "cm":
        return val * 10.0
    if u == "in":
        return val * 25.4
    if u == "ft":
        return val * 304.8
    if u in {"mm", "nos", ""}:
        return val
    return None


def _is_field_required_for_task(field_name: str, task_type: str) -> bool:
    return any(req == field_name for req, _ in TASK_REQUIRED_FIELDS.get(task_type, []))


def _evaluate_member_records(
    *,
    member_id: str,
    task_type: str,
    fields_map: dict[str, list[ExtractedRecord]],
    required_specs: list[tuple[str, str]],
) -> dict[str, Any]:
    """Evaluate missing fields, cross-doc conflicts, and engineering bounds for one member."""
    missing_items: list[dict[str, str]] = []
    available_fields: set[str] = set()
    conflicts: list[dict[str, Any]] = []
    failed_rules: list[dict[str, str]] = []

    for req_field, desc in required_specs:
        recs = fields_map.get(req_field, [])
        if not recs:
            missing_items.append({"field_name": req_field, "description": desc})
        else:
            available_fields.add(req_field)

    # Cross-document conflict detection (skip multi-row BBS schedule line items)
    for fname, recs in fields_map.items():
        if fname in MULTI_VALUE_SCHEDULE_FIELDS:
            continue
        normalized_vals = set()
        for r in recs:
            mm_val = (
                _to_mm(r.field_value, r.unit)
                if fname not in {"concrete_grade", "steel_grade", "bar_mark", "tie_configuration"}
                else None
            )
            normalized_vals.add(
                str(round(mm_val, 3)) if mm_val is not None else str(r.field_value).strip().upper()
            )
        if len(normalized_vals) > 1 or any(r.verification_status == "conflicting" for r in recs):
            conflicts.append(
                {
                    "field_name": fname,
                    "message": (
                        f"Conflicting values found for {member_id}.{fname}: "
                        + ", ".join(
                            f"{r.field_value} {r.unit or ''} ({r.source_reference or 'unknown'})"
                            for r in recs
                        )
                    ),
                    "values": [
                        {
                            "record_id": r.id,
                            "value": r.field_value,
                            "unit": r.unit,
                            "source": r.source_reference,
                        }
                        for r in recs
                    ],
                }
            )

    # Deterministic engineering sanity bounds
    dims_mm: dict[str, float] = {}
    for dim_name in ("width", "length", "thickness", "clear_cover"):
        if dim_name in fields_map:
            rec = fields_map[dim_name][0]
            mm_val = _to_mm(rec.field_value, rec.unit)
            if mm_val is None or mm_val <= 0:
                failed_rules.append(
                    {
                        "rule_code": "POSITIVE_DIMENSION_CHECK",
                        "message": f"{member_id}.{dim_name} must be a positive numeric dimension (got '{rec.field_value}').",
                    }
                )
            else:
                dims_mm[dim_name] = mm_val

    if "clear_cover" in dims_mm:
        cover = dims_mm["clear_cover"]
        if cover < 20.0:
            failed_rules.append(
                {
                    "rule_code": "MIN_COVER_CHECK",
                    "message": f"{member_id}.clear_cover ({cover} mm) is below minimum structural cover (20 mm).",
                }
            )
        elif "thickness" in dims_mm and cover >= dims_mm["thickness"] / 2.0:
            failed_rules.append(
                {
                    "rule_code": "COVER_DEPTH_RATIO",
                    "message": f"{member_id}.clear_cover ({cover} mm) exceeds half the member thickness ({dims_mm['thickness']} mm).",
                }
            )
        elif "width" in dims_mm and cover >= dims_mm["width"] / 2.0:
            failed_rules.append(
                {
                    "rule_code": "COVER_WIDTH_RATIO",
                    "message": f"{member_id}.clear_cover ({cover} mm) exceeds half the member width ({dims_mm['width']} mm).",
                }
            )

    for dia_field in ("bottom_bar_diameter", "top_bar_diameter", "stirrup_diameter", "tie_diameter"):
        if dia_field in fields_map:
            rec = fields_map[dia_field][0]
            dia_val = _to_mm(rec.field_value, "mm")
            if dia_val is None or dia_val not in STANDARD_BAR_DIAMETERS_MM:
                failed_rules.append(
                    {
                        "rule_code": "STANDARD_REBAR_DIAMETER",
                        "message": f"{member_id}.{dia_field} ({rec.field_value}) is not a standard metric rebar size.",
                    }
                )

    for sp_field in (
        "bottom_bar_spacing",
        "top_bar_spacing",
        "stirrup_spacing",
        "tie_spacing",
        "stirrup_left_spacing",
        "stirrup_right_spacing",
    ):
        if sp_field in fields_map:
            rec = fields_map[sp_field][0]
            sp_val = _to_mm(rec.field_value, rec.unit)
            if sp_val is None or sp_val < 50.0 or sp_val > 450.0:
                failed_rules.append(
                    {
                        "rule_code": "BAR_SPACING_BOUNDS",
                        "message": f"{member_id}.{sp_field} ({sp_val} mm) is outside valid detailing range [50, 450] mm.",
                    }
                )

    if task_type == "column_reinforcement_detail" and "bar_quantity" in fields_map:
        rec = fields_map["bar_quantity"][0]
        qty_val = _to_mm(rec.field_value, "nos")
        if qty_val is None or qty_val < 4 or qty_val != int(qty_val):
            failed_rules.append(
                {
                    "rule_code": "COLUMN_BAR_COUNT_CHECK",
                    "message": f"{member_id}.bar_quantity ({rec.field_value}) must be an integer >= 4 for a rectangular column.",
                }
            )

    if task_type == "beam_reinforcement_detail":
        for qty_field in ("bottom_bar_quantity", "top_bar_quantity"):
            if qty_field in fields_map:
                rec = fields_map[qty_field][0]
                qty_val = _to_mm(rec.field_value, "nos")
                if qty_val is None or qty_val < 2 or qty_val != int(qty_val):
                    failed_rules.append(
                        {
                            "rule_code": "BEAM_BAR_COUNT_CHECK",
                            "message": f"{member_id}.{qty_field} ({rec.field_value}) must be an integer >= 2 for a beam.",
                        }
                    )

    return {
        "missing_items": missing_items,
        "available_fields": available_fields,
        "conflicts": conflicts,
        "failed_rules": failed_rules,
    }


async def check_member_cad_eligibility(
    db: AsyncSession,
    *,
    project_id: str,
    owner_id: str,
    member_id: str,
    drawing_type: str,
) -> dict[str, Any]:
    """Backend-enforced CAD generation eligibility gate for a specific member and drawing type."""
    target_member = member_id.strip().upper()
    docs = (
        await db.scalars(
            select(Document).where(
                Document.project_id == project_id,
                Document.owner_id == owner_id,
            )
        )
    ).all()
    all_records = (
        await db.scalars(
            select(ExtractedRecord).where(
                ExtractedRecord.project_id == project_id,
                ExtractedRecord.owner_id == owner_id,
                ExtractedRecord.verification_status != "rejected",
            )
        )
    ).all()

    doc_categories = {d.category for d in docs}
    required_specs = TASK_REQUIRED_FIELDS.get(
        drawing_type, TASK_REQUIRED_FIELDS["footing_reinforcement_detail"]
    )
    required_names = [f for f, _ in required_specs]

    if not docs and not all_records:
        return {
            "eligible": False,
            "status": "GENERATION_BLOCKED",
            "member_id": target_member,
            "drawing_type": drawing_type,
            "reasons": ["No processed documents or verified structural records exist for this project."],
            "missing_fields": [{"field_name": f, "description": d} for f, d in required_specs],
            "unverified_fields": [],
            "conflicts": [],
            "failed_rules": [],
            "verified_fields": {},
            "source_documents": [],
        }

    if (
        drawing_type != "architectural_plan_review"
        and doc_categories == {"architectural_drawing"}
        and not any(r.field_name == "bottom_bar_diameter" and r.field_value for r in all_records)
    ):
        return {
            "eligible": False,
            "status": "GENERATION_BLOCKED",
            "member_id": target_member,
            "drawing_type": drawing_type,
            "reasons": [
                "Only architectural drawings are present without structural/reinforcement inputs."
            ],
            "missing_fields": [],
            "unverified_fields": [],
            "conflicts": [],
            "failed_rules": [
                {
                    "rule_code": "INPUT_SUFFICIENCY_GUARD",
                    "message": "Architectural drawings alone are insufficient for reinforcement detailing.",
                }
            ],
            "verified_fields": {},
            "source_documents": [],
        }

    # Filter records relevant to target_member (plus project-wide records where member_id is None)
    # Member-specific records take precedence over project-wide records for the same field_name.
    member_specific: dict[str, list[ExtractedRecord]] = defaultdict(list)
    project_wide: dict[str, list[ExtractedRecord]] = defaultdict(list)
    for rec in all_records:
        if rec.field_value is None or str(rec.field_value).strip() == "":
            continue
        if rec.member_id and rec.member_id.strip().upper() == target_member:
            member_specific[rec.field_name].append(rec)
        elif rec.member_id is None:
            project_wide[rec.field_name].append(rec)

    fields_map: dict[str, list[ExtractedRecord]] = {}
    for fname in set(member_specific) | set(project_wide):
        fields_map[fname] = member_specific[fname] if member_specific.get(fname) else project_wide[fname]

    eval_res = _evaluate_member_records(
        member_id=target_member,
        task_type=drawing_type,
        fields_map=fields_map,
        required_specs=required_specs,
    )

    # Strict verification gate: required fields (and any member fields used in CAD) must be verified
    unverified_fields: list[dict[str, Any]] = []
    verified_fields: dict[str, ExtractedRecord] = {}
    verified_multi: dict[str, list[ExtractedRecord]] = defaultdict(list)

    for fname, recs in fields_map.items():
        verified_list = [r for r in recs if r.verification_status in ELIGIBLE_VERIFICATION_STATUSES]
        if verified_list:
            verified_fields[fname] = verified_list[0]
            verified_multi[fname] = verified_list
        elif fname in required_names:
            unverified_fields.append(
                {
                    "field_name": fname,
                    "record_id": recs[0].id,
                    "value": recs[0].field_value,
                    "verification_status": recs[0].verification_status,
                    "extraction_method": recs[0].extraction_method,
                    "source_reference": recs[0].source_reference,
                }
            )
        else:
            # Optional field exists on member, but is unverified/manual-unreviewed: flag as needing review
            unverified_fields.append(
                {
                    "field_name": fname,
                    "record_id": recs[0].id,
                    "value": recs[0].field_value,
                    "verification_status": recs[0].verification_status,
                    "extraction_method": recs[0].extraction_method,
                    "source_reference": recs[0].source_reference,
                }
            )

    reasons: list[str] = []
    if eval_res["conflicts"]:
        reasons.append(f"{len(eval_res['conflicts'])} unresolved conflict(s) for {target_member}.")
    if eval_res["failed_rules"]:
        reasons.extend(r["message"] for r in eval_res["failed_rules"])
    if eval_res["missing_items"]:
        reasons.append(
            "Missing required fields: "
            + ", ".join(m["field_name"] for m in eval_res["missing_items"])
        )
    if unverified_fields:
        reasons.append(
            "Unverified / review-pending fields: "
            + ", ".join(u["field_name"] for u in unverified_fields)
        )

    if eval_res["conflicts"]:
        gate_status = "CONFLICTING_DATA"
    elif eval_res["failed_rules"]:
        gate_status = "GENERATION_BLOCKED"
    elif eval_res["missing_items"]:
        gate_status = "INCOMPLETE"
    elif unverified_fields:
        gate_status = "NEEDS_REVIEW"
    else:
        gate_status = "CAD_READY"

    source_docs = sorted(
        {
            r.source_reference
            for r in verified_fields.values()
            if r.source_reference
        }
    )

    return {
        "eligible": gate_status == "CAD_READY",
        "status": gate_status,
        "member_id": target_member,
        "drawing_type": drawing_type,
        "reasons": reasons,
        "missing_fields": eval_res["missing_items"],
        "unverified_fields": unverified_fields,
        "conflicts": eval_res["conflicts"],
        "failed_rules": eval_res["failed_rules"],
        "verified_fields": verified_fields,
        "verified_multi": dict(verified_multi),
        "source_documents": source_docs,
    }


async def run_deterministic_validation(
    db: AsyncSession,
    *,
    project_id: str,
    owner_id: str,
    task_type: str,
) -> dict[str, Any]:
    """Run deterministic completeness, conflict, and engineering bounds validation."""
    docs = (
        await db.scalars(
            select(Document).where(
                Document.project_id == project_id,
                Document.owner_id == owner_id,
            )
        )
    ).all()
    records = (
        await db.scalars(
            select(ExtractedRecord).where(
                ExtractedRecord.project_id == project_id,
                ExtractedRecord.owner_id == owner_id,
                ExtractedRecord.verification_status != "rejected",
            )
        )
    ).all()

    await db.execute(
        delete(MissingInformation).where(
            MissingInformation.project_id == project_id,
            MissingInformation.owner_id == owner_id,
            MissingInformation.task_type == task_type,
        )
    )
    await db.execute(
        delete(ValidationResult).where(
            ValidationResult.project_id == project_id,
            ValidationResult.owner_id == owner_id,
            ValidationResult.task_type == task_type,
        )
    )

    required_specs = TASK_REQUIRED_FIELDS.get(
        task_type, TASK_REQUIRED_FIELDS["footing_reinforcement_detail"]
    )
    required_fields = [f for f, _ in required_specs]

    doc_categories = {d.category for d in docs}
    validation_rows: list[ValidationResult] = []
    missing_rows: list[MissingInformation] = []

    if (
        task_type != "architectural_plan_review"
        and doc_categories == {"architectural_drawing"}
        and not any(r.field_name == "bottom_bar_diameter" and r.field_value for r in records)
    ):
        validation_rows.append(
            ValidationResult(
                project_id=project_id,
                owner_id=owner_id,
                task_type=task_type,
                member_id=None,
                rule_code="INPUT_SUFFICIENCY_GUARD",
                status="failed",
                message=(
                    "Only architectural drawings are present without structural/reinforcement inputs. "
                    "Architectural drawings alone are insufficient for reinforcement detailing."
                ),
            )
        )

    by_member: dict[str, dict[str, list[ExtractedRecord]]] = defaultdict(lambda: defaultdict(list))
    for rec in records:
        if rec.field_value is None or str(rec.field_value).strip() == "":
            continue
        m_key = (rec.member_id or "PROJECT").upper()
        by_member[m_key][rec.field_name].append(rec)

    if not by_member:
        by_member["DEFAULT"] = defaultdict(list)

    conflict_count = 0
    failed_bounds = 0
    unverified_count = sum(
        1
        for r in records
        if r.verification_status not in ELIGIBLE_VERIFICATION_STATUSES or r.is_inferred
    )
    available_fields: set[str] = set()

    for member_id, fields_map in by_member.items():
        eval_res = _evaluate_member_records(
            member_id=member_id,
            task_type=task_type,
            fields_map=fields_map,
            required_specs=required_specs,
        )
        available_fields |= eval_res["available_fields"]

        for missing in eval_res["missing_items"]:
            missing_rows.append(
                MissingInformation(
                    project_id=project_id,
                    owner_id=owner_id,
                    task_type=task_type,
                    member_id=None if member_id == "DEFAULT" else member_id,
                    field_name=missing["field_name"],
                    severity="critical",
                    description=missing["description"],
                    is_resolved=False,
                )
            )

        for conflict in eval_res["conflicts"]:
            conflict_count += 1
            validation_rows.append(
                ValidationResult(
                    project_id=project_id,
                    owner_id=owner_id,
                    task_type=task_type,
                    member_id=None if member_id == "DEFAULT" else member_id,
                    rule_code="CROSS_DOC_CONFLICT",
                    status="conflict",
                    message=conflict["message"],
                    details={"values": conflict["values"]},
                )
            )

        for failed in eval_res["failed_rules"]:
            failed_bounds += 1
            validation_rows.append(
                ValidationResult(
                    project_id=project_id,
                    owner_id=owner_id,
                    task_type=task_type,
                    member_id=member_id,
                    rule_code=failed["rule_code"],
                    status="failed",
                    message=failed["message"],
                )
            )

    if not missing_rows and conflict_count == 0 and failed_bounds == 0 and not validation_rows:
        validation_rows.append(
            ValidationResult(
                project_id=project_id,
                owner_id=owner_id,
                task_type=task_type,
                member_id=None,
                rule_code="DETERMINISTIC_SUITE_PASSED",
                status="passed",
                message="All task-specific dimensions, bar parameters, and consistency rules passed.",
            )
        )

    for row in missing_rows:
        db.add(row)
    for row in validation_rows:
        db.add(row)
    await db.flush()

    if conflict_count > 0:
        overall_status = "Conflicting Data"
    elif failed_bounds > 0 or any(v.status == "failed" for v in validation_rows):
        overall_status = "Generation Blocked"
    elif missing_rows:
        overall_status = "Incomplete"
    elif unverified_count > 0:
        overall_status = "Needs Review"
    else:
        overall_status = "Ready for Generation"

    return {
        "project_id": project_id,
        "task_type": task_type,
        "overall_status": overall_status,
        "available_inputs": sorted(available_fields),
        "required_inputs": required_fields,
        "missing_items": missing_rows,
        "validation_results": validation_rows,
        "conflict_count": conflict_count,
        "unverified_count": unverified_count,
    }
