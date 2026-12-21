import io
import tempfile
import zipfile
from pathlib import Path

import ezdxf
import pytest

from app.qa.validate_project import validate_dataset_directory
from tests.test_auth_and_isolation import register_and_login

DATASET_DIR = Path(__file__).resolve().parents[3] / "test _data set"
TEST_ZIP = DATASET_DIR / "Meridian_Heights_StructCAD_Test.zip"
CORRECTED_ZIP = DATASET_DIR / "Meridian_Heights_StructCAD_Corrected.zip"


def _read_zip_member(zip_path: Path, suffix: str) -> tuple[str, bytes]:
    with zipfile.ZipFile(zip_path) as zf:
        for name in zf.namelist():
            if name.endswith(suffix):
                return Path(name).name, zf.read(name)
    raise FileNotFoundError(f"{suffix} not found in {zip_path}")


@pytest.mark.skipif(
    not (TEST_ZIP.exists() and CORRECTED_ZIP.exists()),
    reason="Meridian Heights dataset archives are not available in workspace.",
)
def test_qa_validator_detects_real_findings_on_test_and_corrected_datasets():
    """Verify QA dynamically detects real relationships, schema duplication, BBS units, and DXF placeholders."""
    with tempfile.TemporaryDirectory() as td:
        tmp_root = Path(td)
        with zipfile.ZipFile(TEST_ZIP) as zt:
            zt.extractall(tmp_root)
        test_rep = validate_dataset_directory(tmp_root / "Meridian_Heights_StructCAD_Test")
        assert test_rep["total_registered_members"] == 254
        assert test_rep["valid_column_to_footing_relationships"] == 4
        assert len(test_rep["relationship_conflicts"]) == 12
        assert len(test_rep["column_thickness_duplication_issues"]) == 48
        assert "Schedules/bar_bending_schedule.xlsx" in test_rep["bbs_workbooks_missing_unit_headers"]
        assert test_rep["dxf_count"] == 10
        assert test_rep["dxf_parsed_ok"] == 10
        assert test_rep["dxf_placeholder_count"] == 5
        assert test_rep["overall_status"] == "FAIL_WITH_FINDINGS"

        with zipfile.ZipFile(CORRECTED_ZIP) as zc:
            zc.extractall(tmp_root)
        corr_rep = validate_dataset_directory(tmp_root / "Meridian_Heights_StructCAD_Corrected")
        assert corr_rep["total_registered_members"] == 254
        assert corr_rep["valid_column_to_footing_relationships"] == 16
        assert len(corr_rep["relationship_conflicts"]) == 0
        assert len(corr_rep["column_thickness_duplication_issues"]) == 0
        assert corr_rep["bbs_workbooks_missing_unit_headers"] == []
        assert len(corr_rep["schedule_conflicts"]) == 60
        assert corr_rep["missing_engineering_fields_count"] == 16


