from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class ExtractedRecordCreate(BaseModel):
    member_id: str = Field(min_length=1, max_length=64)
    member_type: str = Field(min_length=1, max_length=64)
    field_name: str = Field(min_length=1, max_length=128)
    field_value: Optional[str] = None
    unit: Optional[str] = Field(default=None, max_length=32)
    notes: Optional[str] = None


class ExtractedRecordUpdate(BaseModel):
    field_value: Optional[str] = None
    unit: Optional[str] = Field(default=None, max_length=32)
    verification_status: Optional[
        Literal["unverified", "verified", "conflicting", "rejected", "user_provided"]
    ] = None
    notes: Optional[str] = None


class ExtractionFilterParams(BaseModel):
    search: Optional[str] = Field(default=None, max_length=256)
    verification_status: Optional[str] = Field(default=None, max_length=32)
    is_inferred: Optional[bool] = None
    member_id: Optional[str] = Field(default=None, max_length=64)
    field_name: Optional[str] = Field(default=None, max_length=128)


class BulkExtractionStatusUpdate(BaseModel):
    selection_scope: Literal["selected_ids", "all_matching"] = "selected_ids"
    record_ids: list[str] = Field(default_factory=list)
    filters: Optional[ExtractionFilterParams] = None
    verification_status: Literal[
        "unverified", "verified", "conflicting", "rejected", "user_provided"
    ]
    notes: Optional[str] = None


class BulkExtractionStatusResponse(BaseModel):
    requested_count: int
    unique_requested_count: int
    updated_count: int
    not_found_count: int
    verification_status: str
    selection_scope: str
    success: bool


class ExtractedRecordRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    document_id: Optional[str]
    member_id: Optional[str]
    member_type: Optional[str]
    field_name: str
    field_value: Optional[str]
    unit: Optional[str]
    source_reference: Optional[str]
    original_text: Optional[str]
    extraction_method: str
    confidence: Optional[float]
    verification_status: str
    is_inferred: bool
    notes: Optional[str]
    normalized_value: Optional[str] = None
    normalized_unit: Optional[str] = None
    drawing_number: Optional[str] = None
    revision: Optional[str] = None
    created_at: datetime


class ExtractionChunkRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    document_id: str
    chunk_index: int
    source_reference: str
    section_context: Optional[str] = None
    content_hash: str
    extraction_version: str
    extraction_method: str
    status: str
    attempt_count: int
    last_error_category: Optional[str] = None
    last_error_message: Optional[str] = None
    next_retry_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class ChunkRetryResponse(BaseModel):
    project_id: str
    document_id: Optional[str] = None
    retried_chunks: int
    succeeded_chunks: int
    failed_chunks: int
    retry_pending_chunks: int
    blocked_by_quota_chunks: int
    new_records_created: int
    ai_status: str
    message: str


class MissingInformationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    task_type: str
    member_id: Optional[str]
    field_name: str
    severity: str
    description: str
    is_resolved: bool
    resolution_source: Optional[str]
    created_at: datetime


class ValidationResultRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    task_type: str
    member_id: Optional[str]
    rule_code: str
    status: str
    message: str
    details: Optional[dict[str, Any]]
    created_at: datetime


class ValidationRequest(BaseModel):
    task_type: str = Field(default="footing_reinforcement_detail", max_length=64)
    selected_members: Optional[list[str]] = None


class ValidationSummary(BaseModel):
    project_id: str
    task_type: str
    overall_status: str
    available_inputs: list[str]
    required_inputs: list[str]
    missing_items: list[MissingInformationRead]
    validation_results: list[ValidationResultRead]
    conflict_count: int
    unverified_count: int
    compatible_members: list[dict[str, Any]] = Field(default_factory=list)
    excluded_members: list[dict[str, Any]] = Field(default_factory=list)
    members_needing_classification_review: list[dict[str, Any]] = Field(default_factory=list)


class ProcessRequest(BaseModel):
    task_type: str = Field(default="footing_reinforcement_detail", max_length=64)
    document_ids: Optional[list[str]] = None


