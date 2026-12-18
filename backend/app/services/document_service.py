import asyncio
import hashlib
import uuid
from pathlib import Path

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import safe_resolve_path
from app.document_processors.base import OCRProvider
from app.document_processors.classifier import (
    DocumentClassifier,
    GeminiDocumentClassifier,
    validate_file_magic_and_extension,
)
from app.document_processors.registry import ProcessorRegistry
from app.models.engineering import ExtractedRecord
from app.models.project import Document, DocumentChunk, DocumentVersion
from app.repositories.project_repo import ProjectRepository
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
        existing_rows = (
            await db.scalars(
                select(ExtractedRecord).where(
                    ExtractedRecord.project_id == project_id,
                    ExtractedRecord.document_id == document_id,
                )
            )
        ).all()
        for er in existing_rows:
            existing_keys.add((er.member_id, er.field_name, er.field_value, er.source_reference))

        for cand in parsed.structured_candidates:
            key = (cand.member_id, cand.field_name, cand.field_value, cand.source_reference)
            if key in existing_keys:
                continue
            existing_keys.add(key)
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
    async def list_by_project(
        db: AsyncSession, *, project_id: str, owner_id: str
    ) -> list[Document]:
        await ProjectRepository.get_owned(db, project_id, owner_id)
        return list(
            (
                await db.scalars(
                    select(Document)
                    .where(Document.project_id == project_id, Document.owner_id == owner_id)
                    .order_by(Document.created_at.desc())
                )
            ).all()
        )
