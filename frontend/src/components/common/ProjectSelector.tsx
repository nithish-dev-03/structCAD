import React from "react";
import { useQuery } from "@tanstack/react-query";
import { projectService } from "@/services/projectService";
import { useWorkspaceStore } from "@/stores/workspaceStore";
import { Select } from "@/components/ui/select";

export function ProjectSelector() {
  const { activeProjectId, setActiveProjectId } = useWorkspaceStore();
  const { data: projects = [] } = useQuery({
    queryKey: ["projects"],
    queryFn: projectService.list,
  });

  React.useEffect(() => {
    if (!activeProjectId && projects.length > 0) {
      setActiveProjectId(projects[0].id);
    }
  }, [activeProjectId, projects, setActiveProjectId]);

  if (projects.length === 0) {
    return (
      <span className="rounded-md border bg-muted/50 px-3 py-1.5 text-xs text-muted-foreground">
        No projects yet
      </span>
    );
  }

  return (
    <div className="flex items-center gap-2">
      <span className="hidden text-xs font-medium text-muted-foreground md:inline">
        Active Project:
      </span>
      <Select
        aria-label="Active Project"
        className="h-8 w-52 text-xs"
        value={activeProjectId ?? ""}
        onChange={(e) => setActiveProjectId(e.target.value || null)}
      >
        {projects.map((p) => (
          <option key={p.id} value={p.id}>
            {p.code} — {p.name}
          </option>
        ))}
      </Select>
    </div>
  );
}
