import React from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  CheckCircle2,
  Download,
  Eye,
  FileCheck2,
  FileText,
  FolderOpen,
  Info,
  RefreshCw,
  Search,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { toast } from "sonner";
import { documentService } from "@/services/projectService";
import { useWorkspaceStore } from "@/stores/workspaceStore";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { EmptyState, LoadingPanel, PageHeader } from "@/components/common/EmptyState";
import { PaginationBar } from "@/components/common/PaginationBar";
import { StatusBadge } from "@/components/common/StatusBadge";
import { formatBytes, formatDateTime } from "@/lib/utils";
import type { DocumentCategory, DocumentItem } from "@/types/api";

const ALLOWED_EXTENSIONS = [
  ".pdf",
  ".dxf",
  ".sdi",
  ".xlsx",
  ".xls",
  ".csv",
  ".json",
  ".docx",
  ".png",
  ".jpg",
  ".jpeg",
  ".dwg",
];

// Include uppercase variants so case-sensitive OS file pickers (e.g., Linux GTK) still show .SDI / .PDF / .XLS files
const ACCEPT_ATTR = ALLOWED_EXTENSIONS.flatMap((ext) => [ext, ext.toUpperCase()]).join(",");
const MAX_SIZE_BYTES = 100 * 1024 * 1024;

const DOCUMENT_CATEGORY_OPTIONS: { value: DocumentCategory; label: string }[] = [
  { value: "architectural_drawing", label: "Architectural Drawing" },
  { value: "structural_drawing", label: "Structural Drawing" },
  { value: "foundation_drawing", label: "Foundation Drawing" },
  { value: "beam_column_detail", label: "Beam / Column Detail" },
  { value: "reinforcement_drawing", label: "Reinforcement Drawing" },
  { value: "reinforcement_schedule", label: "Reinforcement Schedule" },
  { value: "bar_bending_schedule", label: "Bar Bending Schedule (BBS)" },
  { value: "spreadsheet", label: "Spreadsheet" },
  { value: "reference_cad", label: "Reference CAD" },
  { value: "specification", label: "Specification" },
  { value: "other", label: "Other" },
  { value: "unclassified", label: "Unclassified" },
];

type EngineeringTaskOption =
  | "footing_reinforcement_detail"
  | "beam_reinforcement_detail"
  | "column_reinforcement_detail"
  | "architectural_plan_review";

interface InputChecklistRow {
  label: string;
  purpose: string;
  categories: DocumentCategory[];
  requirementByTask: Record<EngineeringTaskOption, "Recommended" | "Optional" | "Either">;
}

const INPUT_CHECKLIST: InputChecklistRow[] = [
  {
    label: "Architectural drawing",
    purpose: "Building layout and dimensions",
    categories: ["architectural_drawing"],
    requirementByTask: {
      footing_reinforcement_detail: "Optional",
      beam_reinforcement_detail: "Optional",
      column_reinforcement_detail: "Optional",
      architectural_plan_review: "Recommended",
    },
  },
  {
    label: "Structural drawing",
    purpose: "Member geometry & layout (PDF / DXF)",
    categories: ["structural_drawing", "foundation_drawing", "beam_column_detail", "reinforcement_drawing"],
    requirementByTask: {
      footing_reinforcement_detail: "Recommended",
      beam_reinforcement_detail: "Recommended",
      column_reinforcement_detail: "Recommended",
      architectural_plan_review: "Optional",
    },
  },
  {
    label: "Reinforcement schedule",
    purpose: "Bar diameter, spacing, quantities (XLSX / XLS / CSV / PDF)",
    categories: ["reinforcement_schedule", "spreadsheet"],
    requirementByTask: {
      footing_reinforcement_detail: "Either",
      beam_reinforcement_detail: "Either",
      column_reinforcement_detail: "Either",
      architectural_plan_review: "Optional",
    },
  },
  {
    label: "BBS (Bar Bending Schedule)",
    purpose: "Bar marks, cut lengths & shape codes (SDI / PDF / XLSX)",
    categories: ["bar_bending_schedule"],
    requirementByTask: {
      footing_reinforcement_detail: "Either",
      beam_reinforcement_detail: "Either",
      column_reinforcement_detail: "Either",
      architectural_plan_review: "Optional",
    },
  },
  {
    label: "Reference drawing",
    purpose: "Drafting conventions & CAD layers (DXF / PDF)",
    categories: ["reference_cad", "reinforcement_drawing"],
    requirementByTask: {
      footing_reinforcement_detail: "Optional",
      beam_reinforcement_detail: "Optional",
      column_reinforcement_detail: "Optional",
      architectural_plan_review: "Optional",
    },
  },
  {
    label: "Project specifications",
    purpose: "Materials, clear cover & design rules (DOCX / General Notes PDF)",
    categories: ["specification", "structural_drawing"],
    requirementByTask: {
      footing_reinforcement_detail: "Optional",
      beam_reinforcement_detail: "Optional",
      column_reinforcement_detail: "Optional",
      architectural_plan_review: "Optional",
    },
  },
];

