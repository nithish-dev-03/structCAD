"""Regression tests for evidence verification integrity, CAD eligibility, history, and canonical review isolation."""

import uuid
from typing import Any, Optional

import pytest
from sqlalchemy import select

from app.db.session import get_session_factory
from app.engineering.member_taxonomy import build_canonical_member_key
from app.models.engineering import EngineeringPropertyReview, ExtractedRecord, StructuralMember
from app.models.project import Document
from app.models.user import User
from tests.test_auth_and_isolation import register_and_login

COLUMN_FIELDS = [
    ("width", "300", "mm"),
    ("depth", "450", "mm"),
    ("clear_cover", "40", "mm"),
    ("longitudinal_bar_diameter", "16", "mm"),
    ("longitudinal_bar_quantity", "8", "nos"),
    ("tie_diameter", "8", "mm"),
    ("tie_spacing", "150", "mm"),
]

FOOTING_FIELDS = [
    ("width", "1800", "mm"),
    ("length", "1800", "mm"),
    ("thickness", "500", "mm"),
    ("clear_cover", "50", "mm"),
    ("bottom_bar_diameter", "12", "mm"),
    ("bottom_bar_spacing", "150", "mm"),
]


async def _create_project(test_client, email: str, code: str) -> tuple[dict[str, str], str, str]:
    _, tokens = await register_and_login(test_client, email, "Integrity PE")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    res = await test_client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": f"Integrity {code}", "code": code, "default_units": "mm"},
    )
    assert res.status_code == 201, res.text
    pid = res.json()["id"]
    async with get_session_factory()() as db:
        owner = await db.scalar(select(User).where(User.email == email))
        assert owner is not None
        uid = owner.id
    return headers, pid, uid


async def _create_document(db, *, pid: str, owner_id: str, filename: str, category: str = "reinforcement_drawing"):
    ext = ".xlsx" if filename.endswith(".xlsx") else ".pdf"
    doc = Document(
        project_id=pid,
        owner_id=owner_id,
        filename=filename,
        file_extension=ext,
        mime_type=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            if ext == ".xlsx"
            else "application/pdf"
        ),
        file_size_bytes=512,
        storage_key=f"{uuid.uuid4().hex}{ext}",
        sha256_hash=uuid.uuid4().hex * 2,
        category=category,
        processing_status="parsed",
    )
    db.add(doc)
    await db.flush()
    return doc


async def _add_confirmed_member(db, *, pid: str, owner_id: str, member_id: str, member_type: str):
    ckey = build_canonical_member_key(member_id, member_type)
    member = StructuralMember(
        project_id=pid,
        owner_id=owner_id,
        member_code=member_id,
        member_type=member_type,
        canonical_key=ckey,
        approval_status="classification_confirmed",
        dimensions_json={
            "_classification": {
                "classification_status": "confirmed",
                "classification_source": "engineer_confirmed",
                "supporting_sources": ["test"],
                "confidence": 1.0,
            }
        },
    )
    db.add(member)
    await db.flush()
    return member


def _make_record(
    *,
    pid: str,
    owner_id: str,
    doc_id: Optional[str],
    member_id: str,
    member_type: str,
    field_name: str,
    value: str,
    unit: Optional[str],
    status: str = "unverified",
    inferred: bool = False,
    source_reference: Optional[str] = None,
    method: str = "deterministic_table_extraction",
) -> ExtractedRecord:
    return ExtractedRecord(
        project_id=pid,
        owner_id=owner_id,
        document_id=doc_id,
        member_id=member_id,
        member_type=member_type,
        field_name=field_name,
        field_value=value,
        unit=unit,
        source_reference=source_reference or f"{doc_id or 'source'}#page=1",
        original_text=f"{member_id} {field_name}={value}{unit or ''}",
        extraction_method=method,
        confidence=0.95,
        verification_status=status,
        is_inferred=inferred,
    )


