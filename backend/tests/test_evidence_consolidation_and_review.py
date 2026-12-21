"""Phase 8 regression tests: SC-GOLD-001 evidence consolidation, property review, source preview, metrics, and resume gate."""

import uuid

import ezdxf
import openpyxl
import pymupdf
import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import get_session_factory
from app.models.engineering import (
    EngineeringPropertyReview,
    ExtractedRecord,
    StructuralMember,
)
from app.models.project import Document, Project
from app.models.user import User
from app.models.workflow import GeneratedDrawing, ProcessingJob
from tests.test_auth_and_isolation import register_and_login


def _create_gold_files_on_disk(upload_dir, pid: str) -> dict[str, tuple[str, str]]:
    """Create real lightweight PDF, XLSX, and DXF files in upload storage for source-preview tests."""
    # 1. Column_Schedule.pdf
    pdf_key = f"{uuid.uuid4().hex}.pdf"
    pdf_path = upload_dir / pdf_key
    pdf_doc = pymupdf.open()
    page = pdf_doc.new_page()
    page.insert_text((72, 72), "Column Schedule SC-GOLD-001\nC1: 300x450, 8-T16, T8@150, Cover 40, M25 Fe500")
    pdf_doc.save(pdf_path)
    pdf_doc.close()

    # 2. Column_Schedule.xlsx
    xlsx_key = f"{uuid.uuid4().hex}.xlsx"
    xlsx_path = upload_dir / xlsx_key
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Columns"
    ws.append(["Member ID", "Width", "Depth", "Cover", "Main Dia", "Qty", "Tie Dia", "Tie Sp", "Concrete", "Steel"])
    ws.append(["C1", 300, 450, 40, 16, 8, 8, 150, "M25", "Fe500"])
    ws.append(["C2", 300, 450, 40, 16, 8, 8, 150, "M25", "Fe500"])
    ws.append(["C3", 300, 450, 40, 16, 8, 8, 150, "M25", "Fe500"])
    wb.save(xlsx_path)

    # 3. Column_Layout.dxf
    dxf_key = f"{uuid.uuid4().hex}.dxf"
    dxf_path = upload_dir / dxf_key
    dxf_doc = ezdxf.new("R2010")
    msp = dxf_doc.modelspace()
    msp.add_lwpolyline([(0, 0), (300, 0), (300, 450), (0, 450), (0, 0)])
    msp.add_text("C1 300x450", dxfattribs={"height": 20})
    dxf_doc.saveas(dxf_path)

    return {
        "pdf": (pdf_key, str(pdf_path)),
        "xlsx": (xlsx_key, str(xlsx_path)),
        "dxf": (dxf_key, str(dxf_path)),
    }


