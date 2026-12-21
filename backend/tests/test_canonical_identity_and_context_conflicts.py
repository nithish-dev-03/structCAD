import re
import unicodedata

import pymupdf
import pytest
from sqlalchemy import select

from app.db.session import get_session_factory
from app.document_processors.classifier import HeuristicDocumentClassifier
from app.embeddings.vector_store import ProjectVectorStore
from app.extraction.service import DeterministicTextFallbackExtractor
from app.models.engineering import ExtractedRecord
from app.models.project import Document
from app.models.user import User
from app.workflows.graph import StructuralWorkflowRunner
from tests.test_auth_and_isolation import register_and_login


class _DummyVecStore(ProjectVectorStore):
    async def index_project_chunks(self, db, *, project_id: str, owner_id: str) -> int:
        return 0

    async def search_similar_chunks(self, db, *, project_id: str, owner_id: str, query: str, top_k: int = 4, category_filter=None):
        return []


@pytest.mark.asyncio
async def test_canonical_identity_task_isolation_and_context_conflicts(test_client):
    """Covers Cases 1-6, 9, 11, and 12 of canonical identity & context-aware conflict validation."""
    _, tokens = await register_and_login(test_client, "canon_pe@struct.io", "Canonical PE")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    pid = (
        await test_client.post(
            "/api/v1/projects",
            headers=headers,
            json={"name": "Canonical Identity Suite", "code": "CIS-01", "default_units": "mm"},
        )
    ).json()["id"]

    session_factory = get_session_factory()
    async with session_factory() as db:
        owner = await db.scalar(select(User).where(User.email == "canon_pe@struct.io"))
        assert owner is not None

        doc_col = Document(
            project_id=pid,
            owner_id=owner.id,
            filename="column_layout.dxf",
            file_extension=".dxf",
            mime_type="application/dxf",
            file_size_bytes=512,
            storage_key="col.dxf",
            sha256_hash="c1",
            category="structural_drawing",
            processing_status="parsed",
        )
        doc_ftg = Document(
            project_id=pid,
            owner_id=owner.id,
            filename="foundation_layout.dxf",
            file_extension=".dxf",
            mime_type="application/dxf",
            file_size_bytes=512,
            storage_key="ftg.dxf",
            sha256_hash="f1",
            category="foundation_drawing",
            processing_status="parsed",
        )
        db.add_all([doc_col, doc_ftg])
        await db.flush()

        # 1. Same member_id 'A1' in TWO separate drawings as column (450) vs isolated_footing (1800)
        # MUST NOT merge automatically and MUST NOT trigger a 450 vs 1800 width conflict!
        for fname, val in [
            ("width", "450"),
            ("depth", "450"),
            ("clear_cover", "40"),
            ("longitudinal_bar_diameter", "20"),
            ("longitudinal_bar_quantity", "8"),
            ("tie_diameter", "10"),
            ("tie_spacing", "150"),
        ]:
            db.add(
                ExtractedRecord(
                    project_id=pid,
                    owner_id=owner.id,
                    document_id=doc_col.id,
                    member_id="A1",
                    member_type="column",
                    field_name=fname,
                    field_value=val,
                    unit="nos" if fname == "longitudinal_bar_quantity" else "mm",
                    source_reference="column_layout.dxf#A1",
                    original_text=f"COL A1 {fname}={val}",
                    extraction_method="ezdxf_entity_extraction",
                    confidence=0.95,
                    verification_status="verified",
                )
            )
        for fname, val in [
            ("width", "1800"),
            ("length", "1800"),
            ("thickness", "500"),
            ("clear_cover", "50"),
            ("bottom_bar_diameter", "12"),
            ("bottom_bar_spacing", "150"),
        ]:
            db.add(
                ExtractedRecord(
                    project_id=pid,
                    owner_id=owner.id,
                    document_id=doc_ftg.id,
                    member_id="A1",
                    member_type="isolated_footing",
                    field_name=fname,
                    field_value=val,
                    unit="mm",
                    source_reference="foundation_layout.dxf#A1",
                    original_text=f"FTG A1 {fname}={val}",
                    extraction_method="ezdxf_entity_extraction",
                    confidence=0.95,
                    verification_status="verified",
                )
            )

        # 2 & 3. Beam B1 with differing top (20mm) vs bottom (16mm) diameters + unit-equivalent width (300mm vs 0.3m)
        # + identical duplicate evidence from same source -> ZERO false conflicts!
        db.add_all(
            [
                ExtractedRecord(
                    project_id=pid,
                    owner_id=owner.id,
                    document_id=doc_col.id,
                    member_id="B1",
                    member_type="beam",
                    field_name="width",
                    field_value="300",
                    unit="mm",
                    source_reference="beam_sched.xlsx!row=2",
                    extraction_method="deterministic_table_extraction",
                    verification_status="verified",
                ),
                ExtractedRecord(
                    project_id=pid,
                    owner_id=owner.id,
                    document_id=doc_ftg.id,
                    member_id="B1",
                    member_type="beam",
                    field_name="width",
                    field_value="0.3",
                    unit="m",
                    source_reference="beam_ga.pdf#p1",
                    extraction_method="gemini_structured_extraction",
                    verification_status="verified",
                ),
                ExtractedRecord(
                    project_id=pid,
                    owner_id=owner.id,
                    document_id=doc_col.id,
                    member_id="B1",
                    member_type="beam",
                    field_name="width",
                    field_value="300",
                    unit="mm",
                    source_reference="beam_sched.xlsx!row=2",
                    extraction_method="deterministic_table_extraction",
                    verification_status="verified",
                ),
                ExtractedRecord(
                    project_id=pid,
                    owner_id=owner.id,
                    document_id=doc_col.id,
                    member_id="B1",
                    member_type="beam",
                    field_name="bottom_bar_diameter",
                    field_value="20",
                    unit="mm",
                    reinforcement_position="top",
                    source_reference="beam_bbs.xlsx!top",
                    original_text="location=Main Top",
                    extraction_method="deterministic_table_extraction",
                    verification_status="verified",
                ),
                ExtractedRecord(
                    project_id=pid,
                    owner_id=owner.id,
                    document_id=doc_col.id,
                    member_id="B1",
                    member_type="beam",
                    field_name="bottom_bar_diameter",
                    field_value="16",
                    unit="mm",
                    reinforcement_position="bottom",
                    source_reference="beam_bbs.xlsx!bot",
                    original_text="location=Main Bot",
                    extraction_method="deterministic_table_extraction",
                    verification_status="verified",
                ),
                # 5 & 9. Slab S1 with genuine conflicting revisions R0 (150mm) vs R1 (200mm)
                ExtractedRecord(
                    project_id=pid,
                    owner_id=owner.id,
                    document_id=doc_col.id,
                    member_id="S1",
                    member_type="deck_slab",
                    field_name="thickness",
                    field_value="150",
                    unit="mm",
                    revision="R0",
                    source_reference="slab_R0.pdf#p1",
                    extraction_method="gemini_structured_extraction",
                    verification_status="verified",
                ),
                ExtractedRecord(
                    project_id=pid,
                    owner_id=owner.id,
                    document_id=doc_ftg.id,
                    member_id="S1",
                    member_type="deck_slab",
                    field_name="thickness",
                    field_value="200",
                    unit="mm",
                    revision="R1",
                    source_reference="slab_R1.pdf#p1",
                    extraction_method="gemini_structured_extraction",
                    verification_status="verified",
                ),
            ]
        )
        await db.commit()

    # Column validation: A1 column is clean, B1 & S1 are excluded and their conflicts do NOT leak into column_reinforcement_detail!
    col_val = (
        await test_client.post(
            f"/api/v1/projects/{pid}/validate",
            headers=headers,
            json={"task_type": "column_reinforcement_detail"},
        )
    ).json()
    assert col_val["conflict_count"] == 0
    assert col_val["project_conflict_groups_count"] == 1  # Only S1 genuine conflict project-wide!
    col_compat = [m for m in col_val["compatible_members"] if m["member_id"] == "A1"]
    assert len(col_compat) == 1
    assert col_compat[0]["member_type"] == "column"
    assert col_compat[0]["status"] == "Ready for Generation"

    # Footing validation: A1 footing stays isolated_footing with 1800mm and zero conflicts!
    ftg_val = (
        await test_client.post(
            f"/api/v1/projects/{pid}/validate",
            headers=headers,
            json={"task_type": "footing_reinforcement_detail"},
        )
    ).json()
    assert ftg_val["conflict_count"] == 0
    ftg_compat = [m for m in ftg_val["compatible_members"] if m["member_id"] == "A1"]
    assert len(ftg_compat) == 1
    assert ftg_compat[0]["member_type"] == "isolated_footing"

    # Beam validation: B1 unit-equivalent (300mm vs 0.3m), duplicate evidence, and top(20) vs bottom(16) produce 0 conflicts!
    beam_val = (
        await test_client.post(
            f"/api/v1/projects/{pid}/validate",
            headers=headers,
            json={"task_type": "beam_reinforcement_detail"},
        )
    ).json()
    assert beam_val["conflict_count"] == 0
    assert beam_val["duplicate_evidence_count"] >= 1

    # Slab validation: genuine conflict R0 (150) vs R1 (200) stays unresolved & distinguishable, blocking CAD & matching PDF!
    slab_val = (
        await test_client.post(
            f"/api/v1/projects/{pid}/validate",
            headers=headers,
            json={"task_type": "deck_slab_reinforcement_detail"},
        )
    ).json()
    assert slab_val["conflict_count"] == 1
    assert slab_val["overall_status"] == "Conflicting Data"
    grp = slab_val["conflict_groups"][0]
    assert set(grp["revisions"]) == {"R0", "R1"}

    # Case 12: Genuine conflict on footing blocks CAD generation
    r_bad = (
        await test_client.post(
            f"/api/v1/projects/{pid}/extractions",
            headers=headers,
            json={
                "member_id": "F_BLK",
                "member_type": "isolated_footing",
                "field_name": "width",
                "field_value": "1500",
                "unit": "mm",
            },
        )
    ).json()
    await test_client.patch(f"/api/v1/extraction/{r_bad['id']}", headers=headers, json={"verification_status": "verified"})
    r_bad2 = (
        await test_client.post(
            f"/api/v1/projects/{pid}/extractions",
            headers=headers,
            json={
                "member_id": "F_BLK",
                "member_type": "isolated_footing",
                "field_name": "width",
                "field_value": "1900",
                "unit": "mm",
            },
        )
    ).json()
    await test_client.patch(f"/api/v1/extraction/{r_bad2['id']}", headers=headers, json={"verification_status": "verified"})

    elig_blk = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/F_BLK/eligibility?drawing_type=footing_reinforcement_detail",
            headers=headers,
        )
    ).json()
    assert elig_blk["eligible"] is False
    assert elig_blk["eligibility_code"] == "CONFLICTING_DATA"
    gen_blk = await test_client.post(
        f"/api/v1/projects/{pid}/generate",
        headers=headers,
        json={"member_id": "F_BLK", "drawing_type": "footing_reinforcement_detail"},
    )
    assert gen_blk.status_code == 422

    # Case 11: Report conflict count matches detailed conflict groups
    pdf_resp = await test_client.get(
        f"/api/v1/projects/{pid}/analysis-report/pdf?task_type=deck_slab_reinforcement_detail",
        headers=headers,
    )
    assert pdf_resp.status_code == 200
    pdf_doc = pymupdf.open(stream=pdf_resp.content, filetype="pdf")
    full_txt = re.sub(
        r"\s+",
        " ",
        unicodedata.normalize("NFKC", "\n".join(p.get_text() for p in pdf_doc)),
    )
    pdf_doc.close()
    assert "Detailed Conflict Groups (1 groups," in full_txt
    assert "Conflict Group #1: S1" in full_txt
    assert "[rev R0]" in full_txt and "[rev R1]" in full_txt