async def _seed_records(
    db,
    *,
    pid: str,
    owner_id: str,
    doc_id: str,
    member_id: str,
    member_type: str,
    fields: list[tuple[str, str, Optional[str]]],
    status: str = "unverified",
    overrides: Optional[dict[str, dict[str, Any]]] = None,
) -> list[ExtractedRecord]:
    overrides = overrides or {}
    created: list[ExtractedRecord] = []
    for fname, value, unit in fields:
        opts = overrides.get(fname, {})
        rec = _make_record(
            pid=pid,
            owner_id=owner_id,
            doc_id=doc_id,
            member_id=member_id,
            member_type=member_type,
            field_name=fname,
            value=opts.get("value", value),
            unit=opts.get("unit", unit),
            status=opts.get("status", status),
            inferred=opts.get("inferred", False),
            source_reference=opts.get("source_reference"),
        )
        db.add(rec)
        created.append(rec)
    await db.flush()
    return created


async def _get_props(test_client, headers, pid: str, query: str = "") -> list[dict[str, Any]]:
    res = await test_client.get(
        f"/api/v1/projects/{pid}/properties?page_size=100{query}", headers=headers
    )
    assert res.status_code == 200, res.text
    return res.json()["items"]


async def _review_property(test_client, headers, pid: str, payload: dict[str, Any]):
    return await test_client.post(
        f"/api/v1/projects/{pid}/properties/review", headers=headers, json=payload
    )


@pytest.mark.asyncio
async def test_verify_rejects_fabricated_values_foreign_evidence_and_accepts_matching_selection(test_client):
    headers, pid, uid = await _create_project(test_client, "f1@struct.io", "F1-INTEGRITY")
    async with get_session_factory()() as db:
        doc = await _create_document(db, pid=pid, owner_id=uid, filename="Column.pdf")
        await _add_confirmed_member(db, pid=pid, owner_id=uid, member_id="C1", member_type="column")
        records = await _seed_records(
            db,
            pid=pid,
            owner_id=uid,
            doc_id=doc.id,
            member_id="C1",
            member_type="column",
            fields=COLUMN_FIELDS,
        )
        record_ids = {r.field_name: r.id for r in records}
        await db.commit()

    props = {p["canonical_field"]: p for p in await _get_props(test_client, headers, pid, "&member_id=C1")}
    width_key = props["width"]["property_key"]
    assert props["width"]["consolidated_value"] == "300"
    assert props["width"]["review_status"] == "unverified"

    # Arbitrary client-supplied value cannot be verified.
    fabricated = await _review_property(
        test_client,
        headers,
        pid,
        {
            "property_key": width_key,
            "action": "verify",
            "selected_value": "999",
            "selected_unit": "mm",
        },
    )
    assert fabricated.status_code == 422

    # Evidence belonging to another canonical property is rejected.
    foreign = await _review_property(
        test_client,
        headers,
        pid,
        {
            "property_key": width_key,
            "action": "verify",
            "selected_evidence_ids": [record_ids["depth"]],
            "selected_value": "450",
            "selected_unit": "mm",
        },
    )
    assert foreign.status_code == 422

    # Mismatched selected value against explicit evidence is rejected.
    mismatch = await _review_property(
        test_client,
        headers,
        pid,
        {
            "property_key": width_key,
            "action": "verify",
            "selected_evidence_ids": [record_ids["width"]],
            "selected_value": "301",
            "selected_unit": "mm",
        },
    )
    assert mismatch.status_code == 422

    # Nothing was mutated by invalid verification attempts.
    still_unverified = {p["canonical_field"]: p for p in await _get_props(test_client, headers, pid, "&member_id=C1")}
    assert still_unverified["width"]["review_status"] == "unverified"
    assert still_unverified["width"]["consolidated_value"] == "300"
    assert all(ev["verification_status"] == "unverified" for ev in still_unverified["width"]["evidence_records"])

    # Valid selected evidence with a unit-normalized matching value verifies only the selected property.
    non_dimensional = await _review_property(
        test_client,
        headers,
        pid,
        {
            "property_key": props["clear_cover"]["property_key"],
            "action": "verify",
            "selected_evidence_ids": [record_ids["clear_cover"]],
            "selected_value": "0.04",
            "selected_unit": "m",
        },
    )
    assert non_dimensional.status_code == 200, non_dimensional.text
    cc_data = non_dimensional.json()
    assert cc_data["review_status"] == "verified"
    assert cc_data["consolidated_value"] == "40"
    assert cc_data["consolidated_unit"] == "mm"

    approved = await _review_property(
        test_client,
        headers,
        pid,
        {
            "property_key": width_key,
            "action": "verify",
            "selected_evidence_ids": [record_ids["width"]],
            "selected_value": "300",
            "selected_unit": "mm",
        },
    )
    assert approved.status_code == 200, approved.text
    data = approved.json()
    assert data["review_status"] == "verified"
    assert data["consolidated_value"] == "300"
    assert data["consolidated_unit"] == "mm"
    assert any(
        ev["record_id"] == record_ids["width"] and ev["verification_status"] == "verified"
        for ev in data["evidence_records"]
    )

    refreshed = {p["canonical_field"]: p for p in await _get_props(test_client, headers, pid, "&member_id=C1")}
    assert refreshed["width"]["review_status"] == "verified"
    assert refreshed["depth"]["review_status"] == "unverified"


