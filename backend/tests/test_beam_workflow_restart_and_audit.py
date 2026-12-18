import io

import docx
import ezdxf
import pytest
from sqlalchemy import select

from app.cad_generation.engine import CadGenerationEngine
from app.cad_generation.ir import (
    BeamDetailIR,
    BeamStirrupZone,
    CADDrawingIR,
    ColumnDetailIR,
    ReinforcementSpec,
)
from app.db.session import get_session_factory
from app.document_processors.classifier import HeuristicDocumentClassifier
from app.embeddings.vector_store import ProjectVectorStore
from app.models.engineering import ExtractedRecord
from app.models.user import AuditLog
from app.models.workflow import ProcessingJob
from app.workflows.graph import StructuralWorkflowRunner
from tests.test_auth_and_isolation import register_and_login
from tests.test_workflow_and_f1_e2e import MockEmbeddingProvider, MockGeminiExtractor


def _make_docx_spec_bytes() -> bytes:
    """Synthetic TEST-ONLY specification DOCX."""
    d = docx.Document()
    d.add_paragraph("SYNTHETIC TEST-ONLY SPECIFICATION — NOT FOR CONSTRUCTION")
    t = d.add_table(rows=2, cols=3)
    t.cell(0, 0).text = "Parameter"
    t.cell(0, 1).text = "Value"
    t.cell(0, 2).text = "Unit"
    t.cell(1, 0).text = "Concrete Grade"
    t.cell(1, 1).text = "M30"
    t.cell(1, 2).text = "-"
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def _make_csv_beam_schedule_bytes() -> bytes:
    return (
        b"member_id,member_type,width_mm,thickness_mm,length_mm,cover_mm\n"
        b"B1,beam,350,650,6000,30\n"
        b"B2,beam,300,550,5000,30\n"
    )


def _make_test_matrix_csv_bytes() -> bytes:
    return (
        b"test_id,stage,target_members,expected_finding,expected_gate_state\n"
        b"TC-01,INGEST,B1,Skip non-design matrix,BLOCKED_CONFLICT\n"
    )


def test_beam_and_column_renderer_rejects_missing_bar_quantities(tmp_path):
    """Verify silent fallback quantities (bot.quantity or 2 / col or 4) are completely eliminated."""
    engine = CadGenerationEngine()
    bad_beam = BeamDetailIR.model_construct(
        member_kind="beam",
        member_id="B_NO_QTY",
        span_mm=5000.0,
        width_mm=300.0,
        depth_mm=600.0,
        clear_cover_mm=30.0,
        bottom_longitudinal=ReinforcementSpec(
            bar_mark="B1", diameter_mm=20.0, spacing_mm=150.0, quantity=None, source="test"
        ),
        top_longitudinal=ReinforcementSpec(
            bar_mark="T1", diameter_mm=16.0, quantity=2, source="test"
        ),
        stirrup_zones=[
            BeamStirrupZone(
                zone_name="full", start_ratio=0.0, end_ratio=1.0, diameter_mm=8.0, spacing_mm=150.0
            )
        ],
    )
    ir = CADDrawingIR.model_construct(
        drawing_type="beam_reinforcement_detail",
        member_id="B_NO_QTY",
        dimensions_mm={"width": 300.0, "length": 5000.0, "thickness": 600.0},
        clear_cover_mm=30.0,
        reinforcement={},
        member_ir=bad_beam,
        units="mm",
        layer_standard="BS8666",
    )
    with pytest.raises(ValueError, match="explicit bottom longitudinal bar quantity"):
        engine.generate(ir, tmp_path / "bad_beam.dxf")

    bad_col = ColumnDetailIR.model_construct(
        member_kind="column",
        member_id="C_NO_QTY",
        width_mm=400.0,
        depth_mm=400.0,
        clear_cover_mm=40.0,
        longitudinal_bars=ReinforcementSpec(
            bar_mark="L1", diameter_mm=20.0, spacing_mm=150.0, quantity=None, source="test"
        ),
        tie_diameter_mm=10.0,
        tie_spacing_mm=150.0,
        tie_configuration="closed_rect_tie",
    )
    col_ir = CADDrawingIR.model_construct(
        drawing_type="column_reinforcement_detail",
        member_id="C_NO_QTY",
        dimensions_mm={"width": 400.0, "length": 400.0, "thickness": 400.0},
        clear_cover_mm=40.0,
        reinforcement={},
        member_ir=bad_col,
        units="mm",
        layer_standard="BS8666",
    )
    with pytest.raises(ValueError, match="explicit longitudinal bar quantity"):
        engine.generate(col_ir, tmp_path / "bad_col.dxf")


