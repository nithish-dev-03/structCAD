# StructCAD AI — Frontend

React 18 + TypeScript + Vite + Tailwind CSS engineering workspace.

## Prerequisites

- Node.js 20+
- npm 10+

## Environment Configuration

```bash
cp .env.example .env
```

Default `.env.example`:
```env
VITE_API_BASE_URL=http://localhost:8000/api/v1
VITE_APP_NAME=Structural CAD Automation
```

## Commands

### Install dependencies
```bash
npm install
```

### Start development server
```bash
npm run dev
```

### Run automated tests (Vitest + React Testing Library)
```bash
npm test
```

### Build production bundle
```bash
npm run build
```

## Key Features Implemented

- JWT Authentication (`Login`, `Register`, `Forgot Password`, `Reset Password`, protected routes)
- Engineering Dashboard with Recharts processing & project telemetry
- Project Management (create, edit, delete confirmation, active project context)
- Multi-file Document Upload (drag-and-drop, file extension & size validation, metadata preview, retry, delete)
- Document Analysis & Provenance (facts vs inferred values, confidence indicators, verification actions)
- Input Completeness & Validation (task-specific prerequisites, conflict view, manual `user_provided` input entry)
- AI Processing Workspace (LangGraph stage progress, execution logs, human-in-the-loop resume controls)
- CAD Generation (DXF configuration, IR inspection, DXF download)
- Bar Bending Schedules (filtering, sorting, search, CSV export)
- Engineer Review & Approval Gate
- Settings (profile, masked AI & DB health status)
