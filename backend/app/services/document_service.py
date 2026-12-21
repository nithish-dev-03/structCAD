import asyncio
import hashlib
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import case, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import safe_resolve_path
from app.db.pagination import paginate_scalars
from app.document_processors.base import OCRProvider
from app.document_processors.classifier import (
    DocumentClassifier,
    GeminiDocumentClassifier,
    validate_file_magic_and_extension,
)
from app.document_processors.registry import ProcessorRegistry
from app.engineering.member_taxonomy import (
    build_canonical_member_key,
    compute_evidence_hash,
    extract_member_level,
    extract_reinforcement_context,
)
from app.extraction.chunk_manager import compute_extraction_version, compute_normalized_value
from app.models.engineering import ExtractedRecord
from app.models.project import Document, DocumentChunk, DocumentVersion
from app.repositories.project_repo import ProjectRepository
from app.schemas.engineering import BulkExtractionStatusUpdate
from app.schemas.pagination import PaginationMeta
from app.services.audit_service import record_audit_log


class DocumentService:
    """Handles secure upload validation, storage, parsing, and provenance persistence."""

    @staticmethod
    async def upload_and_parse(
        db: AsyncSession,
        *,
        project_id: str,
        owner_id: str,
        files: list[UploadFile],
        ocr_provider: OCRProvider | None = None,
        document_classifier: DocumentClassifier | None = None,
        category_override: str | None = None,
    ) -> list[Document]:
        await ProjectRepository.get_owned(db, project_id, owner_id)
        settings = get_settings()
        registry = ProcessorRegistry(ocr_provider=ocr_provider)
        classifier = document_classifier or GeminiDocumentClassifier()
        created_docs: list[Document] = []

        for upload in files:
            raw_filename = Path(upload.filename or "unnamed").name
            ext = Path(raw_filename).suffix.lower()
            content = await upload.read()

            if len(content) > settings.max_upload_size_bytes:
                raise HTTPException(
                    status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                    detail=f"File '{raw_filename}' exceeds {settings.MAX_UPLOAD_SIZE_MB} MB limit.",
                )

            storage_filename = f"{uuid.uuid4().hex}{ext}"
            target_path = safe_resolve_path(settings.upload_path, storage_filename)
            target_path.write_bytes(content)

            valid, error_reason = validate_file_magic_and_extension(target_path, raw_filename)
            if not valid:
                target_path.unlink(missing_ok=True)
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=error_reason or "Invalid uploaded file.",
                )

            sha256 = hashlib.sha256(content).hexdigest()
            parsed, _ = await asyncio.to_thread(
                registry.process_file, target_path, raw_filename
            )
            metadata = dict(parsed.metadata or {})
            if category_override:
                effective_category = category_override
                metadata["category_override"] = True
                metadata["classification_source"] = "user_override"
                metadata["classification_reason"] = "Explicitly selected by engineer during upload."
            else:
                effective_category, cls_meta = await asyncio.to_thread(
                    classifier.classify, target_path, raw_filename, parsed
                )
                metadata.update(cls_meta)

            doc = Document(
                project_id=project_id,
                owner_id=owner_id,
                filename=raw_filename,
                file_extension=ext,
                mime_type=upload.content_type or "application/octet-stream",
                file_size_bytes=len(content),
                storage_key=storage_filename,
                sha256_hash=sha256,
                category=effective_category,
                processing_status=parsed.processing_status,
                parser_used=parsed.parser_used,
                support_level=parsed.support_level,
                error_message="; ".join(parsed.warnings) if parsed.warnings else None,
                extracted_text=parsed.extracted_text,
                metadata_json=metadata,
            )
            db.add(doc)
            await db.flush()

            db.add(
                DocumentVersion(
                    document_id=doc.id,
                    version_number=1,
                    storage_key=storage_filename,
                    sha256_hash=sha256,
                    revision_label="v1",
                )
            )

            await DocumentService._persist_parsed_artifacts(
                db,
                project_id=project_id,
                owner_id=owner_id,
                document_id=doc.id,
                parsed=parsed,
                include_chunks=True,
            )

            await record_audit_log(
                db,
                user_id=owner_id,
                project_id=project_id,
                action="DOCUMENT_UPLOADED",
                resource_type="document",
                resource_id=doc.id,
                details=f"Uploaded {raw_filename} ({doc.category}, status={doc.processing_status})",
            )
            created_docs.append(doc)

        await db.commit()
        for d in created_docs:
            await db.refresh(d)
        return created_docs

    @staticmethod
    async def _persist_parsed_artifacts(
        db: AsyncSession,
        *,
        project_id: str,
        owner_id: str,
        document_id: str,
        parsed,
        include_chunks: bool = True,
    ) -> None:
        if include_chunks:
            for idx, chunk in enumerate(parsed.chunks):
                db.add(
                    DocumentChunk(
                        project_id=project_id,
                        owner_id=owner_id,
                        document_id=document_id,
                        chunk_index=idx,
                        source_reference=chunk.source_reference,
                        content=chunk.content,
                    )
                )
        existing_keys: set[tuple[str | None, str, str | None, str | None]] = set()
        existing_hashes: set[str] = set()
        existing_rows = (
            await db.scalars(
                select(ExtractedRecord).where(
                    ExtractedRecord.project_id == project_id,
                    ExtractedRecord.document_id == document_id,
                )
            )
        ).all()
        for er in existing_rows:
            existing_keys.add(
                (
                    (er.member_id or "").strip().upper() or None,
                    er.field_name,
                    er.normalized_value or er.field_value,
                    er.source_reference,
                )
            )
            if er.evidence_hash:
                existing_hashes.add(er.evidence_hash)

        ext_ver = compute_extraction_version()
        for cand in parsed.structured_candidates:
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
                document_id=document_id,
                canonical_member_key=ckey,
                field_name=cand.field_name,
                normalized_value=norm_val or str(cand.field_value or ""),
                source_reference=cand.source_reference,
                extraction_version=ext_ver,
            )
            key = (
                (cand.member_id or "").strip().upper() or None,
                cand.field_name,
                norm_val or cand.field_value,
                cand.source_reference,
            )
            if key in existing_keys or ev_hash in existing_hashes:
                continue
            existing_keys.add(key)
            existing_hashes.add(ev_hash)
            db.add(
                ExtractedRecord(
                    project_id=project_id,
                    owner_id=owner_id,
                    document_id=document_id,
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

    @staticmethod
    async def retry_parse(
        db: AsyncSession,
        *,
        document_id: str,
        owner_id: str,
        ocr_provider: OCRProvider | None = None,
        document_classifier: DocumentClassifier | None = None,
    ) -> Document:
        doc = await ProjectRepository.get_owned_document(db, document_id, owner_id)
        settings = get_settings()
        file_path = safe_resolve_path(settings.upload_path, Path(doc.storage_key).name)
        if not file_path.exists():
            raise HTTPException(status_code=404, detail="Stored source file not found.")

        registry = ProcessorRegistry(ocr_provider=ocr_provider)
        classifier = document_classifier or GeminiDocumentClassifier()
        parsed, _ = await asyncio.to_thread(
            registry.process_file, file_path, doc.filename
        )
        previous_meta = dict(doc.metadata_json or {})
        keep_override = bool(previous_meta.get("category_override"))
        updated_meta = dict(parsed.metadata or {})
        if keep_override:
            updated_meta["category_override"] = True
            updated_meta["classification_source"] = "user_override"
        else:
            effective_category, cls_meta = await asyncio.to_thread(
                classifier.classify, file_path, doc.filename, parsed
            )
            doc.category = effective_category
            updated_meta.update(cls_meta)
        doc.parser_used = parsed.parser_used
        doc.support_level = parsed.support_level
        doc.processing_status = parsed.processing_status
        doc.extracted_text = parsed.extracted_text
        doc.metadata_json = updated_meta
        doc.error_message = "; ".join(parsed.warnings) if parsed.warnings else None

        await db.execute(
            delete(DocumentChunk).where(
                DocumentChunk.document_id == doc.id,
                DocumentChunk.owner_id == owner_id,
            )
        )
        await db.execute(
            delete(ExtractedRecord).where(
                ExtractedRecord.document_id == doc.id,
                ExtractedRecord.owner_id == owner_id,
                ExtractedRecord.extraction_method == "deterministic_parser",
            )
        )
        await DocumentService._persist_parsed_artifacts(
            db,
            project_id=doc.project_id,
            owner_id=owner_id,
            document_id=doc.id,
            parsed=parsed,
            include_chunks=True,
        )

        await db.commit()
        await db.refresh(doc)
        return doc

    @staticmethod
    async def update_category(
        db: AsyncSession,
        *,
        document_id: str,
        owner_id: str,
        category: str,
    ) -> Document:
        doc = await ProjectRepository.get_owned_document(db, document_id, owner_id)
        old_category = doc.category
        doc.category = category
        meta = dict(doc.metadata_json or {})
        meta["category_override"] = True
        meta["classification_source"] = "user_override"
        meta["classification_reason"] = "Manually reclassified by engineer."
        doc.metadata_json = meta
        await record_audit_log(
            db,
            user_id=owner_id,
            project_id=doc.project_id,
            action="DOCUMENT_CATEGORY_UPDATED",
            resource_type="document",
            resource_id=doc.id,
            details=f"Changed {doc.filename} category from {old_category} to {category}",
        )
        await db.commit()
        await db.refresh(doc)
        return doc

    @staticmethod
    async def delete_document(db: AsyncSession, *, document_id: str, owner_id: str) -> None:
        doc = await ProjectRepository.get_owned_document(db, document_id, owner_id)
        settings = get_settings()
        try:
            file_path = safe_resolve_path(settings.upload_path, Path(doc.storage_key).name)
            file_path.unlink(missing_ok=True)
        except ValueError:
            pass
        await db.delete(doc)
        await db.commit()

    @staticmethod
    def _build_document_filters(
        project_id: str,
        owner_id: str,
        *,
        search: str | None = None,
        category: str | None = None,
        processing_status: str | None = None,
    ) -> list[Any]:
        clauses: list[Any] = [
            Document.project_id == project_id,
            Document.owner_id == owner_id,
        ]
        if search and search.strip():
            clauses.append(Document.filename.ilike(f"%{search.strip()}%"))
        if category and category.strip() and category.strip().lower() != "all":
            clauses.append(Document.category == category.strip())
        if processing_status and processing_status.strip() and processing_status.strip().lower() != "all":
            st = processing_status.strip()
            if st == "attention":
                clauses.append(
                    Document.processing_status.in_(["partial_support", "ocr_required", "failed"])
                )
            else:
                clauses.append(Document.processing_status == st)
        return clauses

    @staticmethod
    async def list_by_project(
        db: AsyncSession, *, project_id: str, owner_id: str
    ) -> list[Document]:
        await ProjectRepository.get_owned(db, project_id, owner_id)
        return list(
            (
                await db.scalars(
                    select(Document)
                    .where(Document.project_id == project_id, Document.owner_id == owner_id)
                    .order_by(Document.created_at.desc(), Document.id.desc())
                )
            ).all()
        )

    @staticmethod
    async def list_by_project_paginated(
        db: AsyncSession,
        *,
        project_id: str,
        owner_id: str,
        page: int,
        page_size: int,
        search: str | None = None,
        category: str | None = None,
        processing_status: str | None = None,
    ) -> tuple[list[Document], PaginationMeta, dict[str, Any]]:
        await ProjectRepository.get_owned(db, project_id, owner_id)
        clauses = DocumentService._build_document_filters(
            project_id,
            owner_id,
            search=search,
            category=category,
            processing_status=processing_status,
        )
        stmt = (
            select(Document)
            .where(*clauses)
            .order_by(Document.created_at.desc(), Document.id.desc())
        )
        rows, pagination = await paginate_scalars(db, stmt=stmt, page=page, page_size=page_size)

        agg_row = (
            await db.execute(
                select(
                    func.count(Document.id),
                    func.sum(case((Document.processing_status == "parsed", 1), else_=0)),
                    func.sum(
                        case(
                            (Document.processing_status.in_(["partial_support", "ocr_required", "failed"]), 1),
                            else_=0,
                        )
                    ),
                    func.sum(case((Document.processing_status == "failed", 1), else_=0)),
                ).where(Document.project_id == project_id, Document.owner_id == owner_id)
            )
        ).one()
        summary = {
            "total_all": int(agg_row[0] or 0),
            "parsed_count": int(agg_row[1] or 0),
            "attention_count": int(agg_row[2] or 0),
            "failed_count": int(agg_row[3] or 0),
        }
        return rows, pagination, summary

    @staticmethod
    def build_extraction_filters(
        project_id: str,
        owner_id: str,
        *,
        search: str | None = None,
        verification_status: str | None = None,
        is_inferred: bool | None = None,
        member_id: str | None = None,
        member_type: str | None = None,
        field_name: str | None = None,
        document_id: str | None = None,
        extraction_method: str | None = None,
    ) -> list[Any]:
        clauses: list[Any] = [
            ExtractedRecord.project_id == project_id,
            ExtractedRecord.owner_id == owner_id,
        ]
        if search and search.strip():
            pat = f"%{search.strip()}%"
            clauses.append(
                or_(
                    ExtractedRecord.member_id.ilike(pat),
                    ExtractedRecord.field_name.ilike(pat),
                    ExtractedRecord.field_value.ilike(pat),
                    ExtractedRecord.source_reference.ilike(pat),
                )
            )
        if verification_status and verification_status.strip() and verification_status.strip().lower() != "all":
            vs = verification_status.strip()
            if vs == "conflict":
                vs = "conflicting"
            clauses.append(ExtractedRecord.verification_status == vs)
        if is_inferred is not None:
            clauses.append(ExtractedRecord.is_inferred.is_(bool(is_inferred)))
        if member_id and member_id.strip():
            clauses.append(func.upper(ExtractedRecord.member_id) == member_id.strip().upper())
        if member_type and member_type.strip() and member_type.strip().lower() != "all":
            clauses.append(ExtractedRecord.member_type == member_type.strip())
        if field_name and field_name.strip():
            clauses.append(ExtractedRecord.field_name == field_name.strip())
        if document_id and document_id.strip() and document_id.strip().lower() != "all":
            clauses.append(ExtractedRecord.document_id == document_id.strip())
        if extraction_method and extraction_method.strip() and extraction_method.strip().lower() != "all":
            clauses.append(ExtractedRecord.extraction_method == extraction_method.strip())
        return clauses

    @staticmethod
    async def list_extractions_paginated(
        db: AsyncSession,
        *,
        project_id: str,
        owner_id: str,
        page: int,
        page_size: int,
        search: str | None = None,
        verification_status: str | None = None,
        is_inferred: bool | None = None,
        member_id: str | None = None,
        member_type: str | None = None,
        field_name: str | None = None,
        document_id: str | None = None,
        extraction_method: str | None = None,
    ) -> tuple[list[ExtractedRecord], PaginationMeta, dict[str, Any]]:
        await ProjectRepository.get_owned(db, project_id, owner_id)
        clauses = DocumentService.build_extraction_filters(
            project_id,
            owner_id,
            search=search,
            verification_status=verification_status,
            is_inferred=is_inferred,
            member_id=member_id,
            member_type=member_type,
            field_name=field_name,
            document_id=document_id,
            extraction_method=extraction_method,
        )
        stmt = (
            select(ExtractedRecord)
            .where(*clauses)
            .order_by(ExtractedRecord.created_at.desc(), ExtractedRecord.id.desc())
        )
        rows, pagination = await paginate_scalars(db, stmt=stmt, page=page, page_size=page_size)

        agg_row = (
            await db.execute(
                select(
                    func.count(ExtractedRecord.id),
                    func.sum(case((ExtractedRecord.is_inferred.is_(False), 1), else_=0)),
                    func.sum(
                        case(
                            (
                                or_(
                                    ExtractedRecord.is_inferred.is_(True),
                                    ExtractedRecord.verification_status == "unverified",
                                ),
                                1,
                            ),
                            else_=0,
                        )
                    ),
                    func.sum(case((ExtractedRecord.verification_status == "verified", 1), else_=0)),
                    func.sum(case((ExtractedRecord.verification_status == "unverified", 1), else_=0)),
                ).where(
                    ExtractedRecord.project_id == project_id,
                    ExtractedRecord.owner_id == owner_id,
                )
            )
        ).one()
        summary = {
            "total_all": int(agg_row[0] or 0),
            "direct_facts_count": int(agg_row[1] or 0),
            "inferred_or_unverified_count": int(agg_row[2] or 0),
            "verified_count": int(agg_row[3] or 0),
            "unverified_count": int(agg_row[4] or 0),
        }
        return rows, pagination, summary

    @staticmethod
    async def bulk_update_extractions(
        db: AsyncSession,
        *,
        project_id: str,
        owner_id: str,
        payload: BulkExtractionStatusUpdate,
        actor_email: str | None = None,
    ) -> dict[str, Any]:
        """Process bulk verification/status updates safely in chunks inside a single transaction."""
        await ProjectRepository.get_owned(db, project_id, owner_id)
        settings = get_settings()
        max_records = max(1, settings.BULK_EXTRACTION_MAX_RECORDS)
        chunk_size = max(1, settings.BULK_EXTRACTION_CHUNK_SIZE)

        if payload.selection_scope == "all_matching":
            f = payload.filters
            clauses = DocumentService.build_extraction_filters(
                project_id,
                owner_id,
                search=f.search if f else None,
                verification_status=f.verification_status if f else None,
                is_inferred=f.is_inferred if f else None,
                member_id=f.member_id if f else None,
                member_type=f.member_type if f else None,
                field_name=f.field_name if f else None,
                document_id=f.document_id if f else None,
                extraction_method=f.extraction_method if f else None,
            )
            matching_count = int(
                (await db.scalar(select(func.count(ExtractedRecord.id)).where(*clauses))) or 0
            )
            if matching_count == 0:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="No extraction records in this project match the active filters.",
                )
            if matching_count > max_records:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        f"Filter selection matches {matching_count} records, exceeding the "
                        f"maximum bulk operation limit of {max_records}."
                    ),
                )
            target_ids = list(
                (
                    await db.scalars(
                        select(ExtractedRecord.id)
                        .where(*clauses)
                        .order_by(ExtractedRecord.created_at.desc(), ExtractedRecord.id.desc())
                    )
                ).all()
            )
            requested_count = len(target_ids)
            unique_ids = target_ids
        else:
            requested_count = len(payload.record_ids)
            if requested_count == 0:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="At least 1 record_id is required when selection_scope='selected_ids'.",
                )
            if requested_count > max_records:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        f"Bulk request supplied {requested_count} record IDs, exceeding the "
                        f"maximum bulk operation limit of {max_records}."
                    ),
                )
            unique_ids = list(dict.fromkeys(payload.record_ids))

        values_to_set: dict[str, object] = {
            "verification_status": payload.verification_status,
            "reviewed_by_user_id": owner_id,
            "reviewed_by": actor_email,
            "reviewed_at": datetime.now(timezone.utc),
        }
        if payload.notes is not None:
            values_to_set["notes"] = payload.notes
        if payload.review_reason is not None:
            values_to_set["review_reason"] = payload.review_reason

        updated_count = 0
        chunk_count = 0
        try:
            for start in range(0, len(unique_ids), chunk_size):
                chunk = unique_ids[start : start + chunk_size]
                chunk_count += 1
                res = await db.execute(
                    update(ExtractedRecord)
                    .where(
                        ExtractedRecord.project_id == project_id,
                        ExtractedRecord.owner_id == owner_id,
                        ExtractedRecord.id.in_(chunk),
                    )
                    .values(**values_to_set)
                )
                updated_count += int(res.rowcount or 0)

            unique_requested_count = len(unique_ids)
            not_found_count = max(0, unique_requested_count - updated_count)
            await record_audit_log(
                db,
                user_id=owner_id,
                project_id=project_id,
                action="EXTRACTION_BULK_REVIEWED",
                resource_type="extracted_record",
                details=(
                    f"Bulk review (scope={payload.selection_scope}, chunks={chunk_count}): "
                    f"requested={requested_count}, unique={unique_requested_count}, "
                    f"updated={updated_count}, not_found={not_found_count}, "
                    f"verification_status={payload.verification_status}"
                ),
            )
            await db.commit()
        except Exception:
            await db.rollback()
            raise

        return {
            "requested_count": requested_count,
            "unique_requested_count": len(unique_ids),
            "updated_count": updated_count,
            "not_found_count": max(0, len(unique_ids) - updated_count),
            "verification_status": payload.verification_status,
            "selection_scope": payload.selection_scope,
            "success": updated_count > 0 and updated_count == len(unique_ids),
        }
