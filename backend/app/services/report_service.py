from __future__ import annotations

import asyncio
import html
import io
import re
from datetime import datetime, timezone
from typing import Any

import pymupdf
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.engineering.member_taxonomy import (
    MEMBER_TYPE_LABELS,
    TASK_COMPATIBILITY_REGISTRY,
    build_document_context_index,
    classify_structural_member,
    detect_group_label_ids,
    is_scope_identifier,
)
from app.models.engineering import (
    ExtractedRecord,
    ExtractionChunk,
    ReinforcementRecord,
    StructuralMember,
)
from app.models.project import Document, Project
from app.models.user import AuditLog, User
from app.models.workflow import (
    GeneratedDrawing,
    GeneratedSchedule,
    ProcessingJob,
    ReviewRecord,
)
from app.validation.rules import run_deterministic_validation


def _esc(val: Any, fallback: str = "—") -> str:
    if val is None:
        return fallback
    text = str(val).strip()
    if not text:
        return fallback
    return html.escape(text, quote=True)


def _fmt_size(num_bytes: int | None) -> str:
    if not num_bytes:
        return "0 B"
    val = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if val < 1024.0 or unit == "GB":
            return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return f"{num_bytes} B"


def _status_badge(status: str | None) -> str:
    raw = (status or "unknown").strip()
    low = raw.lower()
    if low in {
        "verified",
        "approved",
        "succeeded",
        "confirmed",
        "ready for generation",
        "cad_ready",
        "parsed",
        "passed",
        "full",
        "completed",
    }:
        cls_name = "st-ok"
    elif low in {
        "conflicting",
        "conflicting data",
        "conflict",
        "failed",
        "rejected",
        "generation blocked",
        "critical",
        "unsupported",
    }:
        cls_name = "st-bad"
    elif low in {
        "unverified",
        "needs review",
        "needs_review",
        "pending",
        "pending_review",
        "incomplete",
        "partial",
        "partial_support",
        "retry_pending",
        "blocked_by_quota",
        "ocr_required",
        "waiting_for_review",
        "warning",
    }:
        cls_name = "st-warn"
    else:
        cls_name = "st-muted"
    return f'<b class="st {cls_name}">{_esc(raw)}</b>'


_REPORT_CSS = """
<style>
  body { font-family: Helvetica, Arial, sans-serif; color: #0f172a; font-size: 8.5pt; line-height: 1.35; }
  h1 { font-size: 16pt; margin: 0 0 4px 0; color: #0f172a; }
  h2 { font-size: 11.5pt; margin: 14px 0 6px 0; padding-bottom: 3px; border-bottom: 1.5px solid #1e3a8a; color: #1e3a8a; page-break-after: avoid; }
  h3 { font-size: 9.5pt; margin: 10px 0 4px 0; color: #334155; page-break-after: avoid; }
  p { margin: 3px 0; }
  .sub { color: #475569; font-size: 8.5pt; }
  .banner { padding: 8px 10px; border-radius: 4px; margin: 8px 0 10px 0; }
  table { width: 100%; border-collapse: collapse; margin: 6px 0 10px 0; table-layout: fixed; }
  thead { display: table-header-group; }
  tr { page-break-inside: avoid; }
  th { background-color: #f1f5f9; color: #1e293b; text-align: left; font-size: 7.2pt; font-weight: bold; padding: 3.5px 4px; border: 1px solid #cbd5e1; word-wrap: break-word; }
  td { font-size: 7.2pt; padding: 3px 4px; border: 1px solid #cbd5e1; vertical-align: top; word-wrap: break-word; }
  .mono { font-family: Courier, monospace; font-size: 6.8pt; }
  .kpi-table td { width: 16.6%; text-align: center; background: #f8fafc; padding: 6px 4px; }
  .kpi-val { font-size: 12pt; font-weight: bold; color: #0f172a; }
  .kpi-lbl { font-size: 7pt; color: #475569; text-transform: uppercase; }
  .conflict-box { border: 1px solid #fca5a5; background: #fff5f5; padding: 6px 8px; margin: 6px 0; border-radius: 3px; page-break-inside: avoid; }
  .muted { color: #64748b; }
  .st { font-size: 7.1pt; font-weight: bold; }
  .st-ok { color: #166534; }
  .st-bad { color: #991b1b; }
  .st-warn { color: #92400e; }
  .st-muted { color: #334155; }
</style>
"""


def _render_pdf_batches_sync(
    html_fragments: list[str],
    *,
    header_txt: str,
    footer_suffix: str,
    generated_at: str,
) -> bytes:
    """Render batched HTML fragments to paginated A4 Landscape PDF bytes off the event loop."""
    buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(buf)
    mediabox = pymupdf.paper_rect("a4-l")
    content_rect = mediabox + (24, 34, -24, -30)
    for fragment in html_fragments:
        if not fragment.strip():
            continue
        doc_html = f"<!DOCTYPE html><html><head><meta charset=\"utf-8\" />{_REPORT_CSS}</head><body>{fragment}</body></html>"
        story = pymupdf.Story(html=doc_html)
        more = True
        while more:
            dev = writer.begin_page(mediabox)
            more, _ = story.place(content_rect)
            story.draw(dev)
            writer.end_page()
    writer.close()

    pdf_doc = pymupdf.open(stream=buf.getvalue(), filetype="pdf")
    total_pages = len(pdf_doc)
    for page_idx, page in enumerate(pdf_doc, start=1):
        w = page.rect.width
        h = page.rect.height
        page.insert_text(
            pymupdf.Point(24, 20),
            header_txt[:135],
            fontsize=7.5,
            fontname="helv",
            color=(0.35, 0.42, 0.52),
        )
        page.draw_line(pymupdf.Point(24, 24), pymupdf.Point(w - 24, 24), color=(0.82, 0.85, 0.90), width=0.5)
        page.draw_line(pymupdf.Point(24, h - 22), pymupdf.Point(w - 24, h - 22), color=(0.82, 0.85, 0.90), width=0.5)
        page.insert_text(
            pymupdf.Point(24, h - 12),
            f"{footer_suffix} | Generated: {generated_at}",
            fontsize=7.0,
            fontname="helv",
            color=(0.45, 0.50, 0.58),
        )
        page.insert_text(
            pymupdf.Point(w - 92, h - 12),
            f"Page {page_idx} of {total_pages}",
            fontsize=7.0,
            fontname="helv",
            color=(0.35, 0.42, 0.52),
        )

    out_bytes = pdf_doc.tobytes(deflate=True)
    pdf_doc.close()
    return out_bytes


