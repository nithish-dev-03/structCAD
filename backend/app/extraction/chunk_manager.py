import asyncio
import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.engineering.units import (
    COUNT_FIELDS,
    DIMENSIONAL_FIELDS,
    parse_count_value,
    parse_dimensional_value_to_mm,
)
from app.extraction.reconciliation import reconcile_extractions
from app.extraction.schemas import (
    ExtractedFieldItem,
    GeminiLLMExtractionPayload,
    StructuredEngineeringExtraction,
)
from app.extraction.service import (
    DeterministicTextFallbackExtractor,
    GeminiLangChainExtractor,
    StructuralExtractor,
    chunk_engineering_content,
)
from app.integrations.google_genai.client import (
    AIConfigurationError,
    classify_gemini_exception_detailed,
    get_gemini_chat_model,
)
from app.models.engineering import ExtractedRecord, ExtractionChunk
from app.models.project import Document


@dataclass
class PersistentDocumentExtractionResult:
    structured: StructuredEngineeringExtraction
    total_chunks: int
    successful_chunks: int
    failed_chunks: int
    pending_chunks: int
    retry_pending_chunks: int
    blocked_by_quota_chunks: int
    retried_chunks: int
    ai_status: str
    document_status: str


def compute_extraction_version() -> str:
    cfg = get_settings()
    prompt_v = getattr(cfg, "EXTRACTION_PROMPT_VERSION", "v2.0")
    model = cfg.GOOGLE_MODEL or "unconfigured"
    return f"{prompt_v}:{model}"


def compute_normalized_value(
    field_name: str,
    field_value: str | None,
    unit: str | None,
    *,
    project_default_units: str = "mm",
) -> tuple[str | None, str | None]:
    if field_value is None or str(field_value).strip() == "":
        return None, None
    fname = field_name.strip().lower()
    if fname in DIMENSIONAL_FIELDS or fname == "bbs_bar_diameter":
        mm_val, _, err = parse_dimensional_value_to_mm(
            field_value,
            unit,
            project_default_units=project_default_units,
            field_name=fname,
        )
        if err is None and mm_val is not None:
            return str(round(mm_val, 3)), "mm"
    if fname in COUNT_FIELDS:
        cnt, err = parse_count_value(field_value, unit)
        if err is None and cnt is not None:
            return str(cnt), "nos"
    return str(field_value).strip(), unit


def _hash_chunk_content(content: str) -> str:
    normalized = "\n".join(line.rstrip() for line in (content or "").splitlines()).strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _aggregate_chunk_status(
    chunks: list[ExtractionChunk], *, ai_unavailable: bool = False
) -> tuple[str, dict[str, int]]:
    total = len(chunks)
    succeeded = sum(1 for c in chunks if c.status == "succeeded")
    failed = sum(1 for c in chunks if c.status == "failed")
    pending = sum(1 for c in chunks if c.status == "pending")
    retry_pending = sum(1 for c in chunks if c.status == "retry_pending")
    blocked = sum(1 for c in chunks if c.status == "blocked_by_quota")
    retried = sum(1 for c in chunks if c.attempt_count > 1)

    counts = {
        "total_chunks": total,
        "successful_chunks": succeeded,
        "failed_chunks": failed,
        "pending_chunks": pending,
        "retry_pending_chunks": retry_pending,
        "blocked_by_quota_chunks": blocked,
        "retried_chunks": retried,
    }
    if total == 0:
        return "skipped", counts
    if ai_unavailable and succeeded == 0:
        return "unavailable", counts
    if succeeded == total:
        return "succeeded", counts
    if succeeded > 0 and (failed > 0 or pending > 0 or retry_pending > 0 or blocked > 0):
        return "partial", counts
    if blocked > 0 or retry_pending > 0:
        return "retry_pending", counts
    if failed > 0:
        return "failed", counts
    return "pending", counts


