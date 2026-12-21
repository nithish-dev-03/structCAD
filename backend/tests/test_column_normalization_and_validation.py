"""Regression tests for column reinforcement field normalization, schema, evidence aggregation, and metrics."""

import io

import ezdxf
import openpyxl
import pytest
from sqlalchemy import select

from app.db.session import get_session_factory
from app.document_processors.spreadsheet_processor import ExcelProcessor
from app.engineering.field_normalization import (
    CANONICAL_COLUMN_SCHEMA,
    normalize_engineering_field_name,
)
from app.engineering.member_taxonomy import MEMBER_REQUIRED_FIELDS
from app.models.engineering import ExtractedRecord, StructuralMember
from app.models.project import Document
from app.models.user import User
from tests.test_auth_and_isolation import register_and_login


def test_column_field_normalization_rules():
    # 1. main_bar_diameter -> longitudinal_bar_diameter for columns
    assert (
        normalize_engineering_field_name("main_bar_diameter", member_type="column")
        == "longitudinal_bar_diameter"
    )
    assert (
        normalize_engineering_field_name("main_bar_diameter", member_type="pier")
        == "longitudinal_bar_diameter"
    )
    # 2. main_bar_quantity -> longitudinal_bar_quantity for columns
    assert (
        normalize_engineering_field_name("main_bar_quantity", member_type="column")
        == "longitudinal_bar_quantity"
    )
    # 3. stirrup_spacing & stirrup_diameter -> tie_spacing / tie_diameter for columns
    assert (
        normalize_engineering_field_name("stirrup_spacing", member_type="column")
        == "tie_spacing"
    )
    assert (
        normalize_engineering_field_name("stirrup_diameter", member_type="column")
        == "tie_diameter"
    )
    assert (
        normalize_engineering_field_name("length", member_type="column") == "depth"
    )

    # 4a. No incorrect bottom_bar_diameter mapping on columns without longitudinal semantics
    assert (
        normalize_engineering_field_name(
            "bottom_bar_diameter",
            member_type="column",
            original_text="Bottom bars T12",
            source_reference="Beam_Schedule.pdf#page=1",
        )
        == "bottom_bar_diameter"
    )
    assert (
        normalize_engineering_field_name(
            "bottom_bar_diameter",
            member_type="column",
            original_text="T12",
            source_reference="Column_Schedule.pdf#page=1",
        )
        == "bottom_bar_diameter"
    )

    # 4b. Column aliases must NOT leak onto beams, footings, or slabs
    assert normalize_engineering_field_name("stirrup_spacing", member_type="beam") == "stirrup_spacing"
    assert normalize_engineering_field_name("main_bar_diameter", member_type="beam") == "main_bar_diameter"
    assert normalize_engineering_field_name("length", member_type="isolated_footing") == "length"
    assert normalize_engineering_field_name("bottom_bar_diameter", member_type="deck_slab") == "bottom_bar_diameter"

    # Canonical column schema matches required fields exactly (no bottom_bar_diameter, no dual length+depth)
    col_req = [f for f, _, _ in MEMBER_REQUIRED_FIELDS["column"]]
    assert tuple(col_req) == CANONICAL_COLUMN_SCHEMA
    assert "bottom_bar_diameter" not in col_req
    assert "length" not in col_req