@pytest.mark.asyncio
async def test_durable_restart_review_actions_and_e2e_beam_dxf_generation(test_client):
    """TEST-ONLY E2E: extraction -> durable HITL restart -> conflict resolution -> beam DXF + BBS."""
    _, tokens = await register_and_login(test_client, "beam_e2e@struct.io", "Lead Beam PE")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    pid = (
        await test_client.post(
            "/api/v1/projects",
            headers=headers,
            json={"name": "Beam E2E Synthetic", "code": "BEAM-TEST", "default_units": "mm"},
        )
    ).json()["id"]

    # 1. Upload CSV schedule, DOCX table, and test_case_matrix (must be skipped as non-design)
    up_res = await test_client.post(
        f"/api/v1/projects/{pid}/documents",
        headers=headers,
        files=[
            ("files", ("beam_schedule.csv", _make_csv_beam_schedule_bytes(), "text/csv")),
            (
                "files",
                (
                    "project_spec.docx",
                    _make_docx_spec_bytes(),
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                ),
            ),
            ("files", ("08_test_case_matrix.csv", _make_test_matrix_csv_bytes(), "text/csv")),
        ],
    )
    assert up_res.status_code == 201, up_res.text

    # Confirm test matrix produced ZERO structural records and CSV mapped B1/B2 individually
    all_recs = (
        await test_client.get(f"/api/v1/projects/{pid}/extractions?page_size=100", headers=headers)
    ).json()["items"]
    assert not any("TC-01" in (r["member_id"] or "") for r in all_recs)
    b1_width_recs = [r for r in all_recs if r["member_id"] == "B1" and r["field_name"] == "width"]
    assert len(b1_width_recs) == 1
    assert b1_width_recs[0]["field_value"] == "350"
    assert any(r["member_id"] == "B2" and r["field_value"] == "300" for r in all_recs)

    # 2. Add an unrelated conflicting deck slab DS-01 (must NOT block B1 later!) and conflicting B1 cover
    c1 = (
        await test_client.post(
            f"/api/v1/projects/{pid}/extractions",
            headers=headers,
            json={
                "member_id": "DS-01",
                "member_type": "deck_slab",
                "field_name": "clear_cover",
                "field_value": "25",
                "unit": "mm",
            },
        )
    ).json()
    c2 = (
        await test_client.post(
            f"/api/v1/projects/{pid}/extractions",
            headers=headers,
            json={
                "member_id": "DS-01",
                "member_type": "deck_slab",
                "field_name": "clear_cover",
                "field_value": "40",
                "unit": "mm",
            },
        )
    ).json()
    assert c1["id"] != c2["id"]

    # 3. Start LangGraph workflow -> pauses cleanly at human_review_gate (missing B1 reinforcement)
    proc_res = await test_client.post(
        f"/api/v1/projects/{pid}/process",
        headers=headers,
        json={"task_type": "beam_reinforcement_detail"},
    )
    assert proc_res.status_code == 202
    job_id = proc_res.json()["id"]
    job_paused = (await test_client.get(f"/api/v1/jobs/{job_id}", headers=headers)).json()
    assert job_paused["status"] == "waiting_for_review"
    assert job_paused["requires_human_action"] is True

    # 4. Resume with NO changes -> must detect unchanged state and NOT claim resolution
    noop_resume = (
        await test_client.post(
            f"/api/v1/jobs/{job_id}/resume",
            headers=headers,
            json={"action": "recheck", "notes": "Clicking recheck without fixing anything"},
        )
    ).json()
    assert noop_resume["status"] == "waiting_for_review"
    assert noop_resume["result_summary"]["resume_no_change"] is True
    assert "no records, verifications, or classifications changed" in noop_resume["result_summary"][
        "ai_summary_message"
    ].lower()

    # 5. Add and verify complete beam reinforcement for B1 (leave DS-01 conflict unresolved!)
    for fname, val, unit in [
        ("clear_cover", "30", "mm"),
        ("bottom_bar_diameter", "20", "mm"),
        ("bottom_bar_quantity", "4", "nos"),
        ("top_bar_diameter", "16", "mm"),
        ("top_bar_quantity", "3", "nos"),
        ("stirrup_diameter", "8", "mm"),
        ("stirrup_spacing", "180", "mm"),
        ("stirrup_left_spacing", "100", "mm"),
        ("stirrup_right_spacing", "100", "mm"),
        ("anchorage_length", "450", "mm"),
    ]:
        await test_client.post(
            f"/api/v1/projects/{pid}/extractions",
            headers=headers,
            json={
                "member_id": "B1",
                "member_type": "beam",
                "field_name": fname,
                "field_value": val,
                "unit": unit,
            },
        )

    # Verify all B1 records
    latest_recs = (
        await test_client.get(f"/api/v1/projects/{pid}/extractions?page_size=100", headers=headers)
    ).json()["items"]
    b1_ids = [r["id"] for r in latest_recs if r["member_id"] == "B1"]
    await test_client.patch(
        f"/api/v1/projects/{pid}/extractions/bulk",
        headers=headers,
        json={"record_ids": b1_ids, "verification_status": "verified"},
    )
    count_before_restart = len(latest_recs)

    # 6. Simulate backend restart: instantiate a fresh StructuralWorkflowRunner & resume from DB checkpoint
    session_factory = get_session_factory()
    async with session_factory() as db:
        fresh_runner = StructuralWorkflowRunner(
            db,
            extractor=MockGeminiExtractor(),
            vector_store=ProjectVectorStore(provider=MockEmbeddingProvider()),
            document_classifier=HeuristicDocumentClassifier(),
        )
        # Confirm durable checkpoint exists across fresh runner instances
        compiled = fresh_runner.build_graph()
        snap = await compiled.aget_state({"configurable": {"thread_id": f"job-{job_id}"}})
        assert snap is not None and snap.next == ("human_review_gate",)

        job_row = await db.get(ProcessingJob, job_id)
        assert job_row is not None
        resumed = await fresh_runner.resume(
            job=job_row,
            action="resolve_conflict",
            selected_record_id=c2["id"],
            rejected_record_ids=[c1["id"]],
            notes="Verified 40 mm GA cover per Rev-A",
            actor_email="beam_e2e@struct.io",
        )
        assert resumed.status in {"completed", "waiting_for_review"}

        # Check conflict resolution preserved rejected alternative + created audit log
        rejected_row = await db.get(ExtractedRecord, c1["id"])
        assert rejected_row is not None
        assert rejected_row.verification_status == "rejected"
        assert rejected_row.field_value == "25"
        assert "Rejected by beam_e2e@struct.io" in (rejected_row.notes or "")

        audit = (
            await db.scalars(
                select(AuditLog).where(
                    AuditLog.project_id == pid,
                    AuditLog.action == "CONFLICT_RESOLVED",
                )
            )
        ).all()
        assert len(audit) == 1

    # Confirm no duplicate extraction records were created across resume
    post_recs = (
        await test_client.get(f"/api/v1/projects/{pid}/extractions?page_size=100", headers=headers)
    ).json()["items"]
    assert len(post_recs) == count_before_restart

    # 7. Member-specific CAD eligibility & DXF generation for B1 (even if B2 in project is incomplete)
    elig = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/B1/eligibility?drawing_type=beam_reinforcement_detail",
            headers=headers,
        )
    ).json()
    assert elig["eligible"] is True
    assert elig["eligibility_code"] == "CAD_READY"

    gen_res = await test_client.post(
        f"/api/v1/projects/{pid}/generate",
        headers=headers,
        json={"member_id": "B1", "drawing_type": "beam_reinforcement_detail", "units": "mm"},
    )
    assert gen_res.status_code == 201, gen_res.text
    drawing = gen_res.json()
    assert drawing["approval_status"] == "pending_review"
    assert drawing["validation_report"]["valid"] is True

    # Reopen DXF with ezdxf and verify real geometry, units, dimensions, and BBS
    dl_res = await test_client.get(f"/api/v1/generation/{drawing['id']}/download", headers=headers)
    assert dl_res.status_code == 200
    dxf_doc = ezdxf.read(io.StringIO(dl_res.content.decode("utf-8")))
    audit_res = dxf_doc.audit()
    assert len(audit_res.errors) == 0
    assert dxf_doc.header.get("$INSUNITS") == 4
    circles = [e for e in dxf_doc.modelspace() if e.dxftype() == "CIRCLE"]
    dims = [e for e in dxf_doc.modelspace() if e.dxftype() == "DIMENSION"]
    assert len(circles) == 7  # Exact 4 bottom + 3 top bars
    assert len(dims) == 4

    bbs_rows = (await test_client.get(f"/api/v1/projects/{pid}/bbs?page_size=100", headers=headers)).json()["items"]
    b1_bbs = [b for b in bbs_rows if b["member_id"] == "B1"]
    assert len(b1_bbs) == 5  # 2 longitudinal layers + 3 stirrup zones
    bot_bbs = next(b for b in b1_bbs if b["quantity"] == 4 and b["bar_diameter_mm"] == 20.0)
    # 6000 - 2*30 + 2*450 = 6840 mm
    assert bot_bbs["cut_length_mm"] == 6840.0
