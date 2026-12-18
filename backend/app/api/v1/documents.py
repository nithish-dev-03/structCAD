from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_document_classifier_dep, get_ocr_provider_dep
from app.core.config import get_settings
from app.core.security import safe_resolve_path
from app.db.session import get_db
from app.document_processors.base import OCRProvider
from app.document_processors.classifier import DocumentClassifier
from app.models.engineering import ExtractedRecord
from app.models.user import User
from app.repositories.project_repo import ProjectRepository
from app.schemas.engineering import (
    BulkExtractionStatusUpdate,
    ExtractedRecordCreate,
    ExtractedRecordRead,
    ExtractedRecordUpdate,
)
from app.schemas.project import DocumentCategoryLiteral, DocumentRead, DocumentUpdate
from app.services.audit_service import record_audit_log
from app.services.document_service import DocumentService

router = APIRouter(tags=["Documents & Extraction"])


@router.post("/projects/{project_id}/documents", response_model=list[DocumentRead], status_code=201)
async def upload_documents(
    project_id: str,
    files: list[UploadFile] = File(...),
    category: Optional[DocumentCategoryLiteral] = Form(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ocr_provider: OCRProvider = Depends(get_ocr_provider_dep),
    document_classifier: DocumentClassifier = Depends(get_document_classifier_dep),
):
    """Upload one or more engineering documents, validate signatures, and run deterministic parsers."""
    docs = await DocumentService.upload_and_parse(
        db,
        project_id=project_id,
        owner_id=current_user.id,
        files=files,
        ocr_provider=ocr_provider,
        document_classifier=document_classifier,
        category_override=category,
    )
    return [DocumentRead.model_validate(d) for d in docs]


@router.get("/projects/{project_id}/documents", response_model=list[DocumentRead])
async def list_project_documents(
    project_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    docs = await DocumentService.list_by_project(
        db, project_id=project_id, owner_id=current_user.id
    )
    return [DocumentRead.model_validate(d) for d in docs]


@router.get("/documents/{document_id}", response_model=DocumentRead)
async def get_document(
    document_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    doc = await ProjectRepository.get_owned_document(db, document_id, current_user.id)
    return DocumentRead.model_validate(doc)


@router.patch("/documents/{document_id}", response_model=DocumentRead)
async def update_document(
    document_id: str,
    payload: DocumentUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    doc = await DocumentService.update_category(
        db,
        document_id=document_id,
        owner_id=current_user.id,
        category=payload.category,
    )
    return DocumentRead.model_validate(doc)


@router.post("/documents/{document_id}/retry", response_model=DocumentRead)
async def retry_document(
    document_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ocr_provider: OCRProvider = Depends(get_ocr_provider_dep),
    document_classifier: DocumentClassifier = Depends(get_document_classifier_dep),
):
    doc = await DocumentService.retry_parse(
        db,
        document_id=document_id,
        owner_id=current_user.id,
        ocr_provider=ocr_provider,
        document_classifier=document_classifier,
    )
    return DocumentRead.model_validate(doc)


@router.delete("/documents/{document_id}", status_code=204)
async def delete_document(
    document_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await DocumentService.delete_document(
        db, document_id=document_id, owner_id=current_user.id
    )


@router.get("/documents/{document_id}/download")
async def download_document(
    document_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    doc = await ProjectRepository.get_owned_document(db, document_id, current_user.id)
    settings = get_settings()
    file_path = safe_resolve_path(settings.upload_path, Path(doc.storage_key).name)
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Stored file not found.")
    return FileResponse(path=str(file_path), filename=doc.filename, media_type=doc.mime_type)


@router.get("/documents/{document_id}/extraction", response_model=list[ExtractedRecordRead])
async def get_document_extractions(
    document_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await ProjectRepository.get_owned_document(db, document_id, current_user.id)
    rows = (
        await db.scalars(
            select(ExtractedRecord).where(
                ExtractedRecord.document_id == document_id,
                ExtractedRecord.owner_id == current_user.id,
            )
        )
    ).all()
    return [ExtractedRecordRead.model_validate(r) for r in rows]


@router.get("/projects/{project_id}/extractions", response_model=list[ExtractedRecordRead])
async def list_project_extractions(
    project_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await ProjectRepository.get_owned(db, project_id, current_user.id)
    rows = (
        await db.scalars(
            select(ExtractedRecord)
            .where(
                ExtractedRecord.project_id == project_id,
                ExtractedRecord.owner_id == current_user.id,
            )
            .order_by(ExtractedRecord.created_at.desc())
        )
    ).all()
    return [ExtractedRecordRead.model_validate(r) for r in rows]


@router.post("/projects/{project_id}/extractions", response_model=ExtractedRecordRead, status_code=201)
async def create_manual_extraction(
    project_id: str,
    payload: ExtractedRecordCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Record a manual engineering input tagged explicitly as user_provided."""
    await ProjectRepository.get_owned(db, project_id, current_user.id)
    record = ExtractedRecord(
        project_id=project_id,
        owner_id=current_user.id,
        document_id=None,
        member_id=payload.member_id.strip().upper(),
        member_type=payload.member_type,
        field_name=payload.field_name.strip(),
        field_value=payload.field_value,
        unit=payload.unit,
        source_reference=f"user:{current_user.email}",
        original_text=payload.field_value,
        extraction_method="user_provided",
        confidence=1.0,
        verification_status="user_provided",
        is_inferred=False,
        notes=payload.notes,
    )
    db.add(record)
    await record_audit_log(
        db,
        user_id=current_user.id,
        project_id=project_id,
        action="MANUAL_INPUT_RECORDED",
        resource_type="extracted_record",
        details=f"{record.member_id}.{record.field_name}={record.field_value}",
    )
    await db.commit()
    await db.refresh(record)
    return ExtractedRecordRead.model_validate(record)


@router.patch("/extraction/{record_id}", response_model=ExtractedRecordRead)
async def update_extraction_record(
    record_id: str,
    payload: ExtractedRecordUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    record = await db.scalar(
        select(ExtractedRecord).where(
            ExtractedRecord.id == record_id,
            ExtractedRecord.owner_id == current_user.id,
        )
    )
    if not record:
        raise HTTPException(status_code=404, detail="Extraction record not found.")

    updates = payload.model_dump(exclude_unset=True)
    for k, v in updates.items():
        setattr(record, k, v)
    await db.commit()
    await db.refresh(record)
    return ExtractedRecordRead.model_validate(record)


@router.patch("/projects/{project_id}/extractions/bulk")
async def bulk_update_extraction_records(
    project_id: str,
    payload: BulkExtractionStatusUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Bulk-update verification_status for selected project extraction records with audit logging."""
    await ProjectRepository.get_owned(db, project_id, current_user.id)

    values_to_set: dict[str, object] = {"verification_status": payload.verification_status}
    if payload.notes is not None:
        values_to_set["notes"] = payload.notes

    res = await db.execute(
        update(ExtractedRecord)
        .where(
            ExtractedRecord.project_id == project_id,
            ExtractedRecord.owner_id == current_user.id,
            ExtractedRecord.id.in_(payload.record_ids),
        )
        .values(**values_to_set)
    )
    updated_count = int(res.rowcount or 0)
    await record_audit_log(
        db,
        user_id=current_user.id,
        project_id=project_id,
        action="EXTRACTION_BULK_REVIEWED",
        resource_type="extracted_record",
        details=f"Updated {updated_count} record(s) to verification_status={payload.verification_status}",
    )
    await db.commit()
    return {
        "updated_count": updated_count,
        "verification_status": payload.verification_status,
    }
