import io

import openpyxl
import pymupdf
import pytest
from sqlalchemy import select

from app.db.session import get_session_factory
from app.extraction.service import DeterministicTextFallbackExtractor
from app.models.engineering import MissingInformation
from tests.test_auth_and_isolation import register_and_login


def _make_bridge_member_schedule_xlsx() -> bytes:
    """Synthetic BR-SYN-02 member schedule — test-only fixture, not for construction."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Member_Schedule"
    ws.append(
        [
            "member_id",
            "category",
            "axis_or_span",
            "width_mm",
            "depth_or_dia_mm",
            "concrete_grade",
            "cover_mm",
            "ga_ref_status",
        ]
    )
    rows = [
        ["A1", "abutment", "Axis-0", 1200, 1800, "M35", 50, "OK"],
        ["PC-A1", "pile_cap", "Axis-0", 2400, 1200, "M35", 75, "OK"],
        ["BP-A1-1", "bored_pile_placeholder", "Axis-0", 1000, None, "M35", 75, "MISSING_TOE_ELEV"],
        ["G1-S1", "girder", "Span-1", 450, 1050, "M40", 40, "OK"],
        ["G2-S1", "girder", "Span-1", 450, 900, "M40", 40, "CONFLICT_CONF-02"],
        ["CB-S1", "cross_beam", "Span-1", 400, 850, "M40", 40, "OK"],
        ["DS-01", "deck_slab", "Span-1-2", 10500, 225, "M40", 40, "CONFLICT_CONF-01"],
        ["P1-C1", "pier_column", "Axis-1", 900, 900, "M30", 50, "CONFLICT_CONF-03"],
        ["PC-P1", "pile_cap", "Axis-1", 2800, 1400, "M35", 75, "OK"],
        ["BP-P1-2", "bored_pile_placeholder", "Axis-1", 1000, None, "M35", 75, "CONFLICT_CONF-04"],
        ["A2", "abutment", "Axis-2", 1200, 1800, "M35", 50, "OK"],
    ]
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_bridge_bbs_schedule_xlsx() -> bytes:
    """Synthetic BR-SYN-02 BBS schedule — test-only fixture, not for construction."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "BBS_Schedule"
    ws.append(
        [
            "bar_mark",
            "member_id",
            "bar_dia_mm",
            "qty",
            "cut_length_mm",
            "lap_or_coupler_mm",
            "validation_note",
        ]
    )
    rows = [
        ["B01", "G1-S1", 25, 12, 24600, 1000, "OK"],
        ["B04", "DS-01", 16, 180, 10420, 640, "CHECK: depends on CONF-01 cover"],
        ["B05", "P1-C1", 20, 16, 5400, 800, "OK"],
        ["B06", "PC-P1", 32, 24, 6200, None, "MISSING: coupler length blank (CONF-04)"],
    ]
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_bridge_ga_notes_pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    lines = [
        "SYNTHETIC SOFTWARE-TESTING FIXTURE — NOT FOR CONSTRUCTION OR APPROVED STRUCTURAL DESIGN",
        "General Arrangement Drawing & Member Notes (GA-BR-SYN-02-REV-A)",
        "G1-S1, G2-S1: Width = 450 mm, Depth = 1050 mm, Concrete = M40, Cover = 40 mm",
        "DS-01: Thickness = 225 mm, Width = 10500 mm, Concrete = M40, Clear Cover = 40 mm",
        "A1, A2 (Abutments): Thickness = 1200 mm, Stem Height = 1800 mm, Concrete = M35, Cover = 50 mm",
        "P1-C1 (Pier Columns): Dia = 900 mm, Concrete = M40, Clear Cover = 50 mm",
        "PC-P1 (Pier Pile Cap): 2800 x 1400 mm, Concrete = M35, Cover = 75 mm",
        "BP-P1-2 (Bored-Pile Placeholder): Dia = 1000 mm - TOE ELEVATION MISSING IN REV-A",
    ]
    page.insert_text((50, 50), "\n".join(lines))
    return doc.tobytes()


