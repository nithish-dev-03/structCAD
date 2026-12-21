"""Add property-level engineering review table and evidence reviewer attribution columns.

Revision ID: 0005_property_review
Revises: 0004_canonical_identity
Create Date: 2026-12-21
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005_property_review"
down_revision: Union[str, None] = "0004_canonical_identity"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("extracted_records") as batch_op:
        batch_op.add_column(sa.Column("reviewed_by_user_id", sa.String(length=36), nullable=True))
        batch_op.add_column(sa.Column("reviewed_by", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("review_reason", sa.Text(), nullable=True))

    op.create_table(
        "engineering_property_reviews",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "project_id",
            sa.String(length=36),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "owner_id",
            sa.String(length=36),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("canonical_member_key", sa.String(length=160), nullable=False),
        sa.Column("member_id", sa.String(length=64), nullable=False),
        sa.Column("member_type", sa.String(length=64), nullable=False),
        sa.Column("canonical_field", sa.String(length=128), nullable=False),
        sa.Column("reinforcement_position", sa.String(length=64), nullable=True),
        sa.Column("reinforcement_zone", sa.String(length=64), nullable=True),
        sa.Column("review_status", sa.String(length=32), nullable=False, server_default="unverified"),
        sa.Column("consolidated_value", sa.Text(), nullable=True),
        sa.Column("consolidated_unit", sa.String(length=32), nullable=True),
        sa.Column("corrected_value", sa.Text(), nullable=True),
        sa.Column("corrected_unit", sa.String(length=32), nullable=True),
        sa.Column("correction_reason", sa.Text(), nullable=True),
        sa.Column("correction_provenance", sa.String(length=255), nullable=True),
        sa.Column("selected_evidence_ids", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("reviewed_by_user_id", sa.String(length=36), nullable=True),
        sa.Column("reviewed_by", sa.String(length=255), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_prop_review_proj_owner",
        "engineering_property_reviews",
        ["project_id", "owner_id"],
    )
    op.create_index(
        "ix_prop_review_lookup",
        "engineering_property_reviews",
        ["project_id", "owner_id", "canonical_member_key", "canonical_field"],
    )


def downgrade() -> None:
    op.drop_index("ix_prop_review_lookup", table_name="engineering_property_reviews")
    op.drop_index("ix_prop_review_proj_owner", table_name="engineering_property_reviews")
    op.drop_table("engineering_property_reviews")

    with op.batch_alter_table("extracted_records") as batch_op:
        batch_op.drop_column("review_reason")
        batch_op.drop_column("reviewed_at")
        batch_op.drop_column("reviewed_by")
        batch_op.drop_column("reviewed_by_user_id")