@pytest.mark.skipif(
    not TEST_ZIP.exists(),
    reason="Meridian_Heights_StructCAD_Test.zip is not available in workspace.",
)
@pytest.mark.asyncio
async def test_spreadsheet_bbs_arch_staircase_and_relationships_from_test_dataset(test_client):
    """Verify BBS 'B' mapping, column thickness, arch isolation, staircase taxonomy, group IDs, and 16 relationships."""
    _, tokens = await register_and_login(test_client, "mh_test@struct.io", "Meridian Test PE")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    pid = (
        await test_client.post(
            "/api/v1/projects",
            headers=headers,
            json={"name": "Meridian Heights Test", "code": "MH-TEST", "default_units": "mm"},
        )
    ).json()["id"]

    files_to_upload = [
        ("Schedules/footing_schedule.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("Schedules/column_schedule.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("Schedules/staircase_schedule.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("Schedules/bar_bending_schedule.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("Architectural/A108_door_window_schedule.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("Engineering_Data/structural_member_registry.csv", "text/csv"),
        ("Engineering_Data/member_relationships.json", "application/json"),
        ("Engineering_Data/engineering_parameters.json", "application/json"),
    ]
    multipart = []
    for rel_path, mime in files_to_upload:
        fname, raw = _read_zip_member(TEST_ZIP, rel_path)
        multipart.append(("files", (fname, raw, mime)))

    up = await test_client.post(f"/api/v1/projects/{pid}/documents", headers=headers, files=multipart)
    assert up.status_code == 201, up.text

    f1_a1_recs = (await test_client.get(f"/api/v1/projects/{pid}/extractions?member_id=F1-A1&page_size=100", headers=headers)).json()["items"]
    ca2_recs = (await test_client.get(f"/api/v1/projects/{pid}/extractions?member_id=C-A2-GF&page_size=100", headers=headers)).json()["items"]
    d1_recs = (await test_client.get(f"/api/v1/projects/{pid}/extractions?member_id=D1&page_size=100", headers=headers)).json()["items"]

    # 1. BBS column 'B' on F1-A1 stays bend_b=400 and NEVER becomes structural width (1800)
    f1_a1_widths = [r["field_value"] for r in f1_a1_recs if r["field_name"] == "width"]
    f1_a1_bend_b = [r["field_value"] for r in f1_a1_recs if r["field_name"] == "bend_b"]
    assert set(f1_a1_widths) == {"1800"}
    assert "400" in f1_a1_bend_b

    # 2. Column C-A2-GF keeps width=400, depth=500, longitudinal bars, and NO duplicated thickness=400
    assert {r["field_value"] for r in ca2_recs if r["field_name"] == "width"} == {"400"}
    assert {r["field_value"] for r in ca2_recs if r["field_name"] == "depth"} == {"500"}
    assert {r["field_value"] for r in ca2_recs if r["field_name"] == "longitudinal_bar_diameter"} == {"20"}
    assert {r["field_value"] for r in ca2_recs if r["field_name"] == "longitudinal_bar_quantity"} == {"8"}
    assert not any(r["field_name"] == "thickness" for r in ca2_recs)

    # 3. Architectural Door/Window D1 stays isolated as architectural_element (no structural width)
    assert d1_recs and all(r["member_type"] == "architectural_element" for r in d1_recs)
    assert all(r["field_name"].startswith("arch_") for r in d1_recs)

    # 4. Run footing validation -> no false PROJECT.clear_cover, no false BBS width/thickness conflicts,
    #    12 relationship mismatches caught cleanly, staircase ST-01-GF excluded properly
    val = (
        await test_client.post(
            f"/api/v1/projects/{pid}/validate",
            headers=headers,
            json={"task_type": "footing_reinforcement_detail"},
        )
    ).json()

    conflict_rules = [v for v in val["validation_results"] if v["rule_code"] == "CROSS_DOC_CONFLICT"]
    assert not any(v["member_id"] == "F1-A1" for v in conflict_rules)
    assert not any(v["member_id"] == "PROJECT" and "clear_cover" in v["message"] for v in conflict_rules)
    assert not any(v["member_id"] == "C-A2-GF" for v in conflict_rules)
    rel_conflicts = [v for v in conflict_rules if (v["member_id"] or "").startswith("SCOPE:REL:")]
    assert len(rel_conflicts) == 12

    excluded_by_id = {m["member_id"]: m for m in val["excluded_members"]}
    assert excluded_by_id["ST-01-GF"]["member_type"] == "staircase"
    assert excluded_by_id["D1"]["member_type"] == "architectural_element"

    # 5. Bare footing group label 'F1' must NOT pretend to be an individual footing when F1-A1 exists
    f1_group_elig = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/F1/eligibility?drawing_type=footing_reinforcement_detail",
            headers=headers,
        )
    ).json()
    assert f1_group_elig["eligible"] is False
    assert f1_group_elig["eligibility_code"] == "GROUP_LABEL_ONLY"

    # 6. Staircase ST-01-GF blocked explicitly rather than generating footing DXF
    st_elig = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/ST-01-GF/eligibility?drawing_type=footing_reinforcement_detail",
            headers=headers,
        )
    ).json()
    assert st_elig["eligible"] is False
    assert st_elig["eligibility_code"] == "UNSUPPORTED_TASK_COMBINATION"


