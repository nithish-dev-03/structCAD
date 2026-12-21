export type UserRole = "engineer" | "lead_engineer" | "admin";

export interface User {
  id: string;
  email: string;
  full_name: string;
  role: UserRole;
  is_active: boolean;
  created_at: string;
}

export interface AuthTokens {
  access_token: string;
  refresh_token: string;
  token_type: string;
}

export interface AuthResponse {
  user: User;
  tokens: AuthTokens;
}

export interface Project {
  id: string;
  owner_id: string;
  name: string;
  code: string;
  client_name: string | null;
  design_standard: string;
  default_units: "mm" | "m" | "in" | "ft";
  description: string | null;
  status: string;
  created_at: string;
  updated_at: string;
  document_count?: number;
  generation_count?: number;
}

export type DocumentCategory =
  | "architectural_drawing"
  | "structural_drawing"
  | "reinforcement_drawing"
  | "foundation_drawing"
  | "beam_column_detail"
  | "bar_bending_schedule"
  | "reinforcement_schedule"
  | "spreadsheet"
  | "specification"
  | "reference_cad"
  | "other"
  | "unclassified";

export type ProcessingStatus =
  | "uploaded"
  | "queued"
  | "processing"
  | "parsed"
  | "partial_support"
  | "ocr_required"
  | "failed";

export interface DocumentItem {
  id: string;
  project_id: string;
  filename: string;
  file_extension: string;
  mime_type: string;
  file_size_bytes: number;
  category: DocumentCategory;
  processing_status: ProcessingStatus;
  parser_used: string | null;
  support_level: "full" | "partial" | "unsupported";
  error_message: string | null;
  metadata_json: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
}

export type ProvenanceMethod =
  | "deterministic_parser"
  | "deterministic_table_extraction"
  | "deterministic_regex_extraction"
  | "ezdxf_entity_extraction"
  | "pdf_text_extraction"
  | "gemini_structured_extraction"
  | "gemini_vision_ocr"
  | "tesseract_ocr"
  | "merged_extraction"
  | "ai_structured_extraction"
  | "user_provided"
  | "inferred";

export interface ExtractedRecord {
  id: string;
  project_id: string;
  document_id: string | null;
  member_id: string | null;
  member_type: string | null;
  field_name: string;
  field_value: string | null;
  unit: string | null;
  source_reference: string | null;
  original_text: string | null;
  extraction_method: ProvenanceMethod;
  confidence: number | null;
  verification_status:
    | "unverified"
    | "verified"
    | "conflicting"
    | "rejected"
    | "needs_clarification"
    | "user_provided";
  is_inferred: boolean;
  notes: string | null;
  normalized_value?: string | null;
  normalized_unit?: string | null;
  drawing_number?: string | null;
  revision?: string | null;
  level?: string | null;
  reinforcement_position?: string | null;
  reinforcement_zone?: string | null;
  canonical_member_key?: string | null;
  reviewed_by_user_id?: string | null;
  reviewed_by?: string | null;
  reviewed_at?: string | null;
  review_reason?: string | null;
  created_at: string;
}

export interface EvidenceObservation {
  record_id: string;
  document_id?: string | null;
  document_filename?: string | null;
  document_category?: string | null;
  original_field_name: string;
  raw_value?: string | null;
  extracted_value?: string | null;
  unit?: string | null;
  normalized_value?: string | null;
  normalized_unit?: string | null;
  source_reference?: string | null;
  page_number?: number | null;
  table_number?: number | null;
  sheet_name?: string | null;
  row_number?: number | null;
  original_text?: string | null;
  extraction_method: string;
  confidence?: number | null;
  verification_status: string;
  is_inferred: boolean;
  revision?: string | null;
  evidence_role:
    | "primary"
    | "independent_corroboration"
    | "duplicate_copy"
    | "conflicting_value"
    | "rejected";
  reviewed_by?: string | null;
  reviewed_at?: string | null;
  notes?: string | null;
  created_at?: string | null;
}

export interface CanonicalEngineeringProperty {
  property_key: string;
  canonical_member_key: string;
  member_id: string;
  member_type: string;
  member_type_label: string;
  level?: string | null;
  canonical_field: string;
  display_label: string;
  reinforcement_position?: string | null;
  reinforcement_zone?: string | null;
  consolidated_value?: string | null;
  consolidated_unit?: string | null;
  normalized_value?: string | null;
  normalized_unit?: string | null;
  review_status: "unverified" | "verified" | "rejected" | "conflict" | "needs_clarification";
  corroborated: boolean;
  is_required: boolean;
  has_conflict: boolean;
  has_ambiguous_evidence: boolean;
  evidence_count: number;
  duplicate_count: number;
  independent_source_count: number;
  distinct_values: string[];
  sources: string[];
  documents: Array<{
    document_id?: string | null;
    filename: string;
    file_extension?: string | null;
  }>;
  reviewed_by?: string | null;
  reviewed_at?: string | null;
  review_notes?: string | null;
  corrected_value?: string | null;
  corrected_unit?: string | null;
  correction_reason?: string | null;
  correction_provenance?: string | null;
  evidence_records: EvidenceObservation[];
}

