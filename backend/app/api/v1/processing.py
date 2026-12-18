from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    get_current_user,
    get_document_classifier_dep,
    get_extractor_dep,
    get_vector_store_dep,
)
from app.db.session import get_db, get_session_factory
from app.document_processors.classifier import DocumentClassifier
from app.embeddings.vector_store import ProjectVectorStore
from app.extraction.service import StructuralExtractor
from app.models.engineering import MissingInformation, ValidationResult
from app.models.user import User
from app.models.workflow import ProcessingJob, WorkflowCheckpoint
from app.repositories.project_repo import ProjectRepository
from app.schemas.engineering import (
    MissingInformationRead,
    ProcessingJobRead,
    ProcessRequest,
    ResumeJobRequest,
    ValidationRequest,
    ValidationResultRead,
    ValidationSummary,
)
from app.services.audit_service import record_audit_log
from app.validation.rules import TASK_REQUIRED_FIELDS, run_deterministic_validation
from app.workflows.graph import StructuralWorkflowRunner

router = APIRouter(tags=["Processing & Validation"])


async def _run_workflow_background(
    *,
    job_id: str,
    project_id: str,
    owner_id: str,
    task_type: str,
    document_ids: list[str] | None,
    extractor: StructuralExtractor,
    vector_store: ProjectVectorStore,
    document_classifier: DocumentClassifier,
) -> None:
    session_factory = get_session_factory()
    async with session_factory() as db:
        runner = StructuralWorkflowRunner(
            db,
            extractor=extractor,
            vector_store=vector_store,
            document_classifier=document_classifier,
        )
        try:
            await runner.run(
                job_id=job_id,
                project_id=project_id,
                owner_id=owner_id,
                task_type=task_type,
                document_ids=document_ids,
            )
        except Exception as exc:
            job = await db.get(ProcessingJob, job_id)
            if job:
                job.status = "failed"
                job.error_message = str(exc)
                await db.commit()


@router.post("/projects/{project_id}/process", response_model=ProcessingJobRead, status_code=202)
async def start_processing(
    project_id: str,
    payload: ProcessRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    extractor: StructuralExtractor = Depends(get_extractor_dep),
    vector_store: ProjectVectorStore = Depends(get_vector_store_dep),
    document_classifier: DocumentClassifier = Depends(get_document_classifier_dep),
    db: AsyncSession = Depends(get_db),
):
    """Queue and run the LangGraph multi-stage document processing & validation workflow."""
    await ProjectRepository.get_owned(db, project_id, current_user.id)

    active_job = await db.scalar(
        select(ProcessingJob).where(
            ProcessingJob.project_id == project_id,
            ProcessingJob.owner_id == current_user.id,
            ProcessingJob.task_type == payload.task_type,
            ProcessingJob.status.in_(["queued", "processing"]),
        )
    )
    if active_job:
        raise HTTPException(
            status_code=409,
            detail=(
                f"An active workflow ({active_job.id[:8]}) is already running for "
                f"task '{payload.task_type}'."
            ),
        )

    job = ProcessingJob(
        project_id=project_id,
        owner_id=current_user.id,
        job_type="langgraph_pipeline",
        task_type=payload.task_type,
        status="queued",
        current_stage="queued",
        progress_percent=0,
        logs=[],
    )
    db.add(job)
    await db.flush()
    await record_audit_log(
        db,
        user_id=current_user.id,
        project_id=project_id,
        action="WORKFLOW_STARTED",
        resource_type="processing_job",
        resource_id=job.id,
        details=f"Queued LangGraph pipeline for task {payload.task_type}",
    )
    await db.commit()
    await db.refresh(job)

    background_tasks.add_task(
        _run_workflow_background,
        job_id=job.id,
        project_id=project_id,
        owner_id=current_user.id,
        task_type=payload.task_type,
        document_ids=payload.document_ids,
        extractor=extractor,
        vector_store=vector_store,
        document_classifier=document_classifier,
    )
    return ProcessingJobRead.model_validate(job)


