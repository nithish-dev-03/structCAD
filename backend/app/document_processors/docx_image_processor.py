from pathlib import Path

from docx import Document as DocxDocument
from PIL import Image

from app.document_processors.base import (
    DocumentChunkPayload,
    DocumentProcessor,
    OCRProvider,
    ParsedDocumentResult,
    UnavailableOCRProvider,
)


class DocxProcessor(DocumentProcessor):
    def process(self, file_path: Path, filename: str) -> ParsedDocumentResult:
        doc = DocxDocument(str(file_path))
        paragraphs = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        table_texts: list[str] = []
        chunks: list[DocumentChunkPayload] = []

        if paragraphs:
            para_block = "\n".join(paragraphs)
            chunks.append(
                DocumentChunkPayload(
                    source_reference=f"{filename}#paragraphs",
                    content=para_block,
                )
            )

        for idx, table in enumerate(doc.tables, start=1):
            rows_str = []
            for row in table.rows:
                rows_str.append(" | ".join(cell.text.strip() for cell in row.cells))
            t_text = "\n".join(rows_str)
            if t_text:
                table_texts.append(f"[Table {idx}]\n{t_text}")
                chunks.append(
                    DocumentChunkPayload(
                        source_reference=f"{filename}#table={idx}",
                        content=t_text,
                    )
                )

        combined = "\n\n".join([*paragraphs, *table_texts])
        return ParsedDocumentResult(
            parser_used="python_docx",
            support_level="full",
            processing_status="parsed",
            category_hint="specification",
            extracted_text=combined,
            chunks=chunks,
            metadata={"paragraph_count": len(paragraphs), "table_count": len(doc.tables)},
        )


class ImageProcessor(DocumentProcessor):
    def __init__(self, ocr_provider: OCRProvider | None = None) -> None:
        self.ocr_provider = ocr_provider or UnavailableOCRProvider()

    def process(self, file_path: Path, filename: str) -> ParsedDocumentResult:
        with Image.open(file_path) as img:
            width, height = img.size
            img_format = img.format
            mode = img.mode

        if self.ocr_provider.is_available():
            text = self.ocr_provider.extract_text(file_path.read_bytes(), filename)
            return ParsedDocumentResult(
                parser_used="pillow+ocr",
                support_level="full" if text else "partial",
                processing_status="parsed" if text else "ocr_required",
                extracted_text=text,
                chunks=(
                    [DocumentChunkPayload(source_reference=f"{filename}#ocr", content=text)]
                    if text
                    else []
                ),
                metadata={
                    "width": width,
                    "height": height,
                    "format": img_format,
                    "mode": mode,
                    "ocr_used": bool(text),
                    "ocr_attempted": True,
                },
                warnings=(
                    ["Text extracted via OCR/Vision; verify dimensions and labels before CAD generation."]
                    if text
                    else [
                        "OCR/Vision extraction was attempted but returned no readable text (or vision service was unavailable). Retry parsing or verify manually."
                    ]
                ),
            )

        return ParsedDocumentResult(
            parser_used="pillow_metadata_only",
            support_level="partial",
            processing_status="ocr_required",
            extracted_text="",
            metadata={"width": width, "height": height, "format": img_format, "mode": mode},
            warnings=[
                "Raster drawing image detected. OCR or multimodal vision extraction is required to read dimensions."
            ],
        )
