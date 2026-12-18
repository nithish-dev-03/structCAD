import React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ShieldCheck, AlertOctagon, CheckCircle2, PlusCircle } from "lucide-react";
import { toast } from "sonner";
import { documentService, workflowService } from "@/services/projectService";
import { useWorkspaceStore } from "@/stores/workspaceStore";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Label } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { EmptyState, LoadingPanel, PageHeader } from "@/components/common/EmptyState";
import { StatusBadge } from "@/components/common/StatusBadge";

const TASK_TYPES = [
  { value: "footing_reinforcement_detail", label: "Footing Reinforcement Detailing" },
  { value: "beam_reinforcement_detail", label: "Beam Reinforcement Detailing" },
  { value: "column_reinforcement_detail", label: "Column Reinforcement Detailing" },
  { value: "architectural_plan_review", label: "Architectural Layout Review Only" },
];

export function ValidationPage() {
  const activeProjectId = useWorkspaceStore((s) => s.activeProjectId);
  const queryClient = useQueryClient();
  const [taskType, setTaskType] = React.useState("footing_reinforcement_detail");

  const [memberId, setMemberId] = React.useState("F1");
  const [memberType, setMemberType] = React.useState("isolated_footing");
  const [fieldName, setFieldName] = React.useState("");
  const [fieldValue, setFieldValue] = React.useState("");
  const [unit, setUnit] = React.useState("mm");

  const { data: validation, isLoading } = useQuery({
    queryKey: ["validation", activeProjectId, taskType],
    queryFn: () => workflowService.getValidation(activeProjectId!, taskType),
    enabled: Boolean(activeProjectId),
  });

  const runValidationMutation = useMutation({
    mutationFn: () => workflowService.validateProject(activeProjectId!, taskType),
    onSuccess: (res) => {
      queryClient.setQueryData(["validation", activeProjectId, taskType], res);
      toast.success(`Deterministic validation completed: ${res.overall_status}`);
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Validation failed");
    },
  });

  const manualEntryMutation = useMutation({
    mutationFn: () =>
      documentService.createManualExtraction(activeProjectId!, {
        member_id: memberId,
        member_type: memberType,
        field_name: fieldName,
        field_value: fieldValue,
        unit: unit || undefined,
        notes: "Entered manually via Completeness & Validation workspace",
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["extractions", activeProjectId] });
      runValidationMutation.mutate();
      setFieldName("");
      setFieldValue("");
      toast.success("Manual engineering input saved (marked as user_provided)");
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Failed to save value");
    },
  });

  if (!activeProjectId) {
    return (
      <EmptyState
        icon={ShieldCheck}
        title="No active project selected"
        description="Select a project to evaluate input completeness, missing fields, and deterministic validation rules."
      />
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Input Completeness & Deterministic Validation"
        description="Requirements depend on the selected engineering task. Generation remains blocked until critical inputs are verified and conflicts resolved."
        actions={
          <div className="flex items-center gap-2">
            <Select
              aria-label="Target Engineering Task"
              className="w-64"
              value={taskType}
              onChange={(e) => setTaskType(e.target.value)}
            >
              {TASK_TYPES.map((t) => (
                <option key={t.value} value={t.value}>
                  {t.label}
                </option>
              ))}
            </Select>
            <Button
              size="sm"
              onClick={() => runValidationMutation.mutate()}
              disabled={runValidationMutation.isPending}
            >
              {runValidationMutation.isPending ? "Validating..." : "Run Deterministic Checks"}
            </Button>
          </div>
        }
      />

      {isLoading || !validation ? (
        <LoadingPanel label="Evaluating completeness matrix..." />
      ) : (
        <>
          <div className="grid gap-4 md:grid-cols-4">
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-xs text-muted-foreground">Gate Status</CardTitle>
              </CardHeader>
              <CardContent>
                <StatusBadge status={validation.overall_status} />
              </CardContent>
            </Card>
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-xs text-muted-foreground">Available Inputs</CardTitle>
              </CardHeader>
              <CardContent className="text-xl font-bold font-mono">
                {validation.available_inputs.length} / {validation.required_inputs.length}
              </CardContent>
            </Card>
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-xs text-muted-foreground">Conflicts</CardTitle>
              </CardHeader>
              <CardContent className="text-xl font-bold font-mono text-destructive">
                {validation.conflict_count}
              </CardContent>
            </Card>
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-xs text-muted-foreground">Awaiting Review</CardTitle>
              </CardHeader>
              <CardContent className="text-xl font-bold font-mono text-amber-600">
                {validation.unverified_count}
              </CardContent>
            </Card>
          </div>

          <div className="grid gap-6 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle>Required vs. Missing Inputs</CardTitle>
                <CardDescription>
                  Task-specific engineering prerequisites for {taskType.replace(/_/g, " ")}
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-3">
                {validation.missing_items.length === 0 ? (
                  <div className="flex items-center gap-2 rounded-md border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-800 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-300">
                    <CheckCircle2 className="h-4 w-4 shrink-0" />
                    <span>All required inputs for this task are present.</span>
                  </div>
                ) : (
                  <ul className="space-y-2">
                    {validation.missing_items.map((item) => (
                      <li
                        key={item.id}
                        className="flex items-start justify-between gap-2 rounded-md border p-3 text-xs"
                      >
                        <div>
                          <div className="font-mono font-semibold text-foreground">
                            {item.member_id ?? "PROJECT"} • {item.field_name}
                          </div>
                          <div className="mt-0.5 text-muted-foreground">{item.description}</div>
                        </div>
                        <StatusBadge status={item.severity} />
                      </li>
                    ))}
                  </ul>
                )}
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle>Deterministic Rule Checks</CardTitle>
                <CardDescription>
                  Code bounds, conflict detection, and CAD readiness checks
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-2">
                {validation.validation_results.length === 0 ? (
                  <p className="text-xs text-muted-foreground">
                    Click &ldquo;Run Deterministic Checks&rdquo; to evaluate project data.
                  </p>
                ) : (
                  validation.validation_results.map((res) => (
                    <div
                      key={res.id}
                      className="flex items-start justify-between gap-3 rounded-md border p-3 text-xs"
                    >
                      <div>
                        <div className="flex items-center gap-2 font-mono font-semibold">
                          {res.status === "failed" || res.status === "conflict" ? (
                            <AlertOctagon className="h-3.5 w-3.5 text-destructive" />
                          ) : (
                            <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
                          )}
                          <span>{res.rule_code}</span>
                          {res.member_id && <span>({res.member_id})</span>}
                        </div>
                        <p className="mt-1 text-muted-foreground">{res.message}</p>
                      </div>
                      <StatusBadge status={res.status} />
                    </div>
                  ))
                )}
              </CardContent>
            </Card>
          </div>

          <Card>
            <CardHeader>
              <CardTitle>Provide Missing Engineering Value</CardTitle>
              <CardDescription>
                Manual entries are tagged as user-provided and require engineer verification before CAD approval.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  manualEntryMutation.mutate();
                }}
                className="grid gap-3 sm:grid-cols-5"
              >
                <div className="space-y-1">
                  <Label htmlFor="manual-member-id">Member ID</Label>
                  <Input
                    id="manual-member-id"
                    value={memberId}
                    onChange={(e) => setMemberId(e.target.value)}
                    required
                  />
                </div>
                <div className="space-y-1">
                  <Label htmlFor="manual-member-type">Member Type</Label>
                  <Select
                    id="manual-member-type"
                    value={memberType}
                    onChange={(e) => setMemberType(e.target.value)}
                  >
                    <option value="isolated_footing">Isolated Footing</option>
                    <option value="beam">Beam</option>
                    <option value="column">Column</option>
                  </Select>
                </div>
                <div className="space-y-1">
                  <Label htmlFor="manual-field-name">Field Name</Label>
                  <Input
                    id="manual-field-name"
                    placeholder="e.g. width, bottom_bar_diameter"
                    value={fieldName}
                    onChange={(e) => setFieldName(e.target.value)}
                    required
                  />
                </div>
                <div className="space-y-1">
                  <Label htmlFor="manual-field-value">Value & Unit</Label>
                  <div className="flex gap-1.5">
                    <Input
                      id="manual-field-value"
                      placeholder="1500"
                      value={fieldValue}
                      onChange={(e) => setFieldValue(e.target.value)}
                      required
                    />
                    <Input
                      className="w-20"
                      value={unit}
                      onChange={(e) => setUnit(e.target.value)}
                      placeholder="mm"
                    />
                  </div>
                </div>
                <div className="flex items-end">
                  <Button
                    type="submit"
                    className="w-full"
                    disabled={manualEntryMutation.isPending}
                  >
                    <PlusCircle className="h-4 w-4" />
                    Record Input
                  </Button>
                </div>
              </form>
            </CardContent>
          </Card>
        </>
      )}
    </div>
  );
}