function getExtension(filename: string): string {
  const parts = filename.split(".");
  return parts.length > 1 ? `.${parts.pop()!.toLowerCase()}` : "";
}

function describeQueuedFile(file: File): {
  ext: string;
  badgeText: string;
  variant: "success" | "info" | "warning" | "secondary";
  isDwg: boolean;
} {
  const ext = getExtension(file.name);
  if (ext === ".sdi") return { ext, badgeText: "CADS RC BBS (.sdi)", variant: "success", isDwg: false };
  if (ext === ".dxf") return { ext, badgeText: "CAD Entities (.dxf)", variant: "success", isDwg: false };
  if (ext === ".pdf") return { ext, badgeText: "Drawing / Schedule (.pdf)", variant: "info", isDwg: false };
  if (ext === ".xlsx" || ext === ".xls" || ext === ".csv") {
    return { ext, badgeText: `Schedule (${ext})`, variant: "info", isDwg: false };
  }
  if (ext === ".json") {
    return { ext, badgeText: "Engineering JSON (.json)", variant: "info", isDwg: false };
  }
  if (ext === ".docx") return { ext, badgeText: "Specification (.docx)", variant: "info", isDwg: false };
  if (ext === ".png" || ext === ".jpg" || ext === ".jpeg") {
    return { ext, badgeText: `Image / OCR (${ext})`, variant: "secondary", isDwg: false };
  }
  if (ext === ".dwg") return { ext, badgeText: "Header Only (.dwg)", variant: "warning", isDwg: true };
  return { ext, badgeText: ext || "file", variant: "secondary", isDwg: false };
}