@pytest.mark.asyncio
async def test_bridge_member_aware_validation_and_exclusions(test_client):
    """Covers required regression cases 1-8 and 11-12 against synthetic BR-SYN-02 bridge data."""
    _, tokens = await register_and_login(test_client, "bridge_pe@struct.io", "Bridge PE")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}

    pid = (
        await test_client.post(
            "/api/v1/projects",
            headers=headers,
            json={"name": "BR-SYN-02 Synthetic Test", "code": "BR-SYN-02"},
        )
    ).json()["id"]

    # Upload bridge member schedule, BBS schedule, and GA PDF
    up = await test_client.post(
        f"/api/v1/projects/{pid}/documents",
        headers=headers,
        files=[
            (
                "files",
                (
                    "03_structural_member_schedule.xlsx",
                    _make_bridge_member_schedule_xlsx(),
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                ),
            ),
            (
                "files",
                (
                    "05_bbs_reference_schedule.xlsx",
                    _make_bridge_bbs_schedule_xlsx(),
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                ),
            ),
            ("files", ("02_ga_drawing_member_notes.pdf", _make_bridge_ga_notes_pdf(), "application/pdf")),
        ],
    )
    assert up.status_code == 201, up.text

    # Case 11: Extracted schedule records retain document provenance, units, & member types
    ext_records = (
        await test_client.get(f"/api/v1/projects/{pid}/extractions?page_size=100", headers=headers)
    ).json()["items"]
    assert len(ext_records) > 20
    g1_width = next(
        r for r in ext_records if r["member_id"] == "G1-S1" and r["field_name"] == "width"
    )
    assert g1_width["field_value"] == "450"
    assert g1_width["unit"] == "mm"
    assert g1_width["member_type"] == "longitudinal_girder"
    assert "03_structural_member_schedule.xlsx!Member_Schedule:row=" in (
        g1_width["source_reference"] or ""
    )
    assert g1_width["verification_status"] == "unverified"

    # Also test deterministic GA fallback extractor preserves bridge GA conflicts
    ga_extracted = await DeterministicTextFallbackExtractor().extract(
        filename="02_ga_drawing_member_notes.pdf",
        content=(
            "G1-S1, G2-S1: Width = 450 mm, Depth = 1050 mm, Concrete = M40, Cover = 40 mm\n"
            "SPAN 1 = 23850 mm\n"
        ),
        task_type="beam_reinforcement_detail",
    )
    assert any(i.member_id == "G2-S1" and i.field_name == "thickness" and i.field_value == "1050" for i in ga_extracted.items)
    assert any(i.member_id == "SPAN-1" and i.field_value == "23850" for i in ga_extracted.items)

    # Cases 1, 2, 3: Footing task MUST NOT generate footing missing fields for girders, columns, deck slabs, pile caps, bored piles, or abutments!
    footing_val = (
        await test_client.post(
            f"/api/v1/projects/{pid}/validate",
            headers=headers,
            json={"task_type": "footing_reinforcement_detail"},
        )
    ).json()

    assert footing_val["compatible_members"] == []
    assert footing_val["missing_items"] == [], (
        f"Unexpected footing missing items generated for incompatible bridge members: {footing_val['missing_items']}"
    )
    excluded_ids = {m["member_id"]: m for m in footing_val["excluded_members"]}
    for bridge_member in ("G1-S1", "G2-S1", "CB-S1", "DS-01", "P1-C1", "PC-P1", "BP-A1-1", "A1"):
        assert bridge_member in excluded_ids
        assert "excluded from" in (excluded_ids[bridge_member]["exclusion_reason"] or "").lower()

    assert "width" not in (excluded_ids["G1-S1"]["missing_fields"] or [])

    # Case 4: Pile cap uses pile-cap-specific requirements (e.g. pile_arrangement, lap_or_coupler_length)
    pc_val = (
        await test_client.post(
            f"/api/v1/projects/{pid}/validate",
            headers=headers,
            json={"task_type": "pile_cap_reinforcement_detail", "selected_members": ["PC-P1"]},
        )
    ).json()
    assert len(pc_val["compatible_members"]) == 1
    assert pc_val["compatible_members"][0]["member_id"] == "PC-P1"
    assert pc_val["compatible_members"][0]["member_type"] == "pile_cap"
    pc_missing = {m["field_name"] for m in pc_val["missing_items"]}
    assert {"pile_arrangement", "lap_or_coupler_length"}.issubset(pc_missing)
    assert "width" in pc_val["available_inputs"]
    assert "length" in pc_val["available_inputs"]
    assert "clear_cover" in pc_val["available_inputs"]

    # Case 5: Bored pile uses bored-pile-specific requirements (diameter, length/toe_elevation, ties)
    bp_val = (
        await test_client.post(
            f"/api/v1/projects/{pid}/validate",
            headers=headers,
            json={"task_type": "bored_pile_reinforcement_detail", "selected_members": ["BP-A1-1"]},
        )
    ).json()
    assert bp_val["compatible_members"][0]["member_type"] == "bored_pile"
    bp_missing = {m["field_name"] for m in bp_val["missing_items"]}
    assert {"length", "tie_diameter", "tie_spacing"}.issubset(bp_missing)
    assert "diameter" in bp_val["available_inputs"]

    # Case 6: Girder uses girder-specific requirements (anchorage_length satisfied by lap_or_coupler_length, stirrups)
    girder_val = (
        await test_client.post(
            f"/api/v1/projects/{pid}/validate",
            headers=headers,
            json={"task_type": "beam_reinforcement_detail", "selected_members": ["G1-S1"]},
        )
    ).json()
    assert girder_val["compatible_members"][0]["member_type"] == "longitudinal_girder"
    assert "width" in girder_val["available_inputs"]
    assert "thickness" in girder_val["available_inputs"]
    assert "anchorage_length" in girder_val["available_inputs"]  # From lap_or_coupler_mm in BBS!
    girder_missing = {m["field_name"] for m in girder_val["missing_items"]}
    assert {"stirrup_diameter", "stirrup_spacing", "top_bar_diameter"}.issubset(girder_missing)
    assert "anchorage_length" not in girder_missing

    # Case 7: Abutment uses abutment-specific requirements (base_width, stem height/thickness)
    abt_val = (
        await test_client.post(
            f"/api/v1/projects/{pid}/validate",
            headers=headers,
            json={"task_type": "abutment_reinforcement_detail", "selected_members": ["A1"]},
        )
    ).json()
    assert abt_val["compatible_members"][0]["member_type"] == "abutment"
    abt_missing = {m["field_name"] for m in abt_val["missing_items"]}
    assert {"base_width", "bottom_bar_diameter", "bottom_bar_spacing"}.issubset(abt_missing)
    assert "thickness" in abt_val["available_inputs"]  # Resolved from stem_height!

    # Case 8 & Case 12: Correctly classified footing gets footing validation + repeated runs create zero duplicates + resolves in-place
    for fname, val, unit in [
        ("width", "1500", "mm"),
        ("length", "1500", "mm"),
        ("clear_cover", "50", "mm"),
    ]:
        await test_client.post(
            f"/api/v1/projects/{pid}/extractions",
            headers=headers,
            json={
                "member_id": "F1",
                "member_type": "isolated_footing",
                "field_name": fname,
                "field_value": val,
                "unit": unit,
            },
        )

    f1_run1 = (
        await test_client.post(
            f"/api/v1/projects/{pid}/validate",
            headers=headers,
            json={"task_type": "footing_reinforcement_detail"},
        )
    ).json()
    assert len(f1_run1["compatible_members"]) == 1
    assert f1_run1["compatible_members"][0]["member_id"] == "F1"
    assert sorted(f1_run1["available_inputs"]) == ["clear_cover", "length", "width"]
    f1_missing_1 = {(m["member_id"], m["field_name"]) for m in f1_run1["missing_items"]}
    assert f1_missing_1 == {
        ("F1", "thickness"),
        ("F1", "bottom_bar_diameter"),
        ("F1", "bottom_bar_spacing"),
    }

    # Run validation twice more -> must NOT duplicate MissingInformation rows
    await test_client.post(
        f"/api/v1/projects/{pid}/validate",
        headers=headers,
        json={"task_type": "footing_reinforcement_detail"},
    )
    f1_run3 = (
        await test_client.post(
            f"/api/v1/projects/{pid}/validate",
            headers=headers,
            json={"task_type": "footing_reinforcement_detail"},
        )
    ).json()
    assert len(f1_run3["missing_items"]) == 3

    # Supply thickness -> missing item for thickness transitions to is_resolved=True
    await test_client.post(
        f"/api/v1/projects/{pid}/extractions",
        headers=headers,
        json={
            "member_id": "F1",
            "member_type": "isolated_footing",
            "field_name": "thickness",
            "field_value": "400",
            "unit": "mm",
        },
    )
    f1_after_fix = (
        await test_client.post(
            f"/api/v1/projects/{pid}/validate",
            headers=headers,
            json={"task_type": "footing_reinforcement_detail"},
        )
    ).json()
    assert len(f1_after_fix["missing_items"]) == 2
    assert "thickness" in f1_after_fix["available_inputs"]

    session_factory = get_session_factory()
    async with session_factory() as db:
        rows = (
            await db.scalars(
                select(MissingInformation).where(
                    MissingInformation.project_id == pid,
                    MissingInformation.task_type == "footing_reinforcement_detail",
                )
            )
        ).all()
        thickness_rows = [r for r in rows if r.member_id == "F1" and r.field_name == "thickness"]
        assert len(thickness_rows) == 1
        assert thickness_rows[0].is_resolved is True


