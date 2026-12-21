import asyncio
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.cad_generation.validator import extract_dxf_preview_payload
from app.core.config import get_settings
from app.core.security import safe_resolve_path
from app.db.pagination import paginate_scalars
from app.db.session import get_db
from app.models.user import User
from app.models.workflow import GeneratedDrawing, GeneratedSchedule, ReviewRecord
from app.repositories.project_repo import ProjectRepository
from app.schemas.engineering import (
    BBSRowRead,
    GenerateCadRequest,
    GeneratedDrawingRead,
    MemberEligibilityResponse,
    ReviewActionRequest,
    ReviewRecordRead,
)
from app.schemas.pagination import PaginatedResponse
from app.services.audit_service import record_audit_log
from app.services.cad_service import CadOrchestrationService
from app.validation.rules import check_member_cad_eligibility

router = APIRouter(tags=["CAD Generation, BBS & Review"])


@router.get("/projects/{project_id}/members/{member_id:path}/eligibility", response_model=MemberEligibilityResponse)
async def get_member_cad_eligibility(
    project_id: str,
    member_id: str,
    drawing_type: str = Query(default="footing_reinforcement_detail"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Evaluate strict backend CAD generation eligibility for a member and drawing type."""
    await ProjectRepository.get_owned(db, project_id, current_user.id)
    clean_member_id = unquote(member_id).strip()
    res = await check_member_cad_eligibility(
        db,
        project_id=project_id,
        owner_id=current_user.id,
        member_id=clean_member_id,
        drawing_type=drawing_type,
    )
    return MemberEligibilityResponse(
        eligible=res["eligible"],
        status=res["status"],
        eligibility_code=res.get("eligibility_code", res["status"]),
        member_found=res.get("member_found", True),
        member_id=res["member_id"],
        drawing_type=res["drawing_type"],
        member_type=res.get("member_type", "unknown"),
        classification_confidence=res.get("classification_confidence", 0.0),
        classification_status=res.get("classification_status", "pending_review"),
        classification_source=res.get("classification_source", "unclassified"),
        review_status=res.get("review_status", "pending"),
        needs_classification_review=res.get("needs_classification_review", False),
        supporting_sources=res.get("supporting_sources", []),
        reasons=res["reasons"],
        missing_fields=res["missing_fields"],
        unverified_fields=res["unverified_fields"],
        conflicts=res["conflicts"],
        failed_rules=res["failed_rules"],
        unit_errors=res.get("unit_errors", []),
        missing_source_documents=res.get("missing_source_documents", []),
        field_provenance=res.get("field_provenance", []),
        source_documents=res["source_documents"],
    )


@router.post("/projects/{project_id}/generate", response_model=GeneratedDrawingRead, status_code=201)
async def generate_cad(
    project_id: str,
    payload: GenerateCadRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Generate a verifiable DXF CAD drawing and BBS rows from validated project data."""
    drawing = await CadOrchestrationService.generate_for_member(
        db, project_id=project_id, owner_id=current_user.id, request=payload
    )
    return GeneratedDrawingRead.model_validate(drawing)


@router.get("/projects/{project_id}/generations", response_model=list[GeneratedDrawingRead])
async def list_project_generations(
    project_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await ProjectRepository.get_owned(db, project_id, current_user.id)
    rows = (
        await db.scalars(
            select(GeneratedDrawing)
            .where(
                GeneratedDrawing.project_id == project_id,
                GeneratedDrawing.owner_id == current_user.id,
            )
            .order_by(GeneratedDrawing.created_at.desc())
        )
    ).all()
    return [GeneratedDrawingRead.model_validate(r) for r in rows]


@router.get("/generation/{generation_id}", response_model=GeneratedDrawingRead)
async def get_generation(
    generation_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    drawing = await db.scalar(
        select(GeneratedDrawing).where(
            GeneratedDrawing.id == generation_id,
            GeneratedDrawing.owner_id == current_user.id,
        )
    )
    if not drawing:
        raise HTTPException(status_code=404, detail="Generated drawing not found.")
    return GeneratedDrawingRead.model_validate(drawing)


@router.get("/generation/{generation_id}/download")
async def download_generated_dxf(
    generation_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    drawing = await db.scalar(
        select(GeneratedDrawing).where(
            GeneratedDrawing.id == generation_id,
            GeneratedDrawing.owner_id == current_user.id,
        )
    )
    if not drawing:
        raise HTTPException(status_code=404, detail="Generated drawing not found.")

    settings = get_settings()
    file_path = safe_resolve_path(settings.generated_path, Path(drawing.storage_key).name)
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Generated DXF file missing from storage.")
    return FileResponse(
        path=str(file_path),
        filename=drawing.file_name,
        media_type="application/dxf",
    )


@router.get("/generation/{generation_id}/preview")
async def preview_generated_dxf(
    generation_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return renderable vector primitives, layers, and entity notices for browser DXF preview."""
    drawing = await db.scalar(
        select(GeneratedDrawing).where(
            GeneratedDrawing.id == generation_id,
            GeneratedDrawing.owner_id == current_user.id,
        )
    )
    if not drawing:
        raise HTTPException(status_code=404, detail="Generated drawing not found.")

    settings = get_settings()
    file_path = safe_resolve_path(settings.generated_path, Path(drawing.storage_key).name)
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Generated DXF file missing from storage.")
    return await asyncio.to_thread(extract_dxf_preview_payload, file_path)


@router.get("/projects/{project_id}/bbs", response_model=PaginatedResponse[BBSRowRead])
async def list_project_bbs(
    project_id: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=500),
    search: Optional[str] = Query(default=None, max_length=256),
    member_id: Optional[str] = Query(default=None, max_length=64),
    approval_status: Optional[str] = Query(default=None, max_length=32),
    sort_by: Literal["bar_mark", "total_weight_kg"] = Query(default="bar_mark"),
    sort_dir: Literal["asc", "desc"] = Query(default="asc"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await ProjectRepository.get_owned(db, project_id, current_user.id)
    clauses = [
        GeneratedSchedule.project_id == project_id,
        GeneratedSchedule.owner_id == current_user.id,
    ]
    if search and search.strip():
        pat = f"%{search.strip()}%"
        clauses.append(
            or_(
                GeneratedSchedule.bar_mark.ilike(pat),
                GeneratedSchedule.member_id.ilike(pat),
                GeneratedSchedule.shape_code.ilike(pat),
            )
        )
    if member_id and member_id.strip():
        clauses.append(func.upper(GeneratedSchedule.member_id) == member_id.strip().upper())
    if approval_status and approval_status.strip() and approval_status.strip().lower() != "all":
        clauses.append(GeneratedSchedule.approval_status == approval_status.strip())

    sort_col = (
        GeneratedSchedule.total_weight_kg
        if sort_by == "total_weight_kg"
        else GeneratedSchedule.bar_mark
    )
    order_clause = sort_col.desc() if sort_dir == "desc" else sort_col.asc()
    stmt = (
        select(GeneratedSchedule)
        .where(*clauses)
        .order_by(order_clause, GeneratedSchedule.id.asc())
    )
    rows, pagination = await paginate_scalars(db, stmt=stmt, page=page, page_size=page_size)

    agg = (
        await db.execute(
            select(
                func.coalesce(func.sum(GeneratedSchedule.total_length_m), 0.0),
                func.coalesce(func.sum(GeneratedSchedule.total_weight_kg), 0.0),
            ).where(*clauses)
        )
    ).one()
    return PaginatedResponse(
        items=[BBSRowRead.model_validate(r) for r in rows],
        pagination=pagination,
        summary={
            "total_length_m": round(float(agg[0] or 0.0), 3),
            "total_weight_kg": round(float(agg[1] or 0.0), 2),
        },
    )


@router.get("/projects/{project_id}/reviews", response_model=list[ReviewRecordRead])
async def list_project_reviews(
    project_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await ProjectRepository.get_owned(db, project_id, current_user.id)
    rows = (
        await db.scalars(
            select(ReviewRecord)
            .where(
                ReviewRecord.project_id == project_id,
                ReviewRecord.owner_id == current_user.id,
            )
            .order_by(ReviewRecord.created_at.desc())
        )
    ).all()
    return [ReviewRecordRead.model_validate(r) for r in rows]


async def _finalize_review(
    db: AsyncSession,
    *,
    review_id: str,
    user: User,
    new_status: str,
    comments: str,
) -> ReviewRecord:
    if user.role not in {"engineer", "lead_engineer", "admin"}:
        raise HTTPException(
            status_code=403,
            detail="Authenticated user role is not authorized to approve or reject engineering outputs.",
        )
    review = await db.scalar(
        select(ReviewRecord).where(
            ReviewRecord.id == review_id,
            ReviewRecord.owner_id == user.id,
        )
    )
    if not review:
        raise HTTPException(status_code=404, detail="Review record not found.")

    review.status = new_status
    review.reviewer_id = user.id
    review.comments = comments
    review.reviewed_at = datetime.now(timezone.utc)

    if review.target_type == "generated_drawing":
        drawing = await db.get(GeneratedDrawing, review.target_id)
        if drawing and drawing.owner_id == user.id:
            drawing.approval_status = new_status
            schedules = (
                await db.scalars(
                    select(GeneratedSchedule).where(
                        GeneratedSchedule.drawing_id == drawing.id,
                        GeneratedSchedule.owner_id == user.id,
                    )
                )
            ).all()
            for row in schedules:
                row.approval_status = new_status

    await record_audit_log(
        db,
        user_id=user.id,
        project_id=review.project_id,
        action=f"REVIEW_{new_status.upper()}",
        resource_type="review_record",
        resource_id=review.id,
        details=comments or f"Engineer marked review as {new_status}",
    )
    await db.commit()
    await db.refresh(review)
    return review


@router.post("/reviews/{review_id}/approve", response_model=ReviewRecordRead)
async def approve_review(
    review_id: str,
    payload: ReviewActionRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Approve a generated drawing and linked BBS schedule after engineer verification."""
    review = await _finalize_review(
        db,
        review_id=review_id,
        user=current_user,
        new_status="approved",
        comments=payload.comments,
    )
    return ReviewRecordRead.model_validate(review)


@router.post("/reviews/{review_id}/reject", response_model=ReviewRecordRead)
async def reject_review(
    review_id: str,
    payload: ReviewActionRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Reject a generated drawing or schedule with engineer comments."""
    review = await _finalize_review(
        db,
        review_id=review_id,
        user=current_user,
        new_status="rejected",
        comments=payload.comments,
    )
    return ReviewRecordRead.model_validate(review)
