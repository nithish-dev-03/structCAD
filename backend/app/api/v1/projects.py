from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.core.security import safe_resolve_path
from app.db.session import get_db
from app.models.project import Document, Project
from app.models.user import AuditLog, User
from app.models.workflow import GeneratedDrawing, ProcessingJob, ReviewRecord
from app.repositories.project_repo import ProjectRepository
from app.schemas.project import DashboardSummary, ProjectCreate, ProjectRead, ProjectUpdate
from app.services.audit_service import record_audit_log

router = APIRouter(prefix="/projects", tags=["Projects"])


@router.get("/dashboard/summary", response_model=DashboardSummary)
async def get_dashboard_summary(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return project, document, job, generation, and review telemetry scoped to the authenticated user."""
    proj_rows = await ProjectRepository.list_for_user(db, current_user.id)
    total_projects = len(proj_rows)
    total_documents = (
        await db.scalar(
            select(func.count(Document.id)).where(Document.owner_id == current_user.id)
        )
        or 0
    )
    active_jobs = (
        await db.scalar(
            select(func.count(ProcessingJob.id)).where(
                ProcessingJob.owner_id == current_user.id,
                ProcessingJob.status.in_(["queued", "processing", "waiting_for_review"]),
            )
        )
        or 0
    )
    completed_generations = (
        await db.scalar(
            select(func.count(GeneratedDrawing.id)).where(
                GeneratedDrawing.owner_id == current_user.id
            )
        )
        or 0
    )
    pending_reviews = (
        await db.scalar(
            select(func.count(ReviewRecord.id)).where(
                ReviewRecord.owner_id == current_user.id,
                ReviewRecord.status == "pending",
            )
        )
        or 0
    )

    audit_rows = (
        await db.scalars(
            select(AuditLog)
            .where(AuditLog.user_id == current_user.id)
            .order_by(AuditLog.created_at.desc())
            .limit(10)
        )
    ).all()

    job_status_rows = (
        await db.execute(
            select(ProcessingJob.status, func.count(ProcessingJob.id))
            .where(ProcessingJob.owner_id == current_user.id)
            .group_by(ProcessingJob.status)
        )
    ).all()

    return DashboardSummary(
        total_projects=total_projects,
        total_documents=total_documents,
        active_jobs=active_jobs,
        completed_generations=completed_generations,
        pending_reviews=pending_reviews,
        recent_activity=[
            {
                "id": a.id,
                "action": a.action,
                "resource_type": a.resource_type,
                "details": a.details,
                "created_at": a.created_at.isoformat(),
            }
            for a in audit_rows
        ],
        job_status_breakdown=[
            {"status": status_val, "count": cnt} for status_val, cnt in job_status_rows
        ],
        project_document_stats=[
            {
                "project_name": item["project"].code,
                "documents": item["document_count"],
                "generations": item["generation_count"],
            }
            for item in proj_rows[:8]
        ],
    )


@router.get("", response_model=list[ProjectRead])
async def list_projects(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List all structural engineering projects owned by the current user."""
    items = await ProjectRepository.list_for_user(db, current_user.id)
    results: list[ProjectRead] = []
    for item in items:
        data = ProjectRead.model_validate(item["project"])
        data.document_count = item["document_count"]
        data.generation_count = item["generation_count"]
        results.append(data)
    return results


@router.post("", response_model=ProjectRead, status_code=201)
async def create_project(
    payload: ProjectCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Create a new structural project isolated to the authenticated user."""
    project = Project(
        owner_id=current_user.id,
        name=payload.name.strip(),
        code=payload.code.strip().upper(),
        client_name=payload.client_name,
        design_standard=payload.design_standard,
        default_units=payload.default_units,
        description=payload.description,
    )
    db.add(project)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A project with code '{payload.code}' already exists.",
        ) from exc

    await record_audit_log(
        db,
        user_id=current_user.id,
        project_id=project.id,
        action="PROJECT_CREATED",
        resource_type="project",
        resource_id=project.id,
        details=f"Created project {project.code} ({project.name})",
    )
    await db.commit()
    await db.refresh(project)
    return ProjectRead.model_validate(project)


@router.get("/{project_id}", response_model=ProjectRead)
async def get_project(
    project_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project = await ProjectRepository.get_owned(db, project_id, current_user.id)
    return ProjectRead.model_validate(project)


@router.patch("/{project_id}", response_model=ProjectRead)
async def update_project(
    project_id: str,
    payload: ProjectUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project = await ProjectRepository.get_owned(db, project_id, current_user.id)
    updates = payload.model_dump(exclude_unset=True)
    for k, v in updates.items():
        setattr(project, k, v.strip() if isinstance(v, str) else v)

    await record_audit_log(
        db,
        user_id=current_user.id,
        project_id=project.id,
        action="PROJECT_UPDATED",
        resource_type="project",
        resource_id=project.id,
        details=f"Updated fields: {', '.join(updates.keys())}",
    )
    await db.commit()
    await db.refresh(project)
    return ProjectRead.model_validate(project)


@router.delete("/{project_id}", status_code=204)
async def delete_project(
    project_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project = await ProjectRepository.get_owned(db, project_id, current_user.id)
    settings = get_settings()
    docs = (
        await db.scalars(
            select(Document).where(
                Document.project_id == project_id,
                Document.owner_id == current_user.id,
            )
        )
    ).all()
    for doc in docs:
        try:
            file_path = safe_resolve_path(settings.upload_path, Path(doc.storage_key).name)
            file_path.unlink(missing_ok=True)
        except ValueError:
            pass
    await db.delete(project)
    await db.commit()
