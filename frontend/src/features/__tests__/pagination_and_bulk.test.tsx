import React from "react";
import { describe, it, expect, beforeEach, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { DocumentAnalysisPage } from "@/features/extraction/DocumentAnalysisPage";
import { DocumentUploadPage } from "@/features/documents/DocumentUploadPage";
import { ValidationPage } from "@/features/validation/ValidationPage";
import { ProcessingWorkspacePage } from "@/features/processing/ProcessingWorkspacePage";
import { useAuthStore } from "@/stores/authStore";
import { useWorkspaceStore } from "@/stores/workspaceStore";
import * as apiClient from "@/lib/apiClient";

function renderPage(ui: React.ReactElement) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>
  );
}

function makeRecord(id: string, memberId: string, field = "width") {
  return {
    id,
    project_id: "proj-1",
    document_id: "doc-1",
    member_id: memberId,
    member_type: "isolated_footing",
    field_name: field,
    field_value: "1800",
    unit: "mm",
    source_reference: "schedule.xlsx!row=1",
    original_text: "1800",
    extraction_method: "deterministic_parser" as const,
    confidence: 1.0,
    verification_status: "unverified" as const,
    is_inferred: false,
    notes: null,
    created_at: "2026-12-18T12:00:00Z",
  };
}

describe("Server-Side Pagination & Cross-Page Bulk Selection", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    useAuthStore.setState({
      user: {
        id: "u-1",
        email: "pe@firm.com",
        full_name: "Lead PE",
        role: "lead_engineer",
        is_active: true,
        created_at: "2026-12-18T00:00:00Z",
      },
      accessToken: "jwt",
      refreshToken: "ref",
    });
    useWorkspaceStore.setState({ activeProjectId: "proj-1" });
  });

  it("navigates server-side pages, changes page size, debounces search, and filters", async () => {
    const apiSpy = vi
      .spyOn(apiClient, "apiRequest")
      .mockImplementation(async (path: string) => {
        if (path.includes("/documents")) {
          return {
            items: [],
            pagination: { page: 1, page_size: 1, total_items: 4, total_pages: 4, has_next: true, has_previous: false },
            summary: { total_all: 4 },
          };
        }
        if (path.includes("/jobs")) return [];
        if (path.includes("/extractions")) {
          const url = new URL(`http://test${path}`);
          const page = Number(url.searchParams.get("page") || 1);
          const pageSize = Number(url.searchParams.get("page_size") || 25);
          const search = url.searchParams.get("search") || "";
          if (search === "F2") {
            return {
              items: [makeRecord("rec-f2", "F2-A2")],
              pagination: { page: 1, page_size: pageSize, total_items: 1, total_pages: 1, has_next: false, has_previous: false },
              summary: { total_all: 60, direct_facts_count: 60, inferred_or_unverified_count: 60 },
            };
          }
          if (page === 2) {
            return {
              items: [makeRecord("rec-p2-1", "F1-D1"), makeRecord("rec-p2-2", "F1-D4")],
              pagination: { page: 2, page_size: pageSize, total_items: 60, total_pages: 3, has_next: true, has_previous: true },
              summary: { total_all: 60, direct_facts_count: 60, inferred_or_unverified_count: 60 },
            };
          }
          return {
            items: [makeRecord("rec-p1-1", "F1-A1"), makeRecord("rec-p1-2", "F1-A4")],
            pagination: { page: 1, page_size: pageSize, total_items: 60, total_pages: 3, has_next: true, has_previous: false },
            summary: { total_all: 60, direct_facts_count: 60, inferred_or_unverified_count: 60 },
          };
        }
        return [];
      });

    renderPage(<DocumentAnalysisPage />);

    // Initial load renders page 1 of 3 (60 total records)
    expect(await screen.findByText("F1-A1")).toBeInTheDocument();
    expect(screen.getByText(/Page 1 of 3/i)).toBeInTheDocument();

    // Select a row on Page 1, navigate to Page 2, select another row -> cross-page count = 2
    await userEvent.click(screen.getByLabelText(/select f1-a1 width/i));
    await userEvent.click(screen.getByRole("button", { name: /^next$/i }));
    expect(await screen.findByText("F1-D1")).toBeInTheDocument();
    await userEvent.click(screen.getByLabelText(/select f1-d1 width/i));
    expect(screen.getByText(/2 selected across pages \(1\/2 on page\)/i)).toBeInTheDocument();

    // Change page size -> requests page=1 & page_size=500
    await userEvent.selectOptions(screen.getByLabelText(/page size for extraction records/i), "500");
    await waitFor(() => {
      expect(apiSpy).toHaveBeenCalledWith(expect.stringContaining("page_size=500"));
    });

    // Search + Filter -> debounced search triggers server query & filter resets page to 1
    await userEvent.type(screen.getByPlaceholderText(/search member, field, value/i), "F2");
    await waitFor(() => {
      expect(apiSpy).toHaveBeenCalledWith(expect.stringContaining("search=F2"));
    });
    expect(await screen.findByText("F2-A2")).toBeInTheDocument();

    await userEvent.selectOptions(screen.getByLabelText(/filter records/i), "unverified");
    await waitFor(() => {
      expect(apiSpy).toHaveBeenCalledWith(expect.stringContaining("verification_status=unverified"));
    });
  });

  it("supports selecting all matching records, cancelling or confirming bulk update, and API errors", async () => {
    let failBulk = false;
    const apiSpy = vi
      .spyOn(apiClient, "apiRequest")
      .mockImplementation(async (path: string, opts?: RequestInit) => {
        if (path.includes("/documents")) {
          return {
            items: [],
            pagination: { page: 1, page_size: 1, total_items: 1, total_pages: 1, has_next: false, has_previous: false },
            summary: { total_all: 1 },
          };
        }
        if (path.includes("/jobs")) return [];
        if (path.includes("/extractions/bulk") && opts?.method === "PATCH") {
          if (failBulk) throw new Error("Maximum bulk limit exceeded");
          return {
            requested_count: 17682,
            unique_requested_count: 17682,
            updated_count: 17682,
            not_found_count: 0,
            verification_status: "verified",
            selection_scope: "all_matching",
            success: true,
          };
        }
        if (path.includes("/extractions")) {
          return {
            items: [makeRecord("r-1", "F1-A1")],
            pagination: { page: 1, page_size: 25, total_items: 17682, total_pages: 708, has_next: true, has_previous: false },
            summary: { total_all: 17682, direct_facts_count: 17682, inferred_or_unverified_count: 17682 },
          };
        }
        return [];
      });

    renderPage(<DocumentAnalysisPage />);
    expect(await screen.findByText("F1-A1")).toBeInTheDocument();

    // Explicit "Select all 17,682 matching records" button
    const allMatchBtn = screen.getByRole("button", { name: /select all 17,682 matching records/i });
    await userEvent.click(allMatchBtn);
    expect(screen.getByText(/all 17,682 matching records selected/i)).toBeInTheDocument();

    // Open confirm dialog then Cancel
    await userEvent.click(screen.getByRole("button", { name: /verify selected \(17,682\)/i }));
    expect(screen.getByRole("dialog", { name: /confirm bulk extraction update/i })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /^cancel$/i }));
    expect(screen.queryByRole("dialog", { name: /confirm bulk extraction update/i })).not.toBeInTheDocument();

    // API failure path keeps state & handles rejection
    failBulk = true;
    await userEvent.click(screen.getByRole("button", { name: /verify selected \(17,682\)/i }));
    await userEvent.click(screen.getByRole("button", { name: /confirm bulk update/i }));
    await waitFor(() => {
      expect(apiSpy).toHaveBeenCalledWith(
        "/projects/proj-1/extractions/bulk",
        expect.objectContaining({ method: "PATCH" })
      );
    });

    // Success path clears selection and uses filter-based all_matching payload
    failBulk = false;
    await userEvent.click(screen.getByRole("button", { name: /confirm bulk update/i }));
    await waitFor(() => {
      expect(apiSpy).toHaveBeenCalledWith(
        "/projects/proj-1/extractions/bulk",
        expect.objectContaining({
          method: "PATCH",
          body: JSON.stringify({
            selection_scope: "all_matching",
            filters: {},
            verification_status: "verified",
          }),
        })
      );
    });

    // Clear selection action works cleanly
    await userEvent.click(await screen.findByRole("button", { name: /select all 17,682 matching records/i }));
    await userEvent.click(screen.getByRole("button", { name: /clear selection/i }));
    expect(screen.getByText(/select page \(1\)/i)).toBeInTheDocument();
  });

  it("handles DocumentUploadPage loading, empty state, and server-side document filters", async () => {
    const apiSpy = vi
      .spyOn(apiClient, "apiRequest")
      .mockImplementation(async (path: string) => {
        if (path.includes("processing_status=attention")) {
          return {
            items: [],
            pagination: { page: 1, page_size: 25, total_items: 0, total_pages: 0, has_next: false, has_previous: false },
            summary: { total_all: 2, parsed_count: 2, attention_count: 0, failed_count: 0 },
          };
        }
        return {
          items: [
            {
              id: "d-1",
              project_id: "proj-1",
              filename: "footing_schedule.xlsx",
              file_extension: ".xlsx",
              mime_type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
              file_size_bytes: 1024,
              category: "reinforcement_schedule",
              processing_status: "parsed",
              parser_used: "openpyxl",
              support_level: "full",
              error_message: null,
              metadata_json: {},
              created_at: "2026-12-18T12:00:00Z",
              updated_at: "2026-12-18T12:00:00Z",
            },
          ],
          pagination: { page: 1, page_size: 25, total_items: 2, total_pages: 1, has_next: false, has_previous: false },
          summary: { total_all: 2, parsed_count: 2, attention_count: 0, failed_count: 0 },
        };
      });

    renderPage(<DocumentUploadPage />);
    expect(await screen.findByText("footing_schedule.xlsx")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /needs attention \(0\)/i }));
    await waitFor(() => {
      expect(apiSpy).toHaveBeenCalledWith(expect.stringContaining("processing_status=attention"));
    });
    expect(await screen.findByText(/no documents match the current filter/i)).toBeInTheDocument();
  });

  it("refetches updated verified statuses after selected_ids bulk verify and clamps shrinking unverified pages", async () => {
    const verifiedIds = new Set<string>();
    const p1Recs = [makeRecord("u-1", "F1-A1"), makeRecord("u-2", "F1-A4")];
    const p2Recs = [makeRecord("u-3", "F1-D1")];

    const apiSpy = vi
      .spyOn(apiClient, "apiRequest")
      .mockImplementation(async (path: string, opts?: RequestInit) => {
        if (path.includes("/documents")) {
          return {
            items: [],
            pagination: { page: 1, page_size: 1, total_items: 1, total_pages: 1, has_next: false, has_previous: false },
            summary: { total_all: 1 },
          };
        }
        if (path.includes("/jobs")) return [];
        if (path.includes("/extractions/bulk") && opts?.method === "PATCH") {
          const payload = JSON.parse(String(opts.body));
          for (const id of payload.record_ids ?? []) {
            verifiedIds.add(id);
          }
          return {
            requested_count: payload.record_ids.length,
            unique_requested_count: payload.record_ids.length,
            updated_count: payload.record_ids.length,
            not_found_count: 0,
            verification_status: "verified",
            selection_scope: "selected_ids",
            success: true,
          };
        }
        if (path.includes("/extractions")) {
          const url = new URL(`http://test${path}`);
          const page = Number(url.searchParams.get("page") || 1);
          const pageSize = Number(url.searchParams.get("page_size") || 25);
          const status = url.searchParams.get("verification_status");
          if (status === "unverified") {
            const remaining = [...p1Recs, ...p2Recs].filter((r) => !verifiedIds.has(r.id));
            const pageItems = page === 2 ? remaining.slice(2, 3) : remaining.slice(0, 2);
            const totalPages = Math.max(1, Math.ceil(remaining.length / 2));
            return {
              items: pageItems,
              pagination: {
                page,
                page_size: pageSize,
                total_items: remaining.length,
                total_pages: totalPages,
                has_next: page < totalPages,
                has_previous: page > 1,
              },
              summary: {
                total_all: 3,
                direct_facts_count: 3,
                inferred_or_unverified_count: remaining.length,
                verified_count: verifiedIds.size,
                unverified_count: remaining.length,
              },
            };
          }
          const items = p1Recs.map((r) => ({
            ...r,
            verification_status: verifiedIds.has(r.id) ? ("verified" as const) : ("unverified" as const),
          }));
          return {
            items,
            pagination: {
              page: 1,
              page_size: pageSize,
              total_items: 2,
              total_pages: 1,
              has_next: false,
              has_previous: false,
            },
            summary: {
              total_all: 2,
              direct_facts_count: 2,
              inferred_or_unverified_count: 2 - verifiedIds.size,
              verified_count: verifiedIds.size,
              unverified_count: 2 - verifiedIds.size,
            },
          };
        }
        return [];
      });

    renderPage(<DocumentAnalysisPage />);
    expect(await screen.findByText("F1-A1")).toBeInTheDocument();

    // Verify all visible rows in "all" mode -> status updates from Unverified to Verified after awaited refetch
    await userEvent.click(screen.getByLabelText(/select all visible records/i));
    await userEvent.click(screen.getByRole("button", { name: /verify selected \(2\)/i }));
    await userEvent.click(screen.getByRole("button", { name: /confirm bulk update/i }));

    await waitFor(() => {
      expect(screen.getAllByText(/^Verified$/i).length).toBeGreaterThanOrEqual(2);
    });
    expect(screen.getByText(/2 verified/i)).toBeInTheDocument();

    // Switch to "unverified" filter on page 2, verify page 2 item -> clamps page from 2 back to 1
    verifiedIds.clear();
    await userEvent.selectOptions(screen.getByLabelText(/filter records/i), "unverified");
    expect(await screen.findByText("F1-A1")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /^next$/i }));
    expect(await screen.findByText("F1-D1")).toBeInTheDocument();

    await userEvent.click(screen.getByLabelText(/select all visible records/i));
    await userEvent.click(screen.getByRole("button", { name: /verify selected \(1\)/i }));
    await userEvent.click(screen.getByRole("button", { name: /confirm bulk update/i }));

    await waitFor(() => {
      expect(apiSpy).toHaveBeenCalledWith(expect.stringContaining("page=1"));
      expect(screen.getByText("F1-A1")).toBeInTheDocument();
    });
  });

  it("renders per-document extraction diagnostics and expandable failure reasons on ProcessingWorkspacePage", async () => {
    vi.spyOn(apiClient, "apiRequest").mockImplementation(async (path: string) => {
      if (path.includes("/jobs")) {
        return [
          {
            id: "job-diag-1",
            project_id: "proj-1",
            job_type: "langgraph_pipeline",
            task_type: "beam_reinforcement_detail",
            status: "waiting_for_review",
            current_stage: "human_review_gate",
            progress_percent: 92,
            logs: [],
            requires_human_action: true,
            error_message: null,
            created_at: "2026-12-21T07:00:00Z",
            updated_at: "2026-12-21T07:01:00Z",
            result_summary: {
              validation_status: "Needs Review",
              ai_summary_message: "Processed 2 schedule PDFs.",
              ai_insights: [
                {
                  document_id: "d-1",
                  filename: "AIBC-J241-SD-STR-E18-552-555_Schedule.pdf",
                  category: "bar_bending_schedule",
                  relevance_to_task: "primary",
                  extraction_method: "merged_extraction",
                  status_label: "Partial",
                  ai_status: "partial",
                  deterministic_status: "succeeded",
                  total_chunks: 3,
                  successful_chunks: 1,
                  failed_chunks: 1,
                  blocked_by_quota_chunks: 1,
                  pages_processed: 12,
                  tables_detected: 12,
                  tables_processed: 12,
                  ocr_status: "not_needed",
                  ai_extracted_count: 24,
                  deterministic_extracted_count: 546,
                  reconciled_count: 16,
                  conflicting_count: 2,
                  missing_fields_count: 1,
                  failure_reason: "Quota exhausted on chunk 2",
                  summary: "Extracted BS 8666 BBS schedule tables.",
                  annotations: ["BS 8666 - 2005"],
                  missing_fields: ["beam_span"],
                  extracted_count: 546,
                },
                {
                  document_id: "d-2",
                  filename: "broken_scan.pdf",
                  category: "structural_drawing",
                  extraction_method: "deterministic_regex_extraction",
                  status_label: "Extraction failed",
                  ai_status: "failed",
                  deterministic_status: "empty",
                  pages_processed: 1,
                  tables_detected: 0,
                  tables_processed: 0,
                  ocr_status: "ocr_required",
                  ai_extracted_count: 0,
                  deterministic_extracted_count: 0,
                  reconciled_count: 0,
                  conflicting_count: 0,
                  missing_fields_count: 0,
                  failure_reason: "Gemini API quota exceeded: billing limit reached",
                  warnings: ["OCR required for scanned page 1"],
                  summary: "Fallback could not read scanned drawing.",
                  extracted_count: 0,
                },
              ],
            },
          },
        ];
      }
      return [];
    });

    renderPage(<ProcessingWorkspacePage />);
    expect(await screen.findByText("AIBC-J241-SD-STR-E18-552-555_Schedule.pdf")).toBeInTheDocument();
    expect(screen.getByText(/Primary for task/i)).toBeInTheDocument();
    expect(screen.getByText(/1\/3 ok • 2 inc/i)).toBeInTheDocument();
    expect(screen.getByText(/12p • 12\/12t/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /retry failed chunks/i })).toBeInTheDocument();
    expect(screen.getByText(/Gemini API quota exceeded: billing limit reached/i)).toBeInTheDocument();
    expect(screen.getByText(/OCR required for scanned page 1/i)).toBeInTheDocument();

    const dlSpy = vi.spyOn(apiClient, "downloadWithAuth").mockResolvedValue(undefined);
    await userEvent.click(screen.getByRole("button", { name: /export analysis pdf/i }));
    await waitFor(() => {
      expect(dlSpy).toHaveBeenCalledWith(
        expect.stringContaining("/projects/proj-1/analysis-report/pdf?task_type=beam_reinforcement_detail"),
        expect.stringContaining("complete_analysis_report.pdf")
      );
    });
  });

  it("renders conflict group context, missing-field explanations, and alias approval on ValidationPage", async () => {
    const apiSpy = vi.spyOn(apiClient, "apiRequest").mockImplementation(async (path: string, opts?: RequestInit) => {
      if (path.includes("/approve-alias") && opts?.method === "POST") {
        return {
          member_id: "C1",
          canonical_key: "column:C1",
          member_type: "column",
          member_type_label: "Column",
          aliases: [{ alias: "C1", target_member_id: "C-C1-GF", status: "approved" }],
          classification_source: "alias_approved:pe@test.io",
          classification_confidence: 1,
          classification_status: "confirmed",
          supporting_sources: ["column_schedule.xlsx"],
          review_status: "approved",
          needs_human_review: false,
        };
      }
      if (path.includes("/validation")) {
        return {
          project_id: "proj-1",
          task_type: "column_reinforcement_detail",
          overall_status: "Conflicting Data",
          available_inputs: ["width"],
          required_inputs: ["width", "length"],
          missing_items: [
            {
              id: "m-1",
              project_id: "proj-1",
              task_type: "column_reinforcement_detail",
              member_id: "C1",
              field_name: "width",
              severity: "critical",
              description: "Column section width (mm) is required.",
              is_resolved: false,
              resolution_source: null,
              created_at: "2026-12-21T10:00:00Z",
            },
          ],
          validation_results: [
            {
              id: "vr-1",
              project_id: "proj-1",
              task_type: "column_reinforcement_detail",
              member_id: "C-A1-GF",
              rule_code: "CROSS_DOC_CONFLICT",
              status: "conflict",
              message: "Conflicting values for C-A1-GF.tie_spacing [tie, confinement]: 100 vs 150",
              details: {
                group: {
                  canonical_member_key: "column:C-A1-GF@GF",
                  reinforcement_position: "tie",
                  reinforcement_zone: "confinement",
                  level: "GF",
                },
                values: [
                  { record_id: "r1", value: "100", unit: "mm", source: "sched.xlsx" },
                  { record_id: "r2", value: "150", unit: "mm", source: "bbs.xlsx" },
                ],
              },
              created_at: "2026-12-21T10:00:00Z",
            },
          ],
          conflict_count: 1,
          project_conflict_groups_count: 4,
          duplicate_evidence_count: 2,
          unverified_count: 1,
          missing_field_explanations: [
            {
              missing_field: "width",
              expected_member: "C1",
              expected_member_type: "column",
              candidate_member: "C-C1-GF",
              candidate_member_type: "column",
              candidate_value: "450 mm",
              candidate_source: "column_schedule.xlsx",
              mapping_status: "unmapped_candidate",
              can_approve_alias: true,
              reason_not_accepted: "No engineer-approved alias mapping links C1 to C-C1-GF.",
            },
          ],
        };
      }
      return [];
    });

    renderPage(<ValidationPage />);
    expect(await screen.findByText(/Project-wide: 4/i)).toBeInTheDocument();
    expect(screen.getByText(/Dup\. ignored: 2/i)).toBeInTheDocument();
    expect(screen.getByText(/Pos: tie/i)).toBeInTheDocument();
    expect(screen.getByText(/Zone: confinement/i)).toBeInTheDocument();
    expect(screen.getByText(/Level: GF/i)).toBeInTheDocument();
    expect(screen.getByText(/Related Candidate Mappings/i)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /approve alias mapping/i }));
    await waitFor(() => {
      expect(apiSpy).toHaveBeenCalledWith(
        "/projects/proj-1/members/C1/approve-alias",
        expect.objectContaining({ method: "POST" })
      );
    });
  });
});
