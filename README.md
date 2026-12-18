# StructCAD AI — Structural CAD Automation Platform

A modular, production-oriented foundation for AI-assisted structural engineering document understanding, deterministic engineering validation, engineer review/approval gates, and verifiable DXF CAD & Bar Bending Schedule (BBS) generation.

## Core Product Principle

1. **AI Interprets & Extracts (`Google Gemini + LangChain + LangGraph`)**: Converts heterogeneous uploaded engineering documents into typed records with explicit source provenance. Missing values remain `null`; cross-document conflicts are preserved and flagged.
2. **Deterministic Logic Validates**: Rule-based completeness checks (scoped by target operation), unit normalization, code bounds, and conflict detection gate downstream CAD generation.
3. **Human Engineer Approves**: Safety-critical outputs (`generated_drawings`, `generated_schedules`) remain `pending_review` until an engineer approves them via backend-enforced review workflows.
4. **CAD Engine Generates (`ezdxf`)**: Consumes only validated `CADDrawingIR` payloads to produce independently verifiable `.dxf` drawings and deterministic BBS tables.

## Repository Structure

```text
├── frontend/          # React 18 + TypeScript + Vite + Tailwind + shadcn/ui
├── backend/           # FastAPI + SQLAlchemy 2.x + Alembic + pgvector + LangGraph + ezdxf
├── docs/              # architecture.md, api.md, database.md, development-roadmap.md
├── docker-compose.yml # PostgreSQL 16 + pgvector, backend, frontend
└── README.md
```

## Quick Start

### 1. Backend
See [backend/README.md](backend/README.md) for full setup, `.env` variables, PostgreSQL + pgvector migrations, and test instructions.

### 2. Frontend
See [frontend/README.md](frontend/README.md) for dependency installation, development server, Vitest tests, and production build instructions.

### 3. Docker Compose
```bash
cp backend/.env.example backend/.env
# Populate GOOGLE_API_KEY, GOOGLE_MODEL, GOOGLE_EMBEDDING_MODEL, JWT_SECRET_KEY
docker compose up --build
```

## Documentation

- [Architecture Overview](docs/architecture.md)
- [REST API Reference](docs/api.md)
- [Database & pgvector Design](docs/database.md)
- [Development Roadmap](docs/development-roadmap.md)

## Known Limitations & Boundaries

- **F1 Footing Sample Files**: No pre-existing client F1 sample drawings or BBS files were present in the initial workspace; end-to-end verification uses generated F1 test fixtures exercising the real parser, LangGraph workflow, validation gate, DXF generator, and BBS calculator.
- **DWG Format**: Proprietary binary `.dwg` files are inspected for AutoCAD version headers and reported honestly as `partial_support` requiring `.dxf` export or future ODA / C# AutoCAD `.NET` plugin integration (`backend/app/cad_generation/autocad_port.py`).
- **Scanned PDFs / Raster Images**: Flagged as `ocr_required` when no `OCRProvider` is configured.
- **CAD Output**: Generates verifiable `.dxf` files; direct binary `.dwg` writing is intentionally not claimed.
