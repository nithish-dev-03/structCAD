import asyncio
import re
import time
import unicodedata

import pymupdf
import pytest
from sqlalchemy import select

from app.db.session import get_session_factory
from app.engineering.member_taxonomy import _match_member_context, build_document_context_index
from app.models.engineering import ExtractedRecord, ExtractionChunk, StructuralMember
from app.models.project import Document
from app.models.user import User
from app.models.workflow import GeneratedDrawing, GeneratedSchedule, ProcessingJob
from tests.test_auth_and_isolation import register_and_login


@pytest.mark.asyncio
async def test_complete_analysis_pdf_export_includes_conflicts_missing_and_all_records(test_client):
    """Ensure Complete Analysis PDF exports every piece of project data even when in Conflicting Data state."""
    _, tokens = await register_and_login(test_client, "pdf_owner@struct.io", "Report Owner")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    _, other_tokens = await register_and_login(test_client, "pdf_other@struct.io", "Other User")
    other_headers = {"Authorization": f"Bearer {other_tokens['access_token']}"}

    pid = (
        await test_client.post(
            "/api/v1/projects",
            headers=headers,
            json={"name": "Conflict Tower", "code": "RPT-99", "design_standard": "IS 456:2000", "default_units": "mm"},
        )
    ).json()["id"]

    session_factory = get_session_factory()
    async with session_factory() as db:
        owner = await db.scalar(select(User).where(User.email == "pdf_owner@struct.io"))
        assert owner is not None

        doc1 = Document(
            project_id=pid,
            owner_id=owner.id,
            filename="footing_schedule_revA.xlsx",
            file_extension=".xlsx",
            mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            file_size_bytes=4096,
            storage_key="doc1.xlsx",
            sha256_hash="abcdef1234567890",
            category="reinforcement_schedule",
            processing_status="parsed",
            parser_used="openpyxl",
            support_level="full",
        )
        doc2 = Document(
            project_id=pid,
            owner_id=owner.id,
            filename="ga_foundation_scan.png",
            file_extension=".png",
            mime_type="image/png",
            file_size_bytes=8192,
            storage_key="doc2.png",
            sha256_hash="9988776655443322",
            category="structural_drawing",
            processing_status="ocr_required",
            parser_used="image_ocr",
            support_level="partial",
            error_message="OCR provider unavailable; manual verification advised.",
        )
        db.add_all([doc1, doc2])
        await db.flush()

        db.add(
            ExtractionChunk(
                project_id=pid,
                owner_id=owner.id,
                document_id=doc1.id,
                chunk_index=0,
                source_reference="footing_schedule_revA.xlsx#chunk=1",
                content_hash="h1",
                extraction_version="v2.0:gemini",
                extraction_method="gemini_structured_extraction",
                status="blocked_by_quota",
                attempt_count=1,
                last_error_category="quota_exceeded",
                last_error_message="429 Quota exceeded during chunk run",
            )
        )

        db.add(
            StructuralMember(
                project_id=pid,
                owner_id=owner.id,
                member_code="F1-A1",
                member_type="isolated_footing",
                concrete_grade="M30",
                steel_grade="Fe500",
                units="mm",
                dimensions_json={
                    "_classification": {
                        "member_id": "F1-A1",
                        "member_type": "isolated_footing",
                        "confidence": 1.0,
                        "classification_status": "confirmed",
                        "review_status": "approved",
                    }
                },
                approval_status="classification_confirmed",
            )
        )

        # Conflicting verified records on F1-A1.width + unverified/rejected + special HTML chars + C20/16 low-confidence
        db.add_all(
            [
                ExtractedRecord(
                    project_id=pid,
                    owner_id=owner.id,
                    document_id=doc1.id,
                    member_id="F1-A1",
                    member_type="isolated_footing",
                    field_name="width",
                    field_value="1500",
                    unit="mm",
                    normalized_value="1500",
                    normalized_unit="mm",
                    drawing_number="STR-101",
                    revision="R0",
                    source_reference="footing_schedule_revA.xlsx!row=4",
                    original_text="F1-A1 width = 1500 mm <verified & checked>",
                    extraction_method="deterministic_table_extraction",
                    confidence=0.98,
                    verification_status="verified",
                ),
                ExtractedRecord(
                    project_id=pid,
                    owner_id=owner.id,
                    document_id=doc2.id,
                    member_id="F1-A1",
                    member_type="isolated_footing",
                    field_name="width",
                    field_value="1800",
                    unit="mm",
                    normalized_value="1800",
                    normalized_unit="mm",
                    drawing_number="STR-102",
                    revision="R1",
                    source_reference="ga_foundation_scan.png#region=2",
                    original_text="F1-A1 width = 1800 mm",
                    extraction_method="gemini_structured_extraction",
                    confidence=0.87,
                    verification_status="unverified",
                ),
                ExtractedRecord(
                    project_id=pid,
                    owner_id=owner.id,
                    document_id=doc1.id,
                    member_id="F1-A1",
                    member_type="isolated_footing",
                    field_name="clear_cover",
                    field_value="25",
                    unit="mm",
                    source_reference="footing_schedule_revA.xlsx!row=9",
                    original_text="old wrong cover 25mm",
                    extraction_method="deterministic_regex_extraction",
                    confidence=0.5,
                    verification_status="rejected",
                    notes="Superseded by 50 mm cover note",
                ),
                ExtractedRecord(
                    project_id=pid,
                    owner_id=owner.id,
                    document_id=doc1.id,
                    member_id="C20/16",
                    member_type=None,
                    field_name="concrete_grade",
                    field_value="C20/16",
                    unit=None,
                    source_reference="footing_schedule_revA.xlsx!row=12",
                    original_text="Grade C20/16",
                    extraction_method="deterministic_regex_extraction",
                    confidence=0.55,
                    verification_status="unverified",
                ),
            ]
        )

        db.add(
            ProcessingJob(
                project_id=pid,
                owner_id=owner.id,
                task_type="footing_reinforcement_detail",
                status="waiting_for_review",
                current_stage="human_review_gate",
                progress_percent=92,
                requires_human_action=True,
                logs=[
                    {
                        "timestamp": "2026-12-21T10:00:00Z",
                        "stage": "deterministic_validation",
                        "level": "warning",
                        "message": "Detected conflicting widths for F1-A1.",
                    }
                ],
                result_summary={
                    "ai_summary_message": "1 chunk blocked by quota; 1 cross-doc conflict flagged.",
                    "ai_insights": [
                        {
                            "filename": "footing_schedule_revA.xlsx",
                            "detected_document_type": "reinforcement_schedule",
                            "relevant_to_task": True,
                            "ai_status": "retry_pending",
                            "deterministic_status": "succeeded",
                            "total_chunks": 1,
                            "successful_chunks": 0,
                            "failed_chunks": 0,
                            "blocked_by_quota_chunks": 1,
                            "ai_field_count": 0,
                            "deterministic_field_count": 3,
                            "reconciled_field_count": 3,
                            "conflict_count": 1,
                            "warnings": ["Quota exceeded during chunk extraction"],
                        }
                    ],
                },
            )
        )

        drw = GeneratedDrawing(
            project_id=pid,
            owner_id=owner.id,
            member_id="F1-A1",
            drawing_type="footing_reinforcement_detail",
            file_name="F1-A1_footing.dxf",
            storage_key="F1-A1_footing.dxf",
            units="mm",
            approval_status="pending_review",
            ir_payload={},
        )
        db.add(drw)
        await db.flush()
        db.add(
            GeneratedSchedule(
                project_id=pid,
                owner_id=owner.id,
                drawing_id=drw.id,
                member_id="F1-A1",
                bar_mark="32",
                bar_diameter_mm=12.0,
                quantity=10,
                cut_length_mm=1620.0,
                shape_code="21",
                bending_dimensions={"A": 1400, "B": 110},
                total_length_m=16.2,
                total_weight_kg=14.39,
                approval_status="pending_review",
                source_reference="F1-A1 BBS test row",
            )
        )
        await db.commit()

    # Other user cannot export this project's PDF
    forbidden_resp = await test_client.get(
        f"/api/v1/projects/{pid}/analysis-report/pdf?task_type=footing_reinforcement_detail",
        headers=other_headers,
    )
    assert forbidden_resp.status_code in {403, 404}

    # Owner can export complete PDF even with conflicts, quota-blocked chunks, and missing fields!
    resp = await test_client.get(
        f"/api/v1/projects/{pid}/analysis-report/pdf?task_type=footing_reinforcement_detail",
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "application/pdf"
    assert "RPT-99_footing_reinforcement_detail_complete_analysis_report.pdf" in resp.headers.get(
        "content-disposition", ""
    )

    pdf_doc = pymupdf.open(stream=resp.content, filetype="pdf")
    assert len(pdf_doc) >= 1
    raw_text = "\n".join(page.get_text() for page in pdf_doc)
    pdf_doc.close()
    full_text = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", raw_text))

    assert "Complete Engineering Analysis Report" in full_text
    assert "Conflicting Data" in full_text
    assert "NOT CONSTRUCTION-READY" in full_text
    assert "footing_schedule_revA.xlsx" in full_text
    assert "ga_foundation_scan.png" in full_text
    assert "blocked_by_quota" in full_text
    assert "F1-A1" in full_text
    assert "1500" in full_text
    assert "1800" in full_text
    assert "<verified & checked>" in full_text
    assert "Superseded by 50 mm cover note" in full_text
    assert "C20/16" in full_text
    assert "F1-A1_footing.dxf" in full_text
    assert "14.39" in full_text
    assert "Page 1 of " in full_text


@pytest.mark.asyncio
async def test_large_pdf_report_nonblocking_and_context_index_parity(test_client):
    """Ensure context index matches full scan parity and 1,500+ record PDF exports cleanly without blocking concurrent calls."""
    blobs = [
        (
            "ga_notes.pdf",
            "F1-A1: Isolated Footing 1500x1500\n"
            + ("General reinforcement spacing note without member ID.\n" * 500)
            + "C20/16 Concrete grade note\n"
            + "B1-S1: Longitudinal Girder 450x1050\n",
        )
    ]
    ctx_idx = build_document_context_index(blobs)
    for mid in ("F1-A1", "B1-S1", "UNKNOWN-99"):
        direct = [(h.inferred_type, h.detail) for h in _match_member_context(mid, blobs)]
        indexed = [(h.inferred_type, h.detail) for h in _match_member_context(mid, blobs, context_index=ctx_idx)]
        assert indexed == direct

    _, tokens = await register_and_login(test_client, "scale_pdf@struct.io", "Scale PE")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    pid = (
        await test_client.post(
            "/api/v1/projects",
            headers=headers,
            json={"name": "Large PDF Perf", "code": "LPP-1"},
        )
    ).json()["id"]

    session_factory = get_session_factory()
    async with session_factory() as db:
        owner = await db.scalar(select(User).where(User.email == "scale_pdf@struct.io"))
        assert owner is not None
        db.add_all(
            [
                ExtractedRecord(
                    project_id=pid,
                    owner_id=owner.id,
                    member_id=f"F1-A{(i % 20) + 1}",
                    member_type="isolated_footing",
                    field_name="width" if i % 2 == 0 else "cut_length",
                    field_value=str(1500 + (i % 5)),
                    unit="mm",
                    source_reference=f"schedule.xlsx!row={i + 1}",
                    original_text=f"row {i + 1}",
                    extraction_method="deterministic_table_extraction",
                    confidence=0.95,
                    verification_status="unverified",
                )
                for i in range(1500)
            ]
        )
        await db.commit()

    t0 = time.perf_counter()
    pdf_resp, health_resp, proj_resp = await asyncio.gather(
        test_client.get(
            f"/api/v1/projects/{pid}/analysis-report/pdf?task_type=footing_reinforcement_detail",
            headers=headers,
        ),
        test_client.get("/api/v1/health/live"),
        test_client.get("/api/v1/projects", headers=headers),
    )
    elapsed = time.perf_counter() - t0
    assert pdf_resp.status_code == 200
    assert health_resp.status_code == 200
    assert proj_resp.status_code == 200
    assert elapsed < 10.0

    pdf_doc = pymupdf.open(stream=pdf_resp.content, filetype="pdf")
    assert len(pdf_doc) >= 15
    first_page_text = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", pdf_doc[0].get_text()))
    pdf_doc.close()
    assert "1500" in first_page_text
