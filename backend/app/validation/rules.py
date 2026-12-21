import asyncio
import re
from collections import defaultdict
from typing import Any, Optional

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.engineering.field_normalization import normalize_engineering_field_name
from app.engineering.member_taxonomy import (
    MEMBER_REQUIRED_FIELDS,
    MEMBER_TYPE_LABELS,
    TASK_COMPATIBILITY_REGISTRY,
    FieldSpecTuple,
    MemberClassificationResult,
    build_canonical_member_key,
    build_document_context_index,
    classify_structural_member,
    detect_group_label_ids,
    extract_member_level,
    extract_reinforcement_context,
    find_related_member_candidates,
    get_compatible_task_for_member_type,
    get_member_required_specs,
    is_generic_or_null_type,
    is_member_compatible_with_task,
    is_scope_identifier,
    normalize_member_type,
)
from app.engineering.units import (
    COUNT_FIELDS,
    DIMENSIONAL_FIELDS,
    REBAR_DIAMETER_FIELDS,
    SIGNED_DIMENSIONAL_FIELDS,
    parse_count_value,
    parse_dimensional_value_to_mm,
)
from app.models.engineering import (
    EngineeringPropertyReview,
    ExtractedRecord,
    ExtractionChunk,
    MissingInformation,
    StructuralMember,
    ValidationResult,
)
from app.models.project import Document, Project

TASK_REQUIRED_FIELDS: dict[str, list[tuple[str, str]]] = {
    "footing_reinforcement_detail": [
        (f, d) for f, d, _ in MEMBER_REQUIRED_FIELDS["isolated_footing"]
    ],
    "beam_reinforcement_detail": [(f, d) for f, d, _ in MEMBER_REQUIRED_FIELDS["beam"]],
    "column_reinforcement_detail": [(f, d) for f, d, _ in MEMBER_REQUIRED_FIELDS["column"]],
    "pier_reinforcement_detail": [(f, d) for f, d, _ in MEMBER_REQUIRED_FIELDS["pier"]],
    "deck_slab_reinforcement_detail": [(f, d) for f, d, _ in MEMBER_REQUIRED_FIELDS["deck_slab"]],
    "pile_cap_reinforcement_detail": [(f, d) for f, d, _ in MEMBER_REQUIRED_FIELDS["pile_cap"]],
    "bored_pile_reinforcement_detail": [(f, d) for f, d, _ in MEMBER_REQUIRED_FIELDS["bored_pile"]],
    "abutment_reinforcement_detail": [(f, d) for f, d, _ in MEMBER_REQUIRED_FIELDS["abutment"]],
    "staircase_reinforcement_detail": [(f, d) for f, d, _ in MEMBER_REQUIRED_FIELDS["staircase"]],
    "architectural_plan_review": [
        (f, d) for f, d, _ in MEMBER_REQUIRED_FIELDS["architectural_plan_review"]
    ],
}

STANDARD_BAR_DIAMETERS_MM = {6.0, 8.0, 10.0, 12.0, 16.0, 20.0, 25.0, 28.0, 32.0, 36.0, 40.0}
MULTI_VALUE_SCHEDULE_FIELDS = {
    "bar_mark",
    "bbs_bar_diameter",
    "top_bar_mark",
    "cut_length",
    "top_cut_length",
    "bar_quantity",
    "bottom_bar_quantity",
    "top_bar_quantity",
    "bars_per_member",
    "shape_code",
    "top_shape_code",
    "bend_a",
    "bend_b",
    "bend_c",
    "bend_d",
    "bbs_unit_weight",
    "bbs_total_weight",
}
ELIGIBLE_VERIFICATION_STATUSES = {"verified"}


def _property_review_matches_identity(
    review: EngineeringPropertyReview,
    *,
    canonical_key: Optional[str],
    member_id: str,
    member_type: str,
) -> bool:
    """Match a review to the exact canonical member identity, with a safe legacy fallback.

    Legacy rows with an empty canonical_member_key are only applied when both the stored
    member_id and normalized member_type unambiguously match the target identity. Unknown
    or mismatched legacy rows are ignored rather than leaking across same-ID member types.
    """
    target_key = (canonical_key or "").strip()
    if not target_key:
        target_key = build_canonical_member_key(
            member_id, member_type, extract_member_level(member_id)
        )
    review_key = (review.canonical_member_key or "").strip()
    if review_key:
        return review_key.casefold() == target_key.casefold()
    if (review.member_id or "").strip().upper() != (member_id or "").strip().upper():
        return False
    review_type = normalize_member_type(review.member_type)
    target_type = normalize_member_type(member_type)
    return review_type != "unknown" and review_type == target_type

_CONFLICT_ANNOTATION_RE = re.compile(
    r"\bCONFLICT\b\s*:|\bCONF-\d+\b|\bvs\s+expected\b|depends\s+on\s+CONF-",
    re.IGNORECASE,
)
_MISSING_ANNOTATION_RE = re.compile(
    r"\bMISSING\s*:\s*[^,\n]+|\bTOE\s+ELEVATION\s+MISSING\b",
    re.IGNORECASE,
)


def _to_mm(
    value_str: str | None,
    unit: str | None,
    project_default_units: str = "mm",
    field_name: str = "dimension",
) -> float | None:
    mm_val, _, err = parse_dimensional_value_to_mm(
        value_str,
        unit,
        project_default_units=project_default_units,
        field_name=field_name,
    )
    return None if err else mm_val


_GEOMETRY_AND_COVER_FIELDS = {
    "width",
    "length",
    "span",
    "depth",
    "thickness",
    "diameter",
    "clear_cover",
    "stem_height",
    "base_width",
}
_REINF_SPEC_CONFLICT_TOPIC_RE = re.compile(
    r"(?:json_reinf_spec|reinf_spec|schedule_reinf_spec|stirrup|rebar)",
    re.IGNORECASE,
)


def _has_documented_conflict_annotation(rec: ExtractedRecord) -> tuple[bool, str | None]:
    """Detect unresolved source conflict or missing-prerequisite annotations even if marked verified.

    Respects topic scoping so a conflict note about e.g. `json_reinf_spec` does not falsely
    contaminate unrelated geometry dimensions (width/length/depth/clear_cover) on the same row.
    """
    notes_lower = (rec.notes or "").lower()
    if "[resolved]" in notes_lower or notes_lower.startswith("resolved:"):
        return False, None
    combined = f"{rec.original_text or ''} {rec.notes or ''}".strip()
    if not combined:
        return False, None
    fn = (rec.field_name or "").strip().lower()
    if _CONFLICT_ANNOTATION_RE.search(combined):
        conflict_tail = combined.split("CONFLICT", 1)[-1] if "CONFLICT" in combined.upper() else combined
        if fn in _GEOMETRY_AND_COVER_FIELDS and _REINF_SPEC_CONFLICT_TOPIC_RE.search(conflict_tail):
            return False, None
        if (
            "schedule_reinf_spec=" in (rec.original_text or "").lower()
            and _REINF_SPEC_CONFLICT_TOPIC_RE.search(conflict_tail)
            and fn not in {"bottom_bar_diameter", "reinforcement_spec"}
        ):
            # A multi-field expansion from schedule_reinf_spec carries one conflict group on the primary spec/bar field
            return False, None
        if (
            re.search(r"\bqty\b|\bquantity\b", conflict_tail, re.IGNORECASE)
            and fn not in {"bar_quantity", "bottom_bar_quantity", "top_bar_quantity", "bars_per_member"}
            and fn in _GEOMETRY_AND_COVER_FIELDS
        ):
            return False, None
        return (
            True,
            f"Unresolved conflict note in source evidence ({rec.source_reference or 'unknown'}): {combined[:160]}",
        )
    if _MISSING_ANNOTATION_RE.search(combined):
        if "coupler" in combined.lower() and fn in _GEOMETRY_AND_COVER_FIELDS:
            return False, None
        return (
            True,
            f"Source evidence flags an unresolved missing prerequisite ({rec.source_reference or 'unknown'}): {combined[:160]}",
        )
    return False, None


def _is_scope_applicable_to_task(
    scope_id: str,
    s_fields: dict[str, list[ExtractedRecord]],
    task_type: str,
) -> bool:
    """Return True if a SCOPE:* record belongs to the requested engineering validation task."""
    if task_type == "all_members_validation":
        return True
    up = scope_id.strip().upper()
    if up in {"PROJECT", "DEFAULT", "UNSPECIFIED"} or up.startswith("SPAN-"):
        return task_type in {"beam_reinforcement_detail", "deck_slab_reinforcement_detail"} or up in {
            "PROJECT",
            "DEFAULT",
            "UNSPECIFIED",
        }
    if up.startswith("SCOPE:REL:"):
        return task_type in {"footing_reinforcement_detail", "column_reinforcement_detail"}
    if up.startswith("SCOPE:GROUP:"):
        grp = up.replace("SCOPE:GROUP:", "")
        if grp.startswith("B"):
            return task_type == "beam_reinforcement_detail"
        if grp.startswith("F"):
            return task_type == "footing_reinforcement_detail"
        if grp.startswith("C"):
            return task_type == "column_reinforcement_detail"
    if up.startswith("SCOPE:"):
        raw_type = up.replace("SCOPE:", "").lower()
        norm_type = normalize_member_type(raw_type)
        if norm_type != "unknown":
            compat, _ = is_member_compatible_with_task(norm_type, task_type)
            return compat
    # Fallback: check explicit member_types inside scope records
    explicit_types = {
        normalize_member_type(r.member_type)
        for recs in s_fields.values()
        for r in recs
        if not is_generic_or_null_type(r.member_type)
    }
    if explicit_types - {"unknown"}:
        return any(is_member_compatible_with_task(mt, task_type)[0] for mt in explicit_types if mt != "unknown")
    return True


