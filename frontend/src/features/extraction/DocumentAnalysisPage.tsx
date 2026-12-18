import React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { FileSearch, CheckCircle2, AlertTriangle, Cpu } from "lucide-react";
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

export function DocumentAnalysisPage() {
  const activeProjectId = useWorkspaceStore((s) => s.activeProjectId);
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [search, setSearch] = React.useState("");
  const [filterMethod, setFilterMethod] = React.useState("all");

  const { data: documents = [] } = useQuery({
    queryKey: ["documents", activeProjectId],
    queryFn: () => documentService.listByProject(activeProjectId!),
    enabled: Boolean(activeProjectId),
  });

  const { data: jobs = [] } = useQuery({
    queryKey: ["jobs", activeProjectId],
    queryFn: () => workflowService.listProjectJobs(activeProjectId!),
    enabled: Boolean(activeProjectId),
  });

  const { data: records = [], isLoading } = useQuery({
    queryKey: ["extractions", activeProjectId],
    queryFn: () => documentService.listProjectExtractions(activeProjectId!),
    enabled: Boolean(activeProjectId),
  });

  const verifyMutation = useMutation({
    mutationFn: ({ id, status }: { id: string; status: string }) =>
      documentService.updateExtraction(id, { verification_status: status }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["extractions", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["validation", activeProjectId] });
      toast.success("Extraction verification updated");
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Failed to update record");
    },
  });

  if (!activeProjectId) {
    return (
      <EmptyState
        icon={FileSearch}
        title="Select a project to inspect extracted data"
        description="Choose a project from the top bar to review document classifications, provenance, and extracted structural records."
      />
    );
  }

  const filtered = records.filter((r) => {
    const matchesSearch =
      !search ||
      (r.member_id ?? "").toLowerCase().includes(search.toLowerCase()) ||
      r.field_name.toLowerCase().includes(search.toLowerCase()) ||
      (r.field_value ?? "").toLowerCase().includes(search.toLowerCase());
    const matchesMethod =
      filterMethod === "all" ||
      (filterMethod === "inferred" ? r.is_inferred : !r.is_inferred);
    return matchesSearch && matchesMethod;
  });

  return (
    <div className="space-y-6">
      <PageHeader
        title="Document Analysis & Provenance"
        description="Inspect extracted dimensions, reinforcement parameters, annotations, and source provenance. Missing fields remain null and are never silently filled."
        actions={
          <Button size="sm" variant="outline" onClick={() => navigate("/processing")}>
            <Cpu className="h-4 w-4" />
            AI Processing
          </Button>
        }
      />

      <AiInsightsPanel job={jobs[0] ?? null} title="Latest AI Extraction Message & Document Notes" />

      <div className="grid gap-4 sm:grid-cols-3">
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-xs text-muted-foreground">Parsed Documents</CardTitle>
          </CardHeader>
          <CardContent className="text-2xl font-bold font-mono">{documents.length}</CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-xs text-muted-foreground">Extracted Facts</CardTitle>
          </CardHeader>
          <CardContent className="text-2xl font-bold font-mono">
            {records.filter((r) => !r.is_inferred).length}
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-xs text-muted-foreground">
              Inferred / Unverified Values
            </CardTitle>
          </CardHeader>
          <CardContent className="text-2xl font-bold font-mono text-amber-600">
            {records.filter((r) => r.is_inferred || r.verification_status === "unverified").length}
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <CardTitle>Extracted Engineering Records</CardTitle>
            <CardDescription>
              Direct source facts are distinguished from inferred suggestions and user-provided entries.
            </CardDescription>
          </div>
          <div className="flex flex-wrap gap-2">
            <Input
              placeholder="Search member, field, value..."
              className="w-56"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            <Select
              className="w-44"
              value={filterMethod}
              onChange={(e) => setFilterMethod(e.target.value)}
            >
              <option value="all">All records</option>
              <option value="facts">Direct facts only</option>
              <option value="inferred">Inferred only</option>
            </Select>
          </div>
        </CardHeader>
        <CardContent>
          {isLoading ? (
            <LoadingPanel label="Loading extracted records..." />
          ) : filtered.length === 0 ? (
            <p className="py-8 text-center text-xs text-muted-foreground">
              No extraction records match the current filter. Run AI Processing or upload documents first.
            </p>
          ) : (
            <Table containerClassName="max-h-[58vh] overflow-auto rounded-md border">
              <TableHeader className="sticky top-0 z-10 bg-card shadow-[inset_0_-1px_0_hsl(var(--border))]">
                <TableRow>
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
                {filtered.map((rec) => (
                  <TableRow key={rec.id}>
                    <TableCell className="font-mono text-xs font-semibold">
                      {rec.member_id ?? "PROJECT"}
                      <div className="font-sans font-normal text-[11px] text-muted-foreground">
                        {rec.member_type ?? "general"}
                      </div>
                    </TableCell>
                    <TableCell className="font-mono text-xs">{rec.field_name}</TableCell>
                    <TableCell className="font-mono text-xs">
                      {rec.field_value !== null ? (
                        <span>
                          {rec.field_value} {rec.unit ?? ""}
                        </span>
                      ) : (
                        <Badge variant="danger">NULL (Missing)</Badge>
                      )}
                    </TableCell>
                    <TableCell className="max-w-xs text-xs">
                      <div className="truncate font-medium">
                        {rec.source_reference ?? "Unspecified source"}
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
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
