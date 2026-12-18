from typing import Literal, Optional, Union

from pydantic import BaseModel, Field, model_validator


class ReinforcementSpec(BaseModel):
    """Typed reinforcement layer/group specification with provenance."""

    bar_mark: str
    bar_mark_source: Literal["source_provided", "system_reference"] = "source_provided"
    diameter_mm: float = Field(gt=0)
    spacing_mm: Optional[float] = Field(default=None, gt=0)
    quantity: Optional[int] = Field(default=None, gt=0)
    quantity_source: Literal["source_provided", "derived"] = "source_provided"
    quantity_rule: Optional[str] = None
    shape_code: Optional[str] = None
    cut_length_mm: Optional[float] = Field(default=None, gt=0)
    bending_dimensions: Optional[dict[str, float]] = None
    anchorage_mm: Optional[float] = Field(default=None, ge=0)
    bar_arrangement: Optional[str] = None
    layer: Optional[str] = None
    source: str = "structural_input"
    source_document: Optional[str] = None
    verification_status: Literal["verified", "user_provided"] = "verified"

    @model_validator(mode="after")
    def _validate_spacing_or_quantity(self) -> "ReinforcementSpec":
        if self.spacing_mm is None and self.quantity is None:
            raise ValueError(
                f"ReinforcementSpec '{self.bar_mark}' must supply either spacing_mm or quantity."
            )
        return self


class FootingDetailIR(BaseModel):
    """Validated member-specific Intermediate Representation for structural footings."""

    member_kind: Literal["footing"] = "footing"
    member_id: str
    footing_type: Literal["isolated_footing", "combined_footing", "pad_footing"] = "isolated_footing"
    width_mm: float = Field(gt=0)
    length_mm: float = Field(gt=0)
    thickness_mm: float = Field(gt=0)
    clear_cover_mm: float = Field(gt=0)
    side_cover_mm: Optional[float] = Field(default=None, gt=0)
    bottom_longitudinal: ReinforcementSpec
    bottom_transverse: Optional[ReinforcementSpec] = None
    top_longitudinal: Optional[ReinforcementSpec] = None
    top_transverse: Optional[ReinforcementSpec] = None
    top_reinforcement_specified: bool = False
    concrete_grade: Optional[str] = None
    steel_grade: Optional[str] = None
    bbs_references: list[str] = Field(default_factory=list)
    source_documents: list[str] = Field(default_factory=list)
    verification_status: str = "verified"

    @model_validator(mode="after")
    def _validate_cover_geometry(self) -> "FootingDetailIR":
        eff_side = self.side_cover_mm or self.clear_cover_mm
        if eff_side * 2 >= self.width_mm or eff_side * 2 >= self.length_mm:
            raise ValueError(
                "Footing side cover exceeds half the footing plan width or length."
            )
        if self.clear_cover_mm * 2 >= self.thickness_mm:
            raise ValueError("Footing clear cover exceeds half the footing thickness.")
        return self


class BeamStirrupZone(BaseModel):
    """Reinforcement stirrup spacing zone along a beam span."""

    zone_name: str
    start_ratio: float = Field(ge=0.0, lt=1.0)
    end_ratio: float = Field(gt=0.0, le=1.0)
    diameter_mm: float = Field(gt=0)
    spacing_mm: float = Field(gt=0)
    legs: int = Field(default=2, ge=2)
    bar_mark: Optional[str] = None
    source: str = "structural_input"

    @model_validator(mode="after")
    def _validate_ratios(self) -> "BeamStirrupZone":
        if self.end_ratio <= self.start_ratio:
            raise ValueError(f"Invalid stirrup zone ratios for '{self.zone_name}'.")
        return self


