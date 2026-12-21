import React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ShieldCheck, AlertOctagon, CheckCircle2, PlusCircle, Info, AlertTriangle, FileDown } from "lucide-react";
import { toast } from "sonner";
import { documentService, workflowService } from "@/services/projectService";
import { useWorkspaceStore } from "@/stores/workspaceStore";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Label } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { EmptyState, LoadingPanel, PageHeader } from "@/components/common/EmptyState";
import { StatusBadge } from "@/components/common/StatusBadge";

const TASK_TYPES = [
  { value: "footing_reinforcement_detail", label: "Footing Reinforcement Detailing" },
  { value: "beam_reinforcement_detail", label: "Beam / Girder Reinforcement Detailing" },
  { value: "column_reinforcement_detail", label: "Column / Pier Reinforcement Detailing" },
  { value: "deck_slab_reinforcement_detail", label: "Deck Slab Reinforcement Validation" },
  { value: "pile_cap_reinforcement_detail", label: "Pile Cap Reinforcement Validation" },
  { value: "bored_pile_reinforcement_detail", label: "Bored Pile Reinforcement Validation" },
  { value: "abutment_reinforcement_detail", label: "Abutment Reinforcement Validation" },
  { value: "staircase_reinforcement_detail", label: "Staircase Reinforcement Validation" },
  { value: "all_members_validation", label: "All Structural Members Validation" },
  { value: "architectural_plan_review", label: "Architectural Layout Review Only" },
];