def _safe_filename(code: str, task_type: str) -> str:
    clean_code = re.sub(r"[^A-Za-z0-9._-]+", "_", (code or "project").strip()) or "project"
    clean_task = re.sub(r"[^A-Za-z0-9._-]+", "_", (task_type or "analysis").strip()) or "analysis"
    return f"{clean_code}_{clean_task}_complete_analysis_report.pdf"


async def generate_complete_analysis_pdf(
    db: AsyncSession,
    *,
    project: Project,
    owner: User,
    task_type: str = "footing_reinforcement_detail",
) -> tuple[bytes, str]:
    """Build a complete, multi-page PDF report containing all project analysis data.

    Always succeeds even when validation is in Conflicting Data, Incomplete,
    Needs Review, or Generation Blocked states, documenting every record, conflict,
    missing input, chunk diagnostic, and audit trail entry.
    """
    # Run validation cleanly first so conflict/missing/member data reflects the latest records
    validation_summary = await run_deterministic_validation(
        db,
        project_id=project.id,
        owner_id=owner.id,
        task_type=task_type,
    )

    docs = (
        await db.scalars(
            select(Document)
            .where(Document.project_id == project.id, Document.owner_id == owner.id)
            .order_by(Document.created_at.asc(), Document.filename.asc())
        )
    ).all()
    docs_by_id = {d.id: d for d in docs}

    records = (
        await db.scalars(
            select(ExtractedRecord)
            .where(ExtractedRecord.project_id == project.id, ExtractedRecord.owner_id == owner.id)
            .order_by(
                ExtractedRecord.member_id.asc(),
                ExtractedRecord.field_name.asc(),
                ExtractedRecord.created_at.asc(),
                ExtractedRecord.id.asc(),
            )
        )
    ).all()

    chunks = (
        await db.scalars(
            select(ExtractionChunk)
            .where(ExtractionChunk.project_id == project.id, ExtractionChunk.owner_id == owner.id)
            .order_by(ExtractionChunk.document_id.asc(), ExtractionChunk.chunk_index.asc())
        )
    ).all()

    members = (
        await db.scalars(
            select(StructuralMember)
            .where(StructuralMember.project_id == project.id, StructuralMember.owner_id == owner.id)
            .order_by(StructuralMember.member_code.asc())
        )
    ).all()

    reinforcements = (
        await db.scalars(
            select(ReinforcementRecord)
            .where(
                ReinforcementRecord.project_id == project.id,
                ReinforcementRecord.owner_id == owner.id,
            )
            .order_by(ReinforcementRecord.member_id.asc(), ReinforcementRecord.layer_position.asc())
        )
    ).all()

    jobs = (
        await db.scalars(
            select(ProcessingJob)
            .where(ProcessingJob.project_id == project.id, ProcessingJob.owner_id == owner.id)
            .order_by(ProcessingJob.created_at.desc())
        )
    ).all()

    drawings = (
        await db.scalars(
            select(GeneratedDrawing)
            .where(GeneratedDrawing.project_id == project.id, GeneratedDrawing.owner_id == owner.id)
            .order_by(GeneratedDrawing.created_at.desc())
        )
    ).all()

    bbs_rows = (
        await db.scalars(
            select(GeneratedSchedule)
            .where(GeneratedSchedule.project_id == project.id, GeneratedSchedule.owner_id == owner.id)
            .order_by(GeneratedSchedule.member_id.asc(), GeneratedSchedule.bar_mark.asc())
        )
    ).all()

    reviews = (
        await db.scalars(
            select(ReviewRecord)
            .where(ReviewRecord.project_id == project.id, ReviewRecord.owner_id == owner.id)
            .order_by(ReviewRecord.created_at.desc())
        )
    ).all()

    audit_rows = (
        await db.scalars(
            select(AuditLog)
            .where(AuditLog.project_id == project.id, AuditLog.user_id == owner.id)
            .order_by(AuditLog.created_at.desc())
            .limit(100)
        )
    ).all()

    # Build complete member registry snapshot (mirroring /members endpoint)
    doc_texts = [(d.filename, d.extracted_text or "") for d in docs if d.extracted_text]
    members_by_code = {m.member_code.strip().upper(): m for m in members}
    active_records = [r for r in records if r.verification_status != "rejected"]
    recs_by_code: dict[str, list[ExtractedRecord]] = {}
    for r in active_records:
        if r.member_id and not is_scope_identifier(r.member_id):
            recs_by_code.setdefault(r.member_id.strip().upper(), []).append(r)

    group_label_ids = detect_group_label_ids(set(members_by_code) | set(recs_by_code))
    all_member_codes = sorted(
        {
            c
            for c in set(members_by_code) | set(recs_by_code)
            if not is_scope_identifier(c) and c not in group_label_ids
        }
    )

    compat_by_id = {
        m["member_id"]: m for m in (validation_summary.get("compatible_members") or [])
    }
    excluded_by_id = {
        m["member_id"]: m for m in (validation_summary.get("excluded_members") or [])
    }
    records_by_id = {r.id: r for r in records}

    overall_status = str(validation_summary.get("overall_status") or "Incomplete")
    task_label = TASK_COMPATIBILITY_REGISTRY.get(task_type, {}).get("label", task_type)
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    record_metrics = validation_summary.get("record_metrics") or {}
    verified_count = int(
        record_metrics.get("verified_records", sum(1 for r in records if r.verification_status == "verified"))
    )
    unverified_fields_count = int(
        validation_summary.get("unverified_fields_count", validation_summary.get("unverified_count") or 0)
    )
    unverified_count = int(
        record_metrics.get("unverified_records", sum(1 for r in records if r.verification_status == "unverified"))
    )
    rejected_rec_count = int(
        record_metrics.get("rejected_records", sum(1 for r in records if r.verification_status == "rejected"))
    )
    chunk_succeeded = sum(1 for c in chunks if c.status == "succeeded")
    chunk_incomplete = int(
        validation_summary.get(
            "incomplete_chunks_count",
            sum(
                1
                for c in chunks
                if c.status in {"failed", "retry_pending", "blocked_by_quota", "processing", "pending"}
            ),
        )
    )

    missing_items = list(validation_summary.get("missing_items") or [])
    validation_results = list(validation_summary.get("validation_results") or [])
    cls_review_items = list(validation_summary.get("members_needing_classification_review") or [])
    conflict_count = int(validation_summary.get("conflict_count") or 0)
    duplicate_evidence_count = int(validation_summary.get("duplicate_evidence_count") or 0)
    participating_conflict_records_count = int(
        validation_summary.get("participating_conflict_records_count") or 0
    )
    project_conflict_groups_count = int(
        validation_summary.get("project_conflict_groups_count") or conflict_count
    )
    missing_explanations = list(validation_summary.get("missing_field_explanations") or [])

    is_ready = overall_status == "Ready for Generation"
    banner_bg = "#ecfdf5" if is_ready else "#fef2f2"
    banner_border = "#10b981" if is_ready else "#ef4444"
    banner_title_color = "#065f46" if is_ready else "#991b1b"
    banner_note = (
        "All deterministic validation checks passed and no unresolved conflicts or missing critical inputs remain. Individual drawings still require engineer review and approval prior to construction issue."
        if is_ready
        else (
            f"DIAGNOSTIC ANALYSIS EXPORT ({overall_status.upper()}): This report intentionally includes all extracted facts, "
            f"unresolved conflicts ({conflict_count}), missing inputs ({len(missing_items)}), unverified values ({unverified_count}), "
            f"and classification alerts ({len(cls_review_items)}). Do NOT use for construction."
        )
    )

    html_batches: list[str] = []
    parts: list[str] = []

    # Header & Executive Summary
    parts.append(
        f"""
<h1>StructCAD — Complete Engineering Analysis Report</h1>
<p class="sub">
  Project: <strong>{_esc(project.code)} — {_esc(project.name)}</strong>
  &nbsp;|&nbsp; Design Standard: <strong>{_esc(project.design_standard)}</strong>
  &nbsp;|&nbsp; Default Units: <strong>{_esc(project.default_units)}</strong>
  &nbsp;|&nbsp; Target Task: <strong>{_esc(task_label)}</strong> ({_esc(task_type)})
</p>
<p class="sub">
  Client: {_esc(project.client_name)}
  &nbsp;|&nbsp; Exported By: {_esc(owner.email)}
  &nbsp;|&nbsp; Generated At: {_esc(generated_at)}
  &nbsp;|&nbsp; Gate Status: {_status_badge(overall_status)}
</p>
"""
    )
    if project.description:
        parts.append(f'<p class="sub">Project Notes: {_esc(project.description)}</p>')

    parts.append(
        f"""
<div class="banner" style="background:{banner_bg};border:1.5px solid {banner_border};">
  <strong style="color:{banner_title_color};font-size:8.5pt;">{_esc(banner_note)}</strong>
</div>

<table class="kpi-table">
  <tr>
    <td><div class="kpi-val">{len(docs)}</div><div class="kpi-lbl">Documents</div></td>
    <td><div class="kpi-val">{chunk_succeeded}/{len(chunks)}</div><div class="kpi-lbl">Chunks OK (Inc: {chunk_incomplete})</div></td>
    <td><div class="kpi-val">{len(all_member_codes)}</div><div class="kpi-lbl">Members</div></td>
    <td><div class="kpi-val">{len(records)}</div><div class="kpi-lbl">Total Records</div></td>
    <td><div class="kpi-val" style="color:#b91c1c;">{conflict_count}</div><div class="kpi-lbl">Task Conflict Groups (Proj: {project_conflict_groups_count})</div></td>
    <td><div class="kpi-val" style="color:#b45309;">{len(missing_items)}</div><div class="kpi-lbl">Missing Fields</div></td>
  </tr>
  <tr>
    <td><div class="kpi-val" style="color:#15803d;">{verified_count}</div><div class="kpi-lbl">Verified Records</div></td>
    <td><div class="kpi-val" style="color:#b45309;">{unverified_fields_count}</div><div class="kpi-lbl">Unverified Fields (Recs: {unverified_count})</div></td>
    <td><div class="kpi-val" style="color:#64748b;">{rejected_rec_count}</div><div class="kpi-lbl">Rejected Records</div></td>
    <td><div class="kpi-val" style="color:#b91c1c;">{participating_conflict_records_count}</div><div class="kpi-lbl">Conflict Records</div></td>
    <td><div class="kpi-val">{duplicate_evidence_count}</div><div class="kpi-lbl">Duplicate Evidence</div></td>
    <td><div class="kpi-val">{len(bbs_rows)} / {len(drawings)}</div><div class="kpi-lbl">BBS / Drawings</div></td>
  </tr>
</table>
"""
    )

    # Task Required vs Available summary
    req_inputs = validation_summary.get("required_inputs") or []
    avail_inputs = validation_summary.get("available_inputs") or []
    parts.append(
        f"""
<p><strong>Task Required Fields ({len(req_inputs)}):</strong> <span class="mono">{_esc(", ".join(req_inputs) if req_inputs else "None")}</span></p>
<p><strong>Task Available Fields ({len(avail_inputs)}):</strong> <span class="mono">{_esc(", ".join(avail_inputs) if avail_inputs else "None")}</span></p>
"""
    )

    # Section 1: Uploaded Documents
    parts.append("<h2>1. Uploaded Documents &amp; Parser Status</h2>")
    if docs:
        parts.append(
            "<table><thead><tr>"
            "<th>Filename</th><th>Category</th><th>Ext</th><th>Size</th>"
            "<th>Parser</th><th>Support</th><th>Status</th><th>SHA-256 (12)</th><th>Notes / Errors</th>"
            "</tr></thead><tbody>"
        )
        for d in docs:
            parts.append(
                "<tr>"
                f"<td class=\"mono\">{_esc(d.filename)}</td>"
                f"<td>{_esc(d.category)}</td>"
                f"<td>{_esc(d.file_extension)}</td>"
                f"<td>{_esc(_fmt_size(d.file_size_bytes))}</td>"
                f"<td class=\"mono\">{_esc(d.parser_used)}</td>"
                f"<td>{_status_badge(d.support_level)}</td>"
                f"<td>{_status_badge(d.processing_status)}</td>"
                f"<td class=\"mono\">{_esc((d.sha256_hash or '')[:12])}</td>"
                f"<td>{_esc(d.error_message)}</td>"
                "</tr>"
            )
        parts.append("</tbody></table>")
    else:
        parts.append('<p class="muted">No documents uploaded in this project.</p>')

    # Section 2: Workflow Runs, AI Insights & Extraction Chunks
    parts.append("<h2>2. Workflow Diagnostics, AI Insights &amp; Extraction Chunks</h2>")
    latest_job = jobs[0] if jobs else None
    if latest_job:
        rs = latest_job.result_summary if isinstance(latest_job.result_summary, dict) else {}
        ai_msg = rs.get("ai_summary_message") or rs.get("ai_message")
        parts.append(
            f"<p><strong>Latest Job:</strong> <span class=\"mono\">{_esc(latest_job.id)}</span> "
            f"&nbsp;|&nbsp; Task: {_esc(latest_job.task_type)} "
            f"&nbsp;|&nbsp; Status: {_status_badge(latest_job.status)} "
            f"&nbsp;|&nbsp; Stage: <span class=\"mono\">{_esc(latest_job.current_stage)}</span> ({latest_job.progress_percent}%)"
            f"&nbsp;|&nbsp; Human Action Needed: <strong>{'Yes' if latest_job.requires_human_action else 'No'}</strong></p>"
        )
        if latest_job.error_message:
            parts.append(f'<p style="color:#991b1b;"><strong>Job Error:</strong> {_esc(latest_job.error_message)}</p>')
        if ai_msg:
            parts.append(f"<p><strong>AI Extraction Message:</strong> {_esc(ai_msg)}</p>")

        insights = list(rs.get("ai_insights") or [])
        if insights:
            parts.append(
                "<h3>Per-Document AI &amp; Deterministic Summary</h3>"
                "<table><thead><tr>"
                "<th>Document</th><th>Doc Type</th><th>Relevant</th><th>AI Status</th><th>Det Status</th>"
                "<th>Chunks (OK/Total/Fail/Quota)</th><th>Fields (AI/Det/Rec/Conf)</th><th>Warnings / Diagnostics</th>"
                "</tr></thead><tbody>"
            )
            for ins in insights:
                rel_flag = "Yes" if ins.get("relevant_to_task", True) else f"No ({ins.get('relevance_reason') or 'excluded'})"
                chunk_str = (
                    f"{ins.get('successful_chunks', 0)}/{ins.get('total_chunks', 0)} "
                    f"(fail={ins.get('failed_chunks', 0)}, quota={ins.get('blocked_by_quota_chunks', 0)})"
                )
                fld_str = (
                    f"{ins.get('ai_field_count', 0)}/{ins.get('deterministic_field_count', 0)}/"
                    f"{ins.get('reconciled_field_count', 0)}/{ins.get('conflict_count', 0)}"
                )
                warns = list(ins.get("warnings") or [])
                if ins.get("error_category"):
                    warns.insert(0, f"[{ins.get('error_category')}]")
                parts.append(
                    "<tr>"
                    f"<td class=\"mono\">{_esc(ins.get('filename'))}</td>"
                    f"<td>{_esc(ins.get('detected_document_type'))}</td>"
                    f"<td>{_esc(rel_flag)}</td>"
                    f"<td>{_status_badge(ins.get('ai_status'))}</td>"
                    f"<td>{_status_badge(ins.get('deterministic_status'))}</td>"
                    f"<td class=\"mono\">{_esc(chunk_str)}</td>"
                    f"<td class=\"mono\">{_esc(fld_str)}</td>"
                    f"<td>{_esc(' | '.join(str(w) for w in warns) if warns else ins.get('summary'))}</td>"
                    "</tr>"
                )
            parts.append("</tbody></table>")

        job_logs = list(latest_job.logs or [])
        if job_logs:
            parts.append(
                "<h3>Latest Workflow Execution Logs</h3>"
                "<table><thead><tr><th>Timestamp</th><th>Stage</th><th>Level</th><th>Message</th></tr></thead><tbody>"
            )
            for lg in job_logs:
                parts.append(
                    "<tr>"
                    f"<td class=\"mono\">{_esc(lg.get('timestamp'))}</td>"
                    f"<td class=\"mono\">{_esc(lg.get('stage'))}</td>"
                    f"<td>{_status_badge(lg.get('level'))}</td>"
                    f"<td>{_esc(lg.get('message'))}</td>"
                    "</tr>"
                )
            parts.append("</tbody></table>")
    else:
        parts.append('<p class="muted">No LangGraph processing workflow has been executed yet.</p>')

    if chunks:
        parts.append(
            f"<h3>Persistent Extraction Chunks ({len(chunks)})</h3>"
            "<table><thead><tr>"
            "<th>Document</th><th>Chunk</th><th>Source Ref</th><th>Version</th>"
            "<th>Method</th><th>Status</th><th>Attempts</th><th>Error Category &amp; Diagnostic</th>"
            "</tr></thead><tbody>"
        )
        for ch in chunks:
            dname = docs_by_id.get(ch.document_id).filename if ch.document_id in docs_by_id else ch.document_id
            err_txt = " — ".join(
                p for p in [ch.last_error_category, ch.last_error_message] if p
            )
            parts.append(
                "<tr>"
                f"<td class=\"mono\">{_esc(dname)}</td>"
                f"<td>#{ch.chunk_index + 1}</td>"
                f"<td class=\"mono\">{_esc(ch.source_reference)}</td>"
                f"<td class=\"mono\">{_esc(ch.extraction_version)}</td>"
                f"<td class=\"mono\">{_esc(ch.extraction_method)}</td>"
                f"<td>{_status_badge(ch.status)}</td>"
                f"<td>{ch.attempt_count}</td>"
                f"<td>{_esc(err_txt)}</td>"
                "</tr>"
            )
        parts.append("</tbody></table>")

    # Section 3: Member Registry & Task Compatibility
    parts.append("<h2>3. Structural Member Registry &amp; Task Compatibility</h2>")
    if all_member_codes:
        def _classify_registry_rows() -> list[str]:
            ctx_idx = build_document_context_index(doc_texts)
            rows_html: list[str] = [
                "<table><thead><tr>"
                "<th>Member ID</th><th>Canonical Type</th><th>Conf.</th><th>Class. Status</th>"
                "<th>Review Status</th><th>Task Evaluation</th><th>Grades (Conc / Steel)</th><th>Sources &amp; Notes</th>"
                "</tr></thead><tbody>"
            ]
            for code in all_member_codes:
                reg = members_by_code.get(code)
                cls = classify_structural_member(
                    member_id=code,
                    records=recs_by_code.get(code, []),
                    context_index=ctx_idx,
                    existing_member=reg,
                )
                type_label = MEMBER_TYPE_LABELS.get(cls.member_type, cls.member_type)
                if code in compat_by_id:
                    task_eval = f"Compatible — {compat_by_id[code].get('status', '')}"
                elif code in excluded_by_id:
                    task_eval = f"Excluded — {excluded_by_id[code].get('exclusion_reason', '')}"
                else:
                    task_eval = "Pending Classification Review" if cls.needs_human_review else "Not in selected task scope"
                grades = f"{(reg.concrete_grade if reg and reg.concrete_grade else '—')} / {(reg.steel_grade if reg and reg.steel_grade else '—')}"
                note_bits = []
                if cls.review_reason:
                    note_bits.append(cls.review_reason)
                if cls.supporting_sources:
                    note_bits.append("Sources: " + ", ".join(cls.supporting_sources[:4]))
                rows_html.append(
                    "<tr>"
                    f"<td class=\"mono\"><strong>{_esc(cls.member_id)}</strong></td>"
                    f"<td>{_esc(type_label)} <span class=\"muted\">({_esc(cls.member_type)})</span></td>"
                    f"<td>{int(round(cls.confidence * 100))}%</td>"
                    f"<td>{_status_badge(cls.classification_status)}</td>"
                    f"<td>{_status_badge(cls.review_status)}</td>"
                    f"<td>{_esc(task_eval)}</td>"
                    f"<td class=\"mono\">{_esc(grades)}</td>"
                    f"<td>{_esc(' | '.join(note_bits))}</td>"
                    "</tr>"
                )
            rows_html.append("</tbody></table>")
            return rows_html

        parts.extend(await asyncio.to_thread(_classify_registry_rows))
    else:
        parts.append('<p class="muted">No structural members detected or registered yet.</p>')

    if cls_review_items:
        parts.append(
            f"<h3>Members Flagged for Classification Review ({len(cls_review_items)})</h3>"
            "<table><thead><tr><th>Member ID</th><th>Detected Type</th><th>Confidence</th><th>Reason</th></tr></thead><tbody>"
        )
        for item in cls_review_items:
            parts.append(
                "<tr>"
                f"<td class=\"mono\">{_esc(item.get('member_id'))}</td>"
                f"<td>{_esc(item.get('member_type_label') or item.get('member_type'))}</td>"
                f"<td>{int(round(float(item.get('confidence') or 0.0) * 100))}%</td>"
                f"<td>{_esc(item.get('review_reason'))}</td>"
                "</tr>"
            )
        parts.append("</tbody></table>")

    # Section 4: Conflicts & Deterministic Rule Evaluations
    parts.append("<h2>4. Engineering Conflicts &amp; Deterministic Rule Results</h2>")
    conflict_vr = [
        vr
        for vr in validation_results
        if vr.rule_code == "CROSS_DOC_CONFLICT" or vr.status == "conflict"
    ]
    other_vr = [
        vr
        for vr in validation_results
        if not (vr.rule_code == "CROSS_DOC_CONFLICT" or vr.status == "conflict")
    ]

    if conflict_vr:
        parts.append(
            f"<h3>Detailed Conflict Groups ({len(conflict_vr)} groups, {participating_conflict_records_count} participating records, {duplicate_evidence_count} duplicate evidence ignored as conflicts)</h3>"
        )
        for idx, cvr in enumerate(conflict_vr, start=1):
            grp = (
                cvr.details.get("group")
                if isinstance(cvr.details, dict) and isinstance(cvr.details.get("group"), dict)
                else {}
            )
            ctx_tags = " ".join(
                f"[{t}]"
                for t in [
                    grp.get("canonical_member_key"),
                    grp.get("reinforcement_position"),
                    grp.get("reinforcement_zone"),
                    grp.get("level"),
                ]
                if t
            )
            parts.append(
                f'<div class="conflict-box">'
                f'<strong>Conflict Group #{idx}: {_esc(cvr.member_id or "PROJECT")}</strong> '
                f'<span class="muted">{_esc(ctx_tags)}</span> — {_esc(cvr.message)}'
            )
            values_list = (
                cvr.details.get("values")
                if isinstance(cvr.details, dict) and isinstance(cvr.details.get("values"), list)
                else []
            )
            if values_list:
                parts.append(
                    "<table>"
                    "<colgroup>"
                    '<col style="width:16%;" /><col style="width:9%;" /><col style="width:9%;" />'
                    '<col style="width:18%;" /><col style="width:21%;" /><col style="width:17%;" /><col style="width:10%;" />'
                    "</colgroup>"
                    "<thead><tr>"
                    "<th>Record ID</th><th>Value</th><th>Normalized</th>"
                    "<th>Source Reference</th><th>Original Text</th><th>Method</th><th>Verification</th>"
                    "</tr></thead><tbody>"
                )
                for v in values_list:
                    rec_obj = records_by_id.get(str(v.get("record_id") or ""))
                    raw_val_txt = f"{v.get('value') or '—'}" + (f" {v.get('unit')}" if v.get("unit") else "")
                    nv = v.get("normalized_value") if v.get("normalized_value") is not None else (rec_obj.normalized_value if rec_obj else None)
                    nu = v.get("normalized_unit") or (rec_obj.normalized_unit if rec_obj else None)
                    norm_txt = f"{nv} {nu or ''}".strip() if nv is not None else "—"
                    orig_txt = v.get("original_text") or (rec_obj.original_text if rec_obj else None)
                    method_txt = v.get("extraction_method") or (rec_obj.extraction_method if rec_obj else None)
                    parts.append(
                        "<tr>"
                        f"<td class=\"mono\">{_esc(v.get('record_id'))}</td>"
                        f"<td><strong>{_esc(raw_val_txt)}</strong></td>"
                        f"<td>{_esc(norm_txt)}</td>"
                        f"<td class=\"mono\">{_esc(v.get('source'))}</td>"
                        f"<td class=\"mono\">{_esc(orig_txt)}</td>"
                        f"<td class=\"mono\">{_esc(method_txt)}</td>"
                        f"<td>{_status_badge(v.get('verification_status'))}</td>"
                        "</tr>"
                    )
                parts.append("</tbody></table>")
            parts.append("</div>")
    else:
        parts.append('<p class="muted">No active conflicts detected for this task.</p>')

    if other_vr:
        parts.append(
            f"<h3>Deterministic Engineering Rules Evaluated ({len(other_vr)})</h3>"
            "<table><thead><tr><th>Rule Code</th><th>Member</th><th>Status</th><th>Message</th></tr></thead><tbody>"
        )
        for vr in other_vr:
            parts.append(
                "<tr>"
                f"<td class=\"mono\">{_esc(vr.rule_code)}</td>"
                f"<td class=\"mono\">{_esc(vr.member_id or 'PROJECT')}</td>"
                f"<td>{_status_badge(vr.status)}</td>"
                f"<td>{_esc(vr.message)}</td>"
                "</tr>"
            )
        parts.append("</tbody></table>")

    # Section 5: Missing Required Information
    parts.append(f"<h2>5. Missing Required Inputs ({len(missing_items)})</h2>")
    if missing_items:
        parts.append(
            "<table><thead><tr><th>Severity</th><th>Member ID</th><th>Required Field</th><th>Status</th><th>Description</th></tr></thead><tbody>"
        )
        for mi in missing_items:
            parts.append(
                "<tr>"
                f"<td>{_status_badge(mi.severity)}</td>"
                f"<td class=\"mono\">{_esc(mi.member_id or 'PROJECT')}</td>"
                f"<td class=\"mono\">{_esc(mi.field_name)}</td>"
                f"<td>{'Resolved' if mi.is_resolved else 'Missing'}</td>"
                f"<td>{_esc(mi.description)}</td>"
                "</tr>"
            )
        parts.append("</tbody></table>")
    else:
        parts.append('<p class="muted">No missing required inputs reported for compatible members in this task.</p>')

    if missing_explanations:
        parts.append(
            f"<h3>Related Candidate Member Mapping Explanations ({len(missing_explanations)})</h3>"
            "<table><thead><tr>"
            "<th>Expected Member</th><th>Missing Field</th><th>Candidate Member</th>"
            "<th>Candidate Value &amp; Source</th><th>Mapping Status</th><th>Why Not Auto-Accepted</th>"
            "</tr></thead><tbody>"
        )
        for mex in missing_explanations:
            cand_val_src = f"{mex.get('candidate_value') or '—'} ({mex.get('candidate_source') or '—'})"
            parts.append(
                "<tr>"
                f"<td class=\"mono\">{_esc(mex.get('expected_member'))}</td>"
                f"<td class=\"mono\">{_esc(mex.get('missing_field'))}</td>"
                f"<td class=\"mono\">{_esc(mex.get('candidate_member'))} <span class=\"muted\">({_esc(mex.get('candidate_member_type'))})</span></td>"
                f"<td class=\"mono\">{_esc(cand_val_src)}</td>"
                f"<td>{_status_badge(mex.get('mapping_status'))}</td>"
                f"<td>{_esc(mex.get('reason_not_accepted'))}</td>"
                "</tr>"
            )
        parts.append("</tbody></table>")

    # Section 6: Complete Extracted Engineering Records (batched cleanly so large projects render fast!)
    parts.append(f"<h2>6. Complete Extracted Engineering Records ({len(records)})</h2>")
    if parts:
        html_batches.append("".join(parts))
        parts = []

    if records:
        rec_table_open = (
            "<table>"
            "<colgroup>"
            '<col style="width:4%;" /><col style="width:12%;" /><col style="width:11%;" />'
            '<col style="width:10%;" /><col style="width:17%;" /><col style="width:16%;" />'
            '<col style="width:11%;" /><col style="width:8%;" /><col style="width:11%;" />'
            "</colgroup>"
            "<thead><tr>"
            "<th>#</th><th>Member / Type</th><th>Field</th><th>Value / Norm.</th>"
            "<th>Source / Dwg / Rev</th><th>Original Text</th><th>Method / Conf.</th><th>Status</th><th>Notes</th>"
            "</tr></thead><tbody>"
        )
        batch_size = 400
        for start in range(0, len(records), batch_size):
            batch_parts = [rec_table_open]
            for offset, rec in enumerate(records[start : start + batch_size]):
                idx = start + offset + 1
                doc_obj = docs_by_id.get(rec.document_id) if rec.document_id else None
                src_str = rec.source_reference or (doc_obj.filename if doc_obj else "—")
                if doc_obj and doc_obj.filename and rec.source_reference and doc_obj.filename not in rec.source_reference:
                    src_str = f"{doc_obj.filename} ({rec.source_reference})"
                dwg_rev = " / ".join(x for x in [rec.drawing_number, rec.revision] if x)
                if dwg_rev:
                    src_str = f"{src_str} | {dwg_rev}"
                val_str = f"{rec.field_value or '—'}" + (f" {rec.unit}" if rec.unit else "")
                norm_str = (
                    f"{rec.normalized_value}" + (f" {rec.normalized_unit}" if rec.normalized_unit else "")
                    if rec.normalized_value is not None
                    else None
                )
                val_html = f"<span class=\"mono\"><strong>{_esc(val_str)}</strong></span>"
                if norm_str and norm_str != val_str:
                    val_html += f"<br /><span class=\"muted\">Norm: {_esc(norm_str)}</span>"
                conf_str = f"{int(round(rec.confidence * 100))}%" if rec.confidence is not None else "—"
                inf_tag = " | Inferred" if rec.is_inferred else ""
                batch_parts.append(
                    "<tr>"
                    f"<td>{idx}</td>"
                    f"<td><span class=\"mono\"><strong>{_esc(rec.member_id)}</strong></span><br /><span class=\"muted\">{_esc(rec.member_type)}</span></td>"
                    f"<td class=\"mono\">{_esc(rec.field_name)}</td>"
                    f"<td>{val_html}</td>"
                    f"<td class=\"mono\">{_esc(src_str)}</td>"
                    f"<td class=\"mono\">{_esc(rec.original_text)}</td>"
                    f"<td><span class=\"mono\">{_esc(rec.extraction_method)}</span><br /><span class=\"muted\">{_esc(conf_str)}{inf_tag}</span></td>"
                    f"<td>{_status_badge(rec.verification_status)}</td>"
                    f"<td>{_esc(rec.notes)}</td>"
                    "</tr>"
                )
            batch_parts.append("</tbody></table>")
            html_batches.append("".join(batch_parts))
            await asyncio.sleep(0)
    else:
        parts.append('<p class="muted">No extracted engineering records stored yet.</p>')

    # Section 7: Reinforcements, BBS, Drawings, Reviews & Audit Trail
    parts.append("<h2>7. Reinforcement Details, Generated Outputs, Reviews &amp; Audit Trail</h2>")

    if reinforcements:
        parts.append(
            f"<h3>Structured Reinforcement Records ({len(reinforcements)})</h3>"
            "<table><thead><tr><th>Member ID</th><th>Layer / Position</th><th>Bar Mark</th><th>Dia (mm)</th><th>Spacing (mm)</th><th>Qty</th><th>Source</th><th>Status</th></tr></thead><tbody>"
        )
        for rf in reinforcements:
            parts.append(
                "<tr>"
                f"<td class=\"mono\">{_esc(rf.member_id)}</td>"
                f"<td>{_esc(rf.layer_position)}</td>"
                f"<td class=\"mono\">{_esc(rf.bar_mark)}</td>"
                f"<td>{_esc(rf.bar_diameter_mm)}</td>"
                f"<td>{_esc(rf.spacing_mm)}</td>"
                f"<td>{_esc(rf.quantity)}</td>"
                f"<td class=\"mono\">{_esc(rf.source_reference)}</td>"
                f"<td>{_status_badge(rf.verification_status)}</td>"
                "</tr>"
            )
        parts.append("</tbody></table>")

    if drawings:
        parts.append(
            f"<h3>Generated CAD Drawings ({len(drawings)})</h3>"
            "<table><thead><tr><th>Member ID</th><th>Drawing Type</th><th>Filename</th><th>Format</th><th>Units</th><th>Approval Status</th></tr></thead><tbody>"
        )
        for dr in drawings:
            parts.append(
                "<tr>"
                f"<td class=\"mono\">{_esc(dr.member_id)}</td>"
                f"<td>{_esc(dr.drawing_type)}</td>"
                f"<td class=\"mono\">{_esc(dr.file_name)}</td>"
                f"<td>{_esc(dr.file_format)}</td>"
                f"<td>{_esc(dr.units)}</td>"
                f"<td>{_status_badge(dr.approval_status)}</td>"
                "</tr>"
            )
        parts.append("</tbody></table>")

    if bbs_rows:
        total_len_m = sum(float(b.total_length_m or 0.0) for b in bbs_rows)
        total_wt_kg = sum(float(b.total_weight_kg or 0.0) for b in bbs_rows)
        parts.append(
            f"<h3>Generated Bar Bending Schedule ({len(bbs_rows)} rows — Total Length: {total_len_m:.2f} m, Total Weight: {total_wt_kg:.2f} kg)</h3>"
            "<table><thead><tr>"
            "<th>Member</th><th>Bar Mark</th><th>Dia (mm)</th><th>Qty</th><th>Cut Len (mm)</th>"
            "<th>Shape Code</th><th>Bending Dims</th><th>Total Len (m)</th><th>Weight (kg)</th><th>Status</th><th>Source Ref</th>"
            "</tr></thead><tbody>"
        )
        for b in bbs_rows:
            bend_str = ", ".join(f"{k}={v}" for k, v in (b.bending_dimensions or {}).items()) or "—"
            parts.append(
                "<tr>"
                f"<td class=\"mono\">{_esc(b.member_id)}</td>"
                f"<td class=\"mono\">{_esc(b.bar_mark)}</td>"
                f"<td>{b.bar_diameter_mm}</td>"
                f"<td>{b.quantity}</td>"
                f"<td>{b.cut_length_mm}</td>"
                f"<td class=\"mono\">{_esc(b.shape_code)}</td>"
                f"<td class=\"mono\">{_esc(bend_str)}</td>"
                f"<td>{b.total_length_m:.2f}</td>"
                f"<td>{b.total_weight_kg:.2f}</td>"
                f"<td>{_status_badge(b.approval_status)}</td>"
                f"<td class=\"mono\">{_esc(b.source_reference)}</td>"
                "</tr>"
            )
        parts.append("</tbody></table>")

    if reviews:
        parts.append(
            f"<h3>Engineering Review Records ({len(reviews)})</h3>"
            "<table><thead><tr><th>Target Type</th><th>Target ID</th><th>Status</th><th>Comments</th><th>Reviewed At</th></tr></thead><tbody>"
        )
        for rv in reviews:
            parts.append(
                "<tr>"
                f"<td>{_esc(rv.target_type)}</td>"
                f"<td class=\"mono\">{_esc(rv.target_id)}</td>"
                f"<td>{_status_badge(rv.status)}</td>"
                f"<td>{_esc(rv.comments)}</td>"
                f"<td class=\"mono\">{_esc(rv.reviewed_at.isoformat() if rv.reviewed_at else None)}</td>"
                "</tr>"
            )
        parts.append("</tbody></table>")

    if audit_rows:
        parts.append(
            f"<h3>Project Audit Trail (Latest {len(audit_rows)} Actions)</h3>"
            "<table><thead><tr><th>Timestamp</th><th>Action</th><th>Resource</th><th>Details</th></tr></thead><tbody>"
        )
        for au in audit_rows:
            parts.append(
                "<tr>"
                f"<td class=\"mono\">{_esc(au.created_at.isoformat() if au.created_at else None)}</td>"
                f"<td class=\"mono\">{_esc(au.action)}</td>"
                f"<td class=\"mono\">{_esc(au.resource_type)}</td>"
                f"<td>{_esc(au.details)}</td>"
                "</tr>"
            )
        parts.append("</tbody></table>")

    if parts:
        html_batches.append("".join(parts))

    header_txt = f"StructCAD Complete Engineering Analysis | Project: {project.code} | Task: {task_type} | Gate: {overall_status}"
    footer_suffix = (
        "DIAGNOSTIC EXPORT (NOT CONSTRUCTION-READY)"
        if not is_ready
        else "VALIDATED EXPORT (APPROVE DRAWINGS BEFORE ISSUE)"
    )
    out_bytes = await asyncio.to_thread(
        _render_pdf_batches_sync,
        html_batches,
        header_txt=header_txt,
        footer_suffix=footer_suffix,
        generated_at=generated_at,
    )
    return out_bytes, _safe_filename(project.code, task_type)
