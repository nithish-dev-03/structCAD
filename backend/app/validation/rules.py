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
        ("top_bar_diameter", "Top longitudinal bar diameter (mm) is required."),
    ],
    "column_reinforcement_detail": [
        ("width", "Column section width (mm) is required."),
        ("length", "Column section depth (mm) is required."),
        ("clear_cover", "Column clear cover (mm) is required."),
        ("bottom_bar_diameter", "Longitudinal bar diameter (mm) is required."),
        ("bar_quantity", "Longitudinal bar count is required."),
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
    return val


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

    # Check document sufficiency for reinforcement detailing tasks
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

    # Group records by member_id -> field_name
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
        if r.verification_status in {"unverified", "user_provided"} or r.is_inferred
    )
    available_fields: set[str] = set()

    for member_id, fields_map in by_member.items():
        # 1. Missing inputs per member
        for req_field, desc in required_specs:
            recs = fields_map.get(req_field, [])
            if not recs:
                missing_rows.append(
                    MissingInformation(
                        project_id=project_id,
                        owner_id=owner_id,
                        task_type=task_type,
                        member_id=None if member_id == "DEFAULT" else member_id,
                        field_name=req_field,
                        severity="critical",
                        description=desc,
                        is_resolved=False,
                    )
                )
            else:
                available_fields.add(req_field)

        # 2. Cross-document conflict detection (skip multi-row BBS schedule line items)
        for fname, recs in fields_map.items():
            if fname in MULTI_VALUE_SCHEDULE_FIELDS:
                continue
            normalized_vals = set()
            for r in recs:
                mm_val = _to_mm(r.field_value, r.unit) if fname not in {"concrete_grade", "steel_grade", "bar_mark"} else None
                normalized_vals.add(str(round(mm_val, 3)) if mm_val is not None else str(r.field_value).strip().upper())

            if len(normalized_vals) > 1 or any(r.verification_status == "conflicting" for r in recs):
                conflict_count += 1
                validation_rows.append(
                    ValidationResult(
                        project_id=project_id,
                        owner_id=owner_id,
                        task_type=task_type,
                        member_id=None if member_id == "DEFAULT" else member_id,
                        rule_code="CROSS_DOC_CONFLICT",
                        status="conflict",
                        message=f"Conflicting values found for {member_id}.{fname}: "
                        + ", ".join(f"{r.field_value} {r.unit or ''} ({r.source_reference or 'unknown'})" for r in recs),
                        details={
                            "values": [
                                {
                                    "record_id": r.id,
                                    "value": r.field_value,
                                    "unit": r.unit,
                                    "source": r.source_reference,
                                }
                                for r in recs
                            ]
                        },
                    )
                )

        # 3. Deterministic engineering sanity bounds
        dims_mm: dict[str, float] = {}
        for dim_name in ("width", "length", "thickness", "clear_cover"):
            if dim_name in fields_map:
                rec = fields_map[dim_name][0]
                mm_val = _to_mm(rec.field_value, rec.unit)
                if mm_val is None or mm_val <= 0:
                    failed_bounds += 1
                    validation_rows.append(
                        ValidationResult(
                            project_id=project_id,
                            owner_id=owner_id,
                            task_type=task_type,
                            member_id=member_id,
                            rule_code="POSITIVE_DIMENSION_CHECK",
                            status="failed",
                            message=f"{member_id}.{dim_name} must be a positive numeric dimension (got '{rec.field_value}').",
                        )
                    )
                else:
                    dims_mm[dim_name] = mm_val

        if "clear_cover" in dims_mm:
            cover = dims_mm["clear_cover"]
            if cover < 20.0:
                failed_bounds += 1
                validation_rows.append(
                    ValidationResult(
                        project_id=project_id,
                        owner_id=owner_id,
                        task_type=task_type,
                        member_id=member_id,
                        rule_code="MIN_COVER_CHECK",
                        status="failed",
                        message=f"{member_id}.clear_cover ({cover} mm) is below minimum structural cover (20 mm).",
                    )
                )
            elif "thickness" in dims_mm and cover >= dims_mm["thickness"] / 2.0:
                failed_bounds += 1
                validation_rows.append(
                    ValidationResult(
                        project_id=project_id,
                        owner_id=owner_id,
                        task_type=task_type,
                        member_id=member_id,
                        rule_code="COVER_DEPTH_RATIO",
                        status="failed",
                        message=f"{member_id}.clear_cover ({cover} mm) exceeds half the member thickness ({dims_mm['thickness']} mm).",
                    )
                )

        if "bottom_bar_diameter" in fields_map:
            dia_val = _to_mm(fields_map["bottom_bar_diameter"][0].field_value, "mm")
            if dia_val is None or dia_val not in STANDARD_BAR_DIAMETERS_MM:
                failed_bounds += 1
                validation_rows.append(
                    ValidationResult(
                        project_id=project_id,
                        owner_id=owner_id,
                        task_type=task_type,
                        member_id=member_id,
                        rule_code="STANDARD_REBAR_DIAMETER",
                        status="failed",
                        message=f"{member_id}.bottom_bar_diameter ({fields_map['bottom_bar_diameter'][0].field_value}) is not a standard metric rebar size.",
                    )
                )

        if "bottom_bar_spacing" in fields_map:
            sp_val = _to_mm(
                fields_map["bottom_bar_spacing"][0].field_value,
                fields_map["bottom_bar_spacing"][0].unit,
            )
            if sp_val is None or sp_val < 50.0 or sp_val > 450.0:
                failed_bounds += 1
                validation_rows.append(
                    ValidationResult(
                        project_id=project_id,
                        owner_id=owner_id,
                        task_type=task_type,
                        member_id=member_id,
                        rule_code="BAR_SPACING_BOUNDS",
                        status="failed",
                        message=f"{member_id}.bottom_bar_spacing ({sp_val} mm) is outside valid detailing range [50, 450] mm.",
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
