import io

import ezdxf
import pytest

from app.db.session import get_session_factory
from app.engineering.units import convert_length_from_mm, parse_dimensional_value_to_mm
from app.models.engineering import ExtractedRecord
from tests.test_auth_and_isolation import register_and_login


async def _add_record(
    test_client,
    headers,
    pid: str,
    *,
    member_id: str,
    member_type: str,
    field_name: str,
    field_value: str,
    unit: str | None = "mm",
    verify: bool = True,
    notes: str | None = None,
):
    rec = (
        await test_client.post(
            f"/api/v1/projects/{pid}/extractions",
            headers=headers,
            json={
                "member_id": member_id,
                "member_type": member_type,
                "field_name": field_name,
                "field_value": field_value,
                "unit": unit,
                "notes": notes,
            },
        )
    ).json()
    if verify:
        await test_client.patch(
            f"/api/v1/extraction/{rec['id']}",
            headers=headers,
            json={"verification_status": "verified"},
        )
    return rec


@pytest.mark.asyncio
async def test_member_registry_and_missing_f1_behavior(test_client):
    """Covers Cases 1, 2, 3, 4, 5, 6, 7, and 12."""
    _, tokens = await register_and_login(test_client, "reg@struct.io", "Registry PE")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    pid = (
        await test_client.post(
            "/api/v1/projects",
            headers=headers,
            json={"name": "Registry Bridge Test", "code": "REG-01", "default_units": "ft"},
        )
    ).json()["id"]

    # Case 3: F1 absent from project registry -> MEMBER_NOT_FOUND, zero fabricated footing fields
    elig_missing = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/F1/eligibility?drawing_type=footing_reinforcement_detail",
            headers=headers,
        )
    ).json()
    assert elig_missing["eligible"] is False
    assert elig_missing["member_found"] is False
    assert elig_missing["eligibility_code"] == "MEMBER_NOT_FOUND"
    assert elig_missing["member_type"] == "unknown"
    assert elig_missing["classification_confidence"] == 0.0
    assert elig_missing["missing_fields"] == []
    assert (
        await test_client.post(
            f"/api/v1/projects/{pid}/generate",
            headers=headers,
            json={"member_id": "F1", "drawing_type": "footing_reinforcement_detail"},
        )
    ).status_code == 422

    # Case 6 & 7: null and generic member_type members must be blocked (CLASSIFICATION_PENDING)
    session_factory = get_session_factory()
    async with session_factory() as db:
        from sqlalchemy import select

        from app.models.user import User

        user = await db.scalar(select(User).where(User.email == "reg@struct.io"))
        assert user is not None
        db.add(
            ExtractedRecord(
                project_id=pid,
                owner_id=user.id,
                document_id=None,
                member_id="F1",
                member_type=None,
                field_name="width",
                field_value="1500",
                unit="mm",
                source_reference="user:test",
                extraction_method="user_provided",
                confidence=1.0,
                verification_status="verified",
                is_inferred=False,
            )
        )
        db.add(
            ExtractedRecord(
                project_id=pid,
                owner_id=user.id,
                document_id=None,
                member_id="GEN-01",
                member_type="general",
                field_name="width",
                field_value="1200",
                unit="mm",
                source_reference="user:test",
                extraction_method="user_provided",
                confidence=1.0,
                verification_status="verified",
                is_inferred=False,
            )
        )
        await db.commit()

    # Case 2 & 6: F1 with low-confidence ID-only classification & null member_type -> CLASSIFICATION_PENDING
    elig_low_f1 = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/F1/eligibility?drawing_type=footing_reinforcement_detail",
            headers=headers,
        )
    ).json()
    assert elig_low_f1["eligible"] is False
    assert elig_low_f1["member_found"] is True
    assert elig_low_f1["eligibility_code"] == "CLASSIFICATION_PENDING"
    assert elig_low_f1["needs_classification_review"] is True

    # Case 7: GEN-01 with generic member_type -> CLASSIFICATION_PENDING
    elig_gen = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/GEN-01/eligibility?drawing_type=footing_reinforcement_detail",
            headers=headers,
        )
    ).json()
    assert elig_gen["eligible"] is False
    assert elig_gen["eligibility_code"] == "CLASSIFICATION_PENDING"
    assert elig_gen["needs_classification_review"] is True

    # Case 4 & 5 & 12: Add DS-01 slab and P1-C1 column and check against footing task -> UNSUPPORTED_TASK_COMBINATION
    await _add_record(
        test_client, headers, pid,
        member_id="DS-01", member_type="deck_slab", field_name="thickness", field_value="225", unit="mm"
    )
    await _add_record(
        test_client, headers, pid,
        member_id="P1-C1", member_type="pier_column", field_name="width", field_value="900", unit="mm"
    )
    await _add_record(
        test_client, headers, pid,
        member_id="PC-P1", member_type="pile_cap", field_name="width", field_value="2800", unit="mm"
    )

    for incompatible_id, expected_type in [
        ("DS-01", "deck_slab"),
        ("P1-C1", "pier"),
        ("PC-P1", "pile_cap"),
    ]:
        res = (
            await test_client.get(
                f"/api/v1/projects/{pid}/members/{incompatible_id}/eligibility?drawing_type=footing_reinforcement_detail",
                headers=headers,
            )
        ).json()
        assert res["eligible"] is False
        assert res["eligibility_code"] == "UNSUPPORTED_TASK_COMBINATION"
        assert res["member_type"] == expected_type
        assert res["missing_fields"] == []
        gen = await test_client.post(
            f"/api/v1/projects/{pid}/generate",
            headers=headers,
            json={"member_id": incompatible_id, "drawing_type": "footing_reinforcement_detail"},
        )
        assert gen.status_code == 422

    # Case 1 + Member registry confirmation: confirm F1 classification & supply remaining verified fields -> CAD_READY!
    conf_res = await test_client.post(
        f"/api/v1/projects/{pid}/members/F1/confirm-classification",
        headers=headers,
        json={"member_type": "isolated_footing", "notes": "Confirmed footing in S200"},
    )
    assert conf_res.status_code == 200
    assert conf_res.json()["classification_status"] == "confirmed"
    assert conf_res.json()["review_status"] == "approved"

    for fname, val, unit in [
        ("length", "1500", "mm"),
        ("thickness", "400", "mm"),
        ("clear_cover", "50", "mm"),
        ("bottom_bar_diameter", "12", "mm"),
        ("bottom_bar_spacing", "150", "mm"),
    ]:
        await _add_record(
            test_client, headers, pid,
            member_id="F1", member_type="isolated_footing", field_name=fname, field_value=val, unit=unit
        )

    elig_ok = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/F1/eligibility?drawing_type=footing_reinforcement_detail",
            headers=headers,
        )
    ).json()
    assert elig_ok["eligible"] is True
    assert elig_ok["eligibility_code"] == "CAD_READY"
    assert elig_ok["classification_status"] == "confirmed"

    # Explicit mm values in a default_units='ft' project MUST remain 1500 mm, not 1500 ft!
    dxf_gen = await test_client.post(
        f"/api/v1/projects/{pid}/generate",
        headers=headers,
        json={"member_id": "F1", "drawing_type": "footing_reinforcement_detail", "units": "ft"},
    )
    assert dxf_gen.status_code == 201, dxf_gen.text
    drawing = dxf_gen.json()
    assert drawing["ir_payload"]["member_ir"]["width_mm"] == 1500.0
    dl = await test_client.get(f"/api/v1/generation/{drawing['id']}/download", headers=headers)
    doc = ezdxf.read(io.StringIO(dl.content.decode("utf-8")))
    assert doc.header.get("$INSUNITS") == 4  # Documented CAD modelspace units = mm