export interface ConsolidatedMetricsSummary {
  total_evidence_records: number;
  unique_canonical_properties: number;
  duplicate_evidence_records: number;
  independently_corroborated_properties: number;
  conflicting_property_groups: number;
  missing_required_properties: number;
  unverified_canonical_properties: number;
  verified_canonical_properties: number;
  rejected_properties: number;
  needs_clarification_properties: number;
  unverified_evidence_records: number;
  verified_evidence_records: number;
  counting_explanation: string;
}

export interface SourcePreviewResponse {
  record_id: string;
  document_id?: string | null;
  filename?: string | null;
  file_extension?: string | null;
  source_reference?: string | null;
  page_number?: number | null;
  sheet_name?: string | null;
  row_number?: number | null;
  preview_kind: "pdf_page" | "spreadsheet_rows" | "dxf_geometry" | "text_excerpt" | "metadata_only";
  page_image_base64?: string | null;
  text_excerpt?: string | null;
  table_rows: string[][];
  highlighted_row_index?: number | null;
  dxf_preview?: DxfPreviewPayload | null;
}

export interface ChunkRetryResponse {
  project_id: string;
  document_id?: string | null;
  retried_chunks: number;
  succeeded_chunks: number;
  failed_chunks: number;
  retry_pending_chunks: number;
  blocked_by_quota_chunks: number;
  new_records_created: number;
  ai_status: string;
  message: string;
}

export interface ExtractionChunkRead {
  id: string;
  project_id: string;
  document_id: string;
  chunk_index: number;
  source_reference: string;
  section_context?: string | null;
  content_hash: string;
  extraction_version: string;
  extraction_method: string;
  status: string;
  attempt_count: number;
  last_error_category?: string | null;
  last_error_message?: string | null;
  next_retry_at?: string | null;
  created_at: string;
  updated_at: string;
}

export interface MissingInformationItem {
  id: string;
  project_id: string;
  task_type: string;
  member_id: string | null;
  field_name: string;
  severity: "critical" | "warning" | "info";
  description: string;
  is_resolved: boolean;
  resolution_source: string | null;
  created_at: string;
}

export interface ValidationResultItem {
  id: string;
  project_id: string;
  task_type: string;
  member_id: string | null;
  rule_code: string;
  status: "passed" | "failed" | "warning" | "conflict";
  message: string;
  details: Record<string, unknown> | null;
  created_at: string;
}

export type CompletenessStatus =
  | "Complete"
  | "Incomplete"
  | "Needs Review"
  | "Conflicting Data"
  | "Ready for Generation"
  | "Generation Blocked";

export interface MemberExtractedValueSummary {
  record_id: string;
  field_name: string;
  value: string | null;
  unit: string | null;
  source_reference: string | null;
  confidence: number | null;
  verification_status: string;
  extraction_method: string;
  is_inferred: boolean;
}

export interface MemberClassificationEvidence {
  signal_type: string;
  inferred_type: string;
  weight: number;
  detail: string;
  source_reference?: string | null;
}

export interface ConflictGroupSummary {
  group_key?: string;
  member_id: string;
  canonical_member_key?: string | null;
  member_type?: string | null;
  field_name: string;
  reinforcement_position?: string | null;
  reinforcement_zone?: string | null;
  level?: string | null;
  revisions?: string[];
  conflict_type?: string;
  message: string;
  values: Array<{
    record_id: string;
    value: string | null;
    unit?: string | null;
    normalized_value?: string | null;
    normalized_unit?: string | null;
    source?: string | null;
    revision?: string | null;
    reinforcement_position?: string | null;
    reinforcement_zone?: string | null;
    extraction_method?: string | null;
    verification_status: string;
  }>;
}

export interface MissingFieldExplanation {
  missing_field: string;
  expected_member: string;
  expected_member_type?: string;
  candidate_member: string;
  candidate_member_type?: string;
  candidate_value?: string;
  candidate_source?: string;
  mapping_status: string;
  can_approve_alias?: boolean;
  reason_not_accepted: string;
}

export interface FieldEvidenceSummaryItem {
  canonical_field: string;
  original_field_names: string[];
  status: string;
  evidence_count: number;
  duplicate_count: number;
  independent_source_count: number;
  corroborated: boolean;
  sources: string[];
}

