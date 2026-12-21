import io

import ezdxf
import pytest
from pydantic import ValidationError

from app.cad_generation.ir import (
    BeamDetailIR,
    BeamStirrupZone,
    ColumnDetailIR,
    FootingDetailIR,
    ReinforcementSpec,
)
from tests.test_auth_and_isolation import register_and_login


def test_member_specific_ir_validation_rules():
    bot_spec = ReinforcementSpec(
        bar_mark="32",
        diameter_mm=12,
        spacing_mm=150,
        quantity=10,
        quantity_source="source_provided",
        source="F1_Input_S200.pdf",
    )
    f_ir = FootingDetailIR(
        member_id="F1",
        width_mm=1500,
        length_mm=1500,
        thickness_mm=400,
        clear_cover_mm=50,
        bottom_longitudinal=bot_spec,
        top_reinforcement_specified=False,
    )
    assert f_ir.top_longitudinal is None
    assert f_ir.top_reinforcement_specified is False

    # Cover exceeding half thickness must fail
    with pytest.raises(ValidationError):
        FootingDetailIR(
            member_id="F_BAD",
            width_mm=1000,
            length_mm=1000,
            thickness_mm=100,
            clear_cover_mm=60,
            bottom_longitudinal=bot_spec,
        )

    # Column with < 4 bars must fail
    with pytest.raises(ValidationError):
        ColumnDetailIR(
            member_id="C_BAD",
            width_mm=300,
            depth_mm=500,
            clear_cover_mm=40,
            longitudinal_bars=ReinforcementSpec(
                bar_mark="L1", diameter_mm=20, quantity=2, source="test"
            ),
            tie_diameter_mm=10,
            tie_spacing_mm=150,
        )

    # Beam with varying stirrup zones validates cleanly
    b_ir = BeamDetailIR(
        member_id="B1",
        span_mm=5000,
        width_mm=300,
        depth_mm=600,
        clear_cover_mm=30,
        bottom_longitudinal=ReinforcementSpec(
            bar_mark="B1-BOT", diameter_mm=20, quantity=4, source="test"
        ),
        top_longitudinal=ReinforcementSpec(
            bar_mark="B1-TOP", diameter_mm=16, quantity=3, source="test"
        ),
        stirrup_zones=[
            BeamStirrupZone(
                zone_name="left_support",
                start_ratio=0.0,
                end_ratio=0.25,
                diameter_mm=8,
                spacing_mm=100,
            ),
            BeamStirrupZone(
                zone_name="mid_span",
                start_ratio=0.25,
                end_ratio=0.75,
                diameter_mm=8,
                spacing_mm=200,
            ),
            BeamStirrupZone(
                zone_name="right_support",
                start_ratio=0.75,
                end_ratio=1.0,
                diameter_mm=8,
                spacing_mm=100,
            ),
        ],
    )
    assert len(b_ir.stirrup_zones) == 3


