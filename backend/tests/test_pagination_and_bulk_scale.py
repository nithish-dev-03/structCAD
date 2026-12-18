import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import get_session_factory
from app.models.engineering import ExtractedRecord
from app.models.user import AuditLog, User
from app.models.workflow import GeneratedSchedule
from app.services.document_service import DocumentService
from tests.test_auth_and_isolation import register_and_login


async def _seed_extractions(
    *,
    project_id: str,
    owner_email: str,
    count: int,
    prefix: str = "M",
    verification_status: str = "unverified",
    is_inferred: bool = False,
) -> list[str]:
    session_factory = get_session_factory()
    async with session_factory() as db:
        owner = await db.scalar(select(User).where(User.email == owner_email))
        assert owner is not None
        rows = [
            ExtractedRecord(
                project_id=project_id,
                owner_id=owner.id,
                document_id=None,
                member_id=f"{prefix}-{i % 200}",
                member_type="isolated_footing",
                field_name="width" if i % 2 == 0 else "length",
                field_value=str(1500 + (i % 50)),
                unit="mm",
                source_reference=f"schedule_{i // 100}.xlsx!row={i}",
                original_text=f"row={i}",
                extraction_method="deterministic_parser",
                confidence=1.0,
                verification_status=verification_status,
                is_inferred=is_inferred,
            )
            for i in range(count)
        ]
        db.add_all(rows)
        await db.flush()
        ids = [r.id for r in rows]
        await db.commit()
        return ids


@pytest.mark.asyncio
async def test_bulk_update_small_medium_large_and_17682_records(test_client):
    """Covers bulk updates of 1, 100, >5000, and 17,682 records + single summary audit log."""
    _, tokens = await register_and_login(test_client, "scale@struct.io", "Scale PE")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    pid = (
        await test_client.post(
            "/api/v1/projects",
            headers=headers,
            json={"name": "Scale Project", "code": "SCALE-1"},
        )
    ).json()["id"]

    ids = await _seed_extractions(project_id=pid, owner_email="scale@struct.io", count=17682)
    assert len(ids) == 17682

    # 1. Single record update
    r1 = await test_client.patch(
        f"/api/v1/projects/{pid}/extractions/bulk",
        headers=headers,
        json={"record_ids": ids[:1], "verification_status": "verified"},
    )
    assert r1.status_code == 200, r1.text
    assert r1.json() == {
        "requested_count": 1,
        "unique_requested_count": 1,
        "updated_count": 1,
        "not_found_count": 0,
        "verification_status": "verified",
        "selection_scope": "selected_ids",
        "success": True,
    }

    # 2. 100 records
    r100 = await test_client.patch(
        f"/api/v1/projects/{pid}/extractions/bulk",
        headers=headers,
        json={"record_ids": ids[1:101], "verification_status": "verified"},
    )
    assert r100.status_code == 200
    assert r100.json()["updated_count"] == 100

    # 3. > 5,000 records (5,500)
    r5500 = await test_client.patch(
        f"/api/v1/projects/{pid}/extractions/bulk",
        headers=headers,
        json={"record_ids": ids[101:5601], "verification_status": "verified"},
    )
    assert r5500.status_code == 200
    assert r5500.json()["updated_count"] == 5500

    # 4. Full 17,682 records in selected_ids mode
    r_full = await test_client.patch(
        f"/api/v1/projects/{pid}/extractions/bulk",
        headers=headers,
        json={"record_ids": ids, "verification_status": "verified"},
    )
    assert r_full.status_code == 200, r_full.text
    body = r_full.json()
    assert body["requested_count"] == 17682
    assert body["unique_requested_count"] == 17682
    assert body["updated_count"] == 17682
    assert body["not_found_count"] == 0
    assert body["success"] is True

    # 5. Filter-based all_matching bulk update across 17,682 records
    r_filter = await test_client.patch(
        f"/api/v1/projects/{pid}/extractions/bulk",
        headers=headers,
        json={
            "selection_scope": "all_matching",
            "filters": {"field_name": "width"},
            "verification_status": "conflicting",
        },
    )
    assert r_filter.status_code == 200, r_filter.text
    assert r_filter.json()["updated_count"] == 8841
    assert r_filter.json()["selection_scope"] == "all_matching"
    assert r_filter.json()["success"] is True

    # Audit log: exactly 5 summary entries (1 per bulk call), NOT 1 per chunk and NO giant ID lists
    session_factory = get_session_factory()
    async with session_factory() as db:
        audits = (
            await db.scalars(
                select(AuditLog).where(
                    AuditLog.project_id == pid,
                    AuditLog.action == "EXTRACTION_BULK_REVIEWED",
                )
            )
        ).all()
        assert len(audits) == 5
        assert all(len(a.details or "") < 300 for a in audits)


