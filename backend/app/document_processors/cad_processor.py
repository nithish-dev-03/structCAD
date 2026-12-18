from pathlib import Path
from typing import Any

import ezdxf

from app.document_processors.base import (
    DocumentChunkPayload,
    DocumentProcessor,
    ParsedDocumentResult,
)

INSUNITS_MAP = {
    0: "unitless",
    1: "inches",
    2: "feet",
    4: "mm",
    5: "cm",
    6: "m",
}


class DXFProcessor(DocumentProcessor):
    """Comprehensive DXF reader extracting annotations, geometry, blocks, attributes, and extents."""

    def process(self, file_path: Path, filename: str) -> ParsedDocumentResult:
        doc = ezdxf.readfile(str(file_path))
        msp = doc.modelspace()

        layers = [layer.dxf.name for layer in doc.layers]
        blocks = [block.name for block in doc.blocks if not block.name.startswith("*")]
        text_items: list[str] = []
        geometry_summaries: list[str] = []
        entity_counts: dict[str, int] = {}
        layer_entity_counts: dict[str, int] = {}
        xs: list[float] = []
        ys: list[float] = []

        def _track_pt(x: float, y: float) -> None:
            xs.append(float(x))
            ys.append(float(y))

        for entity in msp:
            etype = entity.dxftype()
            layer_name = getattr(entity.dxf, "layer", "0")
            entity_counts[etype] = entity_counts.get(etype, 0) + 1
            layer_entity_counts[layer_name] = layer_entity_counts.get(layer_name, 0) + 1

            if etype == "TEXT":
                txt = (entity.dxf.text or "").strip()
                ins = getattr(entity.dxf, "insert", None)
                if ins is not None:
                    _track_pt(ins.x, ins.y)
                if txt:
                    text_items.append(f"[{layer_name}] {txt}")
            elif etype == "MTEXT":
                txt = (entity.plain_text() or "").strip()
                ins = getattr(entity.dxf, "insert", None)
                if ins is not None:
                    _track_pt(ins.x, ins.y)
                if txt:
                    text_items.append(f"[{layer_name}] {txt}")
            elif etype == "DIMENSION":
                txt = (getattr(entity.dxf, "text", "") or "").strip()
                meas = getattr(entity.dxf, "actual_measurement", None)
                if txt or meas is not None:
                    label = txt or f"{round(float(meas), 2)}"
                    text_items.append(f"[DIM:{layer_name}] {label}")
            elif etype == "LINE":
                s = entity.dxf.start
                e = entity.dxf.end
                _track_pt(s.x, s.y)
                _track_pt(e.x, e.y)
                if len(geometry_summaries) < 40:
                    geometry_summaries.append(
                        f"LINE[{layer_name}] ({round(s.x, 1)},{round(s.y, 1)})->({round(e.x, 1)},{round(e.y, 1)})"
                    )
            elif etype == "LWPOLYLINE":
                pts = list(entity.get_points("xy"))
                for px, py in pts:
                    _track_pt(px, py)
                if len(geometry_summaries) < 40:
                    geometry_summaries.append(
                        f"LWPOLYLINE[{layer_name}] vertices={len(pts)} closed={bool(entity.closed)}"
                    )
            elif etype == "POLYLINE":
                pts = [(v.dxf.location.x, v.dxf.location.y) for v in entity.vertices]
                for px, py in pts:
                    _track_pt(px, py)
                if len(geometry_summaries) < 40:
                    geometry_summaries.append(f"POLYLINE[{layer_name}] vertices={len(pts)}")
            elif etype in {"CIRCLE", "ARC"}:
                c = entity.dxf.center
                r = float(entity.dxf.radius)
                _track_pt(c.x - r, c.y - r)
                _track_pt(c.x + r, c.y + r)
                if len(geometry_summaries) < 40:
                    geometry_summaries.append(
                        f"{etype}[{layer_name}] center=({round(c.x, 1)},{round(c.y, 1)}) r={round(r, 1)}"
                    )
            elif etype == "INSERT":
                ins = entity.dxf.insert
                _track_pt(ins.x, ins.y)
                bname = entity.dxf.name
                attribs = [
                    f"{a.dxf.tag}={a.dxf.text}"
                    for a in getattr(entity, "attribs", [])
                    if getattr(a.dxf, "text", "").strip()
                ]
                attr_str = f" ({', '.join(attribs)})" if attribs else ""
                text_items.append(f"[BLOCK:{layer_name}] {bname}{attr_str}")

        insunits_code = int(doc.header.get("$INSUNITS", 0) or 0)
        units_label = INSUNITS_MAP.get(insunits_code, f"code:{insunits_code}")
        extents: dict[str, Any] | None = None
        if xs and ys:
            extents = {
                "min_x": round(min(xs), 2),
                "min_y": round(min(ys), 2),
                "max_x": round(max(xs), 2),
                "max_y": round(max(ys), 2),
                "width": round(max(xs) - min(xs), 2),
                "height": round(max(ys) - min(ys), 2),
            }

        sections: list[str] = []
        if text_items:
            sections.append("\n".join(text_items))
        if geometry_summaries:
            sections.append(
                f"[CAD Geometry Summary | Units={units_label} | Layers={len(layers)}]\n"
                + "\n".join(geometry_summaries)
            )
        combined_text = "\n\n".join(sections)

        chunks: list[DocumentChunkPayload] = []
        if text_items:
            chunks.append(
                DocumentChunkPayload(
                    source_reference=f"{filename}#modelspace_annotations",
                    content="\n".join(text_items),
                )
            )
        if geometry_summaries:
            chunks.append(
                DocumentChunkPayload(
                    source_reference=f"{filename}#modelspace_geometry",
                    content="\n".join(geometry_summaries),
                )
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
                "insunits": insunits_code,
                "units_label": units_label,
                "layers": layers,
                "layer_entity_counts": layer_entity_counts,
                "blocks": blocks,
                "entity_counts": entity_counts,
                "extents": extents,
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