@pytest.mark.asyncio
async def test_inferred_evidence_cannot_bypass_consolidation_validation_or_cad_gate(test_client):
    headers, pid, uid = await _create_project(test_client, "f2@struct.io", "F2-INFERRED")
    async with get_session_factory()() as db:
        doc = await _create_document(db, pid=pid, owner_id=uid, filename="Column.pdf")
        await _add_confirmed_member(db, pid=pid, owner_id=uid, member_id="C1", member_type="column")
        records = await _seed_records(
            db,
            pid=pid,
            owner_id=uid,
            doc_id=doc.id,
            member_id="C1",
            member_type="column",
            fields=COLUMN_FIELDS,
            status="verified",
            overrides={"width": {"inferred": True}},
        )
        width_id = next(r.id for r in records if r.field_name == "width")
        await db.commit()

    props = {p["canonical_field"]: p for p in await _get_props(test_client, headers, pid, "&member_id=C1")}
    assert props["width"]["review_status"] == "unverified"
    assert props["depth"]["review_status"] == "verified"

    val = (
        await test_client.post(
            f"/api/v1/projects/{pid}/validate",
            headers=headers,
            json={"task_type": "column_reinforcement_detail"},
        )
    ).json()
    c1_val = next(m for m in val["compatible_members"] if m["member_id"] == "C1")
    assert c1_val["field_evidence_summary"]["width"]["status"] == "unverified"
    assert c1_val["field_statuses"]["width"] == "unverified"
    assert val["overall_status"] == "Needs Review"

    elig = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/C1/eligibility?drawing_type=column_reinforcement_detail",
            headers=headers,
        )
    ).json()
    assert elig["eligible"] is False
    assert elig["status"] == "NEEDS_REVIEW"
    assert elig["eligibility_code"] == "UNVERIFIED_DATA"
    assert [u["field_name"] for u in elig["unverified_fields"]] == ["width"]

    # Explicit verification cannot select inferred evidence or silently verify it implicitly.
    implicit_inferred = await _review_property(
        test_client,
        headers,
        pid,
        {"property_key": props["width"]["property_key"], "action": "verify"},
    )
    assert implicit_inferred.status_code == 422
    explicit_inferred = await _review_property(
        test_client,
        headers,
        pid,
        {
            "property_key": props["width"]["property_key"],
            "action": "verify",
            "selected_evidence_ids": [width_id],
        },
    )
    assert explicit_inferred.status_code == 422

    # A real non-inferred observation can be explicitly verified; all three paths then agree.
    async with get_session_factory()() as db:
        doc2 = await _create_document(db, pid=pid, owner_id=uid, filename="Column_Supplement.pdf")
        real_width = _make_record(
            pid=pid,
            owner_id=uid,
            doc_id=doc2.id,
            member_id="C1",
            member_type="column",
            field_name="width",
            value="300",
            unit="mm",
            status="unverified",
            inferred=False,
        )
        db.add(real_width)
        await db.commit()
        real_width_id = real_width.id

    verified = await _review_property(
        test_client,
        headers,
        pid,
        {
            "property_key": props["width"]["property_key"],
            "action": "verify",
            "selected_evidence_ids": [real_width_id],
            "selected_value": "300",
            "selected_unit": "mm",
        },
    )
    assert verified.status_code == 200, verified.text
    assert verified.json()["review_status"] == "verified"

    props_after = {p["canonical_field"]: p for p in await _get_props(test_client, headers, pid, "&member_id=C1")}
    assert props_after["width"]["review_status"] == "verified"
    elig_after = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/C1/eligibility?drawing_type=column_reinforcement_detail",
            headers=headers,
        )
    ).json()
    assert elig_after["eligible"] is True
    assert elig_after["status"] == "CAD_READY"
    assert elig_after["eligibility_code"] == "CAD_READY"