@pytest.mark.asyncio
async def test_bulk_duplicates_invalid_cross_project_cross_user_limit_and_rollback(
    test_client, monkeypatch
):
    """Covers duplicates, invalid IDs, cross-project/user isolation, max limit, and chunk failure rollback."""
    _, t1 = await register_and_login(test_client, "bulk_owner@struct.io", "Owner PE")
    h1 = {"Authorization": f"Bearer {t1['access_token']}"}
    _, t2 = await register_and_login(test_client, "bulk_other@struct.io", "Other PE")
    h2 = {"Authorization": f"Bearer {t2['access_token']}"}

    p1 = (
        await test_client.post("/api/v1/projects", headers=h1, json={"name": "P1", "code": "P1"})
    ).json()["id"]
    p2 = (
        await test_client.post("/api/v1/projects", headers=h1, json={"name": "P2", "code": "P2"})
    ).json()["id"]
    other_p = (
        await test_client.post("/api/v1/projects", headers=h2, json={"name": "Other", "code": "OP"})
    ).json()["id"]

    p1_ids = await _seed_extractions(project_id=p1, owner_email="bulk_owner@struct.io", count=10)
    p2_ids = await _seed_extractions(project_id=p2, owner_email="bulk_owner@struct.io", count=3)
    other_ids = await _seed_extractions(project_id=other_p, owner_email="bulk_other@struct.io", count=3)

    # Duplicates + invalid ID + another project ID + another user ID -> only p1_ids[:2] updated
    mixed = [p1_ids[0], p1_ids[0], p1_ids[1], "nonexistent-id", p2_ids[0], other_ids[0]]
    res = await test_client.patch(
        f"/api/v1/projects/{p1}/extractions/bulk",
        headers=h1,
        json={"record_ids": mixed, "verification_status": "verified"},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["requested_count"] == 6
    assert data["unique_requested_count"] == 5
    assert data["updated_count"] == 2
    assert data["not_found_count"] == 3
    assert data["success"] is False

    # Foreign project and foreign user records MUST remain unverified
    p2_items = (
        await test_client.get(f"/api/v1/projects/{p2}/extractions", headers=h1)
    ).json()["items"]
    assert all(r["verification_status"] == "unverified" for r in p2_items)
    other_items = (
        await test_client.get(f"/api/v1/projects/{other_p}/extractions", headers=h2)
    ).json()["items"]
    assert all(r["verification_status"] == "unverified" for r in other_items)

    # Exceeding configured maximum limit returns explicit 422
    monkeypatch.setattr(get_settings(), "BULK_EXTRACTION_MAX_RECORDS", 5)
    over_limit = await test_client.patch(
        f"/api/v1/projects/{p1}/extractions/bulk",
        headers=h1,
        json={"record_ids": p1_ids[:6], "verification_status": "verified"},
    )
    assert over_limit.status_code == 422
    assert "exceeding the maximum bulk operation limit" in over_limit.json()["detail"].lower()
    monkeypatch.setattr(get_settings(), "BULK_EXTRACTION_MAX_RECORDS", 50000)

    # Simulated chunk failure must roll back earlier chunks in the same transaction
    monkeypatch.setattr(get_settings(), "BULK_EXTRACTION_CHUNK_SIZE", 2)
    session_factory = get_session_factory()
    async with session_factory() as db:
        owner = await db.scalar(select(User).where(User.email == "bulk_owner@struct.io"))
        assert owner is not None
        real_execute = AsyncSession.execute
        calls = 0

        async def _fail_second_chunk(self, statement, *args, **kwargs):
            nonlocal calls
            if str(statement).lstrip().upper().startswith("UPDATE"):
                calls += 1
                if calls == 2:
                    raise RuntimeError("Simulated mid-batch DB write failure")
            return await real_execute(self, statement, *args, **kwargs)

        monkeypatch.setattr(AsyncSession, "execute", _fail_second_chunk)
        from app.schemas.engineering import BulkExtractionStatusUpdate

        with pytest.raises(RuntimeError, match="Simulated mid-batch DB write failure"):
            await DocumentService.bulk_update_extractions(
                db,
                project_id=p1,
                owner_id=owner.id,
                payload=BulkExtractionStatusUpdate(
                    record_ids=p1_ids[2:6],
                    verification_status="rejected",
                ),
            )

    monkeypatch.undo()
    # Confirm chunk #1 (p1_ids[2:4]) was rolled back and stayed 'unverified'
    async with session_factory() as db:
        reloaded = (
            await db.scalars(select(ExtractedRecord).where(ExtractedRecord.id.in_(p1_ids[2:6])))
        ).all()
        assert all(r.verification_status == "unverified" for r in reloaded)


@pytest.mark.asyncio
async def test_extraction_document_and_bbs_server_side_pagination(test_client):
    """Covers first/last page, empty state, combined search+filters, validation 422, documents & BBS pagination."""
    _, t1 = await register_and_login(test_client, "page_owner@struct.io", "Page PE")
    h1 = {"Authorization": f"Bearer {t1['access_token']}"}
    _, t2 = await register_and_login(test_client, "page_other@struct.io", "Other PE")
    h2 = {"Authorization": f"Bearer {t2['access_token']}"}

    pid = (
        await test_client.post("/api/v1/projects", headers=h1, json={"name": "PageProj", "code": "PG-1"})
    ).json()["id"]

    # Empty state check
    empty = (await test_client.get(f"/api/v1/projects/{pid}/extractions", headers=h1)).json()
    assert empty["items"] == []
    assert empty["pagination"] == {
        "page": 1,
        "page_size": 25,
        "total_items": 0,
        "total_pages": 0,
        "has_next": False,
        "has_previous": False,
    }

    # Invalid page & page_size rejected cleanly (max supported page_size is 500)
    assert (await test_client.get(f"/api/v1/projects/{pid}/extractions?page=0", headers=h1)).status_code == 422
    assert (await test_client.get(f"/api/v1/projects/{pid}/extractions?page_size=500", headers=h1)).status_code == 200
    assert (await test_client.get(f"/api/v1/projects/{pid}/extractions?page_size=501", headers=h1)).status_code == 422
    assert (await test_client.get(f"/api/v1/projects/{pid}/documents?page_size=500", headers=h1)).status_code == 200
    assert (await test_client.get(f"/api/v1/projects/{pid}/documents?page_size=501", headers=h1)).status_code == 422
    assert (await test_client.get(f"/api/v1/projects/{pid}/documents?page_size=0", headers=h1)).status_code == 422
    assert (await test_client.get(f"/api/v1/projects/{pid}/bbs?page_size=500", headers=h1)).status_code == 200
    assert (await test_client.get(f"/api/v1/projects/{pid}/bbs?page_size=501", headers=h1)).status_code == 422

    # Isolation blocked for other user
    assert (await test_client.get(f"/api/v1/projects/{pid}/extractions", headers=h2)).status_code == 404
    assert (await test_client.get(f"/api/v1/projects/{pid}/documents", headers=h2)).status_code == 404
    assert (await test_client.get(f"/api/v1/projects/{pid}/bbs", headers=h2)).status_code == 404

    # Seed 55 extraction records (mixed verified/unverified, inferred/facts, member_id)
    await _seed_extractions(project_id=pid, owner_email="page_owner@struct.io", count=40, prefix="F")
    await _seed_extractions(
        project_id=pid,
        owner_email="page_owner@struct.io",
        count=15,
        prefix="C",
        verification_status="verified",
        is_inferred=True,
    )

    # Page 1 and Last Page (page=3 with page_size=25 -> 5 items)
    p1 = (await test_client.get(f"/api/v1/projects/{pid}/extractions?page=1&page_size=25", headers=h1)).json()
    assert len(p1["items"]) == 25
    assert p1["pagination"] == {
        "page": 1,
        "page_size": 25,
        "total_items": 55,
        "total_pages": 3,
        "has_next": True,
        "has_previous": False,
    }
    p3 = (await test_client.get(f"/api/v1/projects/{pid}/extractions?page=3&page_size=25", headers=h1)).json()
    assert len(p3["items"]) == 5
    assert p3["pagination"]["has_next"] is False
    assert p3["pagination"]["has_previous"] is True
    assert p3["summary"]["direct_facts_count"] == 40
    assert p3["summary"]["inferred_or_unverified_count"] == 55
    assert p3["summary"]["verified_count"] == 15
    assert p3["summary"]["unverified_count"] == 40

    # page_size=500 returns all 55 seeded records in a single page
    p500 = (await test_client.get(f"/api/v1/projects/{pid}/extractions?page=1&page_size=500", headers=h1)).json()
    assert len(p500["items"]) == 55
    assert p500["pagination"]["page_size"] == 500
    assert p500["pagination"]["total_pages"] == 1

    # Combined search + filters
    filt = (
        await test_client.get(
            f"/api/v1/projects/{pid}/extractions?search=C-1&verification_status=verified&is_inferred=true&field_name=width",
            headers=h1,
        )
    ).json()
    assert filt["pagination"]["total_items"] >= 1
    assert all(
        r["verification_status"] == "verified"
        and r["is_inferred"] is True
        and r["field_name"] == "width"
        and "C-1" in (r["member_id"] or "")
        for r in filt["items"]
    )

    # Documents pagination & filters
    up = await test_client.post(
        f"/api/v1/projects/{pid}/documents",
        headers=h1,
        files=[
            ("files", ("footing_calc.csv", b"member_id,width\nF1,1800\n", "text/csv")),
            ("files", ("beam_notes.csv", b"member_id,width\nB1,300\n", "text/csv")),
            ("files", ("arch_scan.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 30, "image/png")),
        ],
    )
    assert up.status_code == 201
    doc_p1 = (
        await test_client.get(f"/api/v1/projects/{pid}/documents?page=1&page_size=2", headers=h1)
    ).json()
    assert len(doc_p1["items"]) == 2
    assert doc_p1["pagination"]["total_items"] == 3
    assert doc_p1["pagination"]["total_pages"] == 2
    assert doc_p1["summary"]["parsed_count"] == 2
    assert doc_p1["summary"]["attention_count"] == 1

    doc_att = (
        await test_client.get(
            f"/api/v1/projects/{pid}/documents?search=arch&processing_status=attention",
            headers=h1,
        )
    ).json()
    assert doc_att["pagination"]["total_items"] == 1
    assert doc_att["items"][0]["filename"] == "arch_scan.png"

    # BBS pagination
    session_factory = get_session_factory()
    async with session_factory() as db:
        owner = await db.scalar(select(User).where(User.email == "page_owner@struct.io"))
        assert owner is not None
        for idx in range(30):
            db.add(
                GeneratedSchedule(
                    project_id=pid,
                    owner_id=owner.id,
                    member_id=f"F1-A{(idx % 4) + 1}",
                    bar_mark=f"BM-{idx:03d}",
                    bar_diameter_mm=12.0,
                    quantity=10,
                    cut_length_mm=2000.0,
                    shape_code="21",
                    bending_dimensions={"A": 1700.0},
                    total_length_m=20.0,
                    total_weight_kg=17.76,
                    approval_status="pending_review",
                )
            )
        await db.commit()

    bbs_p1 = (
        await test_client.get(f"/api/v1/projects/{pid}/bbs?page=1&page_size=10", headers=h1)
    ).json()
    assert len(bbs_p1["items"]) == 10
    assert bbs_p1["pagination"]["total_items"] == 30
    assert bbs_p1["pagination"]["total_pages"] == 3
    assert bbs_p1["summary"]["total_length_m"] == 600.0
