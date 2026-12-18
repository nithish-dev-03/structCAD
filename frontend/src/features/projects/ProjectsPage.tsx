import React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FolderKanban, Plus, Trash2, Edit3, ArrowRight } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { projectService } from "@/services/projectService";
import { useWorkspaceStore } from "@/stores/workspaceStore";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Label, Textarea } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { EmptyState, LoadingPanel, PageHeader } from "@/components/common/EmptyState";
import { StatusBadge } from "@/components/common/StatusBadge";
import { formatDateTime } from "@/lib/utils";
import type { Project } from "@/types/api";

export function ProjectsPage() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const { activeProjectId, setActiveProjectId } = useWorkspaceStore();

  const [showForm, setShowForm] = React.useState(false);
  const [editing, setEditing] = React.useState<Project | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = React.useState<string | null>(null);

  const [name, setName] = React.useState("");
  const [code, setCode] = React.useState("");
  const [clientName, setClientName] = React.useState("");
  const [designStandard, setDesignStandard] = React.useState("IS 456:2000");
  const [defaultUnits, setDefaultUnits] = React.useState<"mm" | "m" | "in" | "ft">("mm");
  const [description, setDescription] = React.useState("");

  const { data: projects = [], isLoading } = useQuery({
    queryKey: ["projects"],
    queryFn: projectService.list,
  });

  const resetForm = () => {
    setName("");
    setCode("");
    setClientName("");
    setDesignStandard("IS 456:2000");
    setDefaultUnits("mm");
    setDescription("");
    setEditing(null);
    setShowForm(false);
  };

  const openEdit = (p: Project) => {
    setEditing(p);
    setName(p.name);
    setCode(p.code);
    setClientName(p.client_name ?? "");
    setDesignStandard(p.design_standard);
    setDefaultUnits(p.default_units);
    setDescription(p.description ?? "");
    setShowForm(true);
  };

  const saveMutation = useMutation({
    mutationFn: async () => {
      if (editing) {
        return projectService.update(editing.id, {
          name,
          code,
          client_name: clientName || undefined,
          design_standard: designStandard,
          default_units: defaultUnits,
          description: description || undefined,
        });
      }
      return projectService.create({
        name,
        code,
        client_name: clientName || undefined,
        design_standard: designStandard,
        default_units: defaultUnits,
        description: description || undefined,
      });
    },
    onSuccess: (saved) => {
      queryClient.invalidateQueries({ queryKey: ["projects"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard-summary"] });
      setActiveProjectId(saved.id);
      toast.success(editing ? "Project updated" : "Project created");
      resetForm();
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Failed to save project");
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => projectService.remove(id),
    onSuccess: (_, deletedId) => {
      queryClient.invalidateQueries({ queryKey: ["projects"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard-summary"] });
      if (activeProjectId === deletedId) setActiveProjectId(null);
      setConfirmDeleteId(null);
      toast.success("Project deleted");
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : "Failed to delete project");
    },
  });

  if (isLoading) return <LoadingPanel label="Loading projects..." />;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Structural Engineering Projects"
        description="Each project maintains isolated documents, extraction provenance, validation state, and CAD outputs."
        actions={
          <Button size="sm" onClick={() => { resetForm(); setShowForm(true); }}>
            <Plus className="h-4 w-4" />
            New Project
          </Button>
        }
      />

      {showForm && (
        <Card>
          <CardHeader>
            <CardTitle>{editing ? "Edit Project" : "Create Structural Project"}</CardTitle>
            <CardDescription>
              Configure design code, units, and project identifier.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                saveMutation.mutate();
              }}
              className="grid gap-4 sm:grid-cols-2"
            >
              <div className="space-y-1.5">
                <Label htmlFor="project-name">Project Name</Label>
                <Input
                  id="project-name"
                  required
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Commercial Tower Foundation Package"
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="project-code">Project Code</Label>
                <Input
                  id="project-code"
                  required
                  value={code}
                  onChange={(e) => setCode(e.target.value)}
                  placeholder="STR-2026-01"
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="client-name">Client / Organization</Label>
                <Input
                  id="client-name"
                  value={clientName}
                  onChange={(e) => setClientName(e.target.value)}
                  placeholder="Optional"
                />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div className="space-y-1.5">
                  <Label htmlFor="design-standard">Design Standard</Label>
                  <Select
                    id="design-standard"
                    value={designStandard}
                    onChange={(e) => setDesignStandard(e.target.value)}
                  >
                    <option value="IS 456:2000">IS 456:2000</option>
                    <option value="ACI 318-19">ACI 318-19</option>
                    <option value="Eurocode 2">Eurocode 2</option>
                    <option value="BS 8110">BS 8110</option>
                  </Select>
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="default-units">Default Units</Label>
                  <Select
                    id="default-units"
                    value={defaultUnits}
                    onChange={(e) =>
                      setDefaultUnits(e.target.value as "mm" | "m" | "in" | "ft")
                    }
                  >
                    <option value="mm">mm</option>
                    <option value="m">m</option>
                    <option value="in">in</option>
                    <option value="ft">ft</option>
                  </Select>
                </div>
              </div>
              <div className="space-y-1.5 sm:col-span-2">
                <Label htmlFor="description">Scope Notes</Label>
                <Textarea
                  id="description"
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="Structural members covered, site constraints, or drawing package notes..."
                />
              </div>
              <div className="flex justify-end gap-2 sm:col-span-2">
                <Button type="button" variant="outline" onClick={resetForm}>
                  Cancel
                </Button>
                <Button type="submit" disabled={saveMutation.isPending}>
                  {saveMutation.isPending ? "Saving..." : editing ? "Save Changes" : "Create Project"}
                </Button>
              </div>
            </form>
          </CardContent>
        </Card>
      )}

      {projects.length === 0 ? (
        <EmptyState
          icon={FolderKanban}
          title="No structural projects created"
          description="Create a project to upload drawings, schedules, and specifications."
          action={
            <Button size="sm" onClick={() => setShowForm(true)}>
              <Plus className="h-4 w-4" />
              Create First Project
            </Button>
          }
        />
      ) : (
        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
          {projects.map((p) => (
            <Card
              key={p.id}
              className={
                activeProjectId === p.id ? "border-primary ring-1 ring-primary" : ""
              }
            >
              <CardHeader className="pb-3">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="font-mono text-xs text-muted-foreground">{p.code}</div>
                    <CardTitle className="mt-1">{p.name}</CardTitle>
                  </div>
                  <StatusBadge status={p.status} />
                </div>
                <CardDescription className="line-clamp-2">
                  {p.description || "No scope description provided."}
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-3 text-xs">
                <div className="grid grid-cols-2 gap-2 rounded-md bg-muted/50 p-2.5">
                  <div>
                    <span className="text-muted-foreground">Standard:</span>{" "}
                    <span className="font-medium">{p.design_standard}</span>
                  </div>
                  <div>
                    <span className="text-muted-foreground">Units:</span>{" "}
                    <span className="font-mono font-medium">{p.default_units}</span>
                  </div>
                  <div>
                    <span className="text-muted-foreground">Documents:</span>{" "}
                    <span className="font-mono font-medium">{p.document_count ?? 0}</span>
                  </div>
                  <div>
                    <span className="text-muted-foreground">CAD Outputs:</span>{" "}
                    <span className="font-mono font-medium">{p.generation_count ?? 0}</span>
                  </div>
                </div>
                <div className="text-[11px] text-muted-foreground">
                  Updated {formatDateTime(p.updated_at)}
                </div>

                {confirmDeleteId === p.id ? (
                  <div className="flex items-center justify-between rounded border border-destructive/40 bg-destructive/5 p-2">
                    <span className="text-destructive font-medium">Confirm delete?</span>
                    <div className="flex gap-1.5">
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={deleteMutation.isPending}
                        onClick={() => setConfirmDeleteId(null)}
                      >
                        Cancel
                      </Button>
                      <Button
                        size="sm"
                        variant="destructive"
                        disabled={deleteMutation.isPending}
                        onClick={() => deleteMutation.mutate(p.id)}
                      >
                        {deleteMutation.isPending ? "Deleting..." : "Delete"}
                      </Button>
                    </div>
                  </div>
                ) : (
                  <div className="flex items-center justify-between pt-1">
                    <div className="flex gap-1">
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => openEdit(p)}
                        aria-label={`Edit ${p.name}`}
                      >
                        <Edit3 className="h-3.5 w-3.5" />
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => setConfirmDeleteId(p.id)}
                        aria-label={`Delete ${p.name}`}
                      >
                        <Trash2 className="h-3.5 w-3.5 text-destructive" />
                      </Button>
                    </div>
                    <Button
                      size="sm"
                      variant={activeProjectId === p.id ? "default" : "outline"}
                      onClick={() => {
                        setActiveProjectId(p.id);
                        navigate("/documents");
                      }}
                    >
                      Open Workspace
                      <ArrowRight className="h-3.5 w-3.5" />
                    </Button>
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
