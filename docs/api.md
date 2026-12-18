# REST API Reference (`/api/v1`)

Interactive OpenAPI documentation is automatically served by FastAPI at:
- Swagger UI: `http://localhost:8000/docs`
- ReDoc: `http://localhost:8000/redoc`

All endpoints except `/auth/*` and `/health/live` | `/health/ready` require a Bearer JWT access token (`Authorization: Bearer <token>`), and all resources are strictly isolated to the authenticated user (`owner_id`).

## Endpoints

### Health & Diagnostics
- `GET /api/v1/health/live` — Liveness probe.
- `GET /api/v1/health/ready` — Database connectivity readiness probe.
- `GET /api/v1/health/config-status` — Authenticated non-secret runtime diagnostics (AI configuration status, configured model names, pgvector status, upload limit). Never returns `GOOGLE_API_KEY`.

### Authentication
- `POST /api/v1/auth/register` — Register engineer account, returns `{ user, tokens }`.
- `POST /api/v1/auth/login` — Authenticate and issue JWT access + refresh tokens.
- `POST /api/v1/auth/refresh` — Exchange valid refresh token for new access token.
- `POST /api/v1/auth/logout` — Revoke refresh token.
- `GET /api/v1/auth/me` — Current user profile.
- `POST /api/v1/auth/forgot-password` — Generate reset token.
- `POST /api/v1/auth/reset-password` — Reset password using token.

### Projects
- `GET /api/v1/projects/dashboard/summary` — User-scoped counts, activity log, and job breakdown.
- `GET /api/v1/projects` — List owned projects.
- `POST /api/v1/projects` — Create project.
- `GET /api/v1/projects/{project_id}` — Get project details.
- `PATCH /api/v1/projects/{project_id}` — Update project metadata.
- `DELETE /api/v1/projects/{project_id}` — Delete project and cascade resources.

### Documents & Extraction
- `POST /api/v1/projects/{project_id}/documents` — Multipart upload of one or more engineering documents (validates extension, size, and magic bytes; runs deterministic parser).
- `GET /api/v1/projects/{project_id}/documents` — List project documents.
- `GET /api/v1/documents/{document_id}` — Inspect document metadata.
- `POST /api/v1/documents/{document_id}/retry` — Re-run deterministic parser.
- `DELETE /api/v1/documents/{document_id}` — Delete document record and stored file.
- `GET /api/v1/documents/{document_id}/download` — Download original document with ownership check.
- `GET /api/v1/documents/{document_id}/extraction` — Extracted records for a single document.
- `GET /api/v1/projects/{project_id}/extractions` — All extracted records for a project.
- `POST /api/v1/projects/{project_id}/extractions` — Create manual engineering entry (tagged `user_provided`).
- `PATCH /api/v1/extraction/{record_id}` — Verify, flag conflict, or edit extracted record.

### Processing & Deterministic Validation
- `POST /api/v1/projects/{project_id}/process` — Enqueue LangGraph processing job (`202 Accepted`).
- `GET /api/v1/projects/{project_id}/jobs` — List workflow runs for a project.
- `GET /api/v1/jobs/{job_id}` — Poll job status, progress, and stage logs.
- `GET /api/v1/jobs/{job_id}/results` — Retrieve job output summary.
- `POST /api/v1/jobs/{job_id}/resume` — Resume an interrupted human-in-the-loop workflow job.
- `POST /api/v1/projects/{project_id}/validate` — Run deterministic task completeness, conflict, and bounds checks.
- `GET /api/v1/projects/{project_id}/validation` — Fetch latest validation summary.

### CAD Generation, BBS & Engineer Review
- `POST /api/v1/projects/{project_id}/generate` — Validate prerequisites, build `CADDrawingIR`, generate DXF + BBS rows, and create pending `ReviewRecord`. Returns `422` if validation is blocked/incomplete/conflicting.
- `GET /api/v1/projects/{project_id}/generations` — List generated DXF drawings.
- `GET /api/v1/generation/{generation_id}` — Inspect IR and DXF validation report.
- `GET /api/v1/generation/{generation_id}/download` — Download `.dxf` file with ownership check.
- `GET /api/v1/projects/{project_id}/bbs` — List generated Bar Bending Schedule rows.
- `GET /api/v1/projects/{project_id}/reviews` — List review records.
- `POST /api/v1/reviews/{review_id}/approve` — Approve drawing and linked BBS schedule.
- `POST /api/v1/reviews/{review_id}/reject` — Reject drawing and linked BBS schedule with comments.
