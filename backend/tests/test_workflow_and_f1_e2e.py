import io

import ezdxf
import openpyxl
import pymupdf
import pytest

from app.extraction.schemas import ExtractedFieldItem, StructuredEngineeringExtraction
from tests.test_auth_and_isolation import register_and_login


class MockGeminiExtractor:
    """Mocked structured LLM extractor used in tests without calling Google API."""

    async def extract(self, *, filename: str, content: str, task_type: str):
        if "arch_only" in filename:
            return StructuredEngineeringExtraction(
                detected_document_type="architectural_drawing",
                items=[
                    ExtractedFieldItem(
                        member_id="F1",
                        member_type="isolated_footing",
                        field_name="width",
                        field_value="1500",
                        unit="mm",
                        source_reference=f"{filename}#page=1",
                        original_text="F1 Grid Width 1500mm",
                        confidence=0.92,
                        is_inferred=False,
                    )
                ],
                missing_fields=["thickness", "clear_cover", "bottom_bar_diameter"],
            )
        return StructuredEngineeringExtraction(
            detected_document_type="structural_drawing",
            items=[
                ExtractedFieldItem(
                    member_id="F1",
                    member_type="isolated_footing",
                    field_name="steel_grade",
                    field_value="Fe500",
                    unit=None,
                    source_reference=f"{filename}#spec",
                    original_text="Main reinforcement Fe500",
                    confidence=0.95,
                    is_inferred=False,
                )
            ],
        )


class MockEmbeddingProvider:
    model_name = "mock-gemini-embedding"

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[float(len(t) % 10 + 1), 0.5, 0.25] for t in texts]

    async def embed_query(self, text: str) -> list[float]:
        return [1.0, 0.5, 0.25]


