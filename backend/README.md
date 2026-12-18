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

## Troubleshooting

- **PostgreSQL `vector` extension error**: Ensure the `pgvector` OS package for PostgreSQL 16 (`postgresql-16-pgvector`) is installed and your DB user has `CREATE EXTENSION` privileges.
- **Google Gemini errors**: Verify `GOOGLE_API_KEY`, `GOOGLE_MODEL`, and `GOOGLE_EMBEDDING_MODEL` are set in `backend/.env`. When unconfigured, deterministic parsers and regex fallback continue operating safely without calling external APIs.
- **DWG uploads**: Binary `.dwg` files are reported as `partial_support` and require `.dxf` export or future AutoCAD `.NET` plugin integration.
