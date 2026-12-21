import math
import re
from pathlib import Path
from typing import Any

import ezdxf

from app.document_processors.base import (
    CandidateExtraction,
    DocumentChunkPayload,
    DocumentProcessor,
    ParsedDocumentResult,
)
from app.engineering.member_taxonomy import normalize_member_type

INSUNITS_MAP = {
    0: "unitless",
    1: "inches",
    2: "feet",
    4: "mm",
    5: "cm",
    6: "m",
}
_INSUNITS_TO_FIELD_UNIT = {1: "in", 2: "ft", 4: "mm", 5: "cm", 6: "m"}

_SECTION_LABEL_RE = re.compile(
    r"\b(?P<mid>(?:F|B|C|CB|G|P|PC|DS)\d*(?:-[A-Z0-9#*]+)*)\s*[-:]?\s*(?P<w>\d{2,5})\s*[xX×]\s*(?P<d>\d{2,5})(?:\s*[xX×]\s*(?P<h>\d{2,5}))?\s*(?P<unit>mm|cm|m|ft|in)?\b",
    re.IGNORECASE,
)
_REBAR_CALLOUT_RE = re.compile(
    r"\b(?:(?P<qty>\d{1,2})\s*[-\s]*)?(?:(?P<legs>\d)L\s*[-\s]*)?(?:T|Y|Ø|DIA\.?\s*)(?P<dia>\d{1,2})\s*(?:[@atAT]+\s*(?P<spacing>\d{2,4})\s*(?P<unit>mm)?)?\b",
    re.IGNORECASE,
)