def _make_pdf(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    return doc.tobytes()


def _make_f1_schedule_xlsx(include_cover: bool = True, width_override: int = 1500) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "F1_Detail"
    headers = ["Member", "Width", "Length", "Thickness", "Bottom_Dia", "Spacing", "Bar_Mark", "Concrete"]
    row = ["F1", width_override, 1500, 400, 12, 150, "F1-B1", "M25"]
    if include_cover:
        headers.append("Clear_Cover")
        row.append(50)
    ws.append(headers)
    ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.mark.asyncio
async def test_architectural_only_blocks_reinforcement_generation(test_client):
    _, tokens = await register_and_login(test_client, "arch@struct.io")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    pid = (
        await test_client.post(
            "/api/v1/projects",
            headers=headers,
            json={"name": "Arch Only Project", "code": "ARCH-01"},
        )
    ).json()["id"]

    await test_client.post(
        f"/api/v1/projects/{pid}/documents",
        headers=headers,
        files={"files": ("arch_only_plan.pdf", _make_pdf("Architectural layout plan F1"), "application/pdf")},
    )

    val_res = await test_client.post(
        f"/api/v1/projects/{pid}/validate",
        headers=headers,
        json={"task_type": "footing_reinforcement_detail"},
    )
    assert val_res.status_code == 200
    val_data = val_res.json()
    assert val_data["overall_status"] == "Generation Blocked"
    assert any(r["rule_code"] == "INPUT_SUFFICIENCY_GUARD" for r in val_data["validation_results"])

    gen_res = await test_client.post(
        f"/api/v1/projects/{pid}/generate",
        headers=headers,
        json={"member_id": "F1", "drawing_type": "footing_reinforcement_detail"},
    )
    assert gen_res.status_code == 422


@pytest.mark.asyncio
async def test_conflicting_documents_preserved_and_flagged(test_client):
    _, tokens = await register_and_login(test_client, "conflict@struct.io")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    pid = (
        await test_client.post(
            "/api/v1/projects",
            headers=headers,
            json={"name": "Conflict Project", "code": "CONF-01"},
        )
    ).json()["id"]

    await test_client.post(
        f"/api/v1/projects/{pid}/documents",
        headers=headers,
        files=[
            ("files", ("F1_sched_v1.xlsx", _make_f1_schedule_xlsx(width_override=1500), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
            ("files", ("F1_sched_v2.xlsx", _make_f1_schedule_xlsx(width_override=1800), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
        ],
    )

    val_res = await test_client.post(
        f"/api/v1/projects/{pid}/validate",
        headers=headers,
        json={"task_type": "footing_reinforcement_detail"},
    )
    assert val_res.status_code == 200
    val_data = val_res.json()
    assert val_data["overall_status"] == "Conflicting Data"
    assert val_data["conflict_count"] >= 1


@pytest.mark.asyncio
async def test_f1_footing_end_to_end_workflow_cad_bbs_and_approval(test_client):
    _, tokens = await register_and_login(test_client, "f1_lead@struct.io", "F1 Lead Engineer")
    _, other_tokens = await register_and_login(test_client, "other_eng@struct.io", "Other User")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    other_headers = {"Authorization": f"Bearer {other_tokens['access_token']}"}

    pid = (
        await test_client.post(
            "/api/v1/projects",
            headers=headers,
            json={"name": "F1 Footing Demonstration", "code": "F1-DEMO", "default_units": "mm"},
        )
    ).json()["id"]

    # Step 1: Upload F1 schedule missing clear_cover initially
    await test_client.post(
        f"/api/v1/projects/{pid}/documents",
        headers=headers,
        files=[
            ("files", ("F1_footing_schedule.xlsx", _make_f1_schedule_xlsx(include_cover=False), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
            ("files", ("F1_notes.pdf", _make_pdf("Footing F1 reinforcement Fe500 concrete M25"), "application/pdf")),
        ],
    )

    # Step 2: Run LangGraph processing workflow (completes via BackgroundTasks in ASGITransport)
    proc_res = await test_client.post(
        f"/api/v1/projects/{pid}/process",
        headers=headers,
        json={"task_type": "footing_reinforcement_detail"},
    )
    assert proc_res.status_code == 202
    job_id = proc_res.json()["id"]

    job_status = (await test_client.get(f"/api/v1/jobs/{job_id}", headers=headers)).json()
    assert job_status["status"] == "waiting_for_review"
    assert job_status["requires_human_action"] is True

    # Step 3: Supply missing clear_cover manually (tagged user_provided)
    manual_res = await test_client.post(
        f"/api/v1/projects/{pid}/extractions",
        headers=headers,
        json={
            "member_id": "F1",
            "member_type": "isolated_footing",
            "field_name": "clear_cover",
            "field_value": "50",
            "unit": "mm",
            "notes": "IS 456 footing minimum cover",
        },
    )
    assert manual_res.status_code == 201
    assert manual_res.json()["extraction_method"] == "user_provided"

    # Verify all extracted records as engineer
    all_records = (
        await test_client.get(f"/api/v1/projects/{pid}/extractions?page_size=100", headers=headers)
    ).json()["items"]
    for rec in all_records:
        patch_res = await test_client.patch(
            f"/api/v1/extraction/{rec['id']}",
            headers=headers,
            json={"verification_status": "verified"},
        )
        assert patch_res.status_code == 200

    # Step 4: Resume workflow after resolving missing field & verifying records
    resumed = (
        await test_client.post(
            f"/api/v1/jobs/{job_id}/resume",
            headers=headers,
            json={"action": "continue", "notes": "All F1 values verified"},
        )
    ).json()
    assert resumed["status"] == "completed"
    assert resumed["current_stage"] == "cad_ready"

    # Step 5: Generate DXF drawing + BBS
    gen_res = await test_client.post(
        f"/api/v1/projects/{pid}/generate",
        headers=headers,
        json={
            "member_id": "F1",
            "drawing_type": "footing_reinforcement_detail",
            "units": "mm",
            "layer_standard": "AIA_STRUCTURAL",
            "scale": "1:25",
        },
    )
    assert gen_res.status_code == 201, gen_res.text
    drawing = gen_res.json()
    assert drawing["approval_status"] == "pending_review"
    assert drawing["validation_report"]["valid"] is True
    assert drawing["validation_report"]["entity_count"] > 10

    # Step 6: Inspect generated BBS rows
    bbs_rows = (await test_client.get(f"/api/v1/projects/{pid}/bbs?page_size=100", headers=headers)).json()["items"]
    assert len(bbs_rows) == 2
    assert all(row["approval_status"] == "pending_review" for row in bbs_rows)
    assert bbs_rows[0]["bar_diameter_mm"] == 12.0
    assert bbs_rows[0]["total_weight_kg"] > 0

    # Step 7: Download DXF (authorized succeeds, other user blocked)
    dl_other = await test_client.get(
        f"/api/v1/generation/{drawing['id']}/download", headers=other_headers
    )
    assert dl_other.status_code == 404

    dl_ok = await test_client.get(
        f"/api/v1/generation/{drawing['id']}/download", headers=headers
    )
    assert dl_ok.status_code == 200
    dxf_stream = io.StringIO(dl_ok.content.decode("utf-8"))
    parsed_dxf = ezdxf.read(dxf_stream)
    assert "S-CONC-OUTLINE" in parsed_dxf.layers
    assert "S-REBR-BOTT" in parsed_dxf.layers

    # Step 8: Engineer approves review -> updates drawing and BBS approval status
    reviews = (await test_client.get(f"/api/v1/projects/{pid}/reviews", headers=headers)).json()
    assert len(reviews) == 1
    app_res = await test_client.post(
        f"/api/v1/reviews/{reviews[0]['id']}/approve",
        headers=headers,
        json={"comments": "Verified against F1 structural calculation"},
    )
    assert app_res.status_code == 200
    assert app_res.json()["status"] == "approved"

    drawing_after = (
        await test_client.get(f"/api/v1/generation/{drawing['id']}", headers=headers)
    ).json()
    assert drawing_after["approval_status"] == "approved"

    bbs_after = (await test_client.get(f"/api/v1/projects/{pid}/bbs?page_size=100", headers=headers)).json()["items"]
    assert all(row["approval_status"] == "approved" for row in bbs_after)

    # Step 9: Delete workflow job (other user blocked, owner succeeds)
    del_other = await test_client.delete(f"/api/v1/jobs/{job_id}", headers=other_headers)
    assert del_other.status_code == 404
    del_ok = await test_client.delete(f"/api/v1/jobs/{job_id}", headers=headers)
    assert del_ok.status_code == 204
    jobs_after = (await test_client.get(f"/api/v1/projects/{pid}/jobs", headers=headers)).json()
    assert jobs_after == []

    # Step 10: New unverified record causes next job to pause at waiting_for_review, then cancel succeeds
    await test_client.post(
        f"/api/v1/projects/{pid}/extractions",
        headers=headers,
        json={
            "member_id": "F2",
            "member_type": "isolated_footing",
            "field_name": "width",
            "field_value": "1200",
            "unit": "mm",
        },
    )
    proc2 = await test_client.post(
        f"/api/v1/projects/{pid}/process",
        headers=headers,
        json={"task_type": "footing_reinforcement_detail"},
    )
    assert proc2.status_code == 202
    job2_id = proc2.json()["id"]
    cancel_res = await test_client.post(f"/api/v1/jobs/{job2_id}/cancel", headers=headers)
    assert cancel_res.status_code == 200
    assert cancel_res.json()["status"] == "cancelled"
    res_after_cancel = await test_client.post(
        f"/api/v1/jobs/{job2_id}/resume",
        headers=headers,
        json={"action": "continue"},
    )
    assert res_after_cancel.status_code == 409
