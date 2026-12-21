import base64
import io
import logging
import shutil
import subprocess
import tempfile
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Literal

from PIL import Image
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


class DocumentChunkPayload(BaseModel):
    source_reference: str
    content: str


class CandidateExtraction(BaseModel):
    member_id: str | None = None
    member_type: str | None = None
    field_name: str
    field_value: str | None = None
    unit: str | None = None
    source_reference: str
    original_text: str | None = None
    extraction_method: str = "deterministic_parser"
    confidence: float = 1.0
    is_inferred: bool = False


class ParsedDocumentResult(BaseModel):
    parser_used: str
    support_level: Literal["full", "partial", "unsupported"]
    processing_status: Literal["parsed", "partial_support", "ocr_required", "failed"]
    category_hint: str = "unclassified"
    extracted_text: str = ""
    chunks: list[DocumentChunkPayload] = Field(default_factory=list)
    structured_candidates: list[CandidateExtraction] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


class OCRProvider(ABC):
    """Abstraction for OCR extraction on scanned PDFs and raster drawing images."""

    provider_id: str = "ocr"

    @abstractmethod
    def is_available(self) -> bool:
        ...

    @abstractmethod
    def extract_text(self, image_bytes: bytes, source_label: str) -> str:
        ...


class UnavailableOCRProvider(OCRProvider):
    """Default honest OCR provider when no local OCR binary or vision pass is enabled."""

    provider_id = "unavailable"

    def is_available(self) -> bool:
        return False

    def extract_text(self, image_bytes: bytes, source_label: str) -> str:
        return ""


class TesseractOCRProvider(OCRProvider):
    """Modular OCR provider backed by system tesseract binary when installed."""

    provider_id = "tesseract_ocr"

    def __init__(self) -> None:
        self._bin = shutil.which("tesseract")

    def is_available(self) -> bool:
        return bool(self._bin)

    def extract_text(self, image_bytes: bytes, source_label: str) -> str:
        if not self._bin or not image_bytes:
            return ""
        with tempfile.NamedTemporaryFile(suffix=".png") as tmp:
            tmp.write(image_bytes)
            tmp.flush()
            proc = subprocess.run(
                [self._bin, tmp.name, "stdout", "--psm", "6"],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            if proc.returncode != 0:
                return ""
            return proc.stdout.strip()


class GeminiVisionOCRProvider(OCRProvider):
    """Modular multimodal OCR provider using configured Google Gemini vision model.

    Strictly transcribes visible text, dimensions, bar callouts, and schedules verbatim
    without inventing missing or illegible engineering values.
    """

    provider_id = "gemini_vision_ocr"

    @staticmethod
    def _detect_mime_type(image_bytes: bytes, source_label: str) -> str:
        try:
            with Image.open(io.BytesIO(image_bytes)) as img:
                fmt = (img.format or "").upper()
                if fmt == "PNG":
                    return "image/png"
                if fmt in {"JPEG", "JPG"}:
                    return "image/jpeg"
                if fmt == "WEBP":
                    return "image/webp"
        except Exception:
            pass
        suffix = Path(source_label).suffix.lower()
        if suffix in {".jpg", ".jpeg"}:
            return "image/jpeg"
        return "image/png"

    @staticmethod
    def _coerce_response_text(content: Any) -> str:
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            parts: list[str] = []
            for item in content:
                if isinstance(item, str):
                    parts.append(item)
                elif isinstance(item, dict) and isinstance(item.get("text"), str):
                    parts.append(item["text"])
            return "\n".join(p.strip() for p in parts if p.strip()).strip()
        return str(content or "").strip()

    def is_available(self) -> bool:
        from app.core.config import get_settings

        cfg = get_settings()
        return bool(cfg.GOOGLE_API_KEY and cfg.GOOGLE_MODEL)

    def extract_text(self, image_bytes: bytes, source_label: str) -> str:
        if not image_bytes or not self.is_available():
            return ""
        try:
            from langchain_core.messages import HumanMessage

            from app.integrations.google_genai.client import get_gemini_chat_model

            mime_type = self._detect_mime_type(image_bytes, source_label)
            b64_data = base64.b64encode(image_bytes).decode("ascii")
            model = get_gemini_chat_model()
            prompt = (
                f"Perform literal verbatim OCR on this structural engineering document or drawing "
                f"image ({source_label}). Transcribe all clearly visible titles, member IDs, "
                f"dimensions, rebar marks, bar diameters, spacing notes, schedules, table cells, "
                f"and general notes exactly as printed. Preserve table rows cleanly using plain text. "
                f"CRITICAL ENGINEERING RULE: Never guess, infer, or invent blurred, occluded, or "
                f"missing numbers or text; omit unreadable text or mark it [unreadable]. "
                f"Return plain text transcription only."
            )
            message = HumanMessage(
                content=[
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime_type};base64,{b64_data}"},
                    },
                ]
            )
            response = model.invoke([message])
            return self._coerce_response_text(getattr(response, "content", ""))
        except Exception as exc:
            logger.warning("Gemini Vision OCR failed for %s: %s", source_label, exc)
            return ""


class CompositeOCRProvider(OCRProvider):
    """Tries local deterministic OCR first, then configured multimodal Gemini Vision OCR."""

    provider_id = "composite_ocr"

    def __init__(self, providers: list[OCRProvider] | None = None) -> None:
        self._providers = (
            providers
            if providers is not None
            else [TesseractOCRProvider(), GeminiVisionOCRProvider()]
        )
        self.last_provider_id: str = "unavailable"

    def is_available(self) -> bool:
        return any(provider.is_available() for provider in self._providers)

    def extract_text(self, image_bytes: bytes, source_label: str) -> str:
        self.last_provider_id = "unavailable"
        for provider in self._providers:
            if not provider.is_available():
                continue
            text = provider.extract_text(image_bytes, source_label).strip()
            if text:
                self.last_provider_id = getattr(
                    provider,
                    "last_provider_id",
                    getattr(provider, "provider_id", provider.__class__.__name__.lower()),
                )
                return text
        return ""


class DocumentProcessor(ABC):
    """Base contract for format-specific engineering document processors."""

    @abstractmethod
    def process(self, file_path: Path, filename: str) -> ParsedDocumentResult:
        ...