async def _seed_sc_gold_001(test_client, email: str = "gold_consol@struct.io") -> tuple[dict[str, str], str, dict[str, str]]:
    _, tokens = await register_and_login(test_client, email, "Lead Structural PE")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    p_res = await test_client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Golden Test – Two Storey RCC Residential Building", "code": "SC-GOLD-001"},
    )
    assert p_res.status_code == 201
    pid = p_res.json()["id"]

    upload_dir = get_settings().upload_path
    files_meta = _create_gold_files_on_disk(upload_dir, pid)

    async with get_session_factory()() as db:
        owner = await db.scalar(select(User).where(User.email == email))
        doc_pdf = Document(
            project_id=pid,
            owner_id=owner.id,
            filename="Column_Schedule.pdf",
            file_extension=".pdf",
            mime_type="application/pdf",
            file_size_bytes=512,
            storage_key=files_meta["pdf"][0],
            sha256_hash=f"pdf_{uuid.uuid4().hex}",
            category="reinforcement_drawing",
            processing_status="parsed",
        )
        doc_xlsx = Document(
            project_id=pid,
            owner_id=owner.id,
            filename="Column_Schedule.xlsx",
            file_extension=".xlsx",
            mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            file_size_bytes=512,
            storage_key=files_meta["xlsx"][0],
            sha256_hash=f"xlsx_{uuid.uuid4().hex}",
            category="reinforcement_schedule",
            processing_status="parsed",
        )
        doc_dxf = Document(
            project_id=pid,
            owner_id=owner.id,
            filename="Column_Layout.dxf",
            file_extension=".dxf",
            mime_type="application/dxf",
            file_size_bytes=512,
            storage_key=files_meta["dxf"][0],
            sha256_hash=f"dxf_{uuid.uuid4().hex}",
            category="structural_drawing",
            processing_status="parsed",
        )
        doc_notes = Document(
            project_id=pid,
            owner_id=owner.id,
            filename="Structural_General_Notes.pdf",
            file_extension=".pdf",
            mime_type="application/pdf",
            file_size_bytes=256,
            storage_key="notes_virtual.pdf",
            sha256_hash=f"notes_{uuid.uuid4().hex}",
            category="specification",
            processing_status="parsed",
            extracted_text="Concrete Grade M25, Steel Grade Fe500, Column clear cover 40 mm.",
        )
        db.add_all([doc_pdf, doc_xlsx, doc_dxf, doc_notes])
        await db.flush()

        # Seed 3 columns C1, C2, C3 x 9 canonical properties with 4 evidence observations each = 108 rows
        # (including PDF+Excel+DXF corroboration and duplicate extraction copies!)
        for idx, cid in enumerate(("C1", "C2", "C3"), start=2):
            entries = [
                # PDF AI + PDF Table duplicate chunk copy + Excel + DXF for width & depth
                (doc_pdf.id, "width", "300", "mm", f"Column_Schedule.pdf#page=1#table=1#row={idx-1}", "gemini_structured_extraction"),
                (doc_pdf.id, "width", "300", "mm", f"Column_Schedule.pdf#page=1#table=1#row={idx-1}", "gemini_structured_extraction"),  # dup copy
                (doc_xlsx.id, "width", "300", "mm", f"Column_Schedule.xlsx!Columns:row={idx}:col=width", "deterministic_table_extraction"),
                (doc_dxf.id, "width", "300", "mm", f"Column_Layout.dxf#entity={cid}", "ezdxf_entity_extraction"),
                (doc_pdf.id, "depth", "450", "mm", f"Column_Schedule.pdf#page=1#table=1#row={idx-1}", "gemini_structured_extraction"),
                (doc_xlsx.id, "length", "450", "mm", f"Column_Schedule.xlsx!Columns:row={idx}:col=depth", "deterministic_table_extraction"),  # alias depth vs length
                (doc_dxf.id, "depth", "450", "mm", f"Column_Layout.dxf#entity={cid}", "ezdxf_entity_extraction"),
                (doc_pdf.id, "clear_cover", "40", "mm", f"Column_Schedule.pdf#page=1#table=1#row={idx-1}", "deterministic_table_extraction"),
                (doc_notes.id, "clear_cover", "40", "mm", "Structural_General_Notes.pdf#page=1", "gemini_structured_extraction"),
                (doc_pdf.id, "main_bar_diameter", "16", "mm", f"Column_Schedule.pdf#page=1#table=1#row={idx-1}", "gemini_structured_extraction"),
                (doc_xlsx.id, "longitudinal_bar_diameter", "16", "mm", f"Column_Schedule.xlsx!Columns:row={idx}:col=main_dia", "deterministic_table_extraction"),
                (doc_pdf.id, "main_bar_quantity", "8", "nos", f"Column_Schedule.pdf#page=1#table=1#row={idx-1}", "gemini_structured_extraction"),
                (doc_xlsx.id, "longitudinal_bar_quantity", "8", "nos", f"Column_Schedule.xlsx!Columns:row={idx}:col=qty", "deterministic_table_extraction"),
                (doc_pdf.id, "stirrup_diameter", "8", "mm", f"Column_Schedule.pdf#page=1#table=1#row={idx-1}", "deterministic_table_extraction"),
                (doc_xlsx.id, "tie_diameter", "8", "mm", f"Column_Schedule.xlsx!Columns:row={idx}:col=tie_dia", "deterministic_table_extraction"),
                (doc_pdf.id, "stirrup_spacing", "150", "mm", f"Column_Schedule.pdf#page=1#table=1#row={idx-1}", "deterministic_table_extraction"),
                (doc_xlsx.id, "tie_spacing", "150", "mm", f"Column_Schedule.xlsx!Columns:row={idx}:col=tie_sp", "deterministic_table_extraction"),
                (doc_notes.id, "concrete_grade", "M25", None, "Structural_General_Notes.pdf#page=1", "gemini_structured_extraction"),
                (doc_xlsx.id, "concrete_grade", "M25", None, f"Column_Schedule.xlsx!Columns:row={idx}:col=concrete", "deterministic_table_extraction"),
                (doc_notes.id, "steel_grade", "Fe500", None, "Structural_General_Notes.pdf#page=1", "gemini_structured_extraction"),
                (doc_xlsx.id, "steel_grade", "Fe500", None, f"Column_Schedule.xlsx!Columns:row={idx}:col=steel", "deterministic_table_extraction"),
            ]
            for doc_id, fname, val, unit, ref, method in entries:
                db.add(
                    ExtractedRecord(
                        project_id=pid,
                        owner_id=owner.id,
                        document_id=doc_id,
                        member_id=cid,
                        member_type="column",
                        field_name=fname,
                        field_value=val,
                        unit=unit,
                        source_reference=ref,
                        original_text=f"{cid} {fname}={val}{unit or ''}",
                        extraction_method=method,
                        confidence=0.96,
                        verification_status="unverified",
                        is_inferred=False,
                    )
                )
        await db.commit()

    return headers, pid, {
        "pdf_doc": doc_pdf.id,
        "xlsx_doc": doc_xlsx.id,
        "dxf_doc": doc_dxf.id,
        "notes_doc": doc_notes.id,
    }