@pytest.mark.asyncio
async def test_correction_reset_clears_stale_metadata_and_never_resurrects_rejected_history(test_client):
    headers, pid, uid = await _create_project(test_client, "f3@struct.io", "F3-HISTORY")
    async with get_session_factory()() as db:
        doc1 = await _create_document(db, pid=pid, owner_id=uid, filename="Sheet1.pdf")
        doc2 = await _create_document(db, pid=pid, owner_id=uid, filename="Sheet2.xlsx")
        await _add_confirmed_member(db, pid=pid, owner_id=uid, member_id="C1", member_type="column")
        for fname, value, unit in COLUMN_FIELDS:
            if fname == "depth":
                continue
            db.add(
                _make_record(
                    pid=pid,
                    owner_id=uid,
                    doc_id=doc1.id,
                    member_id="C1",
                    member_type="column",
                    field_name=fname,
                    value=value,
                    unit=unit,
                )
            )
        conflict_a = _make_record(
            pid=pid,
            owner_id=uid,
            doc_id=doc1.id,
            member_id="C1",
            member_type="column",
            field_name="depth",
            value="450",
            unit="mm",
            source_reference="Sheet1.pdf#page=1",
        )
        conflict_b = _make_record(
            pid=pid,
            owner_id=uid,
            doc_id=doc2.id,
            member_id="C1",
            member_type="column",
            field_name="depth",
            value="500",
            unit="mm",
            source_reference="Sheet2.xlsx!Columns:row=2",
        )
        db.add_all([conflict_a, conflict_b])
        await db.flush()
        original_ids = [conflict_a.id, conflict_b.id]
        await db.commit()

    props = {p["canonical_field"]: p for p in await _get_props(test_client, headers, pid, "&member_id=C1")}
    depth_key = props["depth"]["property_key"]
    assert props["depth"]["review_status"] == "conflict"

    corrected = await _review_property(
        test_client,
        headers,
        pid,
        {
            "property_key": depth_key,
            "action": "correct_value",
            "corrected_value": "450",
            "corrected_unit": "mm",
            "reason": "Confirmed via RFI-12",
            "provenance": "RFI-12 Rev B",
        },
    )
    assert corrected.status_code == 200, corrected.text
    corrected_data = corrected.json()
    assert corrected_data["review_status"] == "verified"
    assert corrected_data["corrected_value"] == "450"
    assert corrected_data["correction_reason"] == "Confirmed via RFI-12"
    assert corrected_data["correction_provenance"] == "RFI-12 Rev B"
    assert all(
        ev["verification_status"] == "rejected"
        for ev in corrected_data["evidence_records"]
        if ev["record_id"] in original_ids
    )
    assert any(
        ev["extraction_method"] == "user_provided"
        and ev["verification_status"] == "verified"
        and ev["extracted_value"] == "450"
        for ev in corrected_data["evidence_records"]
    )

    async with get_session_factory()() as db:
        originals_after_correction = {
            r.id: (r.verification_status, r.review_reason, r.reviewed_at)
            for r in (await db.scalars(select(ExtractedRecord).where(ExtractedRecord.id.in_(original_ids)))).all()
        }

    reset = await _review_property(
        test_client,
        headers,
        pid,
        {"property_key": depth_key, "action": "reset_unverified", "reason": "Reset for re-review"},
    )
    assert reset.status_code == 200, reset.text
    reset_data = reset.json()
    assert reset_data["review_status"] == "unverified"
    assert reset_data["corrected_value"] is None
    assert reset_data["corrected_unit"] is None
    assert reset_data["correction_reason"] is None
    assert reset_data["correction_provenance"] is None
    assert all(
        ev["verification_status"] == "rejected"
        for ev in reset_data["evidence_records"]
        if ev["record_id"] in original_ids
    )
    assert reset_data["has_conflict"] is False

    async with get_session_factory()() as db:
        review_row = await db.scalar(
            select(EngineeringPropertyReview).where(
                EngineeringPropertyReview.project_id == pid,
                EngineeringPropertyReview.canonical_field == "depth",
            )
        )
        assert review_row is not None
        assert review_row.corrected_value is None
        assert review_row.corrected_unit is None
        assert review_row.correction_reason is None
        assert review_row.correction_provenance is None
        assert review_row.consolidated_value is None
        assert review_row.consolidated_unit is None

    for action in ("flag_conflict", "needs_clarification", "reject"):
        res = await _review_property(
            test_client,
            headers,
            pid,
            {"property_key": depth_key, "action": action, "reason": f"Transition {action}"},
        )
        assert res.status_code == 200, res.text
        data = res.json()
        for ev in data["evidence_records"]:
            if ev["record_id"] in original_ids:
                assert ev["verification_status"] == "rejected"

        async with get_session_factory()() as db:
            current = {
                r.id: (r.verification_status, r.review_reason, r.reviewed_at)
                for r in (await db.scalars(select(ExtractedRecord).where(ExtractedRecord.id.in_(original_ids)))).all()
            }
        assert current == originals_after_correction

    # Historical rejected evidence cannot be explicitly re-verified.
    resurrect = await _review_property(
        test_client,
        headers,
        pid,
        {
            "property_key": depth_key,
            "action": "verify",
            "selected_evidence_ids": [original_ids[0]],
        },
    )
    assert resurrect.status_code == 422


