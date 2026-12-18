import { apiRequest, downloadWithAuth } from "@/lib/apiClient";
import type {
  BBSRow,
  DashboardSummary,
  DocumentCategory,
  DocumentItem,
  DxfPreviewPayload,
  ExtractedRecord,
  GeneratedDrawing,
  MemberEligibilityResponse,
  MemberRegistryEntry,
  ProcessingJob,
  Project,
  ReviewRecord,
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
  listByProject: (projectId: string) =>
    apiRequest<DocumentItem[]>(`/projects/${projectId}/documents`),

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

  listProjectExtractions: (projectId: string) =>
    apiRequest<ExtractedRecord[]>(`/projects/${projectId}/extractions`),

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
      record_ids: string[];
      verification_status: string;
      notes?: string;
    }
  ) =>
    apiRequest<{ updated_count: number; verification_status: string }>(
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
    payload: { member_type: string; notes?: string }
  ) =>
    apiRequest<MemberRegistryEntry>(
      `/projects/${projectId}/members/${encodeURIComponent(memberId)}/confirm-classification`,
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

  listBbs: (projectId: string) =>
    apiRequest<BBSRow[]>(`/projects/${projectId}/bbs`),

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
