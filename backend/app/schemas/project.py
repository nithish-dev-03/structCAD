from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

DocumentCategoryLiteral = Literal[
    "architectural_drawing",
    "structural_drawing",
    "reinforcement_drawing",
    "foundation_drawing",
    "beam_column_detail",
    "bar_bending_schedule",
    "reinforcement_schedule",
    "spreadsheet",
    "specification",
    "reference_cad",
    "other",
    "unclassified",
]


class ProjectCreate(BaseModel):
    name: str = Field(min_length=2, max_length=255)
    code: str = Field(min_length=1, max_length=64)
    client_name: Optional[str] = Field(default=None, max_length=255)
    design_standard: str = Field(default="IS 456:2000", max_length=64)
    default_units: Literal["mm", "m", "in", "ft"] = "mm"
    description: Optional[str] = None


class ProjectUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=255)
    code: Optional[str] = Field(default=None, min_length=1, max_length=64)
    client_name: Optional[str] = Field(default=None, max_length=255)
    design_standard: Optional[str] = Field(default=None, max_length=64)
    default_units: Optional[Literal["mm", "m", "in", "ft"]] = None
    description: Optional[str] = None
    status: Optional[str] = Field(default=None, max_length=32)


class ProjectRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    owner_id: str
    name: str
    code: str
    client_name: Optional[str]
    design_standard: str
    default_units: str
    description: Optional[str]
    status: str
    created_at: datetime
    updated_at: datetime
    document_count: int = 0
    generation_count: int = 0


class DocumentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    filename: str
    file_extension: str
    mime_type: str
    file_size_bytes: int
    category: str
    processing_status: str
    parser_used: Optional[str]
    support_level: str
    error_message: Optional[str]
    metadata_json: Optional[dict[str, Any]]
    created_at: datetime
    updated_at: datetime


class DocumentUpdate(BaseModel):
    category: DocumentCategoryLiteral


class DashboardSummary(BaseModel):
    total_projects: int
    total_documents: int
    active_jobs: int
    completed_generations: int
    pending_reviews: int
    recent_activity: list[dict[str, Any]]
    job_status_breakdown: list[dict[str, Any]]
    project_document_stats: list[dict[str, Any]]
