from datetime import datetime
from typing import Optional

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, new_uuid


class ProcessingJob(Base, TimestampMixin):
    __tablename__ = "processing_jobs"
    __table_args__ = (Index("ix_jobs_project_owner", "project_id", "owner_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    job_type: Mapped[str] = mapped_column(String(64), default="langgraph_pipeline", nullable=False)
    task_type: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="queued", nullable=False)
    current_stage: Mapped[str] = mapped_column(String(64), default="queued", nullable=False)
    progress_percent: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    logs: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    result_summary: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    requires_human_action: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class WorkflowCheckpoint(Base, TimestampMixin):
    __tablename__ = "workflow_checkpoints"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    job_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("processing_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    thread_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    node_name: Mapped[str] = mapped_column(String(64), nullable=False)
    state_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    is_interrupted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class GeneratedDrawing(Base, TimestampMixin):
    __tablename__ = "generated_drawings"
    __table_args__ = (Index("ix_drawings_project_owner", "project_id", "owner_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    member_id: Mapped[str] = mapped_column(String(64), nullable=False)
    drawing_type: Mapped[str] = mapped_column(String(64), nullable=False)
    file_format: Mapped[str] = mapped_column(String(16), default="dxf", nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    units: Mapped[str] = mapped_column(String(16), default="mm", nullable=False)
    approval_status: Mapped[str] = mapped_column(
        String(32), default="pending_review", nullable=False
    )
    ir_payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    validation_report: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)


class GeneratedSchedule(Base, TimestampMixin):
    __tablename__ = "generated_schedules"
    __table_args__ = (
        Index("ix_gen_schedules_project_owner", "project_id", "owner_id"),
        Index("ix_gen_schedules_project_owner_barmark", "project_id", "owner_id", "bar_mark", "id"),
        Index("ix_gen_schedules_project_member", "project_id", "owner_id", "member_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    drawing_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("generated_drawings.id", ondelete="SET NULL"), nullable=True
    )
    member_id: Mapped[str] = mapped_column(String(64), nullable=False)
    bar_mark: Mapped[str] = mapped_column(String(32), nullable=False)
    bar_diameter_mm: Mapped[float] = mapped_column(Float, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    cut_length_mm: Mapped[float] = mapped_column(Float, nullable=False)
    shape_code: Mapped[str] = mapped_column(String(32), nullable=False)
    bending_dimensions: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    total_length_m: Mapped[float] = mapped_column(Float, nullable=False)
    total_weight_kg: Mapped[float] = mapped_column(Float, nullable=False)
    approval_status: Mapped[str] = mapped_column(
        String(32), default="pending_review", nullable=False
    )
    source_reference: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)


class ReviewRecord(Base, TimestampMixin):
    __tablename__ = "review_records"
    __table_args__ = (Index("ix_reviews_project_owner", "project_id", "owner_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    target_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_id: Mapped[str] = mapped_column(String(36), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    reviewer_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    comments: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    snapshot_data: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
