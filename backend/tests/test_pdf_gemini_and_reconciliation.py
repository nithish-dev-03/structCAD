import io
from pathlib import Path

import pymupdf
import pytest
from langchain_core.runnables import Runnable
from PIL import Image
from pydantic import ValidationError
from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import get_session_factory
from app.document_processors.base import OCRProvider
from app.document_processors.classifier import HeuristicDocumentClassifier
from app.document_processors.pdf_processor import PDFProcessor
from app.embeddings.vector_store import ProjectVectorStore
from app.extraction.reconciliation import reconcile_extractions
from app.extraction.schemas import (
    ExtractedFieldItem,
    GeminiLLMExtractionPayload,
    StructuredEngineeringExtraction,
)
from app.extraction.service import (
    GeminiLangChainExtractor,
    chunk_engineering_content,
)
from app.integrations.google_genai.client import AIConfigurationError, classify_gemini_exception
from app.models.engineering import ExtractedRecord
from app.models.project import Document, Project
from app.models.user import User
from app.models.workflow import ProcessingJob
from app.workflows.graph import StructuralWorkflowRunner
from tests.test_workflow_and_f1_e2e import MockEmbeddingProvider


class _DummyChain(Runnable):
    def __init__(self, handler):
        self._handler = handler

    def invoke(self, input, config=None, **kwargs):
        raise NotImplementedError

    async def ainvoke(self, input, config=None, **kwargs):
        # Extract variables/string from ChatPromptValue rendered by EXTRACTION_PROMPT
        text = input.to_string() if hasattr(input, "to_string") else str(input)
        filename = "doc.pdf"
        for line in text.splitlines():
            if line.startswith("Document Filename: "):
                filename = line.split("Document Filename: ", 1)[1].strip()
                break
        return await self._handler({"filename": filename, "content": text})


class _DummyLLM:
    def __init__(self, handler):
        self._handler = handler

    def with_structured_output(self, _schema):
        return _DummyChain(self._handler)


class _FakeOCR(OCRProvider):
    provider_id = "gemini_vision_ocr"

    def __init__(self, text_by_page: dict[str, str]):
        self.text_by_page = text_by_page
        self.calls: list[str] = []

    def is_available(self) -> bool:
        return True

    def extract_text(self, image_bytes: bytes, source_label: str) -> str:
        self.calls.append(source_label)
        return self.text_by_page.get(source_label, "BEAM B2 300x600 M30 T12@150")


def _draw_schedule_table_pdf(pages_rows: list[list[list[str]]]) -> bytes:
    """Create a real multi-page PDF with vector grid lines so PyMuPDF find_tables() detects tables."""
    doc = pymupdf.open()
    col_widths = [95, 65, 65, 70, 75, 70]
    row_h = 26
    x0 = 40
    y0 = 50
    for rows in pages_rows:
        page = doc.new_page()
        page.insert_text((x0, 32), "BEAM & BBS SCHEDULE - SHEET 1")
        total_w = sum(col_widths)
        total_h = row_h * len(rows)
        shape = page.new_shape()
        for r_i in range(len(rows) + 1):
            y = y0 + r_i * row_h
            shape.draw_line((x0, y), (x0 + total_w, y))
        x = x0
        for cw in col_widths:
            shape.draw_line((x, y0), (x, y0 + total_h))
            x += cw
        shape.draw_line((x0 + total_w, y0), (x0 + total_w, y0 + total_h))
        shape.finish(width=0.7)
        shape.commit()

        for r_i, row in enumerate(rows):
            x = x0
            for c_i, cell in enumerate(row):
                page.insert_text((x + 4, y0 + r_i * row_h + 16), cell, fontsize=8)
                x += col_widths[c_i]
    return doc.tobytes()


