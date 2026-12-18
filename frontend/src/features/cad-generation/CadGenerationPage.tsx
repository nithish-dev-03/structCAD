import React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Compass, Download, ShieldAlert, Cpu } from "lucide-react";
import { toast } from "sonner";
import { cadService, documentService } from "@/services/projectService";
import { useWorkspaceStore } from "@/stores/workspaceStore";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { EmptyState, LoadingPanel, PageHeader } from "@/components/common/EmptyState";
import { StatusBadge } from "@/components/common/StatusBadge";
import type { GeneratedDrawing } from "@/types/api";

export function CadGenerationPage() {
  const activeProjectId = useWorkspaceStore((s) => s.activeProjectId);
  const queryClient = useQueryClient();

  const [memberId, setMemberId] = React.useState("F1");
  const [drawingType, setDrawingType] = React.useState("footing_reinforcement_detail");
  const [units, setUnits] = React.useState("mm");
  const [layerStandard, setLayerStandard] = React.useState("AIA_STRUCTURAL");
  const [scale, setScale] = React.useState("1:25");
  const [selectedDrawing, setSelectedDrawing] = React.useState<GeneratedDrawing | null>(null);

  const { data: extractions = [] } = useQuery({
    queryKey: ["extractions", activeProjectId],
    queryFn: () => documentService.listProjectExtractions(activeProjectId!),
    enabled: Boolean(activeProjectId),
  });

  const { data: drawings = [], isLoading } = useQuery({
    queryKey: ["generations", activeProjectId],
    queryFn: () => cadService.listProjectDrawings(activeProjectId!),
    enabled: Boolean(activeProjectId),
  });

  const availableMembers = React.useMemo(() => {
    const ids = Array.from(
      new Set(extractions.map((e) => e.member_id).filter((id): id is string => Boolean(id)))
    );
    return ids.length > 0 ? ids : ["F1"];
  }, [extractions]);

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
      setSelectedDrawing(created);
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

  return (
    <div className="space-y-6">
      <PageHeader
        title="CAD Generation Engine (DXF)"
        description="Generates independently verifiable DXF drawings from validated structured IR. Generated outputs remain pending_review until approved by an engineer."
      />

      <div className="grid gap-6 lg:grid-cols-3">
        <Card className="lg:col-span-1">
          <CardHeader>
            <CardTitle>Generation Configuration</CardTitle>
            <CardDescription>
              Native DXF generation via modular geometry & layer engine. AutoCAD .NET plugin port ready for future integration.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="space-y-1.5">
              <Label htmlFor="cad-member">Structural Member</Label>
              <Select
                id="cad-member"
                value={memberId}
                onChange={(e) => setMemberId(e.target.value)}
              >
                {availableMembers.map((id) => (
                  <option key={id} value={id}>
                    {id}
                  </option>
                ))}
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
              disabled={generateMutation.isPending}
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
              Inspect validated Intermediate Representation (IR), DXF entity verification report, and download files.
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
                    <div className="flex gap-2">
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => setSelectedDrawing(d)}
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
              <div className="space-y-2 border-t pt-4">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold">
                    CAD Intermediate Representation & Verification Report ({selectedDrawing.file_name})
                  </span>
                  <Button size="sm" variant="ghost" onClick={() => setSelectedDrawing(null)}>
                    Close
                  </Button>
                </div>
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
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