export function DocumentUploadPage() {
  const activeProjectId = useWorkspaceStore((s) => s.activeProjectId);
  const queryClient = useQueryClient();
  const fileInputRef = React.useRef<HTMLInputElement | null>(null);
  const allFilesInputRef = React.useRef<HTMLInputElement | null>(null);

  const [dragActive, setDragActive] = React.useState(false);
  const [selectedFiles, setSelectedFiles] = React.useState<File[]>([]);
  const [rejectedNotice, setRejectedNotice] = React.useState<string[]>([]);
  const [previewDoc, setPreviewDoc] = React.useState<DocumentItem | null>(null);
  const [selectedTask, setSelectedTask] = React.useState<EngineeringTaskOption>("footing_reinforcement_detail");
  const [uploadCategory, setUploadCategory] = React.useState<DocumentCategory | "">("");
  const [showTaskGuide, setShowTaskGuide] = React.useState(true);
  const [searchTerm, setSearchTerm] = React.useState("");
  const [debouncedSearch, setDebouncedSearch] = React.useState("");
  const [statusFilter, setStatusFilter] = React.useState<"all" | "parsed" | "attention">("all");
  const [categoryFilter, setCategoryFilter] = React.useState<string>("all");
  const [page, setPage] = React.useState(1);
  const [pageSize, setPageSize] = React.useState(25);
  const [uploadProgress, setUploadProgress] = React.useState<{
    active: boolean;
    completed: number;
    total: number;
    currentName: string;
  }>({ active: false, completed: 0, total: 0, currentName: "" });

  React.useEffect(() => {
    const t = window.setTimeout(() => setDebouncedSearch(searchTerm), 250);
    return () => window.clearTimeout(t);
  }, [searchTerm]);

  React.useEffect(() => {
    setPage(1);
  }, [activeProjectId]);

  const { data: documentsPage, isLoading, isPlaceholderData } = useQuery({
    queryKey: [
      "documents",
      activeProjectId,
      page,
      pageSize,
      debouncedSearch,
      categoryFilter,
      statusFilter,
    ],
    queryFn: () =>
      documentService.listByProject(activeProjectId!, {
        page,
        page_size: pageSize,
        search: debouncedSearch || undefined,
        category: categoryFilter !== "all" ? categoryFilter : undefined,
        processing_status: statusFilter !== "all" ? statusFilter : undefined,
      }),
    placeholderData: keepPreviousData,
    enabled: Boolean(activeProjectId),
  });

  const documents = documentsPage?.items ?? [];
  const pagination = documentsPage?.pagination;
  const summary = documentsPage?.summary;

  React.useEffect(() => {
    if (
      !isPlaceholderData &&
      pagination &&
      pagination.total_pages > 0 &&
      page > pagination.total_pages
    ) {
      setPage(pagination.total_pages);
    }
  }, [isPlaceholderData, pagination, page]);

  const existingFilenames = React.useMemo(
    () => new Set(documents.map((d) => d.filename.toLowerCase())),
    [documents]
  );

  const validateFiles = (files: File[]) => {
    const accepted: File[] = [];
    const rejected: string[] = [];
    const queuedNames = new Set(selectedFiles.map((f) => `${f.name.toLowerCase()}::${f.size}`));

    for (const file of files) {
      const ext = getExtension(file.name);
      if (!ALLOWED_EXTENSIONS.includes(ext)) {
        const msg = `${file.name} (${ext || "no extension"} is not supported)`;
        rejected.push(msg);
        toast.error(`Unsupported file type: ${file.name}`);
        continue;
      }
      if (file.size === 0) {
        rejected.push(`${file.name} (empty file)`);
        toast.error(`${file.name} is empty`);
        continue;
      }
      if (file.size > MAX_SIZE_BYTES) {
        rejected.push(`${file.name} (exceeds 100 MB limit)`);
        toast.error(`${file.name} exceeds 100 MB limit`);
        continue;
      }
      const key = `${file.name.toLowerCase()}::${file.size}`;
      if (queuedNames.has(key)) {
        continue;
      }
      queuedNames.add(key);
      accepted.push(file);
    }

    setRejectedNotice(rejected);
    return accepted;
  };

  const handleFilesSelected = (fileList: FileList | null) => {
    if (!fileList) return;
    const valid = validateFiles(Array.from(fileList));
    if (valid.length > 0) {
      setSelectedFiles((prev) => [...prev, ...valid]);
    }
    if (fileInputRef.current) fileInputRef.current.value = "";
    if (allFilesInputRef.current) allFilesInputRef.current.value = "";
  };

  const uploadMutation = useMutation({
    mutationFn: async () => {
      const filesToUpload = [...selectedFiles];
      const uploadedDocs: DocumentItem[] = [];
      const errors: string[] = [];

      setUploadProgress({
        active: true,
        completed: 0,
        total: filesToUpload.length,
        currentName: filesToUpload[0]?.name ?? "",
      });

      for (let i = 0; i < filesToUpload.length; i += 1) {
        const file = filesToUpload[i];
        setUploadProgress({
          active: true,
          completed: i,
          total: filesToUpload.length,
          currentName: file.name,
        });
        try {
          const res = await documentService.upload(activeProjectId!, [file], uploadCategory);
          uploadedDocs.push(...res);
        } catch (err) {
          errors.push(`${file.name}: ${err instanceof Error ? err.message : "Upload failed"}`);
        }
      }

      setUploadProgress({
        active: false,
        completed: filesToUpload.length,
        total: filesToUpload.length,
        currentName: "",
      });

      return { uploadedDocs, errors };
    },
    onSuccess: ({ uploadedDocs, errors }) => {
      queryClient.invalidateQueries({ queryKey: ["documents", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["projects"] });
      setSelectedFiles([]);
      setUploadCategory("");

      const parsedCount = uploadedDocs.filter((d) => d.processing_status === "parsed").length;
      const partialCount = uploadedDocs.filter((d) => d.processing_status === "partial_support").length;
      const failedCount = uploadedDocs.filter((d) => d.processing_status === "failed").length + errors.length;

      if (uploadedDocs.length > 0) {
        toast.success(
          `Uploaded ${uploadedDocs.length} file(s): ${parsedCount} parsed` +
            (partialCount > 0 ? `, ${partialCount} partial` : "") +
            (failedCount > 0 ? `, ${failedCount} failed` : "")
        );
      }
      if (errors.length > 0) {
        toast.error(errors[0]);
      }
    },
    onError: (err) => {
      setUploadProgress({ active: false, completed: 0, total: 0, currentName: "" });
      toast.error(err instanceof Error ? err.message : "Upload failed");
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => documentService.remove(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["documents", activeProjectId] });
      toast.success("Document removed");
    },
  });

  const bulkCleanupMutation = useMutation({
    mutationFn: async (ids: string[]) => {
      for (const id of ids) {
        await documentService.remove(id);
      }
      return ids.length;
    },
    onSuccess: (count) => {
      queryClient.invalidateQueries({ queryKey: ["documents", activeProjectId] });
      toast.success(`Removed ${count} partial/failed document(s)`);
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Cleanup failed");
    },
  });

  const bulkRetryMutation = useMutation({
    mutationFn: async (ids: string[]) => {
      for (const id of ids) {
        await documentService.retry(id);
      }
      return ids.length;
    },
    onSuccess: (count) => {
      queryClient.invalidateQueries({ queryKey: ["documents", activeProjectId] });
      toast.success(`Re-processed ${count} document(s)`);
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Retry failed");
    },
  });

  const retryMutation = useMutation({
    mutationFn: (id: string) => documentService.retry(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["documents", activeProjectId] });
      toast.success("Document re-processed");
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Retry failed");
    },
  });

  const categoryMutation = useMutation({
    mutationFn: ({ id, category }: { id: string; category: DocumentCategory }) =>
      documentService.updateCategory(id, category),
    onSuccess: (updated) => {
      queryClient.invalidateQueries({ queryKey: ["documents", activeProjectId] });
      toast.success(
        `Category updated to ${updated.category.replace(/_/g, " ")} for ${updated.filename}`
      );
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Failed to update category");
    },
  });

  if (!activeProjectId) {
    return (
      <EmptyState
        icon={FileText}
        title="No active project selected"
        description="Select or create a project from the top selector or Projects page before uploading documents."
      />
    );
  }

  const queuedDwgCount = selectedFiles.filter((f) => getExtension(f.name) === ".dwg").length;
  const totalDocsCount = summary?.total_all ?? pagination?.total_items ?? documents.length;
  const parsedDocsCount = summary?.parsed_count ?? documents.filter((d) => d.processing_status === "parsed").length;
  const attentionDocsCount =
    summary?.attention_count ??
    documents.filter(
      (d) =>
        d.processing_status === "failed" ||
        d.processing_status === "partial_support" ||
        d.processing_status === "ocr_required"
    ).length;
  const attentionDocs = documents.filter(
    (d) => d.processing_status === "failed" || d.processing_status === "partial_support" || d.processing_status === "ocr_required"
  );
  const failedDocs = documents.filter((d) => d.processing_status === "failed");

  const presentCategories = new Set(
    documents.filter((d) => d.processing_status === "parsed").map((d) => d.category)
  );

  return (
    <div className="space-y-6">
      <PageHeader
        title="Engineering Document Upload"
        description="Upload only the documents you currently have. Missing inputs are identified per engineering task—no category is blindly mandatory."
        actions={
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => setShowTaskGuide((v) => !v)}
          >
            <Info className="h-4 w-4" />
            {showTaskGuide ? "Hide Input Guide" : "Show Input Guide"}
          </Button>
        }
      />

      {showTaskGuide && (
        <Card>
          <CardHeader className="pb-3">
            <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <div>
                <CardTitle className="text-base">Optional Inputs Guide by Engineering Task</CardTitle>
                <CardDescription>
                  Select your target task to see which input categories are useful and what is already parsed in this project.
                </CardDescription>
              </div>
              <div className="w-full sm:w-64">
                <Select
                  aria-label="Target task guide"
                  value={selectedTask}
                  onChange={(e) => setSelectedTask(e.target.value as EngineeringTaskOption)}
                >
                  <option value="footing_reinforcement_detail">Footing Reinforcement Detail</option>
                  <option value="beam_reinforcement_detail">Beam Reinforcement Detail</option>
                  <option value="column_reinforcement_detail">Column Reinforcement Detail</option>
                  <option value="architectural_plan_review">Architectural Plan Review</option>
                </Select>
              </div>
            </div>
          </CardHeader>
          <CardContent>
            <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {INPUT_CHECKLIST.map((item) => {
                const isPresent = item.categories.some((c) => presentCategories.has(c));
                const coveredByPair =
                  !isPresent &&
                  ((item.label === "Reinforcement schedule" && presentCategories.has("bar_bending_schedule")) ||
                    (item.label === "BBS (Bar Bending Schedule)" &&
                      (presentCategories.has("reinforcement_schedule") || presentCategories.has("spreadsheet"))));
                const isSatisfied = isPresent || coveredByPair;
                const req = item.requirementByTask[selectedTask];
                const badgeLabel = isPresent
                  ? "Uploaded"
                  : coveredByPair
                    ? item.label === "Reinforcement schedule"
                      ? "Covered by BBS"
                      : "Covered by Schedule"
                    : req === "Either"
                      ? "Schedule or BBS"
                      : req;
                return (
                  <div
                    key={item.label}
                    className={`flex items-start justify-between gap-2 rounded-md border p-2.5 text-xs ${
                      isSatisfied
                        ? "border-emerald-200 bg-emerald-50/40 dark:border-emerald-900 dark:bg-emerald-950/20"
                        : "bg-muted/20"
                    }`}
                  >
                    <div className="space-y-0.5">
                      <div className="flex items-center gap-1.5 font-medium text-foreground">
                        {isSatisfied ? (
                          <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
                        ) : (
                          <FileCheck2 className="h-3.5 w-3.5 text-muted-foreground" />
                        )}
                        {item.label}
                      </div>
                      <p className="text-[11px] text-muted-foreground">{item.purpose}</p>
                    </div>
                    <Badge
                      variant={
                        isSatisfied
                          ? "success"
                          : req === "Recommended"
                            ? "info"
                            : req === "Either"
                              ? "warning"
                              : "secondary"
                      }
                      className="shrink-0"
                    >
                      {badgeLabel}
                    </Badge>
                  </div>
                );
              })}
            </div>
          </CardContent>
        </Card>
      )}

      <Card>
        <CardHeader>
          <CardTitle>Upload Drawings, Schedules & Specifications</CardTitle>
          <CardDescription>
            Full parsing: <strong>PDF, DXF, SDI (CADS RC BBS), XLSX, XLS, CSV, DOCX</strong> • Images/OCR: <strong>PNG, JPG, JPEG</strong> • Header-only: <strong>DWG</strong>
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div
            onDragOver={(e) => {
              e.preventDefault();
              setDragActive(true);
            }}
            onDragLeave={() => setDragActive(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragActive(false);
              handleFilesSelected(e.dataTransfer.files);
            }}
            className={`flex flex-col items-center justify-center rounded-lg border-2 border-dashed p-8 text-center transition-colors ${
              dragActive ? "border-primary bg-primary/5" : "border-border bg-muted/20 hover:border-primary/50"
            }`}
          >
            <Upload className="mb-3 h-8 w-8 text-muted-foreground" />
            <p className="text-sm font-medium">
              Drag & drop engineering documents here, or choose files from your computer
            </p>
            <p className="mt-1 text-xs text-muted-foreground">
              Max 100 MB per file. Prefer <strong>.pdf</strong>, <strong>.dxf</strong>, <strong>.sdi</strong>, or <strong>.xlsx/.xls</strong> for full extraction.
            </p>
            <input
              ref={fileInputRef}
              type="file"
              multiple
              accept={ACCEPT_ATTR}
              className="hidden"
              data-testid="document-file-input"
              onChange={(e) => handleFilesSelected(e.target.files)}
            />
            <input
              ref={allFilesInputRef}
              type="file"
              multiple
              className="hidden"
              data-testid="document-all-files-input"
              onChange={(e) => handleFilesSelected(e.target.files)}
            />
            <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
              <Button
                type="button"
                variant="default"
                size="sm"
                onClick={() => fileInputRef.current?.click()}
              >
                <Upload className="h-4 w-4" />
                Select Files
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                title="Show all files in your OS file manager without extension filtering"
                onClick={() => allFilesInputRef.current?.click()}
              >
                <FolderOpen className="h-4 w-4" />
                Browse All Files
              </Button>
            </div>
          </div>

          {rejectedNotice.length > 0 && (
            <div className="flex items-start justify-between gap-3 rounded-md border border-red-200 bg-red-50/70 p-3 text-xs text-red-900 dark:border-red-900 dark:bg-red-950/30 dark:text-red-200">
              <div className="space-y-1">
                <div className="font-semibold">Some files were skipped:</div>
                <ul className="list-disc pl-4">
                  {rejectedNotice.map((msg) => (
                    <li key={msg}>{msg}</li>
                  ))}
                </ul>
              </div>
              <Button
                type="button"
                size="icon"
                variant="ghost"
                className="h-6 w-6 shrink-0"
                onClick={() => setRejectedNotice([])}
              >
                <X className="h-3.5 w-3.5" />
              </Button>
            </div>
          )}

          {selectedFiles.length > 0 && (
            <div className="space-y-3 rounded-md border p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs font-semibold">
                  Queued for upload ({selectedFiles.length})
                </span>
                <div className="flex flex-wrap items-center gap-2">
                  <Select
                    aria-label="Upload category override"
                    className="h-8 w-52 text-xs"
                    value={uploadCategory}
                    disabled={uploadProgress.active}
                    onChange={(e) => setUploadCategory(e.target.value as DocumentCategory | "")}
                  >
                    <option value="">Auto-detect (AI)</option>
                    {DOCUMENT_CATEGORY_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </Select>
                  {queuedDwgCount > 0 && (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() =>
                        setSelectedFiles((prev) =>
                          prev.filter((f) => getExtension(f.name) !== ".dwg")
                        )
                      }
                    >
                      Skip {queuedDwgCount} .dwg file(s)
                    </Button>
                  )}
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={uploadProgress.active}
                    onClick={() => setSelectedFiles([])}
                  >
                    Clear
                  </Button>
                  <Button
                    size="sm"
                    onClick={() => uploadMutation.mutate()}
                    disabled={uploadMutation.isPending || uploadProgress.active}
                  >
                    {uploadProgress.active
                      ? `Uploading ${uploadProgress.completed + 1}/${uploadProgress.total}...`
                      : "Upload All"}
                  </Button>
                </div>
              </div>

              {queuedDwgCount > 0 && (
                <div className="flex items-start gap-2 rounded-md border border-amber-200 bg-amber-50/70 p-2.5 text-xs text-amber-900 dark:border-amber-900 dark:bg-amber-950/30 dark:text-amber-200">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
                  <span>
                    <strong>{queuedDwgCount} binary .dwg file(s) queued.</strong> Binary .dwg files only inspect the AutoCAD header (no text or geometry extraction). If you already have <strong>.pdf</strong> or <strong>.dxf</strong> versions, upload those instead.
                  </span>
                </div>
              )}

              {uploadProgress.active && (
                <div className="space-y-1">
                  <div className="flex justify-between text-[11px] text-muted-foreground">
                    <span>Processing {uploadProgress.currentName}</span>
                    <span>
                      {uploadProgress.completed}/{uploadProgress.total}
                    </span>
                  </div>
                  <div className="h-2 w-full overflow-hidden rounded-full bg-muted">
                    <div
                      className="h-full bg-primary transition-all"
                      style={{
                        width: `${Math.round(
                          ((uploadProgress.completed + 0.5) / Math.max(uploadProgress.total, 1)) * 100
                        )}%`,
                      }}
                    />
                  </div>
                </div>
              )}

              <ul className="max-h-60 space-y-1.5 overflow-y-auto text-xs">
                {selectedFiles.map((f, idx) => {
                  const meta = describeQueuedFile(f);
                  const alreadyUploaded = existingFilenames.has(f.name.toLowerCase());
                  return (
                    <li
                      key={`${f.name}-${idx}`}
                      className="flex items-center justify-between gap-2 rounded border bg-muted/20 px-2.5 py-1.5"
                    >
                      <div className="flex min-w-0 items-center gap-2">
                        <span className="truncate font-medium text-foreground">{f.name}</span>
                        <Badge variant={meta.variant} className="shrink-0 text-[10px]">
                          {meta.badgeText}
                        </Badge>
                        {alreadyUploaded && (
                          <Badge variant="outline" className="shrink-0 text-[10px]">
                            Already in register
                          </Badge>
                        )}
                      </div>
                      <div className="flex shrink-0 items-center gap-2">
                        <span className="font-mono text-muted-foreground">{formatBytes(f.size)}</span>
                        <Button
                          type="button"
                          size="icon"
                          variant="ghost"
                          className="h-6 w-6"
                          title={`Remove ${f.name}`}
                          disabled={uploadProgress.active}
                          onClick={() =>
                            setSelectedFiles((prev) => prev.filter((_, i) => i !== idx))
                          }
                        >
                          <X className="h-3.5 w-3.5" />
                        </Button>
                      </div>
                    </li>
                  );
                })}
              </ul>
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <CardTitle>Project Document Register</CardTitle>
              <CardDescription>
                Parser capability, automatic classification, and processing status per file.
                {totalDocsCount > 0 && ` (${parsedDocsCount} parsed, ${attentionDocsCount} need attention)`}
              </CardDescription>
            </div>
            {totalDocsCount > 0 && (
              <div className="flex flex-wrap items-center gap-2">
                {failedDocs.length > 0 && (
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={bulkRetryMutation.isPending}
                    onClick={() => bulkRetryMutation.mutate(failedDocs.map((d) => d.id))}
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
                    Retry Failed ({failedDocs.length})
                  </Button>
                )}
                {attentionDocs.length > 0 && (
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="text-destructive hover:text-destructive"
                    disabled={bulkCleanupMutation.isPending}
                    onClick={() => bulkCleanupMutation.mutate(attentionDocs.map((d) => d.id))}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    Remove Partial/Failed ({attentionDocs.length})
                  </Button>
                )}
              </div>
            )}
          </div>
          {totalDocsCount > 0 && (
            <div className="flex flex-col gap-2 pt-2 sm:flex-row sm:items-center sm:justify-between">
              <div className="flex flex-wrap items-center gap-2">
                <div className="relative w-full sm:w-60">
                  <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
                  <Input
                    value={searchTerm}
                    onChange={(e) => {
                      setSearchTerm(e.target.value);
                      setPage(1);
                    }}
                    placeholder="Filter by filename..."
                    className="pl-8"
                  />
                </div>
                <Select
                  aria-label="Filter documents by category"
                  className="h-9 w-48 text-xs"
                  value={categoryFilter}
                  onChange={(e) => {
                    setCategoryFilter(e.target.value);
                    setPage(1);
                  }}
                >
                  <option value="all">All categories</option>
                  {DOCUMENT_CATEGORY_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </Select>
              </div>
              <div className="flex gap-1.5">
                <Button
                  type="button"
                  size="sm"
                  variant={statusFilter === "all" ? "default" : "outline"}
                  onClick={() => {
                    setStatusFilter("all");
                    setPage(1);
                  }}
                >
                  All ({totalDocsCount})
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant={statusFilter === "parsed" ? "default" : "outline"}
                  onClick={() => {
                    setStatusFilter("parsed");
                    setPage(1);
                  }}
                >
                  Parsed ({parsedDocsCount})
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant={statusFilter === "attention" ? "default" : "outline"}
                  onClick={() => {
                    setStatusFilter("attention");
                    setPage(1);
                  }}
                >
                  Needs Attention ({attentionDocsCount})
                </Button>
              </div>
            </div>
          )}
        </CardHeader>
        <CardContent className="space-y-3">
          {isLoading ? (
            <LoadingPanel label="Loading documents..." />
          ) : totalDocsCount === 0 ? (
            <p className="py-6 text-center text-xs text-muted-foreground">
              No documents uploaded to this project yet.
            </p>
          ) : documents.length === 0 ? (
            <p className="py-6 text-center text-xs text-muted-foreground">
              No documents match the current filter.
            </p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Filename</TableHead>
                  <TableHead>Category</TableHead>
                  <TableHead>Size</TableHead>
                  <TableHead>Support</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Uploaded</TableHead>
                  <TableHead className="text-right">Actions</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {documents.map((doc) => (
                  <TableRow key={doc.id}>
                    <TableCell className="font-medium">
                      <div>{doc.filename}</div>
                      {doc.error_message && (
                        <div className="text-[11px] text-amber-700 dark:text-amber-400">
                          {doc.error_message}
                        </div>
                      )}
                    </TableCell>
                    <TableCell className="text-xs">
                      <div className="space-y-1">
                        <Select
                          aria-label={`Category for ${doc.filename}`}
                          className="h-8 min-w-[175px] text-xs"
                          value={doc.category}
                          disabled={categoryMutation.isPending}
                          onChange={(e) =>
                            categoryMutation.mutate({
                              id: doc.id,
                              category: e.target.value as DocumentCategory,
                            })
                          }
                        >
                          {DOCUMENT_CATEGORY_OPTIONS.map((opt) => (
                            <option key={opt.value} value={opt.value}>
                              {opt.label}
                            </option>
                          ))}
                        </Select>
                        {typeof doc.metadata_json?.classification_source === "string" && (
                          <div
                            className="text-[10px] text-muted-foreground"
                            title={
                              typeof doc.metadata_json?.classification_reason === "string"
                                ? doc.metadata_json.classification_reason
                                : undefined
                            }
                          >
                            {doc.metadata_json.classification_source === "ai_gemini"
                              ? "AI classified"
                              : doc.metadata_json.classification_source === "user_override"
                                ? "Manual selection"
                                : doc.metadata_json.classification_source === "deterministic_parser"
                                  ? "Format detected"
                                  : "Rule fallback"}
                          </div>
                        )}
                      </div>
                    </TableCell>
                    <TableCell className="font-mono text-xs">
                      {formatBytes(doc.file_size_bytes)}
                    </TableCell>
                    <TableCell>
                      <StatusBadge status={doc.support_level} />
                    </TableCell>
                    <TableCell>
                      <StatusBadge status={doc.processing_status} />
                    </TableCell>
                    <TableCell className="font-mono text-xs text-muted-foreground">
                      {formatDateTime(doc.created_at)}
                    </TableCell>
                    <TableCell className="text-right">
                      <div className="flex justify-end gap-1">
                        <Button
                          size="icon"
                          variant="ghost"
                          title="Inspect metadata"
                          onClick={() => setPreviewDoc(doc)}
                        >
                          <Eye className="h-4 w-4" />
                        </Button>
                        <Button
                          size="icon"
                          variant="ghost"
                          title="Retry parsing"
                          onClick={() => retryMutation.mutate(doc.id)}
                        >
                          <RefreshCw className="h-4 w-4" />
                        </Button>
                        <Button
                          size="icon"
                          variant="ghost"
                          title="Download source"
                          onClick={() => documentService.download(doc.id, doc.filename)}
                        >
                          <Download className="h-4 w-4" />
                        </Button>
                        <Button
                          size="icon"
                          variant="ghost"
                          title="Delete document"
                          onClick={() => deleteMutation.mutate(doc.id)}
                        >
                          <Trash2 className="h-4 w-4 text-destructive" />
                        </Button>
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
          <PaginationBar
            pagination={pagination}
            pageSize={pageSize}
            onPageChange={setPage}
            onPageSizeChange={(next) => {
              setPageSize(next);
              setPage(1);
            }}
            itemLabel="documents"
          />
        </CardContent>
      </Card>

      {previewDoc && (
        <Card>
          <CardHeader className="flex flex-row items-center justify-between">
            <div>
              <CardTitle>Document Metadata Preview: {previewDoc.filename}</CardTitle>
              <CardDescription>
                Parser: {previewDoc.parser_used ?? "N/A"} | MIME: {previewDoc.mime_type}
              </CardDescription>
            </div>
            <Button size="sm" variant="outline" onClick={() => setPreviewDoc(null)}>
              Close
            </Button>
          </CardHeader>
          <CardContent>
            <pre className="max-h-72 overflow-auto rounded-md bg-muted p-4 font-mono text-xs">
              {JSON.stringify(previewDoc.metadata_json ?? {}, null, 2)}
            </pre>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