def test_explicit_unit_conversion_and_rejection():
    """Case 8: Explicit mm vs project default_units='ft', ft/m conversion boundaries, and invalid unit rejection."""
    # Explicit mm in ft project MUST NOT be multiplied by 304.8!
    mm_val, applied, err = parse_dimensional_value_to_mm(
        "1500", "mm", project_default_units="ft", field_name="width"
    )
    assert err is None
    assert mm_val == 1500.0
    assert applied == "mm"

    # Unitless value falls back to project_default_units ('ft')
    ft_mm, ft_applied, ft_err = parse_dimensional_value_to_mm(
        "5", None, project_default_units="ft", field_name="width"
    )
    assert ft_err is None
    assert ft_mm == pytest.approx(1524.0)
    assert "ft" in (ft_applied or "")

    # Unknown unit rejected explicitly
    bad_val, _, bad_err = parse_dimensional_value_to_mm(
        "1500", "kilograms", project_default_units="ft", field_name="width"
    )
    assert bad_val is None
    assert bad_err is not None and "Unknown or incompatible length unit" in bad_err

    assert convert_length_from_mm(304.8, "ft") == pytest.approx(1.0)
    assert convert_length_from_mm(1500.0, "m") == pytest.approx(1.5)


@pytest.mark.asyncio
async def test_verified_conflicts_missing_provenance_and_bad_units_block_cad(test_client):
    """Covers Cases 8 (API rejection), 9 (cross-doc conflicts), 10 (verified w/ conflicts), and 11 (missing provenance)."""
    _, tokens = await register_and_login(test_client, "conf_gate@struct.io", "Conflict PE")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    pid = (
        await test_client.post(
            "/api/v1/projects",
            headers=headers,
            json={"name": "Conflict & Unit Gate", "code": "CUG-01", "default_units": "ft"},
        )
    ).json()["id"]

    # Case 9: Conflicting verified values across two entries (1500 mm vs 6 ft = 1828.8 mm)
    for fname, val, unit in [
        ("width", "1500", "mm"),
        ("width", "6", "ft"),
        ("length", "1500", "mm"),
        ("thickness", "400", "mm"),
        ("clear_cover", "50", "mm"),
        ("bottom_bar_diameter", "12", "mm"),
        ("bottom_bar_spacing", "150", "mm"),
    ]:
        await _add_record(
            test_client, headers, pid,
            member_id="F_CONF", member_type="isolated_footing", field_name=fname, field_value=val, unit=unit
        )

    conf_elig = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/F_CONF/eligibility?drawing_type=footing_reinforcement_detail",
            headers=headers,
        )
    ).json()
    assert conf_elig["eligible"] is False
    assert conf_elig["eligibility_code"] == "CONFLICTING_DATA"
    assert len(conf_elig["conflicts"]) == 1

    # Case 10: Verified fields with documented conflict / missing notes (G2-S1, DS-01, PC-P1, SPAN 1 examples)
    session_factory = get_session_factory()
    async with session_factory() as db:
        from sqlalchemy import select

        from app.models.user import User

        user = await db.scalar(select(User).where(User.email == "conf_gate@struct.io"))
        assert user is not None
        db.add_all(
            [
                ExtractedRecord(
                    project_id=pid,
                    owner_id=user.id,
                    document_id=None,
                    member_id="G2-S1",
                    member_type="longitudinal_girder",
                    field_name="bar_quantity",
                    field_value="8",
                    unit="nos",
                    source_reference="05_bbs_reference_schedule.xlsx",
                    original_text="B02, G2-S1, 25, 8, 24600, 1000, CONFLICT: qty 8 vs expected 12 bars",
                    extraction_method="ai_structured_extraction",
                    confidence=0.95,
                    verification_status="verified",
                    is_inferred=False,
                ),
                # Case 11: Extracted non-manual record with missing document_id & source_reference
                ExtractedRecord(
                    project_id=pid,
                    owner_id=user.id,
                    document_id=None,
                    member_id="F_NOPROV",
                    member_type="isolated_footing",
                    field_name="width",
                    field_value="1500",
                    unit="mm",
                    source_reference=None,
                    original_text="1500",
                    extraction_method="ai_structured_extraction",
                    confidence=0.95,
                    verification_status="verified",
                    is_inferred=False,
                ),
                # Case 8: Unknown unit on F_BADUNIT
                ExtractedRecord(
                    project_id=pid,
                    owner_id=user.id,
                    document_id=None,
                    member_id="F_BADUNIT",
                    member_type="isolated_footing",
                    field_name="width",
                    field_value="1500",
                    unit="parsecs",
                    source_reference="user:test",
                    original_text="1500 parsecs",
                    extraction_method="user_provided",
                    confidence=1.0,
                    verification_status="verified",
                    is_inferred=False,
                ),
            ]
        )
        await db.commit()

    g2_elig = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/G2-S1/eligibility?drawing_type=beam_reinforcement_detail",
            headers=headers,
        )
    ).json()
    assert g2_elig["eligible"] is False
    assert g2_elig["eligibility_code"] == "CONFLICTING_DATA"

    noprov_elig = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/F_NOPROV/eligibility?drawing_type=footing_reinforcement_detail",
            headers=headers,
        )
    ).json()
    assert noprov_elig["eligible"] is False
    assert noprov_elig["eligibility_code"] == "MISSING_SOURCE_DOCUMENTS"
    assert len(noprov_elig["missing_source_documents"]) == 1

    badunit_elig = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/F_BADUNIT/eligibility?drawing_type=footing_reinforcement_detail",
            headers=headers,
        )
    ).json()
    assert badunit_elig["eligible"] is False
    assert badunit_elig["eligibility_code"] == "UNIT_VALIDATION_ERROR"
    assert len(badunit_elig["unit_errors"]) == 1