class ResumeJobRequest(BaseModel):
    action: Literal[
        "continue",
        "recheck",
        "resolve_conflict",
        "reject_record",
        "verify_record",
        "pause",
        "cancel",
    ] = "continue"
    notes: Optional[str] = None
    selected_record_id: Optional[str] = None
    rejected_record_ids: Optional[list[str]] = None
    record_ids: Optional[list[str]] = None


class ConflictResolveRequest(BaseModel):
    selected_record_id: str
    rejected_record_ids: list[str] = Field(default_factory=list)
    notes: Optional[str] = None


class ProcessingJobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    job_type: str
    task_type: str
    status: str
    current_stage: str
    progress_percent: int
    logs: list[dict[str, Any]]
    result_summary: Optional[dict[str, Any]]
    error_message: Optional[str]
    requires_human_action: bool
    created_at: datetime
    updated_at: datetime


class GenerateCadRequest(BaseModel):
    member_id: str = Field(min_length=1, max_length=64)
    drawing_type: str = Field(default="footing_reinforcement_detail", max_length=64)
    units: Literal["mm", "m", "in", "ft"] = "mm"
    layer_standard: str = Field(default="AIA_STRUCTURAL", max_length=64)
    scale: str = Field(default="1:25", max_length=16)


class MemberClassificationConfirmRequest(BaseModel):
    member_type: str = Field(min_length=1, max_length=64)
    notes: Optional[str] = None


class MemberRegistryEntryRead(BaseModel):
    member_id: str
    member_type: str
    member_type_label: str
    classification_source: str
    classification_confidence: float
    classification_status: str
    supporting_sources: list[str] = Field(default_factory=list)
    review_status: str
    needs_human_review: bool
    review_reason: Optional[str] = None


class MemberEligibilityResponse(BaseModel):
    eligible: bool
    status: Literal[
        "INCOMPLETE",
        "NEEDS_REVIEW",
        "CONFLICTING_DATA",
        "GENERATION_BLOCKED",
        "CAD_READY",
    ]
    eligibility_code: str = "CAD_READY"
    member_found: bool = True
    member_id: str
    drawing_type: str
    member_type: str = "unknown"
    classification_confidence: float = 0.0
    classification_status: str = "pending_review"
    classification_source: str = "unclassified"
    review_status: str = "pending"
    needs_classification_review: bool = False
    supporting_sources: list[str] = Field(default_factory=list)
    reasons: list[str]
    missing_fields: list[dict[str, Any]]
    unverified_fields: list[dict[str, Any]]
    conflicts: list[dict[str, Any]]
    failed_rules: list[dict[str, Any]]
    unit_errors: list[dict[str, Any]] = Field(default_factory=list)
    missing_source_documents: list[dict[str, Any]] = Field(default_factory=list)
    field_provenance: list[dict[str, Any]] = Field(default_factory=list)
    source_documents: list[str] = Field(default_factory=list)


class GeneratedDrawingRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    member_id: str
    drawing_type: str
    file_format: str
    file_name: str
    units: str
    approval_status: str
    ir_payload: dict[str, Any]
    validation_report: Optional[dict[str, Any]]
    created_at: datetime


class BBSRowRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    member_id: str
    bar_mark: str
    bar_diameter_mm: float
    quantity: int
    cut_length_mm: float
    shape_code: str
    bending_dimensions: dict[str, Any]
    total_length_m: float
    total_weight_kg: float
    approval_status: str
    source_reference: Optional[str]


class ReviewActionRequest(BaseModel):
    comments: str = Field(default="", max_length=2000)


class ReviewRecordRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    target_type: str
    target_id: str
    status: str
    reviewer_id: Optional[str]
    comments: Optional[str]
    snapshot_data: Optional[dict[str, Any]]
    created_at: datetime
    reviewed_at: Optional[datetime]


class SystemConfigStatus(BaseModel):
    app_name: str
    environment: str
    ai_configured: bool
    model_name: Optional[str]
    embedding_model_name: Optional[str]
    database_status: str
    pgvector_enabled: bool
    max_upload_size_mb: int