@pytest.mark.asyncio
async def test_c1_c2_c3_column_validation_corroboration_and_metrics(test_client):
    """Cases 5, 6, 8, 9, 10, 11: C1/C2/C3 synthetic fixture with PDF+Excel corroboration,
    duplicate copy counting, unique canonical unverified fields, unverified vs missing distinction,
    and footing validation exclusion."""
    _, tokens = await register_and_login(test_client, "colgold@struct.io", "Column Engineer")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    p_res = await test_client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Golden Test Column Fixture", "code": "SC-GOLD-TEST"},
    )
    assert p_res.status_code == 201
    pid = p_res.json()["id"]

    async with get_session_factory()() as db:
        owner = await db.scalar(select(User).where(User.email == "colgold@struct.io"))
        doc_pdf = Document(
            project_id=pid,
            owner_id=owner.id,
            filename="Column_Schedule.pdf",
            file_extension=".pdf",
            mime_type="application/pdf",
            file_size_bytes=1024,
            storage_key="col_pdf.pdf",
            sha256_hash="cpdf1",
            category="reinforcement_drawing",
            processing_status="parsed",
        )
        doc_xlsx = Document(
            project_id=pid,
            owner_id=owner.id,
            filename="Column_Schedule.xlsx",
            file_extension=".xlsx",
            mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            file_size_bytes=1024,
            storage_key="col_xlsx.xlsx",
            sha256_hash="cxlsx1",
            category="reinforcement_schedule",
            processing_status="parsed",
        )
        db.add_all([doc_pdf, doc_xlsx])
        await db.flush()

        for cid in ("C1", "C2", "C3"):
            # PDF extraction uses main_bar_* and stirrup_* aliases + repeated copy of width
            pdf_rows = [
                ("width", "300", "mm", f"Column_Schedule.pdf#page=1#table=1#row={cid}"),
                ("width", "300", "mm", f"Column_Schedule.pdf#page=1#table=1#row={cid}"),  # exact duplicate
                ("depth", "450", "mm", f"Column_Schedule.pdf#page=1#table=1#row={cid}"),
                ("clear_cover", "40", "mm", f"Column_Schedule.pdf#page=1#table=1#row={cid}"),
                ("main_bar_diameter", "16", "mm", f"Column_Schedule.pdf#page=1#table=1#row={cid}"),
                ("main_bar_quantity", "8", "nos", f"Column_Schedule.pdf#page=1#table=1#row={cid}"),
                ("stirrup_diameter", "8", "mm", f"Column_Schedule.pdf#page=1#table=1#row={cid}"),
                ("stirrup_spacing", "150", "mm", f"Column_Schedule.pdf#page=1#table=1#row={cid}"),
            ]
            for fname, val, unit, ref in pdf_rows:
                db.add(
                    ExtractedRecord(
                        project_id=pid,
                        owner_id=owner.id,
                        document_id=doc_pdf.id,
                        member_id=cid,
                        member_type="column",
                        field_name=fname,
                        field_value=val,
                        unit=unit,
                        source_reference=ref,
                        original_text=f"{cid}: {fname}={val}{unit}",
                        extraction_method="gemini_structured_extraction",
                        confidence=0.95,
                        verification_status="unverified",
                    )
                )

            # Excel extraction corroborates exact same values (using canonical + legacy aliases)
            xlsx_rows = [
                ("width", "300", "mm", f"Column_Schedule.xlsx!Columns:row={cid}:col=width"),
                ("length", "450", "mm", f"Column_Schedule.xlsx!Columns:row={cid}:col=depth"),
                ("clear_cover", "40", "mm", f"Column_Schedule.xlsx!Columns:row={cid}:col=cover"),
                ("longitudinal_bar_diameter", "16", "mm", f"Column_Schedule.xlsx!Columns:row={cid}:col=main_dia"),
                ("main_bar_quantity", "8", "nos", f"Column_Schedule.xlsx!Columns:row={cid}:col=main_qty"),
                ("tie_diameter", "8", "mm", f"Column_Schedule.xlsx!Columns:row={cid}:col=tie_dia"),
                ("tie_spacing", "150", "mm", f"Column_Schedule.xlsx!Columns:row={cid}:col=tie_sp"),
            ]
            for fname, val, unit, ref in xlsx_rows:
                db.add(
                    ExtractedRecord(
                        project_id=pid,
                        owner_id=owner.id,
                        document_id=doc_xlsx.id,
                        member_id=cid,
                        member_type="column",
                        field_name=fname,
                        field_value=val,
                        unit=unit,
                        source_reference=ref,
                        original_text=f"{cid}: {fname}={val}{unit}",
                        extraction_method="deterministic_table_extraction",
                        confidence=0.99,
                        verification_status="unverified",
                    )
                )
        await db.commit()

    # 1. Column validation: zero missing items, zero conflicts, corroborated unverified status preserved!
    val_col = (
        await test_client.post(
            f"/api/v1/projects/{pid}/validate",
            headers=headers,
            json={"task_type": "column_reinforcement_detail"},
        )
    ).json()

    assert val_col["overall_status"] == "Needs Review"
    assert val_col["missing_items"] == []
    assert val_col["conflict_count"] == 0
    assert val_col["duplicate_evidence_count"] == 3  # 1 duplicate width copy per C1/C2/C3
    # 7 unique canonical fields x 3 members = 21 unique fields (NOT 45 raw records!)
    assert val_col["unverified_count"] == 21
    assert val_col["unverified_fields_count"] == 21
    assert val_col["unverified_evidence_count"] == 45

    compat_ids = [m["member_id"] for m in val_col["compatible_members"]]
    assert compat_ids == ["C1", "C2", "C3"]
    c1_summary = val_col["compatible_members"][0]
    assert set(c1_summary["applicable_requirements"]) == set(CANONICAL_COLUMN_SCHEMA)
    assert c1_summary["missing_fields"] == []
    assert c1_summary["unverified_count"] == 7
    assert c1_summary["field_evidence_summary"]["longitudinal_bar_diameter"]["corroborated"] is True
    assert c1_summary["field_evidence_summary"]["longitudinal_bar_diameter"]["status"] == "unverified"
    assert "main_bar_diameter" in c1_summary["field_evidence_summary"]["longitudinal_bar_diameter"]["original_field_names"]

    # Repeated validation does NOT create duplicate StructuralMember rows
    await test_client.post(
        f"/api/v1/projects/{pid}/validate",
        headers=headers,
        json={"task_type": "column_reinforcement_detail"},
    )
    async with get_session_factory()() as db:
        members = (
            await db.scalars(select(StructuralMember).where(StructuralMember.project_id == pid))
        ).all()
        assert len(members) == 3

    # 2. Case 10: Corroborated unverified evidence STILL blocks CAD as NEEDS_REVIEW (never silently promoted!)
    c1_elig = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/C1/eligibility?drawing_type=column_reinforcement_detail",
            headers=headers,
        )
    ).json()
    assert c1_elig["eligible"] is False
    assert c1_elig["status"] == "NEEDS_REVIEW"
    assert c1_elig["eligibility_code"] == "UNVERIFIED_DATA"
    assert c1_elig["missing_fields"] == []
    assert len(c1_elig["unverified_fields"]) == 7

    # 3. Case 9: Footing validation excludes C1, C2, C3 cleanly without footing missing items
    val_ftg = (
        await test_client.post(
            f"/api/v1/projects/{pid}/validate",
            headers=headers,
            json={"task_type": "footing_reinforcement_detail"},
        )
    ).json()
    assert val_ftg["compatible_members"] == []
    excluded_ids = {m["member_id"]: m for m in val_ftg["excluded_members"]}
    assert set(excluded_ids.keys()) == {"C1", "C2", "C3"}
    assert "Column" in excluded_ids["C1"]["exclusion_reason"]
    assert val_ftg["missing_items"] == []


