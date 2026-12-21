from datetime import datetime
from typing import Optional

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, new_uuid


class ExtractedRecord(Base, TimestampMixin):
    __tablename__ = "extracted_records"
    __table_args__ = (
        Index("ix_extracted_project_owner", "project_id", "owner_id"),
        Index("ix_extracted_project_owner_created_id", "project_id", "owner_id", "created_at", "id"),
        Index("ix_extracted_project_status_inferred", "project_id", "owner_id", "verification_status", "is_inferred"),
        Index("ix_extracted_project_member_field", "project_id", "owner_id", "member_id", "field_name"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    document_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="SET NULL"), nullable=True
    )
    member_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    member_type: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    field_name: Mapped[str] = mapped_column(String(128), nullable=False)
    field_value: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    unit: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    source_reference: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    original_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    extraction_method: Mapped[str] = mapped_column(
        String(64), default="deterministic_parser", nullable=False
    )
    confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    verification_status: Mapped[str] = mapped_column(
        String(32), default="unverified", nullable=False
    )
    is_inferred: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    normalized_value: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    normalized_unit: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    drawing_number: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    revision: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    level: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    reinforcement_position: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    reinforcement_zone: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    canonical_member_key: Mapped[Optional[str]] = mapped_column(String(160), nullable=True, index=True)
    evidence_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    reviewed_by_user_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)
    reviewed_by: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    review_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class EngineeringPropertyReview(Base, TimestampMixin):
    """Engineer review & consolidated property state separate from raw source observations."""

    __tablename__ = "engineering_property_reviews"
    __table_args__ = (
        Index("ix_prop_review_proj_owner", "project_id", "owner_id"),
        Index(
            "ix_prop_review_lookup",
            "project_id",
            "owner_id",
            "canonical_member_key",
            "canonical_field",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    canonical_member_key: Mapped[str] = mapped_column(String(160), nullable=False)
    member_id: Mapped[str] = mapped_column(String(64), nullable=False)
    member_type: Mapped[str] = mapped_column(String(64), nullable=False)
    canonical_field: Mapped[str] = mapped_column(String(128), nullable=False)
    reinforcement_position: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    reinforcement_zone: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    review_status: Mapped[str] = mapped_column(String(32), default="unverified", nullable=False)
    consolidated_value: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    consolidated_unit: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    corrected_value: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    corrected_unit: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    correction_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    correction_provenance: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    selected_evidence_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    reviewed_by_user_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)
    reviewed_by: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    review_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class ExtractionChunk(Base, TimestampMixin):
    __tablename__ = "extraction_chunks"
    __table_args__ = (
        Index("ix_ext_chunks_doc_hash_ver", "document_id", "content_hash", "extraction_version"),
        Index("ix_ext_chunks_proj_owner_status", "project_id", "owner_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    document_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    source_reference: Mapped[str] = mapped_column(String(255), nullable=False)
    section_context: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    extraction_version: Mapped[str] = mapped_column(String(64), nullable=False)
    extraction_method: Mapped[str] = mapped_column(String(64), default="pending", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error_category: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    last_error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    next_retry_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    extracted_payload: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)


class StructuralMember(Base, TimestampMixin):
    __tablename__ = "structural_members"
    __table_args__ = (Index("ix_members_project_owner", "project_id", "owner_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    member_code: Mapped[str] = mapped_column(String(64), nullable=False)
    member_type: Mapped[str] = mapped_column(String(64), nullable=False)
    concrete_grade: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    steel_grade: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    units: Mapped[str] = mapped_column(String(16), default="mm", nullable=False)
    dimensions_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    approval_status: Mapped[str] = mapped_column(
        String(32), default="pending_review", nullable=False
    )
    canonical_key: Mapped[Optional[str]] = mapped_column(String(160), nullable=True, index=True)
    level: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    drawing_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    revision: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    aliases_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)


class ReinforcementRecord(Base, TimestampMixin):
    __tablename__ = "reinforcement_records"
    __table_args__ = (Index("ix_reinf_project_owner", "project_id", "owner_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    member_id: Mapped[str] = mapped_column(String(64), nullable=False)
    layer_position: Mapped[str] = mapped_column(String(64), nullable=False)
    bar_mark: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    bar_diameter_mm: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    spacing_mm: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    quantity: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    source_reference: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    verification_status: Mapped[str] = mapped_column(
        String(32), default="unverified", nullable=False
    )


class Schedule(Base, TimestampMixin):
    __tablename__ = "schedules"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    owner_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    document_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="SET NULL"), nullable=True
    )
    schedule_type: Mapped[str] = mapped_column(String(64), nullable=False)
    rows_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)


class ValidationResult(Base, TimestampMixin):
    __tablename__ = "validation_results"
    __table_args__ = (Index("ix_validation_project_owner", "project_id", "owner_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    task_type: Mapped[str] = mapped_column(String(64), nullable=False)
    member_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    rule_code: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)


class MissingInformation(Base, TimestampMixin):
    __tablename__ = "missing_information"
    __table_args__ = (Index("ix_missing_project_owner", "project_id", "owner_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    task_type: Mapped[str] = mapped_column(String(64), nullable=False)
    member_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    field_name: Mapped[str] = mapped_column(String(128), nullable=False)
    severity: Mapped[str] = mapped_column(String(32), default="critical", nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    is_resolved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    resolution_source: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
