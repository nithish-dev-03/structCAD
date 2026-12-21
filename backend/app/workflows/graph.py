import asyncio
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph
from langgraph.types import Command, interrupt
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import safe_resolve_path
from app.document_processors.base import ParsedDocumentResult
from app.document_processors.classifier import (
    DocumentClassifier,
    GeminiDocumentClassifier,
    is_non_design_reference_doc,
)
from app.document_processors.registry import ProcessorRegistry
from app.embeddings.vector_store import ProjectVectorStore
from app.engineering.member_taxonomy import (
    build_canonical_member_key,
    compute_evidence_hash,
    extract_member_level,
    extract_reinforcement_context,
)
from app.extraction.chunk_manager import (
    PersistentDocumentExtractionResult,
    compute_extraction_version,
    compute_normalized_value,
    execute_persistent_document_extraction,
)
from app.extraction.schemas import ExtractedFieldItem
from app.extraction.service import StructuralExtractor, get_default_extractor
from app.models.engineering import EngineeringPropertyReview, ExtractedRecord, StructuralMember
from app.models.project import Document, DocumentChunk, Project
from app.models.workflow import ProcessingJob, WorkflowCheckpoint
from app.services.audit_service import record_audit_log
from app.validation.rules import run_deterministic_validation
from app.workflows.checkpointer import DatabaseCheckpointSaver


class WorkflowState(TypedDict, total=False):
    job_id: str
    project_id: str
    owner_id: str
    task_type: str
    document_ids: list[str]
    classified_docs: list[dict[str, Any]]
    extracted_count: int
    ai_insights: list[dict[str, Any]]
    retrieved_references: list[dict[str, Any]]
    validation_status: str
    validation_fingerprint: str
    conflict_count: int
    missing_count: int
    unverified_count: int
    requires_human_action: bool
    human_action: str | None
    stage: str
    logs: list[dict[str, Any]]


async def compute_validation_fingerprint(
    db: AsyncSession, *, project_id: str, owner_id: str, task_type: str
) -> str:
    """Compute a deterministic fingerprint over all engineering records & classifications."""
    recs = (
        await db.scalars(
            select(ExtractedRecord)
            .where(
                ExtractedRecord.project_id == project_id,
                ExtractedRecord.owner_id == owner_id,
            )
            .order_by(ExtractedRecord.id.asc())
        )
    ).all()
    members = (
        await db.scalars(
            select(StructuralMember)
            .where(
                StructuralMember.project_id == project_id,
                StructuralMember.owner_id == owner_id,
            )
            .order_by(StructuralMember.member_code.asc())
        )
    ).all()
    prop_reviews = (
        await db.scalars(
            select(EngineeringPropertyReview)
            .where(
                EngineeringPropertyReview.project_id == project_id,
                EngineeringPropertyReview.owner_id == owner_id,
            )
            .order_by(EngineeringPropertyReview.id.asc())
        )
    ).all()
    payload = {
        "task_type": task_type,
        "records": [
            (
                r.id,
                r.member_id,
                r.member_type,
                r.field_name,
                r.field_value,
                r.unit,
                r.verification_status,
                r.notes,
            )
            for r in recs
        ],
        "members": [(m.member_code, m.member_type, m.approval_status) for m in members],
        "property_reviews": [
            (
                pr.id,
                pr.canonical_member_key,
                pr.canonical_field,
                pr.review_status,
                pr.corrected_value,
                pr.reviewed_at,
            )
            for pr in prop_reviews
        ],
    }
    raw = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


