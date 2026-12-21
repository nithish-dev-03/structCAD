from typing import Optional

from pydantic import BaseModel, Field


class ExtractedFieldItem(BaseModel):
    member_id: Optional[str] = Field(
        default=None,
        description="Structural member identifier such as F1, B1, C1, DS-01, G1-S1, PC-P1, BP-P1-1, A1.",
    )
    member_type: Optional[str] = Field(
        default=None,
        description=(
            "Canonical member type: isolated_footing, deck_slab, beam, longitudinal_girder, "
            "cross_beam, column, pier, pile_cap, bored_pile, abutment, staircase, or unknown."
        ),
    )
    field_name: str = Field(
        description=(
            "Canonical engineering field name, e.g. width, depth, length, thickness, span, clear_cover, "
            "concrete_grade, steel_grade, longitudinal_bar_diameter, longitudinal_bar_quantity, "
            "tie_diameter, tie_spacing, bottom_bar_diameter, bottom_bar_spacing, bottom_bar_quantity, "
            "top_bar_diameter, top_bar_spacing, top_bar_quantity, stirrup_diameter, stirrup_spacing, "
            "bar_mark, shape_code, cut_length, bar_quantity, bbs_bar_diameter."
        )
    )
    field_value: Optional[str] = Field(
        default=None,
        description="Extracted value verbatim from source. MUST be null if not explicitly present.",
    )
    unit: Optional[str] = Field(
        default=None, description="Unit if explicitly stated (e.g. mm, m, MPa, nos, kg)."
    )
    source_reference: Optional[str] = Field(
        default=None, description="Page, sheet, table, row, or CAD layer reference."
    )
    original_text: Optional[str] = Field(
        default=None, description="Exact source snippet supporting this extraction."
    )
    confidence: float = Field(
        default=0.75,
        ge=0.0,
        le=1.0,
        description="Extraction confidence indicator (never proof of engineering correctness).",
    )
    is_inferred: bool = Field(
        default=False,
        description="True only if indirectly derived rather than directly stated in the document.",
    )
    extraction_method: Optional[str] = Field(
        default=None,
        description="Actual provenance origin (e.g. gemini_structured_extraction, deterministic_table_extraction).",
    )
    evidence_notes: Optional[str] = Field(
        default=None,
        description="Optional reconciliation or conflict diagnostic notes preserving both sources.",
    )


class GeminiLLMExtractionPayload(BaseModel):
    """Focused schema sent to Gemini with_structured_output so internal diagnostics don't bloat prompts."""

    detected_document_type: str = Field(default="unclassified")
    drawing_number: Optional[str] = None
    revision: Optional[str] = None
    summary: Optional[str] = Field(
        default=None,
        description="Concise 1-2 sentence plain-English engineering summary of explicit contents in the document.",
    )
    annotations: list[str] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    items: list[ExtractedFieldItem] = Field(default_factory=list)


class StructuredEngineeringExtraction(BaseModel):
    detected_document_type: str = Field(default="unclassified")
    drawing_number: Optional[str] = None
    revision: Optional[str] = None
    summary: Optional[str] = Field(
        default=None,
        description="Concise 1-2 sentence plain-English engineering summary of explicit contents in the document.",
    )
    annotations: list[str] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    items: list[ExtractedFieldItem] = Field(default_factory=list)
    extraction_method: str = Field(default="gemini_structured_extraction")
    ai_status: str = Field(default="succeeded")
    deterministic_status: str = Field(default="empty")
    fallback_used: bool = Field(default=False)
    failure_reason: Optional[str] = None
    error_category: Optional[str] = None
    chunks_processed: int = Field(default=1)
    ai_extracted_count: int = Field(default=0)
    deterministic_extracted_count: int = Field(default=0)
    reconciled_count: int = Field(default=0)
    conflict_count: int = Field(default=0)
