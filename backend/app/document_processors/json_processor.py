import json
from pathlib import Path
from typing import Any

from app.document_processors.base import (
    CandidateExtraction,
    DocumentChunkPayload,
    DocumentProcessor,
    ParsedDocumentResult,
)
from app.engineering.member_taxonomy import normalize_member_type


class JSONProcessor(DocumentProcessor):
    """Structured parser for StructCAD project JSON metadata, specifications, relationships, and registries."""

    _NON_DESIGN_FILENAMES = (
        "source_inventory",
        "conflict_report",
        "missing_data_report",
        "correction_log",
        "extraction_report",
        "validation_report",
        "dxf_audit_manifest",
        "expected_",
    )

    @staticmethod
    def _cand(
        *,
        member_id: str | None,
        member_type: str | None,
        field_name: str,
        field_value: object,
        unit: str | None,
        source_reference: str,
        original_text: str,
    ) -> CandidateExtraction:
        return CandidateExtraction(
            member_id=member_id,
            member_type=member_type,
            field_name=field_name,
            field_value=str(field_value).strip(),
            unit=unit,
            source_reference=source_reference,
            original_text=original_text,
            extraction_method="deterministic_parser",
            confidence=1.0,
            is_inferred=False,
        )

    def process(self, file_path: Path, filename: str) -> ParsedDocumentResult:
        raw_text = file_path.read_text(encoding="utf-8-sig", errors="replace")
        try:
            payload = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            return ParsedDocumentResult(
                parser_used="json_stdlib",
                support_level="partial",
                processing_status="failed",
                warnings=[f"Invalid JSON syntax: {exc}"],
            )

        low_name = filename.lower()
        candidates: list[CandidateExtraction] = []
        cat_hint = "specification"

        if any(tok in low_name for tok in self._NON_DESIGN_FILENAMES) or (
            isinstance(payload, dict)
            and any(k in payload for k in ("total_conflicts", "total_corrections", "total_missing_categories", "validation_mode"))
        ):
            cat_hint = "non_design_reference"
            return ParsedDocumentResult(
                parser_used="json_stdlib",
                support_level="full",
                processing_status="parsed",
                category_hint=cat_hint,
                extracted_text=raw_text[:20000],
                chunks=[DocumentChunkPayload(source_reference=filename, content=raw_text[:8000])],
                structured_candidates=[],
                metadata={"json_scope": "non_design_qa_report"},
            )

        if isinstance(payload, dict):
            # 1. Architectural dimensions JSON -> strictly isolated architectural_element records
            if "architectural" in low_name or any(k in payload for k in ("doors", "windows", "ventilators", "openings", "architectural_items")):
                cat_hint = "architectural_drawing"
                items_list: list[dict[str, Any]] = []
                for k, v in payload.items():
                    if isinstance(v, list):
                        items_list.extend(x for x in v if isinstance(x, dict))
                for idx, item in enumerate(items_list, start=1):
                    ref = str(item.get("ref") or item.get("id") or f"ARCH-{idx}").strip().upper()
                    src = f"{filename}#{ref}"
                    if item.get("width_mm") is not None:
                        candidates.append(
                            self._cand(
                                member_id=ref,
                                member_type="architectural_element",
                                field_name="arch_width",
                                field_value=item["width_mm"],
                                unit="mm",
                                source_reference=src,
                                original_text=f"{ref} {item.get('type', '')} width={item['width_mm']}mm",
                            )
                        )
                    if item.get("height_mm") is not None:
                        candidates.append(
                            self._cand(
                                member_id=ref,
                                member_type="architectural_element",
                                field_name="arch_height",
                                field_value=item["height_mm"],
                                unit="mm",
                                source_reference=src,
                                original_text=f"{ref} {item.get('type', '')} height={item['height_mm']}mm",
                            )
                        )

            # 2. Column-to-footing relationships JSON -> SCOPE:REL:<COL_GRID>
            rel_map = payload.get("column_grid_to_footing") or payload.get("column_to_footing")
            if isinstance(rel_map, dict):
                cat_hint = "structural_drawing"
                for col_grid, footing_id in rel_map.items():
                    grid_u = str(col_grid).strip().upper()
                    ftg_u = str(footing_id).strip().upper()
                    candidates.append(
                        self._cand(
                            member_id=f"SCOPE:REL:{grid_u}",
                            member_type="unknown",
                            field_name="footing_assignment",
                            field_value=ftg_u,
                            unit=None,
                            source_reference=f"{filename}#column_to_footing.{grid_u}",
                            original_text=f"column_to_footing[{grid_u}] = {ftg_u}",
                        )
                    )

            # 3. Engineering specifications / parameters JSON -> project grades + member-type scoped covers
            materials = payload.get("materials", payload)
            if isinstance(materials, dict):
                conc = materials.get("concrete_grade")
                conc_val = conc.get("value") if isinstance(conc, dict) else conc
                if isinstance(conc_val, str) and conc_val.strip():
                    candidates.append(
                        self._cand(
                            member_id="PROJECT",
                            member_type="unknown",
                            field_name="concrete_grade",
                            field_value=conc_val,
                            unit=None,
                            source_reference=f"{filename}#materials.concrete_grade",
                            original_text=f"concrete_grade={conc_val}",
                        )
                    )
                steel = materials.get("reinforcement_grade")
                steel_val = steel.get("value") if isinstance(steel, dict) else steel
                if isinstance(steel_val, str) and steel_val.strip():
                    candidates.append(
                        self._cand(
                            member_id="PROJECT",
                            member_type="unknown",
                            field_name="steel_grade",
                            field_value=steel_val,
                            unit=None,
                            source_reference=f"{filename}#materials.reinforcement_grade",
                            original_text=f"reinforcement_grade={steel_val}",
                        )
                    )

            covers = payload.get("clear_cover_mm_by_member_type") or payload.get("clear_cover_mm")
            if isinstance(covers, dict):
                for raw_type, entry in covers.items():
                    norm_t = normalize_member_type(str(raw_type))
                    val = entry.get("value") if isinstance(entry, dict) else entry
                    unit = entry.get("unit", "mm") if isinstance(entry, dict) else "mm"
                    if norm_t != "unknown" and val is not None:
                        candidates.append(
                            self._cand(
                                member_id=f"SCOPE:{norm_t.upper()}",
                                member_type=norm_t,
                                field_name="clear_cover",
                                field_value=val,
                                unit=str(unit or "mm"),
                                source_reference=f"{filename}#clear_cover.{raw_type}",
                                original_text=f"{norm_t} clear_cover={val} {unit or 'mm'}",
                            )
                        )

            # 4. Reinforcement group conflicts (beam_types_reconciled)
            if isinstance(payload.get("beam_types_reconciled"), dict):
                cat_hint = "reinforcement_schedule"
                for grp, info in payload["beam_types_reconciled"].items():
                    if not isinstance(info, dict):
                        continue
                    grp_u = str(grp).strip().upper()
                    status_str = str(info.get("status") or "")
                    note = str(info.get("conflict_note") or "")
                    orig = f"json={info.get('reinforcement_data_json', '')} | schedule={info.get('beam_schedule_xlsx', '')}"
                    if "REQUIRES_ENGINEER_REVIEW" in status_str.upper():
                        orig = f"{orig} | CONFLICT: {note}"
                    candidates.append(
                        self._cand(
                            member_id=f"SCOPE:GROUP:{grp_u}",
                            member_type="beam",
                            field_name="reinforcement_spec",
                            field_value=info.get("reinforcement_data_json") or status_str,
                            unit=None,
                            source_reference=f"{filename}#beam_types.{grp_u}",
                            original_text=orig,
                        )
                    )

            # 5. Isolated consolidated target record (e.g. F1-A1_consolidated_record.json)
            if isinstance(payload.get("test_target"), str) and isinstance(payload.get("geometry_mm"), dict):
                mid = payload["test_target"].strip().upper()
                mtype = normalize_member_type(str(payload.get("member_type") or "footing"))
                src = f"{filename}#{mid}"
                geom = payload["geometry_mm"]
                for gkey, fname in [("width_mm", "width"), ("length_mm", "length"), ("thickness_mm", "thickness")]:
                    if geom.get(gkey) is not None and mtype != "column":
                        candidates.append(
                            self._cand(
                                member_id=mid,
                                member_type=mtype,
                                field_name=fname,
                                field_value=geom[gkey],
                                unit="mm",
                                source_reference=f"{src}.{gkey}",
                                original_text=f"{mid} {gkey}={geom[gkey]} mm",
                            )
                        )
                if payload.get("clear_cover_mm") is not None:
                    candidates.append(
                        self._cand(
                            member_id=mid,
                            member_type=mtype,
                            field_name="clear_cover",
                            field_value=payload["clear_cover_mm"],
                            unit="mm",
                            source_reference=f"{src}.clear_cover_mm",
                            original_text=f"{mid} clear_cover={payload['clear_cover_mm']} mm",
                        )
                    )
                bot = payload.get("bottom_reinforcement")
                if isinstance(bot, dict):
                    if bot.get("diameter_mm") is not None:
                        candidates.append(
                            self._cand(
                                member_id=mid,
                                member_type=mtype,
                                field_name="bottom_bar_diameter",
                                field_value=bot["diameter_mm"],
                                unit="mm",
                                source_reference=f"{src}.bottom_dia",
                                original_text=f"{mid} bottom_dia={bot['diameter_mm']} mm",
                            )
                        )
                    if bot.get("spacing_mm") is not None:
                        candidates.append(
                            self._cand(
                                member_id=mid,
                                member_type=mtype,
                                field_name="bottom_bar_spacing",
                                field_value=bot["spacing_mm"],
                                unit="mm",
                                source_reference=f"{src}.bottom_spacing",
                                original_text=f"{mid} bottom_spacing={bot['spacing_mm']} mm",
                            )
                        )

            # 6. Full structural member registry JSON (e.g. member_registry.json)
            if isinstance(payload.get("members"), list):
                cat_hint = "reinforcement_schedule"
                for entry in payload["members"]:
                    if not isinstance(entry, dict):
                        continue
                    mid = str(entry.get("member_id") or "").strip().upper()
                    if not mid:
                        continue
                    mtype = normalize_member_type(str(entry.get("member_type") or ""))
                    if mtype == "unknown":
                        continue
                    src = f"{filename}#{mid}"
                    dims = entry.get("dimensions_mm") or {}
                    if isinstance(dims, dict):
                        if dims.get("width_mm") is not None:
                            candidates.append(
                                self._cand(
                                    member_id=mid,
                                    member_type=mtype,
                                    field_name="width",
                                    field_value=dims["width_mm"],
                                    unit="mm",
                                    source_reference=f"{src}.width_mm",
                                    original_text=f"{mid} width={dims['width_mm']} mm",
                                )
                            )
                        if mtype == "column":
                            if dims.get("depth_mm") is not None:
                                candidates.append(
                                    self._cand(
                                        member_id=mid,
                                        member_type=mtype,
                                        field_name="length",
                                        field_value=dims["depth_mm"],
                                        unit="mm",
                                        source_reference=f"{src}.depth_mm",
                                        original_text=f"{mid} depth={dims['depth_mm']} mm",
                                    )
                                )
                            if dims.get("height_mm") is not None:
                                candidates.append(
                                    self._cand(
                                        member_id=mid,
                                        member_type=mtype,
                                        field_name="column_height",
                                        field_value=dims["height_mm"],
                                        unit="mm",
                                        source_reference=f"{src}.height_mm",
                                        original_text=f"{mid} height={dims['height_mm']} mm",
                                    )
                                )
                        else:
                            len_val = dims.get("length_mm") or dims.get("span_mm") or dims.get("flight_span_mm")
                            if len_val is not None:
                                candidates.append(
                                    self._cand(
                                        member_id=mid,
                                        member_type=mtype,
                                        field_name="length",
                                        field_value=len_val,
                                        unit="mm",
                                        source_reference=f"{src}.length_mm",
                                        original_text=f"{mid} length={len_val} mm",
                                    )
                                )
                            thk_val = (
                                dims.get("thickness_mm")
                                or dims.get("depth_mm")
                                or dims.get("waist_slab_thickness_mm")
                            )
                            if thk_val is not None:
                                candidates.append(
                                    self._cand(
                                        member_id=mid,
                                        member_type=mtype,
                                        field_name="thickness",
                                        field_value=thk_val,
                                        unit="mm",
                                        source_reference=f"{src}.thickness_mm",
                                        original_text=f"{mid} thickness={thk_val} mm",
                                    )
                                )
                    if entry.get("clear_cover_mm") is not None:
                        candidates.append(
                            self._cand(
                                member_id=mid,
                                member_type=mtype,
                                field_name="clear_cover",
                                field_value=entry["clear_cover_mm"],
                                unit="mm",
                                source_reference=f"{src}.clear_cover_mm",
                                original_text=f"{mid} clear_cover={entry['clear_cover_mm']} mm",
                            )
                        )
                    reinf = entry.get("reinforcement") or {}
                    if isinstance(reinf, dict):
                        bot = reinf.get("bottom_reinforcement")
                        if isinstance(bot, dict):
                            if bot.get("diameter_mm") is not None:
                                candidates.append(
                                    self._cand(
                                        member_id=mid,
                                        member_type=mtype,
                                        field_name="bottom_bar_diameter",
                                        field_value=bot["diameter_mm"],
                                        unit="mm",
                                        source_reference=f"{src}.bottom_dia",
                                        original_text=f"{mid} bottom_dia={bot['diameter_mm']} mm",
                                    )
                                )
                            if bot.get("spacing_mm") is not None:
                                candidates.append(
                                    self._cand(
                                        member_id=mid,
                                        member_type=mtype,
                                        field_name="bottom_bar_spacing",
                                        field_value=bot["spacing_mm"],
                                        unit="mm",
                                        source_reference=f"{src}.bottom_spacing",
                                        original_text=f"{mid} bottom_spacing={bot['spacing_mm']} mm",
                                    )
                                )
                        l_bars = reinf.get("longitudinal_bars")
                        if isinstance(l_bars, dict):
                            if l_bars.get("quantity") is not None:
                                candidates.append(
                                    self._cand(
                                        member_id=mid,
                                        member_type=mtype,
                                        field_name="bar_quantity",
                                        field_value=l_bars["quantity"],
                                        unit="nos",
                                        source_reference=f"{src}.bar_quantity",
                                        original_text=f"{mid} bar_quantity={l_bars['quantity']} nos",
                                    )
                                )
                            if l_bars.get("diameter_mm") is not None:
                                candidates.append(
                                    self._cand(
                                        member_id=mid,
                                        member_type=mtype,
                                        field_name="bottom_bar_diameter",
                                        field_value=l_bars["diameter_mm"],
                                        unit="mm",
                                        source_reference=f"{src}.long_dia",
                                        original_text=f"{mid} long_dia={l_bars['diameter_mm']} mm",
                                    )
                                )
                        ties = reinf.get("ties")
                        if isinstance(ties, dict):
                            if ties.get("diameter_mm") is not None:
                                candidates.append(
                                    self._cand(
                                        member_id=mid,
                                        member_type=mtype,
                                        field_name="tie_diameter",
                                        field_value=ties["diameter_mm"],
                                        unit="mm",
                                        source_reference=f"{src}.tie_dia",
                                        original_text=f"{mid} tie_dia={ties['diameter_mm']} mm",
                                    )
                                )
                            if ties.get("spacing_mm") is not None:
                                candidates.append(
                                    self._cand(
                                        member_id=mid,
                                        member_type=mtype,
                                        field_name="tie_spacing",
                                        field_value=ties["spacing_mm"],
                                        unit="mm",
                                        source_reference=f"{src}.tie_spacing",
                                        original_text=f"{mid} tie_spacing={ties['spacing_mm']} mm",
                                    )
                                )

        return ParsedDocumentResult(
            parser_used="json_stdlib",
            support_level="full",
            processing_status="parsed",
            category_hint=cat_hint,
            extracted_text=raw_text[:30000],
            chunks=[DocumentChunkPayload(source_reference=filename, content=raw_text[:8000])],
            structured_candidates=candidates,
            metadata={"candidate_count": len(candidates)},
        )
