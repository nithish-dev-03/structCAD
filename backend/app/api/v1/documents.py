from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select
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
    BulkExtractionStatusResponse,
    BulkExtractionStatusUpdate,
    BulkPropertyReviewRequest,
    BulkPropertyReviewResponse,
    CanonicalEngineeringPropertyRead,
    ExtractedRecordCreate,
    ExtractedRecordRead,
    ExtractedRecordUpdate,
    PropertyReviewRequest,
    SourcePreviewResponse,
)
from app.schemas.pagination import PaginatedResponse
from app.schemas.project import DocumentCategoryLiteral, DocumentRead, DocumentUpdate
from app.services.audit_service import record_audit_log
from app.services.document_service import DocumentService
from app.services.evidence_consolidation import (
    build_source_preview,
    bulk_review_canonical_properties,
    list_consolidated_properties_paginated,
    review_canonical_property,
)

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


@router.get("/projects/{project_id}/documents", response_model=PaginatedResponse[DocumentRead])
async def list_project_documents(
    project_id: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=500),
    search: Optional[str] = Query(default=None, max_length=256),
    category: Optional[str] = Query(default=None, max_length=64),
    processing_status: Optional[str] = Query(default=None, max_length=32),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    docs, pagination, summary = await DocumentService.list_by_project_paginated(
        db,
        project_id=project_id,
        owner_id=current_user.id,
        page=page,
        page_size=page_size,
        search=search,
        category=category,
        processing_status=processing_status,
    )
    return PaginatedResponse(
        items=[DocumentRead.model_validate(d) for d in docs],
        pagination=pagination,
        summary=summary,
    )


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


@router.get("/projects/{project_id}/extractions", response_model=PaginatedResponse[ExtractedRecordRead])
async def list_project_extractions(
    project_id: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=500),
    search: Optional[str] = Query(default=None, max_length=256),
    verification_status: Optional[str] = Query(default=None, max_length=32),
    is_inferred: Optional[bool] = Query(default=None),
    member_id: Optional[str] = Query(default=None, max_length=64),
    member_type: Optional[str] = Query(default=None, max_length=64),
    field_name: Optional[str] = Query(default=None, max_length=128),
    document_id: Optional[str] = Query(default=None, max_length=36),
    extraction_method: Optional[str] = Query(default=None, max_length=64),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    rows, pagination, summary = await DocumentService.list_extractions_paginated(
        db,
        project_id=project_id,
        owner_id=current_user.id,
        page=page,
        page_size=page_size,
        search=search,
        verification_status=verification_status,
        is_inferred=is_inferred,
        member_id=member_id,
        member_type=member_type,
        field_name=field_name,
        document_id=document_id,
        extraction_method=extraction_method,
    )
    return PaginatedResponse(
        items=[ExtractedRecordRead.model_validate(r) for r in rows],
        pagination=pagination,
        summary=summary,
    )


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
    record.reviewed_by_user_id = current_user.id
    record.reviewed_by = current_user.email
    record.reviewed_at = datetime.now(timezone.utc)
    await record_audit_log(
        db,
        user_id=current_user.id,
        project_id=record.project_id,
        action="EXTRACTION_RECORD_REVIEWED",
        resource_type="extracted_record",
        resource_id=record.id,
        details=f"{record.member_id}.{record.field_name} -> {record.verification_status}",
    )
    await db.commit()
    await db.refresh(record)
    return ExtractedRecordRead.model_validate(record)


@router.patch("/projects/{project_id}/extractions/bulk", response_model=BulkExtractionStatusResponse)
async def bulk_update_extraction_records(
    project_id: str,
    payload: BulkExtractionStatusUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Chunked, transaction-safe bulk verification_status update with audit logging."""
    result = await DocumentService.bulk_update_extractions(
        db,
        project_id=project_id,
        owner_id=current_user.id,
        payload=payload,
        actor_email=current_user.email,
    )
    return BulkExtractionStatusResponse(**result)


@router.get(
    "/projects/{project_id}/properties",
    response_model=PaginatedResponse[CanonicalEngineeringPropertyRead],
)
async def list_consolidated_properties(
    project_id: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=500),
    search: Optional[str] = Query(default=None, max_length=256),
    member_id: Optional[str] = Query(default=None, max_length=64),
    member_type: Optional[str] = Query(default=None, max_length=64),
    field_name: Optional[str] = Query(default=None, max_length=128),
    document_id: Optional[str] = Query(default=None, max_length=36),
    extraction_method: Optional[str] = Query(default=None, max_length=64),
    review_status: Optional[str] = Query(default=None, max_length=32),
    conflicts_only: Optional[bool] = Query(default=None),
    corroborated_only: Optional[bool] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return server-side paginated canonical engineering properties grouped with supporting evidence."""
    items, pagination, metrics = await list_consolidated_properties_paginated(
        db,
        project_id=project_id,
        owner_id=current_user.id,
        page=page,
        page_size=page_size,
        search=search,
        member_id=member_id,
        member_type=member_type,
        field_name=field_name,
        document_id=document_id,
        extraction_method=extraction_method,
        review_status=review_status,
        conflicts_only=conflicts_only,
        corroborated_only=corroborated_only,
    )
    return PaginatedResponse(
        items=[CanonicalEngineeringPropertyRead(**p) for p in items],
        pagination=pagination,
        summary=metrics,
    )


@router.post(
    "/projects/{project_id}/properties/review",
    response_model=CanonicalEngineeringPropertyRead,
)
async def review_project_property(
    project_id: str,
    payload: PropertyReviewRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Accept, reject, flag, request clarification, or correct a canonical engineering property."""
    updated = await review_canonical_property(
        db,
        project_id=project_id,
        owner_id=current_user.id,
        actor_email=current_user.email,
        property_key=payload.property_key,
        action=payload.action,
        selected_value=payload.selected_value,
        selected_unit=payload.selected_unit,
        selected_evidence_ids=payload.selected_evidence_ids,
        corrected_value=payload.corrected_value,
        corrected_unit=payload.corrected_unit,
        reason=payload.reason,
        provenance=payload.provenance,
        notes=payload.notes,
    )
    return CanonicalEngineeringPropertyRead(**updated)


@router.post(
    "/projects/{project_id}/properties/bulk-review",
    response_model=BulkPropertyReviewResponse,
)
async def bulk_review_project_properties(
    project_id: str,
    payload: BulkPropertyReviewRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Bulk verify/reject/flag/clarify canonical properties without touching unrelated evidence."""
    result = await bulk_review_canonical_properties(
        db,
        project_id=project_id,
        owner_id=current_user.id,
        actor_email=current_user.email,
        selection_scope=payload.selection_scope,
        property_keys=payload.property_keys,
        filters=payload.filters.model_dump(exclude_none=True) if payload.filters else None,
        action=payload.action,
        reason=payload.reason,
        notes=payload.notes,
    )
    return BulkPropertyReviewResponse(**result)


@router.get(
    "/projects/{project_id}/evidence/{record_id}/source-preview",
    response_model=SourcePreviewResponse,
)
async def preview_evidence_source(
    project_id: str,
    record_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return rendered PDF page, Excel sheet rows, or DXF preview geometry for an evidence record."""
    preview = await build_source_preview(
        db,
        project_id=project_id,
        owner_id=current_user.id,
        record_id=record_id,
    )
    return SourcePreviewResponse(**preview)