@pytest.mark.asyncio
async def test_sc_gold_consolidation_metrics_source_preview_and_review_workflow(test_client):
    """Cases 1, 2, 3, 4, 6, 7, 8, 9, 10, 11, 12 on SC-GOLD-001."""
    headers, pid, doc_ids = await _seed_sc_gold_001(test_client)

    # 1, 2, 3, 4, 6: Query consolidated Engineering Properties View (page 1, all 27 properties across C1/C2/C3)
    props_res = await test_client.get(
        f"/api/v1/projects/{pid}/properties?page=1&page_size=50", headers=headers
    )
    assert props_res.status_code == 200, props_res.text
    payload = props_res.json()
    props = payload["items"]
    metrics = payload["summary"]

    # Exact metrics distinction: 63 total observations consolidated into 27 unique canonical properties
    assert metrics["total_evidence_records"] == 63
    assert metrics["unique_canonical_properties"] == 27  # 3 columns x 9 canonical properties
    assert metrics["duplicate_evidence_records"] == 3  # 1 dup width observation per column
    assert metrics["independently_corroborated_properties"] == 27
    assert metrics["unverified_canonical_properties"] == 27
    assert metrics["verified_canonical_properties"] == 0
    assert metrics["missing_required_properties"] == 0

    c1_props = {p["canonical_field"]: p for p in props if p["member_id"] == "C1"}
    assert set(c1_props.keys()) == {
        "width",
        "depth",
        "clear_cover",
        "longitudinal_bar_diameter",
        "longitudinal_bar_quantity",
        "tie_diameter",
        "tie_spacing",
        "concrete_grade",
        "steel_grade",
    }
    assert c1_props["width"]["consolidated_value"] == "300"
    assert c1_props["width"]["independent_source_count"] == 3  # PDF, XLSX, DXF
    assert c1_props["width"]["duplicate_count"] == 1
    assert c1_props["width"]["corroborated"] is True
    assert c1_props["width"]["review_status"] == "unverified"  # confidence NEVER auto-verifies!
    assert [e["evidence_role"] for e in c1_props["width"]["evidence_records"]] == [
        "primary",
        "duplicate_copy",
        "independent_corroboration",
        "independent_corroboration",
    ]
    assert c1_props["depth"]["consolidated_value"] == "450"
    assert {e["original_field_name"] for e in c1_props["depth"]["evidence_records"]} == {"depth", "length"}
    assert c1_props["longitudinal_bar_diameter"]["consolidated_value"] == "16"
    assert c1_props["longitudinal_bar_quantity"]["consolidated_value"] == "8"
    assert c1_props["tie_diameter"]["consolidated_value"] == "8"
    assert c1_props["tie_spacing"]["consolidated_value"] == "150"
    assert c1_props["concrete_grade"]["consolidated_value"] == "M25"
    assert c1_props["steel_grade"]["consolidated_value"] == "Fe500"

    # 3. Source preview endpoints for PDF, XLSX, and DXF evidence observations
    pdf_rec_id = next(
        e["record_id"] for e in c1_props["width"]["evidence_records"] if e["document_id"] == doc_ids["pdf_doc"]
    )
    xlsx_rec_id = next(
        e["record_id"] for e in c1_props["width"]["evidence_records"] if e["document_id"] == doc_ids["xlsx_doc"]
    )
    dxf_rec_id = next(
        e["record_id"] for e in c1_props["width"]["evidence_records"] if e["document_id"] == doc_ids["dxf_doc"]
    )

    pdf_prev = (await test_client.get(f"/api/v1/projects/{pid}/evidence/{pdf_rec_id}/source-preview", headers=headers)).json()
    assert pdf_prev["preview_kind"] == "pdf_page"
    assert pdf_prev["page_image_base64"]
    assert "Column Schedule SC-GOLD-001" in pdf_prev["text_excerpt"]

    xlsx_prev = (await test_client.get(f"/api/v1/projects/{pid}/evidence/{xlsx_rec_id}/source-preview", headers=headers)).json()
    assert xlsx_prev["preview_kind"] == "spreadsheet_rows"
    assert xlsx_prev["sheet_name"] == "Columns"
    assert xlsx_prev["highlighted_row_index"] == 1

    dxf_prev = (await test_client.get(f"/api/v1/projects/{pid}/evidence/{dxf_rec_id}/source-preview", headers=headers)).json()
    assert dxf_prev["preview_kind"] == "dxf_geometry"
    assert len(dxf_prev["dxf_preview"]["primitives"]) >= 2

    # 8. Server-side pagination and filters on /properties and /extractions
    p1 = (await test_client.get(f"/api/v1/projects/{pid}/properties?page=1&page_size=10&member_id=C1", headers=headers)).json()
    assert p1["pagination"]["total_items"] == 9
    doc_filtered = (await test_client.get(f"/api/v1/projects/{pid}/extractions?document_id={doc_ids['dxf_doc']}&page_size=50", headers=headers)).json()
    assert doc_filtered["pagination"]["total_items"] == 6  # C1, C2, C3 x (width, depth)

    # 7 & 9. Property-level verification on C1.width records reviewer + timestamp, persists after refresh,
    # and does NOT silently mark C2.width or C1.depth verified!
    rev_c1_w = await test_client.post(
        f"/api/v1/projects/{pid}/properties/review",
        headers=headers,
        json={"property_key": c1_props["width"]["property_key"], "action": "verify"},
    )
    assert rev_c1_w.status_code == 200, rev_c1_w.text
    rev_data = rev_c1_w.json()
    assert rev_data["review_status"] == "verified"
    assert rev_data["reviewed_by"] == "gold_consol@struct.io"
    assert rev_data["reviewed_at"] is not None

    refreshed = (await test_client.get(f"/api/v1/projects/{pid}/properties?page=1&page_size=50", headers=headers)).json()
    ref_map = {p["property_key"]: p for p in refreshed["items"]}
    assert ref_map[c1_props["width"]["property_key"]]["review_status"] == "verified"
    assert ref_map[c1_props["depth"]["property_key"]]["review_status"] == "unverified"
    c2_width_prop = next(p for p in refreshed["items"] if p["member_id"] == "C2" and p["canonical_field"] == "width")
    assert c2_width_prop["review_status"] == "unverified"

    # 7b & 11. Engineer correction requires mandatory reason + provenance; needs_clarification / reject block CAD
    bad_corr = await test_client.post(
        f"/api/v1/projects/{pid}/properties/review",
        headers=headers,
        json={
            "property_key": c1_props["clear_cover"]["property_key"],
            "action": "correct_value",
            "corrected_value": "45",
            "corrected_unit": "mm",
        },
    )
    assert bad_corr.status_code == 422

    # Mark C1.tie_spacing as needs_clarification -> CAD eligibility stays blocked
    clarify_res = await test_client.post(
        f"/api/v1/projects/{pid}/properties/review",
        headers=headers,
        json={
            "property_key": c1_props["tie_spacing"]["property_key"],
            "action": "needs_clarification",
            "reason": "Verify confinement zone spacing near joint",
        },
    )
    assert clarify_res.status_code == 200
    assert clarify_res.json()["review_status"] == "needs_clarification"

    # Seed waiting workflow job and run bulk property verify across C1/C2/C3 -> verify C1.tie_spacing explicitly ->
    # Resume workflow (recheck) detects property review changes, completes without auto-generating DXF!
    async with get_session_factory()() as db:
        owner = await db.scalar(select(User).where(User.email == "gold_consol@struct.io"))
        job = ProcessingJob(
            project_id=pid,
            owner_id=owner.id,
            job_type="langgraph_pipeline",
            task_type="column_reinforcement_detail",
            status="waiting_for_review",
            current_stage="human_review_gate",
            progress_percent=92,
            requires_human_action=True,
            result_summary={"validation_status": "Needs Review"},
        )
        db.add(job)
        await db.commit()
        job_id = job.id

    # CAD blocked while tie_spacing needs clarification
    elig_clarify = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/C1/eligibility?drawing_type=column_reinforcement_detail",
            headers=headers,
        )
    ).json()
    assert elig_clarify["eligible"] is False
    assert elig_clarify["status"] == "NEEDS_REVIEW"

    # Select all matching canonical properties -> bulk verify all 27
    bulk_res = await test_client.post(
        f"/api/v1/projects/{pid}/properties/bulk-review",
        headers=headers,
        json={"selection_scope": "all_matching", "action": "verify"},
    )
    assert bulk_res.status_code == 200, bulk_res.text
    assert bulk_res.json()["updated_count"] == 27

    # 10 & 12. Re-check & resume sees all properties verified -> completes to cad_ready without creating DXF
    resume_res = await test_client.post(
        f"/api/v1/jobs/{job_id}/resume",
        headers=headers,
        json={"action": "recheck", "notes": "Verified consolidated properties"},
    )
    assert resume_res.status_code == 200, resume_res.text
    assert resume_res.json()["status"] == "completed"
    assert resume_res.json()["current_stage"] == "cad_ready"

    async with get_session_factory()() as db:
        drawings = (await db.scalars(select(GeneratedDrawing).where(GeneratedDrawing.project_id == pid))).all()
        members = (await db.scalars(select(StructuralMember).where(StructuralMember.project_id == pid))).all()
        prop_revs = (await db.scalars(select(EngineeringPropertyReview).where(EngineeringPropertyReview.project_id == pid))).all()
        assert len(drawings) == 0  # Case 12: NO automatic DXF generation
        assert len(members) == 3   # Case 4: exactly C1, C2, C3
        assert len(prop_revs) == 27