async def prepare_persistent_chunks(
    db: AsyncSession,
    *,
    project_id: str,
    owner_id: str,
    document: Document,
    chunk_specs: list[dict[str, str]],
    extraction_version: str,
) -> list[ExtractionChunk]:
    """Synchronize persistent ExtractionChunk rows idempotently.

    - Unchanged chunks (matching chunk_index + content_hash + extraction_version) retain status & cached payload.
    - Changed content or changed extraction_version invalidates only stale chunks and unverified AI records
      tied to stale chunks, leaving unaffected chunks cached.
    """
    existing = list(
        (
            await db.scalars(
                select(ExtractionChunk)
                .where(
                    ExtractionChunk.project_id == project_id,
                    ExtractionChunk.owner_id == owner_id,
                    ExtractionChunk.document_id == document.id,
                )
                .order_by(ExtractionChunk.chunk_index.asc())
            )
        ).all()
    )
    by_idx = {c.chunk_index: c for c in existing}
    target_indices = set(range(len(chunk_specs)))
    stale_refs: list[str] = []

    # Remove extra chunks if document shrank
    for old_idx, old_chunk in list(by_idx.items()):
        if old_idx not in target_indices:
            stale_refs.append(old_chunk.source_reference)
            await db.delete(old_chunk)
            del by_idx[old_idx]

    result_chunks: list[ExtractionChunk] = []
    for idx, spec in enumerate(chunk_specs):
        chash = _hash_chunk_content(spec["content"])
        src_ref = (spec.get("source_reference") or document.filename)[:255]
        sec_ctx = (spec.get("section_context") or "")[:255] or None
        existing_row = by_idx.get(idx)

        if (
            existing_row is not None
            and existing_row.content_hash == chash
            and existing_row.extraction_version == extraction_version
        ):
            existing_row.source_reference = src_ref
            existing_row.section_context = sec_ctx
            result_chunks.append(existing_row)
            continue

        if existing_row is not None:
            stale_refs.append(existing_row.source_reference)
            existing_row.source_reference = src_ref
            existing_row.section_context = sec_ctx
            existing_row.content_hash = chash
            existing_row.extraction_version = extraction_version
            existing_row.extraction_method = "pending"
            existing_row.status = "pending"
            existing_row.attempt_count = 0
            existing_row.last_error_category = None
            existing_row.last_error_message = None
            existing_row.next_retry_at = None
            existing_row.extracted_payload = None
            result_chunks.append(existing_row)
        else:
            row = ExtractionChunk(
                project_id=project_id,
                owner_id=owner_id,
                document_id=document.id,
                chunk_index=idx,
                source_reference=src_ref,
                section_context=sec_ctx,
                content_hash=chash,
                extraction_version=extraction_version,
                extraction_method="pending",
                status="pending",
                attempt_count=0,
            )
            db.add(row)
            result_chunks.append(row)

    if stale_refs:
        await db.execute(
            delete(ExtractedRecord).where(
                ExtractedRecord.project_id == project_id,
                ExtractedRecord.owner_id == owner_id,
                ExtractedRecord.document_id == document.id,
                ExtractedRecord.verification_status == "unverified",
                ExtractedRecord.extraction_method.in_(
                    ["gemini_structured_extraction", "ai_structured_extraction", "merged_extraction"]
                ),
                ExtractedRecord.source_reference.in_(stale_refs),
            )
        )

    await db.flush()
    return result_chunks


