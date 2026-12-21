from collections import defaultdict
from dataclasses import dataclass

from app.engineering.field_normalization import normalize_engineering_field_name
from app.engineering.member_taxonomy import extract_reinforcement_context
from app.engineering.units import (
    COUNT_FIELDS,
    DIMENSIONAL_FIELDS,
    parse_count_value,
    parse_dimensional_value_to_mm,
)
from app.extraction.schemas import ExtractedFieldItem

# Schedule/BBS fields where one member legitimately carries multiple distinct rows (bar marks, bend legs, cut lengths)
MULTI_VALUE_RECONCILE_FIELDS: set[str] = {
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
    "arch_width",
    "arch_height",
}


@dataclass
class ReconciliationOutcome:
    items: list[ExtractedFieldItem]
    ai_count: int
    deterministic_count: int
    reconciled_count: int
    conflict_count: int


def _normalize_comparable_value(item: ExtractedFieldItem) -> str:
    val = (item.field_value or "").strip()
    if not val:
        return ""
    fname = item.field_name.strip().lower()
    if fname in DIMENSIONAL_FIELDS or fname == "bbs_bar_diameter":
        mm, _, err = parse_dimensional_value_to_mm(
            val,
            item.unit,
            project_default_units="mm",
            field_name=fname,
        )
        if err is None and mm is not None:
            return f"mm:{round(mm, 3)}"
    if fname in COUNT_FIELDS:
        cnt, err = parse_count_value(val, item.unit)
        if err is None and cnt is not None:
            return f"cnt:{cnt}"
    return f"str:{val.upper()}"


def _tag_method(item: ExtractedFieldItem, default_method: str) -> ExtractedFieldItem:
    if item.extraction_method:
        return item
    return item.model_copy(update={"extraction_method": default_method})


