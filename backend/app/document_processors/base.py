import shutil
import subprocess
import tempfile
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field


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

    @abstractmethod
    def is_available(self) -> bool:
        ...

    @abstractmethod
    def extract_text(self, image_bytes: bytes, source_label: str) -> str:
        ...


class UnavailableOCRProvider(OCRProvider):
    """Default honest OCR provider when no local OCR binary or vision pass is enabled."""

    def is_available(self) -> bool:
        return False

    def extract_text(self, image_bytes: bytes, source_label: str) -> str:
        return ""


class TesseractOCRProvider(OCRProvider):
    """Modular OCR provider backed by system tesseract binary when installed."""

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


class DocumentProcessor(ABC):
    """Base contract for format-specific engineering document processors."""

    @abstractmethod
    def process(self, file_path: Path, filename: str) -> ParsedDocumentResult:
        ...
