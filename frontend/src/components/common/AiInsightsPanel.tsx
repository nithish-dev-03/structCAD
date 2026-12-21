import React from "react";
import { useNavigate } from "react-router-dom";
import {
  AlertTriangle,
  Bot,
  ChevronDown,
  ChevronRight,
  FileText,
  RotateCcw,
  Sparkles,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { StatusBadge } from "@/components/common/StatusBadge";
import type { AIDocumentInsight, ProcessingJob } from "@/types/api";

interface AiInsightsPanelProps {
  job: ProcessingJob | null;
  title?: string;
  onRetryDocumentChunks?: (documentId: string) => void;
  retryingDocumentId?: string | null;
  onRetryJobChunks?: () => void;
  isRetryingJobChunks?: boolean;
}

const RELEVANCE_LABELS: Record<string, { label: string; variant: "default" | "secondary" | "outline" }> = {
  primary: { label: "Primary for task", variant: "default" },
  supporting_reference: { label: "Supporting ref", variant: "secondary" },
  not_relevant_to_task: { label: "Not relevant to task", variant: "outline" },
};

function DocumentDiagnosticCard({
  insight,
  onRetryDocumentChunks,
  retryingDocumentId,
}: {
  insight: AIDocumentInsight;
  onRetryDocumentChunks?: (documentId: string) => void;
  retryingDocumentId?: string | null;
}) {
  const navigate = useNavigate();
  const [expanded, setExpanded] = React.useState(Boolean(insight.failure_reason));

  const methodLabel = (insight.extraction_method || insight.detected_document_type || "unclassified")
    .replace(/_/g, " ");
  const totalChunks = insight.total_chunks ?? 0;
  const okChunks = insight.successful_chunks ?? 0;
  const failedChunks = insight.failed_chunks ?? 0;
  const pendingOrBlockedChunks =
    (insight.pending_chunks ?? 0) +
    (insight.retry_pending_chunks ?? 0) +
    (insight.blocked_by_quota_chunks ?? 0);
  const incompleteChunks = failedChunks + pendingOrBlockedChunks;
  const hasDiagnosticsDetails = Boolean(
    insight.failure_reason ||
      (insight.warnings && insight.warnings.length > 0) ||
      (insight.annotations && insight.annotations.length > 0) ||
      (insight.missing_fields && insight.missing_fields.length > 0)
  );
  const relMeta = insight.relevance_to_task ? RELEVANCE_LABELS[insight.relevance_to_task] : null;
  const isRetryingThis = Boolean(insight.document_id && retryingDocumentId === insight.document_id);

  return (
    <div className="space-y-2.5 rounded-md border bg-muted/20 p-3 text-xs">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex min-w-0 flex-1 items-center gap-1.5 font-semibold text-foreground">
          <FileText className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
          <span className="truncate" title={insight.filename}>
            {insight.filename}
          </span>
        </div>
        <div className="flex flex-wrap shrink-0 items-center gap-1">
          {relMeta && (
            <Badge variant={relMeta.variant} className="text-[10px]">
              {relMeta.label}
            </Badge>
          )}
          {insight.status_label && <StatusBadge status={insight.status_label} />}
          {insight.drawing_number && (
            <Badge variant="secondary" className="font-mono text-[10px]">
              {insight.drawing_number}
              {insight.revision ? ` Rev ${insight.revision}` : ""}
            </Badge>
          )}
          <Badge variant="outline" className="text-[10px]">
            {insight.extracted_count ?? 0} new
          </Badge>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-1.5 rounded border bg-background/60 p-2 text-[11px] sm:grid-cols-4">
        <div>
          <span className="block text-[10px] uppercase tracking-wide text-muted-foreground">
            AI / Parser Status
          </span>
          <span className="font-medium capitalize text-foreground">
            {(insight.ai_status ?? "succeeded").replace(/_/g, " ")} /{" "}
            {(insight.deterministic_status ?? "empty").replace(/_/g, " ")}
          </span>
        </div>
        <div>
          <span className="block text-[10px] uppercase tracking-wide text-muted-foreground">
            Chunks (OK / Fail)
          </span>
          <span className="font-mono text-foreground">
            {okChunks}/{totalChunks} ok • {incompleteChunks} inc
          </span>
        </div>
        <div>
          <span className="block text-[10px] uppercase tracking-wide text-muted-foreground">
            Pages / Tables / OCR
          </span>
          <span className="font-mono text-foreground">
            {insight.pages_processed ?? 1}p • {insight.tables_processed ?? 0}/
            {insight.tables_detected ?? 0}t • {(insight.ocr_status ?? "not_needed").replace(/_/g, " ")}
          </span>
        </div>
        <div>
          <span className="block text-[10px] uppercase tracking-wide text-muted-foreground">
            Fields (AI / Det / Conf)
          </span>
          <span className="font-mono text-foreground">
            {insight.ai_extracted_count ?? 0} / {insight.deterministic_extracted_count ?? 0} /{" "}
            {insight.conflicting_count ?? 0}
          </span>
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-muted-foreground">
        <span>
          Method: <strong className="capitalize text-foreground">{methodLabel}</strong>
          {insight.category && (
            <>
              {" "}
              • Classification:{" "}
              <strong className="capitalize text-foreground">
                {insight.category.replace(/_/g, " ")}
              </strong>
            </>
          )}
        </span>
        <div className="flex flex-wrap items-center gap-1.5">
          {incompleteChunks > 0 && insight.document_id && onRetryDocumentChunks && (
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="h-6 px-2 text-[11px]"
              disabled={isRetryingThis}
              onClick={() => onRetryDocumentChunks(insight.document_id!)}
            >
              <RotateCcw className={`mr-1 h-3 w-3 ${isRetryingThis ? "animate-spin" : ""}`} />
              {isRetryingThis ? "Retrying..." : "Retry Failed Chunks"}
            </Button>
          )}
          <Button
            type="button"
            size="sm"
            variant="ghost"
            className="h-6 px-2 text-[11px]"
            onClick={() => navigate("/analysis")}
          >
            View Source Evidence
          </Button>
          {(insight.conflicting_count ?? 0) > 0 && (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              className="h-6 px-2 text-[11px] text-amber-700 dark:text-amber-300"
              onClick={() => navigate("/validation")}
            >
              Review Conflicts ({insight.conflicting_count})
            </Button>
          )}
        </div>
      </div>

      {insight.summary && (
        <p className="leading-relaxed text-muted-foreground">{insight.summary}</p>
      )}

      {insight.failure_reason && (
        <div className="flex items-start gap-1.5 rounded border border-amber-300/70 bg-amber-50/70 p-2 text-[11px] text-amber-900 dark:border-amber-800 dark:bg-amber-950/30 dark:text-amber-200">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>{insight.failure_reason}</span>
        </div>
      )}

      {hasDiagnosticsDetails && (
        <div>
          <button
            type="button"
            onClick={() => setExpanded((prev) => !prev)}
            className="inline-flex items-center gap-1 text-[11px] font-medium text-primary hover:underline"
          >
            {expanded ? (
              <ChevronDown className="h-3.5 w-3.5" />
            ) : (
              <ChevronRight className="h-3.5 w-3.5" />
            )}
            {expanded ? "Hide extraction diagnostics" : "Show extraction diagnostics"}
          </button>

          {expanded && (
            <div className="mt-2 space-y-2 border-t pt-2">
              <div className="text-[11px] text-muted-foreground">
                Reconciled: <strong className="font-mono">{insight.reconciled_count ?? 0}</strong>
                <span className="ml-3">
                  Conflicts: <strong className="font-mono">{insight.conflicting_count ?? 0}</strong>
                </span>
                {typeof insight.missing_fields_count === "number" && (
                  <span className="ml-3">
                    Missing noted: <strong className="font-mono">{insight.missing_fields_count}</strong>
                  </span>
                )}
              </div>

              {insight.warnings && insight.warnings.length > 0 && (
                <ul className="list-disc space-y-0.5 pl-4 text-[11px] text-amber-800 dark:text-amber-300">
                  {insight.warnings.map((w, i) => (
                    <li key={i}>{w}</li>
                  ))}
                </ul>
              )}

              {insight.annotations && insight.annotations.length > 0 && (
                <ul className="list-disc space-y-0.5 pl-4 text-[11px] text-foreground/80">
                  {insight.annotations.slice(0, 6).map((note, i) => (
                    <li key={i}>{note}</li>
                  ))}
                </ul>
              )}

              {insight.missing_fields && insight.missing_fields.length > 0 && (
                <div className="flex flex-wrap items-center gap-1 pt-0.5">
                  <span className="text-[11px] text-amber-700 dark:text-amber-400">
                    Noted missing:
                  </span>
                  {insight.missing_fields.slice(0, 8).map((f) => (
                    <Badge key={f} variant="warning" className="text-[10px]">
                      {f.replace(/_/g, " ")}
                    </Badge>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function AiInsightsPanel({
  job,
  title = "AI Engineering Summary & Messages",
  onRetryDocumentChunks,
  retryingDocumentId,
  onRetryJobChunks,
  isRetryingJobChunks = false,
}: AiInsightsPanelProps) {
  if (!job) return null;

  const summaryObj = job.result_summary;
  const aiMessage = summaryObj?.ai_summary_message;
  const insights = (summaryObj?.ai_insights ?? []) as AIDocumentInsight[];
  const incompleteChunksCount = summaryObj?.incomplete_chunks_count ?? 0;

  const fallbackMessage =
    !aiMessage && job.logs && job.logs.length > 0
      ? job.logs[job.logs.length - 1]?.message
      : null;

  const displayMessage = aiMessage || fallbackMessage;
  if (!displayMessage && insights.length === 0) return null;

  return (
    <Card className="border-sky-200/80 dark:border-sky-900">
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <div className="flex h-7 w-7 items-center justify-center rounded-md bg-sky-100 text-sky-700 dark:bg-sky-950 dark:text-sky-300">
              <Bot className="h-4 w-4" />
            </div>
            <div>
              <CardTitle className="text-base">{title}</CardTitle>
              <CardDescription>
                Plain-language interpretation &amp; per-document diagnostics for task{" "}
                <span className="font-medium text-foreground">
                  {job.task_type.replace(/_/g, " ")}
                </span>
              </CardDescription>
            </div>
          </div>
          <div className="flex items-center gap-2">
            {incompleteChunksCount > 0 && onRetryJobChunks && (
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={isRetryingJobChunks}
                onClick={onRetryJobChunks}
              >
                <RotateCcw className={`mr-1.5 h-3.5 w-3.5 ${isRetryingJobChunks ? "animate-spin" : ""}`} />
                {isRetryingJobChunks
                  ? "Retrying Chunks..."
                  : `Retry Failed Chunks (${incompleteChunksCount})`}
              </Button>
            )}
            {summaryObj?.validation_status && (
              <Badge variant="outline" className="shrink-0">
                <Sparkles className="mr-1 h-3 w-3" />
                {summaryObj.validation_status}
              </Badge>
            )}
          </div>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        {displayMessage && (
          <div className="rounded-md border border-sky-200/70 bg-sky-50/60 p-3.5 text-sm leading-relaxed text-sky-950 dark:border-sky-900/70 dark:bg-sky-950/30 dark:text-sky-100">
            {displayMessage}
          </div>
        )}

        {insights.length > 0 && (
          <div className="space-y-2">
            <h4 className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
              Per-Document Extraction Diagnostics ({insights.length})
            </h4>
            <div className="grid gap-3 lg:grid-cols-2">
              {insights.map((ins, idx) => (
                <DocumentDiagnosticCard
                  key={`${ins.document_id ?? ins.filename}-${idx}`}
                  insight={ins}
                  onRetryDocumentChunks={onRetryDocumentChunks}
                  retryingDocumentId={retryingDocumentId}
                />
              ))}
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
