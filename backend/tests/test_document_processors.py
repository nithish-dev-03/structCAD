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
    ext_res = await test_client.get(f"/api/v1/projects/{pid}/extractions", headers=headers)
    assert ext_res.status_code == 200
    records = ext_res.json()
    assert any(
        r["member_id"] == "F1"
        and r["field_name"] == "width"
        and r["field_value"] == "1500"
        and "F1_schedule.xlsx!FootingSchedule" in (r["source_reference"] or "")
        for r in records
    )
