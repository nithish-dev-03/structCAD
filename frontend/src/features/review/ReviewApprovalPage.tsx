import React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ClipboardCheck, Check, X } from "lucide-react";
import { toast } from "sonner";
import { cadService } from "@/services/projectService";
import { useWorkspaceStore } from "@/stores/workspaceStore";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Textarea } from "@/components/ui/input";
import { EmptyState, LoadingPanel, PageHeader } from "@/components/common/EmptyState";
import { StatusBadge } from "@/components/common/StatusBadge";
import { formatDateTime } from "@/lib/utils";

export function ReviewApprovalPage() {
  const activeProjectId = useWorkspaceStore((s) => s.activeProjectId);
  const queryClient = useQueryClient();
  const [commentsById, setCommentsById] = React.useState<Record<string, string>>({});

  const { data: reviews = [], isLoading } = useQuery({
    queryKey: ["reviews", activeProjectId],
    queryFn: () => cadService.listReviews(activeProjectId!),
    enabled: Boolean(activeProjectId),
  });

  const approveMutation = useMutation({
    mutationFn: ({ id, comments }: { id: string; comments: string }) =>
      cadService.approveReview(id, comments),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["reviews", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["generations", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["bbs", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["dashboard-summary"] });
      toast.success("Engineering output approved");
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Approval failed");
    },
  });

  const rejectMutation = useMutation({
    mutationFn: ({ id, comments }: { id: string; comments: string }) =>
      cadService.rejectReview(id, comments),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["reviews", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["generations", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["bbs", activeProjectId] });
      toast.info("Engineering output rejected");
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Rejection failed");
    },
  });

  if (!activeProjectId) {
    return (
      <EmptyState
        icon={ClipboardCheck}
        title="No active project selected"
        description="Select a project to inspect pending CAD outputs and record formal engineer approval."
      />
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Engineer Review & Approval Gate"
        description="Generated CAD drawings and schedules remain unapproved until a qualified engineer verifies source references, validation reports, and geometry."
      />

      {isLoading ? (
        <LoadingPanel label="Loading review queue..." />
      ) : reviews.length === 0 ? (
        <EmptyState
          icon={ClipboardCheck}
          title="No review requests yet"
          description="Generate a CAD drawing or run a human-gated workflow to create a review record."
        />
      ) : (
        <div className="space-y-4">
          {reviews.map((rev) => (
            <Card key={rev.id}>
              <CardHeader className="flex flex-row items-start justify-between gap-2">
                <div>
                  <CardTitle className="text-base">
                    {rev.target_type.replace(/_/g, " ")} • {rev.target_id.slice(0, 8)}
                  </CardTitle>
                  <CardDescription>
                    Submitted {formatDateTime(rev.created_at)}
                    {rev.reviewed_at ? ` • Reviewed ${formatDateTime(rev.reviewed_at)}` : ""}
                  </CardDescription>
                </div>
                <StatusBadge status={rev.status} />
              </CardHeader>
              <CardContent className="space-y-4">
                {rev.snapshot_data && (
                  <pre className="max-h-56 overflow-auto rounded-md border bg-muted/40 p-3 font-mono text-xs">
                    {JSON.stringify(rev.snapshot_data, null, 2)}
                  </pre>
                )}

                {rev.status === "pending" ? (
                  <div className="space-y-3 border-t pt-3">
                    <Textarea
                      placeholder="Engineer review comments, code compliance verification notes, or rejection reasons..."
                      value={commentsById[rev.id] ?? ""}
                      onChange={(e) =>
                        setCommentsById((prev) => ({ ...prev, [rev.id]: e.target.value }))
                      }
                    />
                    <div className="flex justify-end gap-2">
                      <Button
                        variant="destructive"
                        size="sm"
                        onClick={() =>
                          rejectMutation.mutate({
                            id: rev.id,
                            comments: commentsById[rev.id] || "Rejected during engineer review",
                          })
                        }
                      >
                        <X className="h-4 w-4" />
                        Reject Output
                      </Button>
                      <Button
                        size="sm"
                        onClick={() =>
                          approveMutation.mutate({
                            id: rev.id,
                            comments: commentsById[rev.id] || "Approved for drafting release",
                          })
                        }
                      >
                        <Check className="h-4 w-4" />
                        Approve for Release
                      </Button>
                    </div>
                  </div>
                ) : (
                  <div className="rounded-md bg-muted/40 p-3 text-xs">
                    <span className="font-semibold">Review Comments: </span>
                    <span className="text-muted-foreground">
                      {rev.comments || "No comments recorded."}
                    </span>
                  </div>
                )}
              </CardContent>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
