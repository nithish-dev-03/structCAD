"""Add canonical member identity, context, and evidence deduplication columns.

Revision ID: 0004_canonical_identity
Revises: 0003_extraction_chunks
Create Date: 2026-12-21
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004_canonical_identity"
down_revision: Union[str, None] = "0003_extraction_chunks"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("extracted_records") as batch_op:
        batch_op.add_column(sa.Column("level", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("reinforcement_position", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("reinforcement_zone", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("canonical_member_key", sa.String(length=160), nullable=True))
        batch_op.add_column(sa.Column("evidence_hash", sa.String(length=64), nullable=True))
        batch_op.create_index("ix_extracted_records_canonical_member_key", ["canonical_member_key"])
        batch_op.create_index("ix_extracted_records_evidence_hash", ["evidence_hash"])

    with op.batch_alter_table("structural_members") as batch_op:
        batch_op.add_column(sa.Column("canonical_key", sa.String(length=160), nullable=True))
        batch_op.add_column(sa.Column("level", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("drawing_id", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("revision", sa.String(length=32), nullable=True))
        batch_op.add_column(
            sa.Column("aliases_json", sa.JSON(), nullable=False, server_default=sa.text("'[]'"))
        )
        batch_op.create_index("ix_structural_members_canonical_key", ["canonical_key"])


def downgrade() -> None:
    with op.batch_alter_table("structural_members") as batch_op:
        batch_op.drop_index("ix_structural_members_canonical_key")
        batch_op.drop_column("aliases_json")
        batch_op.drop_column("revision")
        batch_op.drop_column("drawing_id")
        batch_op.drop_column("level")
        batch_op.drop_column("canonical_key")

    with op.batch_alter_table("extracted_records") as batch_op:
        batch_op.drop_index("ix_extracted_records_evidence_hash")
        batch_op.drop_index("ix_extracted_records_canonical_member_key")
        batch_op.drop_column("evidence_hash")
        batch_op.drop_column("canonical_member_key")
        batch_op.drop_column("reinforcement_zone")
        batch_op.drop_column("reinforcement_position")
        batch_op.drop_column("level")
