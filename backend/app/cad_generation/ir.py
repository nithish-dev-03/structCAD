from typing import Literal, Optional

from pydantic import BaseModel, Field


class ReinforcementSpec(BaseModel):
    bar_mark: str
    diameter_mm: float = Field(gt=0)
    spacing_mm: float = Field(gt=0)
    quantity: Optional[int] = Field(default=None, gt=0)
    source: str = "structural_input"


class CADDrawingIR(BaseModel):
    """Structured CAD Intermediate Representation decoupled from AI extraction."""

    drawing_type: Literal[
        "footing_reinforcement_detail",
        "beam_reinforcement_detail",
        "column_reinforcement_detail",
    ]
    member_id: str
    units: Literal["mm", "m", "in"] = "mm"
    layer_standard: str = "AIA_STRUCTURAL"
    scale: str = "1:25"
    concrete_grade: Optional[str] = None
    steel_grade: Optional[str] = None
    dimensions_mm: dict[str, float]
    clear_cover_mm: float = Field(gt=0)
    reinforcement: dict[str, ReinforcementSpec]
    approval_status: Literal["pending_review", "approved", "rejected"] = "pending_review"