@pytest.mark.asyncio
async def test_column_conflict_blocks_and_bottom_bar_not_mis_mapped(test_client):
    """Cases 4, 7, 11: Genuine conflict stays unresolved across aliases; untagged bottom_bar_diameter
    never satisfies longitudinal_bar_diameter; missing fields use corrected schema."""
    _, tokens = await register_and_login(test_client, "colconf@struct.io", "Conflict Engineer")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    p_res = await test_client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Column Conflict & Missing Check", "code": "SC-COL-CONF"},
    )
    pid = p_res.json()["id"]

    async with get_session_factory()() as db:
        owner = await db.scalar(select(User).where(User.email == "colconf@struct.io"))
        doc1 = Document(
            project_id=pid,
            owner_id=owner.id,
            filename="Col_Draw.pdf",
            file_extension=".pdf",
            mime_type="application/pdf",
            file_size_bytes=512,
            storage_key="cd1.pdf",
            sha256_hash="cd1",
            category="reinforcement_drawing",
            processing_status="parsed",
        )
        doc2 = Document(
            project_id=pid,
            owner_id=owner.id,
            filename="Col_Sched.xlsx",
            file_extension=".xlsx",
            mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            file_size_bytes=512,
            storage_key="cs1.xlsx",
            sha256_hash="cs1",
            category="reinforcement_schedule",
            processing_status="parsed",
        )
        db.add_all([doc1, doc2])
        await db.flush()

        # C1: genuine conflict on main_bar_diameter (16) vs longitudinal_bar_diameter (20)
        for doc_id, fname, val, unit, ref in [
            (doc1.id, "width", "300", "mm", "Col_Draw.pdf#C1"),
            (doc1.id, "depth", "450", "mm", "Col_Draw.pdf#C1"),
            (doc1.id, "clear_cover", "40", "mm", "Col_Draw.pdf#C1"),
            (doc1.id, "main_bar_diameter", "16", "mm", "Col_Draw.pdf#C1"),
            (doc2.id, "longitudinal_bar_diameter", "20", "mm", "Col_Sched.xlsx!C1"),
            (doc1.id, "main_bar_quantity", "8", "nos", "Col_Draw.pdf#C1"),
            (doc1.id, "stirrup_diameter", "8", "mm", "Col_Draw.pdf#C1"),
            (doc1.id, "stirrup_spacing", "150", "mm", "Col_Draw.pdf#C1"),
        ]:
            db.add(
                ExtractedRecord(
                    project_id=pid,
                    owner_id=owner.id,
                    document_id=doc_id,
                    member_id="C1",
                    member_type="column",
                    field_name=fname,
                    field_value=val,
                    unit=unit,
                    source_reference=ref,
                    original_text=f"{fname}={val}{unit}",
                    extraction_method="deterministic_table_extraction",
                    confidence=0.95,
                    verification_status="verified",
                )
            )

        # C2: has stray bottom_bar_diameter=12 and only width/depth -> must still report
        # longitudinal_bar_diameter, clear_cover, longitudinal_bar_quantity, tie_diameter, tie_spacing as missing
        for fname, val, unit in [
            ("width", "300", "mm"),
            ("depth", "450", "mm"),
            ("bottom_bar_diameter", "12", "mm"),
        ]:
            db.add(
                ExtractedRecord(
                    project_id=pid,
                    owner_id=owner.id,
                    document_id=doc1.id,
                    member_id="C2",
                    member_type="column",
                    field_name=fname,
                    field_value=val,
                    unit=unit,
                    source_reference="Col_Draw.pdf#C2",
                    original_text="bottom bars T12",
                    extraction_method="deterministic_regex_extraction",
                    confidence=0.9,
                    verification_status="unverified",
                )
            )
        await db.commit()

    val = (
        await test_client.post(
            f"/api/v1/projects/{pid}/validate",
            headers=headers,
            json={"task_type": "column_reinforcement_detail"},
        )
    ).json()

    assert val["overall_status"] == "Conflicting Data"
    assert val["conflict_count"] == 1
    assert val["conflict_groups"][0]["member_id"] == "C1"
    assert val["conflict_groups"][0]["field_name"] == "longitudinal_bar_diameter"

    c2_missing = {
        m["field_name"] for m in val["missing_items"] if m["member_id"] == "C2"
    }
    assert c2_missing == {
        "clear_cover",
        "longitudinal_bar_diameter",
        "longitudinal_bar_quantity",
        "tie_diameter",
        "tie_spacing",
    }
    assert "bottom_bar_diameter" not in c2_missing
    assert "length" not in c2_missing

    c1_elig = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/C1/eligibility?drawing_type=column_reinforcement_detail",
            headers=headers,
        )
    ).json()
    assert c1_elig["eligible"] is False
    assert c1_elig["status"] == "CONFLICTING_DATA"