export interface MemberValidationAssessment {
  member_id: string;
  canonical_key?: string | null;
  member_type: string;
  member_type_label: string;
  level?: string | null;
  classification_confidence: number;
  needs_classification_review: boolean;
  applicable_requirements: string[];
  available_fields: string[];
  missing_fields: Array<{ field_name: string; description: string }>;
  conflicts: Array<{ field_name: string; message: string }>;
  failed_rules: Array<{ rule_code: string; message: string }>;
  extracted_values: MemberExtractedValueSummary[];
  field_statuses?: Record<string, string>;
  field_evidence_summary?: Record<string, FieldEvidenceSummaryItem>;
  duplicate_evidence_count?: number;
  unverified_count?: number;
  unverified_evidence_count?: number;
  status?: string;
  exclusion_reason?: string;
  applicable_task?: string | null;
  evidence?: MemberClassificationEvidence[];
}

export interface ValidationSummary {
  project_id: string;
  task_type: string;
  overall_status: CompletenessStatus;
  available_inputs: string[];
  required_inputs: string[];
  missing_items: MissingInformationItem[];
  validation_results: ValidationResultItem[];
  conflict_count: number;
  unverified_count: number;
  unverified_fields_count?: number;
  unverified_evidence_count?: number;
  compatible_members?: MemberValidationAssessment[];
  excluded_members?: MemberValidationAssessment[];
  members_needing_classification_review?: Array<{
    member_id: string;
    canonical_key?: string | null;
    member_type: string;
    member_type_label: string;
    level?: string | null;
    confidence: number;
    is_ambiguous: boolean;
    review_reason?: string | null;
    candidate_aliases?: MissingFieldExplanation[];
    evidence: MemberClassificationEvidence[];
  }>;
  conflict_groups?: ConflictGroupSummary[];
  duplicate_evidence_count?: number;
  participating_conflict_records_count?: number;
  project_conflict_groups_count?: number;
  incomplete_chunks_count?: number;
  missing_field_explanations?: MissingFieldExplanation[];
  record_metrics?: Record<string, number>;
}

export type JobStatus =
  | "queued"
  | "processing"
  | "waiting_for_review"
  | "completed"
  | "failed"
  | "cancelled";

export interface AIDocumentInsight {
  document_id?: string;
  filename: string;
  category?: string;
  relevance_to_task?: "primary" | "supporting_reference" | "not_relevant_to_task" | string;
  detected_document_type?: string;
  drawing_number?: string | null;
  revision?: string | null;
  extraction_method?: string;
  status_label?: string;
  ai_status?: string;
  deterministic_status?: string;
  document_status?: string;
  total_chunks?: number;
  successful_chunks?: number;
  failed_chunks?: number;
  pending_chunks?: number;
  retry_pending_chunks?: number;
  blocked_by_quota_chunks?: number;
  retried_chunks?: number;
  pages_processed?: number;
  tables_detected?: number;
  tables_processed?: number;
  ocr_status?: string;
  ai_extracted_count?: number;
  deterministic_extracted_count?: number;
  reconciled_count?: number;
  conflicting_count?: number;
  missing_fields_count?: number;
  warnings?: string[];
  failure_reason?: string | null;
  error_category?: string | null;
  summary?: string | null;
  annotations?: string[];
  missing_fields?: string[];
  extracted_count?: number;
}

export interface WorkflowResultSummary {
  validation_status?: string;
  missing_count?: number;
  conflict_count?: number;
  unverified_count?: number;
  partial_docs_count?: number;
  incomplete_chunks_count?: number;
  retrieved_references_count?: number;
  ai_summary_message?: string;
  ai_insights?: AIDocumentInsight[];
  [key: string]: unknown;
}

export interface ProcessingJob {
  id: string;
  project_id: string;
  job_type: string;
  task_type: string;
  status: JobStatus;
  current_stage: string;
  progress_percent: number;
  logs: Array<{ timestamp: string; stage: string; level: string; message: string }>;
  result_summary: WorkflowResultSummary | null;
  error_message: string | null;
  requires_human_action: boolean;
  created_at: string;
  updated_at: string;
}

export interface MemberRegistryEntry {
  member_id: string;
  member_type: string;
  member_type_label: string;
  classification_source: string;
  classification_confidence: number;
  classification_status: string;
  supporting_sources: string[];
  review_status: string;
  needs_human_review: boolean;
  review_reason: string | null;
}

