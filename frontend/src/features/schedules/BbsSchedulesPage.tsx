import React from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Table2, Download, ArrowUpDown } from "lucide-react";
import { cadService } from "@/services/projectService";
import { useWorkspaceStore } from "@/stores/workspaceStore";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { EmptyState, LoadingPanel, PageHeader } from "@/components/common/EmptyState";
import { PaginationBar } from "@/components/common/PaginationBar";
import { StatusBadge } from "@/components/common/StatusBadge";

export function BbsSchedulesPage() {
  const activeProjectId = useWorkspaceStore((s) => s.activeProjectId);
  const [search, setSearch] = React.useState("");
  const [debouncedSearch, setDebouncedSearch] = React.useState("");
  const [sortField, setSortField] = React.useState<"bar_mark" | "total_weight_kg">("bar_mark");
  const [sortAsc, setSortAsc] = React.useState(true);
  const [page, setPage] = React.useState(1);
  const [pageSize, setPageSize] = React.useState(25);

  React.useEffect(() => {
    const t = window.setTimeout(() => setDebouncedSearch(search), 250);
    return () => window.clearTimeout(t);
  }, [search]);

  React.useEffect(() => {
    setPage(1);
  }, [activeProjectId]);

  const { data: bbsPage, isLoading, isPlaceholderData } = useQuery({
    queryKey: ["bbs", activeProjectId, page, pageSize, debouncedSearch, sortField, sortAsc],
    queryFn: () =>
      cadService.listBbs(activeProjectId!, {
        page,
        page_size: pageSize,
        search: debouncedSearch || undefined,
        sort_by: sortField,
        sort_dir: sortAsc ? "asc" : "desc",
      }),
    placeholderData: keepPreviousData,
    enabled: Boolean(activeProjectId),
  });

  const bbsPagination = bbsPage?.pagination;
  React.useEffect(() => {
    if (
      !isPlaceholderData &&
      bbsPagination &&
      bbsPagination.total_pages > 0 &&
      page > bbsPagination.total_pages
    ) {
      setPage(bbsPagination.total_pages);
    }
  }, [isPlaceholderData, bbsPagination, page]);

  if (!activeProjectId) {
    return (
      <EmptyState
        icon={Table2}
        title="No active project selected"
        description="Select a project to view Bar Bending Schedules derived from validated structural inputs."
      />
    );
  }

  const rows = bbsPage?.items ?? [];
  const pagination = bbsPage?.pagination;
  const totalItems = pagination?.total_items ?? rows.length;
  const totalWeight = bbsPage?.summary?.total_weight_kg ?? rows.reduce((acc, r) => acc + r.total_weight_kg, 0);
  const totalLength = bbsPage?.summary?.total_length_m ?? rows.reduce((acc, r) => acc + r.total_length_m, 0);

  const exportCsv = () => {
    const header = [
      "Member",
      "Bar Mark",
      "Diameter (mm)",
      "Qty",
      "Cut Length (mm)",
      "Shape Code",
      "Total Length (m)",
      "Total Weight (kg)",
      "Status",
    ];
    const csvRows = [
      header.join(","),
      ...rows.map((r) =>
        [
          r.member_id,
          r.bar_mark,
          r.bar_diameter_mm,
          r.quantity,
          r.cut_length_mm,
          r.shape_code,
          r.total_length_m.toFixed(2),
          r.total_weight_kg.toFixed(2),
          r.approval_status,
        ].join(",")
      ),
    ];
    const blob = new Blob([csvRows.join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `bbs_schedule_${activeProjectId.slice(0, 8)}_page${page}.csv`;
    link.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Bar Bending Schedule (BBS)"
        description="Calculated deterministically from validated reinforcement dimensions and engineering rules. Never invented by AI."
        actions={
          <Button size="sm" variant="outline" onClick={exportCsv} disabled={rows.length === 0}>
            <Download className="h-4 w-4" />
            Export Page CSV
          </Button>
        }
      />

      <div className="grid gap-4 sm:grid-cols-3">
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-xs text-muted-foreground">Schedule Line Items</CardTitle>
          </CardHeader>
          <CardContent className="text-2xl font-bold font-mono">{totalItems.toLocaleString()}</CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-xs text-muted-foreground">Total Bar Length</CardTitle>
          </CardHeader>
          <CardContent className="text-2xl font-bold font-mono">
            {totalLength.toFixed(2)} m
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-xs text-muted-foreground">Total Steel Weight</CardTitle>
          </CardHeader>
          <CardContent className="text-2xl font-bold font-mono">
            {totalWeight.toFixed(2)} kg
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <CardTitle>Reinforcement Schedule</CardTitle>
            <CardDescription>
              Server-side search & sorting by bar mark, member ID, or shape code.
            </CardDescription>
          </div>
          <Input
            placeholder="Search bar mark, member, shape..."
            className="w-64"
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              setPage(1);
            }}
          />
        </CardHeader>
        <CardContent className="space-y-3">
          {isLoading ? (
            <LoadingPanel label="Loading Bar Bending Schedule..." />
          ) : rows.length === 0 ? (
            <p className="py-8 text-center text-xs text-muted-foreground">
              No BBS entries generated yet. Validate inputs and run CAD generation first.
            </p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Member</TableHead>
                  <TableHead>
                    <button
                      type="button"
                      className="inline-flex items-center gap-1"
                      onClick={() => {
                        setSortField("bar_mark");
                        setSortAsc((prev) => !prev);
                        setPage(1);
                      }}
                    >
                      Bar Mark <ArrowUpDown className="h-3 w-3" />
                    </button>
                  </TableHead>
                  <TableHead>Dia (mm)</TableHead>
                  <TableHead>Qty</TableHead>
                  <TableHead>Cut Length (mm)</TableHead>
                  <TableHead>Shape</TableHead>
                  <TableHead>Bending Dims</TableHead>
                  <TableHead>Total (m)</TableHead>
                  <TableHead>
                    <button
                      type="button"
                      className="inline-flex items-center gap-1"
                      onClick={() => {
                        setSortField("total_weight_kg");
                        setSortAsc((prev) => !prev);
                        setPage(1);
                      }}
                    >
                      Weight (kg) <ArrowUpDown className="h-3 w-3" />
                    </button>
                  </TableHead>
                  <TableHead>Status</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((row) => (
                  <TableRow key={row.id}>
                    <TableCell className="font-mono text-xs font-semibold">
                      {row.member_id}
                    </TableCell>
                    <TableCell className="font-mono text-xs">{row.bar_mark}</TableCell>
                    <TableCell className="font-mono text-xs">{row.bar_diameter_mm}</TableCell>
                    <TableCell className="font-mono text-xs">{row.quantity}</TableCell>
                    <TableCell className="font-mono text-xs">{row.cut_length_mm}</TableCell>
                    <TableCell className="font-mono text-xs">{row.shape_code}</TableCell>
                    <TableCell className="font-mono text-[11px] text-muted-foreground">
                      {Object.entries(row.bending_dimensions)
                        .map(([k, v]) => `${k}:${v}`)
                        .join(", ")}
                    </TableCell>
                    <TableCell className="font-mono text-xs">
                      {row.total_length_m.toFixed(2)}
                    </TableCell>
                    <TableCell className="font-mono text-xs font-semibold">
                      {row.total_weight_kg.toFixed(2)}
                    </TableCell>
                    <TableCell>
                      <StatusBadge status={row.approval_status} />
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
            itemLabel="BBS items"
          />
        </CardContent>
      </Card>
    </div>
  );
}
