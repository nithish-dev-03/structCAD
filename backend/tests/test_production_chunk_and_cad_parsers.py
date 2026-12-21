import io
from pathlib import Path

import ezdxf
import pymupdf
import pytest
from langchain_core.runnables import Runnable
from PIL import Image
from sqlalchemy import select

from app.api.deps import get_extractor_dep
from app.core.config import get_settings
from app.db.session import get_session_factory
from app.document_processors.base import OCRProvider
from app.document_processors.cad_processor import DXFProcessor
from app.document_processors.pdf_processor import PDFProcessor
from app.document_processors.sdi_processor import SDIProcessor
from app.extraction.chunk_manager import execute_persistent_document_extraction
from app.extraction.schemas import ExtractedFieldItem, GeminiLLMExtractionPayload
from app.extraction.service import GeminiLangChainExtractor
from app.models.engineering import ExtractedRecord, StructuralMember
from app.models.project import Document
from app.models.user import User
from app.validation.rules import check_member_cad_eligibility
from tests.test_auth_and_isolation import register_and_login


class _ChunkScriptedChain(Runnable):
    def __init__(self, handler):
        self._handler = handler

    def invoke(self, input, config=None, **kwargs):
        raise NotImplementedError

    async def ainvoke(self, input, config=None, **kwargs):
        text = input.to_string() if hasattr(input, "to_string") else str(input)
        return await self._handler(text)


class _ChunkScriptedLLM:
    def __init__(self, handler):
        self._handler = handler

    def with_structured_output(self, _schema):
        return _ChunkScriptedChain(self._handler)


class _WatermarkOCR(OCRProvider):
    provider_id = "gemini_vision_ocr"

    def __init__(self):
        self.calls: list[str] = []

    def is_available(self) -> bool:
        return True

    def extract_text(self, image_bytes: bytes, source_label: str) -> str:
        self.calls.append(source_label)
        return "B1 300 x 600 T20 stirrup T10@150"