class DXFProcessor(DocumentProcessor):
    """Structured DXF reader using ezdxf with entity handle, layer, block attribute, and geometry provenance."""

    @staticmethod
    def _extract_entity_candidates(
        *,
        text: str,
        source_ref: str,
        default_unit: str | None,
        candidates: list[CandidateExtraction],
    ) -> None:
        m_sec = _SECTION_LABEL_RE.search(text)
        if m_sec:
            mid = m_sec.group("mid").upper()
            mtype = normalize_member_type(mid)
            eff_type = mtype if mtype != "unknown" else None
            unit = m_sec.group("unit") or default_unit or "mm"
            candidates.append(
                CandidateExtraction(
                    member_id=mid,
                    member_type=eff_type,
                    field_name="width",
                    field_value=m_sec.group("w"),
                    unit=unit,
                    source_reference=source_ref,
                    original_text=text[:220],
                    extraction_method="ezdxf_entity_extraction",
                    confidence=0.9,
                )
            )
            second_field = (
                "length"
                if eff_type in {"isolated_footing", "pile_cap"}
                else "depth"
            )
            candidates.append(
                CandidateExtraction(
                    member_id=mid,
                    member_type=eff_type,
                    field_name=second_field,
                    field_value=m_sec.group("d"),
                    unit=unit,
                    source_reference=source_ref,
                    original_text=text[:220],
                    extraction_method="ezdxf_entity_extraction",
                    confidence=0.9,
                )
            )
            if m_sec.group("h"):
                candidates.append(
                    CandidateExtraction(
                        member_id=mid,
                        member_type=eff_type,
                        field_name="thickness",
                        field_value=m_sec.group("h"),
                        unit=unit,
                        source_reference=source_ref,
                        original_text=text[:220],
                        extraction_method="ezdxf_entity_extraction",
                        confidence=0.9,
                    )
                )

    def process(self, file_path: Path, filename: str) -> ParsedDocumentResult:
        doc = ezdxf.readfile(str(file_path))
        msp = doc.modelspace()

        insunits_code = int(doc.header.get("$INSUNITS", 0) or 0)
        units_label = INSUNITS_MAP.get(insunits_code, f"code:{insunits_code}")
        field_unit = _INSUNITS_TO_FIELD_UNIT.get(insunits_code)

        layers = [layer.dxf.name for layer in doc.layers]
        blocks = [block.name for block in doc.blocks if not block.name.startswith("*")]
        text_items: list[str] = []
        geometry_summaries: list[str] = []
        entity_counts: dict[str, int] = {}
        layer_entity_counts: dict[str, int] = {}
        block_references: list[dict[str, Any]] = []
        candidates: list[CandidateExtraction] = []
        xs: list[float] = []
        ys: list[float] = []

        def _track_pt(x: float, y: float) -> None:
            xs.append(float(x))
            ys.append(float(y))

        def _handle(ent: Any) -> str:
            return str(getattr(ent.dxf, "handle", "NA"))

        for entity in msp:
            etype = entity.dxftype()
            layer_name = getattr(entity.dxf, "layer", "0")
            handle = _handle(entity)
            entity_counts[etype] = entity_counts.get(etype, 0) + 1
            layer_entity_counts[layer_name] = layer_entity_counts.get(layer_name, 0) + 1
            src_ref = f"{filename}#handle={handle}#layer={layer_name}"

            if etype == "TEXT":
                txt = (entity.dxf.text or "").strip()
                ins = getattr(entity.dxf, "insert", None)
                if ins is not None:
                    _track_pt(ins.x, ins.y)
                if txt:
                    text_items.append(f"[{layer_name}#handle={handle}] {txt}")
                    self._extract_entity_candidates(
                        text=txt,
                        source_ref=src_ref,
                        default_unit=field_unit,
                        candidates=candidates,
                    )
            elif etype == "MTEXT":
                txt = (entity.plain_text() or "").strip()
                ins = getattr(entity.dxf, "insert", None)
                if ins is not None:
                    _track_pt(ins.x, ins.y)
                if txt:
                    text_items.append(f"[{layer_name}#handle={handle}] {txt}")
                    self._extract_entity_candidates(
                        text=txt,
                        source_ref=src_ref,
                        default_unit=field_unit,
                        candidates=candidates,
                    )
            elif etype == "DIMENSION":
                txt = (getattr(entity.dxf, "text", "") or "").strip()
                meas = getattr(entity.dxf, "actual_measurement", None)
                meas_str = f"{round(float(meas), 2)}" if meas is not None else ""
                if txt or meas_str:
                    combined_dim = f"{txt} (measured={meas_str} {units_label})".strip() if txt and meas_str else (txt or meas_str)
                    text_items.append(f"[DIM:{layer_name}#handle={handle}] {combined_dim}")
                    if txt:
                        self._extract_entity_candidates(
                            text=txt,
                            source_ref=src_ref,
                            default_unit=field_unit,
                            candidates=candidates,
                        )
            elif etype == "LINE":
                s = entity.dxf.start
                e = entity.dxf.end
                _track_pt(s.x, s.y)
                _track_pt(e.x, e.y)
                length = math.hypot(e.x - s.x, e.y - s.y)
                if len(geometry_summaries) < 60:
                    geometry_summaries.append(
                        f"LINE[{layer_name}#{handle}] ({round(s.x, 1)},{round(s.y, 1)})->({round(e.x, 1)},{round(e.y, 1)}) len={round(length, 2)}"
                    )
            elif etype == "LWPOLYLINE":
                pts = list(entity.get_points("xy"))
                for px, py in pts:
                    _track_pt(px, py)
                if len(geometry_summaries) < 60:
                    bbox_info = ""
                    if pts:
                        pxs = [p[0] for p in pts]
                        pys = [p[1] for p in pts]
                        bbox_info = f" span=({round(max(pxs) - min(pxs), 1)}x{round(max(pys) - min(pys), 1)})"
                    geometry_summaries.append(
                        f"LWPOLYLINE[{layer_name}#{handle}] vertices={len(pts)} closed={bool(entity.closed)}{bbox_info}"
                    )
            elif etype == "POLYLINE":
                pts = [(v.dxf.location.x, v.dxf.location.y) for v in entity.vertices]
                for px, py in pts:
                    _track_pt(px, py)
                if len(geometry_summaries) < 60:
                    geometry_summaries.append(f"POLYLINE[{layer_name}#{handle}] vertices={len(pts)}")
            elif etype in {"CIRCLE", "ARC"}:
                c = entity.dxf.center
                r = float(entity.dxf.radius)
                _track_pt(c.x - r, c.y - r)
                _track_pt(c.x + r, c.y + r)
                if len(geometry_summaries) < 60:
                    geometry_summaries.append(
                        f"{etype}[{layer_name}#{handle}] center=({round(c.x, 1)},{round(c.y, 1)}) r={round(r, 1)} dia={round(2*r, 1)}"
                    )
            elif etype == "INSERT":
                ins = entity.dxf.insert
                _track_pt(ins.x, ins.y)
                bname = entity.dxf.name
                attrib_dict: dict[str, str] = {}
                attribs: list[str] = []
                for a in getattr(entity, "attribs", []):
                    tag = (getattr(a.dxf, "tag", "") or "").strip()
                    val = (getattr(a.dxf, "text", "") or "").strip()
                    if val:
                        attribs.append(f"{tag}={val}")
                        if tag:
                            attrib_dict[tag.upper()] = val
                attr_str = f" ({', '.join(attribs)})" if attribs else ""
                text_items.append(f"[BLOCK:{bname}@{layer_name}#handle={handle}] {attr_str}".strip())
                block_references.append(
                    {"block": bname, "layer": layer_name, "handle": handle, "attribs": attrib_dict}
                )

                # Extract structured candidates from explicit member/section block attributes
                attr_member = (
                    attrib_dict.get("MEMBER")
                    or attrib_dict.get("MEMBER_ID")
                    or attrib_dict.get("MARK")
                    or attrib_dict.get("ID")
                )
                if attr_member:
                    mid = attr_member.strip().upper()
                    mtype = normalize_member_type(mid)
                    eff_type = mtype if mtype != "unknown" else None
                    blk_ref = f"{filename}#block={bname}#handle={handle}#layer={layer_name}"
                    for tag_key, fname, default_u in [
                        ("WIDTH", "width", field_unit or "mm"),
                        ("DEPTH", "depth", field_unit or "mm"),
                        ("LENGTH", "length", field_unit or "mm"),
                        ("THICKNESS", "thickness", field_unit or "mm"),
                        ("COVER", "clear_cover", field_unit or "mm"),
                        ("CLEAR_COVER", "clear_cover", field_unit or "mm"),
                        ("CONCRETE", "concrete_grade", None),
                        ("STEEL", "steel_grade", None),
                    ]:
                        if tag_key in attrib_dict:
                            raw_v = attrib_dict[tag_key]
                            num_m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*(mm|cm|m|ft|in)?\s*$", raw_v, re.IGNORECASE)
                            candidates.append(
                                CandidateExtraction(
                                    member_id=mid,
                                    member_type=eff_type,
                                    field_name=fname,
                                    field_value=num_m.group(1) if num_m else raw_v,
                                    unit=(num_m.group(2) if num_m and num_m.group(2) else default_u),
                                    source_reference=blk_ref,
                                    original_text=f"{bname} {tag_key}={raw_v}",
                                    extraction_method="ezdxf_entity_extraction",
                                    confidence=0.92,
                                )
                            )

                # Inspect inner TEXT/MTEXT/DIMENSION entities defined inside the block if present
                if bname in doc.blocks:
                    blk_def = doc.blocks[bname]
                    for b_ent in blk_def:
                        b_etype = b_ent.dxftype()
                        b_handle = _handle(b_ent)
                        if b_etype in {"TEXT", "MTEXT"}:
                            b_txt = (
                                b_ent.dxf.text if b_etype == "TEXT" else b_ent.plain_text()
                            ) or ""
                            b_txt = b_txt.strip()
                            if b_txt:
                                text_items.append(f"[BLKDEF:{bname}#{b_handle}] {b_txt}")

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
            structured_candidates=candidates,
            metadata={
                "dxf_version": doc.dxfversion,
                "insunits": insunits_code,
                "units_label": units_label,
                "layers": layers,
                "layer_entity_counts": layer_entity_counts,
                "blocks": blocks,
                "block_references_count": len(block_references),
                "entity_counts": entity_counts,
                "extents": extents,
                "candidate_count": len(candidates),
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