@router.get("/projects/{project_id}/jobs", response_model=list[ProcessingJobRead])
async def list_project_jobs(
    project_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await ProjectRepository.get_owned(db, project_id, current_user.id)
    rows = (
        await db.scalars(
            select(ProcessingJob)
            .where(
                ProcessingJob.project_id == project_id,
                ProcessingJob.owner_id == current_user.id,
            )
            .order_by(ProcessingJob.created_at.desc())
        )
    ).all()
    return [ProcessingJobRead.model_validate(r) for r in rows]


@router.get("/jobs/{job_id}", response_model=ProcessingJobRead)
async def get_job(
    job_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    job = await db.scalar(
        select(ProcessingJob).where(
            ProcessingJob.id == job_id,
            ProcessingJob.owner_id == current_user.id,
        )
    )
    if not job:
        raise HTTPException(status_code=404, detail="Processing job not found.")
    return ProcessingJobRead.model_validate(job)


@router.get("/jobs/{job_id}/results")
async def get_job_results(
    job_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    job = await db.scalar(
        select(ProcessingJob).where(
            ProcessingJob.id == job_id,
            ProcessingJob.owner_id == current_user.id,
        )
    )
    if not job:
        raise HTTPException(status_code=404, detail="Processing job not found.")
    return {
        "job": ProcessingJobRead.model_validate(job),
        "result_summary": job.result_summary,
    }


@router.post("/jobs/{job_id}/resume", response_model=ProcessingJobRead)
async def resume_job(
    job_id: str,
    payload: ResumeJobRequest,
    current_user: User = Depends(get_current_user),
    extractor: StructuralExtractor = Depends(get_extractor_dep),
    vector_store: ProjectVectorStore = Depends(get_vector_store_dep),
    document_classifier: DocumentClassifier = Depends(get_document_classifier_dep),
    db: AsyncSession = Depends(get_db),
):
    job = await db.scalar(
        select(ProcessingJob).where(
            ProcessingJob.id == job_id,
            ProcessingJob.owner_id == current_user.id,
        )
    )
    if not job:
        raise HTTPException(status_code=404, detail="Processing job not found.")
    if job.status in {"cancelled", "completed"}:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot resume job in '{job.status}' state.",
        )

    runner = StructuralWorkflowRunner(
        db,
        extractor=extractor,
        vector_store=vector_store,
        document_classifier=document_classifier,
    )
    resumed = await runner.resume(job=job, action=payload.action, notes=payload.notes)
    return ProcessingJobRead.model_validate(resumed)


@router.post("/jobs/{job_id}/cancel", response_model=ProcessingJobRead)
async def cancel_job(
    job_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Cancel an active or waiting_for_review workflow job."""
    job = await db.scalar(
        select(ProcessingJob).where(
            ProcessingJob.id == job_id,
            ProcessingJob.owner_id == current_user.id,
        )
    )
    if not job:
        raise HTTPException(status_code=404, detail="Processing job not found.")
    if job.status == "completed":
        raise HTTPException(status_code=409, detail="Completed workflow cannot be cancelled.")

    job.status = "cancelled"
    job.requires_human_action = False
    logs = list(job.logs or [])
    logs.append(
        {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "stage": "cancel",
            "level": "warning",
            "message": "Workflow cancelled by engineer.",
        }
    )
    job.logs = logs
    await db.commit()
    await db.refresh(job)
    return ProcessingJobRead.model_validate(job)


@router.delete("/jobs/{job_id}", status_code=204)
async def delete_job(
    job_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    job = await db.scalar(
        select(ProcessingJob).where(
            ProcessingJob.id == job_id,
            ProcessingJob.owner_id == current_user.id,
        )
    )
    if not job:
        raise HTTPException(status_code=404, detail="Processing job not found.")

    await db.execute(
        delete(WorkflowCheckpoint).where(
            WorkflowCheckpoint.job_id == job_id,
            WorkflowCheckpoint.owner_id == current_user.id,
        )
    )
    await db.delete(job)
    await db.commit()


@router.post("/projects/{project_id}/validate", response_model=ValidationSummary)
async def validate_project(
    project_id: str,
    payload: ValidationRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Execute deterministic engineering completeness, conflict, and bounds checks."""
    await ProjectRepository.get_owned(db, project_id, current_user.id)
    summary = await run_deterministic_validation(
        db, project_id=project_id, owner_id=current_user.id, task_type=payload.task_type
    )
    await db.commit()
    return ValidationSummary(
        project_id=project_id,
        task_type=payload.task_type,
        overall_status=summary["overall_status"],
        available_inputs=summary["available_inputs"],
        required_inputs=summary["required_inputs"],
        missing_items=[MissingInformationRead.model_validate(m) for m in summary["missing_items"]],
        validation_results=[
            ValidationResultRead.model_validate(v) for v in summary["validation_results"]
        ],
        conflict_count=summary["conflict_count"],
        unverified_count=summary["unverified_count"],
    )


@router.get("/projects/{project_id}/validation", response_model=ValidationSummary)
async def get_project_validation(
    project_id: str,
    task_type: str = Query(default="footing_reinforcement_detail"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Fetch or compute the latest deterministic validation summary for a project."""
    await ProjectRepository.get_owned(db, project_id, current_user.id)
    missing = (
        await db.scalars(
            select(MissingInformation).where(
                MissingInformation.project_id == project_id,
                MissingInformation.owner_id == current_user.id,
                MissingInformation.task_type == task_type,
            )
        )
    ).all()
    results = (
        await db.scalars(
            select(ValidationResult).where(
                ValidationResult.project_id == project_id,
                ValidationResult.owner_id == current_user.id,
                ValidationResult.task_type == task_type,
            )
        )
    ).all()

    if not missing and not results:
        summary = await run_deterministic_validation(
            db, project_id=project_id, owner_id=current_user.id, task_type=task_type
        )
        await db.commit()
        return ValidationSummary(
            project_id=project_id,
            task_type=task_type,
            overall_status=summary["overall_status"],
            available_inputs=summary["available_inputs"],
            required_inputs=summary["required_inputs"],
            missing_items=[
                MissingInformationRead.model_validate(m) for m in summary["missing_items"]
            ],
            validation_results=[
                ValidationResultRead.model_validate(v) for v in summary["validation_results"]
            ],
            conflict_count=summary["conflict_count"],
            unverified_count=summary["unverified_count"],
        )

    required_fields = [
        f
        for f, _ in TASK_REQUIRED_FIELDS.get(
            task_type, TASK_REQUIRED_FIELDS["footing_reinforcement_detail"]
        )
    ]
    missing_fields_set = {m.field_name for m in missing if not m.is_resolved}
    available_inputs = [f for f in required_fields if f not in missing_fields_set]
    conflict_count = sum(1 for r in results if r.status == "conflict")
    failed_count = sum(1 for r in results if r.status == "failed")
    if conflict_count > 0:
        overall = "Conflicting Data"
    elif failed_count > 0:
        overall = "Generation Blocked"
    elif missing_fields_set:
        overall = "Incomplete"
    else:
        overall = "Ready for Generation"

    return ValidationSummary(
        project_id=project_id,
        task_type=task_type,
        overall_status=overall,
        available_inputs=available_inputs,
        required_inputs=required_fields,
        missing_items=[MissingInformationRead.model_validate(m) for m in missing],
        validation_results=[ValidationResultRead.model_validate(r) for r in results],
        conflict_count=conflict_count,
        unverified_count=0,
    )