async def apply_conflict_resolution(
    db: AsyncSession,
    *,
    project_id: str,
    owner_id: str,
    actor_email: str,
    selected_record_id: str,
    rejected_record_ids: list[str] | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    """Resolve an engineering conflict explicitly while preserving rejected alternatives & audit trail."""
    selected = await db.scalar(
        select(ExtractedRecord).where(
            ExtractedRecord.id == selected_record_id,
            ExtractedRecord.project_id == project_id,
            ExtractedRecord.owner_id == owner_id,
        )
    )
    if selected is None:
        raise ValueError(f"Selected record '{selected_record_id}' was not found in project.")

    ts = datetime.now(timezone.utc).isoformat()
    note_suffix = f" Note: {notes}" if notes else ""
    existing_note = f"{selected.notes} | " if selected.notes else ""
    selected.verification_status = "verified"
    selected.notes = f"{existing_note}Resolved: selected by {actor_email} at {ts}.{note_suffix}"

    if rejected_record_ids:
        siblings = (
            await db.scalars(
                select(ExtractedRecord).where(
                    ExtractedRecord.id.in_(rejected_record_ids),
                    ExtractedRecord.project_id == project_id,
                    ExtractedRecord.owner_id == owner_id,
                    ExtractedRecord.id != selected_record_id,
                )
            )
        ).all()
    else:
        from app.engineering.field_normalization import normalize_engineering_field_name

        sel_norm = normalize_engineering_field_name(
            selected.field_name,
            member_type=selected.member_type,
            original_text=selected.original_text,
            source_reference=selected.source_reference,
        )
        same_member_records = (
            await db.scalars(
                select(ExtractedRecord).where(
                    ExtractedRecord.project_id == project_id,
                    ExtractedRecord.owner_id == owner_id,
                    ExtractedRecord.member_id == selected.member_id,
                    ExtractedRecord.id != selected_record_id,
                    ExtractedRecord.verification_status != "rejected",
                )
            )
        ).all()
        siblings = [
            sib
            for sib in same_member_records
            if normalize_engineering_field_name(
                sib.field_name,
                member_type=sib.member_type or selected.member_type,
                original_text=sib.original_text,
                source_reference=sib.source_reference,
            )
            == sel_norm
        ]

    rejected_ids: list[str] = []
    for sib in siblings:
        sib.verification_status = "rejected"
        sib_note = f"{sib.notes} | " if sib.notes else ""
        sib.notes = (
            f"{sib_note}Rejected by {actor_email} at {ts} in favor of {selected_record_id}.{note_suffix}"
        )
        rejected_ids.append(sib.id)

    await record_audit_log(
        db,
        user_id=owner_id,
        project_id=project_id,
        action="CONFLICT_RESOLVED",
        resource_type="extracted_record",
        resource_id=selected.id,
        details=(
            f"Resolved {selected.member_id}.{selected.field_name}={selected.field_value} {selected.unit or ''} "
            f"(selected={selected.id}, rejected={rejected_ids}){note_suffix}"
        ),
    )
    return {
        "selected_record_id": selected.id,
        "rejected_record_ids": rejected_ids,
        "member_id": selected.member_id,
        "field_name": selected.field_name,
        "resolved_at": ts,
    }


def classify_document_task_relevance(category: str | None, task_type: str) -> str:
    """Determine whether an uploaded document is primary, supporting_reference, or not_relevant_to_task."""
    cat = (category or "unclassified").strip().lower()
    if cat == "architectural_drawing":
        return "primary" if task_type == "architectural_plan_review" else "not_relevant_to_task"
    if cat in {"specification", "reference_cad"}:
        return "supporting_reference"
    if task_type == "footing_reinforcement_detail":
        if cat in {"foundation_drawing", "bar_bending_schedule", "reinforcement_schedule", "reinforcement_drawing"}:
            return "primary"
        if cat in {"structural_drawing", "spreadsheet"}:
            return "supporting_reference"
    elif task_type == "beam_reinforcement_detail":
        if cat in {"beam_column_detail", "bar_bending_schedule", "reinforcement_schedule", "reinforcement_drawing"}:
            return "primary"
        if cat in {"structural_drawing", "spreadsheet"}:
            return "supporting_reference"
    elif task_type == "column_reinforcement_detail":
        if cat in {"beam_column_detail", "bar_bending_schedule", "reinforcement_schedule", "reinforcement_drawing"}:
            return "primary"
        if cat in {"structural_drawing", "spreadsheet"}:
            return "supporting_reference"
    return "supporting_reference"


def _build_ai_summary_message(
    *,
    task_type: str,
    validation_status: str,
    missing_count: int,
    conflict_count: int,
    unverified_count: int = 0,
    doc_count: int = 0,
    extracted_count: int = 0,
    partial_docs_count: int = 0,
    blocked_chunks_count: int = 0,
) -> str:
    task_label = task_type.replace("_", " ")
    partial_note = (
        f"Warning: {partial_docs_count} document(s) have partial or pending chunk extraction "
        f"({blocked_chunks_count} incomplete/blocked chunk(s)); retry failed chunks before CAD generation. "
        if partial_docs_count > 0 or blocked_chunks_count > 0
        else ""
    )
    intro = (
        f"Analyzed {doc_count} project document(s) for {task_label} and recorded {extracted_count} extracted parameter(s). "
        if doc_count
        else f"Re-evaluated {task_label} validation gate. "
    ) + partial_note
    if validation_status in {"Ready for Generation", "Complete"}:
        return intro + "All required inputs and engineering checks passed—ready to generate DXF drawings and Bar Bending Schedules."
    if validation_status == "Conflicting Data":
        return (
            intro
            + f"Found {conflict_count} conflicting value(s) across documents"
            + (f" and {missing_count} missing field(s)" if missing_count else "")
            + ". Open Document Analysis or Completeness & Validation to review and reject incorrect duplicates before resuming."
        )
    if validation_status == "Generation Blocked":
        return (
            intro
            + "CAD generation is blocked because required structural/reinforcement inputs are missing or failed engineering bounds. Supply the missing parameters in Completeness & Validation."
        )
    if validation_status == "Incomplete":
        return (
            intro
            + f"{missing_count} required field(s) are still missing. Enter or verify the missing values in Completeness & Validation, then click Re-check & Resume."
        )
    if validation_status == "Needs Review":
        return (
            intro
            + f"{unverified_count} extracted value(s) are still unverified. Mark the required fields as Verified in Document Analysis, then click Re-check & Resume."
        )
    return intro + f"Current validation status: {validation_status}."


def _append_log(state: WorkflowState, stage: str, message: str, level: str = "info") -> list[dict[str, Any]]:
    logs = list(state.get("logs", []))
    logs.append(
        {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "stage": stage,
            "level": level,
            "message": message,
        }
    )
    return logs


_WORKFLOW_CHECKPOINTER = DatabaseCheckpointSaver()


class StructuralWorkflowRunner:
    """Modular LangGraph workflow orchestrating parsing, AI extraction, retrieval, validation, and HITL."""

    def __init__(
        self,
        db: AsyncSession,
        *,
        extractor: StructuralExtractor | None = None,
        vector_store: ProjectVectorStore | None = None,
        document_classifier: DocumentClassifier | None = None,
    ) -> None:
        self.db = db
        self.extractor = extractor or get_default_extractor()
        self.vector_store = vector_store or ProjectVectorStore()
        self.document_classifier = document_classifier or GeminiDocumentClassifier()
        self.registry = ProcessorRegistry()

    def build_graph(self):
        graph = StateGraph(WorkflowState)
        graph.add_node("load_documents", self._node_load_documents)
        graph.add_node("classify_documents", self._node_classify_documents)
        graph.add_node("extract_content", self._node_extract_content)
        graph.add_node("extract_structural_info", self._node_extract_structural_info)
        graph.add_node("normalize_and_retrieve", self._node_normalize_and_retrieve)
        graph.add_node("deterministic_validation", self._node_deterministic_validation)
        graph.add_node("human_review_gate", self._node_human_review_gate)
        graph.add_node("cad_ready", self._node_cad_ready)

        graph.set_entry_point("load_documents")
        graph.add_edge("load_documents", "classify_documents")
        graph.add_edge("classify_documents", "extract_content")
        graph.add_edge("extract_content", "extract_structural_info")
        graph.add_edge("extract_structural_info", "normalize_and_retrieve")
        graph.add_edge("normalize_and_retrieve", "deterministic_validation")
        graph.add_conditional_edges(
            "deterministic_validation",
            self._route_after_validation,
            {
                "human_review_gate": "human_review_gate",
                "cad_ready": "cad_ready",
            },
        )
        graph.add_edge("human_review_gate", "deterministic_validation")
        graph.add_edge("cad_ready", END)
        return graph.compile(checkpointer=_WORKFLOW_CHECKPOINTER)

    async def _persist_checkpoint(
        self,
        state: WorkflowState,
        node_name: str,
        progress: int,
        interrupted: bool = False,
        status_override: str | None = None,
    ) -> None:
        # Stop cleanly if the project was deleted while the background job was running
        project_exists = await self.db.get(Project, state["project_id"])
        if project_exists is None:
            raise RuntimeError("Project was deleted while workflow was running.")

        job = await self.db.get(ProcessingJob, state["job_id"])
        if job is None:
            raise RuntimeError("Processing job was deleted while workflow was running.")
        if job.status == "cancelled":
            raise RuntimeError("Processing job was cancelled by engineer.")
        job.current_stage = node_name
        job.progress_percent = progress
        job.logs = state.get("logs", [])
        job.requires_human_action = interrupted
        job.status = status_override or ("waiting_for_review" if interrupted else "processing")

        self.db.add(
            WorkflowCheckpoint(
                job_id=state["job_id"],
                project_id=state["project_id"],
                owner_id=state["owner_id"],
                thread_id=f"job-{state['job_id']}",
                node_name=node_name,
                state_json={
                    k: v
                    for k, v in state.items()
                    if k in {"stage", "validation_status", "conflict_count", "missing_count", "extracted_count"}
                },
                is_interrupted=interrupted,
            )
        )
        # Commit between stages so row locks are never held across external Gemini HTTP calls
        await self.db.commit()

    async def _node_load_documents(self, state: WorkflowState) -> WorkflowState:
        stmt = select(Document).where(
            Document.project_id == state["project_id"],
            Document.owner_id == state["owner_id"],
        )
        if state.get("document_ids"):
            stmt = stmt.where(Document.id.in_(state["document_ids"]))
        docs = (await self.db.scalars(stmt)).all()
        logs = _append_log(state, "load_documents", f"Loaded {len(docs)} project document(s).")
        next_state = {
            **state,
            "document_ids": [d.id for d in docs],
            "stage": "load_documents",
            "logs": logs,
        }
        await self._persist_checkpoint(next_state, "load_documents", 15)
        return next_state

    async def _node_classify_documents(self, state: WorkflowState) -> WorkflowState:
        settings = get_settings()
        docs = (
            await self.db.scalars(
                select(Document).where(
                    Document.project_id == state["project_id"],
                    Document.owner_id == state["owner_id"],
                    Document.id.in_(state.get("document_ids") or []),
                )
            )
        ).all()
        ai_reclassified: list[str] = []
        for d in docs:
            meta = dict(d.metadata_json or {})
            if meta.get("category_override") or meta.get("classification_source") in {
                "ai_gemini",
                "deterministic_parser",
                "user_override",
            }:
                continue
            file_path: Path | None = None
            try:
                candidate_path = safe_resolve_path(settings.upload_path, Path(d.storage_key).name)
                if candidate_path.exists():
                    file_path = candidate_path
            except ValueError:
                file_path = None
            parsed_stub = ParsedDocumentResult(
                parser_used=d.parser_used or "cached",
                support_level=d.support_level if d.support_level in {"full", "partial", "unsupported"} else "partial",
                processing_status=(
                    d.processing_status
                    if d.processing_status in {"parsed", "partial_support", "ocr_required", "failed"}
                    else "parsed"
                ),
                extracted_text=d.extracted_text or "",
                metadata=meta,
            )
            new_cat, cls_meta = await asyncio.to_thread(
                self.document_classifier.classify, file_path, d.filename, parsed_stub
            )
            if cls_meta.get("classification_source") == "ai_gemini":
                d.category = new_cat
                meta.update(cls_meta)
                d.metadata_json = meta
                ai_reclassified.append(f"{d.filename} -> {new_cat}")

        classified = [{"id": d.id, "filename": d.filename, "category": d.category} for d in docs]
        extra = f" (AI classified: {'; '.join(ai_reclassified)})" if ai_reclassified else ""
        logs = _append_log(
            state,
            "classify_documents",
            f"Verified document classifications: {', '.join(c['category'] for c in classified) or 'none'}.{extra}",
        )
        next_state = {**state, "classified_docs": classified, "stage": "classify_documents", "logs": logs}
        await self._persist_checkpoint(next_state, "classify_documents", 25)
        return next_state

    async def _node_extract_content(self, state: WorkflowState) -> WorkflowState:
        settings = get_settings()
        docs = (
            await self.db.scalars(
                select(Document).where(
                    Document.project_id == state["project_id"],
                    Document.owner_id == state["owner_id"],
                    Document.id.in_(state.get("document_ids") or []),
                )
            )
        ).all()
        parsed_count = 0
        for doc in docs:
            meta = dict(doc.metadata_json or {})
            needs_pdf_table_refresh = (
                doc.file_extension == ".pdf"
                and ("tables_detected" not in meta or "borderless_tables_detected" not in meta)
                and bool(doc.storage_key)
            )
            if (
                doc.processing_status == "parsed"
                and doc.extracted_text
                and doc.extracted_text.strip()
                and not needs_pdf_table_refresh
            ):
                parsed_count += 1
                continue
            try:
                file_path = safe_resolve_path(settings.upload_path, Path(doc.storage_key).name)
            except ValueError:
                file_path = None
            if file_path is None or not file_path.exists():
                if doc.extracted_text and doc.extracted_text.strip():
                    parsed_count += 1
                continue
            parsed, _ = await asyncio.to_thread(
                self.registry.process_file, file_path, doc.filename
            )
            prev_meta = dict(doc.metadata_json or {})
            updated_meta = dict(parsed.metadata or {})
            if prev_meta.get("category_override"):
                updated_meta["category_override"] = True
                updated_meta["classification_source"] = "user_override"
            elif prev_meta.get("classification_source") in {"ai_gemini", "deterministic_parser", "user_override"}:
                for k in ("classification_source", "classification_confidence", "classification_reason"):
                    if k in prev_meta:
                        updated_meta[k] = prev_meta[k]
            else:
                new_cat, cls_meta = await asyncio.to_thread(
                    self.document_classifier.classify, file_path, doc.filename, parsed
                )
                doc.category = new_cat
                updated_meta.update(cls_meta)
            doc.parser_used = parsed.parser_used
            doc.support_level = parsed.support_level
            doc.processing_status = parsed.processing_status
            doc.extracted_text = parsed.extracted_text
            doc.metadata_json = updated_meta
            doc.error_message = "; ".join(parsed.warnings) if parsed.warnings else None
            if parsed.chunks:
                await self.db.execute(
                    delete(DocumentChunk).where(
                        DocumentChunk.document_id == doc.id,
                        DocumentChunk.owner_id == state["owner_id"],
                    )
                )
                for c_idx, ch in enumerate(parsed.chunks):
                    self.db.add(
                        DocumentChunk(
                            project_id=state["project_id"],
                            owner_id=state["owner_id"],
                            document_id=doc.id,
                            chunk_index=c_idx,
                            source_reference=ch.source_reference,
                            content=ch.content,
                        )
                    )
            for cand in parsed.structured_candidates:
                existing_det = await self.db.scalar(
                    select(ExtractedRecord).where(
                        ExtractedRecord.project_id == state["project_id"],
                        ExtractedRecord.document_id == doc.id,
                        ExtractedRecord.member_id == cand.member_id,
                        ExtractedRecord.field_name == cand.field_name,
                        ExtractedRecord.field_value == cand.field_value,
                        ExtractedRecord.source_reference == cand.source_reference,
                    )
                )
                if existing_det:
                    continue
                norm_val, norm_unit = compute_normalized_value(
                    cand.field_name, cand.field_value, cand.unit
                )
                self.db.add(
                    ExtractedRecord(
                        project_id=state["project_id"],
                        owner_id=state["owner_id"],
                        document_id=doc.id,
                        member_id=cand.member_id,
                        member_type=cand.member_type,
                        field_name=cand.field_name,
                        field_value=cand.field_value,
                        unit=cand.unit,
                        normalized_value=norm_val,
                        normalized_unit=norm_unit,
                        source_reference=cand.source_reference,
                        original_text=cand.original_text,
                        extraction_method=cand.extraction_method,
                        confidence=cand.confidence,
                        verification_status="unverified",
                        is_inferred=cand.is_inferred,
                    )
                )
            parsed_count += 1

        logs = _append_log(
            state, "extract_content", f"Processed content for {parsed_count} document(s)."
        )
        next_state = {**state, "stage": "extract_content", "logs": logs}
        await self._persist_checkpoint(next_state, "extract_content", 45)
        return next_state

    async def extract_and_persist_document(
        self,
        *,
        doc: Document,
        project_id: str,
        owner_id: str,
        task_type: str,
        retry_failed_only: bool = False,
    ) -> tuple[int, dict[str, Any]]:
        """Run resumable persistent extraction & deterministic reconciliation for one document."""
        doc_meta = dict(doc.metadata_json or {})
        relevance = classify_document_task_relevance(doc.category, task_type)
        pages_processed = int(
            doc_meta.get("pages_processed")
            or doc_meta.get("page_count")
            or (len(doc_meta["sheets"]) if isinstance(doc_meta.get("sheets"), dict) else 1)
        )
        tables_detected = int(
            doc_meta.get("tables_detected")
            or (len(doc_meta["sheets"]) if isinstance(doc_meta.get("sheets"), dict) else 0)
        )
        tables_processed = int(
            doc_meta.get("tables_processed")
            or (len(doc_meta["sheets"]) if isinstance(doc_meta.get("sheets"), dict) else 0)
        )
        ocr_status = str(
            doc_meta.get("ocr_status")
            or (
                "completed"
                if doc_meta.get("ocr_used")
                else ("ocr_required" if doc.processing_status == "ocr_required" else "not_needed")
            )
        )
        doc_warnings = [w.strip() for w in (doc.error_message or "").split("; ") if w.strip()]

        if is_non_design_reference_doc(doc.filename, doc.extracted_text, doc.category):
            return 0, {
                "document_id": doc.id,
                "filename": doc.filename,
                "category": doc.category,
                "relevance_to_task": "not_relevant_to_task",
                "detected_document_type": "non_design_reference",
                "extraction_method": "skipped",
                "status_label": "Skipped",
                "ai_status": "skipped",
                "deterministic_status": "skipped",
                "document_status": "skipped",
                "total_chunks": 0,
                "successful_chunks": 0,
                "failed_chunks": 0,
                "pending_chunks": 0,
                "retry_pending_chunks": 0,
                "blocked_by_quota_chunks": 0,
                "retried_chunks": 0,
                "pages_processed": pages_processed,
                "tables_detected": tables_detected,
                "tables_processed": tables_processed,
                "ocr_status": ocr_status,
                "ai_extracted_count": 0,
                "deterministic_extracted_count": 0,
                "reconciled_count": 0,
                "conflicting_count": 0,
                "missing_fields_count": 0,
                "warnings": doc_warnings,
                "failure_reason": None,
                "summary": f"Skipped structural member extraction for '{doc.filename}' (non-design test matrix / dictionary / instructions).",
                "annotations": [],
                "missing_fields": [],
                "extracted_count": 0,
            }

        existing_det_rows = (
            await self.db.scalars(
                select(ExtractedRecord).where(
                    ExtractedRecord.project_id == project_id,
                    ExtractedRecord.owner_id == owner_id,
                    ExtractedRecord.document_id == doc.id,
                    ExtractedRecord.extraction_method.in_(
                        ["deterministic_parser", "deterministic_table_extraction", "ezdxf_entity_extraction"]
                    ),
                )
            )
        ).all()

        doc_created = 0
        det_candidate_items: list[ExtractedFieldItem] = []
        if existing_det_rows:
            for r in existing_det_rows:
                det_candidate_items.append(
                    ExtractedFieldItem(
                        member_id=r.member_id,
                        member_type=r.member_type,
                        field_name=r.field_name,
                        field_value=r.field_value,
                        unit=r.unit,
                        source_reference=r.source_reference,
                        original_text=r.original_text,
                        confidence=float(r.confidence or 0.95),
                        is_inferred=r.is_inferred,
                        extraction_method=r.extraction_method,
                    )
                )
        else:
            try:
                file_path = safe_resolve_path(get_settings().upload_path, Path(doc.storage_key).name)
            except ValueError:
                file_path = None
            if file_path is not None and file_path.exists():
                parsed_det, _ = await asyncio.to_thread(
                    self.registry.process_file, file_path, doc.filename
                )
                if parsed_det.metadata:
                    pages_processed = int(parsed_det.metadata.get("pages_processed") or parsed_det.metadata.get("page_count") or pages_processed)
                    tables_detected = int(parsed_det.metadata.get("tables_detected") or tables_detected)
                    tables_processed = int(parsed_det.metadata.get("tables_processed") or tables_processed)
                    ocr_status = str(parsed_det.metadata.get("ocr_status") or ocr_status)
                for cand in parsed_det.structured_candidates:
                    det_candidate_items.append(
                        ExtractedFieldItem(
                            member_id=cand.member_id,
                            member_type=cand.member_type,
                            field_name=cand.field_name,
                            field_value=cand.field_value,
                            unit=cand.unit,
                            source_reference=cand.source_reference,
                            original_text=cand.original_text,
                            confidence=cand.confidence,
                            is_inferred=cand.is_inferred,
                            extraction_method=cand.extraction_method,
                        )
                    )
                    norm_val, norm_unit = compute_normalized_value(
                        cand.field_name, cand.field_value, cand.unit
                    )
                    level = extract_member_level(
                        cand.member_id,
                        source_reference=cand.source_reference,
                        original_text=cand.original_text,
                    )
                    pos, zone = extract_reinforcement_context(
                        cand.field_name,
                        original_text=cand.original_text,
                        source_reference=cand.source_reference,
                    )
                    ckey = build_canonical_member_key(cand.member_id, cand.member_type, level)
                    ev_hash = compute_evidence_hash(
                        project_id=project_id,
                        document_id=doc.id,
                        canonical_member_key=ckey,
                        field_name=cand.field_name,
                        normalized_value=norm_val or str(cand.field_value or ""),
                        source_reference=cand.source_reference,
                        extraction_version=compute_extraction_version(),
                    )
                    existing_det = await self.db.scalar(
                        select(ExtractedRecord).where(
                            ExtractedRecord.project_id == project_id,
                            ExtractedRecord.document_id == doc.id,
                            ExtractedRecord.member_id == cand.member_id,
                            ExtractedRecord.field_name == cand.field_name,
                            ExtractedRecord.field_value == cand.field_value,
                            ExtractedRecord.source_reference == cand.source_reference,
                        )
                    )
                    if existing_det is None:
                        existing_det = await self.db.scalar(
                            select(ExtractedRecord).where(
                                ExtractedRecord.project_id == project_id,
                                ExtractedRecord.document_id == doc.id,
                                ExtractedRecord.evidence_hash == ev_hash,
                            )
                        )
                    if existing_det:
                        continue
                    self.db.add(
                        ExtractedRecord(
                            project_id=project_id,
                            owner_id=owner_id,
                            document_id=doc.id,
                            member_id=cand.member_id,
                            member_type=cand.member_type,
                            field_name=cand.field_name,
                            field_value=cand.field_value,
                            unit=cand.unit,
                            normalized_value=norm_val,
                            normalized_unit=norm_unit,
                            level=level,
                            reinforcement_position=pos,
                            reinforcement_zone=zone,
                            canonical_member_key=ckey,
                            evidence_hash=ev_hash,
                            source_reference=cand.source_reference,
                            original_text=cand.original_text,
                            extraction_method=cand.extraction_method,
                            confidence=cand.confidence,
                            verification_status="unverified",
                            is_inferred=cand.is_inferred,
                        )
                    )
                    doc_created += 1

        det_candidates_count = len(det_candidate_items)
        det_candidate_methods = [d.extraction_method for d in det_candidate_items if d.extraction_method]

        if not doc.extracted_text or not doc.extracted_text.strip():
            return doc_created, {
                "document_id": doc.id,
                "filename": doc.filename,
                "category": doc.category,
                "relevance_to_task": relevance,
                "detected_document_type": doc.category or "unclassified",
                "extraction_method": "ocr_required" if ocr_status == "ocr_required" else "empty",
                "status_label": "Needs review" if ocr_status == "ocr_required" else "Extraction failed",
                "ai_status": "skipped",
                "deterministic_status": "succeeded" if det_candidates_count > 0 else "empty",
                "document_status": "needs_review" if ocr_status == "ocr_required" else "failed",
                "total_chunks": 0,
                "successful_chunks": 0,
                "failed_chunks": 0,
                "pending_chunks": 0,
                "retry_pending_chunks": 0,
                "blocked_by_quota_chunks": 0,
                "retried_chunks": 0,
                "pages_processed": pages_processed,
                "tables_detected": tables_detected,
                "tables_processed": tables_processed,
                "ocr_status": ocr_status,
                "ai_extracted_count": 0,
                "deterministic_extracted_count": det_candidates_count,
                "reconciled_count": 0,
                "conflicting_count": 0,
                "missing_fields_count": 0,
                "warnings": doc_warnings,
                "failure_reason": (
                    "No machine-readable text extracted; OCR or manual review is required."
                    if ocr_status == "ocr_required"
                    else "Document produced no extractable text."
                ),
                "summary": doc.error_message or f"No readable text extracted from '{doc.filename}'.",
                "annotations": [],
                "missing_fields": [],
                "extracted_count": doc_created,
            }

        if doc.parser_used == "json_stdlib":
            return doc_created, {
                "document_id": doc.id,
                "filename": doc.filename,
                "category": doc.category,
                "relevance_to_task": relevance,
                "detected_document_type": doc.category or "specification",
                "extraction_method": det_candidate_methods[0] if det_candidate_methods else "deterministic_parser",
                "status_label": "Deterministic extracted",
                "ai_status": "skipped",
                "deterministic_status": "succeeded" if det_candidates_count > 0 else "empty",
                "document_status": "succeeded" if det_candidates_count > 0 else "needs_review",
                "total_chunks": 0,
                "successful_chunks": 0,
                "failed_chunks": 0,
                "pending_chunks": 0,
                "retry_pending_chunks": 0,
                "blocked_by_quota_chunks": 0,
                "retried_chunks": 0,
                "pages_processed": pages_processed,
                "tables_detected": tables_detected,
                "tables_processed": tables_processed,
                "ocr_status": ocr_status,
                "ai_extracted_count": 0,
                "deterministic_extracted_count": det_candidates_count,
                "reconciled_count": 0,
                "conflicting_count": 0,
                "missing_fields_count": 0,
                "warnings": doc_warnings,
                "failure_reason": None,
                "summary": f"Parsed structured JSON '{doc.filename}' ({doc_created} new candidate record(s), {det_candidates_count} total deterministic).",
                "annotations": [],
                "missing_fields": [],
                "extracted_count": doc_created,
            }

        chunk_res: PersistentDocumentExtractionResult = await execute_persistent_document_extraction(
            self.db,
            project_id=project_id,
            owner_id=owner_id,
            document=doc,
            task_type=task_type,
            extractor=self.extractor,
            retry_failed_only=retry_failed_only,
            deterministic_candidates=det_candidate_items,
        )
        if await self.db.get(Document, doc.id) is None:
            return doc_created, {}

        structured = chunk_res.structured
        ext_ver = compute_extraction_version()
        existing_doc_rows = (
            await self.db.scalars(
                select(ExtractedRecord).where(
                    ExtractedRecord.project_id == project_id,
                    ExtractedRecord.document_id == doc.id,
                )
            )
        ).all()
        by_exact_tuple: dict[tuple[str | None, str, str | None, str | None], ExtractedRecord] = {}
        by_ev_hash: dict[str, ExtractedRecord] = {}
        for er in existing_doc_rows:
            by_exact_tuple[
                ((er.member_id or "").strip().upper() or None, er.field_name, er.field_value, er.source_reference)
            ] = er
            if er.evidence_hash:
                by_ev_hash[er.evidence_hash] = er

        for item in structured.items:
            src_ref = item.source_reference or doc.filename
            item_method = (
                item.extraction_method
                or structured.extraction_method
                or "gemini_structured_extraction"
            )
            norm_val, norm_unit = compute_normalized_value(
                item.field_name, item.field_value, item.unit
            )
            level = extract_member_level(
                item.member_id,
                source_reference=src_ref,
                original_text=item.original_text,
            )
            pos, zone = extract_reinforcement_context(
                item.field_name,
                original_text=item.original_text,
                source_reference=src_ref,
            )
            ckey = build_canonical_member_key(item.member_id, item.member_type, level)
            ev_hash = compute_evidence_hash(
                project_id=project_id,
                document_id=doc.id,
                canonical_member_key=ckey,
                field_name=item.field_name,
                normalized_value=norm_val or str(item.field_value or ""),
                source_reference=src_ref,
                extraction_version=ext_ver,
            )
            exact_key = (
                (item.member_id or "").strip().upper() or None,
                item.field_name,
                item.field_value,
                src_ref,
            )
            existing = by_exact_tuple.get(exact_key) or by_ev_hash.get(ev_hash)
            if existing:
                if item_method == "merged_extraction" and existing.extraction_method != "merged_extraction":
                    existing.extraction_method = "merged_extraction"
                if item.evidence_notes and not existing.notes:
                    existing.notes = item.evidence_notes
                if structured.drawing_number and not existing.drawing_number:
                    existing.drawing_number = structured.drawing_number
                if structured.revision and not existing.revision:
                    existing.revision = structured.revision
                if not existing.evidence_hash:
                    existing.evidence_hash = ev_hash
                if not existing.canonical_member_key:
                    existing.canonical_member_key = ckey
                if pos and not existing.reinforcement_position:
                    existing.reinforcement_position = pos
                if zone and not existing.reinforcement_zone:
                    existing.reinforcement_zone = zone
                continue
            rec_obj = ExtractedRecord(
                project_id=project_id,
                owner_id=owner_id,
                document_id=doc.id,
                member_id=item.member_id,
                member_type=item.member_type,
                field_name=item.field_name,
                field_value=item.field_value,
                unit=item.unit,
                normalized_value=norm_val,
                normalized_unit=norm_unit,
                level=level,
                reinforcement_position=pos,
                reinforcement_zone=zone,
                canonical_member_key=ckey,
                evidence_hash=ev_hash,
                drawing_number=structured.drawing_number,
                revision=structured.revision,
                source_reference=src_ref,
                original_text=item.original_text,
                extraction_method=item_method,
                confidence=item.confidence,
                verification_status="unverified",
                is_inferred=item.is_inferred,
                notes=item.evidence_notes,
            )
            self.db.add(rec_obj)
            by_exact_tuple[exact_key] = rec_obj
            by_ev_hash[ev_hash] = rec_obj
            doc_created += 1

        ai_count = int(structured.ai_extracted_count or 0)
        if ai_count == 0 and chunk_res.ai_status == "succeeded":
            ai_count = sum(
                1
                for it in structured.items
                if (it.extraction_method or structured.extraction_method)
                in {"gemini_structured_extraction", "ai_structured_extraction", "merged_extraction"}
            )
        det_total = max(int(structured.deterministic_extracted_count or 0), det_candidates_count)
        reconciled_cnt = int(structured.reconciled_count or 0)
        conflicting_cnt = int(structured.conflict_count or 0)
        missing_cnt = len(structured.missing_fields or [])
        effective_method = structured.extraction_method
        if det_candidates_count > 0 and ai_count > 0:
            effective_method = "merged_extraction"
        elif det_candidates_count > 0 and ai_count == 0 and chunk_res.ai_status in {"unavailable", "failed", "retry_pending"}:
            effective_method = det_candidate_methods[0] if det_candidate_methods else "deterministic_table_extraction"

        eff_det_status = (
            "succeeded"
            if (det_total > 0 or structured.deterministic_status == "succeeded")
            else "empty"
        )
        if chunk_res.ai_status == "partial":
            status_label = "Partial"
        elif chunk_res.ai_status == "retry_pending":
            status_label = "Retry pending"
        elif chunk_res.ai_status == "failed" and ai_count == 0 and det_total == 0:
            status_label = "Extraction failed"
        elif chunk_res.ai_status == "unavailable" and det_total == 0:
            status_label = "AI unavailable"
        elif conflicting_cnt > 0 or ocr_status == "ocr_required":
            status_label = "Needs review"
        elif reconciled_cnt > 0 or (ai_count > 0 and det_total > 0):
            status_label = "Combined extraction"
        elif chunk_res.ai_status == "succeeded":
            status_label = "AI extracted"
        elif det_total > 0:
            status_label = "Deterministic extracted"
        elif missing_cnt > 0:
            status_label = "Needs review"
        else:
            status_label = "AI unavailable" if chunk_res.ai_status == "unavailable" else "Needs review"

        if structured.failure_reason:
            doc_warnings.append(structured.failure_reason)

        return doc_created, {
            "document_id": doc.id,
            "filename": doc.filename,
            "category": doc.category,
            "relevance_to_task": relevance,
            "detected_document_type": structured.detected_document_type,
            "drawing_number": structured.drawing_number,
            "revision": structured.revision,
            "extraction_method": effective_method,
            "status_label": status_label,
            "ai_status": chunk_res.ai_status,
            "deterministic_status": eff_det_status,
            "document_status": chunk_res.document_status,
            "total_chunks": chunk_res.total_chunks,
            "successful_chunks": chunk_res.successful_chunks,
            "failed_chunks": chunk_res.failed_chunks,
            "pending_chunks": chunk_res.pending_chunks,
            "retry_pending_chunks": chunk_res.retry_pending_chunks,
            "blocked_by_quota_chunks": chunk_res.blocked_by_quota_chunks,
            "retried_chunks": chunk_res.retried_chunks,
            "pages_processed": pages_processed,
            "tables_detected": tables_detected,
            "tables_processed": tables_processed,
            "ocr_status": ocr_status,
            "ai_extracted_count": ai_count,
            "deterministic_extracted_count": det_total,
            "reconciled_count": reconciled_cnt,
            "conflicting_count": conflicting_cnt,
            "missing_fields_count": missing_cnt,
            "warnings": list(dict.fromkeys(doc_warnings)),
            "failure_reason": structured.failure_reason,
            "error_category": structured.error_category,
            "summary": structured.summary
            or f"Processed {doc.filename} ({len(structured.items)} item(s) identified).",
            "annotations": list(structured.annotations[:8]),
            "missing_fields": list(structured.missing_fields[:10]),
            "extracted_count": doc_created,
        }

    async def _node_extract_structural_info(self, state: WorkflowState) -> WorkflowState:
        docs = (
            await self.db.scalars(
                select(Document).where(
                    Document.project_id == state["project_id"],
                    Document.owner_id == state["owner_id"],
                    Document.id.in_(state.get("document_ids") or []),
                )
            )
        ).all()
        created = 0
        ai_insights: list[dict[str, Any]] = []
        total_docs = max(len(docs), 1)
        logs = list(state.get("logs", []))
        for idx, doc in enumerate(docs, start=1):
            try:
                job = await self.db.get(ProcessingJob, state["job_id"])
                if job and doc.extracted_text and doc.extracted_text.strip() and doc.parser_used != "json_stdlib":
                    job.current_stage = "extract_structural_info"
                    job.progress_percent = 45 + int((idx - 1) / total_docs * 20)
                    job.logs = _append_log(
                        {"logs": logs},
                        "extract_structural_info",
                        f"Extracting ({idx}/{len(docs)}): {doc.filename}",
                    )
                    await self.db.commit()

                doc_created, insight = await self.extract_and_persist_document(
                    doc=doc,
                    project_id=state["project_id"],
                    owner_id=state["owner_id"],
                    task_type=state["task_type"],
                    retry_failed_only=False,
                )
                created += doc_created
                if insight:
                    ai_insights.append(insight)
            except Exception as doc_exc:
                err_msg = f"Extraction failed for '{doc.filename}': {doc_exc}"
                logs = _append_log({"logs": logs}, "extract_structural_info", err_msg, level="warning")
                ai_insights.append(
                    {
                        "document_id": doc.id,
                        "filename": doc.filename,
                        "category": doc.category,
                        "relevance_to_task": classify_document_task_relevance(doc.category, state["task_type"]),
                        "detected_document_type": doc.category or "unclassified",
                        "extraction_method": "failed",
                        "status_label": "Extraction failed",
                        "ai_status": "failed",
                        "deterministic_status": "empty",
                        "document_status": "failed",
                        "total_chunks": 0,
                        "successful_chunks": 0,
                        "failed_chunks": 0,
                        "pending_chunks": 0,
                        "retry_pending_chunks": 0,
                        "blocked_by_quota_chunks": 0,
                        "retried_chunks": 0,
                        "pages_processed": 1,
                        "tables_detected": 0,
                        "tables_processed": 0,
                        "ocr_status": "not_needed",
                        "ai_extracted_count": 0,
                        "deterministic_extracted_count": 0,
                        "reconciled_count": 0,
                        "conflicting_count": 0,
                        "missing_fields_count": 0,
                        "warnings": [err_msg],
                        "failure_reason": err_msg,
                        "error_category": "processing_error",
                        "summary": err_msg,
                        "annotations": [],
                        "missing_fields": [],
                        "extracted_count": 0,
                    }
                )

        await self.db.flush()
        logs = _append_log(
            {"logs": logs},
            "extract_structural_info",
            f"Recorded {created} extracted engineering field(s) with persistent chunk provenance.",
        )
        next_state = {
            **state,
            "extracted_count": created,
            "ai_insights": ai_insights,
            "stage": "extract_structural_info",
            "logs": logs,
        }
        await self._persist_checkpoint(next_state, "extract_structural_info", 65)
        return next_state

    async def _node_normalize_and_retrieve(self, state: WorkflowState) -> WorkflowState:
        indexed = await self.vector_store.index_project_chunks(
            self.db,
            project_id=state["project_id"],
            owner_id=state["owner_id"],
        )
        refs = await self.vector_store.search_similar_chunks(
            self.db,
            project_id=state["project_id"],
            owner_id=state["owner_id"],
            query=state["task_type"].replace("_", " "),
            top_k=4,
        )
        logs = _append_log(
            state,
            "normalize_and_retrieve",
            f"Indexed {indexed} new vector chunk(s); retrieved {len(refs)} scoped project reference(s).",
        )
        next_state = {
            **state,
            "retrieved_references": refs,
            "stage": "normalize_and_retrieve",
            "logs": logs,
        }
        await self._persist_checkpoint(next_state, "normalize_and_retrieve", 80)
        return next_state

    async def _node_deterministic_validation(self, state: WorkflowState) -> WorkflowState:
        summary = await run_deterministic_validation(
            self.db,
            project_id=state["project_id"],
            owner_id=state["owner_id"],
            task_type=state["task_type"],
        )
        fingerprint = await compute_validation_fingerprint(
            self.db,
            project_id=state["project_id"],
            owner_id=state["owner_id"],
            task_type=state["task_type"],
        )
        overall = summary["overall_status"]
        missing_count = len(summary["missing_items"])
        conflict_count = summary["conflict_count"]
        unverified_count = summary["unverified_count"]
        logs = _append_log(
            state,
            "deterministic_validation",
            f"Validation gate result: {overall} (missing={missing_count}, conflicts={conflict_count}).",
        )
        next_state = {
            **state,
            "validation_status": overall,
            "validation_fingerprint": fingerprint,
            "missing_count": missing_count,
            "conflict_count": conflict_count,
            "unverified_count": unverified_count,
            "stage": "deterministic_validation",
            "logs": logs,
        }
        await self._persist_checkpoint(next_state, "deterministic_validation", 90)
        return next_state

    @staticmethod
    def _route_after_validation(state: WorkflowState) -> str:
        status = state.get("validation_status", "Incomplete")
        if status in {"Ready for Generation", "Complete"}:
            return "cad_ready"
        return "human_review_gate"

    @staticmethod
    def _build_state_result_summary(state: WorkflowState) -> dict[str, Any]:
        validation_status = state.get("validation_status", "Incomplete")
        missing_count = state.get("missing_count", 0)
        conflict_count = state.get("conflict_count", 0)
        unverified_count = state.get("unverified_count", 0)
        insights = state.get("ai_insights", [])
        partial_docs = sum(
            1 for ins in insights if ins.get("ai_status") in {"partial", "retry_pending"}
        )
        blocked_chunks = sum(
            int(ins.get("failed_chunks", 0))
            + int(ins.get("retry_pending_chunks", 0))
            + int(ins.get("blocked_by_quota_chunks", 0))
            for ins in insights
        )
        return {
            "validation_status": validation_status,
            "validation_fingerprint": state.get("validation_fingerprint"),
            "resume_no_change": False,
            "missing_count": missing_count,
            "conflict_count": conflict_count,
            "unverified_count": unverified_count,
            "partial_docs_count": partial_docs,
            "incomplete_chunks_count": blocked_chunks,
            "retrieved_references_count": len(state.get("retrieved_references", [])),
            "ai_summary_message": _build_ai_summary_message(
                task_type=state.get("task_type", "footing_reinforcement_detail"),
                validation_status=validation_status,
                missing_count=missing_count,
                conflict_count=conflict_count,
                unverified_count=unverified_count,
                doc_count=len(state.get("document_ids", [])),
                extracted_count=state.get("extracted_count", 0),
                partial_docs_count=partial_docs,
                blocked_chunks_count=blocked_chunks,
            ),
            "ai_insights": insights,
        }

    async def _node_human_review_gate(self, state: WorkflowState) -> WorkflowState:
        logs = _append_log(
            state,
            "human_review_gate",
            f"Workflow paused at human-in-the-loop gate due to status '{state.get('validation_status')}'.",
            level="warning",
        )
        job = await self.db.get(ProcessingJob, state["job_id"])
        if job:
            job.result_summary = self._build_state_result_summary(state)
        paused_state = {
            **state,
            "requires_human_action": True,
            "stage": "human_review_gate",
            "logs": logs,
        }
        await self._persist_checkpoint(paused_state, "human_review_gate", 92, interrupted=True)

        resume_payload = interrupt(
            {
                "job_id": state["job_id"],
                "validation_status": state.get("validation_status"),
                "missing_count": state.get("missing_count", 0),
                "conflict_count": state.get("conflict_count", 0),
            }
        )
        action = (
            resume_payload.get("action", "continue")
            if isinstance(resume_payload, dict)
            else "continue"
        )
        notes = (
            resume_payload.get("notes") if isinstance(resume_payload, dict) else None
        )
        resumed_logs = _append_log(
            paused_state,
            "resume",
            f"Resumed by engineer (action={action}, notes={notes or 'none'}). Re-evaluating validation.",
        )
        return {
            **paused_state,
            "human_action": action,
            "logs": resumed_logs,
        }

    async def _node_cad_ready(self, state: WorkflowState) -> WorkflowState:
        logs = _append_log(
            state,
            "cad_ready",
            "All inputs verified and deterministic checks passed. Ready for CAD generation.",
        )
        job = await self.db.get(ProcessingJob, state["job_id"])
        if job:
            job.status = "completed"
            job.current_stage = "cad_ready"
            job.progress_percent = 100
            job.requires_human_action = False
            job.logs = logs
            job.result_summary = self._build_state_result_summary(state)
        next_state = {
            **state,
            "requires_human_action": False,
            "stage": "cad_ready",
            "logs": logs,
        }
        await self._persist_checkpoint(
            next_state, "cad_ready", 100, interrupted=False, status_override="completed"
        )
        return next_state

    async def run(self, *, job_id: str, project_id: str, owner_id: str, task_type: str, document_ids: list[str] | None = None) -> ProcessingJob:
        compiled = self.build_graph()
        config = {"configurable": {"thread_id": f"job-{job_id}"}}
        initial_state: WorkflowState = {
            "job_id": job_id,
            "project_id": project_id,
            "owner_id": owner_id,
            "task_type": task_type,
            "document_ids": document_ids or [],
            "logs": [],
        }
        await compiled.ainvoke(initial_state, config=config)
        await self.db.commit()
        job = await self.db.get(ProcessingJob, job_id)
        assert job is not None
        return job

    async def resume(
        self,
        *,
        job: ProcessingJob,
        action: str,
        notes: str | None = None,
        actor_email: str = "engineer",
        selected_record_id: str | None = None,
        rejected_record_ids: list[str] | None = None,
        record_ids: list[str] | None = None,
    ) -> ProcessingJob:
        """Resume an interrupted workflow job from durable LangGraph checkpoint with change & action validation."""
        # Handle explicit pause / cancel without spurious validation loops
        if action == "pause":
            logs = list(job.logs or [])
            logs.append(
                {
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "stage": "human_review_gate",
                    "level": "info",
                    "message": f"Workflow explicitly paused by {actor_email} (notes={notes or 'none'}).",
                }
            )
            job.logs = logs
            job.status = "waiting_for_review"
            job.requires_human_action = True
            await record_audit_log(
                self.db,
                user_id=job.owner_id,
                project_id=job.project_id,
                action="WORKFLOW_PAUSED",
                resource_type="processing_job",
                resource_id=job.id,
                details=f"Paused by {actor_email}: {notes or 'none'}",
            )
            await self.db.commit()
            await self.db.refresh(job)
            return job

        if action == "cancel":
            logs = list(job.logs or [])
            logs.append(
                {
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "stage": "cancel",
                    "level": "warning",
                    "message": f"Workflow cancelled by {actor_email} (notes={notes or 'none'}).",
                }
            )
            job.logs = logs
            job.status = "cancelled"
            job.requires_human_action = False
            await record_audit_log(
                self.db,
                user_id=job.owner_id,
                project_id=job.project_id,
                action="WORKFLOW_CANCELLED",
                resource_type="processing_job",
                resource_id=job.id,
                details=f"Cancelled by {actor_email}: {notes or 'none'}",
            )
            await self.db.commit()
            await self.db.refresh(job)
            return job

        # Execute explicit record/conflict review mutations if requested
        mutated_records = False
        if action == "resolve_conflict":
            if not selected_record_id:
                raise ValueError("resolve_conflict requires 'selected_record_id'.")
            await apply_conflict_resolution(
                self.db,
                project_id=job.project_id,
                owner_id=job.owner_id,
                actor_email=actor_email,
                selected_record_id=selected_record_id,
                rejected_record_ids=rejected_record_ids,
                notes=notes,
            )
            mutated_records = True
        elif action == "verify_record":
            target_ids = record_ids or ([selected_record_id] if selected_record_id else [])
            if not target_ids:
                raise ValueError("verify_record requires 'record_ids' or 'selected_record_id'.")
            rows = (
                await self.db.scalars(
                    select(ExtractedRecord).where(
                        ExtractedRecord.id.in_(target_ids),
                        ExtractedRecord.project_id == job.project_id,
                        ExtractedRecord.owner_id == job.owner_id,
                    )
                )
            ).all()
            ts = datetime.now(timezone.utc).isoformat()
            for r in rows:
                r.verification_status = "verified"
                if notes:
                    r.notes = f"{r.notes} | Verified by {actor_email} at {ts}: {notes}" if r.notes else f"Verified by {actor_email} at {ts}: {notes}"
            await record_audit_log(
                self.db,
                user_id=job.owner_id,
                project_id=job.project_id,
                action="WORKFLOW_RECORDS_VERIFIED",
                resource_type="processing_job",
                resource_id=job.id,
                details=f"Verified {len(rows)} record(s) by {actor_email}",
            )
            mutated_records = bool(rows)
        elif action == "reject_record":
            target_ids = record_ids or rejected_record_ids or ([selected_record_id] if selected_record_id else [])
            if not target_ids:
                raise ValueError("reject_record requires 'record_ids' or 'rejected_record_ids'.")
            rows = (
                await self.db.scalars(
                    select(ExtractedRecord).where(
                        ExtractedRecord.id.in_(target_ids),
                        ExtractedRecord.project_id == job.project_id,
                        ExtractedRecord.owner_id == job.owner_id,
                    )
                )
            ).all()
            ts = datetime.now(timezone.utc).isoformat()
            for r in rows:
                r.verification_status = "rejected"
                r.notes = (
                    f"{r.notes} | Rejected by {actor_email} at {ts}: {notes or 'rejected during review'}"
                    if r.notes
                    else f"Rejected by {actor_email} at {ts}: {notes or 'rejected during review'}"
                )
            await record_audit_log(
                self.db,
                user_id=job.owner_id,
                project_id=job.project_id,
                action="WORKFLOW_RECORDS_REJECTED",
                resource_type="processing_job",
                resource_id=job.id,
                details=f"Rejected {len(rows)} record(s) by {actor_email}",
            )
            mutated_records = bool(rows)

        if mutated_records:
            await self.db.commit()

        # Prevent misleading no-op resume cycles when nothing changed since interrupt
        prev_summary = dict(job.result_summary or {})
        prev_fp = prev_summary.get("validation_fingerprint")
        current_fp = await compute_validation_fingerprint(
            self.db,
            project_id=job.project_id,
            owner_id=job.owner_id,
            task_type=job.task_type,
        )
        if (
            not mutated_records
            and action in {"continue", "recheck"}
            and prev_fp is not None
            and current_fp == prev_fp
            and prev_summary.get("validation_status") not in {"Ready for Generation", "Complete"}
        ):
            logs = list(job.logs or [])
            logs.append(
                {
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "stage": "human_review_gate",
                    "level": "warning",
                    "message": (
                        f"Recheck requested by {actor_email} with no changes to records, conflicts, or classifications. "
                        "Workflow remains paused until blocking items are resolved."
                    ),
                }
            )
            job.logs = logs
            job.status = "waiting_for_review"
            job.current_stage = "human_review_gate"
            job.progress_percent = 92
            job.requires_human_action = True
            job.result_summary = {
                **prev_summary,
                "resume_no_change": True,
                "ai_summary_message": (
                    "No records, verifications, or classifications changed since pause. "
                    + str(prev_summary.get("ai_summary_message") or "Resolve remaining issues before resuming.")
                ),
            }
            await self.db.commit()
            await self.db.refresh(job)
            return job

        compiled = self.build_graph()
        config = {"configurable": {"thread_id": f"job-{job.id}"}}
        state_snap = await compiled.aget_state(config)
        if state_snap and state_snap.next:
            await compiled.ainvoke(
                Command(resume={"action": action, "notes": notes}),
                config=config,
            )
            await self.db.commit()
            await self.db.refresh(job)
            return job

        # Fallback only if thread checkpoint has not been initialized yet
        summary = await run_deterministic_validation(
            self.db,
            project_id=job.project_id,
            owner_id=job.owner_id,
            task_type=job.task_type,
        )
        new_fp = await compute_validation_fingerprint(
            self.db,
            project_id=job.project_id,
            owner_id=job.owner_id,
            task_type=job.task_type,
        )
        logs = list(job.logs or [])
        logs.append(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "stage": "resume",
                "level": "info",
                "message": f"Resumed by {actor_email} (action={action}, notes={notes or 'none'}). Status={summary['overall_status']}.",
            }
        )
        job.logs = logs
        if summary["overall_status"] in {"Ready for Generation", "Complete"}:
            job.status = "completed"
            job.current_stage = "cad_ready"
            job.progress_percent = 100
            job.requires_human_action = False
        else:
            job.status = "waiting_for_review"
            job.current_stage = "human_review_gate"
            job.progress_percent = 92
            job.requires_human_action = True
        missing_count = len(summary["missing_items"])
        conflict_count = summary["conflict_count"]
        unverified_count = summary["unverified_count"]
        job.result_summary = {
            **prev_summary,
            "validation_status": summary["overall_status"],
            "validation_fingerprint": new_fp,
            "resume_no_change": False,
            "missing_count": missing_count,
            "conflict_count": conflict_count,
            "unverified_count": unverified_count,
            "ai_summary_message": _build_ai_summary_message(
                task_type=job.task_type,
                validation_status=summary["overall_status"],
                missing_count=missing_count,
                conflict_count=conflict_count,
                unverified_count=unverified_count,
            ),
        }
        await self.db.commit()
        await self.db.refresh(job)
        return job
