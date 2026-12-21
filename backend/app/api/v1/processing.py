import asyncio
from datetime import datetime, timezone
from urllib.parse import unquote

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    get_current_user,
    get_document_classifier_dep,
    get_extractor_dep,
    get_vector_store_dep,
)
from app.db.pagination import paginate_scalars
from app.db.session import get_db, get_session_factory
from app.document_processors.classifier import DocumentClassifier
from app.embeddings.vector_store import ProjectVectorStore
from app.engineering.member_taxonomy import (
    MEMBER_TYPE_LABELS,
    build_canonical_member_key,
    build_document_context_index,
    classify_structural_member,
    detect_group_label_ids,
    extract_member_level,
    is_scope_identifier,
    normalize_member_type,
)
from app.extraction.service import StructuralExtractor
from app.models.engineering import ExtractedRecord, ExtractionChunk, StructuralMember
from app.models.project import Document
from app.models.user import User
from app.models.workflow import ProcessingJob, WorkflowCheckpoint
from app.repositories.project_repo import ProjectRepository
from app.schemas.engineering import (
    ChunkRetryResponse,
    ConflictResolveRequest,
    ExtractionChunkRead,
    MemberAliasApprovalRequest,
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
from app.schemas.pagination import PaginatedResponse
from app.services.audit_service import record_audit_log
from app.services.report_service import generate_complete_analysis_pdf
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


@router.get(
    "/projects/{project_id}/extraction-chunks",
    response_model=PaginatedResponse[ExtractionChunkRead],
)
async def list_project_extraction_chunks(
    project_id: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=500),
    document_id: str | None = Query(default=None),
    status: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List persistent extraction chunk records with status and error diagnostics."""
    await ProjectRepository.get_owned(db, project_id, current_user.id)
    clauses = [
        ExtractionChunk.project_id == project_id,
        ExtractionChunk.owner_id == current_user.id,
    ]
    if document_id:
        clauses.append(ExtractionChunk.document_id == document_id)
    if status and status.lower() != "all":
        clauses.append(ExtractionChunk.status == status)

    stmt = (
        select(ExtractionChunk)
        .where(*clauses)
        .order_by(ExtractionChunk.document_id.asc(), ExtractionChunk.chunk_index.asc())
    )
    rows, pagination = await paginate_scalars(db, stmt=stmt, page=page, page_size=page_size)
    return PaginatedResponse(
        items=[ExtractionChunkRead.model_validate(r) for r in rows],
        pagination=pagination,
    )


@router.post(
    "/projects/{project_id}/documents/{document_id}/retry-failed-chunks",
    response_model=ChunkRetryResponse,
)
async def retry_document_failed_chunks(
    project_id: str,
    document_id: str,
    task_type: str = Query(default="beam_reinforcement_detail"),
    current_user: User = Depends(get_current_user),
    extractor: StructuralExtractor = Depends(get_extractor_dep),
    vector_store: ProjectVectorStore = Depends(get_vector_store_dep),
    document_classifier: DocumentClassifier = Depends(get_document_classifier_dep),
    db: AsyncSession = Depends(get_db),
):
    """Retry only failed/pending/quota-blocked extraction chunks for a document, reusing succeeded chunks."""
    await ProjectRepository.get_owned(db, project_id, current_user.id)
    doc = await ProjectRepository.get_owned_document(db, document_id, current_user.id)
    if doc.project_id != project_id:
        raise HTTPException(status_code=404, detail="Document not found in project.")

    before_pending = (
        await db.scalars(
            select(ExtractionChunk).where(
                ExtractionChunk.project_id == project_id,
                ExtractionChunk.owner_id == current_user.id,
                ExtractionChunk.document_id == document_id,
                ExtractionChunk.status.in_(["failed", "retry_pending", "blocked_by_quota", "pending"]),
            )
        )
    ).all()
    retried_count = len(before_pending)

    runner = StructuralWorkflowRunner(
        db,
        extractor=extractor,
        vector_store=vector_store,
        document_classifier=document_classifier,
    )
    new_records, insight = await runner.extract_and_persist_document(
        doc=doc,
        project_id=project_id,
        owner_id=current_user.id,
        task_type=task_type,
        retry_failed_only=True,
    )

    # Refresh latest job insight & validation status if a job exists for this project
    latest_job = await db.scalar(
        select(ProcessingJob)
        .where(
            ProcessingJob.project_id == project_id,
            ProcessingJob.owner_id == current_user.id,
        )
        .order_by(ProcessingJob.created_at.desc())
    )
    if latest_job and isinstance(latest_job.result_summary, dict):
        rs = dict(latest_job.result_summary)
        insights = list(rs.get("ai_insights") or [])
        replaced = False
        for i, old_ins in enumerate(insights):
            if old_ins.get("document_id") == doc.id or old_ins.get("filename") == doc.filename:
                insights[i] = insight
                replaced = True
                break
        if not replaced and insight:
            insights.append(insight)
        rs["ai_insights"] = insights
        rs["partial_docs_count"] = sum(
            1 for x in insights if x.get("ai_status") in {"partial", "retry_pending"}
        )
        rs["incomplete_chunks_count"] = sum(
            int(x.get("failed_chunks", 0))
            + int(x.get("retry_pending_chunks", 0))
            + int(x.get("blocked_by_quota_chunks", 0))
            for x in insights
        )
        latest_job.result_summary = rs

    await record_audit_log(
        db,
        user_id=current_user.id,
        project_id=project_id,
        action="DOCUMENT_CHUNKS_RETRIED",
        resource_type="document",
        resource_id=doc.id,
        details=(
            f"Retried {retried_count} incomplete chunk(s) on {doc.filename}; "
            f"ai_status={insight.get('ai_status')}, new_records={new_records}"
        ),
    )
    await db.commit()

    return ChunkRetryResponse(
        project_id=project_id,
        document_id=doc.id,
        retried_chunks=retried_count,
        succeeded_chunks=int(insight.get("successful_chunks", 0)),
        failed_chunks=int(insight.get("failed_chunks", 0)),
        retry_pending_chunks=int(insight.get("retry_pending_chunks", 0)),
        blocked_by_quota_chunks=int(insight.get("blocked_by_quota_chunks", 0)),
        new_records_created=new_records,
        ai_status=str(insight.get("ai_status", "succeeded")),
        message=(
            f"Processed {doc.filename}: {insight.get('successful_chunks', 0)}/{insight.get('total_chunks', 0)} "
            f"chunks succeeded ({new_records} new record(s))."
        ),
    )


@router.post("/jobs/{job_id}/retry-failed-chunks", response_model=ChunkRetryResponse)
async def retry_job_failed_chunks(
    job_id: str,
    current_user: User = Depends(get_current_user),
    extractor: StructuralExtractor = Depends(get_extractor_dep),
    vector_store: ProjectVectorStore = Depends(get_vector_store_dep),
    document_classifier: DocumentClassifier = Depends(get_document_classifier_dep),
    db: AsyncSession = Depends(get_db),
):
    """Retry only failed/pending/quota-blocked extraction chunks across documents in a job."""
    job = await db.scalar(
        select(ProcessingJob).where(
            ProcessingJob.id == job_id,
            ProcessingJob.owner_id == current_user.id,
        )
    )
    if not job:
        raise HTTPException(status_code=404, detail="Processing job not found.")

    docs = (
        await db.scalars(
            select(Document).where(
                Document.project_id == job.project_id,
                Document.owner_id == current_user.id,
            )
        )
    ).all()

    runner = StructuralWorkflowRunner(
        db,
        extractor=extractor,
        vector_store=vector_store,
        document_classifier=document_classifier,
    )

    total_retried = 0
    total_succeeded = 0
    total_failed = 0
    total_retry_pending = 0
    total_blocked = 0
    total_new_records = 0
    updated_insights: list[dict] = []

    for doc in docs:
        doc_pending = (
            await db.scalars(
                select(ExtractionChunk).where(
                    ExtractionChunk.project_id == job.project_id,
                    ExtractionChunk.owner_id == current_user.id,
                    ExtractionChunk.document_id == doc.id,
                    ExtractionChunk.status.in_(["failed", "retry_pending", "blocked_by_quota", "pending"]),
                )
            )
        ).all()
        total_retried += len(doc_pending)
        new_cnt, ins = await runner.extract_and_persist_document(
            doc=doc,
            project_id=job.project_id,
            owner_id=current_user.id,
            task_type=job.task_type,
            retry_failed_only=True,
        )
        total_new_records += new_cnt
        total_succeeded += int(ins.get("successful_chunks", 0))
        total_failed += int(ins.get("failed_chunks", 0))
        total_retry_pending += int(ins.get("retry_pending_chunks", 0))
        total_blocked += int(ins.get("blocked_by_quota_chunks", 0))
        if ins:
            updated_insights.append(ins)

    val_summary = await run_deterministic_validation(
        db,
        project_id=job.project_id,
        owner_id=current_user.id,
        task_type=job.task_type,
    )
    partial_docs = sum(1 for x in updated_insights if x.get("ai_status") in {"partial", "retry_pending"})
    incomplete_chunks = total_failed + total_retry_pending + total_blocked
    prev_summary = dict(job.result_summary or {})
    job.result_summary = {
        **prev_summary,
        "validation_status": val_summary["overall_status"],
        "missing_count": len(val_summary["missing_items"]),
        "conflict_count": val_summary["conflict_count"],
        "unverified_count": val_summary["unverified_count"],
        "partial_docs_count": partial_docs,
        "incomplete_chunks_count": incomplete_chunks,
        "ai_insights": updated_insights,
    }
    logs = list(job.logs or [])
    logs.append(
        {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "stage": "retry_failed_chunks",
            "level": "info",
            "message": f"Retried {total_retried} incomplete chunk(s); {total_new_records} new record(s), remaining incomplete={incomplete_chunks}.",
        }
    )
    job.logs = logs

    await record_audit_log(
        db,
        user_id=current_user.id,
        project_id=job.project_id,
        action="JOB_CHUNKS_RETRIED",
        resource_type="processing_job",
        resource_id=job.id,
        details=f"Retried {total_retried} chunk(s), created {total_new_records} new records",
    )
    await db.commit()

    overall_ai_status = (
        "partial"
        if total_succeeded > 0 and incomplete_chunks > 0
        else ("retry_pending" if total_retry_pending + total_blocked > 0 else ("failed" if total_failed > 0 else "succeeded"))
    )
    return ChunkRetryResponse(
        project_id=job.project_id,
        retried_chunks=total_retried,
        succeeded_chunks=total_succeeded,
        failed_chunks=total_failed,
        retry_pending_chunks=total_retry_pending,
        blocked_by_quota_chunks=total_blocked,
        new_records_created=total_new_records,
        ai_status=overall_ai_status,
        message=(
            f"Retried {total_retried} incomplete chunk(s): {total_succeeded} succeeded, "
            f"{incomplete_chunks} still incomplete ({total_new_records} new record(s))."
        ),
    )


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
        unverified_fields_count=int(
            summary.get("unverified_fields_count", summary["unverified_count"])
        ),
        unverified_evidence_count=int(
            summary.get("unverified_evidence_count", summary["unverified_count"])
        ),
        compatible_members=summary.get("compatible_members", []),
        excluded_members=summary.get("excluded_members", []),
        members_needing_classification_review=summary.get(
            "members_needing_classification_review", []
        ),
        conflict_groups=summary.get("conflict_groups", []),
        duplicate_evidence_count=int(summary.get("duplicate_evidence_count", 0)),
        participating_conflict_records_count=int(
            summary.get("participating_conflict_records_count", 0)
        ),
        project_conflict_groups_count=int(summary.get("project_conflict_groups_count", 0)),
        incomplete_chunks_count=int(summary.get("incomplete_chunks_count", 0)),
        missing_field_explanations=summary.get("missing_field_explanations", []),
        record_metrics=summary.get("record_metrics", {}),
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
    def _classify_all() -> list[MemberRegistryEntryRead]:
        ctx_idx = build_document_context_index(doc_texts)
        results: list[MemberRegistryEntryRead] = []
        for code in all_codes:
            reg = members_by_code.get(code)
            cls = classify_structural_member(
                member_id=code,
                records=recs_by_code.get(code, []),
                context_index=ctx_idx,
                existing_member=reg,
            )
            results.append(
                MemberRegistryEntryRead(
                    member_id=cls.member_id,
                    canonical_key=cls.canonical_key
                    or (reg.canonical_key if reg else None)
                    or build_canonical_member_key(cls.member_id, cls.member_type, cls.level),
                    member_type=cls.member_type,
                    member_type_label=MEMBER_TYPE_LABELS.get(cls.member_type, cls.member_type),
                    level=cls.level or (reg.level if reg else None),
                    drawing_id=reg.drawing_id if reg else None,
                    revision=reg.revision if reg else None,
                    aliases=list(reg.aliases_json or []) if reg else [],
                    classification_source=cls.classification_source,
                    classification_confidence=cls.confidence,
                    classification_status=cls.classification_status,
                    supporting_sources=cls.supporting_sources,
                    review_status=cls.review_status,
                    needs_human_review=cls.needs_human_review,
                    review_reason=cls.review_reason,
                )
            )
        return results

    return await asyncio.to_thread(_classify_all)


@router.post(
    "/projects/{project_id}/members/{member_id:path}/confirm-classification",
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
    clean_id = unquote(member_id).strip().upper()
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
            func.upper(func.trim(StructuralMember.member_code)) == clean_id,
        )
    )
    recs = (
        await db.scalars(
            select(ExtractedRecord).where(
                ExtractedRecord.project_id == project_id,
                ExtractedRecord.owner_id == current_user.id,
                func.upper(func.trim(ExtractedRecord.member_id)) == clean_id,
            )
        )
    ).all()
    if not existing and not recs:
        raise HTTPException(
            status_code=404,
            detail=f"Member '{clean_id}' does not exist in this project; upload or extract member records first.",
        )

    eff_level = (
        payload.level.strip().upper()
        if payload.level and payload.level.strip()
        else (existing.level if existing and existing.level else extract_member_level(clean_id))
    )
    ckey = build_canonical_member_key(clean_id, canonical, eff_level)
    refs = sorted({r.source_reference for r in recs if r.source_reference})
    cls_payload = {
        "member_id": clean_id,
        "canonical_key": ckey,
        "member_type": canonical,
        "level": eff_level,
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
        existing.canonical_key = ckey
        existing.level = eff_level
        existing.dimensions_json = dims
        existing.approval_status = "classification_confirmed"
    else:
        existing = StructuralMember(
            project_id=project_id,
            owner_id=current_user.id,
            member_code=clean_id,
            member_type=canonical,
            canonical_key=ckey,
            level=eff_level,
            units="mm",
            dimensions_json={"_classification": cls_payload},
            approval_status="classification_confirmed",
        )
        db.add(existing)

    await record_audit_log(
        db,
        user_id=current_user.id,
        project_id=project_id,
        action="MEMBER_CLASSIFICATION_CONFIRMED",
        resource_type="structural_member",
        details=f"Confirmed {clean_id} ({ckey}) as {canonical}",
    )
    await db.commit()
    return MemberRegistryEntryRead(
        member_id=clean_id,
        canonical_key=ckey,
        member_type=canonical,
        member_type_label=MEMBER_TYPE_LABELS.get(canonical, canonical),
        level=eff_level,
        aliases=list(existing.aliases_json or []),
        classification_source=cls_payload["classification_source"],
        classification_confidence=1.0,
        classification_status="confirmed",
        supporting_sources=refs,
        review_status="approved",
        needs_human_review=False,
        review_reason=payload.notes,
    )


@router.post(
    "/projects/{project_id}/members/{member_id:path}/approve-alias",
    response_model=MemberRegistryEntryRead,
)
async def approve_member_alias(
    project_id: str,
    member_id: str,
    payload: MemberAliasApprovalRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Explicitly approve a controlled alias mapping from member_id -> target_member_id."""
    await ProjectRepository.get_owned(db, project_id, current_user.id)
    clean_id = unquote(member_id).strip().upper()
    target_id = payload.target_member_id.strip().upper()
    if clean_id == target_id:
        raise HTTPException(status_code=400, detail="Cannot map a member ID as an alias to itself.")

    member = await db.scalar(
        select(StructuralMember).where(
            StructuralMember.project_id == project_id,
            StructuralMember.owner_id == current_user.id,
            func.upper(func.trim(StructuralMember.member_code)) == clean_id,
        )
    )
    target_member = await db.scalar(
        select(StructuralMember).where(
            StructuralMember.project_id == project_id,
            StructuralMember.owner_id == current_user.id,
            func.upper(func.trim(StructuralMember.member_code)) == target_id,
        )
    )
    target_recs = (
        await db.scalars(
            select(ExtractedRecord).where(
                ExtractedRecord.project_id == project_id,
                ExtractedRecord.owner_id == current_user.id,
                func.upper(func.trim(ExtractedRecord.member_id)) == target_id,
                ExtractedRecord.verification_status != "rejected",
            )
        )
    ).all()
    if not target_member and not target_recs:
        raise HTTPException(
            status_code=404,
            detail=f"Target member '{target_id}' does not exist in project.",
        )

    target_type = normalize_member_type(
        payload.target_member_type
        or (target_member.member_type if target_member else None)
        or next((r.member_type for r in target_recs if r.member_type), None)
    )
    if member is not None:
        src_type = normalize_member_type(member.member_type)
        if src_type != "unknown" and target_type != "unknown" and src_type != target_type:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Cannot alias '{clean_id}' ({src_type}) to '{target_id}' ({target_type}) "
                    "across incompatible structural member types."
                ),
            )
    else:
        member = StructuralMember(
            project_id=project_id,
            owner_id=current_user.id,
            member_code=clean_id,
            member_type=target_type,
            canonical_key=build_canonical_member_key(clean_id, target_type),
            units="mm",
            dimensions_json={},
            aliases_json=[],
            approval_status="classification_confirmed",
        )
        db.add(member)

    ts = datetime.now(timezone.utc).isoformat()
    alias_entry = {
        "alias": clean_id,
        "target_member_id": target_id,
        "target_member_type": target_type,
        "source_evidence": payload.source_evidence or f"engineer:{current_user.email}",
        "status": "approved",
        "approved_by": current_user.email,
        "approved_at": ts,
        "notes": payload.notes,
    }
    aliases = [
        a
        for a in list(member.aliases_json or [])
        if not (isinstance(a, dict) and a.get("target_member_id") == target_id)
    ]
    aliases.append(alias_entry)
    member.aliases_json = aliases
    if member.member_type == "unknown" and target_type != "unknown":
        member.member_type = target_type
    member.canonical_key = build_canonical_member_key(
        clean_id, member.member_type, member.level
    )

    await record_audit_log(
        db,
        user_id=current_user.id,
        project_id=project_id,
        action="MEMBER_ALIAS_APPROVED",
        resource_type="structural_member",
        details=f"Approved controlled alias {clean_id} -> {target_id} ({target_type})",
    )
    await db.commit()
    return MemberRegistryEntryRead(
        member_id=clean_id,
        canonical_key=member.canonical_key,
        member_type=member.member_type,
        member_type_label=MEMBER_TYPE_LABELS.get(member.member_type, member.member_type),
        level=member.level,
        aliases=aliases,
        classification_source=f"alias_approved:{current_user.email}",
        classification_confidence=1.0,
        classification_status="confirmed",
        supporting_sources=[alias_entry["source_evidence"]],
        review_status="approved",
        needs_human_review=False,
        review_reason=payload.notes,
    )


@router.get("/projects/{project_id}/analysis-report/pdf")
async def download_complete_analysis_pdf(
    project_id: str,
    task_type: str = Query(default="footing_reinforcement_detail"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Export a complete multi-page PDF analysis report even when conflicts or missing inputs exist."""
    project = await ProjectRepository.get_owned(db, project_id, current_user.id)
    pdf_bytes, filename = await generate_complete_analysis_pdf(
        db,
        project=project,
        owner=current_user,
        task_type=task_type,
    )
    await record_audit_log(
        db,
        user_id=current_user.id,
        project_id=project_id,
        action="ANALYSIS_REPORT_PDF_EXPORTED",
        resource_type="project",
        resource_id=project_id,
        details=f"Exported complete analysis PDF for task={task_type} ({len(pdf_bytes)} bytes)",
    )
    await db.commit()
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )
