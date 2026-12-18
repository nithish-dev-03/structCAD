# StructCAD AI — Backend

FastAPI + Python 3.12+ + SQLAlchemy 2.x (async) + PostgreSQL + pgvector + LangChain + LangGraph + ezdxf.

## Prerequisites

- Python 3.12+ (`uv` recommended)
- PostgreSQL 16 with `pgvector` extension installed

## Environment Configuration

```bash
cp .env.example .env
```

Configure the required variables in `backend/.env`:
- `DATABASE_URL`: Async PostgreSQL connection string (`postgresql+asyncpg://...`)
- `GOOGLE_API_KEY`: Your Google Gemini API key (never hardcoded or logged)
- `GOOGLE_MODEL`: Gemini chat model identifier (e.g. your preferred Gemini model)
- `GOOGLE_EMBEDDING_MODEL`: Gemini embedding model identifier
- `JWT_SECRET_KEY`: Random secret (>= 16 chars; >= 32 chars recommended)

## Setup & Commands

### 1. Create virtual environment & install dependencies
```bash
uv venv --python python3.12
uv pip install --python .venv/bin/python -e ".[dev]"
```

### 2. Run database migrations (PostgreSQL + pgvector)
Ensure the PostgreSQL database exists and run:
```bash
.venv/bin/alembic upgrade head
```

### 3. Start FastAPI development server
```bash
.venv/bin/uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Interactive OpenAPI docs:
- Swagger UI: `http://localhost:8000/docs`
- ReDoc: `http://localhost:8000/redoc`

### 4. Run automated tests & Ruff linter
```bash
.venv/bin/ruff check app tests
.venv/bin/pytest -v
```

## Pagination & Bulk Extraction API

### Server-Side Paginated Endpoints
The following endpoints return a unified `PaginatedResponse` envelope (`max page_size = 500`, default `page_size = 25`, deterministic ordering):
- `GET /api/v1/projects/{project_id}/extractions`: supports `page`, `page_size`, `search`, `verification_status`, `is_inferred`, `member_id`, `field_name`.
- `GET /api/v1/projects/{project_id}/documents`: supports `page`, `page_size`, `search`, `category`, `processing_status` (including `"attention"`).
- `GET /api/v1/projects/{project_id}/bbs`: supports `page`, `page_size`, `search`, `member_id`, `approval_status`, `sort_by` (`bar_mark` | `total_weight_kg`), `sort_dir` (`asc` | `desc`).

Example response:
```json
{
  "items": [],
  "pagination": {
    "page": 1,
    "page_size": 25,
    "total_items": 17682,
    "total_pages": 708,
    "has_next": true,
    "has_previous": false
  },
  "summary": {
    "total_all": 17682,
    "direct_facts_count": 17682,
    "inferred_or_unverified_count": 1200
  }
}
```

### Chunked Bulk Extraction Updates (`PATCH /api/v1/projects/{project_id}/extractions/bulk`)
- **Configured Limits:** `BULK_EXTRACTION_MAX_RECORDS = 50000`, `BULK_EXTRACTION_CHUNK_SIZE = 500` IDs per database `UPDATE` batch inside a single atomic transaction (rolls back completely if any chunk fails).
- **Selection Scopes:**
  - `"selected_ids"`: deduplicates `record_ids`, scopes strictly by `(project_id, owner_id)`, updates in chunks, and returns accurate `updated_count` and `not_found_count`.
  - `"all_matching"`: evaluates `filters` safely on the backend inside `(project_id, owner_id)` scope so selecting thousands of matching records across pages never transfers giant ID arrays from the browser.
- **Audit Logging:** Writes one concise summary `EXTRACTION_BULK_REVIEWED` audit entry per bulk operation.

Example request (`all_matching`):
```json
{
  "selection_scope": "all_matching",
  "filters": { "verification_status": "unverified", "member_id": "F1-A1" },
  "verification_status": "verified",
  "notes": "Verified against footing schedule"
}
```

Example response:
```json
{
  "requested_count": 17682,
  "unique_requested_count": 17682,
  "updated_count": 17682,
  "not_found_count": 0,
  "verification_status": "verified",
  "selection_scope": "all_matching",
  "success": true
}
```

## Troubleshooting

- **PostgreSQL `vector` extension error**: Ensure the `pgvector` OS package for PostgreSQL 16 (`postgresql-16-pgvector`) is installed and your DB user has `CREATE EXTENSION` privileges.
- **Google Gemini errors**: Verify `GOOGLE_API_KEY`, `GOOGLE_MODEL`, and `GOOGLE_EMBEDDING_MODEL` are set in `backend/.env`. When unconfigured, deterministic parsers and regex fallback continue operating safely without calling external APIs.
- **DWG uploads**: Binary `.dwg` files are reported as `partial_support` and require `.dxf` export or future AutoCAD `.NET` plugin integration.
