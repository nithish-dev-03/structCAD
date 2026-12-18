import React from "react";
import { useQuery } from "@tanstack/react-query";
import { Table2, Download, ArrowUpDown } from "lucide-react";
import { cadService } from "@/services/projectService";
import { useWorkspaceStore } from "@/stores/workspaceStore";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { EmptyState, LoadingPanel, PageHeader } from "@/components/common/EmptyState";
import { StatusBadge } from "@/components/common/StatusBadge";

export function BbsSchedulesPage() {
  const activeProjectId = useWorkspaceStore((s) => s.activeProjectId);
  const [search, setSearch] = React.useState("");
  const [sortField, setSortField] = React.useState<"bar_mark" | "total_weight_kg">("bar_mark");
  const [sortAsc, setSortAsc] = React.useState(true);

  const { data: rows = [], isLoading } = useQuery({
    queryKey: ["bbs", activeProjectId],
    queryFn: () => cadService.listBbs(activeProjectId!),
    enabled: Boolean(activeProjectId),
  });

  if (!activeProjectId) {
    return (
      <EmptyState
        icon={Table2}
        title="No active project selected"
        description="Select a project to view Bar Bending Schedules derived from validated structural inputs."
      />
    );
  }

  const filtered = rows
    .filter(
      (r) =>
        !search ||
        r.bar_mark.toLowerCase().includes(search.toLowerCase()) ||
        r.member_id.toLowerCase().includes(search.toLowerCase()) ||
        r.shape_code.toLowerCase().includes(search.toLowerCase())
    )
    .sort((a, b) => {
      const valA = a[sortField];
      const valB = b[sortField];
      if (valA < valB) return sortAsc ? -1 : 1;
      if (valA > valB) return sortAsc ? 1 : -1;
      return 0;
    });

  const totalWeight = filtered.reduce((acc, r) => acc + r.total_weight_kg, 0);
  const totalLength = filtered.reduce((acc, r) => acc + r.total_length_m, 0);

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
      ...filtered.map((r) =>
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
    link.download = `bbs_schedule_${activeProjectId.slice(0, 8)}.csv`;
    link.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Bar Bending Schedule (BBS)"
        description="Calculated deterministically from validated reinforcement dimensions and engineering rules. Never invented by AI."
        actions={
          <Button size="sm" variant="outline" onClick={exportCsv} disabled={filtered.length === 0}>
            <Download className="h-4 w-4" />
            Export CSV
          </Button>
        }
      />

      <div className="grid gap-4 sm:grid-cols-3">
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-xs text-muted-foreground">Schedule Line Items</CardTitle>
          </CardHeader>
          <CardContent className="text-2xl font-bold font-mono">{filtered.length}</CardContent>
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
              Filter by bar mark, member ID, or shape code.
            </CardDescription>
          </div>
          <Input
            placeholder="Search bar mark, member, shape..."
            className="w-64"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </CardHeader>
        <CardContent>
          {isLoading ? (
            <LoadingPanel label="Loading Bar Bending Schedule..." />
          ) : filtered.length === 0 ? (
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
                      }}
                    >
                      Weight (kg) <ArrowUpDown className="h-3 w-3" />
                    </button>
                  </TableHead>
                  <TableHead>Status</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {filtered.map((row) => (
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
        </CardContent>
      </Card>
    </div>
  );
}
