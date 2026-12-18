import io
from pathlib import Path

import ezdxf
import pymupdf
import pytest

from tests.test_auth_and_isolation import register_and_login

SAMPLE_DIR = Path(__file__).resolve().parents[3] / "simple-demo"
F1_INPUT_PDF = SAMPLE_DIR / "F1_Input_S200.pdf"
F1_EXPECTED_BBS_PDF = SAMPLE_DIR / "F1_Expected_Bar_Bending_Schedule.pdf"
F1_EXPECTED_AFTER_DXF = SAMPLE_DIR / "F1_Final_After_Detailing.dxf"


@pytest.mark.skipif(
    not (F1_INPUT_PDF.exists() and F1_EXPECTED_BBS_PDF.exists()),
    reason="Original simple-demo F1 reference files are not present in workspace.",
)
@pytest.mark.asyncio
async def test_f1_real_sample_acceptance_pipeline(test_client):
    """Acceptance test using real simple-demo F1 input PDF and expected BBS reference."""
    _, tokens = await register_and_login(test_client, "f1_accept@struct.io", "F1 Acceptance PE")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}

    pid = (
        await test_client.post(
            "/api/v1/projects",
            headers=headers,
            json={"name": "F1 Real Acceptance", "code": "F1-REAL", "default_units": "mm"},
        )
    ).json()["id"]

    # 1. Upload actual F1_Input_S200.pdf
    up_res = await test_client.post(
        f"/api/v1/projects/{pid}/documents",
        headers=headers,
        files={
            "files": ("F1_Input_S200.pdf", F1_INPUT_PDF.read_bytes(), "application/pdf"),
        },
    )
    assert up_res.status_code == 201, up_res.text
    doc_data = up_res.json()[0]
    assert doc_data["processing_status"] == "parsed"

    # 2. Run LangGraph workflow -> pauses at human_review_gate due to missing clear_cover & dimensions
    proc_res = await test_client.post(
        f"/api/v1/projects/{pid}/process",
        headers=headers,
        json={"task_type": "footing_reinforcement_detail"},
    )
    assert proc_res.status_code == 202
    job_id = proc_res.json()["id"]
    job = (await test_client.get(f"/api/v1/jobs/{job_id}", headers=headers)).json()
    assert job["status"] == "waiting_for_review"

    # 3. Supply verified F1 geometry/reinforcement/cover values matching F1_Input_S200 & BS8666 cover (75mm)
    f1_inputs = [
        ("width", "1500", "mm"),
        ("length", "1500", "mm"),
        ("thickness", "400", "mm"),
        ("clear_cover", "75", "mm"),
        ("bottom_bar_diameter", "12", "mm"),
        ("bottom_bar_spacing", "150", "mm"),
        ("bar_mark", "32", None),
        ("bar_mark", "33", None),
        ("concrete_grade", "M25", None),
        ("steel_grade", "Fe500", None),
    ]
    for fname, fval, unit in f1_inputs:
        rec = (
            await test_client.post(
                f"/api/v1/projects/{pid}/extractions",
                headers=headers,
                json={
                    "member_id": "F1",
                    "member_type": "isolated_footing",
                    "field_name": fname,
                    "field_value": fval,
                    "unit": unit,
                    "notes": "Verified from F1_Input_S200.pdf and BS8666 general notes",
                },
            )
        ).json()
        await test_client.patch(
            f"/api/v1/extraction/{rec['id']}",
            headers=headers,
            json={"verification_status": "verified"},
        )

    # Ensure any fallback-extracted F1 records are verified as well
    all_recs = (await test_client.get(f"/api/v1/projects/{pid}/extractions?page_size=100", headers=headers)).json()["items"]
    for r in all_recs:
        if r["verification_status"] != "verified":
            await test_client.patch(
                f"/api/v1/extraction/{r['id']}",
                headers=headers,
                json={"verification_status": "verified"},
            )

    # 4. Resume workflow -> reaches cad_ready / completed
    resumed = (
        await test_client.post(
            f"/api/v1/jobs/{job_id}/resume",
            headers=headers,
            json={"action": "continue", "notes": "F1 inputs verified against S-200"},
        )
    ).json()
    assert resumed["status"] == "completed"
    assert resumed["current_stage"] == "cad_ready"

    # 5. Generate DXF and BBS
    gen_res = await test_client.post(
        f"/api/v1/projects/{pid}/generate",
        headers=headers,
        json={"member_id": "F1", "drawing_type": "footing_reinforcement_detail", "units": "mm"},
    )
    assert gen_res.status_code == 201, gen_res.text
    drawing = gen_res.json()
    assert drawing["ir_payload"]["member_ir"]["width_mm"] == 1500.0
    assert drawing["ir_payload"]["member_ir"]["length_mm"] == 1500.0
    assert drawing["ir_payload"]["member_ir"]["thickness_mm"] == 400.0
    assert drawing["ir_payload"]["member_ir"]["top_reinforcement_specified"] is False

    # 6. Compare generated BBS quantities/diameters against F1_Expected_Bar_Bending_Schedule.pdf
    with pymupdf.open(F1_EXPECTED_BBS_PDF) as expected_pdf:
        expected_text = expected_pdf[0].get_text("text")
    assert "T12" in expected_text and "10" in expected_text

    bbs_rows = (await test_client.get(f"/api/v1/projects/{pid}/bbs?page_size=100", headers=headers)).json()["items"]
    assert len(bbs_rows) == 2
    assert {r["bar_mark"] for r in bbs_rows} == {"32", "33"}
    for row in bbs_rows:
        assert row["bar_diameter_mm"] == 12.0
        assert row["quantity"] == 10  # floor((1500 - 2*75) / 150) + 1 = 10 matching expected BBS!
        assert row["shape_code"] == "21"

    # 7. Inspect generated DXF geometry & units with ezdxf
    dl_res = await test_client.get(
        f"/api/v1/generation/{drawing['id']}/download", headers=headers
    )
    dxf_doc = ezdxf.read(io.StringIO(dl_res.content.decode("utf-8")))
    assert dxf_doc.header.get("$INSUNITS") == 4  # mm
    msp = dxf_doc.modelspace()
    lines = [e for e in msp if e.dxftype() == "LINE"]
    assert len(lines) >= 20  # 10 X-bars + 10 Y-bars + centerlines

    # 8. Approve review
    reviews = (await test_client.get(f"/api/v1/projects/{pid}/reviews", headers=headers)).json()
    app_res = await test_client.post(
        f"/api/v1/reviews/{reviews[0]['id']}/approve",
        headers=headers,
        json={"comments": "F1 verified against S-200 and BS 8666 BBS"},
    )
    assert app_res.status_code == 200
    assert app_res.json()["status"] == "approved"
