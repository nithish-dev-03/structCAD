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
        Literal[
            "unverified",
            "verified",
            "conflicting",
            "rejected",
            "needs_clarification",
            "user_provided",
        ]
    ] = None
    notes: Optional[str] = None
    review_reason: Optional[str] = None


class ExtractionFilterParams(BaseModel):
    search: Optional[str] = Field(default=None, max_length=256)
    verification_status: Optional[str] = Field(default=None, max_length=32)
    is_inferred: Optional[bool] = None
    member_id: Optional[str] = Field(default=None, max_length=64)
    member_type: Optional[str] = Field(default=None, max_length=64)
    field_name: Optional[str] = Field(default=None, max_length=128)
    document_id: Optional[str] = Field(default=None, max_length=36)
    extraction_method: Optional[str] = Field(default=None, max_length=64)


class BulkExtractionStatusUpdate(BaseModel):
    selection_scope: Literal["selected_ids", "all_matching"] = "selected_ids"
    record_ids: list[str] = Field(default_factory=list)
    filters: Optional[ExtractionFilterParams] = None
    verification_status: Literal[
        "unverified",
        "verified",
        "conflicting",
        "rejected",
        "needs_clarification",
        "user_provided",
    ]
    notes: Optional[str] = None
    review_reason: Optional[str] = None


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
    level: Optional[str] = None
    reinforcement_position: Optional[str] = None
    reinforcement_zone: Optional[str] = None
    canonical_member_key: Optional[str] = None
    reviewed_by_user_id: Optional[str] = None
    reviewed_by: Optional[str] = None
    reviewed_at: Optional[datetime] = None
    review_reason: Optional[str] = None
    created_at: datetime


class EvidenceObservationRead(BaseModel):
    record_id: str
    document_id: Optional[str] = None
    document_filename: Optional[str] = None
    document_category: Optional[str] = None
    original_field_name: str
    raw_value: Optional[str] = None
    extracted_value: Optional[str] = None
    unit: Optional[str] = None
    normalized_value: Optional[str] = None
    normalized_unit: Optional[str] = None
    source_reference: Optional[str] = None
    page_number: Optional[int] = None
    table_number: Optional[int] = None
    sheet_name: Optional[str] = None
    row_number: Optional[int] = None
    original_text: Optional[str] = None
    extraction_method: str
    confidence: Optional[float] = None
    verification_status: str
    is_inferred: bool
    revision: Optional[str] = None
    evidence_role: Literal[
        "primary",
        "independent_corroboration",
        "duplicate_copy",
        "conflicting_value",
        "rejected",
    ]
    reviewed_by: Optional[str] = None
    reviewed_at: Optional[datetime] = None
    notes: Optional[str] = None
    created_at: Optional[datetime] = None


class CanonicalEngineeringPropertyRead(BaseModel):
    property_key: str
    canonical_member_key: str
    member_id: str
    member_type: str
    member_type_label: str
    level: Optional[str] = None
    canonical_field: str
    display_label: str
    reinforcement_position: Optional[str] = None
    reinforcement_zone: Optional[str] = None
    consolidated_value: Optional[str] = None
    consolidated_unit: Optional[str] = None
    normalized_value: Optional[str] = None
    normalized_unit: Optional[str] = None
    review_status: Literal[
        "unverified",
        "verified",
        "rejected",
        "conflict",
        "needs_clarification",
    ]
    corroborated: bool = False
    is_required: bool = False
    has_conflict: bool = False
    has_ambiguous_evidence: bool = False
    evidence_count: int
    duplicate_count: int
    independent_source_count: int
    distinct_values: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    documents: list[dict[str, Any]] = Field(default_factory=list)
    reviewed_by: Optional[str] = None
    reviewed_at: Optional[datetime] = None
    review_notes: Optional[str] = None
    corrected_value: Optional[str] = None
    corrected_unit: Optional[str] = None
    correction_reason: Optional[str] = None
    correction_provenance: Optional[str] = None
    evidence_records: list[EvidenceObservationRead] = Field(default_factory=list)


class ConsolidatedMetricsSummary(BaseModel):
    total_evidence_records: int
    unique_canonical_properties: int
    duplicate_evidence_records: int
    independently_corroborated_properties: int
    conflicting_property_groups: int
    missing_required_properties: int
    unverified_canonical_properties: int
    verified_canonical_properties: int
    rejected_properties: int
    needs_clarification_properties: int
    unverified_evidence_records: int
    verified_evidence_records: int
    counting_explanation: str


