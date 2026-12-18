import io

import ezdxf
import openpyxl
import pymupdf
import pytest
from PIL import Image

from tests.test_auth_and_isolation import register_and_login


def _make_xlsx_bytes() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "FootingSchedule"
    ws.append(["Member", "Width", "Length", "Thickness", "Clear_Cover", "Bottom_Dia", "Spacing", "Concrete"])
    ws.append(["F1", 1500, 1500, 400, 50, 12, 150, "M25"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_pdf_bytes(text: str = "Architectural Plan Grid A-B, Room 101") -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    return doc.tobytes()


def _make_dxf_bytes() -> bytes:
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    msp.add_text("FOOTING F1 1500x1500x400", height=25)
    msp.add_lwpolyline([(0, 0), (1500, 0), (1500, 1500), (0, 1500)], close=True)
    msp.add_line((50, 50), (1450, 50))
    msp.add_circle((750, 750), radius=20)
    sio = io.StringIO()
    doc.write(sio)
    return sio.getvalue().encode("utf-8")


def _make_png_bytes() -> bytes:
    img = Image.new("RGB", (64, 64), color=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_sdi_bytes() -> bytes:
    return (
        '[FHSYS:"CADS RC"]\n'
        '[CHSTD:"8666/05"]\n'
        '[MHMEM:"FOOTING-F1 "]\n'
        '[LDDAT:0000000," ","32","T12",1,10,10,1820,"21",235,1350,(235),0]\n'
    ).encode("utf-8")


@pytest.mark.asyncio
async def test_document_upload_validation_and_processors(test_client):
    _, tokens = await register_and_login(test_client, "proc@struct.io")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    proj = (
        await test_client.post(
            "/api/v1/projects",
            headers=headers,
            json={"name": "Parser Suite", "code": "PS-01"},
        )
    ).json()
    pid = proj["id"]

    # 1. Reject fake PDF magic bytes
    bad_pdf = await test_client.post(
        f"/api/v1/projects/{pid}/documents",
        headers=headers,
        files={"files": ("spoofed.pdf", b"NOT_A_PDF", "application/pdf")},
    )
    assert bad_pdf.status_code == 400

    # 2. Reject unsupported extension
    bad_ext = await test_client.post(
        f"/api/v1/projects/{pid}/documents",
        headers=headers,
        files={"files": ("script.sh", b"echo hi", "text/plain")},
    )
    assert bad_ext.status_code == 400

    # 3. Upload valid XLSX, PDF, DXF, SDI, PNG, and DWG stub
    res = await test_client.post(
        f"/api/v1/projects/{pid}/documents",
        headers=headers,
        files=[
            ("files", ("F1_schedule.xlsx", _make_xlsx_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
            ("files", ("arch_plan.pdf", _make_pdf_bytes(), "application/pdf")),
            ("files", ("ref_F1.dxf", _make_dxf_bytes(), "application/dxf")),
            ("files", ("F1_bbs.SDI", _make_sdi_bytes(), "text/plain")),
            ("files", ("scan.png", _make_png_bytes(), "image/png")),
            ("files", ("legacy.dwg", b"AC1032\x00\x00\x00\x00", "application/acad")),
        ],
    )
    assert res.status_code == 201, res.text
    docs = {d["filename"]: d for d in res.json()}

    assert docs["F1_schedule.xlsx"]["processing_status"] == "parsed"
    assert docs["F1_schedule.xlsx"]["support_level"] == "full"
    assert docs["arch_plan.pdf"]["category"] == "architectural_drawing"
    assert docs["ref_F1.dxf"]["processing_status"] == "parsed"
    dxf_meta = docs["ref_F1.dxf"]["metadata_json"]
    assert dxf_meta["units_label"] == "mm"
    assert dxf_meta["entity_counts"]["LWPOLYLINE"] == 1
    assert dxf_meta["entity_counts"]["LINE"] == 1
    assert dxf_meta["entity_counts"]["CIRCLE"] == 1
    assert dxf_meta["extents"]["width"] == 1500.0
    assert docs["F1_bbs.SDI"]["processing_status"] == "parsed"
    assert docs["F1_bbs.SDI"]["support_level"] == "full"
    assert docs["F1_bbs.SDI"]["category"] == "bar_bending_schedule"
    assert docs["scan.png"]["processing_status"] == "ocr_required"
    assert docs["legacy.dwg"]["processing_status"] == "partial_support"
    assert "not natively supported" in (docs["legacy.dwg"]["error_message"] or "")

    # Verify Excel extracted records with provenance
    ext_res = await test_client.get(f"/api/v1/projects/{pid}/extractions?page_size=100", headers=headers)
    assert ext_res.status_code == 200
    records = ext_res.json()["items"]
    assert any(
        r["member_id"] == "F1"
        and r["field_name"] == "width"
        and r["field_value"] == "1500"
        and "F1_schedule.xlsx!FootingSchedule" in (r["source_reference"] or "")
        for r in records
    )


def test_image_processor_gemini_vision_ocr_and_fallback(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from app.document_processors.base import GeminiVisionOCRProvider
    from app.document_processors.docx_image_processor import ImageProcessor

    img_path = tmp_path / "footing_sketch.png"
    img_path.write_bytes(_make_png_bytes())

    monkeypatch.setenv("GOOGLE_API_KEY", "AIzaSyMockUnitKey123")
    monkeypatch.setenv("GOOGLE_MODEL", "gemini-mock-vision")
    from app.core.config import get_settings

    get_settings.cache_clear()

    class _MockVisionModel:
        def invoke(self, messages):
            assert len(messages) == 1
            return SimpleNamespace(content="FOOTING F1 1500 x 1500 x 400 mm\nT12 @ 150 mm c/c")

    monkeypatch.setattr(
        "app.integrations.google_genai.client.get_gemini_chat_model",
        lambda settings=None: _MockVisionModel(),
    )

    proc = ImageProcessor(ocr_provider=GeminiVisionOCRProvider())
    res = proc.process(img_path, "footing_sketch.png")
    assert res.processing_status == "parsed"
    assert res.support_level == "full"
    assert res.parser_used == "pillow+ocr"
    assert res.metadata["ocr_used"] is True
    assert "FOOTING F1 1500 x 1500 x 400 mm" in res.extracted_text
    assert len(res.chunks) == 1
    assert any("verify dimensions" in w.lower() for w in res.warnings)

    class _FailingVisionModel:
        def invoke(self, messages):
            raise RuntimeError("503 UNAVAILABLE")

    monkeypatch.setattr(
        "app.integrations.google_genai.client.get_gemini_chat_model",
        lambda settings=None: _FailingVisionModel(),
    )
    fallback_res = proc.process(img_path, "footing_sketch.png")
    assert fallback_res.processing_status == "ocr_required"
    assert fallback_res.support_level == "partial"
    assert fallback_res.metadata["ocr_used"] is False
    assert fallback_res.chunks == []
    get_settings.cache_clear()


async def test_document_category_override_and_patch_preserves_across_retry(test_client):
    _, tokens = await register_and_login(test_client, "cat1@struct.io")
    _, other_tokens = await register_and_login(test_client, "cat2@struct.io")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    other_headers = {"Authorization": f"Bearer {other_tokens['access_token']}"}

    proj = (
        await test_client.post(
            "/api/v1/projects",
            headers=headers,
            json={"name": "Category Override Suite", "code": "CAT-01"},
        )
    ).json()
    pid = proj["id"]

    # Upload with explicit category form field overriding auto-detection
    up_res = await test_client.post(
        f"/api/v1/projects/{pid}/documents",
        headers=headers,
        data={"category": "architectural_drawing"},
        files=[("files", ("Gemini_Generated_Image.png", _make_png_bytes(), "image/png"))],
    )
    assert up_res.status_code == 201, up_res.text
    doc = up_res.json()[0]
    assert doc["category"] == "architectural_drawing"

    # Change category via PATCH and confirm retry preserves the manual override
    patch_res = await test_client.patch(
        f"/api/v1/documents/{doc['id']}",
        headers=headers,
        json={"category": "structural_drawing"},
    )
    assert patch_res.status_code == 200, patch_res.text
    assert patch_res.json()["category"] == "structural_drawing"
    assert patch_res.json()["metadata_json"]["category_override"] is True

    # Cross-user PATCH must be blocked
    forbidden_patch = await test_client.patch(
        f"/api/v1/documents/{doc['id']}",
        headers=other_headers,
        json={"category": "other"},
    )
    assert forbidden_patch.status_code in (403, 404)

    # Retry parsing keeps the manual override instead of reverting to "other"
    retry_res = await test_client.post(f"/api/v1/documents/{doc['id']}/retry", headers=headers)
    assert retry_res.status_code == 200, retry_res.text
    assert retry_res.json()["category"] == "structural_drawing"


def test_gemini_ai_document_classifier_and_fallback(tmp_path, monkeypatch):
    from app.document_processors.base import ParsedDocumentResult
    from app.document_processors.classifier import (
        AIDocumentClassification,
        GeminiDocumentClassifier,
    )

    monkeypatch.setenv("GOOGLE_API_KEY", "AIzaSyMockUnitKey123")
    monkeypatch.setenv("GOOGLE_MODEL", "gemini-mock-classifier")
    from app.core.config import get_settings

    get_settings.cache_clear()

    img_path = tmp_path / "Gemini_Generated_Image.png"
    img_path.write_bytes(_make_png_bytes())
    parsed_arch = ParsedDocumentResult(
        parser_used="pillow+ocr",
        support_level="full",
        processing_status="parsed",
        extracted_text="GROUND FLOOR LAYOUT LIVING ROOM KITCHEN BEDROOM 4500 x 3600",
        metadata={"width": 64, "height": 64, "ocr_used": True},
    )

    class _MockStructuredModel:
        def invoke(self, messages):
            assert len(messages) == 1
            return AIDocumentClassification(
                category="architectural_drawing",
                confidence=0.96,
                reason="Shows ground floor room layout and dimensions.",
            )

    class _MockChatModel:
        def with_structured_output(self, schema):
            assert schema is AIDocumentClassification
            return _MockStructuredModel()

    monkeypatch.setattr(
        "app.integrations.google_genai.client.get_gemini_chat_model",
        lambda settings=None: _MockChatModel(),
    )

    classifier = GeminiDocumentClassifier()
    cat, meta = classifier.classify(img_path, "Gemini_Generated_Image.png", parsed_arch)
    assert cat == "architectural_drawing"
    assert meta["classification_source"] == "ai_gemini"
    assert meta["classification_confidence"] == 0.96
    assert "room layout" in meta["classification_reason"].lower()

    # Failure falls back cleanly to deterministic heuristic without raising
    class _FailingChatModel:
        def with_structured_output(self, schema):
            raise RuntimeError("503 UNAVAILABLE")

    monkeypatch.setattr(
        "app.integrations.google_genai.client.get_gemini_chat_model",
        lambda settings=None: _FailingChatModel(),
    )
    fb_cat, fb_meta = classifier.classify(img_path, "Gemini_Generated_Image.png", parsed_arch)
    assert fb_cat == "other"
    assert fb_meta["classification_source"] == "deterministic_fallback"
    get_settings.cache_clear()