export function ValidationPage() {
  const activeProjectId = useWorkspaceStore((s) => s.activeProjectId);
  const queryClient = useQueryClient();
  const [taskType, setTaskType] = React.useState("footing_reinforcement_detail");
  const [selectedMembers, setSelectedMembers] = React.useState<string[]>([]);
  const [confirmTypeByMember, setConfirmTypeByMember] = React.useState<Record<string, string>>({});

  const [memberId, setMemberId] = React.useState("F1");
  const [memberType, setMemberType] = React.useState("isolated_footing");
  const [fieldName, setFieldName] = React.useState("");
  const [fieldValue, setFieldValue] = React.useState("");
  const [unit, setUnit] = React.useState("mm");

  const { data: validation, isLoading } = useQuery({
    queryKey: ["validation", activeProjectId, taskType, selectedMembers],
    queryFn: () =>
      workflowService.getValidation(
        activeProjectId!,
        taskType,
        selectedMembers.length > 0 ? selectedMembers : undefined
      ),
    enabled: Boolean(activeProjectId),
  });

  const runValidationMutation = useMutation({
    mutationFn: () =>
      workflowService.validateProject(
        activeProjectId!,
        taskType,
        selectedMembers.length > 0 ? selectedMembers : undefined
      ),
    onSuccess: (res) => {
      queryClient.setQueryData(
        ["validation", activeProjectId, taskType, selectedMembers],
        res
      );
      toast.success(`Deterministic validation completed: ${res.overall_status}`);
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Validation failed");
    },
  });

  const confirmClassificationMutation = useMutation({
    mutationFn: ({ mId, mType }: { mId: string; mType: string }) =>
      workflowService.confirmMemberClassification(activeProjectId!, mId, {
        member_type: mType,
        notes: "Confirmed by engineer in Completeness & Validation",
      }),
    onSuccess: (updated) => {
      queryClient.invalidateQueries({ queryKey: ["validation", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["members-registry", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["cad-eligibility", activeProjectId] });
      toast.success(`Confirmed ${updated.member_id} as ${updated.member_type_label}`);
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Failed to confirm classification");
    },
  });

  const resolveConflictMutation = useMutation({
    mutationFn: ({
      selectedRecordId,
      rejectedRecordIds,
    }: {
      selectedRecordId: string;
      rejectedRecordIds: string[];
    }) =>
      workflowService.resolveConflict(activeProjectId!, {
        selected_record_id: selectedRecordId,
        rejected_record_ids: rejectedRecordIds,
        notes: "Resolved by engineer in Completeness & Validation",
      }),
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ["extractions", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["validation", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["cad-eligibility", activeProjectId] });
      runValidationMutation.mutate();
      toast.success(
        `Resolved conflict on ${res.member_id ?? "PROJECT"}.${res.field_name}`
      );
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Failed to resolve conflict");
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

  const approveAliasMutation = useMutation({
    mutationFn: ({
      memberId: srcId,
      targetMemberId,
      targetMemberType,
      sourceEvidence,
    }: {
      memberId: string;
      targetMemberId: string;
      targetMemberType?: string;
      sourceEvidence?: string;
    }) =>
      workflowService.approveMemberAlias(activeProjectId!, srcId, {
        target_member_id: targetMemberId,
        target_member_type: targetMemberType,
        source_evidence: sourceEvidence,
        notes: "Approved alias mapping in Completeness & Validation workspace",
      }),
    onSuccess: (updated) => {
      queryClient.invalidateQueries({ queryKey: ["validation", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["members-registry", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["cad-eligibility", activeProjectId] });
      toast.success(`Approved controlled alias mapping for ${updated.member_id}`);
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Failed to approve alias mapping");
    },
  });

  const exportPdfMutation = useMutation({
    mutationFn: () => workflowService.downloadCompleteAnalysisPdf(activeProjectId!, taskType),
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
              className="w-72"
              value={taskType}
              onChange={(e) => {
                setTaskType(e.target.value);
                setSelectedMembers([]);
              }}
            >
              {TASK_TYPES.map((t) => (
                <option key={t.value} value={t.value}>
                  {t.label}
                </option>
              ))}
            </Select>
            <Button
              size="sm"
              variant="outline"
              onClick={() => exportPdfMutation.mutate()}
              disabled={exportPdfMutation.isPending}
              title="Download complete PDF report including all records, conflicts, missing items, and member diagnostics"
            >
              <FileDown className="h-4 w-4" />
              {exportPdfMutation.isPending ? "Generating PDF..." : "Export Analysis PDF"}
            </Button>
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
                <CardTitle className="text-xs text-muted-foreground">Conflict Groups</CardTitle>
              </CardHeader>
              <CardContent>
                <div className="text-xl font-bold font-mono text-destructive">
                  {validation.conflict_count}
                </div>
                {(validation.project_conflict_groups_count !== undefined ||
                  validation.duplicate_evidence_count !== undefined) && (
                  <p className="mt-0.5 text-[11px] text-muted-foreground">
                    Project-wide: {validation.project_conflict_groups_count ?? validation.conflict_count}
                    {" • "}
                    Dup. ignored: {validation.duplicate_evidence_count ?? 0}
                  </p>
                )}
              </CardContent>
            </Card>
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-xs text-muted-foreground">Awaiting Review</CardTitle>
              </CardHeader>
              <CardContent>
                <div className="text-xl font-bold font-mono text-amber-600">
                  {validation.unverified_count}
                </div>
                {(validation.unverified_evidence_count !== undefined ||
                  validation.duplicate_evidence_count !== undefined) && (
                  <p className="mt-0.5 text-[11px] text-muted-foreground">
                    Evidence records: {validation.unverified_evidence_count ?? validation.unverified_count}
                    {" • "}
                    Dup. copies: {validation.duplicate_evidence_count ?? 0}
                  </p>
                )}
              </CardContent>
            </Card>
          </div>

          {(validation.members_needing_classification_review?.length ?? 0) > 0 && (
            <Card className="border-amber-200 dark:border-amber-900">
              <CardHeader className="pb-2">
                <CardTitle className="flex items-center gap-2 text-sm text-amber-900 dark:text-amber-200">
                  <AlertTriangle className="h-4 w-4 text-amber-600" />
                  Ambiguous or Unknown Member Classifications Requiring Human Review
                </CardTitle>
                <CardDescription>
                  These members could not proceed automatically because classification confidence is low or source evidence conflicts.
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-2 text-xs">
                {validation.members_needing_classification_review!.map((item) => {
                  const chosenType =
                    confirmTypeByMember[item.member_id] ||
                    (item.member_type !== "unknown" ? item.member_type : "isolated_footing");
                  return (
                    <div key={item.member_id} className="space-y-2 rounded-md border p-2.5">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2 font-mono font-semibold">
                          <span>
                            {item.member_id} — {item.member_type_label} ({Math.round(item.confidence * 100)}% conf)
                          </span>
                          {item.canonical_key && (
                            <Badge variant="outline" className="font-mono text-[10px]">
                              {item.canonical_key}
                            </Badge>
                          )}
                          {item.level && (
                            <Badge variant="secondary" className="text-[10px]">
                              Level: {item.level}
                            </Badge>
                          )}
                        </div>
                        <Badge variant="warning">Classification Review</Badge>
                      </div>
                      {item.review_reason && (
                        <p className="text-muted-foreground">{item.review_reason}</p>
                      )}
                      <div className="flex flex-wrap items-center gap-2 pt-1">
                        <Select
                          aria-label={`Assign type for ${item.member_id}`}
                          className="h-8 w-52 text-xs"
                          value={chosenType}
                          onChange={(e) =>
                            setConfirmTypeByMember((prev) => ({
                              ...prev,
                              [item.member_id]: e.target.value,
                            }))
                          }
                        >
                          <option value="isolated_footing">Footing (Isolated / Pad)</option>
                          <option value="deck_slab">Deck Slab</option>
                          <option value="longitudinal_girder">Longitudinal Girder</option>
                          <option value="beam">Beam</option>
                          <option value="cross_beam">Cross Beam</option>
                          <option value="column">Column</option>
                          <option value="pier">Pier / Pier Column</option>
                          <option value="pile_cap">Pile Cap</option>
                          <option value="bored_pile">Bored Pile</option>
                          <option value="abutment">Abutment</option>
                          <option value="staircase">Staircase</option>
                        </Select>
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          disabled={confirmClassificationMutation.isPending}
                          onClick={() =>
                            confirmClassificationMutation.mutate({
                              mId: item.member_id,
                              mType: chosenType,
                            })
                          }
                        >
                          Confirm Classification
                        </Button>
                      </div>
                    </div>
                  );
                })}
              </CardContent>
            </Card>
          )}

          {((validation.compatible_members?.length ?? 0) > 0 ||
            (validation.excluded_members?.length ?? 0) > 0) && (
            <div className="grid gap-6 lg:grid-cols-2">
              <Card>
                <CardHeader>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <CardTitle>
                        Compatible Members ({validation.compatible_members?.length ?? 0})
                      </CardTitle>
                      <CardDescription>
                        Evaluated using member-specific requirements for {taskType.replace(/_/g, " ")}
                      </CardDescription>
                    </div>
                    {selectedMembers.length > 0 && (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => setSelectedMembers([])}
                      >
                        Show All Compatible
                      </Button>
                    )}
                  </div>
                </CardHeader>
                <CardContent className="space-y-3 text-xs">
                  {!validation.compatible_members || validation.compatible_members.length === 0 ? (
                    <div className="rounded-md border border-amber-200 bg-amber-50/40 p-3 text-amber-900 dark:border-amber-900 dark:bg-amber-950/20 dark:text-amber-200">
                      No compatible members found for this task. See excluded members alongside to switch tasks or verify member classification.
                    </div>
                  ) : (
                    validation.compatible_members.map((m) => {
                      const isChecked = selectedMembers.includes(m.member_id);
                      return (
                        <div key={m.member_id} className="space-y-2 rounded-md border p-3">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <label className="flex cursor-pointer items-center gap-2 font-mono font-semibold">
                              <input
                                type="checkbox"
                                checked={isChecked}
                                onChange={(e) =>
                                  setSelectedMembers((prev) =>
                                    e.target.checked
                                      ? [...prev, m.member_id]
                                      : prev.filter((id) => id !== m.member_id)
                                  )
                                }
                                className="h-3.5 w-3.5 rounded border-input accent-primary"
                              />
                              <span>{m.member_id}</span>
                              <Badge variant="outline">{m.member_type_label}</Badge>
                              <span className="font-sans text-[11px] font-normal text-muted-foreground">
                                {Math.round(m.classification_confidence * 100)}% conf
                              </span>
                            </label>
                            {m.status && <StatusBadge status={m.status} />}
                          </div>

                          <div className="text-[11px] text-muted-foreground">
                            <span className="font-medium text-foreground">Applicable schema:</span>{" "}
                            {m.applicable_requirements.join(", ") || "None"}
                          </div>

                          {m.field_evidence_summary && Object.keys(m.field_evidence_summary).length > 0 ? (
                            <div className="flex flex-wrap gap-1.5">
                              {Object.entries(m.field_evidence_summary).map(([cfName, summary]) => {
                                const firstVal = m.extracted_values.find((ev) => ev.field_name === cfName);
                                const aliasesText =
                                  summary.original_field_names.length > 0
                                    ? `Aliases: ${summary.original_field_names.join(", ")}`
                                    : "";
                                return (
                                  <span
                                    key={cfName}
                                    title={`${aliasesText} | Sources: ${summary.sources.join("; ")} | Status: ${summary.status}`}
                                    className="inline-flex items-center gap-1 rounded bg-muted px-2 py-0.5 font-mono text-[11px]"
                                  >
                                    <span>
                                      {cfName}
                                      {firstVal ? `=${firstVal.value}${firstVal.unit ? ` ${firstVal.unit}` : ""}` : ""}
                                    </span>
                                    {summary.corroborated && (
                                      <span className="text-[10px] text-emerald-700 dark:text-emerald-400">
                                        ({summary.independent_source_count} src)
                                      </span>
                                    )}
                                    <span className="text-[10px] text-muted-foreground">
                                      [{summary.status}]
                                    </span>
                                  </span>
                                );
                              })}
                            </div>
                          ) : (
                            m.extracted_values.length > 0 && (
                              <div className="flex flex-wrap gap-1.5">
                                {m.extracted_values.map((ev) => (
                                  <span
                                    key={ev.record_id}
                                    title={`Source: ${ev.source_reference ?? "unknown"} (${ev.verification_status})`}
                                    className="inline-flex items-center gap-1 rounded bg-muted px-2 py-0.5 font-mono text-[11px]"
                                  >
                                    <span>
                                      {ev.field_name}={ev.value}
                                      {ev.unit ? ` ${ev.unit}` : ""}
                                    </span>
                                    <span className="text-[10px] text-muted-foreground">
                                      [{ev.verification_status}]
                                    </span>
                                  </span>
                                ))}
                              </div>
                            )
                          )}

                          {m.missing_fields.length > 0 && (
                            <div className="text-[11px] text-destructive">
                              Missing: {m.missing_fields.map((mf) => mf.field_name).join(", ")}
                            </div>
                          )}
                        </div>
                      );
                    })
                  )}
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle>
                    Excluded / Incompatible Members ({validation.excluded_members?.length ?? 0})
                  </CardTitle>
                  <CardDescription>
                    Incompatible member categories are not given unrelated task requirements; each explains its exclusion reason.
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-3 text-xs max-h-[28rem] overflow-y-auto">
                  {!validation.excluded_members || validation.excluded_members.length === 0 ? (
                    <p className="text-muted-foreground">No excluded members for this task.</p>
                  ) : (
                    validation.excluded_members.map((m) => (
                      <div key={m.member_id} className="space-y-2 rounded-md border p-3">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2 font-mono font-semibold">
                            <span>{m.member_id}</span>
                            <Badge variant="secondary">{m.member_type_label}</Badge>
                            <span className="font-sans text-[11px] font-normal text-muted-foreground">
                              {Math.round(m.classification_confidence * 100)}% conf
                            </span>
                          </div>
                          {m.applicable_task && m.applicable_task !== taskType && (
                            <Button
                              type="button"
                              size="sm"
                              variant="outline"
                              className="h-7 px-2 text-[11px]"
                              onClick={() => {
                                setTaskType(m.applicable_task!);
                                setSelectedMembers([m.member_id]);
                              }}
                            >
                              Validate {m.member_id} as {m.member_type_label}
                            </Button>
                          )}
                        </div>
                        <p className="flex items-start gap-1.5 text-[11px] text-amber-800 dark:text-amber-300">
                          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                          <span>{m.exclusion_reason}</span>
                        </p>
                        {m.applicable_requirements.length > 0 && (
                          <div className="text-[11px] text-muted-foreground">
                            <span className="font-medium text-foreground">
                              Member-specific schema ({m.member_type_label}):
                            </span>{" "}
                            {m.applicable_requirements.join(", ")}
                          </div>
                        )}
                        {m.conflicts.length > 0 && (
                          <div className="text-[11px] text-destructive">
                            Conflicts: {m.conflicts.map((c) => c.message).join(" | ")}
                          </div>
                        )}
                      </div>
                    ))
                  )}
                </CardContent>
              </Card>
            </div>
          )}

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
                {(validation.missing_field_explanations?.length ?? 0) > 0 && (
                  <div className="space-y-2 border-t pt-3">
                    <div className="text-xs font-semibold text-foreground">
                      Related Candidate Mappings ({validation.missing_field_explanations!.length})
                    </div>
                    <div className="space-y-1.5 max-h-60 overflow-y-auto">
                      {validation.missing_field_explanations!.slice(0, 12).map((mex, idx) => (
                        <div
                          key={`${mex.expected_member}-${mex.missing_field}-${mex.candidate_member}-${idx}`}
                          className="rounded border bg-muted/40 p-2 text-[11px]"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="font-mono font-semibold">
                              {mex.expected_member}.{mex.missing_field} → candidate{" "}
                              {mex.candidate_member} ({mex.candidate_value || "—"})
                            </span>
                            <Badge variant="outline">{mex.mapping_status}</Badge>
                          </div>
                          <p className="mt-0.5 text-muted-foreground">{mex.reason_not_accepted}</p>
                          <div className="mt-1 flex flex-wrap items-center justify-between gap-2">
                            <span className="font-mono text-[10px] text-muted-foreground">
                              Source: {mex.candidate_source || "project_schedule"}
                            </span>
                            {mex.can_approve_alias && (
                              <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                className="h-6 px-2 text-[10px]"
                                disabled={approveAliasMutation.isPending}
                                onClick={() =>
                                  approveAliasMutation.mutate({
                                    memberId: mex.expected_member,
                                    targetMemberId: mex.candidate_member,
                                    targetMemberType: mex.candidate_member_type,
                                    sourceEvidence: mex.candidate_source,
                                  })
                                }
                              >
                                Approve Alias Mapping
                              </Button>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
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
                  validation.validation_results.map((res) => {
                    const conflictGroup = (
                      res.details as {
                        group?: {
                          canonical_member_key?: string | null;
                          reinforcement_position?: string | null;
                          reinforcement_zone?: string | null;
                          level?: string | null;
                        };
                      } | null
                    )?.group;
                    const conflictValues = Array.isArray(
                      (res.details as { values?: unknown } | null)?.values
                    )
                      ? ((res.details as {
                          values: Array<{
                            record_id?: string;
                            value?: string;
                            unit?: string | null;
                            source?: string | null;
                            revision?: string | null;
                            reinforcement_position?: string | null;
                            reinforcement_zone?: string | null;
                          }>;
                        }).values ?? [])
                      : [];
                    return (
                      <div
                        key={res.id}
                        className="flex flex-col gap-2 rounded-md border p-3 text-xs"
                      >
                        <div className="flex items-start justify-between gap-3">
                          <div>
                            <div className="flex flex-wrap items-center gap-1.5 font-mono font-semibold">
                              {res.status === "failed" || res.status === "conflict" ? (
                                <AlertOctagon className="h-3.5 w-3.5 text-destructive" />
                              ) : (
                                <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
                              )}
                              <span>{res.rule_code}</span>
                              {res.member_id && <span>({res.member_id})</span>}
                              {conflictGroup?.reinforcement_position && (
                                <Badge variant="secondary" className="text-[10px]">
                                  Pos: {conflictGroup.reinforcement_position}
                                </Badge>
                              )}
                              {conflictGroup?.reinforcement_zone && (
                                <Badge variant="secondary" className="text-[10px]">
                                  Zone: {conflictGroup.reinforcement_zone}
                                </Badge>
                              )}
                              {conflictGroup?.level && (
                                <Badge variant="outline" className="text-[10px]">
                                  Level: {conflictGroup.level}
                                </Badge>
                              )}
                            </div>
                            <p className="mt-1 text-muted-foreground">{res.message}</p>
                          </div>
                          <StatusBadge status={res.status} />
                        </div>
                        {res.status === "conflict" && conflictValues.length > 0 && (
                          <div className="flex flex-wrap gap-1.5 border-t pt-2">
                            {conflictValues.map((cv) => {
                              if (!cv.record_id) return null;
                              const otherIds = conflictValues
                                .map((o) => o.record_id)
                                .filter(
                                  (id): id is string => Boolean(id && id !== cv.record_id)
                                );
                              return (
                                <Button
                                  key={cv.record_id}
                                  type="button"
                                  size="sm"
                                  variant="outline"
                                  className="h-7 px-2 text-[11px]"
                                  disabled={resolveConflictMutation.isPending}
                                  onClick={() =>
                                    resolveConflictMutation.mutate({
                                      selectedRecordId: cv.record_id!,
                                      rejectedRecordIds: otherIds,
                                    })
                                  }
                                >
                                  Keep {cv.value} {cv.unit ?? ""} ({cv.source ?? "source"})
                                </Button>
                              );
                            })}
                          </div>
                        )}
                      </div>
                    );
                  })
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
                    <option value="isolated_footing">Footing (Isolated / Pad)</option>
                    <option value="deck_slab">Deck Slab</option>
                    <option value="longitudinal_girder">Longitudinal Girder</option>
                    <option value="beam">Beam</option>
                    <option value="cross_beam">Cross Beam</option>
                    <option value="column">Column</option>
                    <option value="pier">Pier / Pier Column</option>
                    <option value="pile_cap">Pile Cap</option>
                    <option value="bored_pile">Bored Pile</option>
                    <option value="abutment">Abutment</option>
                  </Select>
                </div>
                <div className="space-y-1">
                  <Label htmlFor="manual-field-name">Field Name</Label>
                  <Input
                    id="manual-field-name"
                    placeholder={
                      taskType === "column_reinforcement_detail"
                        ? "e.g. width, depth, longitudinal_bar_diameter"
                        : "e.g. width, bottom_bar_diameter"
                    }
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
