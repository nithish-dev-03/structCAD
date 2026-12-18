# Database Schema & pgvector Design

The backend uses **PostgreSQL 16** with **SQLAlchemy 2.x (async)**, **Alembic** migrations, and the **pgvector** extension (`CREATE EXTENSION IF NOT EXISTS vector`).

## Core Tables

| Table | Purpose |
|---|---|
| `users` | Registered engineer accounts, hashed passwords, roles |
| `refresh_tokens` | Revocable JWT refresh token tracking (`token_jti`, expiry) |
| `password_reset_tokens` | Expiring single-use password reset tokens |
| `audit_logs` | Immutable action trail scoped by `user_id` and `project_id` |
| `projects` | Engineering project workspace (`owner_id`, `code`, `design_standard`, `default_units`) |
| `documents` | Uploaded file metadata, SHA-256 hash, parser status, support level, category |
| `document_versions` | Versioned document storage references |
| `document_chunks` | Source-referenced text segments for retrieval |
| `embeddings` | Vector embeddings (`EmbeddingVector`) scoped by `project_id` and `owner_id` |
| `extracted_records` | Field-level extracted parameters with provenance, confidence, and `is_inferred` |
| `structural_members` | Normalized structural member catalog |
| `reinforcement_records` | Normalized bar layers, diameters, spacings, quantities |
| `schedules` | Raw parsed tabular schedules |
| `validation_results` | Deterministic validation rule outputs (`passed`, `failed`, `conflict`) |
| `missing_information` | Task-specific missing engineering inputs |
| `processing_jobs` | Async LangGraph job state, progress, and stage logs |
| `workflow_checkpoints` | Persisted LangGraph node state and interruption flags |
| `generated_drawings` | Generated `.dxf` file metadata, `CADDrawingIR`, DXF audit report, `approval_status` |
| `generated_schedules` | Deterministic BBS rows (`bar_mark`, `cut_length_mm`, `total_weight_kg`, `approval_status`) |
| `review_records` | Formal engineer review records with reviewer ID, timestamp, and comments |

## Embedding Dimension Strategy

`GOOGLE_EMBEDDING_MODEL` is user-configurable at runtime. Therefore, `embeddings.vector` uses `pgvector.sqlalchemy.Vector()` without hardcoding a fixed dimension in the migration, storing the runtime `dimension` alongside `model_name` in each row.

## User Isolation Enforcement

Every project-owned table carries `owner_id` indexed alongside `project_id`. Repository and vector-search queries always filter by both `project_id` and `owner_id` so one user's documents or embeddings can never leak to another user.
