"""Add composite indexes supporting server-side pagination and filter queries.

Revision ID: 0002_add_pagination_indexes
Revises: 0001_initial_schema
Create Date: 2026-12-18
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0002_add_pagination_indexes"
down_revision: Union[str, None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        "ix_extracted_project_owner_created_id",
        "extracted_records",
        ["project_id", "owner_id", "created_at", "id"],
    )
    op.create_index(
        "ix_extracted_project_status_inferred",
        "extracted_records",
        ["project_id", "owner_id", "verification_status", "is_inferred"],
    )
    op.create_index(
        "ix_extracted_project_member_field",
        "extracted_records",
        ["project_id", "owner_id", "member_id", "field_name"],
    )
    op.create_index(
        "ix_documents_project_owner_created_id",
        "documents",
        ["project_id", "owner_id", "created_at", "id"],
    )
    op.create_index(
        "ix_documents_project_cat_status",
        "documents",
        ["project_id", "owner_id", "category", "processing_status"],
    )
    op.create_index(
        "ix_gen_schedules_project_owner_barmark",
        "generated_schedules",
        ["project_id", "owner_id", "bar_mark", "id"],
    )
    op.create_index(
        "ix_gen_schedules_project_member",
        "generated_schedules",
        ["project_id", "owner_id", "member_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_gen_schedules_project_member", table_name="generated_schedules")
    op.drop_index("ix_gen_schedules_project_owner_barmark", table_name="generated_schedules")
    op.drop_index("ix_documents_project_cat_status", table_name="documents")
    op.drop_index("ix_documents_project_owner_created_id", table_name="documents")
    op.drop_index("ix_extracted_project_member_field", table_name="extracted_records")
    op.drop_index("ix_extracted_project_status_inferred", table_name="extracted_records")
    op.drop_index("ix_extracted_project_owner_created_id", table_name="extracted_records")
