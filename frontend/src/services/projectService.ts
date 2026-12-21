import { apiRequest, downloadWithAuth } from "@/lib/apiClient";
import type {
  BBSRow,
  BulkExtractionResponse,
  BulkPropertyReviewResponse,
  CanonicalEngineeringProperty,
  ChunkRetryResponse,
  ConsolidatedMetricsSummary,
  DashboardSummary,
  DocumentCategory,
  DocumentItem,
  DxfPreviewPayload,
  ExtractedRecord,
  ExtractionChunkRead,
  ExtractionFilterParams,
  GeneratedDrawing,
  MemberEligibilityResponse,
  MemberRegistryEntry,
  PaginatedResponse,
  ProcessingJob,
  Project,
  PropertyFilterParams,
  ReviewRecord,
  SourcePreviewResponse,
  SystemConfigStatus,
  ValidationSummary,
} from "@/types/api";

export const projectService = {
  dashboard: () => apiRequest<DashboardSummary>("/projects/dashboard/summary"),

  list: () => apiRequest<Project[]>("/projects"),

  get: (projectId: string) => apiRequest<Project>(`/projects/${projectId}`),

  create: (payload: {
    name: string;
    code: string;
    client_name?: string;
    design_standard?: string;
    default_units?: "mm" | "m" | "in" | "ft";
    description?: string;
  }) =>
    apiRequest<Project>("/projects", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  update: (
    projectId: string,
    payload: Partial<{
      name: string;
      code: string;
      client_name: string;
      design_standard: string;
      default_units: "mm" | "m" | "in" | "ft";
      description: string;
      status: string;
    }>
  ) =>
    apiRequest<Project>(`/projects/${projectId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  remove: (projectId: string) =>
    apiRequest<void>(`/projects/${projectId}`, { method: "DELETE" }),
};

export const documentService = {
  listByProject: (
    projectId: string,
    params?: {
      page?: number;
      page_size?: number;
      search?: string;
      category?: string;
      processing_status?: string;
    }
  ) => {
    const qs = new URLSearchParams();
    if (params?.page) qs.set("page", String(params.page));
    if (params?.page_size) qs.set("page_size", String(params.page_size));
    if (params?.search) qs.set("search", params.search);
    if (params?.category && params.category !== "all") qs.set("category", params.category);
    if (params?.processing_status && params.processing_status !== "all") {
      qs.set("processing_status", params.processing_status);
    }
    const queryStr = qs.toString();
    return apiRequest<PaginatedResponse<DocumentItem>>(
      `/projects/${projectId}/documents${queryStr ? `?${queryStr}` : ""}`
    );
  },

  upload: (projectId: string, files: File[], category?: DocumentCategory | "") => {
    const formData = new FormData();
    files.forEach((f) => formData.append("files", f));
    if (category) {
      formData.append("category", category);
    }
    return apiRequest<DocumentItem[]>(`/projects/${projectId}/documents`, {
      method: "POST",
      body: formData,
    });
  },

  updateCategory: (documentId: string, category: DocumentCategory) =>
    apiRequest<DocumentItem>(`/documents/${documentId}`, {
      method: "PATCH",
      body: JSON.stringify({ category }),
    }),

  remove: (documentId: string) =>
    apiRequest<void>(`/documents/${documentId}`, { method: "DELETE" }),

  retry: (documentId: string) =>
    apiRequest<DocumentItem>(`/documents/${documentId}/retry`, {
      method: "POST",
    }),

  download: (documentId: string, filename: string) =>
    downloadWithAuth(`/documents/${documentId}/download`, filename),

  getExtraction: (documentId: string) =>
    apiRequest<ExtractedRecord[]>(`/documents/${documentId}/extraction`),

  listProjectExtractions: (
    projectId: string,
    params?: ExtractionFilterParams & { page?: number; page_size?: number }
  ) => {
    const qs = new URLSearchParams();
    if (params?.page) qs.set("page", String(params.page));
    if (params?.page_size) qs.set("page_size", String(params.page_size));
    if (params?.search) qs.set("search", params.search);
    if (params?.verification_status) qs.set("verification_status", params.verification_status);
    if (params?.is_inferred !== undefined) qs.set("is_inferred", String(params.is_inferred));
    if (params?.member_id) qs.set("member_id", params.member_id);
    if (params?.member_type) qs.set("member_type", params.member_type);
    if (params?.field_name) qs.set("field_name", params.field_name);
    if (params?.document_id) qs.set("document_id", params.document_id);
    if (params?.extraction_method) qs.set("extraction_method", params.extraction_method);
    const queryStr = qs.toString();
    return apiRequest<PaginatedResponse<ExtractedRecord>>(
      `/projects/${projectId}/extractions${queryStr ? `?${queryStr}` : ""}`
    );
  },

  listProjectProperties: (
    projectId: string,
    params?: {
      page?: number;
      page_size?: number;
    } & PropertyFilterParams
  ) => {
    const qs = new URLSearchParams();
    if (params?.page) qs.set("page", String(params.page));
    if (params?.page_size) qs.set("page_size", String(params.page_size));
    if (params?.search) qs.set("search", params.search);
    if (params?.member_id) qs.set("member_id", params.member_id);
    if (params?.member_type) qs.set("member_type", params.member_type);
    if (params?.field_name) qs.set("field_name", params.field_name);
    if (params?.document_id) qs.set("document_id", params.document_id);
    if (params?.extraction_method) qs.set("extraction_method", params.extraction_method);
    if (params?.review_status) qs.set("review_status", params.review_status);
    if (params?.conflicts_only) qs.set("conflicts_only", "true");
    if (params?.corroborated_only) qs.set("corroborated_only", "true");
    const queryStr = qs.toString();
    return apiRequest<PaginatedResponse<CanonicalEngineeringProperty, ConsolidatedMetricsSummary>>(
      `/projects/${projectId}/properties${queryStr ? `?${queryStr}` : ""}`
    );
  },

  reviewProperty: (
    projectId: string,
    payload: {
      property_key: string;
      action:
        | "verify"
        | "reject"
        | "flag_conflict"
        | "needs_clarification"
        | "correct_value"
        | "reset_unverified";
      selected_value?: string;
      selected_unit?: string;
      selected_evidence_ids?: string[];
      corrected_value?: string;
      corrected_unit?: string;
      reason?: string;
      provenance?: string;
      notes?: string;
    }
  ) =>
    apiRequest<CanonicalEngineeringProperty>(`/projects/${projectId}/properties/review`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  bulkReviewProperties: (
    projectId: string,
    payload: {
      selection_scope: "selected_keys" | "all_matching";
      property_keys?: string[];
      filters?: PropertyFilterParams;
      action: "verify" | "reject" | "flag_conflict" | "needs_clarification" | "reset_unverified";
      reason?: string;
      notes?: string;
    }
  ) =>
    apiRequest<BulkPropertyReviewResponse>(`/projects/${projectId}/properties/bulk-review`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  previewEvidenceSource: (projectId: string, recordId: string) =>
    apiRequest<SourcePreviewResponse>(
      `/projects/${projectId}/evidence/${encodeURIComponent(recordId)}/source-preview`
    ),

  createManualExtraction: (
    projectId: string,
    payload: {
      member_id: string;
      member_type: string;
      field_name: string;
      field_value: string;
      unit?: string;
      notes?: string;
    }
  ) =>
    apiRequest<ExtractedRecord>(`/projects/${projectId}/extractions`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  updateExtraction: (
    recordId: string,
    payload: {
      field_value?: string;
      unit?: string;
      verification_status?: string;
      notes?: string;
    }
  ) =>
    apiRequest<ExtractedRecord>(`/extraction/${recordId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  bulkUpdateExtraction: (
    projectId: string,
    payload: {
      selection_scope?: "selected_ids" | "all_matching";
      record_ids?: string[];
      filters?: ExtractionFilterParams;
      verification_status: string;
      notes?: string;
    }
  ) =>
    apiRequest<BulkExtractionResponse>(
      `/projects/${projectId}/extractions/bulk`,
      {
        method: "PATCH",
        body: JSON.stringify(payload),
      }
    ),
};

export const workflowService = {
  startProcessing: (
    projectId: string,
    payload: { task_type: string; document_ids?: string[] }
  ) =>
    apiRequest<ProcessingJob>(`/projects/${projectId}/process`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  listProjectJobs: (projectId: string) =>
    apiRequest<ProcessingJob[]>(`/projects/${projectId}/jobs`),

  getJob: (jobId: string) => apiRequest<ProcessingJob>(`/jobs/${jobId}`),

  resumeJob: (jobId: string, action: string, notes?: string) =>
    apiRequest<ProcessingJob>(`/jobs/${jobId}/resume`, {
      method: "POST",
      body: JSON.stringify({ action, notes }),
    }),

  deleteJob: (jobId: string) =>
    apiRequest<void>(`/jobs/${jobId}`, { method: "DELETE" }),

  cancelJob: (jobId: string) =>
    apiRequest<ProcessingJob>(`/jobs/${jobId}/cancel`, { method: "POST" }),

  listExtractionChunks: (
    projectId: string,
    params?: { document_id?: string; status?: string; page?: number; page_size?: number }
  ) => {
    const qs = new URLSearchParams();
    if (params?.page) qs.set("page", String(params.page));
    if (params?.page_size) qs.set("page_size", String(params.page_size));
    if (params?.document_id) qs.set("document_id", params.document_id);
    if (params?.status) qs.set("status", params.status);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return apiRequest<PaginatedResponse<ExtractionChunkRead>>(
      `/projects/${projectId}/extraction-chunks${suffix}`
    );
  },

  retryDocumentFailedChunks: (
    projectId: string,
    documentId: string,
    taskType = "beam_reinforcement_detail"
  ) =>
    apiRequest<ChunkRetryResponse>(
      `/projects/${projectId}/documents/${documentId}/retry-failed-chunks?task_type=${encodeURIComponent(taskType)}`,
      { method: "POST" }
    ),

  retryJobFailedChunks: (jobId: string) =>
    apiRequest<ChunkRetryResponse>(`/jobs/${jobId}/retry-failed-chunks`, {
      method: "POST",
    }),

  validateProject: (projectId: string, task_type: string, selected_members?: string[]) =>
    apiRequest<ValidationSummary>(`/projects/${projectId}/validate`, {
      method: "POST",
      body: JSON.stringify({
        task_type,
        ...(selected_members && selected_members.length > 0 ? { selected_members } : {}),
      }),
    }),

  getValidation: (
    projectId: string,
    taskType = "footing_reinforcement_detail",
    selectedMembers?: string[]
  ) => {
    const params = new URLSearchParams({ task_type: taskType });
    if (selectedMembers) {
      selectedMembers.forEach((m) => params.append("selected_members", m));
    }
    return apiRequest<ValidationSummary>(
      `/projects/${projectId}/validation?${params.toString()}`
    );
  },

  listMembers: (projectId: string) =>
    apiRequest<MemberRegistryEntry[]>(`/projects/${projectId}/members`),

  confirmMemberClassification: (
    projectId: string,
    memberId: string,
    payload: { member_type: string; level?: string; notes?: string }
  ) =>
    apiRequest<MemberRegistryEntry>(
      `/projects/${projectId}/members/${encodeURIComponent(memberId)}/confirm-classification`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),

  approveMemberAlias: (
    projectId: string,
    memberId: string,
    payload: {
      target_member_id: string;
      target_member_type?: string;
      source_evidence?: string;
      notes?: string;
    }
  ) =>
    apiRequest<MemberRegistryEntry>(
      `/projects/${projectId}/members/${encodeURIComponent(memberId)}/approve-alias`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),

  resolveConflict: (
    projectId: string,
    payload: {
      selected_record_id: string;
      rejected_record_ids?: string[];
      notes?: string;
    }
  ) =>
    apiRequest<{
      selected_record_id: string;
      rejected_record_ids: string[];
      member_id: string | null;
      field_name: string;
      resolved_at: string;
    }>(`/projects/${projectId}/conflicts/resolve`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  downloadCompleteAnalysisPdf: (
    projectId: string,
    taskType = "footing_reinforcement_detail"
  ) =>
    downloadWithAuth(
      `/projects/${projectId}/analysis-report/pdf?task_type=${encodeURIComponent(taskType)}`,
      `structcad_${taskType}_complete_analysis_report.pdf`
    ),
};

export const cadService = {
  generate: (
    projectId: string,
    payload: {
      member_id: string;
      drawing_type: string;
      units?: string;
      layer_standard?: string;
      scale?: string;
    }
  ) =>
    apiRequest<GeneratedDrawing>(`/projects/${projectId}/generate`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  listProjectDrawings: (projectId: string) =>
    apiRequest<GeneratedDrawing[]>(`/projects/${projectId}/generations`),

  getDrawing: (generationId: string) =>
    apiRequest<GeneratedDrawing>(`/generation/${generationId}`),

  getPreview: (generationId: string) =>
    apiRequest<DxfPreviewPayload>(`/generation/${generationId}/preview`),

  getMemberEligibility: (projectId: string, memberId: string, drawingType: string) =>
    apiRequest<MemberEligibilityResponse>(
      `/projects/${projectId}/members/${encodeURIComponent(memberId)}/eligibility?drawing_type=${encodeURIComponent(drawingType)}`
    ),

  downloadDxf: (generationId: string, filename: string) =>
    downloadWithAuth(`/generation/${generationId}/download`, filename),

  listBbs: (
    projectId: string,
    params?: {
      page?: number;
      page_size?: number;
      search?: string;
      member_id?: string;
      approval_status?: string;
      sort_by?: "bar_mark" | "total_weight_kg";
      sort_dir?: "asc" | "desc";
    }
  ) => {
    const qs = new URLSearchParams();
    if (params?.page) qs.set("page", String(params.page));
    if (params?.page_size) qs.set("page_size", String(params.page_size));
    if (params?.search) qs.set("search", params.search);
    if (params?.member_id) qs.set("member_id", params.member_id);
    if (params?.approval_status) qs.set("approval_status", params.approval_status);
    if (params?.sort_by) qs.set("sort_by", params.sort_by);
    if (params?.sort_dir) qs.set("sort_dir", params.sort_dir);
    const queryStr = qs.toString();
    return apiRequest<PaginatedResponse<BBSRow>>(
      `/projects/${projectId}/bbs${queryStr ? `?${queryStr}` : ""}`
    );
  },

  listReviews: (projectId: string) =>
    apiRequest<ReviewRecord[]>(`/projects/${projectId}/reviews`),

  approveReview: (reviewId: string, comments: string) =>
    apiRequest<ReviewRecord>(`/reviews/${reviewId}/approve`, {
      method: "POST",
      body: JSON.stringify({ comments }),
    }),

  rejectReview: (reviewId: string, comments: string) =>
    apiRequest<ReviewRecord>(`/reviews/${reviewId}/reject`, {
      method: "POST",
      body: JSON.stringify({ comments }),
    }),

  getSystemStatus: () => apiRequest<SystemConfigStatus>("/health/config-status"),
};
