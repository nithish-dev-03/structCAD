import asyncio
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, StateGraph
from langgraph.types import Command, interrupt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import safe_resolve_path
from app.document_processors.base import ParsedDocumentResult
from app.document_processors.classifier import DocumentClassifier, GeminiDocumentClassifier
from app.document_processors.registry import ProcessorRegistry
from app.embeddings.vector_store import ProjectVectorStore
from app.extraction.service import StructuralExtractor, get_default_extractor
from app.models.engineering import ExtractedRecord
from app.models.project import Document, Project
from app.models.workflow import ProcessingJob, WorkflowCheckpoint
from app.validation.rules import run_deterministic_validation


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
    conflict_count: int
    missing_count: int
    unverified_count: int
    requires_human_action: bool
    human_action: str | None
    stage: str
    logs: list[dict[str, Any]]


def _build_ai_summary_message(
    *,
    task_type: str,
    validation_status: str,
    missing_count: int,
    conflict_count: int,
    unverified_count: int = 0,
    doc_count: int = 0,
    extracted_count: int = 0,
) -> str:
    task_label = task_type.replace("_", " ")
    intro = (
        f"Analyzed {doc_count} project document(s) for {task_label} and recorded {extracted_count} AI-extracted parameter(s). "
        if doc_count
        else f"Re-evaluated {task_label} validation gate. "
    )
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


_WORKFLOW_CHECKPOINTER = InMemorySaver()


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
            if doc.processing_status == "parsed" and doc.extracted_text and doc.extracted_text.strip():
                parsed_count += 1
                continue
            file_path = safe_resolve_path(settings.upload_path, Path(doc.storage_key).name)
            if not file_path.exists():
                continue
            parsed, _ = await asyncio.to_thread(
                self.registry.process_file, file_path, doc.filename
            )
            prev_meta = dict(doc.metadata_json or {})
            updated_meta = dict(parsed.metadata or {})
            if prev_meta.get("category_override"):
                updated_meta["category_override"] = True
                updated_meta["classification_source"] = "user_override"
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
            parsed_count += 1

        logs = _append_log(
            state, "extract_content", f"Processed content for {parsed_count} document(s)."
        )
        next_state = {**state, "stage": "extract_content", "logs": logs}
        await self._persist_checkpoint(next_state, "extract_content", 45)
        return next_state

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
            if not doc.extracted_text or not doc.extracted_text.strip():
                continue
            # Update progress before external LLM call so UI polling shows active document progress
            job = await self.db.get(ProcessingJob, state["job_id"])
            if job:
                job.current_stage = "extract_structural_info"
                job.progress_percent = 45 + int((idx - 1) / total_docs * 20)
                job.logs = _append_log(
                    {"logs": logs},
                    "extract_structural_info",
                    f"Extracting ({idx}/{len(docs)}): {doc.filename}",
                )
                await self.db.commit()

            structured = await self.extractor.extract(
                filename=doc.filename,
                content=doc.extracted_text,
                task_type=state["task_type"],
            )
            # Re-verify project/document still exist after external LLM call before inserting records
            if await self.db.get(Document, doc.id) is None:
                continue
            doc_created = 0
            for item in structured.items:
                # Avoid duplicating exact same deterministic record from same document
                existing = await self.db.scalar(
                    select(ExtractedRecord).where(
                        ExtractedRecord.project_id == state["project_id"],
                        ExtractedRecord.document_id == doc.id,
                        ExtractedRecord.member_id == item.member_id,
                        ExtractedRecord.field_name == item.field_name,
                        ExtractedRecord.field_value == item.field_value,
                    )
                )
                if existing:
                    continue
                self.db.add(
                    ExtractedRecord(
                        project_id=state["project_id"],
                        owner_id=state["owner_id"],
                        document_id=doc.id,
                        member_id=item.member_id,
                        member_type=item.member_type,
                        field_name=item.field_name,
                        field_value=item.field_value,
                        unit=item.unit,
                        source_reference=item.source_reference or doc.filename,
                        original_text=item.original_text,
                        extraction_method="ai_structured_extraction",
                        confidence=item.confidence,
                        verification_status="unverified",
                        is_inferred=item.is_inferred,
                    )
                )
                created += 1
                doc_created += 1

            ai_insights.append(
                {
                    "document_id": doc.id,
                    "filename": doc.filename,
                    "detected_document_type": structured.detected_document_type,
                    "drawing_number": structured.drawing_number,
                    "revision": structured.revision,
                    "summary": structured.summary
                    or f"Processed {doc.filename} ({len(structured.items)} item(s) identified).",
                    "annotations": list(structured.annotations[:8]),
                    "missing_fields": list(structured.missing_fields[:10]),
                    "extracted_count": doc_created,
                }
            )

        await self.db.flush()
        logs = _append_log(
            state,
            "extract_structural_info",
            f"Recorded {created} AI-extracted engineering field(s) with provenance.",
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
        return {
            "validation_status": validation_status,
            "missing_count": missing_count,
            "conflict_count": conflict_count,
            "unverified_count": unverified_count,
            "retrieved_references_count": len(state.get("retrieved_references", [])),
            "ai_summary_message": _build_ai_summary_message(
                task_type=state.get("task_type", "footing_reinforcement_detail"),
                validation_status=validation_status,
                missing_count=missing_count,
                conflict_count=conflict_count,
                unverified_count=unverified_count,
                doc_count=len(state.get("document_ids", [])),
                extracted_count=state.get("extracted_count", 0),
            ),
            "ai_insights": state.get("ai_insights", []),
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

    async def resume(self, *, job: ProcessingJob, action: str, notes: str | None = None) -> ProcessingJob:
        """Resume an interrupted workflow job from LangGraph checkpoint or durable DB state."""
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

        # Durable DB fallback when process restarted since original interrupt
        summary = await run_deterministic_validation(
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
                "message": f"Resumed by engineer (action={action}, notes={notes or 'none'}). Status={summary['overall_status']}.",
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
        prev_summary = dict(job.result_summary or {})
        missing_count = len(summary["missing_items"])
        conflict_count = summary["conflict_count"]
        unverified_count = summary["unverified_count"]
        job.result_summary = {
            **prev_summary,
            "validation_status": summary["overall_status"],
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
