import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import * as apiClient from "@/lib/apiClient";
import { useWorkspaceStore } from "@/stores/workspaceStore";
import { DocumentAnalysisPage } from "@/features/extraction/DocumentAnalysisPage";

function renderAnalysis() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <DocumentAnalysisPage />
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("Consolidated Engineering Properties & Evidence Review UI", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    useWorkspaceStore.setState({
      activeProjectId: "proj-gold",
    });
  });

  it("renders consolidated Engineering Properties View, expands source evidence, reviews properties, and toggles Evidence Records View", async () => {
    let widthStatus: "unverified" | "verified" = "unverified";

    vi.spyOn(apiClient, "apiRequest").mockImplementation(async (path: string, opts?: RequestInit) => {
      if (path.includes("/properties/review") && opts?.method === "POST") {
        widthStatus = "verified";
        return {
          property_key: "column:C1|width||",
          canonical_member_key: "column:C1",
          member_id: "C1",
          member_type: "column",
          member_type_label: "Column",
          canonical_field: "width",
          display_label: "Width",
          consolidated_value: "300",
          consolidated_unit: "mm",
          review_status: "verified",
          corroborated: true,
          is_required: true,
          has_conflict: false,
          has_ambiguous_evidence: false,
          evidence_count: 2,
          duplicate_count: 0,
          independent_source_count: 2,
          distinct_values: ["300 mm"],
          sources: ["Column_Schedule.pdf#page=1", "Column_Schedule.xlsx!Columns:row=2"],
          documents: [],
          reviewed_by: "pe@struct.io",
          reviewed_at: "2026-12-21T12:00:00Z",
          evidence_records: [],
        };
      }
      if (path.includes("/properties")) {
        return {
          items: [
            {
              property_key: "column:C1|width||",
              canonical_member_key: "column:C1",
              member_id: "C1",
              member_type: "column",
              member_type_label: "Column",
              canonical_field: "width",
              display_label: "Width",
              consolidated_value: "300",
              consolidated_unit: "mm",
              review_status: widthStatus,
              corroborated: true,
              is_required: true,
              has_conflict: false,
              has_ambiguous_evidence: false,
              evidence_count: 2,
              duplicate_count: 0,
              independent_source_count: 2,
              distinct_values: ["300 mm"],
              sources: ["Column_Schedule.pdf#page=1", "Column_Schedule.xlsx!Columns:row=2"],
              documents: [],
              reviewed_by: widthStatus === "verified" ? "pe@struct.io" : null,
              evidence_records: [
                {
                  record_id: "rec-pdf-1",
                  document_id: "doc-pdf",
                  document_filename: "Column_Schedule.pdf",
                  original_field_name: "width",
                  extracted_value: "300",
                  unit: "mm",
                  source_reference: "Column_Schedule.pdf#page=1#table=1#row=1",
                  extraction_method: "deterministic_table_extraction",
                  confidence: 0.96,
                  verification_status: widthStatus,
                  is_inferred: false,
                  evidence_role: "primary",
                },
                {
                  record_id: "rec-xlsx-1",
                  document_id: "doc-xlsx",
                  document_filename: "Column_Schedule.xlsx",
                  original_field_name: "width",
                  extracted_value: "300",
                  unit: "mm",
                  source_reference: "Column_Schedule.xlsx!Columns:row=2:col=width",
                  extraction_method: "deterministic_parser",
                  confidence: 1.0,
                  verification_status: widthStatus,
                  is_inferred: false,
                  evidence_role: "independent_corroboration",
                },
              ],
            },
          ],
          pagination: {
            page: 1,
            page_size: 25,
            total_items: 1,
            total_pages: 1,
            has_next: false,
            has_previous: false,
          },
          summary: {
            total_evidence_records: 132,
            unique_canonical_properties: 33,
            duplicate_evidence_records: 15,
            independently_corroborated_properties: 27,
            conflicting_property_groups: 0,
            missing_required_properties: 0,
            unverified_canonical_properties: widthStatus === "verified" ? 32 : 33,
            verified_canonical_properties: widthStatus === "verified" ? 1 : 0,
            rejected_properties: 0,
            needs_clarification_properties: 0,
            unverified_evidence_records: 132,
            verified_evidence_records: 0,
            counting_explanation:
              "33 unique canonical member properties consolidated from 132 raw evidence observations.",
          },
        };
      }
      if (path.includes("/evidence/rec-pdf-1/source-preview")) {
        return {
          record_id: "rec-pdf-1",
          document_id: "doc-pdf",
          filename: "Column_Schedule.pdf",
          file_extension: ".pdf",
          source_reference: "Column_Schedule.pdf#page=1#table=1#row=1",
          page_number: 1,
          preview_kind: "pdf_page",
          text_excerpt: "Column C1: 300x450, 8-T16",
          table_rows: [],
        };
      }
      if (path.includes("/documents")) {
        return { items: [], pagination: { page: 1, page_size: 100, total_items: 6, total_pages: 1, has_next: false, has_previous: false } };
      }
      if (path.includes("/jobs")) {
        return [];
      }
      if (path.includes("/extractions")) {
        return {
          items: [
            {
              id: "rec-pdf-1",
              project_id: "proj-gold",
              document_id: "doc-pdf",
              member_id: "C1",
              member_type: "column",
              field_name: "width",
              field_value: "300",
              unit: "mm",
              source_reference: "Column_Schedule.pdf#page=1#table=1#row=1",
              original_text: "300",
              extraction_method: "deterministic_table_extraction",
              confidence: 0.96,
              verification_status: widthStatus,
              is_inferred: false,
              notes: null,
              created_at: "2026-12-21T00:00:00Z",
            },
          ],
          pagination: {
            page: 1,
            page_size: 25,
            total_items: 132,
            total_pages: 6,
            has_next: true,
            has_previous: false,
          },
          summary: { total_all: 132, direct_facts_count: 132, inferred_or_unverified_count: 132, verified_count: 0 },
        };
      }
      return {};
    });

    renderAnalysis();

    await waitFor(() => {
      expect(screen.getByText(/33 unique canonical member properties/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/C1 – Column/i)).toBeInTheDocument();
    expect(screen.getByText(/2 sources corroborated/i)).toBeInTheDocument();

    // Expand evidence observations and inspect PDF source preview
    await userEvent.click(screen.getByRole("button", { name: /Evidence \(2\)/i }));
    await waitFor(() => {
      expect(screen.getAllByText(/Column_Schedule\.pdf/i).length).toBeGreaterThanOrEqual(1);
      expect(screen.getAllByText(/Corroborated Source/i).length).toBeGreaterThanOrEqual(1);
    });

    const inspectButtons = screen.getAllByRole("button", { name: /Inspect/i });
    await userEvent.click(inspectButtons[0]);
    await waitFor(() => {
      expect(screen.getByRole("dialog", { name: /Source Document Evidence Preview/i })).toBeInTheDocument();
      expect(screen.getByText(/Column C1: 300x450, 8-T16/i)).toBeInTheDocument();
    });
    await userEvent.click(screen.getByRole("button", { name: /Close preview/i }));

    // Accept consolidated property and verify reviewer identity appears
    await userEvent.click(screen.getByRole("button", { name: /Accept/i }));
    await waitFor(() => {
      expect(screen.getByText(/pe@struct.io/i)).toBeInTheDocument();
    });

    // Switch to raw Evidence Records View
    await userEvent.click(screen.getByRole("button", { name: /Evidence Records View/i }));
    await waitFor(() => {
      expect(screen.getByText(/Extracted Engineering Records/i)).toBeInTheDocument();
    });
  });
});
