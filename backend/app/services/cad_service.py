import asyncio
import uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.cad_generation.engine import CadGenerationEngine
from app.cad_generation.ir import (
    BeamDetailIR,
    BeamStirrupZone,
    CADDrawingIR,
    ColumnDetailIR,
    FootingDetailIR,
    ReinforcementSpec,
)
from app.core.config import get_settings
from app.core.security import safe_resolve_path
from app.models.engineering import ExtractedRecord
from app.models.workflow import GeneratedDrawing, GeneratedSchedule, ReviewRecord
from app.repositories.project_repo import ProjectRepository
from app.schemas.engineering import GenerateCadRequest
from app.services.audit_service import record_audit_log
from app.validation.rules import _to_mm, check_member_cad_eligibility


class CadOrchestrationService:
    """Validates member eligibility, builds member-specific IR, runs DXF engine, and opens review."""

    @staticmethod
    def _req_mm(
        fields: dict[str, ExtractedRecord],
        name: str,
        member_id: str,
        project_default_units: str = "mm",
    ) -> float:
        rec = fields.get(name)
        if not rec or rec.field_value is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Missing verified required field '{name}' for member '{member_id}'.",
            )
        val = _to_mm(
            rec.field_value,
            rec.unit,
            project_default_units=project_default_units,
            field_name=name,
        )
        if val is None or val <= 0:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Invalid numeric value or unit for '{name}': '{rec.field_value} {rec.unit or ''}'.",
            )
        return val

    @staticmethod
    def _opt_mm(
        fields: dict[str, ExtractedRecord],
        name: str,
        project_default_units: str = "mm",
    ) -> float | None:
        rec = fields.get(name)
        if not rec or rec.field_value is None:
            return None
        val = _to_mm(
            rec.field_value,
            rec.unit,
            project_default_units=project_default_units,
            field_name=name,
        )
        return val if val is not None and val > 0 else None

    @staticmethod
    def _opt_int(fields: dict[str, ExtractedRecord], name: str) -> int | None:
        rec = fields.get(name)
        if not rec or rec.field_value is None:
            return None
        try:
            v = int(float(str(rec.field_value).strip()))
            return v if v > 0 else None
        except ValueError:
            return None

    @staticmethod
    def _build_footing_ir(
        *,
        member_id: str,
        fields: dict[str, ExtractedRecord],
        multi: dict[str, list[ExtractedRecord]],
        source_docs: list[str],
        project_default_units: str = "mm",
    ) -> tuple[FootingDetailIR, dict[str, float], dict[str, ReinforcementSpec]]:
        width_mm = CadOrchestrationService._req_mm(fields, "width", member_id, project_default_units)
        length_mm = CadOrchestrationService._req_mm(fields, "length", member_id, project_default_units)
        thickness_mm = CadOrchestrationService._req_mm(fields, "thickness", member_id, project_default_units)
        cover_mm = CadOrchestrationService._req_mm(fields, "clear_cover", member_id, project_default_units)
        side_cover_mm = CadOrchestrationService._opt_mm(fields, "side_cover", project_default_units)
        bar_dia = CadOrchestrationService._req_mm(fields, "bottom_bar_diameter", member_id, project_default_units)
        bar_spacing = CadOrchestrationService._req_mm(fields, "bottom_bar_spacing", member_id, project_default_units)

        bar_marks = [r.field_value for r in multi.get("bar_mark", []) if r.field_value]
        qty_recs = [
            r
            for r in multi.get("bar_quantity", [])
            if r.field_value and r.field_value.replace(".", "", 1).isdigit()
        ]
        bar_qtys = [int(float(r.field_value)) for r in qty_recs if r.field_value]
        cut_lengths = [
            _to_mm(
                r.field_value,
                r.unit,
                project_default_units=project_default_units,
                field_name="cut_length",
            )
            for r in multi.get("cut_length", [])
            if r.field_value
        ]
        shape_codes = [r.field_value for r in multi.get("shape_code", []) if r.field_value]

        bend_dims: dict[str, float] = {}
        for bkey, blabel in [
            ("bend_a", "A"),
            ("bend_b", "B"),
            ("bend_c", "C"),
            ("bend_d", "D"),
        ]:
            bval = CadOrchestrationService._opt_mm(fields, bkey, project_default_units)
            if bval is not None:
                bend_dims[blabel] = round(bval, 1)

        mark_x = bar_marks[0] if bar_marks else f"{member_id}-B1"
        mark_x_src = "source_provided" if bar_marks else "system_reference"
        mark_y = (
            bar_marks[1]
            if len(bar_marks) > 1
            else (f"{mark_x}T" if not mark_x.endswith("T") else mark_x)
        )
        mark_y_src = "source_provided" if len(bar_marks) > 1 else "system_reference"

        if (
            len(bar_qtys) == 1
            and bar_qtys[0] >= 2
            and bar_qtys[0] % 2 == 0
            and any(
                tok in (qty_recs[0].original_text or "").lower()
                for tok in ("each_way", "bottom_each_way", " ew")
            )
        ):
            qty_x = bar_qtys[0] // 2
            qty_y = bar_qtys[0] // 2
        else:
            qty_x = bar_qtys[0] if bar_qtys else None
            qty_y = bar_qtys[1] if len(bar_qtys) > 1 else qty_x

        trans_dia = (
            CadOrchestrationService._opt_mm(
                fields, "bottom_transverse_diameter", project_default_units
            )
            or bar_dia
        )
        trans_spacing = (
            CadOrchestrationService._opt_mm(
                fields, "bottom_transverse_spacing", project_default_units
            )
            or bar_spacing
        )
        src_ref = fields["bottom_bar_diameter"].source_reference or "verified_input"

        bot_long = ReinforcementSpec(
            bar_mark=mark_x,
            bar_mark_source=mark_x_src,  # type: ignore[arg-type]
            diameter_mm=bar_dia,
            spacing_mm=bar_spacing,
            quantity=qty_x,
            quantity_source="source_provided" if qty_x is not None else "derived",
            shape_code=shape_codes[0] if shape_codes else None,
            cut_length_mm=cut_lengths[0] if cut_lengths and cut_lengths[0] else None,
            bending_dimensions=bend_dims or None,
            layer="bottom_longitudinal",
            source=src_ref,
            verification_status="verified",
        )
        bot_trans = ReinforcementSpec(
            bar_mark=mark_y,
            bar_mark_source=mark_y_src,  # type: ignore[arg-type]
            diameter_mm=trans_dia,
            spacing_mm=trans_spacing,
            quantity=qty_y,
            quantity_source="source_provided" if qty_y is not None else "derived",
            shape_code=shape_codes[1] if len(shape_codes) > 1 else (shape_codes[0] if shape_codes else None),
            cut_length_mm=cut_lengths[1] if len(cut_lengths) > 1 and cut_lengths[1] else (cut_lengths[0] if cut_lengths and cut_lengths[0] else None),
            bending_dimensions=bend_dims or None,
            layer="bottom_transverse",
            source=src_ref,
            verification_status="verified",
        )

        # Optional top reinforcement ONLY if explicitly supplied & verified
        top_dia = CadOrchestrationService._opt_mm(fields, "top_bar_diameter", project_default_units)
        top_spacing = CadOrchestrationService._opt_mm(fields, "top_bar_spacing", project_default_units)
        top_long = None
        top_trans = None
        top_specified = False
        if top_dia and top_spacing:
            top_specified = True
            top_src = fields["top_bar_diameter"].source_reference or "verified_input"
            top_long = ReinforcementSpec(
                bar_mark=f"{member_id}-T1",
                bar_mark_source="system_reference",
                diameter_mm=top_dia,
                spacing_mm=top_spacing,
                quantity_source="derived",
                layer="top_longitudinal",
                source=top_src,
                verification_status="verified",
            )
            top_trans = ReinforcementSpec(
                bar_mark=f"{member_id}-T2",
                bar_mark_source="system_reference",
                diameter_mm=top_dia,
                spacing_mm=top_spacing,
                quantity_source="derived",
                layer="top_transverse",
                source=top_src,
                verification_status="verified",
            )

        footing_ir = FootingDetailIR(
            member_id=member_id,
            width_mm=width_mm,
            length_mm=length_mm,
            thickness_mm=thickness_mm,
            clear_cover_mm=cover_mm,
            side_cover_mm=side_cover_mm,
            bottom_longitudinal=bot_long,
            bottom_transverse=bot_trans,
            top_longitudinal=top_long,
            top_transverse=top_trans,
            top_reinforcement_specified=top_specified,
            concrete_grade=fields["concrete_grade"].field_value if "concrete_grade" in fields else None,
            steel_grade=fields["steel_grade"].field_value if "steel_grade" in fields else None,
            bbs_references=bar_marks,
            source_documents=source_docs,
            verification_status="verified",
        )
        reinf_map = {
            "bottom_longitudinal": bot_long,
            "bottom_transverse": bot_trans,
        }
        if top_long:
            reinf_map["top_longitudinal"] = top_long
        if top_trans:
            reinf_map["top_transverse"] = top_trans
        dims = {"width": width_mm, "length": length_mm, "thickness": thickness_mm}
        return footing_ir, dims, reinf_map

    @staticmethod
    def _build_beam_ir(
        *,
        member_id: str,
        fields: dict[str, ExtractedRecord],
        source_docs: list[str],
        project_default_units: str = "mm",
    ) -> tuple[BeamDetailIR, dict[str, float], dict[str, ReinforcementSpec]]:
        width_mm = CadOrchestrationService._req_mm(fields, "width", member_id, project_default_units)
        depth_mm = CadOrchestrationService._req_mm(fields, "thickness", member_id, project_default_units)
        span_mm = CadOrchestrationService._req_mm(fields, "length", member_id, project_default_units)
        cover_mm = CadOrchestrationService._req_mm(fields, "clear_cover", member_id, project_default_units)
        bot_dia = CadOrchestrationService._req_mm(
            fields, "bottom_bar_diameter", member_id, project_default_units
        )
        bot_qty = CadOrchestrationService._opt_int(
            fields, "bottom_bar_quantity"
        ) or CadOrchestrationService._opt_int(fields, "bar_quantity")
        if bot_qty is None:
            raise HTTPException(
                status_code=422, detail=f"Missing verified 'bottom_bar_quantity' for beam '{member_id}'."
            )
        top_dia = CadOrchestrationService._req_mm(
            fields, "top_bar_diameter", member_id, project_default_units
        )
        top_qty = CadOrchestrationService._opt_int(fields, "top_bar_quantity")
        if top_qty is None:
            raise HTTPException(
                status_code=422, detail=f"Missing verified 'top_bar_quantity' for beam '{member_id}'."
            )
        st_dia = CadOrchestrationService._req_mm(
            fields, "stirrup_diameter", member_id, project_default_units
        )
        st_spacing = CadOrchestrationService._req_mm(
            fields, "stirrup_spacing", member_id, project_default_units
        )

        left_sp = CadOrchestrationService._opt_mm(
            fields, "stirrup_left_spacing", project_default_units
        )
        right_sp = CadOrchestrationService._opt_mm(
            fields, "stirrup_right_spacing", project_default_units
        )
        st_src = fields["stirrup_spacing"].source_reference or "verified_input"

        if left_sp or right_sp:
            zones = [
                BeamStirrupZone(
                    zone_name="left_support",
                    start_ratio=0.0,
                    end_ratio=0.25,
                    diameter_mm=st_dia,
                    spacing_mm=left_sp or st_spacing,
                    source=st_src,
                ),
                BeamStirrupZone(
                    zone_name="mid_span",
                    start_ratio=0.25,
                    end_ratio=0.75,
                    diameter_mm=st_dia,
                    spacing_mm=st_spacing,
                    source=st_src,
                ),
                BeamStirrupZone(
                    zone_name="right_support",
                    start_ratio=0.75,
                    end_ratio=1.0,
                    diameter_mm=st_dia,
                    spacing_mm=right_sp or st_spacing,
                    source=st_src,
                ),
            ]
        else:
            zones = [
                BeamStirrupZone(
                    zone_name="full_span",
                    start_ratio=0.0,
                    end_ratio=1.0,
                    diameter_mm=st_dia,
                    spacing_mm=st_spacing,
                    source=st_src,
                )
            ]

        bot_mark_rec = fields.get("bottom_bar_mark") or fields.get("bar_mark")
        bot_spec = ReinforcementSpec(
            bar_mark=bot_mark_rec.field_value
            if bot_mark_rec and bot_mark_rec.field_value
            else f"{member_id}-B1",
            bar_mark_source="source_provided" if bot_mark_rec and bot_mark_rec.field_value else "system_reference",
            diameter_mm=bot_dia,
            quantity=bot_qty,
            quantity_source="source_provided",
            cut_length_mm=CadOrchestrationService._opt_mm(fields, "cut_length", project_default_units),
            shape_code=fields["shape_code"].field_value if "shape_code" in fields and fields["shape_code"].field_value else None,
            source=fields["bottom_bar_diameter"].source_reference or "verified_input",
            verification_status="verified",
        )
        top_spec = ReinforcementSpec(
            bar_mark=fields["top_bar_mark"].field_value
            if "top_bar_mark" in fields and fields["top_bar_mark"].field_value
            else f"{member_id}-T1",
            bar_mark_source="source_provided" if "top_bar_mark" in fields else "system_reference",
            diameter_mm=top_dia,
            quantity=top_qty,
            quantity_source="source_provided",
            source=fields["top_bar_diameter"].source_reference or "verified_input",
            verification_status="verified",
        )

        anchorage_mm = CadOrchestrationService._opt_mm(
            fields, "anchorage_length", project_default_units
        ) or CadOrchestrationService._opt_mm(
            fields, "lap_or_coupler_length", project_default_units
        )
        beam_ir = BeamDetailIR(
            member_id=member_id,
            span_mm=span_mm,
            width_mm=width_mm,
            depth_mm=depth_mm,
            clear_cover_mm=cover_mm,
            bottom_longitudinal=bot_spec,
            top_longitudinal=top_spec,
            stirrup_zones=zones,
            anchorage_length_mm=anchorage_mm,
            concrete_grade=fields["concrete_grade"].field_value if "concrete_grade" in fields else None,
            steel_grade=fields["steel_grade"].field_value if "steel_grade" in fields else None,
            source_documents=source_docs,
            verification_status="verified",
        )
        dims = {"width": width_mm, "length": span_mm, "thickness": depth_mm}
        reinf_map = {"bottom_longitudinal": bot_spec, "top_longitudinal": top_spec}
        return beam_ir, dims, reinf_map

    @staticmethod
    def _build_column_ir(
        *,
        member_id: str,
        fields: dict[str, ExtractedRecord],
        source_docs: list[str],
        project_default_units: str = "mm",
    ) -> tuple[ColumnDetailIR, dict[str, float], dict[str, ReinforcementSpec]]:
        width_mm = CadOrchestrationService._req_mm(fields, "width", member_id, project_default_units)
        depth_mm = CadOrchestrationService._req_mm(fields, "depth", member_id, project_default_units)
        cover_mm = CadOrchestrationService._req_mm(fields, "clear_cover", member_id, project_default_units)
        bar_dia = CadOrchestrationService._req_mm(
            fields, "longitudinal_bar_diameter", member_id, project_default_units
        )
        bar_qty = CadOrchestrationService._opt_int(fields, "longitudinal_bar_quantity")
        if bar_qty is None or bar_qty < 4:
            raise HTTPException(
                status_code=422,
                detail=f"Column '{member_id}' requires verified 'longitudinal_bar_quantity' >= 4.",
            )
        tie_dia = CadOrchestrationService._req_mm(
            fields, "tie_diameter", member_id, project_default_units
        )
        tie_spacing = CadOrchestrationService._req_mm(
            fields, "tie_spacing", member_id, project_default_units
        )

        long_spec = ReinforcementSpec(
            bar_mark=fields["bar_mark"].field_value
            if "bar_mark" in fields and fields["bar_mark"].field_value
            else f"{member_id}-L1",
            bar_mark_source="source_provided" if "bar_mark" in fields else "system_reference",
            diameter_mm=bar_dia,
            quantity=bar_qty,
            quantity_source="source_provided",
            cut_length_mm=CadOrchestrationService._opt_mm(fields, "cut_length", project_default_units),
            source=fields["longitudinal_bar_diameter"].source_reference or "verified_input",
            verification_status="verified",
        )
        col_ir = ColumnDetailIR(
            member_id=member_id,
            width_mm=width_mm,
            depth_mm=depth_mm,
            height_mm=CadOrchestrationService._opt_mm(fields, "column_height", project_default_units),
            clear_cover_mm=cover_mm,
            longitudinal_bars=long_spec,
            tie_diameter_mm=tie_dia,
            tie_spacing_mm=tie_spacing,
            tie_bar_mark=fields["tie_bar_mark"].field_value if "tie_bar_mark" in fields else None,
            confinement_zone_spacing_mm=CadOrchestrationService._opt_mm(
                fields, "confinement_spacing", project_default_units
            ),
            confinement_zone_length_mm=CadOrchestrationService._opt_mm(
                fields, "confinement_length", project_default_units
            ),
            lap_splice_length_mm=CadOrchestrationService._opt_mm(
                fields, "lap_splice_length", project_default_units
            ),
            concrete_grade=fields["concrete_grade"].field_value if "concrete_grade" in fields else None,
            steel_grade=fields["steel_grade"].field_value if "steel_grade" in fields else None,
            source_documents=source_docs,
            verification_status="verified",
        )
        dims = {"width": width_mm, "length": depth_mm, "thickness": depth_mm}
        reinf_map = {"longitudinal_bars": long_spec}
        return col_ir, dims, reinf_map

    @staticmethod
    async def generate_for_member(
        db: AsyncSession,
        *,
        project_id: str,
        owner_id: str,
        request: GenerateCadRequest,
    ) -> GeneratedDrawing:
        project = await ProjectRepository.get_owned(db, project_id, owner_id)
        member_id = request.member_id.strip().upper()
        project_default_units = project.default_units or "mm"

        # 1. Enforce strict backend eligibility gate (blocks INCOMPLETE, NEEDS_REVIEW, CONFLICTING_DATA, GENERATION_BLOCKED)
        eligibility = await check_member_cad_eligibility(
            db,
            project_id=project_id,
            owner_id=owner_id,
            member_id=member_id,
            drawing_type=request.drawing_type,
        )
        if not eligibility["eligible"]:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"CAD generation blocked ({eligibility['status']}): "
                    + ("; ".join(eligibility["reasons"]) or "Member inputs are not CAD_READY.")
                ),
            )

        fields: dict[str, ExtractedRecord] = eligibility["verified_fields"]
        multi: dict[str, list[ExtractedRecord]] = eligibility["verified_multi"]
        source_docs: list[str] = eligibility["source_documents"]

        # 2. Construct member-specific validated IR
        if request.drawing_type == "footing_reinforcement_detail":
            member_ir, dims, reinf_map = CadOrchestrationService._build_footing_ir(
                member_id=member_id,
                fields=fields,
                multi=multi,
                source_docs=source_docs,
                project_default_units=project_default_units,
            )
        elif request.drawing_type == "beam_reinforcement_detail":
            member_ir, dims, reinf_map = CadOrchestrationService._build_beam_ir(
                member_id=member_id,
                fields=fields,
                source_docs=source_docs,
                project_default_units=project_default_units,
            )
        elif request.drawing_type == "column_reinforcement_detail":
            member_ir, dims, reinf_map = CadOrchestrationService._build_column_ir(
                member_id=member_id,
                fields=fields,
                source_docs=source_docs,
                project_default_units=project_default_units,
            )
        else:
            raise HTTPException(
                status_code=422, detail=f"Unsupported drawing_type '{request.drawing_type}'."
            )

        ir = CADDrawingIR(
            drawing_type=request.drawing_type,  # type: ignore[arg-type]
            member_id=member_id,
            units=request.units,
            layer_standard=request.layer_standard,
            scale=request.scale,
            concrete_grade=member_ir.concrete_grade,
            steel_grade=member_ir.steel_grade,
            dimensions_mm=dims,
            clear_cover_mm=member_ir.clear_cover_mm,
            reinforcement=reinf_map,
            member_ir=member_ir,
            source_documents=source_docs,
            eligibility_status="CAD_READY",
            approval_status="pending_review",
        )

        # 3. Duplicate generation guard for identical pending-review drawings
        ir_dump = ir.model_dump()
        existing_pending = (
            await db.scalars(
                select(GeneratedDrawing).where(
                    GeneratedDrawing.project_id == project_id,
                    GeneratedDrawing.owner_id == owner_id,
                    GeneratedDrawing.member_id == member_id,
                    GeneratedDrawing.drawing_type == request.drawing_type,
                    GeneratedDrawing.approval_status == "pending_review",
                )
            )
        ).all()
        if any(d.ir_payload == ir_dump for d in existing_pending):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"A pending_review drawing with identical parameters already exists for "
                    f"{member_id} ({request.drawing_type}). Approve or reject it before regenerating."
                ),
            )

        settings = get_settings()
        file_name = f"{ir.member_id}_{ir.drawing_type}.dxf"
        storage_key = f"{uuid.uuid4().hex}_{file_name}"
        output_path = safe_resolve_path(settings.generated_path, storage_key)

        engine = CadGenerationEngine()
        try:
            report, bbs_items = await asyncio.to_thread(engine.generate, ir, output_path)
        except ValueError as exc:
            output_path.unlink(missing_ok=True)
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc

        if not report.get("valid"):
            output_path.unlink(missing_ok=True)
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
            ir_payload=ir_dump,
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
                    "ir_payload": ir_dump,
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