export interface MemberEligibilityResponse {
  eligible: boolean;
  status:
    | "INCOMPLETE"
    | "NEEDS_REVIEW"
    | "CONFLICTING_DATA"
    | "GENERATION_BLOCKED"
    | "CAD_READY";
  eligibility_code?: string;
  member_found?: boolean;
  member_id: string;
  drawing_type: string;
  member_type?: string;
  classification_confidence?: number;
  classification_status?: string;
  classification_source?: string;
  review_status?: string;
  needs_classification_review?: boolean;
  supporting_sources?: string[];
  reasons: string[];
  missing_fields: Array<{ field_name: string; description: string }>;
  unverified_fields: Array<{
    field_name: string;
    record_id: string;
    value: string | null;
    unit?: string | null;
    verification_status: string;
    extraction_method: string;
    source_reference: string | null;
  }>;
  conflicts: Array<{ field_name: string; message: string }>;
  failed_rules: Array<{ rule_code: string; message: string }>;
  unit_errors?: Array<{ field_name: string; value: string | null; unit: string | null; message: string }>;
  missing_source_documents?: Array<{ field_name: string; message: string }>;
  field_provenance?: Array<{
    record_id: string;
    field_name: string;
    member_type: string | null;
    value: string | null;
    unit: string | null;
    normalized_mm: number | null;
    unit_error: string | null;
    source_reference: string | null;
    original_text: string | null;
    confidence: number | null;
    verification_status: string;
  }>;
  source_documents: string[];
}

export type DxfPrimitive =
  | { type: "line"; layer: string; color: string; x1: number; y1: number; x2: number; y2: number }
  | { type: "polyline"; layer: string; color: string; points: Array<[number, number]>; closed: boolean }
  | { type: "circle"; layer: string; color: string; cx: number; cy: number; r: number }
  | { type: "text"; layer: string; color: string; x: number; y: number; height: number; text: string };

export interface DxfPreviewPayload {
  dxf_version: string;
  insunits: number;
  layers: Array<{ name: string; color: string }>;
  bounds: { min_x: number; min_y: number; max_x: number; max_y: number };
  primitives: DxfPrimitive[];
  unsupported_entities: string[];
}

export interface GeneratedDrawing {
  id: string;
  project_id: string;
  member_id: string;
  drawing_type: string;
  file_format: string;
  file_name: string;
  units: string;
  approval_status: "pending_review" | "approved" | "rejected";
  ir_payload: Record<string, unknown>;
  validation_report: Record<string, unknown> | null;
  created_at: string;
}

export interface BBSRow {
  id: string;
  project_id: string;
  member_id: string;
  bar_mark: string;
  bar_diameter_mm: number;
  quantity: number;
  cut_length_mm: number;
  shape_code: string;
  bending_dimensions: Record<string, number>;
  total_length_m: number;
  total_weight_kg: number;
  approval_status: string;
  source_reference: string | null;
}

export interface ReviewRecord {
  id: string;
  project_id: string;
  target_type: string;
  target_id: string;
  status: "pending" | "approved" | "rejected";
  reviewer_id: string | null;
  comments: string | null;
  snapshot_data: Record<string, unknown> | null;
  created_at: string;
  reviewed_at: string | null;
}

export interface PaginationMeta {
  page: number;
  page_size: number;
  total_items: number;
  total_pages: number;
  has_next: boolean;
  has_previous: boolean;
}

export interface PaginatedResponse<T, S = Record<string, number>> {
  items: T[];
  pagination: PaginationMeta;
  summary?: S;
}

export interface ExtractionFilterParams {
  search?: string;
  verification_status?: string;
  is_inferred?: boolean;
  member_id?: string;
  member_type?: string;
  field_name?: string;
  document_id?: string;
  extraction_method?: string;
}

export interface PropertyFilterParams {
  search?: string;
  member_id?: string;
  member_type?: string;
  field_name?: string;
  document_id?: string;
  extraction_method?: string;
  review_status?: string;
  conflicts_only?: boolean;
  corroborated_only?: boolean;
}

export interface BulkPropertyReviewResponse {
  requested_count: number;
  updated_count: number;
  skipped_conflicting_count: number;
  action: string;
  selection_scope: "selected_keys" | "all_matching";
  success: boolean;
}

export interface BulkExtractionResponse {
  requested_count: number;
  unique_requested_count: number;
  updated_count: number;
  not_found_count: number;
  verification_status: string;
  selection_scope: "selected_ids" | "all_matching";
  success: boolean;
}

export interface DashboardSummary {
  total_projects: number;
  total_documents: number;
  active_jobs: number;
  completed_generations: number;
  pending_reviews: number;
  recent_activity: Array<{
    id: string;
    action: string;
    resource_type: string;
    details: string;
    created_at: string;
  }>;
  job_status_breakdown: Array<{ status: string; count: number }>;
  project_document_stats: Array<{ project_name: string; documents: number; generations: number }>;
}

export interface SystemConfigStatus {
  app_name: string;
  environment: string;
  ai_configured: boolean;
  model_name: string | null;
  embedding_model_name: string | null;
  database_status: string;
  pgvector_enabled: boolean;
  max_upload_size_mb: number;
}
