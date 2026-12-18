import React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Compass, Download, ShieldAlert, Cpu, Eye, CheckCircle2 } from "lucide-react";
import { toast } from "sonner";
import { cadService, documentService, workflowService } from "@/services/projectService";
import { useWorkspaceStore } from "@/stores/workspaceStore";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { EmptyState, LoadingPanel, PageHeader } from "@/components/common/EmptyState";
import { StatusBadge } from "@/components/common/StatusBadge";
import { DxfPreviewViewer } from "@/components/common/DxfPreviewViewer";
import type { GeneratedDrawing } from "@/types/api";

export function CadGenerationPage() {
  const activeProjectId = useWorkspaceStore((s) => s.activeProjectId);
  const queryClient = useQueryClient();
  const navigate = useNavigate();

  const [memberId, setMemberId] = React.useState("");
  const [drawingType, setDrawingType] = React.useState("footing_reinforcement_detail");
  const [units, setUnits] = React.useState("mm");
  const [layerStandard, setLayerStandard] = React.useState("AIA_STRUCTURAL");
  const [scale, setScale] = React.useState("1:25");
  const [selectedDrawing, setSelectedDrawing] = React.useState<GeneratedDrawing | null>(null);
  const [inspectTab, setInspectTab] = React.useState<"preview" | "ir" | "bbs">("preview");

  const { data: membersRegistry = [] } = useQuery({
    queryKey: ["members-registry", activeProjectId],
    queryFn: () => workflowService.listMembers(activeProjectId!),
    enabled: Boolean(activeProjectId),
  });

  const { data: extractionsPage } = useQuery({
    queryKey: ["extractions", activeProjectId, "member-lookup"],
    queryFn: () => documentService.listProjectExtractions(activeProjectId!, { page: 1, page_size: 100 }),
    enabled: Boolean(activeProjectId) && membersRegistry.length === 0,
  });

  const extractions = extractionsPage?.items ?? [];

  const { data: drawings = [], isLoading } = useQuery({
    queryKey: ["generations", activeProjectId],
    queryFn: () => cadService.listProjectDrawings(activeProjectId!),
    enabled: Boolean(activeProjectId),
  });

  const { data: bbsPage } = useQuery({
    queryKey: ["bbs", activeProjectId, selectedDrawing?.member_id ?? "all"],
    queryFn: () =>
      cadService.listBbs(activeProjectId!, {
        page: 1,
        page_size: 100,
        member_id: selectedDrawing?.member_id,
      }),
    enabled: Boolean(activeProjectId),
  });

  const bbsRows = bbsPage?.items ?? [];

  const { data: eligibility } = useQuery({
    queryKey: ["cad-eligibility", activeProjectId, memberId, drawingType],
    queryFn: () => cadService.getMemberEligibility(activeProjectId!, memberId, drawingType),
    enabled: Boolean(activeProjectId && memberId),
  });

  const { data: previewData, isLoading: previewLoading } = useQuery({
    queryKey: ["dxf-preview", selectedDrawing?.id],
    queryFn: () => cadService.getPreview(selectedDrawing!.id),
    enabled: Boolean(selectedDrawing && inspectTab === "preview"),
  });

  const availableMembers = React.useMemo(() => {
    const scopePattern = /^(DEFAULT|PROJECT|UNSPECIFIED|SPAN[\s\-_]*\d+|SCOPE:|GROUP:|RELATIONSHIP:)/i;
    const archIds = new Set(
      extractions
        .filter((e) => e.member_type === "architectural_element" && e.member_id)
        .map((e) => e.member_id!.trim().toUpperCase())
    );
    const fromRegistry = membersRegistry
      .filter((m) => m.member_type !== "architectural_element")
      .map((m) => m.member_id);
    const fromExtractions = extractions
      .map((e) => e.member_id)
      .filter(
        (id): id is string =>
          Boolean(id && !scopePattern.test(id.trim()) && !archIds.has(id.trim().toUpperCase()))
      );
    return Array.from(new Set([...fromRegistry, ...fromExtractions]));
  }, [membersRegistry, extractions]);

  React.useEffect(() => {
    if (availableMembers.length > 0 && (!memberId || !availableMembers.includes(memberId))) {
      setMemberId(availableMembers[0]);
    } else if (availableMembers.length === 0 && memberId) {
      setMemberId("");
    }
  }, [availableMembers, memberId]);

  const generateMutation = useMutation({
    mutationFn: () =>
      cadService.generate(activeProjectId!, {
        member_id: memberId,
        drawing_type: drawingType,
        units,
        layer_standard: layerStandard,
        scale,
      }),
    onSuccess: (created) => {
      queryClient.invalidateQueries({ queryKey: ["generations", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["reviews", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["bbs", activeProjectId] });
      queryClient.invalidateQueries({ queryKey: ["cad-eligibility", activeProjectId] });
      setSelectedDrawing(created);
      setInspectTab("preview");
      toast.success("DXF drawing generated and queued for engineer approval");
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "CAD generation blocked");
    },
  });

  if (!activeProjectId) {
    return (
      <EmptyState
        icon={Compass}
        title="No active project selected"
        description="Select a project with validated structural inputs to generate DXF drawings."
      />
    );
  }

  const hasExplicitEligibility = Boolean(
    eligibility && typeof eligibility === "object" && "status" in eligibility
  );
  const memberBbs = selectedDrawing
    ? bbsRows.filter((b) => b.member_id.toUpperCase() === selectedDrawing.member_id.toUpperCase())
    : [];

  return (
    <div className="space-y-6">
      <PageHeader
        title="CAD Generation Engine (DXF)"
        description="Generates independently verifiable DXF drawings from validated structured IR. Generated outputs remain pending_review until approved by an engineer."
      />

      {hasExplicitEligibility && eligibility && (
        <Card
          className={
            eligibility.eligible
              ? "border-emerald-200 dark:border-emerald-900"
              : "border-amber-200 dark:border-amber-900"
          }
        >
          <CardHeader className="pb-2 flex flex-row items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              {eligibility.eligible ? (
                <CheckCircle2 className="h-4 w-4 text-emerald-600" />
              ) : (
                <ShieldAlert className="h-4 w-4 text-amber-600" />
              )}
              <CardTitle className="text-sm">
                CAD Eligibility Gate — Member {eligibility.member_id} (
                {eligibility.drawing_type.replace(/_/g, " ")})
                {eligibility.member_type && eligibility.member_type !== "unknown" && (
                  <span className="ml-2 text-xs font-normal text-muted-foreground">
                    [{eligibility.member_type.replace(/_/g, " ")}
                    {typeof eligibility.classification_confidence === "number"
                      ? ` • ${Math.round(eligibility.classification_confidence * 100)}% conf`
                      : ""}
                    ]
                  </span>
                )}
              </CardTitle>
            </div>
            <div className="flex items-center gap-2">
              {eligibility.eligibility_code && (
                <Badge variant={eligibility.eligible ? "success" : "warning"}>
                  {eligibility.eligibility_code.replace(/_/g, " ")}
                </Badge>
              )}
              <StatusBadge status={eligibility.status} />
            </div>
          </CardHeader>
          <CardContent className="space-y-2 text-xs">
            {eligibility.eligible ? (
              <p className="text-emerald-800 dark:text-emerald-300">
                All mandatory inputs are verified and deterministic rules passed. Ready to generate DXF
                {eligibility.source_documents.length > 0
                  ? ` (sources: ${eligibility.source_documents.join(", ")})`
                  : ""}.
              </p>
            ) : (
              <div className="space-y-2">
                <ul className="list-disc space-y-0.5 pl-4 text-amber-900 dark:text-amber-200">
                  {eligibility.reasons.map((reason, idx) => (
                    <li key={idx}>{reason}</li>
                  ))}
                </ul>
                {eligibility.unit_errors && eligibility.unit_errors.length > 0 && (
                  <div className="rounded border border-destructive/40 bg-destructive/5 p-2 text-[11px] text-destructive">
                    Unit errors: {eligibility.unit_errors.map((u) => u.message).join(" | ")}
                  </div>
                )}
                {eligibility.missing_source_documents && eligibility.missing_source_documents.length > 0 && (
                  <div className="rounded border border-amber-300 bg-amber-50/40 p-2 text-[11px] text-amber-900 dark:bg-amber-950/20 dark:text-amber-200">
                    Source gaps: {eligibility.missing_source_documents.map((s) => s.message).join(" | ")}
                  </div>
                )}
                {eligibility.field_provenance && eligibility.field_provenance.length > 0 && (
                  <div className="rounded border bg-muted/30 p-2 text-[11px]">
                    <div className="mb-1 font-semibold text-foreground">
                      Member Field Provenance ({eligibility.field_provenance.length})
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {eligibility.field_provenance.map((fp) => (
                        <span
                          key={fp.record_id}
                          title={`Source: ${fp.source_reference ?? "none"} | Orig: ${fp.original_text ?? ""}`}
                          className="inline-flex items-center gap-1 rounded border bg-background px-1.5 py-0.5 font-mono"
                        >
                          <span>
                            {fp.field_name}={fp.value}
                            {fp.unit ? ` ${fp.unit}` : ""}
                            {fp.normalized_mm !== null && fp.unit && fp.unit !== "mm"
                              ? ` (${fp.normalized_mm} mm)`
                              : ""}
                          </span>
                          <span className="text-[10px] text-muted-foreground">
                            [{fp.verification_status}]
                          </span>
                        </span>
                      ))}
                    </div>
                  </div>
                )}
                <div className="flex flex-wrap gap-2 pt-1">
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    onClick={() => navigate("/validation")}
                  >
                    Supply / Validate in Completeness
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    onClick={() => navigate("/analysis")}
                  >
                    Verify Records in Document Analysis
                  </Button>
                </div>
              </div>
            )}
          </CardContent>
        </Card>
      )}

      <div className="grid gap-6 lg:grid-cols-3">
        <Card className="lg:col-span-1">
          <CardHeader>
            <CardTitle>Generation Configuration</CardTitle>
            <CardDescription>
              Native DXF generation via modular geometry &amp; layer engine. AutoCAD .NET plugin port ready for future integration.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="space-y-1.5">
              <Label htmlFor="cad-member">Structural Member</Label>
              <Select
                id="cad-member"
                value={memberId}
                disabled={availableMembers.length === 0}
                onChange={(e) => setMemberId(e.target.value)}
              >
                {availableMembers.length === 0 ? (
                  <option value="">No registered members in project</option>
                ) : (
                  availableMembers.map((id) => {
                    const reg = membersRegistry.find(
                      (m) => m.member_id.toUpperCase() === id.toUpperCase()
                    );
                    const suffix = reg
                      ? ` (${reg.member_type_label}${reg.member_type === "staircase" ? " — CAD unsupported" : ""})`
                      : "";
                    return (
                      <option key={id} value={id}>
                        {id}
                        {suffix}
                      </option>
                    );
                  })
                )}
              </Select>
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="cad-drawing-type">Drawing Type</Label>
              <Select
                id="cad-drawing-type"
                value={drawingType}
                onChange={(e) => setDrawingType(e.target.value)}
              >
                <option value="footing_reinforcement_detail">Footing Reinforcement Detail</option>
                <option value="beam_reinforcement_detail">Beam Reinforcement Detail</option>
                <option value="column_reinforcement_detail">Column Reinforcement Detail</option>
              </Select>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <Label htmlFor="cad-units">Units</Label>
                <Select
                  id="cad-units"
                  value={units}
                  onChange={(e) => setUnits(e.target.value)}
                >
                  <option value="mm">mm</option>
                  <option value="m">m</option>
                  <option value="in">in</option>
                  <option value="ft">ft</option>
                </Select>
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="cad-scale">Scale</Label>
                <Select
                  id="cad-scale"
                  value={scale}
                  onChange={(e) => setScale(e.target.value)}
                >
                  <option value="1:20">1:20</option>
                  <option value="1:25">1:25</option>
                  <option value="1:50">1:50</option>
                </Select>
              </div>
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="cad-layers">Layer Standard</Label>
              <Select
                id="cad-layers"
                value={layerStandard}
                onChange={(e) => setLayerStandard(e.target.value)}
              >
                <option value="AIA_STRUCTURAL">AIA Structural Standard</option>
                <option value="ISO_13567">ISO 13567</option>
                <option value="BS_1192">BS 1192</option>
              </Select>
            </div>

            <div className="rounded-md border bg-muted/40 p-3 text-[11px] text-muted-foreground">
              <div className="flex items-center gap-1.5 font-semibold text-foreground">
                <ShieldAlert className="h-3.5 w-3.5 text-amber-600" />
                Output Scope Notice
              </div>
              <p className="mt-1">
                Outputs are produced in verifiable <strong>.dxf</strong> format. Direct binary .dwg emission is intentionally disabled until connected to a certified AutoCAD .NET plugin or ODA converter.
              </p>
            </div>

            <Button
              className="w-full"
              onClick={() => generateMutation.mutate()}
              disabled={
                !memberId ||
                generateMutation.isPending ||
                (hasExplicitEligibility && eligibility?.eligible === false)
              }
            >
              <Cpu className="h-4 w-4" />
              {generateMutation.isPending ? "Generating DXF..." : "Generate DXF Output"}
            </Button>
          </CardContent>
        </Card>

        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>Generated CAD Drawings</CardTitle>
            <CardDescription>
              Preview DXF geometry with layer toggles, inspect validated Intermediate Representation (IR), review linked BBS, and download files.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {isLoading ? (
              <LoadingPanel label="Loading generated drawings..." />
            ) : drawings.length === 0 ? (
              <p className="py-8 text-center text-xs text-muted-foreground">
                No DXF drawings generated for this project yet.
              </p>
            ) : (
              <div className="space-y-3">
                {drawings.map((d) => (
                  <div
                    key={d.id}
                    className="flex flex-col justify-between gap-3 rounded-md border p-3 sm:flex-row sm:items-center"
                  >
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="font-mono text-sm font-semibold">{d.file_name}</span>
                        <StatusBadge status={d.approval_status} />
                      </div>
                      <div className="mt-1 text-xs text-muted-foreground">
                        Member {d.member_id} • {d.drawing_type.replace(/_/g, " ")} • Units: {d.units}
                      </div>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => {
                          setSelectedDrawing(d);
                          setInspectTab("preview");
                        }}
                      >
                        <Eye className="h-3.5 w-3.5" />
                        Preview DXF
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => {
                          setSelectedDrawing(d);
                          setInspectTab("ir");
                        }}
                      >
                        Inspect IR
                      </Button>
                      <Button
                        size="sm"
                        onClick={() => cadService.downloadDxf(d.id, d.file_name)}
                      >
                        <Download className="h-3.5 w-3.5" />
                        Download DXF
                      </Button>
                    </div>
                  </div>
                ))}
              </div>
            )}

            {selectedDrawing && (
              <div className="space-y-3 border-t pt-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Button
                      size="sm"
                      variant={inspectTab === "preview" ? "default" : "outline"}
                      onClick={() => setInspectTab("preview")}
                    >
                      DXF Preview
                    </Button>
                    <Button
                      size="sm"
                      variant={inspectTab === "ir" ? "default" : "outline"}
                      onClick={() => setInspectTab("ir")}
                    >
                      IR &amp; Report
                    </Button>
                    <Button
                      size="sm"
                      variant={inspectTab === "bbs" ? "default" : "outline"}
                      onClick={() => setInspectTab("bbs")}
                    >
                      Linked BBS ({memberBbs.length})
                    </Button>
                  </div>
                  <Button size="sm" variant="ghost" onClick={() => setSelectedDrawing(null)}>
                    Close
                  </Button>
                </div>

                {inspectTab === "preview" ? (
                  previewLoading ? (
                    <LoadingPanel label="Rendering DXF preview..." />
                  ) : previewData && "primitives" in previewData ? (
                    <DxfPreviewViewer preview={previewData} filename={selectedDrawing.file_name} />
                  ) : (
                    <p className="py-4 text-center text-xs text-muted-foreground">
                      DXF preview unavailable. Download the file to inspect in AutoCAD or QCAD.
                    </p>
                  )
                ) : inspectTab === "bbs" ? (
                  memberBbs.length === 0 ? (
                    <p className="py-4 text-center text-xs text-muted-foreground">
                      No linked BBS rows recorded for {selectedDrawing.member_id}.
                    </p>
                  ) : (
                    <div className="overflow-auto rounded-md border">
                      <table className="w-full text-xs">
                        <thead className="bg-muted/40 text-left">
                          <tr>
                            <th className="p-2">Bar Mark</th>
                            <th className="p-2">Dia</th>
                            <th className="p-2">Qty</th>
                            <th className="p-2">Cut Length</th>
                            <th className="p-2">Shape</th>
                            <th className="p-2">Weight</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y font-mono">
                          {memberBbs.map((row) => (
                            <tr key={row.id}>
                              <td className="p-2">{row.bar_mark}</td>
                              <td className="p-2">T{row.bar_diameter_mm}</td>
                              <td className="p-2">{row.quantity}</td>
                              <td className="p-2">{row.cut_length_mm} mm</td>
                              <td className="p-2">{row.shape_code}</td>
                              <td className="p-2">{row.total_weight_kg.toFixed(2)} kg</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )
                ) : (
                  <pre className="max-h-72 overflow-auto rounded-md bg-muted p-3 font-mono text-xs">
                    {JSON.stringify(
                      {
                        ir_payload: selectedDrawing.ir_payload,
                        validation_report: selectedDrawing.validation_report,
                      },
                      null,
                      2
                    )}
                  </pre>
                )}
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