@pytest.mark.asyncio
async def test_missing_spacing_and_unverified_records_block_cad_generation(test_client):
    _, tokens = await register_and_login(test_client, "safety@struct.io", "Safety PE")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    pid = (
        await test_client.post(
            "/api/v1/projects",
            headers=headers,
            json={"name": "Safety Gate", "code": "SAFE-01"},
        )
    ).json()["id"]

    # Supply F1 fields EXCEPT bottom_bar_spacing (no silent 150mm fallback allowed!)
    for fname, val, unit in [
        ("width", "1500", "mm"),
        ("length", "1500", "mm"),
        ("thickness", "400", "mm"),
        ("clear_cover", "50", "mm"),
        ("bottom_bar_diameter", "12", "mm"),
    ]:
        rec = (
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
        ).json()
        await test_client.patch(
            f"/api/v1/extraction/{rec['id']}",
            headers=headers,
            json={"verification_status": "verified"},
        )

    elig_incomplete = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/F1/eligibility?drawing_type=footing_reinforcement_detail",
            headers=headers,
        )
    ).json()
    assert elig_incomplete["eligible"] is False
    assert elig_incomplete["status"] == "INCOMPLETE"

    gen_incomplete = await test_client.post(
        f"/api/v1/projects/{pid}/generate",
        headers=headers,
        json={"member_id": "F1", "drawing_type": "footing_reinforcement_detail"},
    )
    assert gen_incomplete.status_code == 422

    # Add bottom_bar_spacing WITHOUT verifying it -> must block as NEEDS_REVIEW
    sp_rec = (
        await test_client.post(
            f"/api/v1/projects/{pid}/extractions",
            headers=headers,
            json={
                "member_id": "F1",
                "member_type": "isolated_footing",
                "field_name": "bottom_bar_spacing",
                "field_value": "150",
                "unit": "mm",
            },
        )
    ).json()
    elig_review = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/F1/eligibility?drawing_type=footing_reinforcement_detail",
            headers=headers,
        )
    ).json()
    assert elig_review["eligible"] is False
    assert elig_review["status"] == "NEEDS_REVIEW"

    gen_review = await test_client.post(
        f"/api/v1/projects/{pid}/generate",
        headers=headers,
        json={"member_id": "F1", "drawing_type": "footing_reinforcement_detail"},
    )
    assert gen_review.status_code == 422

    # Verify spacing -> now CAD_READY, generates DXF, and duplicate pending generation returns 409
    await test_client.patch(
        f"/api/v1/extraction/{sp_rec['id']}",
        headers=headers,
        json={"verification_status": "verified"},
    )
    gen_ok = await test_client.post(
        f"/api/v1/projects/{pid}/generate",
        headers=headers,
        json={"member_id": "F1", "drawing_type": "footing_reinforcement_detail"},
    )
    assert gen_ok.status_code == 201
    dup = await test_client.post(
        f"/api/v1/projects/{pid}/generate",
        headers=headers,
        json={"member_id": "F1", "drawing_type": "footing_reinforcement_detail"},
    )
    assert dup.status_code == 409


@pytest.mark.asyncio
async def test_beam_and_column_cad_generation_with_varying_bars_and_preview(test_client):
    _, tokens = await register_and_login(test_client, "bc@struct.io", "Beam Column PE")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    pid = (
        await test_client.post(
            "/api/v1/projects",
            headers=headers,
            json={"name": "Beam Column Pkg", "code": "BC-01"},
        )
    ).json()["id"]

    async def add_verified(member: str, mtype: str, field: str, val: str, unit: str | None = "mm"):
        rec = (
            await test_client.post(
                f"/api/v1/projects/{pid}/extractions",
                headers=headers,
                json={
                    "member_id": member,
                    "member_type": mtype,
                    "field_name": field,
                    "field_value": val,
                    "unit": unit,
                },
            )
        ).json()
        await test_client.patch(
            f"/api/v1/extraction/{rec['id']}",
            headers=headers,
            json={"verification_status": "verified"},
        )

    # Beam B1 with 4 bottom bars, 3 top bars, and varying support vs midspan stirrups
    for fname, val, unit in [
        ("width", "300", "mm"),
        ("thickness", "600", "mm"),
        ("length", "5000", "mm"),
        ("clear_cover", "30", "mm"),
        ("bottom_bar_diameter", "20", "mm"),
        ("bottom_bar_quantity", "4", "nos"),
        ("top_bar_diameter", "16", "mm"),
        ("top_bar_quantity", "3", "nos"),
        ("stirrup_diameter", "8", "mm"),
        ("stirrup_spacing", "200", "mm"),
        ("stirrup_left_spacing", "100", "mm"),
        ("stirrup_right_spacing", "100", "mm"),
    ]:
        await add_verified("B1", "beam", fname, val, unit)

    beam_res = await test_client.post(
        f"/api/v1/projects/{pid}/generate",
        headers=headers,
        json={"member_id": "B1", "drawing_type": "beam_reinforcement_detail"},
    )
    assert beam_res.status_code == 201, beam_res.text
    beam_drawing = beam_res.json()
    assert len(beam_drawing["ir_payload"]["member_ir"]["stirrup_zones"]) == 3

    beam_dl = await test_client.get(
        f"/api/v1/generation/{beam_drawing['id']}/download", headers=headers
    )
    beam_doc = ezdxf.read(io.StringIO(beam_dl.content.decode("utf-8")))
    beam_circles = [e for e in beam_doc.modelspace() if e.dxftype() == "CIRCLE"]
    assert len(beam_circles) == 7  # 4 bottom + 3 top longitudinal bars in section

    # Column C1 with 8 longitudinal bars (must NOT draw only 4!)
    for fname, val, unit in [
        ("width", "400", "mm"),
        ("depth", "600", "mm"),
        ("clear_cover", "40", "mm"),
        ("longitudinal_bar_diameter", "20", "mm"),
        ("longitudinal_bar_quantity", "8", "nos"),
        ("tie_diameter", "10", "mm"),
        ("tie_spacing", "150", "mm"),
        ("column_height", "3200", "mm"),
    ]:
        await add_verified("C1", "column", fname, val, unit)

    col_res = await test_client.post(
        f"/api/v1/projects/{pid}/generate",
        headers=headers,
        json={"member_id": "C1", "drawing_type": "column_reinforcement_detail"},
    )
    assert col_res.status_code == 201, col_res.text
    col_drawing = col_res.json()

    col_dl = await test_client.get(
        f"/api/v1/generation/{col_drawing['id']}/download", headers=headers
    )
    col_doc = ezdxf.read(io.StringIO(col_dl.content.decode("utf-8")))
    col_circles = [e for e in col_doc.modelspace() if e.dxftype() == "CIRCLE"]
    assert len(col_circles) == 8

    # Browser preview endpoint returns renderable primitives and layers
    prev = (
        await test_client.get(f"/api/v1/generation/{col_drawing['id']}/preview", headers=headers)
    ).json()
    assert len(prev["primitives"]) > 10
    assert any(p["type"] == "circle" for p in prev["primitives"])
    assert len(prev["layers"]) >= 5


