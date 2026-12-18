# Architecture Overview — Structural CAD Automation Platform

## 1. Core Architectural Principle

The platform strictly separates **probabilistic AI interpretation** from **deterministic engineering validation** and **CAD drawing generation**:

1. **AI Interprets & Extracts (`Google Gemini + LangChain`)**: Parses unstructured engineering text, tables, annotations, and CAD metadata into typed Pydantic records with explicit source provenance. Missing fields remain `null`. Conflicting values across documents are preserved and flagged—never silently resolved.
2. **Deterministic Logic Validates (`validation/`)**: Rule-based engineering checks verify dimensional completeness, unit consistency, code bounds, cross-document conflicts, and operation-specific prerequisites (e.g., an architectural plan alone cannot satisfy a reinforcement detailing task).
3. **Human Engineer Approves (`review/` + LangGraph Checkpoints)**: Safety-critical structural dimensions, reinforcement schedules, and generated CAD outputs require explicit backend-enforced engineer approval before transitioning to approved status.
4. **CAD Engine Generates (`cad_generation/`)**: Consumes only validated, approved structured Intermediate Representation (IR) JSON to emit independently verifiable DXF drawings (`ezdxf`) and Bar Bending Schedules (BBS).

## 2. System Context & Layering

```text
+-------------------------------------------------------------------+
|  Frontend (React 18 + TypeScript + Vite + Tailwind + shadcn/ui)   |
|  - Feature modules: dashboard, projects, documents, extraction,   |
|    validation, cad-generation, schedules, review, settings        |
|  - State: TanStack Query (server) + Zustand (UI/session)          |
+---------------------------------+---------------------------------+
                                  | REST / JSON (/api/v1) + JWT
+---------------------------------v---------------------------------+
|  Backend API Layer (FastAPI + Pydantic v2)                        |
|  - Thin routers -> Service layer -> Repository layer              |
|  - Strict user-level ownership checks on every resource           |
+---------------------------------+---------------------------------+
                                  |
       +--------------------------+--------------------------+
       |                          |                          |
+------v-------+         +--------v--------+        +--------v--------+
| Document     |         | LangGraph       |        | CAD & BBS       |
| Processors   |         | Orchestration   |        | Generation      |
| (PDF, XLSX,  |         | & Checkpointing |        | Engine (DXF IR  |
|  CSV, DOCX,  |         | + Gemini /      |        | -> ezdxf +      |
|  DXF, Image, |         |   pgvector RAG  |        | C# Plugin Port) |
|  DWG stub)   |         |                 |        |                 |
+--------------+         +--------+--------+        +-----------------+
                                  |
+---------------------------------v---------------------------------+
|  PostgreSQL 16 + pgvector + Local/Pluggable File Storage          |
|  - Relational state, workflow checkpoints, audit logs, embeddings |
+-------------------------------------------------------------------+
```

## 3. Repository Inspection & Technical Risks

### Inspection Findings
- Initial workspace (`ai app/`) was empty; no pre-existing client F1 footing files were present in the workspace.
- Environment provides Python 3.12.3, Node.js v20.20.2, npm 10.8.2, `uv`, and PostgreSQL 16 with `pgvector` 0.6.0 extension files.

### Identified Risks & Mitigations
1. **DWG Parsing & Generation**: Proprietary AutoCAD `.dwg` binary formats vary by version and have no reliable pure-Python parser/writer.
   - *Mitigation*: Report `.dwg` uploads honestly as requiring conversion (e.g., ODA File Converter / AutoCAD DXF export) via a clean processor capability status (`partial`/`unsupported_binary`), while delivering full native `.dxf` parsing and generation via `ezdxf`. Expose a clean `AutoCADPluginPort` interface for future C# AutoCAD `.NET` plugin integration.
2. **Scanned PDFs & Raster Images**: Drawings in PNG/JPG or scanned PDFs lack selectable text.
   - *Mitigation*: Detect low-text/image-only pages in PyMuPDF, invoke an `OCRProvider` abstraction (optional local Tesseract or Gemini multimodal vision extraction if enabled), and explicitly flag when OCR was unavailable or required.
3. **Prompt Injection in Uploaded Documents**: Drawings or specs may contain adversarial text.
   - *Mitigation*: Treat all document text as untrusted data inside `<untrusted_document_content>` XML delimiters in system prompts, enforce strict Pydantic structured output schemas, and never execute extracted strings or code.
4. **Configurable Embedding Dimensions**: `GOOGLE_EMBEDDING_MODEL` is user-supplied at runtime.
   - *Mitigation*: Store embeddings using flexible `pgvector` handling (`Vector` without hardcoded fixed dimension in the base migration or configurable `EMBEDDING_DIMENSION` / JSON-compatible fallback in unit tests) and validate dimension compatibility on startup/indexing.
5. **Async Background Processing**: Long-running document extraction and CAD jobs must not block HTTP workers.
   - *Mitigation*: Use a `JobRunner` abstraction backed by FastAPI `BackgroundTasks` / `asyncio` task queue in v1 with database-persisted job state and polling endpoints, designed for clean replacement by Celery/ARQ + Redis.

## 4. Security Boundaries

- Passwords hashed with Argon2/bcrypt (`passlib` / `bcrypt`).
- Short-lived JWT access tokens + rotating/revocable refresh tokens.
- Every project, document, job, extraction record, review, and generated artifact is scoped by `owner_id` (`user_id`) and verified in repositories/services.
- Uploaded files stored outside static web roots using UUID-keyed paths with path traversal protection (`resolve().is_relative_to(base_dir)`), size limits, extension allowlists, and magic-byte content checks.
- Secrets (`GOOGLE_API_KEY`, `JWT_SECRET_KEY`, `DATABASE_URL`) are never logged or returned in API responses.
