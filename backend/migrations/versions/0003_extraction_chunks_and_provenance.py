"""Add persistent extraction_chunks table and provenance columns on extracted_records.

Revision ID: 0003_extraction_chunks
Revises: 0002_add_pagination_indexes
Create Date: 2026-12-21
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003_extraction_chunks"
down_revision: Union[str, None] = "0002_add_pagination_indexes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "extraction_chunks",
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
        sa.Column(
            "document_id",
            sa.String(length=36),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("source_reference", sa.String(length=255), nullable=False),
        sa.Column("section_context", sa.String(length=255), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("extraction_version", sa.String(length=64), nullable=False),
        sa.Column("extraction_method", sa.String(length=64), nullable=False, server_default="pending"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error_category", sa.String(length=64), nullable=True),
        sa.Column("last_error_message", sa.Text(), nullable=True),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("extracted_payload", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_ext_chunks_doc_hash_ver",
        "extraction_chunks",
        ["document_id", "content_hash", "extraction_version"],
    )
    op.create_index(
        "ix_ext_chunks_proj_owner_status",
        "extraction_chunks",
        ["project_id", "owner_id", "status"],
    )

    with op.batch_alter_table("extracted_records") as batch_op:
        batch_op.add_column(sa.Column("normalized_value", sa.String(length=128), nullable=True))
        batch_op.add_column(sa.Column("normalized_unit", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("drawing_number", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("revision", sa.String(length=32), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("extracted_records") as batch_op:
        batch_op.drop_column("revision")
        batch_op.drop_column("drawing_number")
        batch_op.drop_column("normalized_unit")
        batch_op.drop_column("normalized_value")

    op.drop_index("ix_ext_chunks_proj_owner_status", table_name="extraction_chunks")
    op.drop_index("ix_ext_chunks_doc_hash_ver", table_name="extraction_chunks")
    op.drop_table("extraction_chunks")