@pytest.mark.asyncio
async def test_persistent_chunk_partial_quota_resume_content_hash_and_version(monkeypatch, test_client):
    """Covers partial failure, quota blocking, resuming ONLY failed chunks, content hash & version invalidation, and CAD gate safety."""
    monkeypatch.setattr(get_settings(), "EXTRACTION_CHUNK_CHAR_LIMIT", 2000)
    monkeypatch.setattr(get_settings(), "GEMINI_MAX_RETRIES", 0)
    monkeypatch.setattr(get_settings(), "GEMINI_MAX_CONCURRENCY", 1)

    _, tokens = await register_and_login(test_client, "chunk_pe@struct.io", "Chunk PE")
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    pid = (
        await test_client.post(
            "/api/v1/projects",
            headers=headers,
            json={"name": "Chunk Resilience", "code": "CHK-1"},
        )
    ).json()["id"]

    page1 = "[Page 1]\n" + "BEAM B1 width 300 mm depth 600 mm concrete M30. " * 22
    page2 = "[Page 2]\n" + "BEAM B1 clear_cover 30 mm bottom_bar_diameter 20 mm. " * 22
    page3 = "[Page 3]\n" + "BEAM B1 stirrup_diameter 10 mm stirrup_spacing 150 mm. " * 22
    full_text = f"{page1}\n\n{page2}\n\n{page3}"

    session_factory = get_session_factory()
    async with session_factory() as db:
        owner = await db.scalar(select(User).where(User.email == "chunk_pe@struct.io"))
        assert owner is not None
        doc = Document(
            project_id=pid,
            owner_id=owner.id,
            filename="beam_multi_page.pdf",
            file_extension=".pdf",
            mime_type="application/pdf",
            file_size_bytes=5000,
            storage_key="missing_beam.pdf",
            sha256_hash="h1",
            category="beam_column_detail",
            processing_status="parsed",
            extracted_text=full_text,
        )
        db.add(doc)
        await db.flush()
        doc_id = doc.id

        # Pre-confirm B1 as beam & seed verified required fields except we'll see chunk gate block when partial!
        db.add(
            StructuralMember(
                project_id=pid,
                owner_id=owner.id,
                member_code="B1",
                member_type="beam",
                units="mm",
                dimensions_json={
                    "_classification": {
                        "member_id": "B1",
                        "member_type": "beam",
                        "confidence": 1.0,
                        "is_ambiguous": False,
                        "needs_human_review": False,
                        "member_found": True,
                        "classification_source": "engineer_confirmed",
                        "classification_status": "confirmed",
                        "review_status": "approved",
                    }
                },
                approval_status="classification_confirmed",
            )
        )
        for fname, val, unit in [
            ("width", "300", "mm"),
            ("depth", "600", "mm"),
            ("clear_cover", "30", "mm"),
            ("top_bar_diameter", "16", "mm"),
            ("top_bar_quantity", "2", "nos"),
            ("bottom_bar_diameter", "20", "mm"),
            ("bottom_bar_quantity", "3", "nos"),
            ("stirrup_diameter", "10", "mm"),
            ("stirrup_spacing", "150", "mm"),
        ]:
            db.add(
                ExtractedRecord(
                    project_id=pid,
                    owner_id=owner.id,
                    document_id=doc_id,
                    member_id="B1",
                    member_type="beam",
                    field_name=fname,
                    field_value=val,
                    unit=unit,
                    source_reference="beam_multi_page.pdf#page=1",
                    original_text=f"{fname}={val}",
                    extraction_method="user_provided",
                    verification_status="verified",
                )
            )
        await db.commit()

        # Run 1: Chunk 0 succeeds, Chunk 1 hits 429 quota exhausted -> Chunk 1 & 2 blocked_by_quota
        called_pages: list[str] = []

        async def _quota_on_p2(prompt_str: str):
            if "[Page 2]" in prompt_str and "[Page 1]" not in prompt_str:
                called_pages.append("p2")
                raise RuntimeError("429 Quota exceeded for billing account")
            if "[Page 3]" in prompt_str:
                called_pages.append("p3")
            else:
                called_pages.append("p1")
            return GeminiLLMExtractionPayload(
                detected_document_type="beam_column_detail",
                drawing_number="STR-B1",
                revision="01",
                summary="Page 1 extracted",
                items=[
                    ExtractedFieldItem(
                        member_id="B1",
                        member_type="beam",
                        field_name="width",
                        field_value="300",
                        unit="mm",
                        source_reference="beam_multi_page.pdf#page=1",
                        original_text="BEAM B1 width 300 mm",
                    )
                ],
            )

        monkeypatch.setattr(
            "app.extraction.chunk_manager.get_gemini_chat_model",
            lambda *a, **kw: _ChunkScriptedLLM(_quota_on_p2),
        )
        monkeypatch.setattr(
            "app.extraction.service.get_gemini_chat_model",
            lambda *a, **kw: _ChunkScriptedLLM(_quota_on_p2),
        )

        res1 = await execute_persistent_document_extraction(
            db,
            project_id=pid,
            owner_id=owner.id,
            document=doc,
            task_type="beam_reinforcement_detail",
            extractor=GeminiLangChainExtractor(),
        )
        await db.commit()

        assert res1.total_chunks >= 3
        assert res1.successful_chunks == 1
        assert res1.blocked_by_quota_chunks >= 2
        assert res1.ai_status == "partial"
        assert res1.document_status == "partial"
        # Page 3 was short-circuited without hitting API once quota exhausted on Page 2
        assert "p3" not in called_pages

        # CAD gate MUST block readiness while extraction chunks remain incomplete/blocked
        elig_blocked = await check_member_cad_eligibility(
            db,
            project_id=pid,
            owner_id=owner.id,
            member_id="B1",
            drawing_type="beam_reinforcement_detail",
        )
        assert elig_blocked["eligible"] is False
        assert elig_blocked["eligibility_code"] == "EXTRACTION_INCOMPLETE"

        # Run 2: Retry failed chunks -> Page 1 MUST NOT be called again!
        called_pages.clear()

        async def _all_ok(prompt_str: str):
            if "[Page 1]" in prompt_str:
                called_pages.append("p1")
            elif "[Page 2]" in prompt_str:
                called_pages.append("p2")
            else:
                called_pages.append("p3")
            return GeminiLLMExtractionPayload(
                detected_document_type="beam_column_detail",
                drawing_number="STR-B1",
                revision="01",
                summary="Recovered chunk",
                items=[
                    ExtractedFieldItem(
                        member_id="B1",
                        member_type="beam",
                        field_name="span" if "[Page 3]" in prompt_str else "concrete_grade",
                        field_value="6000" if "[Page 3]" in prompt_str else "M30",
                        unit="mm" if "[Page 3]" in prompt_str else None,
                        source_reference="beam_multi_page.pdf#page=2",
                        original_text="Recovered",
                    )
                ],
            )

        monkeypatch.setattr(
            "app.extraction.chunk_manager.get_gemini_chat_model",
            lambda *a, **kw: _ChunkScriptedLLM(_all_ok),
        )
        monkeypatch.setattr(
            "app.extraction.service.get_gemini_chat_model",
            lambda *a, **kw: _ChunkScriptedLLM(_all_ok),
        )

    # Ensure the FastAPI retry endpoint uses GeminiLangChainExtractor instead of conftest's fallback stub
    monkeypatch.setitem(
        test_client._transport.app.dependency_overrides,
        get_extractor_dep,
        lambda: GeminiLangChainExtractor(),
    )

    # Call the HTTP retry-failed-chunks endpoint
    retry_resp = await test_client.post(
        f"/api/v1/projects/{pid}/documents/{doc_id}/retry-failed-chunks?task_type=beam_reinforcement_detail",
        headers=headers,
    )
    assert retry_resp.status_code == 200, retry_resp.text
    retry_data = retry_resp.json()
    assert retry_data["retried_chunks"] >= 2
    assert retry_data["ai_status"] == "succeeded"
    assert "p1" not in called_pages
    assert "p2" in called_pages and "p3" in called_pages

    # Chunk list endpoint returns succeeded status for all chunks
    chunks_resp = await test_client.get(
        f"/api/v1/projects/{pid}/extraction-chunks?document_id={doc_id}",
        headers=headers,
    )
    assert chunks_resp.status_code == 200
    chunk_rows = chunks_resp.json()["items"]
    assert len(chunk_rows) >= 3
    assert all(c["status"] == "succeeded" for c in chunk_rows)

    async with session_factory() as db:
        owner = await db.scalar(select(User).where(User.email == "chunk_pe@struct.io"))
        doc = await db.get(Document, doc_id)
        assert owner is not None and doc is not None
        # EXTRACTION_INCOMPLETE block is lifted once all chunks succeed, though newly extracted AI fields start unverified
        elig_after_retry = await check_member_cad_eligibility(
            db,
            project_id=pid,
            owner_id=owner.id,
            member_id="B1",
            drawing_type="beam_reinforcement_detail",
        )
        assert elig_after_retry["eligibility_code"] == "UNVERIFIED_DATA"

        # Engineer verifies newly extracted AI records -> now CAD gate unblocks to CAD_READY
        unverified_recs = (
            await db.scalars(
                select(ExtractedRecord).where(
                    ExtractedRecord.project_id == pid,
                    ExtractedRecord.owner_id == owner.id,
                    ExtractedRecord.verification_status == "unverified",
                )
            )
        ).all()
        for r in unverified_recs:
            r.verification_status = "verified"
        await db.commit()

        elig_ok = await check_member_cad_eligibility(
            db,
            project_id=pid,
            owner_id=owner.id,
            member_id="B1",
            drawing_type="beam_reinforcement_detail",
        )
        assert elig_ok["eligible"] is True
        assert elig_ok["status"] == "CAD_READY"

        # Content hash invalidation: changing Page 2 invalidates ONLY Chunk 1 (keeps Chunk 0 & 2 cached!)
        called_pages.clear()
        doc.extracted_text = f"{page1}\n\n[Page 2]\n{'BEAM B1 updated cover 35 mm. ' * 60}\n\n{page3}"
        res3 = await execute_persistent_document_extraction(
            db,
            project_id=pid,
            owner_id=owner.id,
            document=doc,
            task_type="beam_reinforcement_detail",
            extractor=GeminiLangChainExtractor(),
        )
        assert res3.ai_status == "succeeded"
        assert called_pages == ["p2"]

        # Prompt version bump invalidates all chunks cleanly for controlled reprocessing
        called_pages.clear()
        monkeypatch.setattr(get_settings(), "EXTRACTION_PROMPT_VERSION", "v99.0")
        res4 = await execute_persistent_document_extraction(
            db,
            project_id=pid,
            owner_id=owner.id,
            document=doc,
            task_type="beam_reinforcement_detail",
            extractor=GeminiLangChainExtractor(),
        )
        assert res4.ai_status == "succeeded"
        assert len(called_pages) >= 3