@pytest.mark.asyncio
async def test_controlled_alias_mapping_and_idempotent_rerun_deduplication(test_client):
    """Covers Cases 7, 8 (controlled aliases only via explicit approval), and 10 (no duplicates on rerun)."""
    _, tokens = await register_and_login(test_client, "alias_pe@struct.io", "Alias PE")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    pid = (
        await test_client.post(
            "/api/v1/projects",
            headers=headers,
            json={"name": "Alias & Dedup", "code": "AL-01"},
        )
    ).json()["id"]

    session_factory = get_session_factory()
    async with session_factory() as db:
        owner = await db.scalar(select(User).where(User.email == "alias_pe@struct.io"))
        assert owner is not None
        doc = Document(
            project_id=pid,
            owner_id=owner.id,
            filename="column_schedule.xlsx",
            file_extension=".xlsx",
            mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            file_size_bytes=512,
            storage_key="col_sched.xlsx",
            sha256_hash="cs1",
            category="reinforcement_schedule",
            processing_status="parsed",
            extracted_text="COLUMN C-C1-GF: Width = 450 mm, Length = 500 mm, Cover = 40 mm",
        )
        db.add(doc)
        await db.flush()

        # Seed C1 (partial) and complete C-C1-GF (same type: column) + unrelated beam B1-X
        db.add(
            ExtractedRecord(
                project_id=pid,
                owner_id=owner.id,
                document_id=doc.id,
                member_id="C1",
                member_type="column",
                field_name="concrete_grade",
                field_value="M30",
                source_reference="column_schedule.xlsx!C1",
                extraction_method="gemini_structured_extraction",
                verification_status="verified",
            )
        )
        for fname, val, unit in [
            ("width", "450", "mm"),
            ("depth", "500", "mm"),
            ("clear_cover", "40", "mm"),
            ("longitudinal_bar_diameter", "20", "mm"),
            ("longitudinal_bar_quantity", "8", "nos"),
            ("tie_diameter", "10", "mm"),
            ("tie_spacing", "150", "mm"),
        ]:
            db.add(
                ExtractedRecord(
                    project_id=pid,
                    owner_id=owner.id,
                    document_id=doc.id,
                    member_id="C-C1-GF",
                    member_type="column",
                    field_name=fname,
                    field_value=val,
                    unit=unit,
                    source_reference="column_schedule.xlsx!row=10",
                    extraction_method="deterministic_table_extraction",
                    verification_status="verified",
                )
            )
        db.add(
            ExtractedRecord(
                project_id=pid,
                owner_id=owner.id,
                document_id=doc.id,
                member_id="B1-X",
                member_type="beam",
                field_name="width",
                field_value="300",
                unit="mm",
                source_reference="beam_sched.xlsx!row=2",
                extraction_method="deterministic_table_extraction",
                verification_status="verified",
            )
        )
        await db.commit()

        # Case 10: Re-running extraction twice must not create duplicate records
        runner = StructuralWorkflowRunner(
            db,
            extractor=DeterministicTextFallbackExtractor(),
            vector_store=_DummyVecStore(),
            document_classifier=HeuristicDocumentClassifier(),
        )
        c1, _ = await runner.extract_and_persist_document(
            doc=doc, project_id=pid, owner_id=owner.id, task_type="column_reinforcement_detail"
        )
        await db.commit()
        c2, _ = await runner.extract_and_persist_document(
            doc=doc, project_id=pid, owner_id=owner.id, task_type="column_reinforcement_detail"
        )
        await db.commit()
        assert c2 == 0 and c1 >= 0

    # Before alias approval: C1 MUST report missing column fields and surface C-C1-GF candidate explanation
    val_before = (
        await test_client.post(
            f"/api/v1/projects/{pid}/validate",
            headers=headers,
            json={"task_type": "column_reinforcement_detail"},
        )
    ).json()
    c1_missing_before = [m["field_name"] for m in val_before["missing_items"] if m["member_id"] == "C1"]
    assert "width" in c1_missing_before
    assert any(
        e["expected_member"] == "C1" and e["candidate_member"] == "C-C1-GF"
        for e in val_before["missing_field_explanations"]
    )

    # Incompatible cross-type alias (column C1 -> beam B1-X) MUST be rejected with 409!
    bad_alias = await test_client.post(
        f"/api/v1/projects/{pid}/members/C1/approve-alias",
        headers=headers,
        json={"target_member_id": "B1-X"},
    )
    assert bad_alias.status_code == 409

    # Explicit engineer approval linking column C1 -> C-C1-GF resolves C1's missing fields cleanly!
    ok_alias = await test_client.post(
        f"/api/v1/projects/{pid}/members/C1/approve-alias",
        headers=headers,
        json={
            "target_member_id": "C-C1-GF",
            "target_member_type": "column",
            "source_evidence": "column_schedule.xlsx",
            "notes": "C1 column grid maps to ground floor column C-C1-GF",
        },
    )
    assert ok_alias.status_code == 200, ok_alias.text
    assert ok_alias.json()["aliases"][0]["target_member_id"] == "C-C1-GF"

    val_after = (
        await test_client.post(
            f"/api/v1/projects/{pid}/validate",
            headers=headers,
            json={"task_type": "column_reinforcement_detail"},
        )
    ).json()
    c1_missing_after = [m for m in val_after["missing_items"] if m["member_id"] == "C1"]
    assert c1_missing_after == []
