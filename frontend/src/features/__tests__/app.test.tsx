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
import { DocumentAnalysisPage } from "@/features/extraction/DocumentAnalysisPage";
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
    vi.spyOn(apiClient, "apiRequest").mockResolvedValueOnce({
      items: [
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
      ],
      pagination: { page: 1, page_size: 25, total_items: 1, total_pages: 1, has_next: false, has_previous: false },
      summary: { total_all: 1, parsed_count: 1, attention_count: 0, failed_count: 0 },
    });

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
          return {
            items: [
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
            ],
            pagination: { page: 1, page_size: 100, total_items: 1, total_pages: 1, has_next: false, has_previous: false },
          };
        }
        if (path.includes("/bbs")) {
          return { items: [], pagination: { page: 1, page_size: 100, total_items: 0, total_pages: 0, has_next: false, has_previous: false } };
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
      if (path.includes("/members") && !path.includes("/eligibility")) {
        return [
          {
            member_id: "F1",
            member_type: "isolated_footing",
            member_type_label: "Footing",
            classification_source: "engineer_confirmed",
            classification_confidence: 1.0,
            classification_status: "confirmed",
            supporting_sources: ["F1_schedule.xlsx"],
            review_status: "approved",
            needs_human_review: false,
            review_reason: null,
          },
        ];
      }
      if (path.includes("/extractions")) {
        return {
          items: [],
          pagination: { page: 1, page_size: 100, total_items: 0, total_pages: 0, has_next: false, has_previous: false },
        };
      }
      if (path.includes("/bbs")) {
        return {
          items: [],
          pagination: { page: 1, page_size: 100, total_items: 0, total_pages: 0, has_next: false, has_previous: false },
        };
      }
      if (path.includes("/eligibility")) {
        return {
          eligible: false,
          status: "NEEDS_REVIEW",
          eligibility_code: "UNVERIFIED_DATA",
          member_found: true,
          member_id: "F1",
          drawing_type: "footing_reinforcement_detail",
          member_type: "isolated_footing",
          classification_confidence: 1.0,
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

  it("supports top select-all toggle and bulk verify/conflict actions in DocumentAnalysisPage", async () => {
    const apiSpy = vi
      .spyOn(apiClient, "apiRequest")
      .mockImplementation(async (path: string, options?: RequestInit) => {
        if (path.includes("/extractions/bulk") && options?.method === "PATCH") {
          const body = JSON.parse(String(options.body));
          return {
            requested_count: body.record_ids?.length ?? 2,
            unique_requested_count: body.record_ids?.length ?? 2,
            updated_count: body.record_ids?.length ?? 2,
            not_found_count: 0,
            verification_status: body.verification_status,
            selection_scope: body.selection_scope ?? "selected_ids",
            success: true,
          };
        }
        if (path.includes("/documents")) {
          return {
            items: [],
            pagination: { page: 1, page_size: 1, total_items: 0, total_pages: 0, has_next: false, has_previous: false },
            summary: { total_all: 0 },
          };
        }
        if (path.includes("/extractions")) {
          return {
            items: [
              {
                id: "r-1",
                project_id: "proj-1",
                document_id: "doc-1",
                member_id: "F1",
                member_type: "isolated_footing",
                field_name: "width",
                field_value: "1500",
                unit: "mm",
                source_reference: "F1.pdf",
                original_text: "1500",
                extraction_method: "deterministic_parser",
                confidence: 1.0,
                verification_status: "unverified",
                is_inferred: false,
                notes: null,
                created_at: "2026-12-17T10:00:00Z",
              },
              {
                id: "r-2",
                project_id: "proj-1",
                document_id: "doc-1",
                member_id: "F1",
                member_type: "isolated_footing",
                field_name: "length",
                field_value: "1500",
                unit: "mm",
                source_reference: "F1.pdf",
                original_text: "1500",
                extraction_method: "deterministic_parser",
                confidence: 1.0,
                verification_status: "unverified",
                is_inferred: false,
                notes: null,
                created_at: "2026-12-17T10:00:00Z",
              },
            ],
            pagination: { page: 1, page_size: 25, total_items: 2, total_pages: 1, has_next: false, has_previous: false },
            summary: { total_all: 2, direct_facts_count: 2, inferred_or_unverified_count: 2 },
          };
        }
        return [];
      });

    renderWithProviders(<DocumentAnalysisPage />);
    expect(await screen.findByText("width")).toBeInTheDocument();

    // Top select-all toggle selects both visible rows
    await userEvent.click(screen.getByLabelText(/toggle all visible rows/i));
    expect(screen.getByText(/2 selected across pages \(2\/2 on page\)/i)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /verify selected \(2\)/i }));
    await userEvent.click(await screen.findByRole("button", { name: /confirm bulk update/i }));
    await waitFor(() => {
      expect(apiSpy).toHaveBeenCalledWith(
        "/projects/proj-1/extractions/bulk",
        expect.objectContaining({
          method: "PATCH",
          body: JSON.stringify({
            selection_scope: "selected_ids",
            record_ids: ["r-1", "r-2"],
            verification_status: "verified",
          }),
        })
      );
    });

    // Individual row checkbox -> Flag Conflict Selected
    await userEvent.click(screen.getByLabelText(/select f1 length/i));
    await userEvent.click(screen.getByRole("button", { name: /flag conflict selected \(1\)/i }));
    await userEvent.click(await screen.findByRole("button", { name: /confirm bulk update/i }));
    await waitFor(() => {
      expect(apiSpy).toHaveBeenCalledWith(
        "/projects/proj-1/extractions/bulk",
        expect.objectContaining({
          method: "PATCH",
          body: JSON.stringify({
            selection_scope: "selected_ids",
            record_ids: ["r-2"],
            verification_status: "conflicting",
          }),
        })
      );
    });
  });

  it("allows changing document category inline in DocumentUploadPage without renaming files", async () => {
    const apiSpy = vi
      .spyOn(apiClient, "apiRequest")
      .mockImplementation(async (path: string, opts?: RequestInit) => {
        if (path.includes("/documents") && (!opts?.method || opts.method === "GET")) {
          return {
            items: [
              {
                id: "doc-img-1",
                project_id: "proj-1",
                filename: "Gemini_Generated_Image.png",
                file_extension: ".png",
                mime_type: "image/png",
                file_size_bytes: 4096,
                category: "structural_drawing",
                processing_status: "parsed",
                parser_used: "pillow+ocr",
                support_level: "full",
                error_message: "Text extracted via OCR/Vision; verify dimensions and labels before CAD generation.",
                metadata_json: { ocr_used: true },
                created_at: "2026-12-18T12:00:00Z",
                updated_at: "2026-12-18T12:00:00Z",
              },
            ],
            pagination: { page: 1, page_size: 25, total_items: 1, total_pages: 1, has_next: false, has_previous: false },
            summary: { total_all: 1, parsed_count: 1, attention_count: 0, failed_count: 0 },
          };
        }
        if (path === "/documents/doc-img-1" && opts?.method === "PATCH") {
          return {
            id: "doc-img-1",
            project_id: "proj-1",
            filename: "Gemini_Generated_Image.png",
            file_extension: ".png",
            mime_type: "image/png",
            file_size_bytes: 4096,
            category: "architectural_drawing",
            processing_status: "parsed",
            parser_used: "pillow+ocr",
            support_level: "full",
            error_message: null,
            metadata_json: { ocr_used: true, category_override: true },
            created_at: "2026-12-18T12:00:00Z",
            updated_at: "2026-12-18T12:01:00Z",
          };
        }
        return [];
      });

    renderWithProviders(<DocumentUploadPage />);
    const categorySelect = (await screen.findByLabelText(
      /category for gemini_generated_image\.png/i
    )) as HTMLSelectElement;
    expect(categorySelect.value).toBe("structural_drawing");

    await userEvent.selectOptions(categorySelect, "architectural_drawing");
    await waitFor(() => {
      expect(apiSpy).toHaveBeenCalledWith(
        "/documents/doc-img-1",
        expect.objectContaining({
          method: "PATCH",
          body: JSON.stringify({ category: "architectural_drawing" }),
        })
      );
    });
  });

  it("displays compatible and excluded bridge members with exclusion reasons in ValidationPage", async () => {
    vi.spyOn(apiClient, "apiRequest").mockResolvedValueOnce({
      project_id: "proj-1",
      task_type: "footing_reinforcement_detail",
      overall_status: "Generation Blocked",
      available_inputs: [],
      required_inputs: ["width", "length", "thickness", "clear_cover", "bottom_bar_diameter", "bottom_bar_spacing"],
      missing_items: [],
      validation_results: [
        {
          id: "v-1",
          project_id: "proj-1",
          task_type: "footing_reinforcement_detail",
          member_id: null,
          rule_code: "NO_COMPATIBLE_MEMBERS",
          status: "failed",
          message: "No structural members compatible with 'Footing Reinforcement Detailing' were found.",
          details: null,
          created_at: "2026-12-18T12:00:00Z",
        },
      ],
      conflict_count: 0,
      unverified_count: 0,
      compatible_members: [],
      excluded_members: [
        {
          member_id: "G1-S1",
          member_type: "longitudinal_girder",
          member_type_label: "Longitudinal Girder",
          classification_confidence: 0.96,
          needs_classification_review: false,
          exclusion_reason: "Excluded from 'Footing Reinforcement Detailing': classified as Longitudinal Girder.",
          applicable_task: "beam_reinforcement_detail",
          applicable_requirements: ["width", "thickness", "length", "anchorage_length"],
          available_fields: ["width", "thickness"],
          missing_fields: [{ field_name: "stirrup_diameter", description: "Girder stirrup diameter (mm) is required." }],
          conflicts: [],
          failed_rules: [],
          extracted_values: [],
        },
      ],
      members_needing_classification_review: [],
    });

    renderWithProviders(<ValidationPage />);
    expect(await screen.findByText(/excluded \/ incompatible members \(1\)/i)).toBeInTheDocument();
    expect(screen.getByText("G1-S1")).toBeInTheDocument();
    expect(screen.getByText(/classified as longitudinal girder/i)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /validate g1-s1 as longitudinal girder/i })
    ).toBeInTheDocument();
  });

  it("resolves cross-document conflicts from ValidationPage using POST /conflicts/resolve", async () => {
    const mockValidation = {
      project_id: "proj-1",
      task_type: "beam_reinforcement_detail",
      overall_status: "Conflicting Data",
      available_inputs: ["length"],
      required_inputs: ["width", "thickness", "length"],
      missing_items: [],
      validation_results: [
        {
          id: "val-conflict-1",
          project_id: "proj-1",
          task_type: "beam_reinforcement_detail",
          member_id: "B1",
          rule_code: "CROSS_DOC_CONFLICT",
          status: "conflict",
          message: "Conflicting extracted values for B1.length across sources.",
          details: {
            field_name: "length",
            values: [
              { record_id: "rec-a", value: "6000", unit: "mm", source: "schedule.xlsx" },
              { record_id: "rec-b", value: "5850", unit: "mm", source: "ga_plan.dxf" },
            ],
          },
          created_at: "2026-12-18T12:00:00Z",
        },
      ],
      conflict_count: 1,
      unverified_count: 2,
      compatible_members: [],
      excluded_members: [],
      members_needing_classification_review: [],
    };
    const apiSpy = vi
      .spyOn(apiClient, "apiRequest")
      .mockImplementation(async (path: string, opts?: RequestInit) => {
        if (path.startsWith("/projects/proj-1/validation") && !opts?.method) {
          return mockValidation;
        }
        if (path === "/projects/proj-1/validate" && opts?.method === "POST") {
          return mockValidation;
        }
        if (path === "/projects/proj-1/conflicts/resolve" && opts?.method === "POST") {
          return { resolved: true, member_id: "B1", field_name: "length" };
        }
        return {};
      });

    renderWithProviders(<ValidationPage />);
    const keepBtn = await screen.findByRole("button", {
      name: /keep 6000 mm \(schedule\.xlsx\)/i,
    });
    await userEvent.click(keepBtn);

    await waitFor(() => {
      expect(apiSpy).toHaveBeenCalledWith(
        "/projects/proj-1/conflicts/resolve",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({
            selected_record_id: "rec-a",
            rejected_record_ids: ["rec-b"],
            notes: "Resolved by engineer in Completeness & Validation",
          }),
        })
      );
    });
  });

  it("renders Pause and Re-check & Resume on ProcessingWorkspacePage HITL gate", async () => {
    const apiSpy = vi
      .spyOn(apiClient, "apiRequest")
      .mockImplementation(async (path: string, opts?: RequestInit) => {
        if (path === "/projects/proj-1/jobs" && !opts?.method) {
          return [
            {
              id: "job-1",
              project_id: "proj-1",
              job_type: "langgraph_pipeline",
              task_type: "beam_reinforcement_detail",
              status: "waiting_for_review",
              current_stage: "human_review_gate",
              progress_percent: 92,
              logs: [],
              result_summary: { overall_status: "Needs Review" },
              error_message: null,
              requires_human_action: true,
              created_at: "2026-12-18T12:00:00Z",
              updated_at: "2026-12-18T12:00:00Z",
            },
          ];
        }
        if (path === "/jobs/job-1/resume" && opts?.method === "POST") {
          return {
            id: "job-1",
            project_id: "proj-1",
            job_type: "langgraph_pipeline",
            task_type: "beam_reinforcement_detail",
            status: "waiting_for_review",
            current_stage: "human_review_gate",
            progress_percent: 92,
            logs: [],
            result_summary: { resume_no_change: true },
            error_message: null,
            requires_human_action: true,
            created_at: "2026-12-18T12:00:00Z",
            updated_at: "2026-12-18T12:01:00Z",
          };
        }
        return [];
      });

    renderWithProviders(<ProcessingWorkspacePage />);
    expect(await screen.findByRole("button", { name: /^pause$/i })).toBeInTheDocument();
    const recheckBtn = screen.getByRole("button", { name: /re-check & resume/i });
    await userEvent.click(recheckBtn);

    await waitFor(() => {
      expect(apiSpy).toHaveBeenCalledWith(
        "/jobs/job-1/resume",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({ action: "recheck", notes: undefined }),
        })
      );
    });
  });
});
