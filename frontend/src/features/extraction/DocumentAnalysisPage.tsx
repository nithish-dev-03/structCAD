import React from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Cpu,
  Edit3,
  Eye,
  FileDown,
  FileSearch,
  HelpCircle,
  Layers,
  ShieldAlert,
  X,
  XCircle,
} from "lucide-react";
import { toast } from "sonner";
import { documentService, workflowService } from "@/services/projectService";
import { useWorkspaceStore } from "@/stores/workspaceStore";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { EmptyState, LoadingPanel, PageHeader } from "@/components/common/EmptyState";
import { StatusBadge } from "@/components/common/StatusBadge";
import { AiInsightsPanel } from "@/components/common/AiInsightsPanel";
import { PaginationBar } from "@/components/common/PaginationBar";
import { DxfPreviewViewer } from "@/components/common/DxfPreviewViewer";
import type {
  CanonicalEngineeringProperty,
  ExtractionFilterParams,
  PropertyFilterParams,
  SourcePreviewResponse,
} from "@/types/api";

function buildFilterParams(
  search: string,
  filterMethod: string,
  memberFilter: string,
  fieldFilter: string,
  docFilter: string,
  methodFilter: string
): ExtractionFilterParams {
  const params: ExtractionFilterParams = {};
  if (search.trim()) params.search = search.trim();
  if (memberFilter.trim()) params.member_id = memberFilter.trim();
  if (fieldFilter.trim()) params.field_name = fieldFilter.trim();
  if (docFilter !== "all") params.document_id = docFilter;
  if (methodFilter !== "all") params.extraction_method = methodFilter;
  if (filterMethod === "inferred") {
    params.is_inferred = true;
  } else if (filterMethod === "facts") {
    params.is_inferred = false;
  } else if (filterMethod !== "all") {
    params.verification_status = filterMethod;
  }
  return params;
}

function buildPropertyFilterParams(
  search: string,
  filterStatus: string,
  memberFilter: string,
  fieldFilter: string,
  docFilter: string,
  methodFilter: string,
  corroboratedOnly: boolean
): PropertyFilterParams {
  const params: PropertyFilterParams = {};
  if (search.trim()) params.search = search.trim();
  if (memberFilter.trim()) params.member_id = memberFilter.trim();
  if (fieldFilter.trim()) params.field_name = fieldFilter.trim();
  if (docFilter !== "all") params.document_id = docFilter;
  if (methodFilter !== "all") params.extraction_method = methodFilter;
  if (filterStatus === "conflicting" || filterStatus === "conflict") {
    params.conflicts_only = true;
  } else if (filterStatus !== "all" && filterStatus !== "facts" && filterStatus !== "inferred") {
    params.review_status = filterStatus;
  }
  if (corroboratedOnly) params.corroborated_only = true;
  return params;
}

const EVIDENCE_ROLE_LABELS: Record<string, { label: string; className: string }> = {
  primary: {
    label: "Primary",
    className: "bg-blue-50 text-blue-700 border-blue-200 dark:bg-blue-950/40 dark:text-blue-300",
  },
  independent_corroboration: {
    label: "Corroborated Source",
    className:
      "bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/40 dark:text-emerald-300",
  },
  duplicate_copy: {
    label: "Duplicate Extraction",
    className: "bg-muted text-muted-foreground border-border",
  },
  conflicting_value: {
    label: "Conflict",
    className: "bg-red-50 text-red-700 border-red-200 dark:bg-red-950/40 dark:text-red-300",
  },
  rejected: {
    label: "Rejected",
    className: "bg-muted text-muted-foreground border-border line-through",
  },
};

