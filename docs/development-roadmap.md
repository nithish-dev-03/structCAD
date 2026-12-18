# Development Roadmap & Phase Plan

## Phase 1 — Repository Inspection and Architecture (Current)
- Inspect workspace tools, PostgreSQL 16 + pgvector availability, and sample files.
- Document architecture, database schema plan, API contracts, and technical risks.
- Establish repository layout and `.gitignore`.

## Phase 2 — Frontend Foundation
- Initialize React 18 + TypeScript + Vite + Tailwind CSS + shadcn/ui component primitives inside `frontend/`.
- Build responsive shell (collapsible sidebar, top bar, breadcrumbs, notifications, mobile drawer).
- Implement Authentication, Dashboard, Projects, Document Upload, Document Analysis, Input Completeness & Validation, AI Processing Workspace, CAD Generation, BBS & Schedules, Review & Approval, and Settings pages.

## Phase 3 — Backend Foundation
- Initialize `backend/` with `pyproject.toml`, Pydantic Settings, structured logging, centralized error handlers.
- Define SQLAlchemy 2.x async models + Alembic migrations (including `CREATE EXTENSION IF NOT EXISTS vector`).
- Implement JWT authentication, user isolation, project CRUD, and secure document upload/download APIs.

## Phase 4 — Document Processing
- Implement processor registry: PDF (PyMuPDF), Excel (`openpyxl`), CSV, DOCX (`python-docx`), DXF (`ezdxf`), Images (Pillow + OCR abstraction), DWG (honest boundary reporting).
- Implement deterministic metadata extraction, classification heuristics, provenance tracking, and missing-information detection.

## Phase 5 — AI and LangGraph
- Integrate `langchain-google-genai` (`ChatGoogleGenerativeAI`, `GoogleGenerativeAIEmbeddings`) configured strictly via env vars.
- Build modular LangGraph workflow with checkpoint persistence, conditional routing, conflict detection, deterministic validation, pgvector retrieval (user/project-scoped), and human-in-the-loop interrupts.

## Phase 6 — CAD Generation & BBS
- Define `CADDrawingIR` intermediate representation for structural members (isolated footing, beam, column).
- Implement modular DXF generator (`geometry`, `layers`, `annotation`, `dimensions`, `reinforcement`, `layout`, `validator`) using `ezdxf`.
- Implement deterministic BBS calculator (bar marks, diameters, quantities, cut lengths, unit weights) strictly from approved inputs.
- Define `AutoCADPluginPort` interface for future C# `.NET` plugin integration.

## Phase 7 — Integration & Testing
- Connect frontend services to live FastAPI endpoints with real JWT auth and polling.
- Build end-to-end F1 Footing demonstration test suite (extraction -> missing/conflict check -> validation -> engineer approval -> DXF + BBS generation).
- Run Vitest + React Testing Library, Pytest, Ruff, and Vite production build.

## Phase 8 — Documentation & Deployment Readiness
- Complete `README.md`, `frontend/README.md`, `backend/README.md`, `docs/api.md`, `docs/database.md`.
- Add `docker-compose.yml` for PostgreSQL/pgvector + backend + frontend and verify all checks.
