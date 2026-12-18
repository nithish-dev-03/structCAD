from pathlib import Path

from app.document_processors.base import (
    CompositeOCRProvider,
    DocumentProcessor,
    OCRProvider,
    ParsedDocumentResult,
)
from app.document_processors.cad_processor import DWGProcessor, DXFProcessor
from app.document_processors.classifier import classify_document
from app.document_processors.docx_image_processor import DocxProcessor, ImageProcessor
from app.document_processors.json_processor import JSONProcessor
from app.document_processors.pdf_processor import PDFProcessor
from app.document_processors.sdi_processor import SDIProcessor
from app.document_processors.spreadsheet_processor import CSVProcessor, ExcelProcessor


class ProcessorRegistry:
    """Maps validated file extensions to specialized document processors."""

    def __init__(self, ocr_provider: OCRProvider | None = None) -> None:
        effective_ocr = ocr_provider or CompositeOCRProvider()
        self._processors: dict[str, DocumentProcessor] = {
            ".pdf": PDFProcessor(ocr_provider=effective_ocr),
            ".xlsx": ExcelProcessor(),
            ".xls": ExcelProcessor(),
            ".csv": CSVProcessor(),
            ".json": JSONProcessor(),
            ".docx": DocxProcessor(),
            ".dxf": DXFProcessor(),
            ".dwg": DWGProcessor(),
            ".sdi": SDIProcessor(),
            ".png": ImageProcessor(ocr_provider=effective_ocr),
            ".jpg": ImageProcessor(ocr_provider=effective_ocr),
            ".jpeg": ImageProcessor(ocr_provider=effective_ocr),
        }

    def process_file(self, file_path: Path, filename: str) -> tuple[ParsedDocumentResult, str]:
        ext = Path(filename).suffix.lower()
        processor = self._processors.get(ext)
        if not processor:
            parsed = ParsedDocumentResult(
                parser_used="none",
                support_level="unsupported",
                processing_status="failed",
                warnings=[f"No processor registered for '{ext}'."],
            )
            return parsed, "other"

        try:
            parsed = processor.process(file_path, filename)
        except Exception as exc:
            parsed = ParsedDocumentResult(
                parser_used=processor.__class__.__name__,
                support_level="partial",
                processing_status="failed",
                warnings=[f"Parsing failed: {exc}"],
            )
        category = classify_document(filename, parsed)
        return parsed, category