export function DocumentAnalysisPage() {
  const activeProjectId = useWorkspaceStore((s) => s.activeProjectId);
  const queryClient = useQueryClient();
  const navigate = useNavigate();

  const [userViewChoice, setUserViewChoice] = React.useState<"properties" | "evidence" | null>(
    null
  );
  const [search, setSearch] = React.useState("");
  const [debouncedSearch, setDebouncedSearch] = React.useState("");
  const [filterMethod, setFilterMethod] = React.useState("all");
  const [memberFilter, setMemberFilter] = React.useState("");
  const [fieldFilter, setFieldFilter] = React.useState("");
  const [docFilter, setDocFilter] = React.useState("all");
  const [methodFilter, setMethodFilter] = React.useState("all");
  const [corroboratedOnly, setCorroboratedOnly] = React.useState(false);

  // Evidence table state
  const [page, setPage] = React.useState(1);
  const [pageSize, setPageSize] = React.useState(25);
  const [selectedIds, setSelectedIds] = React.useState<Set<string>>(() => new Set());
  const [selectionScope, setSelectionScope] = React.useState<"selected_ids" | "all_matching">(
    "selected_ids"
  );
  const [pendingBulkConfirm, setPendingBulkConfirm] = React.useState<{
    targetStatus: "verified" | "conflicting";
    scope: "selected_ids" | "all_matching";
    count: number;
  } | null>(null);

  // Properties view state
  const [propPage, setPropPage] = React.useState(1);
  const [propPageSize, setPropPageSize] = React.useState(25);
  const [expandedPropKeys, setExpandedPropKeys] = React.useState<Set<string>>(() => new Set());
  const [selectedPropKeys, setSelectedPropKeys] = React.useState<Set<string>>(() => new Set());
  const [propSelectionScope, setPropSelectionScope] = React.useState<
    "selected_keys" | "all_matching"
  >("selected_keys");
  const [editingProperty, setEditingProperty] =
    React.useState<CanonicalEngineeringProperty | null>(null);
  const [correctedValue, setCorrectedValue] = React.useState("");
  const [correctedUnit, setCorrectedUnit] = React.useState("");
  const [correctionReason, setCorrectionReason] = React.useState("");
  const [correctionProvenance, setCorrectionProvenance] = React.useState("");
  const [clarifyTarget, setClarifyTarget] = React.useState<CanonicalEngineeringProperty | null>(null);
  const [clarifyReason, setClarifyReason] = React.useState("");
  const [sourcePreview, setSourcePreview] = React.useState<SourcePreviewResponse | null>(null);
  const [sourcePreviewLoading, setSourcePreviewLoading] = React.useState(false);

  const selectAllRef = React.useRef<HTMLInputElement | null>(null);

  React.useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedSearch(search);
    }, 250);
    return () => window.clearTimeout(timer);
  }, [search]);

  React.useEffect(() => {
    setPage(1);
    setPropPage(1);
    setSelectedIds(new Set());
    setSelectedPropKeys(new Set());
    setSelectionScope("selected_ids");
    setPropSelectionScope("selected_keys");
    setPendingBulkConfirm(null);
    setEditingProperty(null);
    setClarifyTarget(null);
    setSourcePreview(null);
  }, [activeProjectId]);

  const activeFilters = React.useMemo(
    () =>
      buildFilterParams(
        debouncedSearch,
        filterMethod,
        memberFilter,
        fieldFilter,
        docFilter,
        methodFilter
      ),
    [debouncedSearch, filterMethod, memberFilter, fieldFilter, docFilter, methodFilter]
  );

  const activePropFilters = React.useMemo(
    () =>
      buildPropertyFilterParams(
        debouncedSearch,
        filterMethod,
        memberFilter,
        fieldFilter,
        docFilter,
        methodFilter,
        corroboratedOnly
      ),
    [
      debouncedSearch,
      filterMethod,
      memberFilter,
      fieldFilter,
      docFilter,
      methodFilter,
      corroboratedOnly,
    ]
  );

  const { data: docsPage } = useQuery({
    queryKey: ["documents", activeProjectId, "for-analysis-filter"],
    queryFn: () => documentService.listByProject(activeProjectId!, { page: 1, page_size: 100 }),
    enabled: Boolean(activeProjectId),
  });

  const { data: jobs = [] } = useQuery({
    queryKey: ["jobs", activeProjectId],
    queryFn: () => workflowService.listProjectJobs(activeProjectId!),
    enabled: Boolean(activeProjectId),
  });

  const {
    data: propertiesPage,
    isLoading: propsLoading,
    isFetching: propsFetching,
  } = useQuery({
    queryKey: [
      "properties",
      activeProjectId,
      propPage,
      propPageSize,
      debouncedSearch,
      filterMethod,
      memberFilter,
      fieldFilter,
      docFilter,
      methodFilter,
      corroboratedOnly,
    ],
    queryFn: () =>
      documentService.listProjectProperties(activeProjectId!, {
        page: propPage,
        page_size: propPageSize,
        ...activePropFilters,
      }),
    placeholderData: keepPreviousData,
    enabled: Boolean(activeProjectId),
  });

  const {
    data: extractionsPage,
    isLoading,
    isFetching,
    isPlaceholderData,
    isError,
    error,
  } = useQuery({
    queryKey: [
      "extractions",
      activeProjectId,
      page,
      pageSize,
      debouncedSearch,
      filterMethod,
      memberFilter,
      fieldFilter,
      docFilter,
      methodFilter,
    ],
    queryFn: () =>
      documentService.listProjectExtractions(activeProjectId!, {
        page,
        page_size: pageSize,
        ...activeFilters,
      }),
    placeholderData: keepPreviousData,
    enabled: Boolean(activeProjectId),
  });

  const propertyItems = propertiesPage?.items ?? [];
  const propertyPagination = propertiesPage?.pagination;
  const metrics = propertiesPage?.summary;
  const totalPropertiesMatching = propertyPagination?.total_items ?? 0;
  const hasConsolidatedProperties =
    (metrics?.unique_canonical_properties ?? propertyItems.length) > 0;

  const activeView: "properties" | "evidence" =
    userViewChoice ?? (hasConsolidatedProperties ? "properties" : "evidence");

  const records = extractionsPage?.items ?? [];
  const pagination = extractionsPage?.pagination;
  const totalMatching = pagination?.total_items ?? 0;
  const summary = extractionsPage?.summary;
  const docsList = docsPage?.items ?? [];
  const totalDocumentsCount =
    docsPage?.summary?.total_all ?? docsPage?.pagination?.total_items ?? 0;

  // Group paginated properties visually by canonical member while keeping server-side page order
  const groupedPropertiesByMember = React.useMemo(() => {
    const groups: Array<{
      canonical_member_key: string;
      member_id: string;
      member_type: string;
      member_type_label: string;
      level?: string | null;
      items: CanonicalEngineeringProperty[];
    }> = [];
    const byKey = new Map<string, (typeof groups)[number]>();
    for (const p of propertyItems) {
      let grp = byKey.get(p.canonical_member_key);
      if (!grp) {
        grp = {
          canonical_member_key: p.canonical_member_key,
          member_id: p.member_id,
          member_type: p.member_type,
          member_type_label: p.member_type_label,
          level: p.level,
          items: [],
        };
        byKey.set(p.canonical_member_key, grp);
        groups.push(grp);
      }
      grp.items.push(p);
    }
    return groups;
  }, [propertyItems]);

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

  const invalidateAllReviewQueries = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["properties", activeProjectId] }),
      queryClient.invalidateQueries({ queryKey: ["extractions", activeProjectId] }),
    ]);
    queryClient.invalidateQueries({ queryKey: ["validation", activeProjectId] });
    queryClient.invalidateQueries({ queryKey: ["cad-eligibility", activeProjectId] });
  };

  const verifyMutation = useMutation({
    mutationFn: ({ id, status }: { id: string; status: string }) =>
      documentService.updateExtraction(id, { verification_status: status }),
    onSuccess: async () => {
      await invalidateAllReviewQueries();
      toast.success("Extraction verification updated");
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Failed to update record");
    },
  });

  const bulkMutation = useMutation({
    mutationFn: ({
      status,
      scope,
    }: {
      status: "verified" | "conflicting";
      scope: "selected_ids" | "all_matching";
    }) =>
      scope === "all_matching"
        ? documentService.bulkUpdateExtraction(activeProjectId!, {
            selection_scope: "all_matching",
            filters: activeFilters,
            verification_status: status,
          })
        : documentService.bulkUpdateExtraction(activeProjectId!, {
            selection_scope: "selected_ids",
            record_ids: Array.from(selectedIds),
            verification_status: status,
          }),
    onSuccess: async (res) => {
      await invalidateAllReviewQueries();
      setSelectedIds(new Set());
      setSelectionScope("selected_ids");
      setPendingBulkConfirm(null);
      if (res.not_found_count > 0) {
        toast.warning(
          `Updated ${res.updated_count} of ${res.unique_requested_count} record(s) to ${res.verification_status} (${res.not_found_count} unavailable/out-of-scope).`
        );
      } else {
        toast.success(
          `Updated ${res.updated_count.toLocaleString()} record(s) to ${res.verification_status}`
        );
      }
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Bulk update failed");
    },
  });

  const propertyReviewMutation = useMutation({
    mutationFn: (payload: Parameters<typeof documentService.reviewProperty>[1]) =>
      documentService.reviewProperty(activeProjectId!, payload),
    onSuccess: async (updated) => {
      await invalidateAllReviewQueries();
      setEditingProperty(null);
      setClarifyTarget(null);
      setClarifyReason("");
      toast.success(
        `${updated.member_id}.${updated.canonical_field} marked ${updated.review_status.replace(/_/g, " ")}`
      );
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Property review failed");
    },
  });

  const bulkPropertyReviewMutation = useMutation({
    mutationFn: ({
      action,
    }: {
      action: "verify" | "reject" | "flag_conflict" | "needs_clarification";
    }) =>
      documentService.bulkReviewProperties(activeProjectId!, {
        selection_scope: propSelectionScope,
        property_keys:
          propSelectionScope === "selected_keys" ? Array.from(selectedPropKeys) : undefined,
        filters: propSelectionScope === "all_matching" ? activePropFilters : undefined,
        action,
      }),
    onSuccess: async (res) => {
      await invalidateAllReviewQueries();
      setSelectedPropKeys(new Set());
      setPropSelectionScope("selected_keys");
      if (res.skipped_conflicting_count > 0) {
        toast.warning(
          `Updated ${res.updated_count} property(s); skipped ${res.skipped_conflicting_count} conflicting property(s) requiring manual resolution.`
        );
      } else {
        toast.success(`Updated ${res.updated_count} canonical property(s).`);
      }
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Bulk property review failed");
    },
  });

  const handleOpenSourcePreview = async (recordId: string) => {
    if (!activeProjectId) return;
    setSourcePreviewLoading(true);
    try {
      const data = await documentService.previewEvidenceSource(activeProjectId, recordId);
      setSourcePreview(data);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Failed to load source preview");
    } finally {
      setSourcePreviewLoading(false);
    }
  };

  const visibleSelectedCount = React.useMemo(
    () =>
      selectionScope === "all_matching"
        ? records.length
        : records.filter((r) => selectedIds.has(r.id)).length,
    [records, selectedIds, selectionScope]
  );
  const allVisibleSelected = records.length > 0 && visibleSelectedCount === records.length;
  const someVisibleSelected =
    selectionScope === "selected_ids" &&
    visibleSelectedCount > 0 &&
    visibleSelectedCount < records.length;

  React.useEffect(() => {
    if (selectAllRef.current) {
      selectAllRef.current.indeterminate = someVisibleSelected;
    }
  }, [someVisibleSelected]);

  const effectiveSelectedCount =
    selectionScope === "all_matching" ? totalMatching : selectedIds.size;

  const toggleAllVisible = () => {
    if (isPlaceholderData) return;
    if (selectionScope === "all_matching") {
      setSelectionScope("selected_ids");
      setSelectedIds(new Set());
      return;
    }
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (allVisibleSelected) records.forEach((r) => next.delete(r.id));
      else records.forEach((r) => next.add(r.id));
      return next;
    });
  };

  const toggleRow = (id: string) => {
    if (isPlaceholderData) return;
    if (selectionScope === "all_matching") {
      setSelectionScope("selected_ids");
      const next = new Set(records.map((r) => r.id));
      next.delete(id);
      setSelectedIds(next);
      return;
    }
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const clearSelection = () => {
    setSelectedIds(new Set());
    setSelectionScope("selected_ids");
    setPendingBulkConfirm(null);
  };

  const effectivePropSelectedCount =
    propSelectionScope === "all_matching" ? totalPropertiesMatching : selectedPropKeys.size;
  const visiblePropSelectedCount =
    propSelectionScope === "all_matching"
      ? propertyItems.length
      : propertyItems.filter((p) => selectedPropKeys.has(p.property_key)).length;
  const allPropsVisibleSelected =
    propertyItems.length > 0 && visiblePropSelectedCount === propertyItems.length;

  const toggleAllPropsVisible = () => {
    if (propSelectionScope === "all_matching") {
      setPropSelectionScope("selected_keys");
      setSelectedPropKeys(new Set());
      return;
    }
    setSelectedPropKeys((prev) => {
      const next = new Set(prev);
      if (allPropsVisibleSelected) propertyItems.forEach((p) => next.delete(p.property_key));
      else propertyItems.forEach((p) => next.add(p.property_key));
      return next;
    });
  };

  const togglePropKey = (key: string) => {
    if (propSelectionScope === "all_matching") {
      setPropSelectionScope("selected_keys");
      const next = new Set(propertyItems.map((p) => p.property_key));
      next.delete(key);
      setSelectedPropKeys(next);
      return;
    }
    setSelectedPropKeys((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  };

  const toggleExpandProp = (key: string) => {
    setExpandedPropKeys((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  };

  const exportPdfMutation = useMutation({
    mutationFn: () =>
      workflowService.downloadCompleteAnalysisPdf(
        activeProjectId!,
        jobs[0]?.task_type || "all_members_validation"
      ),
    onSuccess: () => {
      toast.success("Downloaded complete engineering analysis PDF");
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Failed to export analysis PDF");
    },
  });

  const handleSearchChange = (value: string) => {
    setSearch(value);
    setPage(1);
    setPropPage(1);
    if (selectionScope === "all_matching") setSelectionScope("selected_ids");
    if (propSelectionScope === "all_matching") setPropSelectionScope("selected_keys");
  };

  const handleFilterChange = (value: string) => {
    setFilterMethod(value);
    setPage(1);
    setPropPage(1);
    setSelectedIds(new Set());
    setSelectedPropKeys(new Set());
    setSelectionScope("selected_ids");
    setPropSelectionScope("selected_keys");
    setPendingBulkConfirm(null);
  };

  const handlePageSizeChange = (nextSize: number) => {
    setPageSize(nextSize);
    setPage(1);
  };

  const openBulkConfirm = (targetStatus: "verified" | "conflicting") => {
    if (effectiveSelectedCount === 0) return;
    setPendingBulkConfirm({
      targetStatus,
      scope: selectionScope,
      count: effectiveSelectedCount,
    });
  };

  if (!activeProjectId) {
    return (
      <EmptyState
        icon={FileSearch}
        title="No active project"
        description="Select a project to inspect extracted engineering facts and source provenance."
        action={<Button onClick={() => navigate("/projects")}>Go to Projects</Button>}
      />
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Document Analysis & Provenance"
        description="Consolidate canonical member properties from multi-source evidence while preserving full source traceability."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Button
              size="sm"
              variant="outline"
              onClick={() => exportPdfMutation.mutate()}
              disabled={exportPdfMutation.isPending}
              title="Download complete PDF report including all extracted records, conflicts, and provenance"
            >
              <FileDown className="h-4 w-4" />
              {exportPdfMutation.isPending ? "Generating PDF..." : "Export Complete Analysis PDF"}
            </Button>
            <Button size="sm" variant="outline" onClick={() => navigate("/processing")}>
              <Cpu className="h-4 w-4" />
              AI Processing
            </Button>
          </div>
        }
      />

      <AiInsightsPanel job={jobs[0] ?? null} title="Latest AI Extraction Message & Document Notes" />

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-xs text-muted-foreground">Parsed Documents</CardTitle>
          </CardHeader>
          <CardContent className="text-2xl font-bold font-mono">
            {totalDocumentsCount.toLocaleString()}
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-xs text-muted-foreground">
              {metrics ? "Canonical Properties" : "Extracted Facts"}
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className="text-2xl font-bold font-mono">
              {metrics
                ? metrics.unique_canonical_properties.toLocaleString()
                : (summary?.direct_facts_count ?? totalMatching).toLocaleString()}
            </div>
            {metrics && (
              <p className="mt-1 text-[11px] text-muted-foreground">
                {metrics.verified_canonical_properties} verified •{" "}
                {metrics.unverified_canonical_properties} unverified •{" "}
                {metrics.independently_corroborated_properties} corroborated
              </p>
            )}
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-xs text-muted-foreground">
              Inferred / Unverified Values
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className="text-2xl font-bold font-mono text-amber-600">
              {metrics
                ? metrics.unverified_canonical_properties.toLocaleString()
                : (summary?.inferred_or_unverified_count ?? 0).toLocaleString()}
            </div>
            {metrics ? (
              <p className="mt-1 text-[11px] text-muted-foreground">
                {metrics.total_evidence_records.toLocaleString()} total evidence •{" "}
                {metrics.duplicate_evidence_records.toLocaleString()} duplicates
              </p>
            ) : (
              summary?.verified_count !== undefined && (
                <div className="mt-1 text-xs text-muted-foreground">
                  {summary.verified_count.toLocaleString()} verified
                </div>
              )
            )}
          </CardContent>
        </Card>
        {metrics && (
          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-xs text-muted-foreground">
                Conflicts & Missing Required
              </CardTitle>
            </CardHeader>
            <CardContent>
              <div className="text-2xl font-bold font-mono text-destructive">
                {metrics.conflicting_property_groups.toLocaleString()}
              </div>
              <p className="mt-1 text-[11px] text-muted-foreground">
                {metrics.missing_required_properties} missing required •{" "}
                {metrics.rejected_properties} rejected
              </p>
            </CardContent>
          </Card>
        )}
      </div>

      {metrics && (
        <div className="rounded-md border bg-muted/30 px-3 py-2 text-xs text-muted-foreground">
          {metrics.counting_explanation}
        </div>
      )}

      <Card>
        <CardHeader className="space-y-3">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                size="sm"
                variant={activeView === "properties" ? "default" : "outline"}
                onClick={() => setUserViewChoice("properties")}
              >
                <Layers className="h-4 w-4" />
                Engineering Properties View ({totalPropertiesMatching.toLocaleString()})
              </Button>
              <Button
                type="button"
                size="sm"
                variant={activeView === "evidence" ? "default" : "outline"}
                onClick={() => setUserViewChoice("evidence")}
              >
                <FileSearch className="h-4 w-4" />
                Evidence Records View ({totalMatching.toLocaleString()})
              </Button>
            </div>
            <div className="flex flex-wrap gap-2">
              <Input
                placeholder="Search member, field, value..."
                className="w-52"
                value={search}
                onChange={(e) => handleSearchChange(e.target.value)}
              />
              <Input
                placeholder="Member (e.g. C1)"
                className="w-32"
                value={memberFilter}
                onChange={(e) => {
                  setMemberFilter(e.target.value);
                  setPage(1);
                  setPropPage(1);
                }}
              />
              <Input
                placeholder="Property (e.g. width)"
                className="w-36"
                value={fieldFilter}
                onChange={(e) => {
                  setFieldFilter(e.target.value);
                  setPage(1);
                  setPropPage(1);
                }}
              />
              <Select
                aria-label="Filter document"
                className="w-40"
                value={docFilter}
                onChange={(e) => {
                  setDocFilter(e.target.value);
                  setPage(1);
                  setPropPage(1);
                }}
              >
                <option value="all">All documents</option>
                {docsList.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.filename}
                  </option>
                ))}
              </Select>
              <Select
                aria-label="Filter extraction method"
                className="w-44"
                value={methodFilter}
                onChange={(e) => {
                  setMethodFilter(e.target.value);
                  setPage(1);
                  setPropPage(1);
                }}
              >
                <option value="all">All methods</option>
                <option value="gemini_structured_extraction">Gemini AI</option>
                <option value="deterministic_table_extraction">Table Parser</option>
                <option value="deterministic_parser">Spreadsheet/CAD Parser</option>
                <option value="ezdxf_entity_extraction">DXF Entities</option>
                <option value="deterministic_regex_extraction">Regex Parser</option>
                <option value="merged_extraction">Merged</option>
                <option value="user_provided">User Provided</option>
              </Select>
              <Select
                aria-label="Filter records"
                className="w-44"
                value={filterMethod}
                onChange={(e) => handleFilterChange(e.target.value)}
              >
                <option value="all">All records</option>
                <option value="unverified">Unverified only</option>
                <option value="verified">Verified only</option>
                <option value="conflicting">Conflicting only</option>
                <option value="needs_clarification">Needs clarification</option>
                <option value="rejected">Rejected only</option>
                {activeView === "evidence" && (
                  <>
                    <option value="facts">Direct facts only</option>
                    <option value="inferred">Inferred only</option>
                  </>
                )}
              </Select>
              {activeView === "properties" && (
                <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border px-2.5 text-xs">
                  <input
                    type="checkbox"
                    checked={corroboratedOnly}
                    onChange={(e) => {
                      setCorroboratedOnly(e.target.checked);
                      setPropPage(1);
                    }}
                    className="h-3.5 w-3.5 accent-primary"
                  />
                  <span>Corroborated</span>
                </label>
              )}
            </div>
          </div>

          {activeView === "properties" ? (
            <div>
              <CardTitle>
                Consolidated Engineering Properties ({totalPropertiesMatching.toLocaleString()})
              </CardTitle>
              <CardDescription>
                Review consolidated member properties with multi-source corroboration, reviewer
                audit metadata, and expandable source observations.
              </CardDescription>
            </div>
          ) : (
            <div>
              <CardTitle>
                Extracted Engineering Records ({totalMatching.toLocaleString()})
              </CardTitle>
              <CardDescription>
                Server-side paginated provenance review. Select rows across pages or select all matching records.
              </CardDescription>
            </div>
          )}
        </CardHeader>

        <CardContent className="space-y-4">
          {activeView === "properties" ? (
            <>
              {propertyItems.length > 0 && (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border bg-muted/30 px-3 py-2 text-xs">
                  <div className="flex flex-wrap items-center gap-3">
                    <label className="inline-flex cursor-pointer items-center gap-2 font-medium">
                      <input
                        type="checkbox"
                        aria-label="Select all visible properties"
                        checked={allPropsVisibleSelected}
                        onChange={toggleAllPropsVisible}
                        className="h-4 w-4 rounded border-input accent-primary"
                      />
                      <span>
                        {propSelectionScope === "all_matching"
                          ? `All ${totalPropertiesMatching.toLocaleString()} matching properties selected`
                          : selectedPropKeys.size > 0
                            ? `${selectedPropKeys.size.toLocaleString()} properties selected`
                            : `Select page (${propertyItems.length})`}
                      </span>
                    </label>
                    {totalPropertiesMatching > propertyItems.length &&
                      propSelectionScope !== "all_matching" && (
                        <Button
                          type="button"
                          size="sm"
                          variant="secondary"
                          className="h-7 px-2.5 text-xs"
                          onClick={() => setPropSelectionScope("all_matching")}
                        >
                          Select all {totalPropertiesMatching.toLocaleString()} matching properties
                        </Button>
                      )}
                    {effectivePropSelectedCount > 0 && (
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        className="h-7 px-2 text-xs"
                        onClick={() => {
                          setSelectedPropKeys(new Set());
                          setPropSelectionScope("selected_keys");
                        }}
                      >
                        Clear
                      </Button>
                    )}
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={effectivePropSelectedCount === 0 || bulkPropertyReviewMutation.isPending}
                      onClick={() => bulkPropertyReviewMutation.mutate({ action: "verify" })}
                    >
                      <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
                      Verify Selected ({effectivePropSelectedCount})
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={effectivePropSelectedCount === 0 || bulkPropertyReviewMutation.isPending}
                      onClick={() =>
                        bulkPropertyReviewMutation.mutate({ action: "needs_clarification" })
                      }
                    >
                      <HelpCircle className="h-3.5 w-3.5 text-amber-600" />
                      Needs Clarification
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={effectivePropSelectedCount === 0 || bulkPropertyReviewMutation.isPending}
                      onClick={() => bulkPropertyReviewMutation.mutate({ action: "flag_conflict" })}
                    >
                      <AlertTriangle className="h-3.5 w-3.5 text-destructive" />
                      Flag Conflict
                    </Button>
                  </div>
                </div>
              )}

              {editingProperty && (
                <div className="space-y-3 rounded-md border border-primary/40 bg-primary/5 p-3 text-xs">
                  <div className="flex items-center justify-between">
                    <div className="font-semibold">
                      Correct Engineering Value: {editingProperty.member_id} –{" "}
                      {editingProperty.display_label}
                    </div>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-6 px-2"
                      onClick={() => setEditingProperty(null)}
                    >
                      <X className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                  <div className="grid gap-3 sm:grid-cols-4">
                    <div className="space-y-1">
                      <label htmlFor="corr-value" className="text-xs font-medium">
                        Corrected Value
                      </label>
                      <Input
                        id="corr-value"
                        value={correctedValue}
                        onChange={(e) => setCorrectedValue(e.target.value)}
                        placeholder="e.g. 450"
                      />
                    </div>
                    <div className="space-y-1">
                      <label htmlFor="corr-unit" className="text-xs font-medium">
                        Unit
                      </label>
                      <Input
                        id="corr-unit"
                        value={correctedUnit}
                        onChange={(e) => setCorrectedUnit(e.target.value)}
                        placeholder="mm"
                      />
                    </div>
                    <div className="space-y-1">
                      <label htmlFor="corr-reason" className="text-xs font-medium">
                        Mandatory Reason
                      </label>
                      <Input
                        id="corr-reason"
                        value={correctionReason}
                        onChange={(e) => setCorrectionReason(e.target.value)}
                        placeholder="Verified from Rev B detail"
                      />
                    </div>
                    <div className="space-y-1">
                      <label htmlFor="corr-prov" className="text-xs font-medium">
                        Mandatory Provenance
                      </label>
                      <Input
                        id="corr-prov"
                        value={correctionProvenance}
                        onChange={(e) => setCorrectionProvenance(e.target.value)}
                        placeholder="S-102 Rev B Note 3"
                      />
                    </div>
                  </div>
                  <div className="flex justify-end gap-2">
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => setEditingProperty(null)}
                    >
                      Cancel
                    </Button>
                    <Button
                      size="sm"
                      disabled={
                        propertyReviewMutation.isPending ||
                        !correctedValue.trim() ||
                        !correctionReason.trim() ||
                        !correctionProvenance.trim()
                      }
                      onClick={() =>
                        propertyReviewMutation.mutate({
                          property_key: editingProperty.property_key,
                          action: "correct_value",
                          corrected_value: correctedValue.trim(),
                          corrected_unit: correctedUnit.trim() || undefined,
                          reason: correctionReason.trim(),
                          provenance: correctionProvenance.trim(),
                        })
                      }
                    >
                      Save Engineer Correction
                    </Button>
                  </div>
                </div>
              )}

              {clarifyTarget && (
                <div className="flex flex-wrap items-end gap-2 rounded-md border border-amber-300 bg-amber-50/50 p-3 text-xs dark:border-amber-900 dark:bg-amber-950/30">
                  <div className="flex-1 space-y-1">
                    <label htmlFor="clarify-reason" className="text-xs font-medium">
                      Clarification note for {clarifyTarget.member_id}.{clarifyTarget.canonical_field}
                    </label>
                    <Input
                      id="clarify-reason"
                      value={clarifyReason}
                      onChange={(e) => setClarifyReason(e.target.value)}
                      placeholder="Specify missing drawing reference or question for designer"
                    />
                  </div>
                  <Button size="sm" variant="outline" onClick={() => setClarifyTarget(null)}>
                    Cancel
                  </Button>
                  <Button
                    size="sm"
                    disabled={propertyReviewMutation.isPending}
                    onClick={() =>
                      propertyReviewMutation.mutate({
                        property_key: clarifyTarget.property_key,
                        action: "needs_clarification",
                        reason: clarifyReason.trim() || "Needs engineering clarification",
                        notes: clarifyReason.trim() || "Needs engineering clarification",
                      })
                    }
                  >
                    Mark Needs Clarification
                  </Button>
                </div>
              )}

              {propsFetching && !propsLoading && (
                <div className="text-xs text-muted-foreground">Refreshing consolidated properties...</div>
              )}

              {propsLoading ? (
                <LoadingPanel label="Consolidating engineering properties..." />
              ) : groupedPropertiesByMember.length === 0 ? (
                <p className="py-8 text-center text-xs text-muted-foreground">
                  No consolidated properties match the current filter.
                </p>
              ) : (
                <div className="space-y-4">
                  {groupedPropertiesByMember.map((grp) => {
                    const longQty = grp.items.find(
                      (i) => i.canonical_field === "longitudinal_bar_quantity"
                    )?.consolidated_value;
                    const longDia = grp.items.find(
                      (i) => i.canonical_field === "longitudinal_bar_diameter"
                    )?.consolidated_value;
                    const tieDia = grp.items.find(
                      (i) => i.canonical_field === "tie_diameter"
                    )?.consolidated_value;
                    const tieSp = grp.items.find(
                      (i) => i.canonical_field === "tie_spacing"
                    )?.consolidated_value;

                    return (
                      <div key={grp.canonical_member_key} className="rounded-md border">
                        <div className="flex flex-wrap items-center justify-between gap-2 border-b bg-muted/40 px-3 py-2 text-xs">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-mono font-bold text-sm">
                              {grp.member_id} – {grp.member_type_label}
                            </span>
                            {grp.level && (
                              <Badge variant="outline" className="text-[10px]">
                                Level: {grp.level}
                              </Badge>
                            )}
                            {longQty && longDia && (
                              <Badge variant="secondary" className="font-mono text-[10px]">
                                Longitudinal: {longQty} × {longDia} mm
                              </Badge>
                            )}
                            {tieDia && tieSp && (
                              <Badge variant="secondary" className="font-mono text-[10px]">
                                Ties: {tieDia} mm @ {tieSp} mm
                              </Badge>
                            )}
                          </div>
                          <span className="text-[11px] text-muted-foreground">
                            {grp.items.length} canonical propert{grp.items.length === 1 ? "y" : "ies"}
                          </span>
                        </div>

                        <div className="divide-y">
                          {grp.items.map((prop) => {
                            const isExpanded = expandedPropKeys.has(prop.property_key);
                            const isPropChecked =
                              propSelectionScope === "all_matching" ||
                              selectedPropKeys.has(prop.property_key);
                            return (
                              <div key={prop.property_key} className="p-3 text-xs">
                                <div className="flex flex-wrap items-center justify-between gap-2">
                                  <div className="flex flex-wrap items-center gap-2.5">
                                    <input
                                      type="checkbox"
                                      aria-label={`Select property ${prop.member_id}.${prop.canonical_field}`}
                                      checked={isPropChecked}
                                      onChange={() => togglePropKey(prop.property_key)}
                                      className="h-4 w-4 rounded border-input accent-primary"
                                    />
                                    <button
                                      type="button"
                                      onClick={() => toggleExpandProp(prop.property_key)}
                                      className="inline-flex items-center gap-1 font-medium hover:text-primary"
                                    >
                                      {isExpanded ? (
                                        <ChevronDown className="h-3.5 w-3.5" />
                                      ) : (
                                        <ChevronRight className="h-3.5 w-3.5" />
                                      )}
                                      <span>{prop.display_label}</span>
                                      <span className="font-mono text-[11px] text-muted-foreground">
                                        ({prop.canonical_field})
                                      </span>
                                    </button>
                                    <span className="rounded bg-muted px-2 py-0.5 font-mono font-semibold">
                                      {prop.consolidated_value ?? "—"}{" "}
                                      {prop.consolidated_unit ?? ""}
                                    </span>
                                    <StatusBadge status={prop.review_status} />
                                    {prop.corroborated && (
                                      <Badge variant="success" className="text-[10px]">
                                        {prop.independent_source_count} sources corroborated
                                      </Badge>
                                    )}
                                    {prop.has_conflict && (
                                      <Badge variant="danger" className="text-[10px]">
                                        Disagreement: {prop.distinct_values.join(" vs ")}
                                      </Badge>
                                    )}
                                    <span className="text-[11px] text-muted-foreground">
                                      {prop.evidence_count} obs
                                      {prop.duplicate_count > 0
                                        ? ` (${prop.duplicate_count} dup)`
                                        : ""}
                                    </span>
                                  </div>

                                  <div className="flex flex-wrap items-center gap-1">
                                    {!prop.has_conflict && (
                                      <Button
                                        size="sm"
                                        variant="outline"
                                        className="h-7 px-2 text-[11px]"
                                        onClick={() =>
                                          propertyReviewMutation.mutate({
                                            property_key: prop.property_key,
                                            action: "verify",
                                          })
                                        }
                                        title="Accept & verify consolidated property"
                                      >
                                        <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
                                        Accept
                                      </Button>
                                    )}
                                    <Button
                                      size="sm"
                                      variant="outline"
                                      className="h-7 px-2 text-[11px]"
                                      onClick={() => {
                                        setEditingProperty(prop);
                                        setCorrectedValue(prop.consolidated_value ?? "");
                                        setCorrectedUnit(prop.consolidated_unit ?? "");
                                        setCorrectionReason(prop.correction_reason ?? "");
                                        setCorrectionProvenance(prop.correction_provenance ?? "");
                                      }}
                                      title="Enter corrected value with mandatory reason & provenance"
                                    >
                                      <Edit3 className="h-3.5 w-3.5" />
                                      Correct
                                    </Button>
                                    <Button
                                      size="sm"
                                      variant="outline"
                                      className="h-7 px-2 text-[11px]"
                                      onClick={() => {
                                        setClarifyTarget(prop);
                                        setClarifyReason(prop.review_notes ?? "");
                                      }}
                                      title="Mark needs clarification"
                                    >
                                      <HelpCircle className="h-3.5 w-3.5 text-amber-600" />
                                    </Button>
                                    <Button
                                      size="sm"
                                      variant="outline"
                                      className="h-7 px-2 text-[11px]"
                                      onClick={() =>
                                        propertyReviewMutation.mutate({
                                          property_key: prop.property_key,
                                          action: "flag_conflict",
                                          reason: "Flagged by engineer in consolidated review",
                                        })
                                      }
                                      title="Flag conflict"
                                    >
                                      <AlertTriangle className="h-3.5 w-3.5 text-destructive" />
                                    </Button>
                                    <Button
                                      size="sm"
                                      variant="outline"
                                      className="h-7 px-2 text-[11px]"
                                      onClick={() =>
                                        propertyReviewMutation.mutate({
                                          property_key: prop.property_key,
                                          action: "reject",
                                          reason: "Rejected by engineer",
                                        })
                                      }
                                      title="Reject property"
                                    >
                                      <XCircle className="h-3.5 w-3.5 text-muted-foreground" />
                                    </Button>
                                    <Button
                                      size="sm"
                                      variant="ghost"
                                      className="h-7 px-2 text-[11px]"
                                      onClick={() => toggleExpandProp(prop.property_key)}
                                    >
                                      Evidence ({prop.evidence_count})
                                    </Button>
                                  </div>
                                </div>

                                {(prop.reviewed_by || prop.correction_reason) && (
                                  <div className="mt-1.5 pl-6 text-[11px] text-muted-foreground">
                                    {prop.reviewed_by && (
                                      <span>
                                        Reviewed by <strong>{prop.reviewed_by}</strong>
                                        {prop.reviewed_at
                                          ? ` at ${new Date(prop.reviewed_at).toLocaleString()}`
                                          : ""}
                                      </span>
                                    )}
                                    {prop.correction_reason && (
                                      <span>
                                        {" "}
                                        • Correction reason: {prop.correction_reason} (Source:{" "}
                                        {prop.correction_provenance})
                                      </span>
                                    )}
                                  </div>
                                )}

                                {isExpanded && (
                                  <div className="mt-2.5 ml-6 overflow-x-auto rounded border bg-background">
                                    <Table>
                                      <TableHeader>
                                        <TableRow>
                                          <TableHead>Source / Location</TableHead>
                                          <TableHead>Orig. Field</TableHead>
                                          <TableHead>Raw / Extracted</TableHead>
                                          <TableHead>Method</TableHead>
                                          <TableHead>Role</TableHead>
                                          <TableHead>Status</TableHead>
                                          <TableHead className="text-right">Source View</TableHead>
                                        </TableRow>
                                      </TableHeader>
                                      <TableBody>
                                        {prop.evidence_records.map((ev) => {
                                          const roleMeta =
                                            EVIDENCE_ROLE_LABELS[ev.evidence_role] ??
                                            EVIDENCE_ROLE_LABELS.primary;
                                          return (
                                            <TableRow key={ev.record_id}>
                                              <TableCell className="text-[11px]">
                                                <div className="font-medium">
                                                  {ev.document_filename ??
                                                    ev.source_reference ??
                                                    "Manual / Extracted"}
                                                </div>
                                                <div className="font-mono text-[10px] text-muted-foreground">
                                                  {ev.source_reference}
                                                  {ev.revision ? ` [Rev ${ev.revision}]` : ""}
                                                </div>
                                              </TableCell>
                                              <TableCell className="font-mono text-[11px]">
                                                {ev.original_field_name}
                                              </TableCell>
                                              <TableCell className="font-mono text-[11px]">
                                                <div>
                                                  {ev.extracted_value} {ev.unit ?? ""}
                                                </div>
                                                {ev.original_text && (
                                                  <div className="max-w-xs truncate text-[10px] text-muted-foreground">
                                                    &ldquo;{ev.original_text}&rdquo;
                                                  </div>
                                                )}
                                              </TableCell>
                                              <TableCell className="text-[11px]">
                                                <StatusBadge status={ev.extraction_method} />
                                                {ev.confidence !== null &&
                                                  ev.confidence !== undefined && (
                                                    <div className="font-mono text-[10px] text-muted-foreground">
                                                      {Math.round(ev.confidence * 100)}%
                                                    </div>
                                                  )}
                                              </TableCell>
                                              <TableCell>
                                                <span
                                                  className={`inline-flex rounded border px-1.5 py-0.5 text-[10px] font-medium ${roleMeta.className}`}
                                                >
                                                  {roleMeta.label}
                                                </span>
                                              </TableCell>
                                              <TableCell>
                                                <StatusBadge status={ev.verification_status} />
                                              </TableCell>
                                              <TableCell className="text-right">
                                                <div className="flex justify-end gap-1">
                                                  {prop.has_conflict && (
                                                    <Button
                                                      size="sm"
                                                      variant="outline"
                                                      className="h-7 px-2 text-[10px]"
                                                      onClick={() =>
                                                        propertyReviewMutation.mutate({
                                                          property_key: prop.property_key,
                                                          action: "verify",
                                                          selected_value:
                                                            ev.extracted_value ?? undefined,
                                                          selected_unit: ev.unit ?? undefined,
                                                          selected_evidence_ids: [ev.record_id],
                                                          reason: `Accepted observation from ${ev.source_reference ?? "source"}`,
                                                        })
                                                      }
                                                    >
                                                      Accept This
                                                    </Button>
                                                  )}
                                                  <Button
                                                    size="sm"
                                                    variant="outline"
                                                    className="h-7 px-2 text-[10px]"
                                                    onClick={() =>
                                                      handleOpenSourcePreview(ev.record_id)
                                                    }
                                                  >
                                                    <Eye className="h-3 w-3" />
                                                    Inspect
                                                  </Button>
                                                </div>
                                              </TableCell>
                                            </TableRow>
                                          );
                                        })}
                                      </TableBody>
                                    </Table>
                                  </div>
                                )}
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}

              <PaginationBar
                pagination={propertyPagination}
                pageSize={propPageSize}
                onPageChange={setPropPage}
                onPageSizeChange={(n) => {
                  setPropPageSize(n);
                  setPropPage(1);
                }}
                itemLabel="canonical properties"
              />
            </>
          ) : (
            <>
              {records.length > 0 && (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border bg-muted/30 px-3 py-2 text-xs">
                  <div className="flex flex-wrap items-center gap-3">
                    <label className="inline-flex cursor-pointer items-center gap-2 font-medium">
                      <input
                        ref={selectAllRef}
                        type="checkbox"
                        aria-label="Select all visible records"
                        checked={allVisibleSelected}
                        disabled={isPlaceholderData}
                        onChange={toggleAllVisible}
                        className="h-4 w-4 rounded border-input accent-primary"
                      />
                      <span>
                        {selectionScope === "all_matching"
                          ? `All ${totalMatching.toLocaleString()} matching records selected`
                          : selectedIds.size > 0
                            ? `${selectedIds.size.toLocaleString()} selected across pages (${visibleSelectedCount}/${records.length} on page)`
                            : `Select page (${records.length})`}
                      </span>
                    </label>
                    {totalMatching > records.length && selectionScope !== "all_matching" && (
                      <Button
                        type="button"
                        size="sm"
                        variant="secondary"
                        className="h-7 px-2.5 text-xs"
                        onClick={() => setSelectionScope("all_matching")}
                      >
                        Select all {totalMatching.toLocaleString()} matching records
                      </Button>
                    )}
                    {effectiveSelectedCount > 0 && (
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        className="h-7 px-2 text-xs"
                        onClick={clearSelection}
                      >
                        Clear Selection
                      </Button>
                    )}
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={effectiveSelectedCount === 0 || bulkMutation.isPending}
                      onClick={() => openBulkConfirm("verified")}
                    >
                      <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
                      Verify Selected ({effectiveSelectedCount.toLocaleString()})
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={effectiveSelectedCount === 0 || bulkMutation.isPending}
                      onClick={() => openBulkConfirm("conflicting")}
                    >
                      <AlertTriangle className="h-3.5 w-3.5 text-amber-600" />
                      Flag Conflict Selected ({effectiveSelectedCount.toLocaleString()})
                    </Button>
                  </div>
                </div>
              )}

              {pendingBulkConfirm && (
                <div
                  role="dialog"
                  aria-label="Confirm bulk extraction update"
                  className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-amber-300 bg-amber-50/80 p-3 text-xs dark:border-amber-800 dark:bg-amber-950/40"
                >
                  <div className="flex items-start gap-2">
                    <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
                    <div>
                      <div className="font-semibold text-foreground">Confirm Bulk Status Update</div>
                      <p className="text-muted-foreground">
                        Update <strong>{pendingBulkConfirm.count.toLocaleString()}</strong> record(s) (
                        {pendingBulkConfirm.scope === "all_matching"
                          ? "all matching records for active filter"
                          : "explicitly selected records only"}
                        ) to verification status <strong>{pendingBulkConfirm.targetStatus}</strong>?
                      </p>
                      {records.length > 0 &&
                        selectionScope === "selected_ids" &&
                        visibleSelectedCount > 0 &&
                        records
                          .filter((r) => selectedIds.has(r.id))
                          .every((r) => r.verification_status === pendingBulkConfirm.targetStatus) && (
                          <p className="mt-1 text-amber-700 dark:text-amber-300">
                            Note: All selected visible records already have status{" "}
                            <strong>{pendingBulkConfirm.targetStatus}</strong>. Switch filter to{" "}
                            &ldquo;Unverified only&rdquo; or go to the next page to review remaining records.
                          </p>
                        )}
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      disabled={bulkMutation.isPending}
                      onClick={() => setPendingBulkConfirm(null)}
                    >
                      Cancel
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      disabled={bulkMutation.isPending}
                      onClick={() =>
                        bulkMutation.mutate({
                          status: pendingBulkConfirm.targetStatus,
                          scope: pendingBulkConfirm.scope,
                        })
                      }
                    >
                      {bulkMutation.isPending ? "Updating..." : "Confirm Bulk Update"}
                    </Button>
                  </div>
                </div>
              )}

              {isFetching && !isLoading && (
                <div className="text-xs text-muted-foreground">Refreshing page data...</div>
              )}

              {isError && (
                <div className="rounded-md border border-destructive/40 bg-destructive/10 p-3 text-xs text-destructive">
                  Failed to load extraction records:{" "}
                  {error instanceof Error ? error.message : "Unknown error"}
                </div>
              )}

              {isLoading ? (
                <LoadingPanel label="Loading extracted records..." />
              ) : records.length === 0 ? (
                <p className="py-8 text-center text-xs text-muted-foreground">
                  No extraction records match the current filter. Run AI Processing or upload documents first.
                </p>
              ) : (
                <Table containerClassName="max-h-[58vh] overflow-auto rounded-md border">
                  <TableHeader className="sticky top-0 z-10 bg-card shadow-[inset_0_-1px_0_hsl(var(--border))]">
                    <TableRow>
                      <TableHead className="w-10">
                        <input
                          type="checkbox"
                          aria-label="Toggle all visible rows"
                          checked={allVisibleSelected}
                          disabled={isPlaceholderData}
                          onChange={toggleAllVisible}
                          className="h-4 w-4 rounded border-input accent-primary"
                        />
                      </TableHead>
                      <TableHead>Member</TableHead>
                      <TableHead>Field</TableHead>
                      <TableHead>Value</TableHead>
                      <TableHead>Provenance</TableHead>
                      <TableHead>Method</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead className="text-right">Review Action</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {records.map((rec) => {
                      const isChecked =
                        selectionScope === "all_matching" || selectedIds.has(rec.id);
                      return (
                        <TableRow key={rec.id} className={isChecked ? "bg-primary/5" : undefined}>
                          <TableCell>
                            <input
                              type="checkbox"
                              aria-label={`Select ${rec.member_id ?? "PROJECT"} ${rec.field_name}`}
                              checked={isChecked}
                              disabled={isPlaceholderData}
                              onChange={() => toggleRow(rec.id)}
                              className="h-4 w-4 rounded border-input accent-primary"
                            />
                          </TableCell>
                          <TableCell className="font-mono text-xs font-semibold">
                            {rec.member_id ?? "PROJECT"}
                            <div className="font-sans text-[11px] font-normal text-muted-foreground">
                              {rec.member_type ?? "general"}
                            </div>
                          </TableCell>
                          <TableCell className="font-mono text-xs">{rec.field_name}</TableCell>
                          <TableCell className="font-mono text-xs">
                            {rec.field_value !== null ? (
                              <div>
                                <span>
                                  {rec.field_value} {rec.unit ?? ""}
                                </span>
                                {rec.normalized_value &&
                                  (rec.normalized_value !== rec.field_value ||
                                    (rec.normalized_unit && rec.normalized_unit !== rec.unit)) && (
                                    <div className="text-[10px] text-muted-foreground">
                                      norm: {rec.normalized_value} {rec.normalized_unit ?? ""}
                                    </div>
                                  )}
                              </div>
                            ) : (
                              <Badge variant="danger">NULL (Missing)</Badge>
                            )}
                          </TableCell>
                          <TableCell className="max-w-xs text-xs">
                            <div className="truncate font-medium">
                              {rec.source_reference ?? "Unspecified source"}
                              {rec.revision ? ` (Rev ${rec.revision})` : ""}
                            </div>
                            {rec.original_text && (
                              <div className="truncate text-[11px] text-muted-foreground">
                                &ldquo;{rec.original_text}&rdquo;
                              </div>
                            )}
                            {rec.reviewed_by && (
                              <div className="truncate text-[10px] text-muted-foreground">
                                Reviewed: {rec.reviewed_by}
                              </div>
                            )}
                          </TableCell>
                          <TableCell>
                            <div className="flex flex-col gap-1">
                              <StatusBadge
                                status={rec.is_inferred ? "inferred" : rec.extraction_method}
                              />
                              {rec.confidence !== null && (
                                <span className="font-mono text-[11px] text-muted-foreground">
                                  Conf: {Math.round(rec.confidence * 100)}%
                                </span>
                              )}
                            </div>
                          </TableCell>
                          <TableCell>
                            <StatusBadge status={rec.verification_status} />
                          </TableCell>
                          <TableCell className="text-right">
                            <div className="flex justify-end gap-1">
                              <Button
                                size="sm"
                                variant="outline"
                                onClick={() => handleOpenSourcePreview(rec.id)}
                                title="Inspect source document"
                              >
                                <Eye className="h-3.5 w-3.5" />
                              </Button>
                              <Button
                                size="sm"
                                variant="outline"
                                onClick={() =>
                                  verifyMutation.mutate({ id: rec.id, status: "verified" })
                                }
                                title="Verify extracted value"
                              >
                                <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
                              </Button>
                              <Button
                                size="sm"
                                variant="outline"
                                onClick={() =>
                                  verifyMutation.mutate({ id: rec.id, status: "conflicting" })
                                }
                                title="Flag conflict"
                              >
                                <AlertTriangle className="h-3.5 w-3.5 text-amber-600" />
                              </Button>
                            </div>
                          </TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              )}

              <PaginationBar
                pagination={pagination}
                pageSize={pageSize}
                onPageChange={setPage}
                onPageSizeChange={handlePageSizeChange}
                itemLabel="extraction records"
              />
            </>
          )}
        </CardContent>
      </Card>

      {(sourcePreviewLoading || sourcePreview) && (
        <div
          role="dialog"
          aria-label="Source Document Evidence Preview"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
        >
          <Card className="flex max-h-[88vh] w-full max-w-4xl flex-col overflow-hidden">
            <CardHeader className="flex flex-row items-center justify-between border-b py-3">
              <div>
                <CardTitle className="text-sm">
                  Source Evidence Preview: {sourcePreview?.filename ?? "Loading..."}
                </CardTitle>
                <CardDescription className="font-mono text-[11px]">
                  {sourcePreview?.source_reference ?? "Provenance"}
                </CardDescription>
              </div>
              <div className="flex items-center gap-2">
                {sourcePreview?.document_id && sourcePreview.filename && (
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() =>
                      documentService.download(
                        sourcePreview.document_id!,
                        sourcePreview.filename!
                      )
                    }
                  >
                    <FileDown className="h-3.5 w-3.5" />
                    Download Source
                  </Button>
                )}
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => setSourcePreview(null)}
                  aria-label="Close preview"
                >
                  <X className="h-4 w-4" />
                </Button>
              </div>
            </CardHeader>
            <CardContent className="flex-1 space-y-3 overflow-auto p-4 text-xs">
              {sourcePreviewLoading ? (
                <LoadingPanel label="Loading original source page/sheet/geometry..." />
              ) : sourcePreview?.preview_kind === "pdf_page" ? (
                <div className="space-y-3">
                  {sourcePreview.page_image_base64 && (
                    <img
                      src={`data:image/png;base64,${sourcePreview.page_image_base64}`}
                      alt={`PDF Page ${sourcePreview.page_number ?? 1}`}
                      className="mx-auto max-h-[52vh] rounded border object-contain"
                    />
                  )}
                  {sourcePreview.text_excerpt && (
                    <pre className="max-h-40 overflow-auto whitespace-pre-wrap rounded border bg-muted/40 p-2 font-mono text-[11px]">
                      {sourcePreview.text_excerpt}
                    </pre>
                  )}
                </div>
              ) : sourcePreview?.preview_kind === "spreadsheet_rows" ? (
                <div className="space-y-2">
                  <div className="text-[11px] text-muted-foreground">
                    Sheet: <strong>{sourcePreview.sheet_name ?? "Active"}</strong>
                    {sourcePreview.row_number ? ` • Highlighted Row ${sourcePreview.row_number}` : ""}
                  </div>
                  <div className="max-h-[55vh] overflow-auto rounded border">
                    <Table>
                      <TableBody>
                        {sourcePreview.table_rows.map((r, rIdx) => (
                          <TableRow
                            key={rIdx}
                            className={
                              rIdx === sourcePreview.highlighted_row_index
                                ? "bg-amber-100/80 font-semibold dark:bg-amber-950/50"
                                : rIdx === 0
                                  ? "bg-muted/50 font-semibold"
                                  : undefined
                            }
                          >
                            {r.map((cell, cIdx) => (
                              <TableCell key={cIdx} className="font-mono text-[11px]">
                                {cell}
                              </TableCell>
                            ))}
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </div>
                </div>
              ) : sourcePreview?.preview_kind === "dxf_geometry" && sourcePreview.dxf_preview ? (
                <DxfPreviewViewer
                  preview={sourcePreview.dxf_preview}
                  filename={sourcePreview.filename ?? "source.dxf"}
                />
              ) : (
                <pre className="whitespace-pre-wrap rounded border bg-muted/40 p-3 font-mono text-[11px]">
                  {sourcePreview?.text_excerpt || "No source preview content available."}
                </pre>
              )}
            </CardContent>
          </Card>
        </div>
      )}
    </div>
  );
}
