import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

from app.core.config import get_settings


def test_alembic_upgrade_head_creates_all_tables(tmp_path: Path):
    db_file = tmp_path / "alembic_test.db"
    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_file}"
    get_settings.cache_clear()

    backend_dir = Path(__file__).resolve().parent.parent
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "migrations"))

    command.upgrade(alembic_cfg, "head")

    sync_engine = create_engine(f"sqlite:///{db_file}")
    inspector = inspect(sync_engine)
    tables = set(inspector.get_table_names())
    sync_engine.dispose()

    expected = {
        "users",
        "refresh_tokens",
        "password_reset_tokens",
        "projects",
        "documents",
        "document_versions",
        "document_chunks",
        "extraction_chunks",
        "embeddings",
        "engineering_property_reviews",
        "extracted_records",
        "structural_members",
        "reinforcement_records",
        "schedules",
        "validation_results",
        "missing_information",
        "processing_jobs",
        "workflow_checkpoints",
        "generated_drawings",
        "generated_schedules",
        "review_records",
        "audit_logs",
    }
    assert expected.issubset(tables)
    ext_indexes = {idx["name"] for idx in inspector.get_indexes("extracted_records")}
    assert {
        "ix_extracted_project_owner_created_id",
        "ix_extracted_project_status_inferred",
        "ix_extracted_project_member_field",
    }.issubset(ext_indexes)
    doc_indexes = {idx["name"] for idx in inspector.get_indexes("documents")}
    assert {
        "ix_documents_project_owner_created_id",
        "ix_documents_project_cat_status",
    }.issubset(doc_indexes)
    ext_cols = {c["name"] for c in inspector.get_columns("extracted_records")}
    assert {
        "normalized_value",
        "normalized_unit",
        "drawing_number",
        "revision",
        "level",
        "reinforcement_position",
        "reinforcement_zone",
        "canonical_member_key",
        "evidence_hash",
    }.issubset(ext_cols)
    mem_cols = {c["name"] for c in inspector.get_columns("structural_members")}
    assert {"canonical_key", "level", "drawing_id", "revision", "aliases_json"}.issubset(mem_cols)

    command.downgrade(alembic_cfg, "0001_initial_schema")
    command.upgrade(alembic_cfg, "head")
    get_settings.cache_clear()