async def execute_persistent_document_extraction(
    db: AsyncSession,
    *,
    project_id: str,
    owner_id: str,
    document: Document,
    task_type: str,
    extractor: StructuralExtractor,
    retry_failed_only: bool = False,
    deterministic_candidates: list[ExtractedFieldItem] | None = None,
) -> PersistentDocumentExtractionResult:
    """Execute resumable persistent chunk extraction and reconcile with deterministic evidence."""
    cfg = get_settings()
    content = document.extracted_text or ""
    det_fallback = await DeterministicTextFallbackExtractor().extract(
        filename=document.filename, content=content, task_type=task_type
    )
    det_items = list(det_fallback.items)
    if deterministic_candidates:
        det_items.extend(deterministic_candidates)

    is_gemini_extractor = isinstance(extractor, GeminiLangChainExtractor)
    extraction_version = compute_extraction_version() if is_gemini_extractor else f"custom:{type(extractor).__name__}"

    if is_gemini_extractor:
        chunk_specs = await asyncio.to_thread(
            chunk_engineering_content,
            content,
            filename=document.filename,
            max_chars=max(2000, int(getattr(cfg, "EXTRACTION_CHUNK_CHAR_LIMIT", 14000))),
        )
    else:
        chunk_specs = (
            [
                {
                    "source_reference": document.filename,
                    "section_context": f"{document.filename} (mock/custom extractor)",
                    "content": content,
                }
            ]
            if content.strip()
            else []
        )

    if not chunk_specs:
        return PersistentDocumentExtractionResult(
            structured=StructuredEngineeringExtraction(
                detected_document_type="unclassified",
                summary=f"No readable text extracted from {document.filename}.",
                extraction_method="empty",
                ai_status="skipped",
                deterministic_status="succeeded" if det_items else "empty",
                items=det_items,
            ),
            total_chunks=0,
            successful_chunks=0,
            failed_chunks=0,
            pending_chunks=0,
            retry_pending_chunks=0,
            blocked_by_quota_chunks=0,
            retried_chunks=0,
            ai_status="skipped",
            document_status="failed" if not det_items else "needs_review",
        )

    persisted_chunks = await prepare_persistent_chunks(
        db,
        project_id=project_id,
        owner_id=owner_id,
        document=document,
        chunk_specs=chunk_specs,
        extraction_version=extraction_version,
    )

    # Identify chunks needing execution (skip already-succeeded cached chunks!)
    target_indices: list[int] = []
    for idx, ch in enumerate(persisted_chunks):
        if ch.status == "succeeded" and isinstance(ch.extracted_payload, dict):
            continue
        if retry_failed_only and ch.status == "succeeded":
            continue
        target_indices.append(idx)

    ai_unavailable = False
    first_error_msg: str | None = None
    first_error_cat: str | None = None

    if target_indices:
        if is_gemini_extractor:
            try:
                get_gemini_chat_model(cfg)
            except AIConfigurationError as exc:
                info = classify_gemini_exception_detailed(exc)
                ai_unavailable = True
                first_error_cat = info.error_category
                first_error_msg = info.diagnostic_message
                for idx in target_indices:
                    ch = persisted_chunks[idx]
                    ch.status = "failed"
                    ch.extraction_method = "unavailable"
                    ch.last_error_category = info.error_category
                    ch.last_error_message = info.diagnostic_message
                target_indices = []
            except Exception as exc:
                info = classify_gemini_exception_detailed(exc)
                first_error_cat = info.error_category
                first_error_msg = info.diagnostic_message
                for idx in target_indices:
                    ch = persisted_chunks[idx]
                    ch.status = "retry_pending" if info.is_retryable else "failed"
                    ch.attempt_count += 1
                    ch.last_error_category = info.error_category
                    ch.last_error_message = info.diagnostic_message
                target_indices = []

        if target_indices:
            sem = asyncio.Semaphore(max(1, int(getattr(cfg, "GEMINI_MAX_CONCURRENCY", 3))))
            quota_exhausted_event = asyncio.Event()
            quota_retry_after: float | None = None

            async def _run_chunk(idx: int) -> tuple[int, GeminiLLMExtractionPayload | None, Any | None]:
                nonlocal quota_retry_after
                async with sem:
                    if quota_exhausted_event.is_set():
                        return idx, None, ("quota_exceeded", "Blocked by Gemini API quota exhaustion; awaiting quota reset.", True, True, quota_retry_after)
                    spec = chunk_specs[idx]
                    try:
                        if is_gemini_extractor:
                            payload, attempts = await extractor.extract_chunk(
                                filename=document.filename,
                                task_type=task_type,
                                section_context=spec["section_context"],
                                chunk_content=spec["content"],
                            )
                            return idx, (payload, attempts), None
                        raw_ext = await extractor.extract(
                            filename=document.filename,
                            content=spec["content"],
                            task_type=task_type,
                        )
                        payload = GeminiLLMExtractionPayload(
                            detected_document_type=raw_ext.detected_document_type,
                            drawing_number=raw_ext.drawing_number,
                            revision=raw_ext.revision,
                            summary=raw_ext.summary,
                            annotations=list(raw_ext.annotations),
                            missing_fields=list(raw_ext.missing_fields),
                            items=list(raw_ext.items),
                        )
                        return idx, (payload, 1, raw_ext), None
                    except Exception as exc:
                        info = classify_gemini_exception_detailed(exc)
                        if info.is_quota_exhausted:
                            quota_retry_after = info.retry_after_seconds
                            quota_exhausted_event.set()
                        return idx, None, (
                            info.error_category,
                            info.diagnostic_message,
                            info.is_retryable,
                            info.is_quota_exhausted,
                            info.retry_after_seconds,
                        )

            outcomes = await asyncio.gather(*[_run_chunk(i) for i in target_indices])
            now = datetime.now(timezone.utc)
            for idx, ok_data, err_tuple in outcomes:
                ch = persisted_chunks[idx]
                if ok_data is not None:
                    if is_gemini_extractor:
                        payload, attempts_used = ok_data
                        eff_method = "gemini_structured_extraction"
                        ch.status = "succeeded"
                        ch.extraction_method = eff_method
                        ch.attempt_count += attempts_used
                        ch.last_error_category = None
                        ch.last_error_message = None
                        ch.next_retry_at = None
                        ch.extracted_payload = payload.model_dump()
                    else:
                        payload, attempts_used, raw_ext = ok_data
                        raw_ai_st = (raw_ext.ai_status or "succeeded").lower()
                        if raw_ai_st in {"unavailable", "failed", "retry_pending"} or raw_ext.fallback_used:
                            if raw_ai_st == "unavailable":
                                ai_unavailable = True
                            ch.status = "retry_pending" if raw_ai_st == "retry_pending" else "failed"
                            ch.extraction_method = raw_ext.extraction_method or "deterministic_regex_extraction"
                            ch.attempt_count += attempts_used
                            ch.last_error_category = raw_ext.error_category or (
                                "not_configured" if raw_ai_st == "unavailable" else "extraction_error"
                            )
                            ch.last_error_message = raw_ext.failure_reason
                            if first_error_msg is None and raw_ext.failure_reason:
                                first_error_cat = ch.last_error_category
                                first_error_msg = raw_ext.failure_reason
                            for fb_item in raw_ext.items:
                                det_items.append(
                                    fb_item.model_copy(
                                        update={
                                            "extraction_method": fb_item.extraction_method
                                            or raw_ext.extraction_method
                                            or "deterministic_regex_extraction"
                                        }
                                    )
                                )
                        else:
                            ch.status = "succeeded"
                            ch.extraction_method = raw_ext.extraction_method or "gemini_structured_extraction"
                            ch.attempt_count += attempts_used
                            ch.last_error_category = None
                            ch.last_error_message = None
                            ch.next_retry_at = None
                            ch.extracted_payload = payload.model_dump()
                elif err_tuple is not None:
                    err_cat, err_msg, is_retryable, is_quota, retry_after = err_tuple
                    ch.attempt_count += 1
                    ch.last_error_category = err_cat
                    ch.last_error_message = err_msg
                    if is_quota:
                        ch.status = "blocked_by_quota"
                        wait_s = retry_after if retry_after is not None else 300.0
                        ch.next_retry_at = now + timedelta(seconds=wait_s)
                    elif is_retryable:
                        ch.status = "retry_pending"
                        wait_s = retry_after if retry_after is not None else min(120.0, 15.0 * ch.attempt_count)
                        ch.next_retry_at = now + timedelta(seconds=wait_s)
                    else:
                        ch.status = "failed"
                        ch.next_retry_at = None
                    if first_error_msg is None:
                        first_error_cat = err_cat
                        first_error_msg = err_msg

            await db.flush()

    # Collect errors from any previously-failed chunks too if still unresolved
    for ch in persisted_chunks:
        if ch.status != "succeeded" and first_error_msg is None and ch.last_error_message:
            first_error_cat = ch.last_error_category
            first_error_msg = ch.last_error_message

    ai_status, counts = _aggregate_chunk_status(persisted_chunks, ai_unavailable=ai_unavailable)

    # Combine all succeeded cached/fresh chunks
    succeeded_payloads: list[tuple[ExtractionChunk, GeminiLLMExtractionPayload]] = []
    for ch in persisted_chunks:
        if ch.status == "succeeded" and isinstance(ch.extracted_payload, dict):
            succeeded_payloads.append(
                (ch, GeminiLLMExtractionPayload.model_validate(ch.extracted_payload))
            )

    if not succeeded_payloads:
        if first_error_msg is None and any(ch.last_error_message for ch in persisted_chunks):
            first_error_msg = next(
                (ch.last_error_message for ch in persisted_chunks if ch.last_error_message), None
            )
        # Preserve deterministic items cleanly without upgrading them to merged_extraction
        seen_det_k: set[tuple[str | None, str, str | None, str | None]] = set()
        deduped_det: list[ExtractedFieldItem] = []
        for it in det_items:
            k = (it.member_id, it.field_name, it.field_value, it.source_reference)
            if k not in seen_det_k:
                seen_det_k.add(k)
                deduped_det.append(it)
        det_method = (
            deduped_det[0].extraction_method
            if deduped_det and deduped_det[0].extraction_method
            else det_fallback.extraction_method
        )
        structured_fb = det_fallback.model_copy(
            update={
                "items": deduped_det,
                "extraction_method": det_method,
                "ai_status": ai_status,
                "fallback_used": True,
                "failure_reason": first_error_msg,
                "error_category": first_error_cat,
                "chunks_processed": counts["total_chunks"],
                "deterministic_extracted_count": len(deduped_det),
            }
        )
        doc_status = (
            "partial"
            if det_items and ai_status in {"retry_pending", "failed", "unavailable"}
            else ai_status
        )
        return PersistentDocumentExtractionResult(
            structured=structured_fb,
            ai_status=ai_status,
            document_status=doc_status,
            **counts,
        )

    detected_doc_type = next(
        (p.detected_document_type for _, p in succeeded_payloads if p.detected_document_type and p.detected_document_type != "unclassified"),
        "unclassified",
    )
    drawing_number = next((p.drawing_number for _, p in succeeded_payloads if p.drawing_number), None)
    revision = next((p.revision for _, p in succeeded_payloads if p.revision), None)
    summaries = list(dict.fromkeys(p.summary.strip() for _, p in succeeded_payloads if p.summary and p.summary.strip()))
    annotations = list(dict.fromkeys(a for _, p in succeeded_payloads for a in p.annotations if a))
    missing_fields = list(dict.fromkeys(m for _, p in succeeded_payloads for m in p.missing_fields if m))

    raw_ai_items: list[ExtractedFieldItem] = []
    for ch, p in succeeded_payloads:
        for item in p.items:
            if item.field_value is None or str(item.field_value).strip() == "":
                if item.field_name and item.field_name not in missing_fields:
                    missing_fields.append(item.field_name)
                continue
            raw_ai_items.append(
                item.model_copy(
                    update={
                        "extraction_method": item.extraction_method or ch.extraction_method or "gemini_structured_extraction",
                        "source_reference": item.source_reference or ch.source_reference or document.filename,
                    }
                )
            )

    reconciled = reconcile_extractions(
        ai_items=raw_ai_items,
        deterministic_items=det_items,
        default_ai_method="gemini_structured_extraction",
        default_det_method=det_fallback.extraction_method,
    )

    if reconciled.reconciled_count > 0 or (reconciled.ai_count > 0 and reconciled.deterministic_count > 0):
        top_method = "merged_extraction"
    elif reconciled.ai_count > 0 or not det_items:
        top_method = "gemini_structured_extraction"
    else:
        top_method = det_fallback.extraction_method

    if ai_status == "partial" and first_error_msg:
        annotations.append(
            f"Partial extraction ({counts['successful_chunks']}/{counts['total_chunks']} chunks succeeded): {first_error_msg}"
        )

    combined_summary = (
        " ".join(summaries[:2])
        if summaries
        else (
            f"Processed {counts['successful_chunks']}/{counts['total_chunks']} chunk(s) of {document.filename} "
            f"({reconciled.ai_count} AI parameter(s), {reconciled.reconciled_count} reconciled)."
        )
    )

    structured_out = StructuredEngineeringExtraction(
        detected_document_type=detected_doc_type,
        drawing_number=drawing_number,
        revision=revision,
        summary=combined_summary,
        annotations=annotations,
        missing_fields=missing_fields,
        items=reconciled.items,
        extraction_method=top_method,
        ai_status=ai_status,
        deterministic_status="succeeded" if det_items else "empty",
        fallback_used=(ai_status != "succeeded"),
        failure_reason=first_error_msg,
        error_category=first_error_cat,
        chunks_processed=counts["total_chunks"],
        ai_extracted_count=reconciled.ai_count,
        deterministic_extracted_count=reconciled.deterministic_count,
        reconciled_count=reconciled.reconciled_count,
        conflict_count=reconciled.conflict_count,
    )

    if ai_status == "partial":
        doc_status = "partial"
    elif reconciled.conflict_count > 0 or missing_fields:
        doc_status = "needs_review"
    else:
        doc_status = "succeeded"

    return PersistentDocumentExtractionResult(
        structured=structured_out,
        ai_status=ai_status,
        document_status=doc_status,
        **counts,
    )
