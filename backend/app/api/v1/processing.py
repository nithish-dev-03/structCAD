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
from app.engineering.member_taxonomy import (
    MEMBER_TYPE_LABELS,
    classify_structural_member,
    detect_group_label_ids,
    is_scope_identifier,
    normalize_member_type,
)
from app.extraction.service import StructuralExtractor
from app.models.engineering import ExtractedRecord, StructuralMember
from app.models.project import Document
from app.models.user import User
from app.models.workflow import ProcessingJob, WorkflowCheckpoint
from app.repositories.project_repo import ProjectRepository
from app.schemas.engineering import (
    ConflictResolveRequest,
    MemberClassificationConfirmRequest,
    MemberRegistryEntryRead,
    MissingInformationRead,
    ProcessingJobRead,
    ProcessRequest,
    ResumeJobRequest,
    ValidationRequest,
    ValidationResultRead,
    ValidationSummary,
)
from app.services.audit_service import record_audit_log
from app.validation.rules import run_deterministic_validation
from app.workflows.graph import StructuralWorkflowRunner, apply_conflict_resolution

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
    try:
        resumed = await runner.resume(
            job=job,
            action=payload.action,
            notes=payload.notes,
            actor_email=current_user.email,
            selected_record_id=payload.selected_record_id,
            rejected_record_ids=payload.rejected_record_ids,
            record_ids=payload.record_ids,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ProcessingJobRead.model_validate(resumed)


@router.post("/projects/{project_id}/conflicts/resolve")
async def resolve_project_conflict(
    project_id: str,
    payload: ConflictResolveRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Resolve an engineering data conflict explicitly while preserving rejected records and audit history."""
    await ProjectRepository.get_owned(db, project_id, current_user.id)
    try:
        result = await apply_conflict_resolution(
            db,
            project_id=project_id,
            owner_id=current_user.id,
            actor_email=current_user.email,
            selected_record_id=payload.selected_record_id,
            rejected_record_ids=payload.rejected_record_ids,
            notes=payload.notes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    await db.commit()
    return result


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


def _build_validation_summary(project_id: str, summary: dict) -> ValidationSummary:
    return ValidationSummary(
        project_id=project_id,
        task_type=summary["task_type"],
        overall_status=summary["overall_status"],
        available_inputs=summary["available_inputs"],
        required_inputs=summary["required_inputs"],
        missing_items=[MissingInformationRead.model_validate(m) for m in summary["missing_items"]],
        validation_results=[
            ValidationResultRead.model_validate(v) for v in summary["validation_results"]
        ],
        conflict_count=summary["conflict_count"],
        unverified_count=summary["unverified_count"],
        compatible_members=summary.get("compatible_members", []),
        excluded_members=summary.get("excluded_members", []),
        members_needing_classification_review=summary.get(
            "members_needing_classification_review", []
        ),
    )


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
        db,
        project_id=project_id,
        owner_id=current_user.id,
        task_type=payload.task_type,
        selected_members=payload.selected_members,
    )
    await db.commit()
    return _build_validation_summary(project_id, summary)


@router.get("/projects/{project_id}/validation", response_model=ValidationSummary)
async def get_project_validation(
    project_id: str,
    task_type: str = Query(default="footing_reinforcement_detail"),
    selected_members: list[str] | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Fetch or compute the latest deterministic validation summary for a project."""
    await ProjectRepository.get_owned(db, project_id, current_user.id)
    summary = await run_deterministic_validation(
        db,
        project_id=project_id,
        owner_id=current_user.id,
        task_type=task_type,
        selected_members=selected_members,
    )
    await db.commit()
    return _build_validation_summary(project_id, summary)


@router.get("/projects/{project_id}/members", response_model=list[MemberRegistryEntryRead])
async def list_project_member_registry(
    project_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return authoritative project-scoped member registry with classification provenance & review status."""
    await ProjectRepository.get_owned(db, project_id, current_user.id)
    docs = (
        await db.scalars(
            select(Document).where(Document.project_id == project_id, Document.owner_id == current_user.id)
        )
    ).all()
    records = (
        await db.scalars(
            select(ExtractedRecord).where(
                ExtractedRecord.project_id == project_id,
                ExtractedRecord.owner_id == current_user.id,
                ExtractedRecord.verification_status != "rejected",
            )
        )
    ).all()
    existing_members = (
        await db.scalars(
            select(StructuralMember).where(
                StructuralMember.project_id == project_id,
                StructuralMember.owner_id == current_user.id,
            )
        )
    ).all()
    doc_texts = [(d.filename, d.extracted_text or "") for d in docs if d.extracted_text]
    members_by_code = {m.member_code.strip().upper(): m for m in existing_members}
    recs_by_code: dict[str, list[ExtractedRecord]] = {}
    for r in records:
        if r.member_id and not is_scope_identifier(r.member_id):
            recs_by_code.setdefault(r.member_id.strip().upper(), []).append(r)

    group_label_ids = detect_group_label_ids(set(members_by_code) | set(recs_by_code))
    all_codes = sorted(
        {
            c
            for c in set(members_by_code) | set(recs_by_code)
            if not is_scope_identifier(c) and c not in group_label_ids
        }
    )
    out: list[MemberRegistryEntryRead] = []
    for code in all_codes:
        cls = classify_structural_member(
            member_id=code,
            records=recs_by_code.get(code, []),
            document_texts=doc_texts,
            existing_member=members_by_code.get(code),
        )
        out.append(
            MemberRegistryEntryRead(
                member_id=cls.member_id,
                member_type=cls.member_type,
                member_type_label=MEMBER_TYPE_LABELS.get(cls.member_type, cls.member_type),
                classification_source=cls.classification_source,
                classification_confidence=cls.confidence,
                classification_status=cls.classification_status,
                supporting_sources=cls.supporting_sources,
                review_status=cls.review_status,
                needs_human_review=cls.needs_human_review,
                review_reason=cls.review_reason,
            )
        )
    return out


@router.post(
    "/projects/{project_id}/members/{member_id}/confirm-classification",
    response_model=MemberRegistryEntryRead,
)
async def confirm_member_classification(
    project_id: str,
    member_id: str,
    payload: MemberClassificationConfirmRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Engineer confirmation/assignment of a member's authoritative canonical classification."""
    await ProjectRepository.get_owned(db, project_id, current_user.id)
    clean_id = member_id.strip().upper()
    canonical = normalize_member_type(payload.member_type)
    if canonical == "unknown":
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported or unknown member_type '{payload.member_type}'. Choose a concrete structural member type.",
        )

    existing = await db.scalar(
        select(StructuralMember).where(
            StructuralMember.project_id == project_id,
            StructuralMember.owner_id == current_user.id,
            StructuralMember.member_code == clean_id,
        )
    )
    recs = (
        await db.scalars(
            select(ExtractedRecord).where(
                ExtractedRecord.project_id == project_id,
                ExtractedRecord.owner_id == current_user.id,
                ExtractedRecord.member_id == clean_id,
            )
        )
    ).all()
    if not existing and not recs:
        raise HTTPException(
            status_code=404,
            detail=f"Member '{clean_id}' does not exist in this project; upload or extract member records first.",
        )

    refs = sorted({r.source_reference for r in recs if r.source_reference})
    cls_payload = {
        "member_id": clean_id,
        "member_type": canonical,
        "confidence": 1.0,
        "is_ambiguous": False,
        "needs_human_review": False,
        "member_found": True,
        "classification_source": f"engineer_confirmed:{current_user.email}",
        "classification_status": "confirmed",
        "review_status": "approved",
        "supporting_sources": refs,
        "review_reason": payload.notes,
    }
    if existing:
        dims = dict(existing.dimensions_json or {})
        dims["_classification"] = cls_payload
        existing.member_type = canonical
        existing.dimensions_json = dims
        existing.approval_status = "classification_confirmed"
    else:
        db.add(
            StructuralMember(
                project_id=project_id,
                owner_id=current_user.id,
                member_code=clean_id,
                member_type=canonical,
                units="mm",
                dimensions_json={"_classification": cls_payload},
                approval_status="classification_confirmed",
            )
        )

    await record_audit_log(
        db,
        user_id=current_user.id,
        project_id=project_id,
        action="MEMBER_CLASSIFICATION_CONFIRMED",
        resource_type="structural_member",
        details=f"Confirmed {clean_id} as {canonical}",
    )
    await db.commit()
    return MemberRegistryEntryRead(
        member_id=clean_id,
        member_type=canonical,
        member_type_label=MEMBER_TYPE_LABELS.get(canonical, canonical),
        classification_source=cls_payload["classification_source"],
        classification_confidence=1.0,
        classification_status="confirmed",
        supporting_sources=refs,
        review_status="approved",
        needs_human_review=False,
        review_reason=payload.notes,
    )