@pytest.mark.asyncio
async def test_member_ids_with_slash_route_and_confirm_classification(test_client):
    """Ensure member IDs containing slashes (e.g. C20/16 or C20%2F16) resolve in confirm-classification & eligibility routes."""
    _, tokens = await register_and_login(test_client, "slash_pe@struct.io", "Slash PE")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    pid = (
        await test_client.post(
            "/api/v1/projects",
            headers=headers,
            json={"name": "Slash Member IDs", "code": "SL-01"},
        )
    ).json()["id"]

    await _add_record(
        test_client,
        headers,
        pid,
        member_id="C20/16",
        member_type="column",
        field_name="width",
        field_value="1500",
        unit="mm",
        verify=True,
    )

    confirm_resp = await test_client.post(
        f"/api/v1/projects/{pid}/members/C20%2F16/confirm-classification",
        headers=headers,
        json={
            "member_type": "isolated_footing",
            "notes": "Confirmed by engineer in Completeness & Validation",
        },
    )
    assert confirm_resp.status_code == 200, confirm_resp.text
    confirmed = confirm_resp.json()
    assert confirmed["member_id"] == "C20/16"
    assert confirmed["member_type"] == "isolated_footing"
    assert confirmed["classification_status"] == "confirmed"

    elig_resp = await test_client.get(
        f"/api/v1/projects/{pid}/members/C20%2F16/eligibility?drawing_type=footing_reinforcement_detail",
        headers=headers,
    )
    assert elig_resp.status_code == 200, elig_resp.text
    elig_data = elig_resp.json()
    assert elig_data["member_id"] == "C20/16"
    assert elig_data["member_type"] == "isolated_footing"
    assert elig_data["classification_status"] == "confirmed"