@pytest.mark.asyncio
async def test_conflict_and_clarification_transitions_preserve_rejected_history(test_client):
    headers, pid, uid = await _create_project(test_client, "f3b@struct.io", "F3B-TRANSITIONS")
    async with get_session_factory()() as db:
        doc1 = await _create_document(db, pid=pid, owner_id=uid, filename="SheetA.pdf")
        doc2 = await _create_document(db, pid=pid, owner_id=uid, filename="SheetB.xlsx")
        await _add_confirmed_member(db, pid=pid, owner_id=uid, member_id="C1", member_type="column")
        for fname, value, unit in COLUMN_FIELDS:
            if fname == "depth":
                continue
            db.add(
                _make_record(
                    pid=pid,
                    owner_id=uid,
                    doc_id=doc1.id,
                    member_id="C1",
                    member_type="column",
                    field_name=fname,
                    value=value,
                    unit=unit,
                )
            )
        rec_a = _make_record(
            pid=pid,
            owner_id=uid,
            doc_id=doc1.id,
            member_id="C1",
            member_type="column",
            field_name="depth",
            value="450",
            unit="mm",
            source_reference="SheetA.pdf#page=1",
        )
        rec_b = _make_record(
            pid=pid,
            owner_id=uid,
            doc_id=doc2.id,
            member_id="C1",
            member_type="column",
            field_name="depth",
            value="500",
            unit="mm",
            source_reference="SheetB.xlsx!Columns:row=2",
        )
        db.add_all([rec_a, rec_b])
        await db.flush()
        original_ids = [rec_a.id, rec_b.id]
        await db.commit()

    props = {p["canonical_field"]: p for p in await _get_props(test_client, headers, pid, "&member_id=C1")}
    depth_key = props["depth"]["property_key"]
    corrected = await _review_property(
        test_client,
        headers,
        pid,
        {
            "property_key": depth_key,
            "action": "correct_value",
            "corrected_value": "450",
            "corrected_unit": "mm",
            "reason": "RFI-22",
            "provenance": "RFI-22 attachment",
        },
    )
    assert corrected.status_code == 200, corrected.text

    async with get_session_factory()() as db:
        snapshot = {
            r.id: (r.verification_status, r.review_reason, r.reviewed_at)
            for r in (await db.scalars(select(ExtractedRecord).where(ExtractedRecord.id.in_(original_ids)))).all()
        }

    for action in ("flag_conflict", "needs_clarification"):
        res = await _review_property(
            test_client,
            headers,
            pid,
            {"property_key": depth_key, "action": action, "reason": f"Engineer {action}"},
        )
        assert res.status_code == 200, res.text
        assert res.json()["review_status"] == ("conflict" if action == "flag_conflict" else "needs_clarification")
        assert all(
            ev["verification_status"] == "rejected"
            for ev in res.json()["evidence_records"]
            if ev["record_id"] in original_ids
        )
        async with get_session_factory()() as db:
            current = {
                r.id: (r.verification_status, r.review_reason, r.reviewed_at)
                for r in (await db.scalars(select(ExtractedRecord).where(ExtractedRecord.id.in_(original_ids)))).all()
            }
        assert current == snapshot