@pytest.mark.skipif(
    not CORRECTED_ZIP.exists(),
    reason="Meridian_Heights_StructCAD_Corrected.zip is not available in workspace.",
)
@pytest.mark.asyncio
async def test_corrected_dataset_f1_a1_and_independent_beam_column_dxf_e2e(test_client):
    """End-to-end Corrected dataset workflow: F1-A1 footing DXF + column C-A2-GF DXF + beam B3 DXF."""
    _, tokens = await register_and_login(test_client, "mh_corr@struct.io", "Meridian Corrected PE")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    pid = (
        await test_client.post(
            "/api/v1/projects",
            headers=headers,
            json={"name": "Meridian Heights Corrected", "code": "MH-CORR", "default_units": "mm"},
        )
    ).json()["id"]

    files_to_upload = [
        ("Structural/footing_schedule.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("Structural/column_schedule.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("Structural/beam_schedule.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("Structural/slab_schedule.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("Structural/staircase_schedule.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("BBS/footing_bbs.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("BBS/column_bbs.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("BBS/beam_bbs.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("Engineering_Data/engineering_specifications.json", "application/json"),
        ("Engineering_Data/member_relationships.json", "application/json"),
        ("Engineering_Data/reinforcement_data.json", "application/json"),
        ("Engineering_Data/F1-A1_consolidated_record.json", "application/json"),
        ("Architectural/architectural_dimensions.json", "application/json"),
        ("QA/validation_report.json", "application/json"),
    ]
    multipart = []
    for rel_path, mime in files_to_upload:
        fname, raw = _read_zip_member(CORRECTED_ZIP, rel_path)
        multipart.append(("files", (fname, raw, mime)))

    up = await test_client.post(f"/api/v1/projects/{pid}/documents", headers=headers, files=multipart)
    assert up.status_code == 201, up.text

    # Run deterministic validation -> 0 relationship conflicts, 0 F1-A1 conflicts, B4 beam conflicts preserved
    val = (
        await test_client.post(
            f"/api/v1/projects/{pid}/validate",
            headers=headers,
            json={"task_type": "footing_reinforcement_detail"},
        )
    ).json()
    rel_conflicts = [
        v
        for v in val["validation_results"]
        if v["rule_code"] == "CROSS_DOC_CONFLICT" and (v["member_id"] or "").startswith("SCOPE:REL:")
    ]
    assert len(rel_conflicts) == 0

    compat_by_id = {m["member_id"]: m for m in val["compatible_members"]}
    assert "F1-A1" in compat_by_id
    assert compat_by_id["F1-A1"]["missing_fields"] == []
    assert compat_by_id["F1-A1"]["conflicts"] == []

    # Unverified F1-A1 must be blocked with NEEDS_REVIEW before engineer confirmation
    pre_elig = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/F1-A1/eligibility?drawing_type=footing_reinforcement_detail",
            headers=headers,
        )
    ).json()
    assert pre_elig["eligible"] is False
    assert pre_elig["status"] == "NEEDS_REVIEW"

    # Verify F1-A1 extractions only via server-side member filter + bulk endpoint
    f1_a1_recs = (
        await test_client.get(
            f"/api/v1/projects/{pid}/extractions?member_id=F1-A1&page_size=100",
            headers=headers,
        )
    ).json()["items"]
    f1_a1_ids = [r["id"] for r in f1_a1_recs]
    assert len(f1_a1_ids) >= 6
    await test_client.patch(
        f"/api/v1/projects/{pid}/extractions/bulk",
        headers=headers,
        json={"record_ids": f1_a1_ids, "verification_status": "verified"},
    )

    post_elig = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/F1-A1/eligibility?drawing_type=footing_reinforcement_detail",
            headers=headers,
        )
    ).json()
    assert post_elig["eligible"] is True
    assert post_elig["status"] == "CAD_READY"
    assert post_elig["conflicts"] == []

    # Generate F1-A1 Footing DXF & verify geometry + BBS
    f1_gen = await test_client.post(
        f"/api/v1/projects/{pid}/generate",
        headers=headers,
        json={"member_id": "F1-A1", "drawing_type": "footing_reinforcement_detail", "units": "mm"},
    )
    assert f1_gen.status_code == 201, f1_gen.text
    f1_draw = f1_gen.json()
    assert f1_draw["approval_status"] == "pending_review"
    assert f1_draw["ir_payload"]["dimensions_mm"] == {"width": 1800.0, "length": 1800.0, "thickness": 500.0}
    assert f1_draw["ir_payload"]["member_ir"]["bottom_longitudinal"]["bending_dimensions"] == {"A": 1700.0, "B": 400.0}

    f1_dl = await test_client.get(f"/api/v1/generation/{f1_draw['id']}/download", headers=headers)
    assert f1_dl.status_code == 200
    f1_doc = ezdxf.read(io.StringIO(f1_dl.content.decode("utf-8")))
    assert len(f1_doc.audit().errors) == 0
    assert f1_doc.header.get("$INSUNITS") == 4
    f1_texts = [
        e.dxf.text if e.dxftype() == "TEXT" else e.plain_text()
        for e in f1_doc.modelspace()
        if e.dxftype() in {"TEXT", "MTEXT"}
    ]
    assert any("FOOTING F1-A1" in t for t in f1_texts)
    assert any("TOP STEEL: NOT SPECIFIED" in t for t in f1_texts)

    bbs_all = (await test_client.get(f"/api/v1/projects/{pid}/bbs?member_id=F1-A1&page_size=100", headers=headers)).json()["items"]
    f1_bbs = [b for b in bbs_all if b["member_id"] == "F1-A1"]
    assert len(f1_bbs) == 2
    assert sum(b["quantity"] for b in f1_bbs) == 24
    assert all(b["cut_length_mm"] == 2500.0 and b["shape_code"] == "U-BAR" for b in f1_bbs)

    # Independently verify and generate Column C-A2-GF DXF (400 x 500, 8 longitudinal bars)
    ca2_recs = (
        await test_client.get(f"/api/v1/projects/{pid}/extractions?member_id=C-A2-GF&page_size=100", headers=headers)
    ).json()["items"]
    ca2_ids = [r["id"] for r in ca2_recs]
    await test_client.patch(
        f"/api/v1/projects/{pid}/extractions/bulk",
        headers=headers,
        json={"record_ids": ca2_ids, "verification_status": "verified"},
    )
    ca2_gen = await test_client.post(
        f"/api/v1/projects/{pid}/generate",
        headers=headers,
        json={"member_id": "C-A2-GF", "drawing_type": "column_reinforcement_detail", "units": "mm"},
    )
    assert ca2_gen.status_code == 201, ca2_gen.text
    ca2_dl = await test_client.get(f"/api/v1/generation/{ca2_gen.json()['id']}/download", headers=headers)
    ca2_doc = ezdxf.read(io.StringIO(ca2_dl.content.decode("utf-8")))
    assert len(ca2_doc.audit().errors) == 0
    assert len([e for e in ca2_doc.modelspace() if e.dxftype() == "CIRCLE"]) == 8

    # Independently test Beam B3-B2-B3-GF (clean) succeeds while B4-A1-B1-GF (conflict) stays blocked
    await test_client.patch(
        f"/api/v1/projects/{pid}/extractions/bulk",
        headers=headers,
        json={
            "selection_scope": "all_matching",
            "filters": {"member_id": "B4-A1-B1-GF"},
            "verification_status": "verified",
        },
    )
    b4_elig = (
        await test_client.get(
            f"/api/v1/projects/{pid}/members/B4-A1-B1-GF/eligibility?drawing_type=beam_reinforcement_detail",
            headers=headers,
        )
    ).json()
    assert b4_elig["eligible"] is False
    assert b4_elig["status"] == "CONFLICTING_DATA"

    await test_client.patch(
        f"/api/v1/projects/{pid}/extractions/bulk",
        headers=headers,
        json={
            "selection_scope": "all_matching",
            "filters": {"member_id": "B3-B2-B3-GF"},
            "verification_status": "verified",
        },
    )
    b3_gen = await test_client.post(
        f"/api/v1/projects/{pid}/generate",
        headers=headers,
        json={"member_id": "B3-B2-B3-GF", "drawing_type": "beam_reinforcement_detail", "units": "mm"},
    )
    assert b3_gen.status_code == 201, b3_gen.text
    b3_dl = await test_client.get(f"/api/v1/generation/{b3_gen.json()['id']}/download", headers=headers)
    b3_doc = ezdxf.read(io.StringIO(b3_dl.content.decode("utf-8")))
    assert len(b3_doc.audit().errors) == 0
    assert len([e for e in b3_doc.modelspace() if e.dxftype() == "CIRCLE"]) == 4  # 2 top + 2 bottom