@pytest.mark.asyncio
async def test_column_excel_upload_verify_and_dxf_generation(test_client, tmp_path):
    """Case 12: Excel column schedule extraction -> canonical fields -> validation -> verify -> DXF."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Column Schedule"
    ws.append(
        [
            "Member ID",
            "Width (mm)",
            "Depth (mm)",
            "Clear Cover (mm)",
            "Main Dia (mm)",
            "Main Bars Qty",
            "Tie Dia (mm)",
            "Tie Sp (mm)",
        ]
    )
    ws.append(["C1", 300, 450, 40, 16, 8, 8, 150])
    xlsx_path = tmp_path / "Column_Schedule.xlsx"
    wb.save(xlsx_path)

    proc = ExcelProcessor()
    parsed = proc.process(xlsx_path, "Column_Schedule.xlsx")
    cand_map = {c.field_name: c.field_value for c in parsed.structured_candidates if c.member_id == "C1"}
    assert cand_map == {
        "width": "300",
        "depth": "450",
        "clear_cover": "40",
        "longitudinal_bar_diameter": "16",
        "longitudinal_bar_quantity": "8",
        "tie_diameter": "8",
        "tie_spacing": "150",
    }
    assert "bottom_bar_diameter" not in cand_map
    assert "length" not in cand_map

    _, tokens = await register_and_login(test_client, "coldxf@struct.io", "DXF Engineer")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    p_res = await test_client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "Column DXF Flow", "code": "SC-COL-DXF"},
    )
    pid = p_res.json()["id"]

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    up = await test_client.post(
        f"/api/v1/projects/{pid}/documents",
        headers=headers,
        files=[
            (
                "files",
                (
                    "Column_Schedule.xlsx",
                    buf.getvalue(),
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                ),
            )
        ],
    )
    assert up.status_code == 201, up.text

    # Before verification: Needs Review & CAD blocked
    val_pre = (
        await test_client.post(
            f"/api/v1/projects/{pid}/validate",
            headers=headers,
            json={"task_type": "column_reinforcement_detail"},
        )
    ).json()
    assert val_pre["overall_status"] == "Needs Review"
    assert val_pre["missing_items"] == []
    assert val_pre["unverified_count"] == 7

    # Bulk verify extracted records -> Ready for Generation -> DXF succeeds with 8 longitudinal bars
    await test_client.patch(
        f"/api/v1/projects/{pid}/extractions/bulk",
        headers=headers,
        json={
            "selection_scope": "all_matching",
            "filters": {"member_id": "C1"},
            "verification_status": "verified",
        },
    )
    val_post = (
        await test_client.post(
            f"/api/v1/projects/{pid}/validate",
            headers=headers,
            json={"task_type": "column_reinforcement_detail"},
        )
    ).json()
    assert val_post["overall_status"] == "Ready for Generation"
    assert val_post["unverified_count"] == 0

    gen = await test_client.post(
        f"/api/v1/projects/{pid}/generate",
        headers=headers,
        json={"member_id": "C1", "drawing_type": "column_reinforcement_detail", "units": "mm"},
    )
    assert gen.status_code == 201, gen.text
    dl = await test_client.get(f"/api/v1/generation/{gen.json()['id']}/download", headers=headers)
    doc = ezdxf.read(io.StringIO(dl.content.decode("utf-8")))
    assert len(doc.audit().errors) == 0
    assert len([e for e in doc.modelspace() if e.dxftype() == "CIRCLE"]) == 8