@pytest.mark.asyncio
async def test_same_id_different_canonical_members_isolate_reviews_and_legacy_rows(test_client):
    headers, pid, uid = await _create_project(test_client, "f4@struct.io", "F4-ISOLATION")
    other_headers, other_pid, other_uid = await _create_project(test_client, "f4other@struct.io", "F4-OTHER")

    async with get_session_factory()() as db:
        col_doc = await _create_document(db, pid=pid, owner_id=uid, filename="Column_Schedule.pdf")
        foot_doc = await _create_document(db, pid=pid, owner_id=uid, filename="Footing_Schedule.pdf")
        await _add_confirmed_member(db, pid=pid, owner_id=uid, member_id="A1", member_type="column")
        await _add_confirmed_member(db, pid=pid, owner_id=uid, member_id="A1", member_type="isolated_footing")
        await _seed_records(
            db,
            pid=pid,
            owner_id=uid,
            doc_id=col_doc.id,
            member_id="A1",
            member_type="column",
            fields=COLUMN_FIELDS,
            status="verified",
        )
        await _seed_records(
            db,
            pid=pid,
            owner_id=uid,
            doc_id=foot_doc.id,
            member_id="A1",
            member_type="isolated_footing",
            fields=FOOTING_FIELDS,
            status="verified",
        )

        # Another project/owner has the same canonical identity and a flagged conflict; must not leak.
        other_doc = await _create_document(db, pid=other_pid, owner_id=other_uid, filename="Other_Column.pdf")
        await _add_confirmed_member(
            db, pid=other_pid, owner_id=other_uid, member_id="A1", member_type="column"
        )
        await _seed_records(
            db,
            pid=other_pid,
            owner_id=other_uid,
            doc_id=other_doc.id,
            member_id="A1",
            member_type="column",
            fields=COLUMN_FIELDS,
            status="verified",
        )
        db.add(
            EngineeringPropertyReview(
                project_id=other_pid,
                owner_id=other_uid,
                canonical_member_key="column:A1",
                member_id="A1",
                member_type="column",
                canonical_field="width",
                review_status="conflict",
                consolidated_value="300",
                consolidated_unit="mm",
                review_notes="other project conflict",
            )
        )
        await db.commit()

    col_elig = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/A1/eligibility?drawing_type=column_reinforcement_detail",
            headers=headers,
        )
    ).json()
    foot_elig = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/A1/eligibility?drawing_type=footing_reinforcement_detail",
            headers=headers,
        )
    ).json()
    assert col_elig["status"] == "CAD_READY" and col_elig["eligible"] is True
    assert foot_elig["status"] == "CAD_READY" and foot_elig["eligible"] is True

    # Legacy review row with blank canonical key matches explicitly only by stored member_id + member_type.
    async with get_session_factory()() as db:
        db.add(
            EngineeringPropertyReview(
                project_id=pid,
                owner_id=uid,
                canonical_member_key="",
                member_id="A1",
                member_type="column",
                canonical_field="width",
                review_status="conflict",
                consolidated_value="300",
                consolidated_unit="mm",
                review_notes="legacy column conflict",
            )
        )
        await db.commit()

    col_legacy = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/A1/eligibility?drawing_type=column_reinforcement_detail",
            headers=headers,
        )
    ).json()
    foot_after_legacy = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/A1/eligibility?drawing_type=footing_reinforcement_detail",
            headers=headers,
        )
    ).json()
    assert col_legacy["status"] == "CONFLICTING_DATA"
    assert any("legacy column conflict" in c["message"] for c in col_legacy["conflicts"])
    assert foot_after_legacy["status"] == "CAD_READY"
    assert foot_after_legacy["conflicts"] == []
    props_legacy = await _get_props(test_client, headers, pid, "&member_id=A1")
    assert next(
        p for p in props_legacy if p["member_type"] == "column" and p["canonical_field"] == "width"
    )["review_status"] == "conflict"
    assert next(
        p
        for p in props_legacy
        if p["member_type"] == "isolated_footing" and p["canonical_field"] == "width"
    )["review_status"] == "verified"

    # Flagging footing A1.width via the canonical property API must not contaminate column A1.
    props = await _get_props(test_client, headers, pid, "&member_id=A1")
    foot_width = next(
        p
        for p in props
        if p["member_type"] == "isolated_footing" and p["canonical_field"] == "width"
    )
    col_width = next(
        p for p in props if p["member_type"] == "column" and p["canonical_field"] == "width"
    )
    assert foot_width["property_key"] != col_width["property_key"]
    flagged = await _review_property(
        test_client,
        headers,
        pid,
        {
            "property_key": foot_width["property_key"],
            "action": "flag_conflict",
            "reason": "footing width conflict",
        },
    )
    assert flagged.status_code == 200, flagged.text
    assert flagged.json()["member_type"] == "isolated_footing"
    assert flagged.json()["review_status"] == "conflict"

    col_final = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/A1/eligibility?drawing_type=column_reinforcement_detail",
            headers=headers,
        )
    ).json()
    foot_final = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/A1/eligibility?drawing_type=footing_reinforcement_detail",
            headers=headers,
        )
    ).json()
    assert col_final["status"] == "CONFLICTING_DATA"
    assert any("legacy column conflict" in c["message"] for c in col_final["conflicts"])
    assert not any("footing width conflict" in c["message"] for c in col_final["conflicts"])
    assert foot_final["status"] == "CONFLICTING_DATA"
    assert any(
        c["field_name"] == "width" and c["canonical_member_key"] == "isolated_footing:A1"
        for c in foot_final["conflicts"]
    )
    assert not any("legacy column conflict" in c["message"] for c in foot_final["conflicts"])

    # Deterministic validation keeps the same per-identity separation.
    col_val = (
        await test_client.post(
            f"/api/v1/projects/{pid}/validate",
            headers=headers,
            json={"task_type": "column_reinforcement_detail"},
        )
    ).json()
    col_members = [m for m in col_val["compatible_members"] if m["member_type"] == "column"]
    assert len(col_members) == 1
    assert col_members[0]["field_statuses"]["width"] == "conflicting"
    assert not any("footing width conflict" in c["message"] for c in col_members[0]["conflicts"])

    foot_val = (
        await test_client.post(
            f"/api/v1/projects/{pid}/validate",
            headers=headers,
            json={"task_type": "footing_reinforcement_detail"},
        )
    ).json()
    foot_members = [m for m in foot_val["compatible_members"] if m["member_type"] == "isolated_footing"]
    assert len(foot_members) == 1
    assert foot_members[0]["field_statuses"]["width"] == "conflicting"
    assert any(
        c["field_name"] == "width" and c["canonical_member_key"] == "isolated_footing:A1"
        for c in foot_members[0]["conflicts"]
    )
    assert not any("legacy column conflict" in c["message"] for c in foot_members[0]["conflicts"])

    # Other project still sees its own review and is not affected by this project's edits.
    other_props = await _get_props(test_client, other_headers, other_pid, "&member_id=A1")
    assert next(p for p in other_props if p["canonical_field"] == "width")["review_status"] == "conflict"
