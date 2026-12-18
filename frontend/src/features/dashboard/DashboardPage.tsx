import { useQuery } from "@tanstack/react-query";
import {
  FolderKanban,
  FileText,
  Cpu,
  Compass,
  ClipboardCheck,
  Activity,
} from "lucide-react";
import {
  ResponsiveContainer,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
} from "recharts";
import { Link } from "react-router-dom";
import { projectService } from "@/services/projectService";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { EmptyState, LoadingPanel, PageHeader } from "@/components/common/EmptyState";
import { formatDateTime } from "@/lib/utils";

export function DashboardPage() {
  const { data, isLoading, isError, error } = useQuery({
    queryKey: ["dashboard-summary"],
    queryFn: projectService.dashboard,
  });

  if (isLoading) return <LoadingPanel label="Loading engineering dashboard..." />;

  if (isError || !data) {
    return (
      <EmptyState
        icon={Activity}
        title="Unable to load dashboard metrics"
        description={error instanceof Error ? error.message : "Backend API unreachable."}
      />
    );
  }

  const metrics = [
    { label: "Total Projects", value: data.total_projects, icon: FolderKanban },
    { label: "Uploaded Documents", value: data.total_documents, icon: FileText },
    { label: "Processing Jobs", value: data.active_jobs, icon: Cpu },
    { label: "CAD Generations", value: data.completed_generations, icon: Compass },
    { label: "Pending Reviews", value: data.pending_reviews, icon: ClipboardCheck },
  ];

  return (
    <div className="space-y-6">
      <PageHeader
        title="Engineering Workspace Overview"
        description="Deterministic validation, AI document extraction, and CAD generation telemetry."
        actions={
          <Link to="/projects">
            <Button size="sm">Manage Projects</Button>
          </Link>
        }
      />

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
        {metrics.map((m) => {
          const Icon = m.icon;
          return (
            <Card key={m.label}>
              <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
                <CardTitle className="text-xs font-medium text-muted-foreground">
                  {m.label}
                </CardTitle>
                <Icon className="h-4 w-4 text-muted-foreground" />
              </CardHeader>
              <CardContent>
                <div className="text-2xl font-bold font-mono">{m.value}</div>
              </CardContent>
            </Card>
          );
        })}
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Processing Status Breakdown</CardTitle>
            <CardDescription>Workflow jobs across all projects by current state</CardDescription>
          </CardHeader>
          <CardContent className="h-64">
            {data.job_status_breakdown.length === 0 ? (
              <div className="flex h-full items-center justify-center text-xs text-muted-foreground">
                No processing jobs recorded yet.
              </div>
            ) : (
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={data.job_status_breakdown}>
                  <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" />
                  <XAxis dataKey="status" tick={{ fontSize: 11 }} />
                  <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
                  <Tooltip />
                  <Bar dataKey="count" fill="hsl(var(--primary))" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Project Statistics</CardTitle>
            <CardDescription>Documents ingested and DXF outputs generated per project</CardDescription>
          </CardHeader>
          <CardContent className="h-64">
            {data.project_document_stats.length === 0 ? (
              <div className="flex h-full items-center justify-center text-xs text-muted-foreground">
                Create a project and upload engineering documents to view statistics.
              </div>
            ) : (
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={data.project_document_stats}>
                  <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" />
                  <XAxis dataKey="project_name" tick={{ fontSize: 11 }} />
                  <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
                  <Tooltip />
                  <Bar dataKey="documents" name="Documents" fill="hsl(var(--primary))" radius={[4, 4, 0, 0]} />
                  <Bar dataKey="generations" name="CAD Outputs" fill="#0d9488" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            )}
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Recent Engineering Activity</CardTitle>
          <CardDescription>Audit-backed user actions and pipeline events</CardDescription>
        </CardHeader>
        <CardContent>
          {data.recent_activity.length === 0 ? (
            <p className="py-6 text-center text-xs text-muted-foreground">
              No recent activity recorded.
            </p>
          ) : (
            <div className="divide-y">
              {data.recent_activity.map((item) => (
                <div key={item.id} className="flex items-center justify-between py-2.5 text-xs">
                  <div>
                    <span className="font-semibold text-foreground">{item.action}</span>
                    <span className="mx-1.5 text-muted-foreground">•</span>
                    <span className="text-muted-foreground">{item.details}</span>
                  </div>
                  <span className="font-mono text-muted-foreground">
                    {formatDateTime(item.created_at)}
                  </span>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