@pytest.mark.asyncio
async def test_bulk_extraction_verify_and_conflict_endpoints(test_client):
    _, tokens = await register_and_login(test_client, "bulk@struct.io", "Bulk PE")
    _, other_tokens = await register_and_login(test_client, "bulk_other@struct.io", "Other PE")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    other_headers = {"Authorization": f"Bearer {other_tokens['access_token']}"}

    pid = (
        await test_client.post(
            "/api/v1/projects",
            headers=headers,
            json={"name": "Bulk Review", "code": "BULK-01"},
        )
    ).json()["id"]

    rec_ids = []
    for fname, val in [("width", "1500"), ("length", "1500"), ("thickness", "400")]:
        r = (
            await test_client.post(
                f"/api/v1/projects/{pid}/extractions",
                headers=headers,
                json={
                    "member_id": "F1",
                    "member_type": "isolated_footing",
                    "field_name": fname,
                    "field_value": val,
                    "unit": "mm",
                },
            )
        ).json()
        rec_ids.append(r["id"])

    # Cross-user bulk update is blocked
    forbidden = await test_client.patch(
        f"/api/v1/projects/{pid}/extractions/bulk",
        headers=other_headers,
        json={"record_ids": rec_ids, "verification_status": "verified"},
    )
    assert forbidden.status_code == 404

    # Bulk verify first two, bulk conflict third
    res_verify = await test_client.patch(
        f"/api/v1/projects/{pid}/extractions/bulk",
        headers=headers,
        json={"record_ids": rec_ids[:2], "verification_status": "verified"},
    )
    assert res_verify.status_code == 200
    assert res_verify.json()["updated_count"] == 2

    res_conf = await test_client.patch(
        f"/api/v1/projects/{pid}/extractions/bulk",
        headers=headers,
        json={"record_ids": rec_ids[2:], "verification_status": "conflicting"},
    )
    assert res_conf.status_code == 200
    assert res_conf.json()["updated_count"] == 1

    all_recs = {
        r["id"]: r
        for r in (
            await test_client.get(f"/api/v1/projects/{pid}/extractions?page_size=100", headers=headers)
        ).json()["items"]
    }
    assert all_recs[rec_ids[0]]["verification_status"] == "verified"
    assert all_recs[rec_ids[1]]["verification_status"] == "verified"
    assert all_recs[rec_ids[2]]["verification_status"] == "conflicting"
