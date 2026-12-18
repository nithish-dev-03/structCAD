from pathlib import Path

import pymupdf

from app.document_processors.base import (
    DocumentChunkPayload,
    DocumentProcessor,
    OCRProvider,
    ParsedDocumentResult,
    UnavailableOCRProvider,
)


class PDFProcessor(DocumentProcessor):
    def __init__(self, ocr_provider: OCRProvider | None = None) -> None:
        self.ocr_provider = ocr_provider or UnavailableOCRProvider()

    def process(self, file_path: Path, filename: str) -> ParsedDocumentResult:
        chunks: list[DocumentChunkPayload] = []
        pages_text: list[str] = []
        scanned_pages: list[int] = []

        with pymupdf.open(file_path) as doc:
            page_count = len(doc)
            pdf_meta = dict(doc.metadata or {})
            for idx, page in enumerate(doc, start=1):
                text = (page.get_text("text") or "").strip()
                if len(text) < 20 and len(page.get_images()) > 0:
                    scanned_pages.append(idx)
                    if self.ocr_provider.is_available():
                        pix = page.get_pixmap(dpi=200)
                        ocr_text = self.ocr_provider.extract_text(
                            pix.tobytes("png"), f"{filename}#page-{idx}"
                        )
                        if ocr_text:
                            text = ocr_text
                if text:
                    pages_text.append(f"[Page {idx}]\n{text}")
                    chunks.append(
                        DocumentChunkPayload(
                            source_reference=f"{filename}#page={idx}",
                            content=text,
                        )
                    )

        warnings: list[str] = []
        status = "parsed"
        support_level = "full"
        ocr_pages: list[int] = []
        if scanned_pages and self.ocr_provider.is_available():
            ocr_pages = list(scanned_pages)
            warnings.append(
                f"Pages {ocr_pages} were extracted via OCR and must be verified by an engineer."
            )
        elif scanned_pages and not self.ocr_provider.is_available():
            warnings.append(
                f"Pages {scanned_pages} appear scanned/image-based and OCR provider is not configured."
            )
            if not pages_text:
                status = "ocr_required"
                support_level = "partial"
            else:
                status = "partial_support"
                support_level = "partial"

        return ParsedDocumentResult(
            parser_used="pymupdf+ocr" if ocr_pages else "pymupdf",
            support_level=support_level,
            processing_status=status,
            extracted_text="\n\n".join(pages_text),
            chunks=chunks,
            metadata={
                "page_count": page_count,
                "scanned_pages": scanned_pages,
                "ocr_pages": ocr_pages,
                "ocr_used": bool(ocr_pages),
                "pdf_metadata": {k: str(v) for k, v in pdf_meta.items() if v},
            },
            warnings=warnings,
        )