def _partition_records_by_canonical_identity(
    records: list[ExtractedRecord],
    existing_members_by_key: dict[str, StructuralMember],
) -> list[tuple[str, str, Optional[str], list[ExtractedRecord]]]:
    """Group non-rejected member records into canonical identities without merging distinct member types.

    If a bare identifier (e.g. 'A1') has explicit distinct structural member_types across
    different documents/drawings or separate StructuralMember entries, split into separate
    canonical identities (`column:A1`, `isolated_footing:A1`). If a single unconfirmed source
    stream mixes labels (e.g. `AMB-01`), keep them together so ambiguity review is triggered.
    """
    by_mid: dict[str, list[ExtractedRecord]] = defaultdict(list)
    for rec in records:
        if rec.field_value is None or str(rec.field_value).strip() == "":
            continue
        mid = (rec.member_id or "PROJECT").strip().upper()
        if not is_scope_identifier(mid):
            by_mid[mid].append(rec)

    buckets: list[tuple[str, str, Optional[str], list[ExtractedRecord]]] = []
    for mid in sorted(by_mid):
        m_recs = by_mid[mid]
        explicit_by_type: dict[str, list[ExtractedRecord]] = defaultdict(list)
        untyped_recs: list[ExtractedRecord] = []
        for r in m_recs:
            if not is_generic_or_null_type(r.member_type):
                nt = normalize_member_type(r.member_type)
                if nt != "unknown":
                    explicit_by_type[nt].append(r)
                    continue
            untyped_recs.append(r)

        if len(explicit_by_type) > 1:
            # Check if distinct types come from separate documents/drawings or separate registered members
            doc_sets = {
                t: {r.document_id or (r.source_reference or "").split("#")[0].split("!")[0] for r in rs}
                for t, rs in explicit_by_type.items()
            }
            separate_docs = any(
                doc_sets[t1].isdisjoint(doc_sets[t2])
                for i, t1 in enumerate(sorted(doc_sets))
                for t2 in sorted(doc_sets)[i + 1 :]
            )
            registered_distinct = sum(
                1 for t in explicit_by_type if f"{t}:{mid}" in existing_members_by_key
            ) >= 2
            if separate_docs or registered_distinct:
                for idx_t, (t, rs) in enumerate(sorted(explicit_by_type.items())):
                    lvl = extract_member_level(mid)
                    ckey = build_canonical_member_key(mid, t, lvl)
                    combined = list(rs) + (untyped_recs if idx_t == 0 else [])
                    buckets.append((ckey, mid, t, combined))
                continue

        lvl = extract_member_level(mid)
        inferred_t = next(iter(explicit_by_type)) if len(explicit_by_type) == 1 else None
        ckey = build_canonical_member_key(mid, inferred_t or "unknown", lvl) if inferred_t else mid
        buckets.append((ckey, mid, inferred_t, m_recs))
    return buckets


def _has_valid_provenance(rec: ExtractedRecord, has_project_docs: bool) -> bool:
    if rec.document_id:
        return True
    ref = (rec.source_reference or "").strip()
    if rec.extraction_method == "user_provided":
        return bool(ref)
    if not ref or ref.lower() in {"unknown", "unspecified", "none", "n/a"}:
        return False
    return has_project_docs or ref.startswith("user:")


def _resolve_field_records(
    fields_map: dict[str, list[ExtractedRecord]],
    canonical_field: str,
    aliases: tuple[str, ...],
) -> list[ExtractedRecord]:
    for key in (canonical_field, *aliases):
        recs = fields_map.get(key)
        if recs:
            return recs
    return []