class PropertyReviewRequest(BaseModel):
    property_key: str = Field(min_length=1, max_length=320)
    action: Literal[
        "verify",
        "reject",
        "flag_conflict",
        "needs_clarification",
        "correct_value",
        "reset_unverified",
    ]
    selected_value: Optional[str] = None
    selected_unit: Optional[str] = Field(default=None, max_length=32)
    selected_evidence_ids: list[str] = Field(default_factory=list)
    corrected_value: Optional[str] = None
    corrected_unit: Optional[str] = Field(default=None, max_length=32)
    reason: Optional[str] = None
    provenance: Optional[str] = Field(default=None, max_length=255)
    notes: Optional[str] = None


class PropertyFilterParams(BaseModel):
    search: Optional[str] = Field(default=None, max_length=256)
    member_id: Optional[str] = Field(default=None, max_length=64)
    member_type: Optional[str] = Field(default=None, max_length=64)
    field_name: Optional[str] = Field(default=None, max_length=128)
    document_id: Optional[str] = Field(default=None, max_length=36)
    extraction_method: Optional[str] = Field(default=None, max_length=64)
    review_status: Optional[str] = Field(default=None, max_length=32)
    conflicts_only: Optional[bool] = None
    corroborated_only: Optional[bool] = None


class BulkPropertyReviewRequest(BaseModel):
    selection_scope: Literal["selected_keys", "all_matching"] = "selected_keys"
    property_keys: list[str] = Field(default_factory=list)
    filters: Optional[PropertyFilterParams] = None
    action: Literal[
        "verify",
        "reject",
        "flag_conflict",
        "needs_clarification",
        "reset_unverified",
    ]
    reason: Optional[str] = None
    notes: Optional[str] = None


class BulkPropertyReviewResponse(BaseModel):
    requested_count: int
    updated_count: int
    skipped_conflicting_count: int = 0
    action: str
    selection_scope: str
    success: bool


class SourcePreviewResponse(BaseModel):
    record_id: str
    document_id: Optional[str] = None
    filename: Optional[str] = None
    file_extension: Optional[str] = None
    source_reference: Optional[str] = None
    page_number: Optional[int] = None
    sheet_name: Optional[str] = None
    row_number: Optional[int] = None
    preview_kind: Literal[
        "pdf_page",
        "spreadsheet_rows",
        "dxf_geometry",
        "text_excerpt",
        "metadata_only",
    ]
    page_image_base64: Optional[str] = None
    text_excerpt: Optional[str] = None
    table_rows: list[list[str]] = Field(default_factory=list)
    highlighted_row_index: Optional[int] = None
    dxf_preview: Optional[dict[str, Any]] = None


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
    unverified_fields_count: int = 0
    unverified_evidence_count: int = 0
    compatible_members: list[dict[str, Any]] = Field(default_factory=list)
    excluded_members: list[dict[str, Any]] = Field(default_factory=list)
    members_needing_classification_review: list[dict[str, Any]] = Field(default_factory=list)
    conflict_groups: list[dict[str, Any]] = Field(default_factory=list)
    duplicate_evidence_count: int = 0
    participating_conflict_records_count: int = 0
    project_conflict_groups_count: int = 0
    incomplete_chunks_count: int = 0
    missing_field_explanations: list[dict[str, Any]] = Field(default_factory=list)
    record_metrics: dict[str, int] = Field(default_factory=dict)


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
    level: Optional[str] = Field(default=None, max_length=32)
    notes: Optional[str] = None


class MemberAliasApprovalRequest(BaseModel):
    target_member_id: str = Field(min_length=1, max_length=64)
    target_member_type: Optional[str] = Field(default=None, max_length=64)
    source_evidence: Optional[str] = Field(default=None, max_length=255)
    notes: Optional[str] = None


class MemberRegistryEntryRead(BaseModel):
    member_id: str
    canonical_key: Optional[str] = None
    member_type: str
    member_type_label: str
    level: Optional[str] = None
    drawing_id: Optional[str] = None
    revision: Optional[str] = None
    aliases: list[dict[str, Any]] = Field(default_factory=list)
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