@pytest.mark.asyncio
async def test_unknown_ambiguous_and_unverified_members_blocked_from_cad(test_client):
    """Covers required regression cases 9, 10, 13, 14."""
    _, tokens = await register_and_login(test_client, "gate_pe@struct.io", "Gate PE")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    pid = (
        await test_client.post(
            "/api/v1/projects",
            headers=headers,
            json={"name": "Classification Gate", "code": "GATE-01"},
        )
    ).json()["id"]

    # Case 9: Unknown member type requires human review & cannot pass CAD
    for fname, val in [("width", "1500"), ("length", "1500"), ("thickness", "400")]:
        r = (
            await test_client.post(
                f"/api/v1/projects/{pid}/extractions",
                headers=headers,
                json={
                    "member_id": "UNK-01",
                    "member_type": "unknown",
                    "field_name": fname,
                    "field_value": val,
                    "unit": "mm",
                },
            )
        ).json()
        await test_client.patch(
            f"/api/v1/extraction/{r['id']}",
            headers=headers,
            json={"verification_status": "verified"},
        )

    # Case 10: Ambiguous classification (conflicting labels across records)
    for mtype, fname, val in [
        ("pier", "width", "1200"),
        ("isolated_footing", "length", "1200"),
        ("isolated_footing", "thickness", "400"),
        ("isolated_footing", "clear_cover", "50"),
        ("isolated_footing", "bottom_bar_diameter", "12"),
        ("isolated_footing", "bottom_bar_spacing", "150"),
    ]:
        r = (
            await test_client.post(
                f"/api/v1/projects/{pid}/extractions",
                headers=headers,
                json={
                    "member_id": "AMB-01",
                    "member_type": mtype,
                    "field_name": fname,
                    "field_value": val,
                    "unit": "mm",
                },
            )
        ).json()
        await test_client.patch(
            f"/api/v1/extraction/{r['id']}",
            headers=headers,
            json={"verification_status": "verified"},
        )

    # Case 13 & 14: Unverified footing & incomplete girder + incompatible task check
    await test_client.post(
        f"/api/v1/projects/{pid}/extractions",
        headers=headers,
        json={
            "member_id": "F2",
            "member_type": "isolated_footing",
            "field_name": "width",
            "field_value": "1500",
            "unit": "mm",
        },
    )
    for fname, val in [
        ("length", "1500"),
        ("thickness", "400"),
        ("clear_cover", "50"),
        ("bottom_bar_diameter", "12"),
        ("bottom_bar_spacing", "150"),
    ]:
        rec = (
            await test_client.post(
                f"/api/v1/projects/{pid}/extractions",
                headers=headers,
                json={
                    "member_id": "F2",
                    "member_type": "isolated_footing",
                    "field_name": fname,
                    "field_value": val,
                    "unit": "mm",
                },
            )
        ).json()
        await test_client.patch(
            f"/api/v1/extraction/{rec['id']}",
            headers=headers,
            json={"verification_status": "verified"},
        )

    # Validate project -> UNK-01 and AMB-01 flagged for classification review
    val_res = (
        await test_client.post(
            f"/api/v1/projects/{pid}/validate",
            headers=headers,
            json={"task_type": "footing_reinforcement_detail"},
        )
    ).json()
    review_ids = {m["member_id"] for m in val_res["members_needing_classification_review"]}
    assert {"UNK-01", "AMB-01"}.issubset(review_ids)
    assert any(r["rule_code"] == "MEMBER_CLASSIFICATION_REVIEW" for r in val_res["validation_results"])

    # CAD eligibility & generation blocked for UNK-01, AMB-01, F2 (unverified width), and F2 missing/mismatched task
    for mid, dtype, expected_status in [
        ("UNK-01", "footing_reinforcement_detail", "GENERATION_BLOCKED"),
        ("AMB-01", "footing_reinforcement_detail", "GENERATION_BLOCKED"),
        ("F2", "footing_reinforcement_detail", "NEEDS_REVIEW"),
        ("F2", "beam_reinforcement_detail", "GENERATION_BLOCKED"),
    ]:
        elig = (
            await test_client.get(
                f"/api/v1/projects/{pid}/members/{mid}/eligibility?drawing_type={dtype}",
                headers=headers,
            )
        ).json()
        assert elig["eligible"] is False
        assert elig["status"] == expected_status

        gen = await test_client.post(
            f"/api/v1/projects/{pid}/generate",
            headers=headers,
            json={"member_id": mid, "drawing_type": dtype},
        )
        assert gen.status_code == 422
