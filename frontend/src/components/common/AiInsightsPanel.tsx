import { Bot, FileText, Sparkles } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import type { AIDocumentInsight, ProcessingJob } from "@/types/api";

interface AiInsightsPanelProps {
  job: ProcessingJob | null;
  title?: string;
}

export function AiInsightsPanel({
  job,
  title = "AI Engineering Summary & Messages",
}: AiInsightsPanelProps) {
  if (!job) return null;

  const summaryObj = job.result_summary;
  const aiMessage = summaryObj?.ai_summary_message;
  const insights = (summaryObj?.ai_insights ?? []) as AIDocumentInsight[];

  // Derive a helpful message for older runs before result_summary was populated
  const fallbackMessage =
    !aiMessage && job.logs && job.logs.length > 0
      ? job.logs[job.logs.length - 1]?.message
      : null;

  const displayMessage = aiMessage || fallbackMessage;
  if (!displayMessage && insights.length === 0) return null;

  return (
    <Card className="border-sky-200/80 dark:border-sky-900">
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <div className="flex h-7 w-7 items-center justify-center rounded-md bg-sky-100 text-sky-700 dark:bg-sky-950 dark:text-sky-300">
              <Bot className="h-4 w-4" />
            </div>
            <div>
              <CardTitle className="text-base">{title}</CardTitle>
              <CardDescription>
                Plain-language interpretation from AI extraction for task{" "}
                <span className="font-medium text-foreground">
                  {job.task_type.replace(/_/g, " ")}
                </span>
              </CardDescription>
            </div>
          </div>
          {summaryObj?.validation_status && (
            <Badge variant="outline" className="shrink-0">
              <Sparkles className="mr-1 h-3 w-3" />
              {summaryObj.validation_status}
            </Badge>
          )}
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
              Per-Document AI Findings ({insights.length})
            </h4>
            <div className="grid gap-2.5 md:grid-cols-2">
              {insights.map((ins, idx) => (
                <div
                  key={`${ins.document_id ?? ins.filename}-${idx}`}
                  className="space-y-2 rounded-md border bg-muted/20 p-3 text-xs"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="flex min-w-0 items-center gap-1.5 font-semibold text-foreground">
                      <FileText className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                      <span className="truncate">{ins.filename}</span>
                    </div>
                    <div className="flex shrink-0 items-center gap-1">
                      {ins.drawing_number && (
                        <Badge variant="secondary" className="font-mono text-[10px]">
                          {ins.drawing_number}
                          {ins.revision ? ` Rev ${ins.revision}` : ""}
                        </Badge>
                      )}
                      <Badge variant="outline" className="text-[10px]">
                        {ins.extracted_count ?? 0} new
                      </Badge>
                    </div>
                  </div>

                  {ins.summary && (
                    <p className="leading-relaxed text-muted-foreground">{ins.summary}</p>
                  )}

                  {ins.annotations && ins.annotations.length > 0 && (
                    <ul className="list-disc space-y-0.5 pl-4 text-[11px] text-foreground/80">
                      {ins.annotations.slice(0, 4).map((note, i) => (
                        <li key={i}>{note}</li>
                      ))}
                    </ul>
                  )}

                  {ins.missing_fields && ins.missing_fields.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1 pt-0.5">
                      <span className="text-[11px] text-amber-700 dark:text-amber-400">
                        Noted missing:
                      </span>
                      {ins.missing_fields.slice(0, 6).map((f) => (
                        <Badge key={f} variant="warning" className="text-[10px]">
                          {f.replace(/_/g, " ")}
                        </Badge>
                      ))}
                    </div>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
