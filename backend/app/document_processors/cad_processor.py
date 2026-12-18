from pathlib import Path

import ezdxf

from app.document_processors.base import (
    DocumentChunkPayload,
    DocumentProcessor,
    ParsedDocumentResult,
)


class DXFProcessor(DocumentProcessor):
    def process(self, file_path: Path, filename: str) -> ParsedDocumentResult:
        doc = ezdxf.readfile(str(file_path))
        msp = doc.modelspace()

        layers = [layer.dxf.name for layer in doc.layers]
        blocks = [block.name for block in doc.blocks if not block.name.startswith("*")]
        text_items: list[str] = []
        entity_counts: dict[str, int] = {}

        for entity in msp:
            etype = entity.dxftype()
            entity_counts[etype] = entity_counts.get(etype, 0) + 1
            if etype == "TEXT":
                txt = (entity.dxf.text or "").strip()
                if txt:
                    text_items.append(f"[{entity.dxf.layer}] {txt}")
            elif etype == "MTEXT":
                txt = (entity.plain_text() or "").strip()
                if txt:
                    text_items.append(f"[{entity.dxf.layer}] {txt}")
            elif etype == "DIMENSION":
                txt = (getattr(entity.dxf, "text", "") or "").strip()
                if txt:
                    text_items.append(f"[DIM:{entity.dxf.layer}] {txt}")

        combined_text = "\n".join(text_items)
        chunks = (
            [DocumentChunkPayload(source_reference=f"{filename}#modelspace", content=combined_text)]
            if combined_text
            else []
        )
        return ParsedDocumentResult(
            parser_used="ezdxf",
            support_level="full",
            processing_status="parsed",
            category_hint="reference_cad",
            extracted_text=combined_text,
            chunks=chunks,
            metadata={
                "dxf_version": doc.dxfversion,
                "insunits": doc.header.get("$INSUNITS", 0),
                "layers": layers,
                "blocks": blocks,
                "entity_counts": entity_counts,
            },
        )


class DWGProcessor(DocumentProcessor):
    """Honest capability boundary for proprietary binary AutoCAD .dwg files."""

    DWG_VERSION_MAP = {
        b"AC1015": "AutoCAD 2000",
        b"AC1018": "AutoCAD 2004",
        b"AC1021": "AutoCAD 2007",
        b"AC1024": "AutoCAD 2010",
        b"AC1027": "AutoCAD 2013",
        b"AC1032": "AutoCAD 2018+",
    }

    def process(self, file_path: Path, filename: str) -> ParsedDocumentResult:
        with file_path.open("rb") as f:
            header = f.read(6)
        dwg_version = self.DWG_VERSION_MAP.get(header, "Unknown/Non-standard DWG binary")
        return ParsedDocumentResult(
            parser_used="dwg_header_inspector",
            support_level="partial",
            processing_status="partial_support",
            category_hint="reference_cad",
            extracted_text="",
            metadata={
                "dwg_header": header.decode("ascii", errors="replace"),
                "detected_format": dwg_version,
                "conversion_required": True,
            },
            warnings=[
                "Binary .dwg entity extraction is not natively supported in pure Python. "
                "Export to .dxf (or connect the future AutoCAD .NET C# plugin / ODA Converter) for full entity parsing."
            ],
        )
