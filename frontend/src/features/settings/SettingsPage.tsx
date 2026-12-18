import { useQuery } from "@tanstack/react-query";
import { Settings } from "lucide-react";
import { cadService } from "@/services/projectService";
import { useAuthStore } from "@/stores/authStore";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { PageHeader, LoadingPanel } from "@/components/common/EmptyState";
import { StatusBadge } from "@/components/common/StatusBadge";

export function SettingsPage() {
  const user = useAuthStore((s) => s.user);
  const { data: status, isLoading } = useQuery({
    queryKey: ["system-config-status"],
    queryFn: cadService.getSystemStatus,
  });

  return (
    <div className="space-y-6">
      <PageHeader
        title="Platform Settings & System Health"
        description="Engineer profile, environment-configured Gemini model status, and PostgreSQL/pgvector health. API secrets are never exposed."
      />

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Engineer Profile</CardTitle>
            <CardDescription>Authenticated workspace identity</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <div className="flex justify-between border-b pb-2">
              <span className="text-muted-foreground">Full Name</span>
              <span className="font-medium">{user?.full_name ?? "—"}</span>
            </div>
            <div className="flex justify-between border-b pb-2">
              <span className="text-muted-foreground">Email</span>
              <span className="font-mono text-xs">{user?.email ?? "—"}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-muted-foreground">Role</span>
              <StatusBadge status={user?.role ?? "engineer"} />
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Settings className="h-4 w-4" />
              Backend & AI Configuration Status
            </CardTitle>
            <CardDescription>
              Runtime environment diagnostics (read-only; secrets masked)
            </CardDescription>
          </CardHeader>
          <CardContent>
            {isLoading || !status ? (
              <LoadingPanel label="Checking backend health..." />
            ) : (
              <div className="space-y-3 text-sm">
                <div className="flex justify-between border-b pb-2">
                  <span className="text-muted-foreground">Environment</span>
                  <span className="font-mono text-xs">{status.environment}</span>
                </div>
                <div className="flex justify-between border-b pb-2">
                  <span className="text-muted-foreground">Google GenAI Key</span>
                  <StatusBadge
                    status={status.ai_configured ? "complete" : "incomplete"}
                  />
                </div>
                <div className="flex justify-between border-b pb-2">
                  <span className="text-muted-foreground">Configured LLM</span>
                  <span className="font-mono text-xs">
                    {status.model_name || "Not configured in .env"}
                  </span>
                </div>
                <div className="flex justify-between border-b pb-2">
                  <span className="text-muted-foreground">Embedding Model</span>
                  <span className="font-mono text-xs">
                    {status.embedding_model_name || "Not configured in .env"}
                  </span>
                </div>
                <div className="flex justify-between border-b pb-2">
                  <span className="text-muted-foreground">Database / pgvector</span>
                  <span className="font-mono text-xs">
                    {status.database_status} (pgvector: {status.pgvector_enabled ? "enabled" : "disabled"})
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-muted-foreground">Max Upload Size</span>
                  <span className="font-mono text-xs">{status.max_upload_size_mb} MB</span>
                </div>
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