def test_dxf_entity_handles_blocks_and_sdi_malformed_handling(tmp_path: Path):
    # 1. DXF with TEXT, MTEXT, DIMENSION, block definition, and INSERT attributes
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 4
    blk = doc.blocks.new(name="BEAM_TAG")
    blk.add_text("B2-350X700", dxfattribs={"layer": "ANNO", "insert": (0, 0)})
    blk.add_attdef("MEMBER", (0, -20))
    blk.add_attdef("WIDTH", (0, -40))
    blk.add_attdef("DEPTH", (0, -60))

    msp = doc.modelspace()
    msp.add_text("B1 300x600", dxfattribs={"layer": "STR_TEXT", "insert": (10, 10)})
    msp.add_mtext("Clear Cover 30 mm", dxfattribs={"layer": "NOTES", "insert": (10, 40)})
    msp.add_aligned_dim(p1=(0, 0), p2=(300, 0), distance=40, dxfattribs={"layer": "DIMS"}).render()
    msp.add_blockref("BEAM_TAG", (100, 100), dxfattribs={"layer": "TAGS"}).add_auto_attribs(
        {"MEMBER": "B2", "WIDTH": "350", "DEPTH": "700"}
    )

    dxf_path = tmp_path / "beam_detail.dxf"
    doc.saveas(dxf_path)
    dxf_res = DXFProcessor().process(dxf_path, "beam_detail.dxf")
    assert dxf_res.processing_status == "parsed"
    assert dxf_res.metadata["units_label"] == "mm"
    assert "#handle=" in dxf_res.extracted_text
    assert "[BLKDEF:BEAM_TAG#" in dxf_res.extracted_text
    assert any(
        c.member_id == "B2"
        and c.field_name == "width"
        and c.field_value == "350"
        and c.extraction_method == "ezdxf_entity_extraction"
        and "#block=BEAM_TAG#handle=" in c.source_reference
        for c in dxf_res.structured_candidates
    )

    # 2. Malformed & unsupported SDI handling
    bin_sdi = tmp_path / "corrupt.sdi"
    bin_sdi.write_bytes(b"\x00\x01\x02BINARY")
    bin_res = SDIProcessor().process(bin_sdi, "corrupt.sdi")
    assert bin_res.processing_status == "failed"
    assert bin_res.support_level == "unsupported"

    unk_sdi = tmp_path / "unknown.sdi"
    unk_sdi.write_text("[CUSTOM:ABC]\n[FOO:123]\n", encoding="utf-8")
    unk_res = SDIProcessor().process(unk_sdi, "unknown.sdi")
    assert unk_res.processing_status == "failed"
    assert "unsupported" in (unk_res.warnings[0] if unk_res.warnings else "").lower()

    partial_sdi = tmp_path / "partial.sdi"
    partial_sdi.write_text(
        '[FHSYS:"CADS RC"]\n[MHMEM:"BEAM-B1"]\n[LDDAT:1,1,01,T20,1,4,4,4200,11]\n[LDDAT:bad,short]\n',
        encoding="utf-8",
    )
    partial_res = SDIProcessor().process(partial_sdi, "partial.sdi")
    assert partial_res.processing_status == "partial_support"
    assert partial_res.metadata["malformed_rows_count"] == 1
    assert any(c.member_id == "B1" and c.field_name == "cut_length" for c in partial_res.structured_candidates)


