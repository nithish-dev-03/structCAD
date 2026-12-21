import React from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { FileSearch, CheckCircle2, AlertTriangle, Cpu, ShieldAlert, FileDown } from "lucide-react";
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
import type { ExtractionFilterParams } from "@/types/api";

function buildFilterParams(search: string, filterMethod: string): ExtractionFilterParams {
  const params: ExtractionFilterParams = {};
  if (search.trim()) {
    params.search = search.trim();
  }
  if (filterMethod === "inferred") {
    params.is_inferred = true;
  } else if (filterMethod === "facts") {
    params.is_inferred = false;
  } else if (filterMethod !== "all") {
    params.verification_status = filterMethod;
  }
  return params;
}

export function DocumentAnalysisPage() {
  const activeProjectId = useWorkspaceStore((s) => s.activeProjectId);
  const queryClient = useQueryClient();
  const navigate = useNavigate();

  const [search, setSearch] = React.useState("");
  const [debouncedSearch, setDebouncedSearch] = React.useState("");
  const [filterMethod, setFilterMethod] = React.useState("all");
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

  const selectAllRef = React.useRef<HTMLInputElement | null>(null);

  React.useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedSearch(search);
    }, 250);
    return () => window.clearTimeout(timer);
  }, [search]);

  // Reset pagination & selections cleanly when project switches
  React.useEffect(() => {
    setPage(1);
    setSelectedIds(new Set());
    setSelectionScope("selected_ids");
    setPendingBulkConfirm(null);
  }, [activeProjectId]);

  const activeFilters = React.useMemo(
    () => buildFilterParams(debouncedSearch, filterMethod),
    [debouncedSearch, filterMethod]
  );

  const { data: docsPage } = useQuery({
    queryKey: ["documents", activeProjectId, "count"],
    queryFn: () => documentService.listByProject(activeProjectId!, { page: 1, page_size: 1 }),
    enabled: Boolean(activeProjectId),
  });

  const { data: jobs = [] } = useQuery({
    queryKey: ["jobs", activeProjectId],
    queryFn: () => workflowService.listProjectJobs(activeProjectId!),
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

  const records = extractionsPage?.items ?? [];
  const pagination = extractionsPage?.pagination;
  const totalMatching = pagination?.total_items ?? 0;
  const summary = extractionsPage?.summary;
  const totalDocumentsCount =
    docsPage?.summary?.total_all ?? docsPage?.pagination?.total_items ?? 0;

  // Clamp current page if bulk updates or filtering shrink total_pages below page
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

  const verifyMutation = useMutation({
    mutationFn: ({ id, status }: { id: string; status: string }) =>
      documentService.updateExtraction(id, { verification_status: status }),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["extractions", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["validation", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["cad-eligibility", activeProjectId] });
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
      await queryClient.invalidateQueries({ queryKey: ["extractions", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["validation", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["cad-eligibility", activeProjectId] });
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
      if (allVisibleSelected) {
        records.forEach((r) => next.delete(r.id));
      } else {
        records.forEach((r) => next.add(r.id));
      }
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
    if (selectionScope === "all_matching") {
      setSelectionScope("selected_ids");
    }
  };

  const handleFilterChange = (value: string) => {
    setFilterMethod(value);
    setPage(1);
    if (selectionScope === "all_matching") {
      setSelectionScope("selected_ids");
    }
  };

  const handlePageSizeChange = (nextSize: number) => {
    setPageSize(nextSize);
    setPage(1);
  };

  const openBulkConfirm = (targetStatus: "verified" | "conflicting") => {
    if (effectiveSelectedCount === 0 || bulkMutation.isPending) return;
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
        title="Select a project to inspect extracted data"
        description="Choose a project from the top bar to review document classifications, provenance, and extracted structural records."
      />
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Document Analysis & Provenance"
        description="Inspect extracted dimensions, reinforcement parameters, annotations, and source provenance. Missing fields remain null and are never silently filled."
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

      <div className="grid gap-4 sm:grid-cols-3">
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
            <CardTitle className="text-xs text-muted-foreground">Extracted Facts</CardTitle>
          </CardHeader>
          <CardContent className="text-2xl font-bold font-mono">
            {(summary?.direct_facts_count ?? totalMatching).toLocaleString()}
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-xs text-muted-foreground">
              Inferred / Unverified Values
            </CardTitle>
          </CardHeader>
          <CardContent className="text-2xl font-bold font-mono text-amber-600">
            {(summary?.inferred_or_unverified_count ?? 0).toLocaleString()}
            {summary?.verified_count !== undefined && (
              <div className="mt-1 font-sans text-xs font-normal text-muted-foreground">
                {summary.verified_count.toLocaleString()} verified
              </div>
            )}
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <CardTitle>
              Extracted Engineering Records ({totalMatching.toLocaleString()})
            </CardTitle>
            <CardDescription>
              Server-side paginated provenance review. Select rows across pages or select all matching records.
            </CardDescription>
          </div>
          <div className="flex flex-wrap gap-2">
            <Input
              placeholder="Search member, field, value..."
              className="w-56"
              value={search}
              onChange={(e) => handleSearchChange(e.target.value)}
            />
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
              <option value="rejected">Rejected only</option>
              <option value="facts">Direct facts only</option>
              <option value="inferred">Inferred only</option>
            </Select>
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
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
                  <div className="font-semibold text-foreground">
                    Confirm Bulk Status Update
                  </div>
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
                        <div className="font-sans font-normal text-[11px] text-muted-foreground">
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
                      </TableCell>
                      <TableCell>
                        <div className="flex flex-col gap-1">
                          <StatusBadge status={rec.is_inferred ? "inferred" : rec.extraction_method} />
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
        </CardContent>
      </Card>
    </div>
  );
}
