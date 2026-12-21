import React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Cpu, FileDown, Play, RefreshCw, RotateCcw, ShieldAlert, Trash2, XCircle } from "lucide-react";
import { toast } from "sonner";
import { workflowService } from "@/services/projectService";
import { useWorkspaceStore } from "@/stores/workspaceStore";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Select } from "@/components/ui/select";
import { Input } from "@/components/ui/input";
import { EmptyState, LoadingPanel, PageHeader } from "@/components/common/EmptyState";
import { StatusBadge } from "@/components/common/StatusBadge";
import { AiInsightsPanel } from "@/components/common/AiInsightsPanel";
import { formatDateTime } from "@/lib/utils";

const WORKFLOW_STAGES = [
  "load_documents",
  "classify_documents",
  "extract_content",
  "extract_structural_info",
  "normalize_and_retrieve",
  "detect_missing_and_conflicts",
  "deterministic_validation",
  "human_review_gate",
  "cad_ready",
];

export function ProcessingWorkspacePage() {
  const activeProjectId = useWorkspaceStore((s) => s.activeProjectId);
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [taskType, setTaskType] = React.useState("footing_reinforcement_detail");
  const [resumeNotes, setResumeNotes] = React.useState("");
  const [selectedJobId, setSelectedJobId] = React.useState<string | null>(null);

  const {
    data: jobs = [],
    isLoading,
    isFetching,
    refetch,
  } = useQuery({
    queryKey: ["jobs", activeProjectId],
    queryFn: () => workflowService.listProjectJobs(activeProjectId!),
    enabled: Boolean(activeProjectId),
    refetchInterval: (query) => {
      const list = query.state.data ?? [];
      const hasActive = list.some((j) => j.status === "queued" || j.status === "processing");
      return hasActive ? 2000 : false;
    },
  });

  const startMutation = useMutation({
    mutationFn: () => workflowService.startProcessing(activeProjectId!, { task_type: taskType }),
    onSuccess: (created) => {
      setSelectedJobId(created.id);
      queryClient.invalidateQueries({ queryKey: ["jobs", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["extractions", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["validation", activeProjectId] });
      toast.success("LangGraph processing workflow started");
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Failed to start processing");
    },
  });

  const resumeMutation = useMutation({
    mutationFn: ({ jobId, action }: { jobId: string; action: string }) =>
      workflowService.resumeJob(jobId, action, resumeNotes || undefined),
    onSuccess: (resumed) => {
      queryClient.invalidateQueries({ queryKey: ["jobs", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["validation", activeProjectId] });
      setResumeNotes("");
      if (resumed.status === "completed") {
        toast.success("All checks passed — workflow ready for CAD generation");
      } else if (resumed.status === "cancelled") {
        toast.info("Workflow cancelled by engineer");
      } else {
        const summary = resumed.result_summary as
          | {
              validation_status?: string;
              missing_count?: number;
              conflict_count?: number;
              resume_no_change?: boolean;
            }
          | null;
        if (summary?.resume_no_change) {
          toast.warning(
            "No records, verifications, or classifications changed since pause. Resolve remaining items before resuming."
          );
        } else {
          const reason = summary?.validation_status
            ? `${summary.validation_status} (missing=${summary.missing_count ?? 0}, conflicts=${summary.conflict_count ?? 0})`
            : "Validation checks still require attention";
          toast.warning(`Workflow remains at Human Review Gate: ${reason}`);
        }
      }
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Failed to resume job");
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (jobId: string) => workflowService.deleteJob(jobId),
    onSuccess: (_, deletedId) => {
      if (selectedJobId === deletedId) {
        setSelectedJobId(null);
      }
      queryClient.invalidateQueries({ queryKey: ["jobs", activeProjectId] });
      toast.success("Workflow run deleted");
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Failed to delete workflow run");
    },
  });

  const retryDocChunksMutation = useMutation({
    mutationFn: ({ docId, activeTask }: { docId: string; activeTask: string }) =>
      workflowService.retryDocumentFailedChunks(activeProjectId!, docId, activeTask),
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ["jobs", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["extractions", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["validation", activeProjectId] });
      toast.success(res.message);
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Failed to retry document chunks");
    },
  });

  const retryJobChunksMutation = useMutation({
    mutationFn: (jobId: string) => workflowService.retryJobFailedChunks(jobId),
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ["jobs", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["extractions", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["validation", activeProjectId] });
      toast.success(res.message);
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Failed to retry incomplete chunks");
    },
  });

  const cancelMutation = useMutation({
    mutationFn: (jobId: string) => workflowService.cancelJob(jobId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["jobs", activeProjectId] });
      toast.info("Workflow run cancelled");
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Failed to cancel workflow run");
    },
  });

  const exportPdfMutation = useMutation({
    mutationFn: () =>
      workflowService.downloadCompleteAnalysisPdf(
        activeProjectId!,
        activeJob?.task_type || taskType
      ),
    onSuccess: () => {
      toast.success("Downloaded complete engineering analysis PDF");
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Failed to export analysis PDF");
    },
  });

  if (!activeProjectId) {
    return (
      <EmptyState
        icon={Cpu}
        title="No active project selected"
        description="Select a project to execute and inspect the LangGraph extraction and validation pipeline."
      />
    );
  }

  const activeJob =
    (selectedJobId ? jobs.find((j) => j.id === selectedJobId) : null) ?? jobs[0] ?? null;

  return (
    <div className="space-y-6">
      <PageHeader
        title="AI Processing Workspace"
        description="LangGraph multi-stage document extraction, pgvector reference retrieval, deterministic validation, and human-in-the-loop checkpoints."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Select
              aria-label="Workflow Task Type"
              className="w-64"
              value={taskType}
              onChange={(e) => setTaskType(e.target.value)}
            >
              <option value="footing_reinforcement_detail">Footing Reinforcement Detail</option>
              <option value="beam_reinforcement_detail">Beam Reinforcement Detail</option>
              <option value="column_reinforcement_detail">Column Reinforcement Detail</option>
              <option value="all_members_validation">All Structural Members Validation</option>
            </Select>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => exportPdfMutation.mutate()}
              disabled={exportPdfMutation.isPending}
              title="Download complete PDF report even if conflicts or partial extractions remain"
            >
              <FileDown className="h-4 w-4" />
              {exportPdfMutation.isPending ? "Generating PDF..." : "Export Analysis PDF"}
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => refetch()}
              disabled={isFetching}
              title="Refresh workflow status"
            >
              <RefreshCw className={`h-4 w-4 ${isFetching ? "animate-spin" : ""}`} />
              Refresh
            </Button>
            <Button
              size="sm"
              onClick={() => startMutation.mutate()}
              disabled={startMutation.isPending}
            >
              <Play className="h-4 w-4" />
              {startMutation.isPending ? "Starting..." : "Run AI Extraction Workflow"}
            </Button>
          </div>
        }
      />

      {isLoading ? (
        <LoadingPanel label="Loading workflow jobs..." />
      ) : !activeJob ? (
        <EmptyState
          icon={Cpu}
          title="No processing runs yet"
          description="Upload engineering documents and run the LangGraph extraction workflow to extract structural parameters."
        />
      ) : (
        <>
          <Card>
            <CardHeader className="flex flex-row items-center justify-between gap-3">
              <div>
                <CardTitle>
                  {activeJob.id === jobs[0]?.id ? "Latest Pipeline Run" : "Selected Pipeline Run"}
                </CardTitle>
                <CardDescription>
                  Job {activeJob.id.slice(0, 8)} • Task: {activeJob.task_type.replace(/_/g, " ")} • Stage:{" "}
                  {activeJob.current_stage} • {activeJob.progress_percent}%
                </CardDescription>
              </div>
              <div className="flex items-center gap-2">
                <StatusBadge status={activeJob.status} />
                {(activeJob.status === "queued" ||
                  activeJob.status === "processing" ||
                  activeJob.status === "waiting_for_review") && (
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    title="Cancel workflow run"
                    disabled={cancelMutation.isPending}
                    onClick={() => cancelMutation.mutate(activeJob.id)}
                  >
                    <XCircle className="h-4 w-4 text-amber-600" />
                  </Button>
                )}
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  title="Refresh this run"
                  disabled={isFetching}
                  onClick={() => refetch()}
                >
                  <RefreshCw className={`h-4 w-4 ${isFetching ? "animate-spin" : ""}`} />
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  title="Delete workflow run"
                  disabled={deleteMutation.isPending}
                  onClick={() => deleteMutation.mutate(activeJob.id)}
                >
                  <Trash2 className="h-4 w-4 text-destructive" />
                </Button>
              </div>
            </CardHeader>
            <CardContent className="space-y-4">
              {activeJob.error_message && (
                <div className="rounded-md border border-red-200 bg-red-50/70 p-3 text-xs text-red-900 dark:border-red-900 dark:bg-red-950/30 dark:text-red-200">
                  {activeJob.error_message}
                </div>
              )}

              <div className="grid grid-cols-3 gap-2 sm:grid-cols-5 lg:grid-cols-9">
                {WORKFLOW_STAGES.map((stage) => {
                  const active = activeJob.current_stage === stage;
                  return (
                    <div
                      key={stage}
                      className={`rounded border px-2 py-1.5 text-center text-[11px] font-mono ${
                        active
                          ? "border-primary bg-primary/10 font-semibold text-primary"
                          : "bg-muted/30 text-muted-foreground"
                      }`}
                    >
                      {stage.replace(/_/g, " ")}
                    </div>
                  );
                })}
              </div>

              {activeJob.requires_human_action && (
                <div className="flex flex-col gap-3 rounded-md border border-amber-300 bg-amber-50/70 p-4 dark:border-amber-800 dark:bg-amber-950/40">
                  <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                    <div className="text-xs">
                      <div className="flex items-center gap-1.5 font-semibold text-amber-900 dark:text-amber-200">
                        <ShieldAlert className="h-4 w-4 text-amber-700 dark:text-amber-300" />
                        Human-in-the-Loop Checkpoint Reached
                      </div>
                      <div className="mt-0.5 text-amber-800 dark:text-amber-300">
                        Workflow cannot proceed to CAD generation until missing fields, conflicts, or unverified records are resolved in Completeness &amp; Validation or Document Analysis.
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        className="bg-background"
                        onClick={() => navigate("/validation")}
                      >
                        Resolve in Validation
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        className="bg-background"
                        onClick={() => navigate("/analysis")}
                      >
                        Review Extractions
                      </Button>
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center justify-end gap-2 border-t border-amber-200/70 pt-2.5 dark:border-amber-800/60">
                    <Input
                      placeholder="Engineer checkpoint note..."
                      className="h-8 w-64 bg-background text-xs"
                      value={resumeNotes}
                      onChange={(e) => setResumeNotes(e.target.value)}
                    />
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      onClick={() =>
                        resumeMutation.mutate({ jobId: activeJob.id, action: "pause" })
                      }
                      disabled={resumeMutation.isPending}
                    >
                      Pause
                    </Button>
                    <Button
                      size="sm"
                      onClick={() =>
                        resumeMutation.mutate({ jobId: activeJob.id, action: "recheck" })
                      }
                      disabled={resumeMutation.isPending}
                    >
                      <RotateCcw className="h-3.5 w-3.5" />
                      {resumeMutation.isPending ? "Re-checking..." : "Re-check & Resume"}
                    </Button>
                  </div>
                </div>
              )}

              <div>
                <h4 className="mb-2 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                  Execution Logs
                </h4>
                <div className="max-h-56 space-y-1 overflow-y-auto rounded-md border bg-muted/30 p-3 font-mono text-xs">
                  {(activeJob.logs ?? []).map((log, i) => (
                    <div key={i} className="flex gap-2">
                      <span className="shrink-0 text-muted-foreground">
                        [{formatDateTime(log.timestamp)}]
                      </span>
                      <span className="shrink-0 font-semibold">{log.stage}:</span>
                      <span>{log.message}</span>
                    </div>
                  ))}
                </div>
              </div>
            </CardContent>
          </Card>

          <AiInsightsPanel
            job={activeJob}
            onRetryDocumentChunks={(docId) =>
              retryDocChunksMutation.mutate({ docId, activeTask: activeJob.task_type })
            }
            retryingDocumentId={
              retryDocChunksMutation.isPending ? retryDocChunksMutation.variables?.docId ?? null : null
            }
            onRetryJobChunks={() => retryJobChunksMutation.mutate(activeJob.id)}
            isRetryingJobChunks={retryJobChunksMutation.isPending}
          />

          <Card>
            <CardHeader className="flex flex-row items-center justify-between">
              <CardTitle>Job History ({jobs.length})</CardTitle>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => refetch()}
                disabled={isFetching}
              >
                <RefreshCw className={`h-3.5 w-3.5 ${isFetching ? "animate-spin" : ""}`} />
                Refresh
              </Button>
            </CardHeader>
            <CardContent>
              <div className="divide-y text-xs">
                {jobs.map((job) => {
                  const isSelected = job.id === activeJob.id;
                  return (
                    <div
                      key={job.id}
                      className={`flex items-center justify-between gap-3 px-2 py-2.5 rounded ${
                        isSelected ? "bg-muted/50" : ""
                      }`}
                    >
                      <button
                        type="button"
                        className="flex-1 text-left"
                        onClick={() => setSelectedJobId(job.id)}
                      >
                        <span className="font-mono font-semibold">{job.task_type}</span>
                        <span className="mx-2 text-muted-foreground">•</span>
                        <span className="text-muted-foreground">
                          {job.current_stage} ({job.progress_percent}%)
                        </span>
                      </button>
                      <div className="flex items-center gap-2">
                        <span className="font-mono text-muted-foreground">
                          {formatDateTime(job.created_at)}
                        </span>
                        <StatusBadge status={job.status} />
                        <Button
                          type="button"
                          size="icon"
                          variant="ghost"
                          title={`Delete workflow run ${job.id.slice(0, 8)}`}
                          disabled={deleteMutation.isPending}
                          onClick={() => deleteMutation.mutate(job.id)}
                        >
                          <Trash2 className="h-3.5 w-3.5 text-destructive" />
                        </Button>
                      </div>
                    </div>
                  );
                })}
              </div>
            </CardContent>
          </Card>
        </>
      )}
    </div>
  );
}