def test_borderless_pdf_schedule_and_image_coverage_ocr_trigger(tmp_path: Path):
    # 1. Borderless schedule PDF (text grid without line borders)
    b_doc = pymupdf.open()
    page = b_doc.new_page()
    headers = ["MEMBER", "WIDTH", "DEPTH", "COVER", "CONCRETE"]
    row1 = ["B1", "300", "600", "30", "M30"]
    row2 = ["B2", "350", "650", "35", "M35"]
    xs = [50, 140, 220, 300, 380]
    for r_idx, row in enumerate([headers, row1, row2]):
        y = 80 + r_idx * 24
        for x, val in zip(xs, row):
            page.insert_text((x, y), val, fontsize=10)
    b_path = tmp_path / "borderless.pdf"
    b_doc.save(b_path)

    b_res = PDFProcessor().process(b_path, "borderless.pdf")
    assert b_res.metadata["tables_detected"] >= 1
    assert b_res.metadata["borderless_tables_detected"] >= 1
    assert any(c.member_id == "B1" and c.field_name == "width" and c.field_value == "300" for c in b_res.structured_candidates)

    # 2. Digital title-block text (>40 chars!) + large raster image (>=35% area) MUST still trigger OCR
    s_doc = pymupdf.open()
    spage = s_doc.new_page()
    spage.insert_text((40, 30), "PROJECT: TEST STRUCTURAL DRAWING SHEET S-101 REV A SCALE 1:50", fontsize=8)
    img = Image.new("RGB", (500, 600), color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    spage.insert_image(pymupdf.Rect(40, 60, 540, 740), stream=buf.getvalue())
    s_path = tmp_path / "title_plus_scan.pdf"
    s_doc.save(s_path)

    ocr = _WatermarkOCR()
    s_res = PDFProcessor(ocr_provider=ocr).process(s_path, "title_plus_scan.pdf")
    assert len(ocr.calls) == 1
    assert s_res.metadata["ocr_used"] is True
    assert "high_image_coverage" in s_res.metadata["ocr_trigger_reasons"]["1"]
