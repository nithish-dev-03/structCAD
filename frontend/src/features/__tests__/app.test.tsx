import React from "react";
import { describe, it, expect, beforeEach, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { LoginPage } from "@/features/auth/AuthPages";
import { DocumentUploadPage } from "@/features/documents/DocumentUploadPage";
import { ValidationPage } from "@/features/validation/ValidationPage";
import { CadGenerationPage } from "@/features/cad-generation/CadGenerationPage";
import { ProcessingWorkspacePage } from "@/features/processing/ProcessingWorkspacePage";
import { AppShell } from "@/components/layout/AppShell";
import { useAuthStore } from "@/stores/authStore";
import { useWorkspaceStore } from "@/stores/workspaceStore";
import * as apiClient from "@/lib/apiClient";

function renderWithProviders(ui: React.ReactElement) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>
  );
}

describe("Frontend Foundation & Core Workflows", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    useAuthStore.setState({
      user: {
        id: "user-1",
        email: "engineer@firm.com",
        full_name: "Alice Structural PE",
        role: "engineer",
        is_active: true,
        created_at: "2026-12-17T00:00:00Z",
      },
      accessToken: "test-token",
      refreshToken: "refresh-token",
    });
    useWorkspaceStore.setState({
      activeProjectId: "proj-1",
      sidebarCollapsed: false,
      mobileNavOpen: false,
      notifications: [],
    });
  });

  it("validates login form inputs and submits credentials", async () => {
    const spy = vi.spyOn(apiClient, "apiRequest").mockResolvedValueOnce({
      user: {
        id: "user-1",
        email: "engineer@firm.com",
        full_name: "Alice",
        role: "engineer",
        is_active: true,
        created_at: "2026-12-17T00:00:00Z",
      },
      tokens: {
        access_token: "jwt-123",
        refresh_token: "ref-123",
        token_type: "bearer",
      },
    });

    renderWithProviders(<LoginPage />);
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: /sign in/i }));
    expect(await screen.findByText(/enter a valid engineering email/i)).toBeInTheDocument();

    await user.type(screen.getByLabelText(/email/i), "engineer@firm.com");
    await user.type(screen.getByLabelText(/password/i), "SecurePass123");
    await user.click(screen.getByRole("button", { name: /sign in/i }));

    await waitFor(() => {
      expect(spy).toHaveBeenCalledWith(
        "/auth/login",
        expect.objectContaining({ method: "POST" })
      );
    });
  });

  it("renders responsive AppShell with collapsible sidebar", async () => {
    vi.spyOn(apiClient, "apiRequest").mockResolvedValue([]);
    renderWithProviders(
      <AppShell>
        <div>Workspace Child</div>
      </AppShell>
    );

    expect(screen.getByText("Workspace Child")).toBeInTheDocument();
    const collapseBtn = screen.getByRole("button", { name: /collapse sidebar/i });
    await userEvent.click(collapseBtn);
    expect(useWorkspaceStore.getState().sidebarCollapsed).toBe(true);
  });

  it("handles document upload selection and displays uploaded document status", async () => {
    vi.spyOn(apiClient, "apiRequest").mockResolvedValueOnce([
      {
        id: "doc-1",
        project_id: "proj-1",
        filename: "F1_footing_schedule.xlsx",
        file_extension: ".xlsx",
        mime_type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        file_size_bytes: 2048,
        category: "bar_bending_schedule",
        processing_status: "parsed",
        parser_used: "openpyxl",
        support_level: "full",
        error_message: null,
        metadata_json: { sheets: ["F1"] },
        created_at: "2026-12-17T10:00:00Z",
        updated_at: "2026-12-17T10:00:00Z",
      },
    ]);

    renderWithProviders(<DocumentUploadPage />);
    expect(await screen.findByText("F1_footing_schedule.xlsx")).toBeInTheDocument();

    const fileInput = screen.getByTestId("document-file-input") as HTMLInputElement;
    const sampleFile = new File(["test"], "footing_plan.dxf", { type: "application/dxf" });
    const sdiFile = new File(['[FHSYS:"CADS RC"]'], "AIBC-552.SDI", { type: "text/plain" });
    const dwgFile = new File(["AC1032"], "S-200.dwg", { type: "application/acad" });
    await userEvent.upload(fileInput, [sampleFile, sdiFile, dwgFile]);
    expect(screen.getByText(/queued for upload \(3\)/i)).toBeInTheDocument();
    expect(screen.getByText(/1 binary \.dwg file\(s\) queued/i)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /skip 1 \.dwg file\(s\)/i }));
    expect(screen.getByText(/queued for upload \(2\)/i)).toBeInTheDocument();
  });

  it("displays missing-information and deterministic validation statuses", async () => {
    vi.spyOn(apiClient, "apiRequest").mockResolvedValueOnce({
      project_id: "proj-1",
      task_type: "footing_reinforcement_detail",
      overall_status: "Generation Blocked",
      available_inputs: ["width", "length"],
      required_inputs: ["width", "length", "thickness", "bottom_bar_diameter"],
      missing_items: [
        {
          id: "m-1",
          project_id: "proj-1",
          task_type: "footing_reinforcement_detail",
          member_id: "F1",
          field_name: "thickness",
          severity: "critical",
          description: "Footing thickness (mm) is required before reinforcement detailing.",
          is_resolved: false,
          resolution_source: null,
          created_at: "2026-12-17T10:00:00Z",
        },
      ],
      validation_results: [
        {
          id: "v-1",
          project_id: "proj-1",
          task_type: "footing_reinforcement_detail",
          member_id: "F1",
          rule_code: "COMPLETENESS_CHECK",
          status: "failed",
          message: "Missing critical footing dimensions or bar schedule fields.",
          details: null,
          created_at: "2026-12-17T10:00:00Z",
        },
      ],
      conflict_count: 0,
      unverified_count: 1,
    });

    renderWithProviders(<ValidationPage />);
    expect(await screen.findByText(/generation blocked/i)).toBeInTheDocument();
    expect(screen.getByText(/F1 • thickness/i)).toBeInTheDocument();
    expect(screen.getByText(/COMPLETENESS_CHECK/i)).toBeInTheDocument();
  });

  it("triggers CAD generation and renders generated DXF output entry", async () => {
    const apiSpy = vi
      .spyOn(apiClient, "apiRequest")
      .mockImplementation(async (path: string, options?: RequestInit) => {
        if (path.includes("/extractions")) {
          return [
            {
              id: "ext-1",
              project_id: "proj-1",
              document_id: "doc-1",
              member_id: "F1",
              member_type: "isolated_footing",
              field_name: "width",
              field_value: "1500",
              unit: "mm",
              source_reference: "F1_schedule.xlsx",
              original_text: "1500",
              extraction_method: "deterministic_parser",
              confidence: 1.0,
              verification_status: "verified",
              is_inferred: false,
              notes: null,
              created_at: "2026-12-17T10:00:00Z",
            },
          ];
        }
        if (path.includes("/generations")) {
          return [];
        }
        if (path.includes("/generate") && options?.method === "POST") {
          return {
            id: "gen-1",
            project_id: "proj-1",
            member_id: "F1",
            drawing_type: "footing_reinforcement_detail",
            file_format: "dxf",
            file_name: "F1_footing_reinforcement_detail.dxf",
            units: "mm",
            approval_status: "pending_review",
            ir_payload: { member_id: "F1", dimensions: { width: 1500 } },
            validation_report: { valid: true },
            created_at: "2026-12-17T10:05:00Z",
          };
        }
        return [];
      });

    renderWithProviders(<CadGenerationPage />);
    const genBtn = await screen.findByRole("button", { name: /generate dxf output/i });
    await userEvent.click(genBtn);

    await waitFor(() => {
      expect(apiSpy).toHaveBeenCalledWith(
        "/projects/proj-1/generate",
        expect.objectContaining({ method: "POST" })
      );
    });
  });

  it("supports refreshing and deleting workflow runs in ProcessingWorkspacePage", async () => {
    const apiSpy = vi
      .spyOn(apiClient, "apiRequest")
      .mockImplementation(async (path: string, options?: RequestInit) => {
        if (path === "/projects/proj-1/jobs") {
          return [
            {
              id: "job-12345678",
              project_id: "proj-1",
              job_type: "langgraph_pipeline",
              task_type: "beam_reinforcement_detail",
              status: "waiting_for_review",
              current_stage: "human_review_gate",
              progress_percent: 92,
              logs: [],
              result_summary: {
                validation_status: "Incomplete",
                ai_summary_message: "Analyzed 1 document(s) for beam reinforcement detail.",
                ai_insights: [
                  {
                    filename: "S-301.pdf",
                    summary: "Ground floor tie beam schedule extracted.",
                    extracted_count: 3,
                  },
                ],
              },
              error_message: null,
              requires_human_action: true,
              created_at: "2026-12-17T10:00:00Z",
              updated_at: "2026-12-17T10:05:00Z",
            },
          ];
        }
        if (path === "/jobs/job-12345678" && options?.method === "DELETE") {
          return undefined;
        }
        return [];
      });

    renderWithProviders(<ProcessingWorkspacePage />);
    expect(await screen.findByText(/latest pipeline run/i)).toBeInTheDocument();
    expect(screen.getByText(/analyzed 1 document\(s\)/i)).toBeInTheDocument();
    expect(screen.getByText(/ground floor tie beam schedule extracted/i)).toBeInTheDocument();

    await userEvent.click(screen.getByTitle(/refresh workflow status/i));
    await userEvent.click(screen.getByTitle(/delete workflow run job-1234/i));

    await waitFor(() => {
      expect(apiSpy).toHaveBeenCalledWith(
        "/jobs/job-12345678",
        expect.objectContaining({ method: "DELETE" })
      );
    });
  });

  it("renders CAD eligibility blocking notice and DXF preview viewer", async () => {
    vi.spyOn(apiClient, "apiRequest").mockImplementation(async (path: string) => {
      if (path.includes("/extractions")) return [];
      if (path.includes("/eligibility")) {
        return {
          eligible: false,
          status: "NEEDS_REVIEW",
          member_id: "F1",
          drawing_type: "footing_reinforcement_detail",
          reasons: ["Unverified / review-pending fields: clear_cover"],
          missing_fields: [],
          unverified_fields: [],
          conflicts: [],
          failed_rules: [],
          source_documents: [],
        };
      }
      if (path.includes("/generations")) {
        return [
          {
            id: "gen-preview-1",
            project_id: "proj-1",
            member_id: "F1",
            drawing_type: "footing_reinforcement_detail",
            file_format: "dxf",
            file_name: "F1_footing_reinforcement_detail.dxf",
            units: "mm",
            approval_status: "pending_review",
            ir_payload: {},
            validation_report: { valid: true },
            created_at: "2026-12-17T10:00:00Z",
          },
        ];
      }
      if (path.includes("/preview")) {
        return {
          dxf_version: "AC1024",
          insunits: 4,
          layers: [{ name: "S-CONC-OUTLINE", color: "#e2e8f0" }],
          bounds: { min_x: 0, min_y: 0, max_x: 1500, max_y: 1500 },
          primitives: [
            { type: "line", layer: "S-CONC-OUTLINE", color: "#e2e8f0", x1: 0, y1: 0, x2: 1500, y2: 0 },
          ],
          unsupported_entities: [],
        };
      }
      return [];
    });

    renderWithProviders(<CadGenerationPage />);
    expect(await screen.findByText(/unverified \/ review-pending fields: clear_cover/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /generate dxf output/i })).toBeDisabled();

    await userEvent.click(screen.getByRole("button", { name: /preview dxf/i }));
    expect(await screen.findByText(/1 renderable primitives/i)).toBeInTheDocument();
  });
});