def _make_mixed_text_and_scanned_pdf() -> bytes:
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text((60, 72), "BEAM B1 300 x 600 mm Concrete Grade M30 Cover 30 mm")
    p2 = doc.new_page()
    img = Image.new("RGB", (200, 100), color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    p2.insert_image(pymupdf.Rect(50, 50, 250, 150), stream=buf.getvalue())
    return doc.tobytes()


def test_pdf_processor_extracts_multi_page_tables_and_mixed_ocr(tmp_path: Path):
    pdf_bytes = _draw_schedule_table_pdf(
        [
            [
                ["MEMBER", "BAR MARK NO.", "BAR Ø", "SHAPE CODE", "BAR LENGTH", "TOTAL NO.OF BARS"],
                ["BEAM-B1", "01", "T20", "11", "4200", "4"],
                ["", "02", "T10", "51", "1600", "24"],
            ],
            [
                ["MEMBER", "BAR MARK NO.", "BAR Ø", "SHAPE CODE", "BAR LENGTH", "TOTAL NO.OF BARS"],
                ["BEAM-B2", "03", "T16", "21", "3850", "6"],
            ],
        ]
    )
    sched_path = tmp_path / "beam_schedule.pdf"
    sched_path.write_bytes(pdf_bytes)

    res = PDFProcessor().process(sched_path, "beam_schedule.pdf")
    assert res.processing_status == "parsed"
    assert res.parser_used == "pymupdf+tables"
    assert res.metadata["pages_processed"] == 2
    assert res.metadata["tables_detected"] >= 2
    assert res.metadata["tables_processed"] >= 2
    assert "[Structured Tables]" in res.extracted_text
    assert "| MEMBER | BAR MARK NO. |" in res.extracted_text

    b1_marks = [c.field_value for c in res.structured_candidates if c.member_id == "B1" and c.field_name == "bar_mark"]
    assert b1_marks == ["01", "02"]
    assert all(c.extraction_method == "deterministic_table_extraction" for c in res.structured_candidates)

    mixed_path = tmp_path / "mixed_scan.pdf"
    mixed_path.write_bytes(_make_mixed_text_and_scanned_pdf())
    ocr = _FakeOCR({"mixed_scan.pdf#page-2": "BEAM B2 350 x 650 mm T16 @ 150"})
    mixed_res = PDFProcessor(ocr_provider=ocr).process(mixed_path, "mixed_scan.pdf")
    assert mixed_res.parser_used == "pymupdf+ocr"
    assert mixed_res.metadata["scanned_pages"] == [2]
    assert mixed_res.metadata["ocr_pages"] == [2]
    assert mixed_res.metadata["ocr_status"] == "completed"
    assert "[Page 1]" in mixed_res.extracted_text
    assert "[Page 2 (OCR: gemini_vision_ocr)]" in mixed_res.extracted_text
    assert len(ocr.calls) == 1


def test_chunk_engineering_content_preserves_table_headers_across_splits():
    header = "[Table 1 | Page 1 | sched.pdf]\n| MEMBER | WIDTH | DEPTH | TOP REINF | BOT REINF |\n| --- | --- | --- | --- | --- |"
    rows = [f"| B{i} | 300 | 600 | 4T20 | 4T20 |" for i in range(1, 180)]
    doc = "[Page 1]\nDrawing No: STR-B-101 Rev: 02\n\n" + header + "\n" + "\n".join(rows)
    chunks = chunk_engineering_content(doc, filename="sched.pdf", max_chars=2200)
    assert len(chunks) >= 2
    assert all("STR-B-101" in c["section_context"] for c in chunks)
    # Table header repeated cleanly on continuation chunk
    assert "| MEMBER | WIDTH | DEPTH | TOP REINF | BOT REINF |" in chunks[1]["content"]
    assert "B179" in chunks[-1]["content"]


@pytest.mark.asyncio
async def test_gemini_extraction_success_empty_retries_and_error_handling(monkeypatch):
    # 1. Valid Gemini extraction where regex finds nothing is preserved intact
    async def _ok_handler(payload):
        return GeminiLLMExtractionPayload(
            detected_document_type="beam_column_detail",
            drawing_number="E18-554",
            revision="01",
            summary="Tabular beam reinforcement schedule extracted cleanly.",
            items=[
                ExtractedFieldItem(
                    member_id="B1",
                    member_type="beam",
                    field_name="width",
                    field_value="300",
                    unit="mm",
                    source_reference=f"{payload['filename']}#page=1#table=1",
                    original_text="B1 | 300 / 600 | 4T20 | 2L-T10@150",
                    confidence=0.93,
                ),
                ExtractedFieldItem(
                    member_id="B1",
                    member_type="beam",
                    field_name="stirrup_spacing",
                    field_value="150",
                    unit="mm",
                    source_reference=f"{payload['filename']}#page=1#table=1",
                    original_text="2L-T10@150",
                    confidence=0.91,
                ),
            ],
            missing_fields=["span"],
        )

    monkeypatch.setattr("app.extraction.service.get_gemini_chat_model", lambda *a, **kw: _DummyLLM(_ok_handler))
    res_ok = await GeminiLangChainExtractor().extract(
        filename="tabular_no_regex.pdf",
        content="Beam schedule sheet one without keyword colons",
        task_type="beam_reinforcement_detail",
    )
    assert res_ok.ai_status == "succeeded"
    assert res_ok.fallback_used is False
    assert res_ok.extraction_method == "gemini_structured_extraction"
    assert len(res_ok.items) == 2
    assert all(i.extraction_method == "gemini_structured_extraction" for i in res_ok.items)

    # 2. Gemini returns empty result cleanly (never overwritten by "No explicit regex..." message)
    async def _empty_handler(_payload):
        return GeminiLLMExtractionPayload(
            detected_document_type="specification",
            summary="General legend sheet without member dimensions.",
            items=[],
        )

    monkeypatch.setattr("app.extraction.service.get_gemini_chat_model", lambda *a, **kw: _DummyLLM(_empty_handler))
    res_empty = await GeminiLangChainExtractor().extract(
        filename="notes.pdf",
        content="General structural workmanship notes.",
        task_type="beam_reinforcement_detail",
    )
    assert res_empty.ai_status == "succeeded"
    assert "General legend sheet" in (res_empty.summary or "")
    assert "No explicit regex-matched" not in (res_empty.summary or "")

    # 3. Retryable 429 transient error succeeds on retry 2
    attempts = 0

    async def _retry_then_ok(payload):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("429 ResourceExhausted: rate limit")
        return await _ok_handler(payload)

    monkeypatch.setattr(get_settings(), "GEMINI_MAX_RETRIES", 2)
    monkeypatch.setattr("app.extraction.service.get_gemini_chat_model", lambda *a, **kw: _DummyLLM(_retry_then_ok))
    res_retry = await GeminiLangChainExtractor().extract(
        filename="retry.pdf",
        content="Beam B1 tabular text",
        task_type="beam_reinforcement_detail",
    )
    assert attempts == 2
    assert res_retry.ai_status == "succeeded"
    assert len(res_retry.items) == 2

    # 4. Permanent auth failure -> 0 retries, key redacted, honest deterministic fallback
    auth_calls = 0

    async def _auth_fail(_payload):
        nonlocal auth_calls
        auth_calls += 1
        raise RuntimeError("401 UNAUTHENTICATED: API key AIzaSySecretKey123456 is invalid")

    monkeypatch.setattr("app.extraction.service.get_gemini_chat_model", lambda *a, **kw: _DummyLLM(_auth_fail))
    res_auth = await GeminiLangChainExtractor().extract(
        filename="auth_fail.pdf",
        content="B1 300x600mm",
        task_type="beam_reinforcement_detail",
    )
    assert auth_calls == 1
    assert res_auth.ai_status == "failed"
    assert res_auth.error_category == "auth_error"
    assert "AIzaSySecretKey123456" not in (res_auth.failure_reason or "")
    assert res_auth.fallback_used is True
    assert all(i.extraction_method != "gemini_structured_extraction" for i in res_auth.items)

    # 5. Quota exceeded & Pydantic validation error & Timeout & Not Configured
    async def _quota_fail(_payload):
        raise RuntimeError("Quota exceeded for metric")

    monkeypatch.setattr("app.extraction.service.get_gemini_chat_model", lambda *a, **kw: _DummyLLM(_quota_fail))
    res_quota = await GeminiLangChainExtractor().extract(filename="q.pdf", content="B1: Width 300 mm", task_type="beam_reinforcement_detail")
    assert res_quota.error_category == "quota_exceeded"
    assert res_quota.extraction_method == "deterministic_regex_extraction"

    async def _validation_fail(_payload):
        GeminiLLMExtractionPayload.model_validate({"items": [{"confidence": "not-a-float"}]})

    monkeypatch.setattr("app.extraction.service.get_gemini_chat_model", lambda *a, **kw: _DummyLLM(_validation_fail))
    res_val = await GeminiLangChainExtractor().extract(filename="v.pdf", content="B1: Width 300 mm", task_type="beam_reinforcement_detail")
    assert res_val.error_category == "validation_error"

    async def _timeout_fail(_payload):
        raise TimeoutError("DeadlineExceeded")

    monkeypatch.setattr(get_settings(), "GEMINI_MAX_RETRIES", 1)
    monkeypatch.setattr("app.extraction.service.get_gemini_chat_model", lambda *a, **kw: _DummyLLM(_timeout_fail))
    res_to = await GeminiLangChainExtractor().extract(filename="t.pdf", content="B1: Width 300 mm", task_type="beam_reinforcement_detail")
    assert res_to.error_category == "timeout"

    def _not_cfg(*_a, **_kw):
        raise AIConfigurationError("GOOGLE_API_KEY missing")

    monkeypatch.setattr("app.extraction.service.get_gemini_chat_model", _not_cfg)
    res_nc = await GeminiLangChainExtractor().extract(filename="nc.pdf", content="B1: Width 300 mm", task_type="beam_reinforcement_detail")
    assert res_nc.ai_status == "unavailable"
    assert res_nc.error_category == "not_configured"
    cat, retryable, _ = classify_gemini_exception(ValidationError.from_exception_data("x", []))
    assert cat == "validation_error" and retryable is False


def test_ai_and_deterministic_reconciliation_merges_agreements_and_preserves_conflicts():
    ai_items = [
        ExtractedFieldItem(
            member_id="B1",
            member_type="beam",
            field_name="width",
            field_value="0.3",
            unit="m",
            source_reference="beam.pdf#page=1",
            original_text="B1 width 0.3 m",
            extraction_method="gemini_structured_extraction",
            confidence=0.9,
        ),
        ExtractedFieldItem(
            member_id="B1",
            member_type="beam",
            field_name="depth",
            field_value="600",
            unit="mm",
            source_reference="beam.pdf#page=1",
            original_text="B1 depth 600 mm",
            extraction_method="gemini_structured_extraction",
            confidence=0.9,
        ),
    ]
    det_items = [
        ExtractedFieldItem(
            member_id="B1",
            member_type="beam",
            field_name="width",
            field_value="300",
            unit="mm",
            source_reference="beam.pdf#line=4",
            original_text="B1: Width 300 mm",
            extraction_method="deterministic_regex_extraction",
            confidence=0.92,
        ),
        ExtractedFieldItem(
            member_id="B1",
            member_type="beam",
            field_name="depth",
            field_value="650",
            unit="mm",
            source_reference="beam.pdf#line=5",
            original_text="B1: Depth 650 mm",
            extraction_method="deterministic_regex_extraction",
            confidence=0.92,
        ),
    ]
    outcome = reconcile_extractions(ai_items=ai_items, deterministic_items=det_items)
    assert outcome.reconciled_count == 1
    assert outcome.conflict_count == 1

    widths = [i for i in outcome.items if i.field_name == "width"]
    assert len(widths) == 1
    assert widths[0].extraction_method == "merged_extraction"
    assert "Reconciled:" in (widths[0].evidence_notes or "")

    depths = [i for i in outcome.items if i.field_name == "depth"]
    assert len(depths) == 2
    assert {d.field_value for d in depths} == {"600", "650"}
    assert {d.extraction_method for d in depths} == {
        "gemini_structured_extraction",
        "deterministic_regex_extraction",
    }


@pytest.mark.asyncio
async def test_workflow_preserves_gemini_provenance_diagnostics_and_no_duplicates_on_rerun(test_client, tmp_path):
    class _StubFallbackExtractor:
        async def extract(self, *, filename: str, content: str, task_type: str):
            if "fallback" in filename:
                return StructuredEngineeringExtraction(
                    detected_document_type="beam_column_detail",
                    summary="Deterministic fallback extracted B2 width.",
                    items=[
                        ExtractedFieldItem(
                            member_id="B2",
                            member_type="beam",
                            field_name="width",
                            field_value="300",
                            unit="mm",
                            source_reference=f"{filename}#line=1",
                            original_text="B2: Width 300 mm",
                            extraction_method="deterministic_regex_extraction",
                            confidence=0.92,
                        )
                    ],
                    extraction_method="deterministic_regex_extraction",
                    ai_status="unavailable",
                    deterministic_status="succeeded",
                    fallback_used=True,
                    failure_reason="GOOGLE_API_KEY missing",
                    error_category="not_configured",
                    deterministic_extracted_count=1,
                )
            return StructuredEngineeringExtraction(
                detected_document_type="beam_column_detail",
                summary="Gemini extracted B1 depth from tabular sheet.",
                items=[
                    ExtractedFieldItem(
                        member_id="B1",
                        member_type="beam",
                        field_name="depth",
                        field_value="600",
                        unit="mm",
                        source_reference=f"{filename}#page=1#table=1",
                        original_text="B1 | 600",
                        extraction_method="gemini_structured_extraction",
                        confidence=0.93,
                    )
                ],
                extraction_method="gemini_structured_extraction",
                ai_status="succeeded",
                deterministic_status="empty",
                fallback_used=False,
                ai_extracted_count=1,
            )

    session_factory = get_session_factory()
    async with session_factory() as db:
        u = User(email="prov_test@struct.io", hashed_password="x", full_name="Prov PE", role="engineer")
        db.add(u)
        await db.flush()
        p = Project(owner_id=u.id, name="Prov Proj", code="PRV-1")
        db.add(p)
        await db.flush()

        d_ai = Document(
            project_id=p.id,
            owner_id=u.id,
            filename="beam_ai_sched.pdf",
            file_extension=".pdf",
            mime_type="application/pdf",
            file_size_bytes=100,
            storage_key="missing_ai.pdf",
            sha256_hash="a1",
            category="beam_column_detail",
            processing_status="parsed",
            extracted_text="Beam B1 schedule",
            metadata_json={"pages_processed": 2, "tables_detected": 1, "tables_processed": 1, "ocr_status": "not_needed"},
        )
        d_det = Document(
            project_id=p.id,
            owner_id=u.id,
            filename="beam_fallback.pdf",
            file_extension=".pdf",
            mime_type="application/pdf",
            file_size_bytes=100,
            storage_key="missing_fb.pdf",
            sha256_hash="a2",
            category="beam_column_detail",
            processing_status="parsed",
            extracted_text="B2: Width 300 mm",
            metadata_json={"pages_processed": 1, "tables_detected": 0, "tables_processed": 0, "ocr_status": "not_needed"},
        )
        db.add_all([d_ai, d_det])
        await db.flush()

        job1 = ProcessingJob(project_id=p.id, owner_id=u.id, task_type="beam_reinforcement_detail", status="queued", logs=[])
        db.add(job1)
        await db.commit()

        runner = StructuralWorkflowRunner(
            db,
            extractor=_StubFallbackExtractor(),
            vector_store=ProjectVectorStore(provider=MockEmbeddingProvider()),
            document_classifier=HeuristicDocumentClassifier(),
        )
        res1 = await runner.run(job_id=job1.id, project_id=p.id, owner_id=u.id, task_type="beam_reinforcement_detail")
        assert res1.status == "waiting_for_review"

        insights = {ins["filename"]: ins for ins in (res1.result_summary or {}).get("ai_insights", [])}
        assert insights["beam_ai_sched.pdf"]["extraction_method"] == "gemini_structured_extraction"
        assert insights["beam_ai_sched.pdf"]["status_label"] == "AI extracted"
        assert insights["beam_ai_sched.pdf"]["tables_detected"] == 1
        assert insights["beam_fallback.pdf"]["extraction_method"] == "deterministic_regex_extraction"
        assert insights["beam_fallback.pdf"]["status_label"] == "Deterministic extracted"
        assert "GOOGLE_API_KEY missing" in (insights["beam_fallback.pdf"]["failure_reason"] or "")

        recs = (await db.scalars(select(ExtractedRecord).where(ExtractedRecord.project_id == p.id))).all()
        by_member = {r.member_id: r for r in recs}
        assert by_member["B1"].extraction_method == "gemini_structured_extraction"
        assert by_member["B2"].extraction_method == "deterministic_regex_extraction"

        # Rerun must be idempotent (no duplicate records)
        job2 = ProcessingJob(project_id=p.id, owner_id=u.id, task_type="beam_reinforcement_detail", status="queued", logs=[])
        db.add(job2)
        await db.commit()
        await runner.run(job_id=job2.id, project_id=p.id, owner_id=u.id, task_type="beam_reinforcement_detail")
        recs_after = (await db.scalars(select(ExtractedRecord).where(ExtractedRecord.project_id == p.id))).all()
        assert len(recs_after) == len(recs)


def test_real_sample_schedule_pdfs_if_present():
    sample_dir = Path(
        "/home/m269/Desktop/personal/autocad automation/SAMPLE/(101-A2-THE RETREAT STYLE-2) FOOTING & COLUMN STARTERS REINF. DETAILS"
    )
    sched = sample_dir / "AIBC-J241-SD-STR-E18-552-555_Schedule.pdf"
    if not sched.exists():
        pytest.skip("Real sample schedule PDF not present in this environment")
    parsed = PDFProcessor().process(sched, sched.name)
    assert parsed.metadata["tables_detected"] >= 12
    assert parsed.metadata["tables_processed"] >= 12
    assert len(parsed.structured_candidates) >= 400
    assert all(c.extraction_method == "deterministic_table_extraction" for c in parsed.structured_candidates)