@pytest.mark.asyncio
async def test_conflicting_property_stays_unresolved_and_correct_value_preserves_history(test_client):
    """Cases 5 & 7: Conflicting values cannot be blindly verified without choosing a source or correcting,
    and engineer corrections preserve historical evidence rows while recording provenance."""
    headers, pid, doc_ids = await _seed_sc_gold_001(test_client, email="gold_conflict@struct.io")

    async with get_session_factory()() as db:
        owner = await db.scalar(select(User).where(User.email == "gold_conflict@struct.io"))
        proj = await db.scalar(select(Project).where(Project.id == pid))
        db.add(
            ExtractedRecord(
                project_id=proj.id,
                owner_id=owner.id,
                document_id=doc_ids["dxf_doc"],
                member_id="C1",
                member_type="column",
                field_name="depth",
                field_value="500",
                unit="mm",
                source_reference="Column_Layout.dxf#REV2",
                original_text="C1 DEPTH=500mm",
                extraction_method="ezdxf_entity_extraction",
                confidence=0.92,
                verification_status="unverified",
            )
        )
        await db.commit()

    props = (
        await test_client.get(
            f"/api/v1/projects/{pid}/properties?member_id=C1&conflicts_only=true",
            headers=headers,
        )
    ).json()["items"]
    assert len(props) == 1
    depth_prop = props[0]
    assert depth_prop["canonical_field"] == "depth"
    assert depth_prop["review_status"] == "conflict"
    assert set(depth_prop["distinct_values"]) == {"450 mm", "500 mm"}

    # Blindly verifying without selecting a value or correcting MUST fail with 422
    blind_verify = await test_client.post(
        f"/api/v1/projects/{pid}/properties/review",
        headers=headers,
        json={"property_key": depth_prop["property_key"], "action": "verify"},
    )
    assert blind_verify.status_code == 422

    # Bulk verify skips conflicting property cleanly
    bulk_skip = await test_client.post(
        f"/api/v1/projects/{pid}/properties/bulk-review",
        headers=headers,
        json={
            "selection_scope": "selected_keys",
            "property_keys": [depth_prop["property_key"]],
            "action": "verify",
        },
    )
    assert bulk_skip.status_code == 200
    assert bulk_skip.json()["skipped_conflicting_count"] == 1

    # Explicit engineer correction with mandatory reason + provenance verifies the property & preserves history
    corr_res = await test_client.post(
        f"/api/v1/projects/{pid}/properties/review",
        headers=headers,
        json={
            "property_key": depth_prop["property_key"],
            "action": "correct_value",
            "corrected_value": "450",
            "corrected_unit": "mm",
            "reason": "Confirmed architectural structural grid offset per RFI-12",
            "provenance": "RFI-12 & Column_Schedule.xlsx Rev A",
        },
    )
    assert corr_res.status_code == 200, corr_res.text
    corr_data = corr_res.json()
    assert corr_data["review_status"] == "verified"
    assert corr_data["corrected_value"] == "450"
    assert corr_data["correction_reason"] == "Confirmed architectural structural grid offset per RFI-12"
    # Historical conflicting observation (500 mm) is still preserved in evidence history as rejected!
    assert any(
        ev["extracted_value"] == "500" and ev["verification_status"] == "rejected"
        for ev in corr_data["evidence_records"]
    )
    assert any(
        ev["extraction_method"] == "user_provided" and ev["extracted_value"] == "450"
        for ev in corr_data["evidence_records"]
    )