def _format_extracted_values(
    fields_map: dict[str, list[ExtractedRecord]],
    project_default_units: str = "mm",
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for fname in sorted(fields_map):
        for r in fields_map[fname]:
            normalized_mm = None
            unit_error = None
            if fname in DIMENSIONAL_FIELDS:
                normalized_mm, _, unit_error = parse_dimensional_value_to_mm(
                    r.field_value,
                    r.unit,
                    project_default_units=project_default_units,
                    field_name=fname,
                )
            items.append(
                {
                    "record_id": r.id,
                    "field_name": fname,
                    "original_field_name": r.field_name,
                    "member_type": r.member_type,
                    "value": r.field_value,
                    "unit": r.unit,
                    "normalized_mm": normalized_mm,
                    "unit_error": unit_error,
                    "source_reference": r.source_reference,
                    "original_text": r.original_text,
                    "confidence": r.confidence,
                    "verification_status": r.verification_status,
                    "extraction_method": r.extraction_method,
                    "is_inferred": r.is_inferred,
                }
            )
    return items


def _evaluate_member_records(
    *,
    member_id: str,
    member_type: str,
    task_type: str,
    fields_map: dict[str, list[ExtractedRecord]],
    required_specs: list[FieldSpecTuple] | list[tuple[str, str]],
    project_default_units: str = "mm",
) -> dict[str, Any]:
    """Evaluate missing fields, cross-doc conflicts, explicit unit rules, and bounds."""
    missing_items: list[dict[str, str]] = []
    available_fields: set[str] = set()
    resolved_sources: dict[str, str] = {}
    conflicts: list[dict[str, Any]] = []
    failed_rules: list[dict[str, str]] = []
    unit_errors: list[dict[str, Any]] = []

    for spec in required_specs:
        if len(spec) == 3:
            req_field, desc, aliases = spec
        else:
            req_field, desc = spec
            aliases = (req_field,)
        recs = _resolve_field_records(fields_map, req_field, aliases)
        if not recs:
            missing_items.append({"field_name": req_field, "description": desc})
        else:
            available_fields.add(req_field)
            resolved_sources[req_field] = recs[0].source_reference or recs[0].extraction_method

    # Explicit unit validation on all dimensional and count records
    parsed_mm_by_record: dict[str, float] = {}
    for fname, recs in fields_map.items():
        if fname in DIMENSIONAL_FIELDS:
            for r in recs:
                mm_val, _, u_err = parse_dimensional_value_to_mm(
                    r.field_value,
                    r.unit,
                    project_default_units=project_default_units,
                    field_name=fname,
                )
                if u_err:
                    unit_errors.append(
                        {
                            "field_name": fname,
                            "record_id": r.id,
                            "value": r.field_value,
                            "unit": r.unit,
                            "message": u_err,
                        }
                    )
                    failed_rules.append({"rule_code": "UNIT_VALIDATION_ERROR", "message": u_err})
                elif mm_val is not None:
                    parsed_mm_by_record[r.id] = mm_val
        elif fname in COUNT_FIELDS:
            for r in recs:
                _, c_err = parse_count_value(r.field_value, r.unit, field_name=fname)
                if c_err:
                    unit_errors.append(
                        {
                            "field_name": fname,
                            "record_id": r.id,
                            "value": r.field_value,
                            "unit": r.unit,
                            "message": c_err,
                        }
                    )
                    failed_rules.append({"rule_code": "UNIT_VALIDATION_ERROR", "message": c_err})

    # Context-aware conflict detection & evidence aggregation grouped by (canonical_field, position, zone)
    # Identical normalized values from duplicate/multiple sources do NOT produce conflicts!
    duplicate_evidence_count = 0
    field_dup_count: dict[str, int] = defaultdict(int)
    field_origin_docs: dict[str, set[str]] = defaultdict(set)
    conflict_groups_by_ctx: dict[tuple[str, Optional[str], Optional[str]], list[ExtractedRecord]] = defaultdict(list)
    for fname, recs in fields_map.items():
        for r in recs:
            pos = getattr(r, "reinforcement_position", None)
            zone = getattr(r, "reinforcement_zone", None)
            if pos is None and zone is None:
                pos, zone = extract_reinforcement_context(
                    fname,
                    original_text=r.original_text,
                    source_reference=r.source_reference,
                )
            if pos == "stirrup" and fname.startswith("tie_"):
                pos = "tie"
            conflict_groups_by_ctx[(fname, pos, zone)].append(r)

    canonical_key = build_canonical_member_key(member_id, member_type, extract_member_level(member_id))

    for (fname, pos, zone), recs in sorted(
        conflict_groups_by_ctx.items(),
        key=lambda kv: (kv[0][0], kv[0][1] or "", kv[0][2] or ""),
    ):
        # Count equivalent duplicate records within this context group and track independent origins
        seen_equiv_sigs: set[tuple[str, str]] = set()
        for r in recs:
            if r.id in parsed_mm_by_record:
                nval = f"mm:{round(parsed_mm_by_record[r.id], 3)}"
            else:
                nval = str(r.field_value or "").strip().upper()
            src_sig = f"{r.document_id or ''}:{r.source_reference or ''}"
            origin_doc = str(
                r.document_id
                or (r.source_reference or "").split("#")[0].split("!")[0].strip()
                or r.id
            )
            sig = (nval, src_sig)
            if sig in seen_equiv_sigs:
                duplicate_evidence_count += 1
                field_dup_count[fname] += 1
            else:
                seen_equiv_sigs.add(sig)
                field_origin_docs[fname].add(origin_doc)

        documented_conflicts: list[str] = []
        for r in recs:
            has_ann, ann_msg = _has_documented_conflict_annotation(r)
            if has_ann and ann_msg and ann_msg not in documented_conflicts:
                documented_conflicts.append(ann_msg)

        ctx_label = ""
        if pos or zone:
            ctx_bits = [b for b in [pos, zone] if b]
            ctx_label = f" [{', '.join(ctx_bits)}]"

        if fname in MULTI_VALUE_SCHEDULE_FIELDS:
            if any(r.verification_status == "conflicting" for r in recs) or documented_conflicts:
                conflicts.append(
                    {
                        "group_key": f"{canonical_key}:{fname}:{pos or ''}:{zone or ''}",
                        "member_id": member_id,
                        "canonical_member_key": canonical_key,
                        "member_type": member_type,
                        "field_name": fname,
                        "reinforcement_position": pos,
                        "reinforcement_zone": zone,
                        "level": extract_member_level(member_id),
                        "conflict_type": "documented_conflict" if documented_conflicts else "schedule_conflict",
                        "message": (
                            documented_conflicts[0]
                            if documented_conflicts
                            else (
                                f"Conflicting schedule values flagged for {member_id}.{fname}{ctx_label}: "
                                + ", ".join(
                                    f"{r.field_value} {r.unit or ''} ({r.source_reference or 'unknown'})"
                                    for r in recs
                                )
                            )
                        ),
                        "values": [
                            {
                                "record_id": r.id,
                                "value": r.field_value,
                                "unit": r.unit,
                                "normalized_value": getattr(r, "normalized_value", None),
                                "normalized_unit": getattr(r, "normalized_unit", None),
                                "source": r.source_reference,
                                "revision": getattr(r, "revision", None),
                                "reinforcement_position": pos,
                                "reinforcement_zone": zone,
                                "extraction_method": r.extraction_method,
                                "verification_status": r.verification_status,
                            }
                            for r in recs
                        ],
                    }
                )
            continue

        normalized_vals: set[str] = set()
        revisions_seen: set[str] = set()
        for r in recs:
            if getattr(r, "revision", None):
                revisions_seen.add(str(r.revision))
            if r.id in parsed_mm_by_record:
                normalized_vals.add(str(round(parsed_mm_by_record[r.id], 3)))
            elif fname in DIMENSIONAL_FIELDS:
                normalized_vals.add(f"INVALID:{r.field_value}:{r.unit}")
            else:
                normalized_vals.add(str(r.field_value).strip().upper())

        if (
            len(normalized_vals) > 1
            or any(r.verification_status == "conflicting" for r in recs)
            or documented_conflicts
        ):
            # Deduplicate identical source summary lines in message while preserving all record IDs in values
            seen_summary_entries: list[str] = []
            for r in recs:
                rev_tag = f" [rev {r.revision}]" if getattr(r, "revision", None) else ""
                entry = f"{r.field_value} {r.unit or ''} ({r.source_reference or 'unknown'}{rev_tag})".strip()
                if entry not in seen_summary_entries:
                    seen_summary_entries.append(entry)
            msg = f"Conflicting values found for {member_id}.{fname}{ctx_label}: " + ", ".join(
                seen_summary_entries
            )
            if documented_conflicts:
                msg = f"{msg} | {documented_conflicts[0]}"
            conflicts.append(
                {
                    "group_key": f"{canonical_key}:{fname}:{pos or ''}:{zone or ''}",
                    "member_id": member_id,
                    "canonical_member_key": canonical_key,
                    "member_type": member_type,
                    "field_name": fname,
                    "reinforcement_position": pos,
                    "reinforcement_zone": zone,
                    "level": extract_member_level(member_id),
                    "revisions": sorted(revisions_seen),
                    "conflict_type": (
                        "value_disagreement"
                        if len(normalized_vals) > 1
                        else ("documented_conflict" if documented_conflicts else "flagged_conflict")
                    ),
                    "message": msg,
                    "values": [
                        {
                            "record_id": r.id,
                            "value": r.field_value,
                            "unit": r.unit,
                            "normalized_value": getattr(r, "normalized_value", None),
                            "normalized_unit": getattr(r, "normalized_unit", None),
                            "source": r.source_reference,
                            "revision": getattr(r, "revision", None),
                            "reinforcement_position": pos,
                            "reinforcement_zone": zone,
                            "extraction_method": r.extraction_method,
                            "verification_status": r.verification_status,
                        }
                        for r in recs
                    ],
                }
            )

    # Deterministic engineering sanity bounds (evaluated only on valid converted mm values)
    invalid_fields: set[str] = {u["field_name"] for u in unit_errors}
    dims_mm: dict[str, float] = {}
    for dim_name in (
        "width",
        "length",
        "thickness",
        "depth",
        "diameter",
        "clear_cover",
        "stem_height",
        "base_width",
    ):
        if dim_name in fields_map and fields_map[dim_name] and dim_name not in SIGNED_DIMENSIONAL_FIELDS:
            rec = fields_map[dim_name][0]
            mm_val = parsed_mm_by_record.get(rec.id)
            if mm_val is not None:
                if mm_val <= 0:
                    invalid_fields.add(dim_name)
                    failed_rules.append(
                        {
                            "rule_code": "POSITIVE_DIMENSION_CHECK",
                            "message": f"{member_id}.{dim_name} must be positive (got {mm_val} mm).",
                        }
                    )
                else:
                    dims_mm[dim_name] = mm_val

    eff_depth = (
        dims_mm.get("thickness")
        or dims_mm.get("depth")
        or dims_mm.get("diameter")
        or dims_mm.get("stem_height")
    )
    eff_width = dims_mm.get("width") or dims_mm.get("diameter")

    if "clear_cover" in dims_mm:
        cover = dims_mm["clear_cover"]
        if cover < 20.0:
            invalid_fields.add("clear_cover")
            failed_rules.append(
                {
                    "rule_code": "MIN_COVER_CHECK",
                    "message": f"{member_id}.clear_cover ({cover} mm) is below minimum structural cover (20 mm).",
                }
            )
        elif eff_depth and cover >= eff_depth / 2.0:
            invalid_fields.add("clear_cover")
            failed_rules.append(
                {
                    "rule_code": "COVER_DEPTH_RATIO",
                    "message": f"{member_id}.clear_cover ({cover} mm) exceeds half the member depth ({eff_depth} mm).",
                }
            )
        elif eff_width and cover >= eff_width / 2.0:
            invalid_fields.add("clear_cover")
            failed_rules.append(
                {
                    "rule_code": "COVER_WIDTH_RATIO",
                    "message": f"{member_id}.clear_cover ({cover} mm) exceeds half the member width ({eff_width} mm).",
                }
            )

    for dia_field in REBAR_DIAMETER_FIELDS:
        if dia_field in fields_map and fields_map[dia_field]:
            rec = fields_map[dia_field][0]
            dia_val = parsed_mm_by_record.get(rec.id)
            if dia_val is not None and dia_val not in STANDARD_BAR_DIAMETERS_MM:
                invalid_fields.add(dia_field)
                failed_rules.append(
                    {
                        "rule_code": "STANDARD_REBAR_DIAMETER",
                        "message": f"{member_id}.{dia_field} ({rec.field_value} {rec.unit or ''}) is not a standard metric rebar size.",
                    }
                )

    for sp_field in (
        "bottom_bar_spacing",
        "top_bar_spacing",
        "stirrup_spacing",
        "tie_spacing",
        "stirrup_left_spacing",
        "stirrup_right_spacing",
    ):
        if sp_field in fields_map and fields_map[sp_field]:
            rec = fields_map[sp_field][0]
            sp_val = parsed_mm_by_record.get(rec.id)
            if sp_val is not None and (sp_val < 50.0 or sp_val > 450.0):
                invalid_fields.add(sp_field)
                failed_rules.append(
                    {
                        "rule_code": "BAR_SPACING_BOUNDS",
                        "message": f"{member_id}.{sp_field} ({sp_val} mm) is outside valid detailing range [50, 450] mm.",
                    }
                )

    if member_type in {"column", "pier"}:
        col_qty_field = (
            "longitudinal_bar_quantity"
            if "longitudinal_bar_quantity" in fields_map
            else ("bar_quantity" if "bar_quantity" in fields_map else None)
        )
        if col_qty_field:
            rec = fields_map[col_qty_field][0]
            qty_val, c_err = parse_count_value(rec.field_value, rec.unit, field_name=col_qty_field)
            if c_err is None and (qty_val is None or qty_val < 4):
                invalid_fields.add(col_qty_field)
                failed_rules.append(
                    {
                        "rule_code": "COLUMN_BAR_COUNT_CHECK",
                        "message": f"{member_id}.{col_qty_field} ({rec.field_value}) must be an integer >= 4 for a column/pier.",
                    }
                )

    if member_type in {"beam", "longitudinal_girder", "cross_beam"}:
        for qty_field in ("bottom_bar_quantity", "top_bar_quantity"):
            if qty_field in fields_map:
                rec = fields_map[qty_field][0]
                qty_val, c_err = parse_count_value(rec.field_value, rec.unit, field_name=qty_field)
                if c_err is None and (qty_val is None or qty_val < 2):
                    invalid_fields.add(qty_field)
                    failed_rules.append(
                        {
                            "rule_code": "BEAM_BAR_COUNT_CHECK",
                            "message": f"{member_id}.{qty_field} ({rec.field_value}) must be an integer >= 2 for a beam/girder.",
                        }
                    )

    conflict_fields = {c["field_name"] for c in conflicts}
    field_statuses: dict[str, str] = {}
    field_evidence_summary: dict[str, dict[str, Any]] = {}
    for fname, recs in fields_map.items():
        if fname in conflict_fields:
            f_status = "conflicting"
        elif fname in invalid_fields:
            f_status = "invalid"
        elif any(
            r.verification_status in ELIGIBLE_VERIFICATION_STATUSES and not r.is_inferred
            for r in recs
        ):
            f_status = "verified"
        else:
            f_status = "unverified"
        field_statuses[fname] = f_status
        indep_count = len(field_origin_docs.get(fname, set()))
        field_evidence_summary[fname] = {
            "canonical_field": fname,
            "original_field_names": sorted({r.field_name for r in recs}),
            "status": f_status,
            "evidence_count": len(recs),
            "duplicate_count": int(field_dup_count.get(fname, 0)),
            "independent_source_count": indep_count,
            "corroborated": indep_count >= 2 and fname not in conflict_fields,
            "sources": sorted({(r.source_reference or r.extraction_method) for r in recs}),
        }

    return {
        "missing_items": missing_items,
        "available_fields": available_fields,
        "resolved_sources": resolved_sources,
        "conflicts": conflicts,
        "duplicate_evidence_count": duplicate_evidence_count,
        "failed_rules": failed_rules,
        "unit_errors": unit_errors,
        "field_statuses": field_statuses,
        "field_evidence_summary": field_evidence_summary,
    }


async def _sync_structural_member(
    db: AsyncSession,
    *,
    project_id: str,
    owner_id: str,
    classification: MemberClassificationResult,
    fields_map: dict[str, list[ExtractedRecord]],
) -> None:
    """Persist or update authoritative member registry entry on StructuralMember."""
    if not classification.member_found:
        return
    ckey = classification.canonical_key or build_canonical_member_key(
        classification.member_id, classification.member_type, classification.level
    )
    existing = await db.scalar(
        select(StructuralMember).where(
            StructuralMember.project_id == project_id,
            StructuralMember.owner_id == owner_id,
            StructuralMember.canonical_key == ckey,
        )
    )
    if existing is None:
        cand_same_code = (
            await db.scalars(
                select(StructuralMember).where(
                    StructuralMember.project_id == project_id,
                    StructuralMember.owner_id == owner_id,
                    StructuralMember.member_code == classification.member_id,
                )
            )
        ).all()
        existing = next(
            (
                m
                for m in cand_same_code
                if m.canonical_key is None
                or normalize_member_type(m.member_type) == classification.member_type
                or classification.member_type == "unknown"
            ),
            None,
        )
    dims: dict[str, Any] = dict(existing.dimensions_json or {}) if existing else {}
    dims["_classification"] = classification.model_dump()
    for dkey in ("width", "length", "depth", "thickness", "diameter", "clear_cover"):
        if dkey in fields_map and fields_map[dkey]:
            dims[dkey] = fields_map[dkey][0].field_value

    conc = (
        fields_map["concrete_grade"][0].field_value
        if "concrete_grade" in fields_map and fields_map["concrete_grade"]
        else (existing.concrete_grade if existing else None)
    )
    steel = (
        fields_map["steel_grade"][0].field_value
        if "steel_grade" in fields_map and fields_map["steel_grade"]
        else (existing.steel_grade if existing else None)
    )

    if existing and existing.approval_status == "classification_confirmed":
        # Preserve authoritative engineer-confirmed classification status
        return

    approval = (
        "needs_classification_review"
        if classification.needs_human_review
        else (
            "pending_review"
            if existing is None or existing.approval_status == "needs_classification_review"
            else existing.approval_status
        )
    )

    if existing:
        existing.member_type = classification.member_type
        existing.canonical_key = classification.canonical_key or build_canonical_member_key(
            classification.member_id, classification.member_type, classification.level
        )
        existing.level = classification.level or extract_member_level(classification.member_id)
        existing.concrete_grade = conc
        existing.steel_grade = steel
        existing.dimensions_json = dims
        existing.approval_status = approval
    else:
        db.add(
            StructuralMember(
                project_id=project_id,
                owner_id=owner_id,
                member_code=classification.member_id,
                member_type=classification.member_type,
                canonical_key=classification.canonical_key
                or build_canonical_member_key(
                    classification.member_id, classification.member_type, classification.level
                ),
                level=classification.level or extract_member_level(classification.member_id),
                concrete_grade=conc,
                steel_grade=steel,
                units="mm",
                dimensions_json=dims,
                approval_status=approval,
            )
        )


async def check_member_cad_eligibility(
    db: AsyncSession,
    *,
    project_id: str,
    owner_id: str,
    member_id: str,
    drawing_type: str,
) -> dict[str, Any]:
    """Backend-enforced CAD generation eligibility gate for a specific member and drawing type."""
    target_member = member_id.strip().upper()
    project = await db.get(Project, project_id)
    project_default_units = project.default_units if project else "mm"

    docs = (
        await db.scalars(
            select(Document).where(
                Document.project_id == project_id,
                Document.owner_id == owner_id,
            )
        )
    ).all()
    all_records = (
        await db.scalars(
            select(ExtractedRecord).where(
                ExtractedRecord.project_id == project_id,
                ExtractedRecord.owner_id == owner_id,
                ExtractedRecord.verification_status != "rejected",
            )
        )
    ).all()
    existing_member = await db.scalar(
        select(StructuralMember).where(
            StructuralMember.project_id == project_id,
            StructuralMember.owner_id == owner_id,
            StructuralMember.member_code == target_member,
        )
    )

    doc_categories = {d.category for d in docs}
    document_texts = [(d.filename, d.extracted_text or "") for d in docs if d.extracted_text]

    # Exact identity match ONLY (no fuzzy matching!)
    all_member_ids_in_project = {
        r.member_id.strip().upper()
        for r in all_records
        if r.member_id and not is_scope_identifier(r.member_id)
    }
    group_label_ids = detect_group_label_ids(all_member_ids_in_project)

    member_records_all = [
        r
        for r in all_records
        if r.member_id
        and r.member_id.strip().upper() == target_member
        and r.field_value is not None
        and str(r.field_value).strip() != ""
    ]

    # Partition by canonical member type when distinct drawings/members share an identifier (e.g. A1 column vs A1 footing)
    existing_members_all = (
        await db.scalars(
            select(StructuralMember).where(
                StructuralMember.project_id == project_id,
                StructuralMember.owner_id == owner_id,
                StructuralMember.member_code == target_member,
            )
        )
    ).all()
    existing_by_ckey = {
        (m.canonical_key or build_canonical_member_key(m.member_code, m.member_type, m.level)): m
        for m in existing_members_all
    }
    member_buckets = _partition_records_by_canonical_identity(member_records_all, existing_by_ckey)
    selected_bucket = None
    if len(member_buckets) > 1:
        compat_buckets = [
            b
            for b in member_buckets
            if b[2] and is_member_compatible_with_task(b[2], drawing_type)[0]
        ]
        if compat_buckets:
            selected_bucket = compat_buckets[0]
        else:
            selected_bucket = member_buckets[0]
    elif len(member_buckets) == 1:
        selected_bucket = member_buckets[0]

    member_records = selected_bucket[3] if selected_bucket else member_records_all
    if selected_bucket and selected_bucket[2] and selected_bucket[0] in existing_by_ckey:
        existing_member = existing_by_ckey[selected_bucket[0]]
    elif (
        len(member_buckets) > 1
        and selected_bucket
        and selected_bucket[2]
        and existing_member is not None
        and existing_member.approval_status != "classification_confirmed"
        and normalize_member_type(existing_member.member_type) != selected_bucket[2]
    ):
        existing_member = None

    if target_member in group_label_ids or (
        not member_records
        and existing_member is None
        and target_member in detect_group_label_ids(all_member_ids_in_project | {target_member})
    ):
        classification = MemberClassificationResult(
            member_id=target_member,
            member_type="unknown",
            confidence=0.0,
            is_ambiguous=False,
            needs_human_review=False,
            member_found=False,
            classification_source="group_label_only",
            classification_status="not_found",
            review_status="needs_review",
            review_reason=(
                f"'{target_member}' is a member type/group label (individual members exist such as "
                + ", ".join(sorted(m for m in all_member_ids_in_project if m.startswith(f"{target_member}-"))[:4])
                + "). Select an individual member ID."
            ),
        )
    else:
        classification = classify_structural_member(
            member_id=target_member,
            records=member_records,
            context_index=await asyncio.to_thread(build_document_context_index, document_texts),
            existing_member=existing_member,
        )

    # 1. Non-existent member or bare group label -> explicit block (never fabricate footing fields!)
    if not classification.member_found:
        return {
            "eligible": False,
            "status": "GENERATION_BLOCKED",
            "eligibility_code": (
                "GROUP_LABEL_ONLY"
                if classification.classification_source == "group_label_only"
                else "MEMBER_NOT_FOUND"
            ),
            "member_found": False,
            "member_id": target_member,
            "drawing_type": drawing_type,
            "member_type": "unknown",
            "classification_confidence": 0.0,
            "classification_status": "not_found",
            "classification_source": classification.classification_source,
            "review_status": "needs_review",
            "needs_classification_review": False,
            "supporting_sources": [],
            "reasons": [
                classification.review_reason
                or f"Member '{target_member}' does not exist in this project's structural member registry or extracted records."
            ],
            "missing_fields": [],
            "unverified_fields": [],
            "conflicts": [],
            "failed_rules": [
                {
                    "rule_code": "MEMBER_NOT_FOUND",
                    "message": f"Member '{target_member}' was not found in project '{project.code if project else project_id}'.",
                }
            ],
            "unit_errors": [],
            "missing_source_documents": [],
            "field_provenance": [],
            "verified_fields": {},
            "verified_multi": {},
            "source_documents": [],
        }

    # Architectural-only project guard
    if (
        drawing_type != "architectural_plan_review"
        and doc_categories == {"architectural_drawing"}
        and not any(
            r.field_name in {"bottom_bar_diameter", "longitudinal_bar_diameter", "main_bar_diameter"}
            and r.field_value
            for r in all_records
        )
    ):
        return {
            "eligible": False,
            "status": "GENERATION_BLOCKED",
            "eligibility_code": "MISSING_SOURCE_DOCUMENTS",
            "member_found": True,
            "member_id": target_member,
            "drawing_type": drawing_type,
            "member_type": classification.member_type,
            "classification_confidence": classification.confidence,
            "classification_status": classification.classification_status,
            "classification_source": classification.classification_source,
            "review_status": classification.review_status,
            "needs_classification_review": classification.needs_human_review,
            "supporting_sources": classification.supporting_sources,
            "reasons": [
                "Only architectural drawings are present without structural/reinforcement inputs."
            ],
            "missing_fields": [],
            "unverified_fields": [],
            "conflicts": [],
            "failed_rules": [
                {
                    "rule_code": "INPUT_SUFFICIENCY_GUARD",
                    "message": "Architectural drawings alone are insufficient for reinforcement detailing.",
                }
            ],
            "unit_errors": [],
            "missing_source_documents": [
                {"field_name": "*", "message": "No structural or reinforcement documents present."}
            ],
            "field_provenance": [],
            "verified_fields": {},
            "verified_multi": {},
            "source_documents": [],
        }

    # Collect member records (plus explicit project-wide fallback if needed, never untyped/incompatible silently)
    member_specific: dict[str, list[ExtractedRecord]] = defaultdict(list)
    project_wide: dict[str, list[ExtractedRecord]] = defaultdict(list)
    untyped_or_generic_records: list[dict[str, Any]] = []
    missing_source_documents: list[dict[str, Any]] = []

    is_engineer_confirmed_member = (
        classification.classification_status == "confirmed"
        and (
            classification.review_status == "approved"
            or (
                len(member_records) > 0
                and not all(is_generic_or_null_type(r.member_type) for r in member_records)
            )
        )
    )

    for rec in member_records:
        norm_fname = normalize_engineering_field_name(
            rec.field_name,
            member_type=(
                rec.member_type
                if not is_generic_or_null_type(rec.member_type)
                else classification.member_type
            ),
            task_type=drawing_type,
            original_text=rec.original_text,
            source_reference=rec.source_reference,
        )
        if is_generic_or_null_type(rec.member_type):
            untyped_or_generic_records.append(
                {
                    "record_id": rec.id,
                    "field_name": norm_fname,
                    "original_field_name": rec.field_name,
                    "raw_member_type": rec.member_type,
                    "source_reference": rec.source_reference,
                }
            )
            # Only allow generic/null record into field resolution if engineer explicitly approved member classification
            if not (classification.review_status == "approved" and classification.classification_status == "confirmed"):
                member_specific[norm_fname].append(rec)
                continue
        member_specific[norm_fname].append(rec)
        if not _has_valid_provenance(rec, has_project_docs=bool(docs)):
            missing_source_documents.append(
                {
                    "field_name": norm_fname,
                    "record_id": rec.id,
                    "message": f"{target_member}.{norm_fname} has no valid source document or reference.",
                }
            )

    for rec in all_records:
        if rec.field_value is None or str(rec.field_value).strip() == "":
            continue
        raw_mid = (rec.member_id or "").strip().upper()
        norm_fname = normalize_engineering_field_name(
            rec.field_name,
            member_type=classification.member_type,
            task_type=drawing_type,
            original_text=rec.original_text,
            source_reference=rec.source_reference,
        )
        # Allow genuine project-wide materials (concrete/steel) or matching member-type SCOPE records ONLY.
        if (rec.member_id is None or raw_mid == "PROJECT") and norm_fname in {
            "concrete_grade",
            "steel_grade",
        }:
            project_wide[norm_fname].append(rec)
        elif raw_mid == f"SCOPE:{classification.member_type.upper()}":
            project_wide[norm_fname].append(rec)

    fields_map: dict[str, list[ExtractedRecord]] = {}
    for fname in set(member_specific) | set(project_wide):
        fields_map[fname] = (
            member_specific[fname] if member_specific.get(fname) else project_wide[fname]
        )

    is_compatible, compat_reason = is_member_compatible_with_task(
        classification.member_type, drawing_type
    )

    # Use member's own schema when known & incompatible so we never report bogus footing missing fields on a slab/column!
    if not is_compatible and classification.member_type != "unknown":
        required_specs = get_member_required_specs(classification.member_type, drawing_type)
    else:
        required_specs = get_member_required_specs(classification.member_type, drawing_type)

    required_names = [spec[0] for spec in required_specs]

    eval_res = _evaluate_member_records(
        member_id=target_member,
        member_type=classification.member_type,
        task_type=drawing_type,
        fields_map=fields_map,
        required_specs=required_specs if (is_compatible and not classification.needs_human_review) else [],
        project_default_units=project_default_units,
    )

    # Track provenance for every field associated with this member
    field_provenance = _format_extracted_values(
        fields_map, project_default_units=project_default_units
    )

    # Check relationship conflicts explicitly targeting this member (without blocking unrelated members!)
    rel_recs_by_scope: dict[str, list[ExtractedRecord]] = defaultdict(list)
    for rec in all_records:
        if rec.member_id and rec.member_id.strip().upper().startswith("SCOPE:REL:"):
            rel_recs_by_scope[rec.member_id.strip().upper()].append(rec)
    for rel_scope_id, rel_recs in sorted(rel_recs_by_scope.items()):
        if not any(
            (r.field_value or "").strip().upper() == target_member for r in rel_recs
        ):
            continue
        assigned_vals = {
            (r.field_value or "").strip().upper() for r in rel_recs if r.field_value
        }
        if len(assigned_vals) > 1 or any(r.verification_status == "conflicting" for r in rel_recs):
            eval_res["conflicts"].append(
                {
                    "field_name": f"relationship:{rel_scope_id}",
                    "message": (
                        f"Column-to-footing relationship conflict on {rel_scope_id} affecting '{target_member}': "
                        + ", ".join(
                            f"{r.field_value} ({r.source_reference or 'unknown'})"
                            for r in rel_recs
                        )
                    ),
                    "values": [
                        {
                            "record_id": r.id,
                            "value": r.field_value,
                            "unit": r.unit,
                            "source": r.source_reference,
                            "verification_status": r.verification_status,
                        }
                        for r in rel_recs
                    ],
                }
            )

    # Enforce classification review, untyped/generic rejection, and task compatibility
    if untyped_or_generic_records and classification.review_status != "approved":
        classification_pending_msg = (
            f"Member '{target_member}' contains {len(untyped_or_generic_records)} record(s) with null or generic member_type "
            f"and requires explicit engineer classification confirmation."
        )
        eval_res["failed_rules"].append(
            {"rule_code": "CLASSIFICATION_PENDING", "message": classification_pending_msg}
        )
    elif classification.needs_human_review or not is_engineer_confirmed_member:
        eval_res["failed_rules"].append(
            {
                "rule_code": "MEMBER_CLASSIFICATION_REVIEW",
                "message": classification.review_reason
                or f"Member '{target_member}' classification ({classification.member_type}) requires engineer confirmation.",
            }
        )
    elif not is_compatible and compat_reason:
        eval_res["failed_rules"].append(
            {
                "rule_code": "TASK_MEMBER_MISMATCH",
                "message": compat_reason,
            }
        )

    if missing_source_documents:
        eval_res["failed_rules"].append(
            {
                "rule_code": "MISSING_SOURCE_DOCUMENTS",
                "message": f"{len(missing_source_documents)} field(s) lack traceable source document provenance.",
            }
        )

    # Block CAD readiness when relevant documents still have unresolved/partial/quota-blocked extraction chunks
    incomplete_chunks = (
        await db.scalars(
            select(ExtractionChunk).where(
                ExtractionChunk.project_id == project_id,
                ExtractionChunk.owner_id == owner_id,
                ExtractionChunk.status.in_(
                    ["failed", "retry_pending", "blocked_by_quota", "processing", "pending"]
                ),
                or_(
                    ExtractionChunk.last_error_category.is_(None),
                    ExtractionChunk.last_error_category != "not_configured",
                ),
            )
        )
    ).all()
    relevant_doc_ids = {
        d.id
        for d in docs
        if drawing_type == "architectural_plan_review" or d.category != "architectural_drawing"
    }
    relevant_incomplete = [c for c in incomplete_chunks if c.document_id in relevant_doc_ids]
    extraction_incomplete = bool(relevant_incomplete)
    if extraction_incomplete:
        affected_doc_names = sorted(
            {
                d.filename
                for d in docs
                if d.id in {c.document_id for c in relevant_incomplete}
            }
        )
        eval_res["failed_rules"].append(
            {
                "rule_code": "EXTRACTION_INCOMPLETE",
                "message": (
                    f"{len(relevant_incomplete)} extraction chunk(s) remain incomplete/failed/blocked on "
                    f"{', '.join(affected_doc_names[:3])}; retry failed chunks before CAD generation."
                ),
            }
        )

    unverified_fields: list[dict[str, Any]] = []
    verified_fields: dict[str, ExtractedRecord] = {}
    verified_multi: dict[str, list[ExtractedRecord]] = defaultdict(list)

    for fname, recs in fields_map.items():
        verified_list = [
            r
            for r in recs
            if r.verification_status in ELIGIBLE_VERIFICATION_STATUSES and not r.is_inferred
        ]
        if verified_list:
            # Never populate verified_fields if that field carries an unresolved conflict or unit error
            if any(c["field_name"] == fname for c in eval_res["conflicts"]):
                continue
            verified_fields[fname] = verified_list[0]
            verified_multi[fname] = verified_list
        elif fname in required_names or fname in member_specific:
            unverified_fields.append(
                {
                    "field_name": fname,
                    "original_field_name": recs[0].field_name,
                    "record_id": recs[0].id,
                    "value": recs[0].field_value,
                    "unit": recs[0].unit,
                    "verification_status": recs[0].verification_status,
                    "extraction_method": recs[0].extraction_method,
                    "source_reference": recs[0].source_reference,
                }
            )

    target_canonical_key = (
        (selected_bucket[0] if selected_bucket else None)
        or classification.canonical_key
        or build_canonical_member_key(
            target_member,
            classification.member_type,
            classification.level or extract_member_level(target_member),
        )
    )
    # Enforce EngineeringPropertyReview overrides (conflict / needs_clarification / rejected)
    # Load project/owner-scoped rows and filter by exact canonical identity below; legacy
    # rows without a canonical key are only matched when member_id and member_type agree.
    prop_reviews = (
        await db.scalars(
            select(EngineeringPropertyReview).where(
                EngineeringPropertyReview.project_id == project_id,
                EngineeringPropertyReview.owner_id == owner_id,
            )
        )
    ).all()
    for prev in prop_reviews:
        if not _property_review_matches_identity(
            prev,
            canonical_key=target_canonical_key,
            member_id=target_member,
            member_type=classification.member_type,
        ):
            continue
        pf = prev.canonical_field
        if prev.review_status == "conflict" and not any(
            c["field_name"] == pf for c in eval_res["conflicts"]
        ):
            eval_res["conflicts"].append(
                {
                    "field_name": pf,
                    "message": f"Engineer flagged conflict on {target_member}.{pf}: {prev.review_notes or 'requires resolution'}",
                    "values": [],
                }
            )
            verified_fields.pop(pf, None)
        elif prev.review_status == "needs_clarification":
            verified_fields.pop(pf, None)
            if not any(u["field_name"] == pf for u in unverified_fields):
                unverified_fields.append(
                    {
                        "field_name": pf,
                        "record_id": prev.id,
                        "value": prev.consolidated_value,
                        "unit": prev.consolidated_unit,
                        "verification_status": "needs_clarification",
                        "extraction_method": "property_review",
                        "source_reference": prev.review_notes or "Marked needs clarification",
                    }
                )
        elif prev.review_status == "rejected":
            verified_fields.pop(pf, None)
            if pf in required_names and not any(
                m["field_name"] == pf for m in eval_res["missing_items"]
            ):
                eval_res["missing_items"].append(
                    {
                        "field_name": pf,
                        "description": f"{target_member}.{pf} was rejected during review and requires a verified replacement.",
                    }
                )

    reasons: list[str] = []
    if eval_res["conflicts"]:
        reasons.append(f"{len(eval_res['conflicts'])} unresolved conflict(s) for {target_member}.")
    if eval_res["failed_rules"]:
        reasons.extend(r["message"] for r in eval_res["failed_rules"])
    if eval_res["missing_items"]:
        reasons.append(
            "Missing required fields: "
            + ", ".join(m["field_name"] for m in eval_res["missing_items"])
        )
    if unverified_fields:
        reasons.append(
            "Unverified / review-pending fields: "
            + ", ".join(u["field_name"] for u in unverified_fields)
        )

    # Clear status + distinct eligibility_code
    has_cls_pending = (
        classification.needs_human_review
        or not is_engineer_confirmed_member
        or (bool(untyped_or_generic_records) and classification.review_status != "approved")
    )
    if has_cls_pending:
        gate_status = "GENERATION_BLOCKED"
        eligibility_code = "CLASSIFICATION_PENDING"
    elif not is_compatible:
        gate_status = "GENERATION_BLOCKED"
        eligibility_code = "UNSUPPORTED_TASK_COMBINATION"
    elif eval_res["unit_errors"]:
        gate_status = "GENERATION_BLOCKED"
        eligibility_code = "UNIT_VALIDATION_ERROR"
    elif eval_res["conflicts"]:
        gate_status = "CONFLICTING_DATA"
        eligibility_code = "CONFLICTING_DATA"
    elif missing_source_documents:
        gate_status = "GENERATION_BLOCKED"
        eligibility_code = "MISSING_SOURCE_DOCUMENTS"
    elif extraction_incomplete:
        gate_status = "GENERATION_BLOCKED"
        eligibility_code = "EXTRACTION_INCOMPLETE"
    elif eval_res["failed_rules"]:
        gate_status = "GENERATION_BLOCKED"
        eligibility_code = "GENERATION_BLOCKED"
    elif eval_res["missing_items"]:
        gate_status = "INCOMPLETE"
        eligibility_code = "MISSING_REQUIRED_DATA"
    elif unverified_fields:
        gate_status = "NEEDS_REVIEW"
        eligibility_code = "UNVERIFIED_DATA"
    else:
        gate_status = "CAD_READY"
        eligibility_code = "CAD_READY"

    source_docs = sorted(
        {r.source_reference for r in verified_fields.values() if r.source_reference}
    )

    return {
        "eligible": gate_status == "CAD_READY",
        "status": gate_status,
        "eligibility_code": eligibility_code,
        "member_found": True,
        "member_id": target_member,
        "drawing_type": drawing_type,
        "member_type": classification.member_type,
        "classification_confidence": classification.confidence,
        "classification_status": classification.classification_status,
        "classification_source": classification.classification_source,
        "review_status": classification.review_status,
        "needs_classification_review": has_cls_pending,
        "supporting_sources": classification.supporting_sources,
        "reasons": reasons,
        "missing_fields": eval_res["missing_items"],
        "unverified_fields": unverified_fields,
        "conflicts": eval_res["conflicts"],
        "failed_rules": eval_res["failed_rules"],
        "unit_errors": eval_res["unit_errors"],
        "missing_source_documents": missing_source_documents,
        "field_provenance": field_provenance,
        "verified_fields": verified_fields,
        "verified_multi": dict(verified_multi),
        "source_documents": source_docs,
    }


async def run_deterministic_validation(
    db: AsyncSession,
    *,
    project_id: str,
    owner_id: str,
    task_type: str,
    selected_members: list[str] | None = None,
) -> dict[str, Any]:
    """Run member-aware deterministic classification, unit conversion, conflict, and bounds checks."""
    project = await db.get(Project, project_id)
    project_default_units = project.default_units if project else "mm"

    docs = (
        await db.scalars(
            select(Document).where(
                Document.project_id == project_id,
                Document.owner_id == owner_id,
            )
        )
    ).all()
    all_project_records = (
        await db.scalars(
            select(ExtractedRecord).where(
                ExtractedRecord.project_id == project_id,
                ExtractedRecord.owner_id == owner_id,
            )
        )
    ).all()
    records = [r for r in all_project_records if r.verification_status != "rejected"]
    record_metrics = {
        "total_records": len(all_project_records),
        "verified_records": sum(1 for r in all_project_records if r.verification_status == "verified"),
        "unverified_records": sum(1 for r in all_project_records if r.verification_status == "unverified"),
        "conflicting_records": sum(1 for r in all_project_records if r.verification_status == "conflicting"),
        "rejected_records": sum(1 for r in all_project_records if r.verification_status == "rejected"),
    }
    existing_members = (
        await db.scalars(
            select(StructuralMember).where(
                StructuralMember.project_id == project_id,
                StructuralMember.owner_id == owner_id,
            )
        )
    ).all()
    prop_reviews_all = (
        await db.scalars(
            select(EngineeringPropertyReview).where(
                EngineeringPropertyReview.project_id == project_id,
                EngineeringPropertyReview.owner_id == owner_id,
            )
        )
    ).all()
    members_by_code = {m.member_code.strip().upper(): m for m in existing_members}
    members_by_ckey = {
        (m.canonical_key or build_canonical_member_key(m.member_code, m.member_type, m.level)): m
        for m in existing_members
    }

    # Load existing missing items so we update/resolve in-place without duplicating across runs
    existing_missing_rows = (
        await db.scalars(
            select(MissingInformation).where(
                MissingInformation.project_id == project_id,
                MissingInformation.owner_id == owner_id,
                MissingInformation.task_type == task_type,
            )
        )
    ).all()
    existing_missing_map: dict[tuple[str | None, str], MissingInformation] = {}
    duplicate_ids_to_delete: list[str] = []
    for row in existing_missing_rows:
        key = (row.member_id.upper() if row.member_id else None, row.field_name)
        if key in existing_missing_map:
            duplicate_ids_to_delete.append(row.id)
        else:
            existing_missing_map[key] = row
    if duplicate_ids_to_delete:
        await db.execute(
            delete(MissingInformation).where(MissingInformation.id.in_(duplicate_ids_to_delete))
        )

    await db.execute(
        delete(ValidationResult).where(
            ValidationResult.project_id == project_id,
            ValidationResult.owner_id == owner_id,
            ValidationResult.task_type == task_type,
        )
    )

    doc_categories = {d.category for d in docs}
    document_texts = [(d.filename, d.extracted_text or "") for d in docs if d.extracted_text]

    default_task_specs = TASK_REQUIRED_FIELDS.get(
        task_type, TASK_REQUIRED_FIELDS["footing_reinforcement_detail"]
    )
    required_fields = [f for f, _ in default_task_specs]

    validation_rows: list[ValidationResult] = []
    compatible_members_out: list[dict[str, Any]] = []
    excluded_members_out: list[dict[str, Any]] = []
    classification_review_out: list[dict[str, Any]] = []
    active_missing_keys: dict[tuple[str | None, str], tuple[str, str]] = {}
    resolved_sources_by_key: dict[tuple[str | None, str], str] = {}

    if (
        task_type != "architectural_plan_review"
        and doc_categories == {"architectural_drawing"}
        and not any(
            r.field_name in {"bottom_bar_diameter", "longitudinal_bar_diameter", "main_bar_diameter"}
            and r.field_value
            for r in records
        )
    ):
        validation_rows.append(
            ValidationResult(
                project_id=project_id,
                owner_id=owner_id,
                task_type=task_type,
                member_id=None,
                rule_code="INPUT_SUFFICIENCY_GUARD",
                status="failed",
                message=(
                    "Only architectural drawings are present without structural/reinforcement inputs. "
                    "Architectural drawings alone are insufficient for reinforcement detailing."
                ),
            )
        )

    raw_by_member: dict[str, list[ExtractedRecord]] = defaultdict(list)
    by_member_fields: dict[str, dict[str, list[ExtractedRecord]]] = defaultdict(
        lambda: defaultdict(list)
    )
    scope_fields: dict[str, dict[str, list[ExtractedRecord]]] = defaultdict(
        lambda: defaultdict(list)
    )

    for rec in records:
        if rec.field_value is None or str(rec.field_value).strip() == "":
            continue
        m_key = (rec.member_id or "PROJECT").strip().upper()
        if is_scope_identifier(m_key):
            scope_fields[re.sub(r"\s+", "-", m_key) or "PROJECT"][rec.field_name].append(rec)
        else:
            raw_by_member[m_key].append(rec)
            by_member_fields[m_key][rec.field_name].append(rec)

    # Demote bare group labels (e.g. 'F1') to GROUP:F1 scope when concrete child members ('F1-A1') exist
    group_label_ids = detect_group_label_ids(set(raw_by_member.keys()))
    for grp_id in sorted(group_label_ids):
        grp_recs = raw_by_member.pop(grp_id, [])
        by_member_fields.pop(grp_id, None)
        for gr in grp_recs:
            scope_fields[f"GROUP:{grp_id}"][gr.field_name].append(gr)
        stale_grp_member = members_by_code.pop(grp_id, None)
        if stale_grp_member is not None and stale_grp_member.approval_status != "classification_confirmed":
            await db.delete(stale_grp_member)

    canonical_buckets = _partition_records_by_canonical_identity(
        [r for mid, rs in raw_by_member.items() for r in rs],
        members_by_ckey,
    )

    selected_filter = (
        {m.strip().upper() for m in selected_members if m.strip()}
        if selected_members
        else None
    )

    conflict_count = 0
    excluded_conflict_count = 0
    duplicate_evidence_count = 0
    task_conflict_groups: list[dict[str, Any]] = []
    missing_field_explanations: list[dict[str, Any]] = []
    failed_bounds = 0
    available_fields: set[str] = set()
    relevant_records_for_review: list[ExtractedRecord] = []

    # Evaluate span / scope records strictly for task-applicable conflicts & unit validity
    for scope_id, s_fields in sorted(scope_fields.items()):
        scope_eval = _evaluate_member_records(
            member_id=scope_id,
            member_type="unknown",
            task_type=task_type,
            fields_map=s_fields,
            required_specs=[],
            project_default_units=project_default_units,
        )
        duplicate_evidence_count += int(scope_eval.get("duplicate_evidence_count") or 0)
        scope_applicable = _is_scope_applicable_to_task(scope_id, s_fields, task_type)
        if not scope_applicable:
            excluded_conflict_count += len(scope_eval["conflicts"])
            continue
        for conflict in scope_eval["conflicts"]:
            conflict_count += 1
            task_conflict_groups.append(conflict)
            validation_rows.append(
                ValidationResult(
                    project_id=project_id,
                    owner_id=owner_id,
                    task_type=task_type,
                    member_id=scope_id,
                    rule_code="CROSS_DOC_CONFLICT",
                    status="conflict",
                    message=conflict["message"],
                    details={"values": conflict["values"], "group": conflict},
                )
            )
        for failed in scope_eval["failed_rules"]:
            failed_bounds += 1
            validation_rows.append(
                ValidationResult(
                    project_id=project_id,
                    owner_id=owner_id,
                    task_type=task_type,
                    member_id=scope_id,
                    rule_code=failed["rule_code"],
                    status="failed",
                    message=failed["message"],
                )
            )

    if not canonical_buckets:
        if not scope_fields and task_type != "all_members_validation":
            for fname, desc in default_task_specs:
                active_missing_keys[(None, fname)] = ("critical", desc)
    else:
        context_index = await asyncio.to_thread(build_document_context_index, document_texts)
        all_member_id_set = set(raw_by_member.keys())
        for m_idx, (ckey, member_id, explicit_bucket_type, m_records) in enumerate(canonical_buckets):
            if m_idx > 0 and m_idx % 25 == 0:
                await asyncio.sleep(0)

            reg_member = members_by_ckey.get(ckey) or members_by_code.get(member_id)
            if (
                reg_member is not None
                and explicit_bucket_type
                and normalize_member_type(reg_member.member_type) != explicit_bucket_type
                and ckey not in members_by_ckey
            ):
                reg_member = None

            cls_res = classify_structural_member(
                member_id=member_id,
                records=m_records,
                context_index=context_index,
                existing_member=reg_member,
            )
            if explicit_bucket_type and len(canonical_buckets) > 1 and cls_res.member_type != explicit_bucket_type:
                # Preserve distinct canonical identity when separate drawings split A1 column vs A1 footing
                if reg_member is None or reg_member.approval_status != "classification_confirmed":
                    cls_res = classify_structural_member(
                        member_id=member_id,
                        records=m_records,
                        context_index=context_index,
                        existing_member=None,
                    )

            eff_member_type = (
                cls_res.member_type
                if cls_res.member_type != "unknown"
                else explicit_bucket_type
            )
            fields_map: dict[str, list[ExtractedRecord]] = defaultdict(list)
            for r in m_records:
                rec_type = (
                    r.member_type
                    if not is_generic_or_null_type(r.member_type)
                    else eff_member_type
                )
                norm_f = normalize_engineering_field_name(
                    r.field_name,
                    member_type=rec_type,
                    task_type=task_type,
                    original_text=r.original_text,
                    source_reference=r.source_reference,
                )
                fields_map[norm_f].append(r)

            await _sync_structural_member(
                db,
                project_id=project_id,
                owner_id=owner_id,
                classification=cls_res,
                fields_map=fields_map,
            )

            # Controlled alias mapping: only pull missing fields from an engineer-approved compatible alias target
            if reg_member and isinstance(getattr(reg_member, "aliases_json", None), list):
                for alias_entry in reg_member.aliases_json:
                    if not isinstance(alias_entry, dict) or alias_entry.get("status") != "approved":
                        continue
                    target_id = str(alias_entry.get("target_member_id") or "").strip().upper()
                    target_type = normalize_member_type(alias_entry.get("target_member_type"))
                    if target_id and target_id in by_member_fields and (
                        target_type == "unknown" or target_type == cls_res.member_type
                    ):
                        for afname, arecs in by_member_fields[target_id].items():
                            norm_af = normalize_engineering_field_name(
                                afname,
                                member_type=eff_member_type,
                                task_type=task_type,
                                original_text=arecs[0].original_text if arecs else None,
                                source_reference=arecs[0].source_reference if arecs else None,
                            )
                            if norm_af not in fields_map:
                                fields_map[norm_af] = arecs

            member_specs = get_member_required_specs(cls_res.member_type, task_type)
            member_eval = _evaluate_member_records(
                member_id=member_id,
                member_type=cls_res.member_type,
                task_type=task_type,
                fields_map=fields_map,
                required_specs=member_specs,
                project_default_units=project_default_units,
            )
            for prev in prop_reviews_all:
                pf = prev.canonical_field
                if not _property_review_matches_identity(
                    prev,
                    canonical_key=cls_res.canonical_key,
                    member_id=member_id,
                    member_type=cls_res.member_type,
                ):
                    continue
                if prev.review_status == "conflict" and not any(
                    c["field_name"] == pf for c in member_eval["conflicts"]
                ):
                    member_eval["conflicts"].append(
                        {
                            "group_key": f"{cls_res.canonical_key or member_id}:{pf}::",
                            "member_id": member_id,
                            "canonical_member_key": cls_res.canonical_key,
                            "member_type": cls_res.member_type,
                            "field_name": pf,
                            "conflict_type": "flagged_conflict",
                            "message": f"Engineer flagged conflict on {member_id}.{pf}: {prev.review_notes or 'requires resolution'}",
                            "values": [],
                        }
                    )
                    member_eval["field_statuses"][pf] = "conflicting"
                elif prev.review_status == "needs_clarification":
                    member_eval["field_statuses"][pf] = "needs_clarification"
                elif prev.review_status == "rejected":
                    member_eval["field_statuses"][pf] = "rejected"
                    req_desc = next((d for f, d, *_ in member_specs if f == pf), None)
                    if req_desc and not any(m["field_name"] == pf for m in member_eval["missing_items"]):
                        member_eval["missing_items"].append({"field_name": pf, "description": req_desc})
            duplicate_evidence_count += int(member_eval.get("duplicate_evidence_count") or 0)
            extracted_vals = _format_extracted_values(
                fields_map, project_default_units=project_default_units
            )

            is_compat, compat_reason = is_member_compatible_with_task(
                cls_res.member_type, task_type
            )
            filtered_out_by_user = bool(
                selected_filter is not None and member_id not in selected_filter
            )

            if cls_res.needs_human_review:
                cand_notes = find_related_member_candidates(
                    expected_member_id=member_id,
                    expected_member_type=cls_res.member_type,
                    missing_fields=[m["field_name"] for m in member_eval["missing_items"]],
                    all_member_ids=all_member_id_set,
                    records_by_member=raw_by_member,
                    scope_fields=scope_fields,
                    document_texts=document_texts if len(document_texts) <= 30 else None,
                )
                missing_field_explanations.extend(cand_notes)
                classification_review_out.append(
                    {
                        "member_id": member_id,
                        "canonical_key": cls_res.canonical_key,
                        "member_type": cls_res.member_type,
                        "member_type_label": MEMBER_TYPE_LABELS.get(
                            cls_res.member_type, cls_res.member_type
                        ),
                        "level": cls_res.level,
                        "confidence": cls_res.confidence,
                        "classification_status": cls_res.classification_status,
                        "is_ambiguous": cls_res.is_ambiguous,
                        "review_reason": cls_res.review_reason,
                        "candidate_aliases": cand_notes[:4],
                        "evidence": [e.model_dump() for e in cls_res.evidence],
                    }
                )
                validation_rows.append(
                    ValidationResult(
                        project_id=project_id,
                        owner_id=owner_id,
                        task_type=task_type,
                        member_id=member_id,
                        rule_code="MEMBER_CLASSIFICATION_REVIEW",
                        status="failed",
                        message=cls_res.review_reason
                        or f"Member '{member_id}' requires human classification review.",
                        details=cls_res.model_dump(),
                    )
                )
                failed_bounds += 1

            if not is_compat or cls_res.needs_human_review or filtered_out_by_user:
                reason = (
                    cls_res.review_reason
                    if cls_res.needs_human_review
                    else (
                        f"Excluded by member selection filter (not in {', '.join(sorted(selected_filter))})."
                        if filtered_out_by_user and selected_filter
                        else (compat_reason or "Incompatible member type for selected task.")
                    )
                )
                excluded_conflict_count += len(member_eval["conflicts"])
                excluded_members_out.append(
                    {
                        "member_id": member_id,
                        "canonical_key": cls_res.canonical_key,
                        "member_type": cls_res.member_type,
                        "member_type_label": MEMBER_TYPE_LABELS.get(
                            cls_res.member_type, cls_res.member_type
                        ),
                        "level": cls_res.level,
                        "classification_confidence": cls_res.confidence,
                        "classification_status": cls_res.classification_status,
                        "needs_classification_review": cls_res.needs_human_review,
                        "exclusion_reason": reason,
                        "applicable_task": get_compatible_task_for_member_type(cls_res.member_type),
                        "applicable_requirements": [s[0] for s in member_specs],
                        "available_fields": sorted(member_eval["available_fields"]),
                        "missing_fields": member_eval["missing_items"],
                        "conflicts": member_eval["conflicts"],
                        "failed_rules": member_eval["failed_rules"],
                        "extracted_values": extracted_vals,
                        "evidence": [e.model_dump() for e in cls_res.evidence[:4]],
                    }
                )
                continue

            relevant_records_for_review.extend(m_records)
            available_fields |= member_eval["available_fields"]

            for fname, src in member_eval["resolved_sources"].items():
                resolved_sources_by_key[(member_id, fname)] = src

            if member_eval["missing_items"]:
                cand_notes = find_related_member_candidates(
                    expected_member_id=member_id,
                    expected_member_type=cls_res.member_type,
                    missing_fields=[m["field_name"] for m in member_eval["missing_items"]],
                    all_member_ids=all_member_id_set,
                    records_by_member=raw_by_member,
                    scope_fields=scope_fields,
                    document_texts=document_texts if len(document_texts) <= 30 else None,
                )
                missing_field_explanations.extend(cand_notes)

            for missing in member_eval["missing_items"]:
                active_missing_keys[(member_id, missing["field_name"])] = (
                    "critical",
                    missing["description"],
                )

            for conflict in member_eval["conflicts"]:
                conflict_count += 1
                task_conflict_groups.append(conflict)
                validation_rows.append(
                    ValidationResult(
                        project_id=project_id,
                        owner_id=owner_id,
                        task_type=task_type,
                        member_id=member_id,
                        rule_code="CROSS_DOC_CONFLICT",
                        status="conflict",
                        message=conflict["message"],
                        details={"values": conflict["values"], "group": conflict},
                    )
                )

            for failed in member_eval["failed_rules"]:
                failed_bounds += 1
                validation_rows.append(
                    ValidationResult(
                        project_id=project_id,
                        owner_id=owner_id,
                        task_type=task_type,
                        member_id=member_id,
                        rule_code=failed["rule_code"],
                        status="failed",
                        message=failed["message"],
                    )
                )

            member_unverified_evidence = sum(
                1
                for r in m_records
                if r.verification_status not in ELIGIBLE_VERIFICATION_STATUSES or r.is_inferred
            )
            member_unverified = sum(
                1
                for st in member_eval["field_statuses"].values()
                if st in {"unverified", "needs_clarification"}
            )
            if member_eval["conflicts"]:
                m_status = "Conflicting Data"
            elif member_eval["failed_rules"]:
                m_status = "Generation Blocked"
            elif member_eval["missing_items"]:
                m_status = "Incomplete"
            elif member_unverified > 0:
                m_status = "Needs Review"
            else:
                m_status = "Ready for Generation"

            compatible_members_out.append(
                {
                    "member_id": member_id,
                    "canonical_key": cls_res.canonical_key,
                    "member_type": cls_res.member_type,
                    "member_type_label": MEMBER_TYPE_LABELS.get(
                        cls_res.member_type, cls_res.member_type
                    ),
                    "level": cls_res.level,
                    "classification_confidence": cls_res.confidence,
                    "classification_status": cls_res.classification_status,
                    "needs_classification_review": cls_res.needs_human_review,
                    "applicable_requirements": [s[0] for s in member_specs],
                    "available_fields": sorted(member_eval["available_fields"]),
                    "missing_fields": member_eval["missing_items"],
                    "conflicts": member_eval["conflicts"],
                    "failed_rules": member_eval["failed_rules"],
                    "extracted_values": extracted_vals,
                    "field_statuses": member_eval["field_statuses"],
                    "field_evidence_summary": member_eval["field_evidence_summary"],
                    "duplicate_evidence_count": int(
                        member_eval.get("duplicate_evidence_count") or 0
                    ),
                    "unverified_count": member_unverified,
                    "unverified_evidence_count": member_unverified_evidence,
                    "status": m_status,
                    "evidence": [e.model_dump() for e in cls_res.evidence[:4]],
                }
            )

        if (
            not compatible_members_out
            and excluded_members_out
            and task_type != "all_members_validation"
        ):
            task_label = TASK_COMPATIBILITY_REGISTRY.get(task_type, {}).get("label", task_type)
            validation_rows.append(
                ValidationResult(
                    project_id=project_id,
                    owner_id=owner_id,
                    task_type=task_type,
                    member_id=None,
                    rule_code="NO_COMPATIBLE_MEMBERS",
                    status="failed",
                    message=(
                        f"No structural members compatible with '{task_label}' were found. "
                        f"{len(excluded_members_out)} member(s) of other types were excluded without applying incompatible rules."
                    ),
                )
            )

    # Sync MissingInformation rows without creating duplicates
    unresolved_missing_rows: list[MissingInformation] = []
    for key, (sev, desc) in active_missing_keys.items():
        m_id, f_name = key
        existing_row = existing_missing_map.pop(key, None)
        if existing_row is not None:
            existing_row.severity = sev
            existing_row.description = desc
            existing_row.is_resolved = False
            existing_row.resolution_source = None
            unresolved_missing_rows.append(existing_row)
        else:
            new_row = MissingInformation(
                project_id=project_id,
                owner_id=owner_id,
                task_type=task_type,
                member_id=m_id,
                field_name=f_name,
                severity=sev,
                description=desc,
                is_resolved=False,
            )
            db.add(new_row)
            unresolved_missing_rows.append(new_row)

    compatible_ids_set = {m["member_id"] for m in compatible_members_out}
    stale_ids_to_delete: list[str] = []
    for (m_id, f_name), old_row in existing_missing_map.items():
        if (m_id is not None and m_id in compatible_ids_set) or (
            m_id,
            f_name,
        ) in resolved_sources_by_key:
            old_row.is_resolved = True
            old_row.resolution_source = resolved_sources_by_key.get(
                (m_id, f_name), "verified_or_extracted_input"
            )
        else:
            stale_ids_to_delete.append(old_row.id)
    if stale_ids_to_delete:
        await db.execute(
            delete(MissingInformation).where(MissingInformation.id.in_(stale_ids_to_delete))
        )

    unverified_evidence_count = sum(
        1
        for r in (relevant_records_for_review if raw_by_member else records)
        if r.verification_status not in ELIGIBLE_VERIFICATION_STATUSES or r.is_inferred
    )
    if compatible_members_out:
        unverified_count = sum(int(m.get("unverified_count") or 0) for m in compatible_members_out)
    else:
        unverified_count = len(
            {
                (
                    (r.member_id or "PROJECT").strip().upper(),
                    normalize_engineering_field_name(
                        r.field_name,
                        member_type=r.member_type,
                        task_type=task_type,
                        original_text=r.original_text,
                        source_reference=r.source_reference,
                    ),
                )
                for r in (relevant_records_for_review if raw_by_member else records)
                if r.verification_status not in ELIGIBLE_VERIFICATION_STATUSES or r.is_inferred
            }
        )

    if (
        not unresolved_missing_rows
        and conflict_count == 0
        and failed_bounds == 0
        and not validation_rows
    ):
        validation_rows.append(
            ValidationResult(
                project_id=project_id,
                owner_id=owner_id,
                task_type=task_type,
                member_id=None,
                rule_code="DETERMINISTIC_SUITE_PASSED",
                status="passed",
                message="All task-specific dimensions, bar parameters, and consistency rules passed.",
            )
        )

    # Surface incomplete/partial/quota-blocked extraction chunks in deterministic validation
    val_incomplete_chunks = (
        await db.scalars(
            select(ExtractionChunk).where(
                ExtractionChunk.project_id == project_id,
                ExtractionChunk.owner_id == owner_id,
                ExtractionChunk.status.in_(
                    ["failed", "retry_pending", "blocked_by_quota", "processing", "pending"]
                ),
                or_(
                    ExtractionChunk.last_error_category.is_(None),
                    ExtractionChunk.last_error_category != "not_configured",
                ),
            )
        )
    ).all()
    if val_incomplete_chunks:
        validation_rows.append(
            ValidationResult(
                project_id=project_id,
                owner_id=owner_id,
                task_type=task_type,
                member_id=None,
                rule_code="EXTRACTION_INCOMPLETE",
                status="failed",
                message=(
                    f"{len(val_incomplete_chunks)} AI extraction chunk(s) remain incomplete/failed/blocked_by_quota. "
                    "Retry failed chunks in AI Processing before finalizing CAD readiness."
                ),
                details={"incomplete_chunk_count": len(val_incomplete_chunks)},
            )
        )

    for row in validation_rows:
        db.add(row)
    await db.flush()

    if conflict_count > 0:
        overall_status = "Conflicting Data"
    elif failed_bounds > 0 or any(v.status == "failed" for v in validation_rows):
        overall_status = "Generation Blocked"
    elif unresolved_missing_rows:
        overall_status = "Incomplete"
    elif unverified_count > 0:
        overall_status = "Needs Review"
    else:
        overall_status = "Ready for Generation"

    participating_ids = {
        str(v.get("record_id"))
        for grp in task_conflict_groups
        for v in (grp.get("values") or [])
        if v.get("record_id")
    }
    record_metrics["unverified_fields"] = unverified_count
    record_metrics["unverified_evidence_records"] = unverified_evidence_count
    record_metrics["total_canonical_fields"] = sum(
        len(m.get("field_statuses") or {}) for m in compatible_members_out
    )
    record_metrics["duplicate_evidence"] = duplicate_evidence_count
    record_metrics["conflict_groups"] = conflict_count
    record_metrics["participating_conflict_records"] = len(participating_ids)

    return {
        "project_id": project_id,
        "task_type": task_type,
        "overall_status": overall_status,
        "available_inputs": sorted(available_fields),
        "required_inputs": required_fields,
        "missing_items": unresolved_missing_rows,
        "validation_results": validation_rows,
        "conflict_count": conflict_count,
        "unverified_count": unverified_count,
        "unverified_fields_count": unverified_count,
        "unverified_evidence_count": unverified_evidence_count,
        "compatible_members": compatible_members_out,
        "excluded_members": excluded_members_out,
        "members_needing_classification_review": classification_review_out,
        "conflict_groups": task_conflict_groups,
        "duplicate_evidence_count": duplicate_evidence_count,
        "participating_conflict_records_count": len(participating_ids),
        "project_conflict_groups_count": conflict_count + excluded_conflict_count,
        "incomplete_chunks_count": len(val_incomplete_chunks),
        "missing_field_explanations": missing_field_explanations,
        "record_metrics": record_metrics,
    }
