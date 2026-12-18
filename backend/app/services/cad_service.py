import uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.cad_generation.engine import CadGenerationEngine
from app.cad_generation.ir import CADDrawingIR, ReinforcementSpec
from app.core.config import get_settings
from app.core.security import safe_resolve_path
from app.models.engineering import ExtractedRecord
from app.models.workflow import GeneratedDrawing, GeneratedSchedule, ReviewRecord
from app.repositories.project_repo import ProjectRepository
from app.schemas.engineering import GenerateCadRequest
from app.services.audit_service import record_audit_log
from app.validation.rules import _to_mm, run_deterministic_validation


class CadOrchestrationService:
    """Validates prerequisites, builds CADDrawingIR, runs DXF engine, and opens engineer review."""

    @staticmethod
    async def generate_for_member(
        db: AsyncSession,
        *,
        project_id: str,
        owner_id: str,
        request: GenerateCadRequest,
    ) -> GeneratedDrawing:
        await ProjectRepository.get_owned(db, project_id, owner_id)

        # 1. Enforce deterministic validation gate before CAD generation
        validation = await run_deterministic_validation(
            db, project_id=project_id, owner_id=owner_id, task_type=request.drawing_type
        )
        if validation["overall_status"] in {"Conflicting Data", "Generation Blocked", "Incomplete"}:
            raise HTTPException(
                status_code=422,
                detail=f"CAD generation blocked: validation status is '{validation['overall_status']}'. "
                f"Resolve missing fields ({len(validation['missing_items'])}) and conflicts ({validation['conflict_count']}) first.",
            )

        # 2. Gather verified (or project-scoped non-rejected) member fields
        records = (
            await db.scalars(
                select(ExtractedRecord).where(
                    ExtractedRecord.project_id == project_id,
                    ExtractedRecord.owner_id == owner_id,
                    ExtractedRecord.verification_status != "rejected",
                )
            )
        ).all()

        member_fields: dict[str, ExtractedRecord] = {}
        for rec in records:
            if (rec.member_id or "").upper() == request.member_id.upper() or rec.member_id is None:
                # Prefer explicitly verified records
                existing = member_fields.get(rec.field_name)
                if not existing or rec.verification_status == "verified":
                    member_fields[rec.field_name] = rec

        def _req_mm(name: str) -> float:
            rec = member_fields.get(name)
            if not rec or rec.field_value is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Missing required field '{name}' for member '{request.member_id}'.",
                )
            val = _to_mm(rec.field_value, rec.unit)
            if val is None or val <= 0:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Invalid numeric value for '{name}': '{rec.field_value}'.",
                )
            return val

        width_mm = _req_mm("width")
        length_mm = _req_mm("length")
        thickness_mm = _req_mm("thickness") if request.drawing_type != "column_reinforcement_detail" else length_mm
        cover_mm = _req_mm("clear_cover")
        bar_dia = _req_mm("bottom_bar_diameter")
        bar_spacing = (
            _req_mm("bottom_bar_spacing")
            if "bottom_bar_spacing" in member_fields
            else 150.0
        )

        bar_mark = (
            member_fields["bar_mark"].field_value
            if "bar_mark" in member_fields and member_fields["bar_mark"].field_value
            else f"{request.member_id}-B1"
        )
        bar_qty = (
            int(float(member_fields["bar_quantity"].field_value))
            if "bar_quantity" in member_fields and member_fields["bar_quantity"].field_value
            else None
        )

        ir = CADDrawingIR(
            drawing_type=request.drawing_type,  # type: ignore[arg-type]
            member_id=request.member_id.upper(),
            units=request.units,
            layer_standard=request.layer_standard,
            scale=request.scale,
            concrete_grade=member_fields.get("concrete_grade").field_value
            if member_fields.get("concrete_grade")
            else None,
            steel_grade=member_fields.get("steel_grade").field_value
            if member_fields.get("steel_grade")
            else None,
            dimensions_mm={
                "width": width_mm,
                "length": length_mm,
                "thickness": thickness_mm,
            },
            clear_cover_mm=cover_mm,
            reinforcement={
                "bottom_longitudinal": ReinforcementSpec(
                    bar_mark=bar_mark,
                    diameter_mm=bar_dia,
                    spacing_mm=bar_spacing,
                    quantity=bar_qty,
                    source=member_fields["bottom_bar_diameter"].source_reference
                    or "validated_input",
                ),
                "bottom_transverse": ReinforcementSpec(
                    bar_mark=f"{bar_mark}T" if not bar_mark.endswith("T") else bar_mark,
                    diameter_mm=bar_dia,
                    spacing_mm=bar_spacing,
                    quantity=bar_qty,
                    source=member_fields["bottom_bar_diameter"].source_reference
                    or "validated_input",
                ),
            },
            approval_status="pending_review",
        )

        settings = get_settings()
        file_name = f"{ir.member_id}_{ir.drawing_type}.dxf"
        storage_key = f"{uuid.uuid4().hex}_{file_name}"
        output_path = safe_resolve_path(settings.generated_path, storage_key)

        engine = CadGenerationEngine()
        report, bbs_items = engine.generate(ir, output_path)
        if not report.get("valid"):
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Generated DXF failed validation: {report.get('errors')}",
            )

        drawing = GeneratedDrawing(
            project_id=project_id,
            owner_id=owner_id,
            member_id=ir.member_id,
            drawing_type=ir.drawing_type,
            file_format="dxf",
            file_name=file_name,
            storage_key=storage_key,
            units=ir.units,
            approval_status="pending_review",
            ir_payload=ir.model_dump(),
            validation_report=report,
        )
        db.add(drawing)
        await db.flush()

        for bbs in bbs_items:
            db.add(
                GeneratedSchedule(
                    project_id=project_id,
                    owner_id=owner_id,
                    drawing_id=drawing.id,
                    member_id=bbs.member_id,
                    bar_mark=bbs.bar_mark,
                    bar_diameter_mm=bbs.bar_diameter_mm,
                    quantity=bbs.quantity,
                    cut_length_mm=bbs.cut_length_mm,
                    shape_code=bbs.shape_code,
                    bending_dimensions=bbs.bending_dimensions,
                    total_length_m=bbs.total_length_m,
                    total_weight_kg=bbs.total_weight_kg,
                    approval_status="pending_review",
                    source_reference=bbs.source_reference,
                )
            )

        db.add(
            ReviewRecord(
                project_id=project_id,
                owner_id=owner_id,
                target_type="generated_drawing",
                target_id=drawing.id,
                status="pending",
                snapshot_data={
                    "file_name": file_name,
                    "ir_payload": ir.model_dump(),
                    "validation_report": report,
                    "bbs_preview": [b.model_dump() for b in bbs_items],
                },
            )
        )

        await record_audit_log(
            db,
            user_id=owner_id,
            project_id=project_id,
            action="CAD_DXF_GENERATED",
            resource_type="generated_drawing",
            resource_id=drawing.id,
            details=f"Generated {file_name} (status=pending_review)",
        )
        await db.commit()
        await db.refresh(drawing)
        return drawing