class BeamDetailIR(BaseModel):
    """Validated member-specific Intermediate Representation for structural beams."""

    member_kind: Literal["beam"] = "beam"
    member_id: str
    span_mm: float = Field(gt=0)
    width_mm: float = Field(gt=0)
    depth_mm: float = Field(gt=0)
    clear_cover_mm: float = Field(gt=0)
    bottom_longitudinal: ReinforcementSpec
    top_longitudinal: ReinforcementSpec
    side_face_reinforcement: Optional[ReinforcementSpec] = None
    stirrup_zones: list[BeamStirrupZone] = Field(min_length=1)
    anchorage_length_mm: Optional[float] = Field(default=None, ge=0)
    concrete_grade: Optional[str] = None
    steel_grade: Optional[str] = None
    bbs_references: list[str] = Field(default_factory=list)
    source_documents: list[str] = Field(default_factory=list)
    verification_status: str = "verified"

    @model_validator(mode="after")
    def _validate_beam_geometry(self) -> "BeamDetailIR":
        if self.clear_cover_mm * 2 >= self.width_mm or self.clear_cover_mm * 2 >= self.depth_mm:
            raise ValueError("Beam clear cover exceeds half the section width or depth.")
        if self.bottom_longitudinal.quantity is None or self.top_longitudinal.quantity is None:
            raise ValueError("Beam longitudinal reinforcement requires explicit bar quantities.")
        return self


class ColumnDetailIR(BaseModel):
    """Validated member-specific Intermediate Representation for structural columns."""

    member_kind: Literal["column"] = "column"
    member_id: str
    width_mm: float = Field(gt=0)
    depth_mm: float = Field(gt=0)
    height_mm: Optional[float] = Field(default=None, gt=0)
    clear_cover_mm: float = Field(gt=0)
    longitudinal_bars: ReinforcementSpec
    tie_diameter_mm: float = Field(gt=0)
    tie_spacing_mm: float = Field(gt=0)
    tie_bar_mark: Optional[str] = None
    tie_configuration: str = "closed_rect_tie"
    confinement_zone_spacing_mm: Optional[float] = Field(default=None, gt=0)
    confinement_zone_length_mm: Optional[float] = Field(default=None, gt=0)
    lap_splice_length_mm: Optional[float] = Field(default=None, ge=0)
    concrete_grade: Optional[str] = None
    steel_grade: Optional[str] = None
    bbs_references: list[str] = Field(default_factory=list)
    source_documents: list[str] = Field(default_factory=list)
    verification_status: str = "verified"

    @model_validator(mode="after")
    def _validate_column_geometry(self) -> "ColumnDetailIR":
        if self.clear_cover_mm * 2 >= self.width_mm or self.clear_cover_mm * 2 >= self.depth_mm:
            raise ValueError("Column clear cover exceeds half the column width or depth.")
        if self.longitudinal_bars.quantity is None or self.longitudinal_bars.quantity < 4:
            raise ValueError(
                "Rectangular columns require an explicit longitudinal bar_quantity >= 4."
            )
        return self


MemberDetailIR = Union[FootingDetailIR, BeamDetailIR, ColumnDetailIR]


class CADDrawingIR(BaseModel):
    """Structured CAD Intermediate Representation decoupled from AI extraction."""

    drawing_type: Literal[
        "footing_reinforcement_detail",
        "beam_reinforcement_detail",
        "column_reinforcement_detail",
    ]
    member_id: str
    units: Literal["mm", "m", "in", "ft"] = "mm"
    layer_standard: str = "AIA_STRUCTURAL"
    scale: str = "1:25"
    concrete_grade: Optional[str] = None
    steel_grade: Optional[str] = None
    dimensions_mm: dict[str, float]
    clear_cover_mm: float = Field(gt=0)
    reinforcement: dict[str, ReinforcementSpec]
    member_ir: Optional[MemberDetailIR] = None
    source_documents: list[str] = Field(default_factory=list)
    eligibility_status: str = "CAD_READY"
    approval_status: Literal["pending_review", "approved", "rejected"] = "pending_review"