def reconcile_extractions(
    *,
    ai_items: list[ExtractedFieldItem],
    deterministic_items: list[ExtractedFieldItem],
    default_ai_method: str = "gemini_structured_extraction",
    default_det_method: str = "deterministic_regex_extraction",
) -> ReconciliationOutcome:
    """Compare AI and deterministic extractions without inventing values or hiding conflicts.

    - Exact agreements on scalar member fields collapse into one `merged_extraction` record
      carrying evidence notes from both sources.
    - Disagreements preserve BOTH values with their true extraction methods and conflict notes.
    - Multi-row BBS schedule fields reconcile identical `(member_id, field_name, value)` pairs
      while keeping distinct bar-mark rows separate.
    """
    tagged_ai = [_tag_method(i, default_ai_method) for i in ai_items if (i.field_value or "").strip()]
    tagged_det = [
        _tag_method(i, default_det_method) for i in deterministic_items if (i.field_value or "").strip()
    ]

    ai_count = len(tagged_ai)
    det_count = len(tagged_det)

    grouped_ai: dict[tuple[str, str, str, str], list[ExtractedFieldItem]] = defaultdict(list)
    grouped_det: dict[tuple[str, str, str, str], list[ExtractedFieldItem]] = defaultdict(list)

    for it in tagged_ai:
        norm_field = normalize_engineering_field_name(
            it.field_name,
            member_type=it.member_type,
            original_text=it.original_text,
            source_reference=it.source_reference,
        )
        pos, zone = extract_reinforcement_context(
            norm_field, original_text=it.original_text, source_reference=it.source_reference
        )
        key = (
            (it.member_id or "PROJECT").strip().upper(),
            norm_field,
            pos or "",
            zone or "",
        )
        grouped_ai[key].append(it)
    for it in tagged_det:
        norm_field = normalize_engineering_field_name(
            it.field_name,
            member_type=it.member_type,
            original_text=it.original_text,
            source_reference=it.source_reference,
        )
        pos, zone = extract_reinforcement_context(
            norm_field, original_text=it.original_text, source_reference=it.source_reference
        )
        key = (
            (it.member_id or "PROJECT").strip().upper(),
            norm_field,
            pos or "",
            zone or "",
        )
        grouped_det[key].append(it)

    all_keys = list(dict.fromkeys([*grouped_ai.keys(), *grouped_det.keys()]))
    final_items: list[ExtractedFieldItem] = []
    reconciled_count = 0
    conflict_count = 0

    for m_key, f_key, pos_key, zone_key in all_keys:
        ai_group = grouped_ai.get((m_key, f_key, pos_key, zone_key), [])
        det_group = grouped_det.get((m_key, f_key, pos_key, zone_key), [])

        if f_key in MULTI_VALUE_RECONCILE_FIELDS:
            det_by_val: dict[str, ExtractedFieldItem] = {}
            for dit in det_group:
                det_by_val.setdefault(_normalize_comparable_value(dit), dit)

            used_det_vals: set[str] = set()
            seen_ai_keys: set[tuple[str, str | None]] = set()
            for ait in ai_group:
                norm_v = _normalize_comparable_value(ait)
                dedup_k = (norm_v, ait.source_reference)
                if dedup_k in seen_ai_keys:
                    continue
                seen_ai_keys.add(dedup_k)

                matched_det = det_by_val.get(norm_v)
                if matched_det is not None and norm_v not in used_det_vals:
                    used_det_vals.add(norm_v)
                    reconciled_count += 1
                    final_items.append(
                        ait.model_copy(
                            update={
                                "member_type": ait.member_type or matched_det.member_type,
                                "extraction_method": "merged_extraction",
                                "confidence": max(float(ait.confidence or 0.75), float(matched_det.confidence or 0.9)),
                                "source_reference": ait.source_reference or matched_det.source_reference,
                                "original_text": ait.original_text or matched_det.original_text,
                                "evidence_notes": (
                                    f"Reconciled across {ait.extraction_method} "
                                    f"({ait.source_reference or 'doc'}) and {matched_det.extraction_method} "
                                    f"({matched_det.source_reference or 'doc'})."
                                ),
                            }
                        )
                    )
                else:
                    final_items.append(ait)

            for dit in det_group:
                norm_v = _normalize_comparable_value(dit)
                if norm_v not in used_det_vals:
                    final_items.append(dit)
            continue

        # Scalar engineering field reconciliation
        ai_by_norm: dict[str, ExtractedFieldItem] = {}
        for ait in ai_group:
            ai_by_norm.setdefault(_normalize_comparable_value(ait), ait)
        det_by_norm: dict[str, ExtractedFieldItem] = {}
        for dit in det_group:
            det_by_norm.setdefault(_normalize_comparable_value(dit), dit)

        if ai_by_norm and det_by_norm:
            if len(ai_by_norm) == 1 and len(det_by_norm) == 1:
                (norm_ai, ait), = ai_by_norm.items()
                (norm_det, dit), = det_by_norm.items()
                if norm_ai == norm_det:
                    reconciled_count += 1
                    final_items.append(
                        ait.model_copy(
                            update={
                                "field_name": f_key,
                                "member_type": dit.member_type if ait.member_type in {None, "unknown"} else ait.member_type,
                                "extraction_method": "merged_extraction",
                                "confidence": max(float(ait.confidence or 0.75), float(dit.confidence or 0.9)),
                                "source_reference": ait.source_reference or dit.source_reference,
                                "original_text": ait.original_text or dit.original_text,
                                "evidence_notes": (
                                    f"Reconciled: {ait.extraction_method} ({ait.source_reference or 'doc'}) "
                                    f"and {dit.extraction_method} ({dit.source_reference or 'doc'}) agree on "
                                    f"'{ait.field_value} {ait.unit or ''}'."
                                ).strip(),
                            }
                        )
                    )
                    continue

            # Conflicting values between AI and deterministic (or multiple values within either) -> preserve all!
            conflict_count += 1
            for ait in ai_by_norm.values():
                final_items.append(
                    ait.model_copy(
                        update={
                            "evidence_notes": (
                                f"Conflict detected during reconciliation for {m_key}.{f_key}: "
                                f"{ait.extraction_method} reported '{ait.field_value} {ait.unit or ''}'."
                            ).strip()
                        }
                    )
                )
            for dit in det_by_norm.values():
                final_items.append(
                    dit.model_copy(
                        update={
                            "evidence_notes": (
                                f"Conflict detected during reconciliation for {m_key}.{f_key}: "
                                f"{dit.extraction_method} reported '{dit.field_value} {dit.unit or ''}'."
                            ).strip()
                        }
                    )
                )
        elif ai_by_norm:
            if len(ai_by_norm) > 1:
                conflict_count += 1
            for ait in ai_by_norm.values():
                final_items.append(ait)
        elif det_by_norm:
            if len(det_by_norm) > 1:
                conflict_count += 1
            for dit in det_by_norm.values():
                final_items.append(dit)

    return ReconciliationOutcome(
        items=final_items,
        ai_count=ai_count,
        deterministic_count=det_count,
        reconciled_count=reconciled_count,
        conflict_count=conflict_count,
    )
