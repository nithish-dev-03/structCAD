"""Canonical engineering property consolidation, evidence attribution, review, and source preview."""

from __future__ import annotations

import asyncio
import base64
import csv
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import openpyxl
import pymupdf
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.cad_generation.validator import extract_dxf_preview_payload
from app.core.config import get_settings
from app.core.security import safe_resolve_path
from app.db.pagination import PaginationMeta
from app.engineering.field_normalization import normalize_engineering_field_name
from app.engineering.member_taxonomy import (
    MEMBER_REQUIRED_FIELDS,
    MEMBER_TYPE_LABELS,
    build_canonical_member_key,
    build_document_context_index,
    classify_structural_member,
    extract_member_level,
    extract_reinforcement_context,
    is_generic_or_null_type,
    is_scope_identifier,
    normalize_member_type,
)
from app.engineering.units import (
    COUNT_FIELDS,
    DIMENSIONAL_FIELDS,
    parse_count_value,
    parse_dimensional_value_to_mm,
)
from app.models.engineering import EngineeringPropertyReview, ExtractedRecord, StructuralMember
from app.models.project import Document
from app.repositories.project_repo import ProjectRepository
from app.services.audit_service import record_audit_log

ELIGIBLE_VERIFICATION_STATUSES = {"verified"}

_FIELD_DISPLAY_LABELS: dict[str, str] = {
    "width": "Width",
    "depth": "Depth",
    "length": "Length",
    "thickness": "Thickness",
    "clear_cover": "Clear Cover",
    "longitudinal_bar_diameter": "Longitudinal Bar Diameter",
    "longitudinal_bar_quantity": "Longitudinal Bar Quantity",
    "tie_diameter": "Tie Diameter",
    "tie_spacing": "Tie Spacing",
    "bottom_bar_diameter": "Bottom Bar Diameter",
    "bottom_bar_spacing": "Bottom Bar Spacing",
    "bottom_bar_quantity": "Bottom Bar Quantity",
    "top_bar_diameter": "Top Bar Diameter",
    "top_bar_spacing": "Top Bar Spacing",
    "top_bar_quantity": "Top Bar Quantity",
    "stirrup_diameter": "Stirrup Diameter",
    "stirrup_spacing": "Stirrup Spacing",
    "column_height": "Column Height",
    "concrete_grade": "Concrete Grade",
    "steel_grade": "Steel Grade",
}


def make_property_key(
    canonical_member_key: str,
    canonical_field: str,
    pos: Optional[str] = None,
    zone: Optional[str] = None,
) -> str:
    return f"{canonical_member_key}|{canonical_field}|{pos or ''}|{zone or ''}"


def _review_lookup_key(
    canonical_member_key: Optional[str],
    canonical_field: str,
    pos: Optional[str] = None,
    zone: Optional[str] = None,
) -> str:
    """Case-insensitive canonical lookup key for persisted property reviews."""
    return make_property_key(
        (canonical_member_key or "").strip().casefold(),
        canonical_field,
        pos,
        zone,
    )


def _format_field_label(canonical_field: str) -> str:
    if canonical_field in _FIELD_DISPLAY_LABELS:
        return _FIELD_DISPLAY_LABELS[canonical_field]
    return canonical_field.replace("_", " ").strip().title()


def _parse_source_locators(source_reference: Optional[str]) -> dict[str, Any]:
    ref = (source_reference or "").strip()
    page_num: Optional[int] = None
    table_num: Optional[int] = None
    sheet_name: Optional[str] = None
    row_num: Optional[int] = None

    m_page = re.search(r"page=(\d+)", ref, re.IGNORECASE)
    if m_page:
        page_num = int(m_page.group(1))
    m_tbl = re.search(r"table=(\d+)", ref, re.IGNORECASE)
    if m_tbl:
        table_num = int(m_tbl.group(1))
    m_row = re.search(r"row=(\d+)", ref, re.IGNORECASE)
    if m_row:
        row_num = int(m_row.group(1))
    m_sheet = re.search(r"!([^:#]+)", ref)
    if m_sheet:
        sheet_name = m_sheet.group(1).strip()

    return {
        "page_number": page_num,
        "table_number": table_num,
        "sheet_name": sheet_name,
        "row_number": row_num,
    }


def _compute_comparable_value(
    field_name: str,
    field_value: Optional[str],
    unit: Optional[str],
    project_default_units: str,
) -> tuple[str, Optional[str], Optional[str]]:
    raw = (field_value or "").strip()
    if not raw:
        return ("", None, None)

    if field_name in DIMENSIONAL_FIELDS or field_name == "bbs_bar_diameter":
        mm_val, _, err = parse_dimensional_value_to_mm(
            raw, unit, project_default_units=project_default_units, field_name=field_name
        )
        if err is None and mm_val is not None:
            rounded = round(mm_val, 3)
            norm_str = str(int(rounded)) if rounded == int(rounded) else str(rounded)
            return (f"mm:{norm_str}", norm_str, "mm")

    if field_name in COUNT_FIELDS:
        cnt_val, err = parse_count_value(raw, unit, field_name=field_name)
        if err is None and cnt_val is not None:
            return (f"cnt:{cnt_val}", str(cnt_val), "nos")

    return (f"str:{raw.upper()}", raw, unit)


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _resolve_property_buckets(
    records: list[ExtractedRecord],
    members_by_ckey: dict[str, StructuralMember],
    members_by_code: dict[str, StructuralMember],
    document_texts: list[tuple[str, str]],
) -> list[tuple[str, str, str, Optional[str], float, list[ExtractedRecord]]]:
    """Group records deterministically into canonical `(ckey, member_id, member_type, level, conf, recs)` buckets."""
    by_mid: dict[str, list[ExtractedRecord]] = defaultdict(list)
    for rec in records:
        if rec.field_value is None or str(rec.field_value).strip() == "":
            continue
        mid = (rec.member_id or "PROJECT").strip().upper()
        by_mid[mid].append(rec)

    ctx_index = build_document_context_index(document_texts) if document_texts else {}
    out: list[tuple[str, str, str, Optional[str], float, list[ExtractedRecord]]] = []

    for mid in sorted(by_mid):
        m_recs = by_mid[mid]
        if is_scope_identifier(mid):
            explicit_types = {
                normalize_member_type(r.member_type)
                for r in m_recs
                if not is_generic_or_null_type(r.member_type)
            } - {"unknown"}
            mtype = next(iter(explicit_types)) if len(explicit_types) == 1 else "unknown"
            ckey = build_canonical_member_key(mid, mtype, None) if mtype != "unknown" else mid
            out.append((ckey, mid, mtype, None, 1.0 if mtype != "unknown" else 0.5, m_recs))
            continue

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
            doc_sets = {
                t: {r.document_id or (r.source_reference or "").split("#")[0].split("!")[0] for r in rs}
                for t, rs in explicit_by_type.items()
            }
            separate_docs = any(
                doc_sets[t1].isdisjoint(doc_sets[t2])
                for i, t1 in enumerate(sorted(doc_sets))
                for t2 in sorted(doc_sets)[i + 1 :]
            )
            if separate_docs:
                for idx_t, (t, rs) in enumerate(sorted(explicit_by_type.items())):
                    lvl = extract_member_level(mid)
                    ckey = build_canonical_member_key(mid, t, lvl)
                    combined = list(rs) + (untyped_recs if idx_t == 0 else [])
                    cls_res = classify_structural_member(
                        member_id=mid,
                        records=combined,
                        context_index=ctx_index,
                        existing_member=members_by_ckey.get(ckey),
                    )
                    out.append(
                        (
                            ckey,
                            mid,
                            cls_res.member_type,
                            cls_res.level,
                            cls_res.confidence,
                            combined,
                        )
                    )
                continue

        inferred_t = next(iter(explicit_by_type)) if len(explicit_by_type) == 1 else None
        lvl = extract_member_level(mid)
        tentative_ckey = build_canonical_member_key(mid, inferred_t or "unknown", lvl) if inferred_t else mid
        reg_member = members_by_ckey.get(tentative_ckey) or members_by_code.get(mid)
        cls_res = classify_structural_member(
            member_id=mid,
            records=m_recs,
            context_index=ctx_index,
            existing_member=reg_member,
        )
        out.append(
            (
                cls_res.canonical_key or build_canonical_member_key(mid, cls_res.member_type, cls_res.level),
                mid,
                cls_res.member_type,
                cls_res.level,
                cls_res.confidence,
                m_recs,
            )
        )

    return out


async def build_consolidated_properties(
    db: AsyncSession,
    *,
    project_id: str,
    owner_id: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Build all canonical engineering properties and exact evidence/property metrics."""
    project = await ProjectRepository.get_owned(db, project_id, owner_id)
    project_default_units = project.default_units if project else "mm"

    docs = (
        await db.scalars(
            select(Document).where(Document.project_id == project_id, Document.owner_id == owner_id)
        )
    ).all()
    docs_by_id = {d.id: d for d in docs}
    doc_texts = [(d.filename, d.extracted_text or "") for d in docs if d.extracted_text]

    all_records = list(
        (
            await db.scalars(
                select(ExtractedRecord)
                .where(ExtractedRecord.project_id == project_id, ExtractedRecord.owner_id == owner_id)
                .order_by(ExtractedRecord.created_at.asc(), ExtractedRecord.id.asc())
            )
        ).all()
    )
    existing_members = list(
        (
            await db.scalars(
                select(StructuralMember).where(
                    StructuralMember.project_id == project_id, StructuralMember.owner_id == owner_id
                )
            )
        ).all()
    )
    members_by_code = {m.member_code.strip().upper(): m for m in existing_members}
    members_by_ckey = {
        (m.canonical_key or build_canonical_member_key(m.member_code, m.member_type, m.level)): m
        for m in existing_members
    }

    saved_reviews = list(
        (
            await db.scalars(
                select(EngineeringPropertyReview)
                .where(
                    EngineeringPropertyReview.project_id == project_id,
                    EngineeringPropertyReview.owner_id == owner_id,
                )
                .order_by(EngineeringPropertyReview.id.asc())
            )
        ).all()
    )
    reviews_by_key = {
        _review_lookup_key(
            r.canonical_member_key,
            r.canonical_field,
            r.reinforcement_position,
            r.reinforcement_zone,
        ): r
        for r in saved_reviews
        if (r.canonical_member_key or "").strip()
    }
    # Legacy review rows without a canonical key are matched explicitly by stored member_id/type/field only.
    legacy_reviews_by_key: dict[
        tuple[str, str, str, Optional[str], Optional[str]], EngineeringPropertyReview
    ] = {}
    for r in saved_reviews:
        if (r.canonical_member_key or "").strip():
            continue
        legacy_type = normalize_member_type(r.member_type)
        if legacy_type == "unknown":
            continue
        legacy_reviews_by_key[
            (
                (r.member_id or "").strip().upper(),
                legacy_type,
                r.canonical_field,
                r.reinforcement_position,
                r.reinforcement_zone,
            )
        ] = r

    buckets = _resolve_property_buckets(all_records, members_by_ckey, members_by_code, doc_texts)

    properties: list[dict[str, Any]] = []
    total_duplicate_evidence = 0
    total_corroborated_props = 0
    total_conflicting_props = 0
    total_unverified_props = 0
    total_verified_props = 0
    total_rejected_props = 0
    total_clarify_props = 0
    missing_required_count = 0

    for ckey, member_id, member_type, level, cls_conf, m_records in buckets:
        req_fields_for_member = {
            spec[0] for spec in MEMBER_REQUIRED_FIELDS.get(member_type, MEMBER_REQUIRED_FIELDS["unknown"])
        }
        grouped: dict[tuple[str, Optional[str], Optional[str]], list[ExtractedRecord]] = defaultdict(list)
        for rec in m_records:
            eff_type = (
                rec.member_type
                if not is_generic_or_null_type(rec.member_type)
                else member_type
            )
            norm_field = normalize_engineering_field_name(
                rec.field_name,
                member_type=eff_type,
                original_text=rec.original_text,
                source_reference=rec.source_reference,
            )
            pos = rec.reinforcement_position
            zone = rec.reinforcement_zone
            if pos is None and zone is None:
                pos, zone = extract_reinforcement_context(
                    norm_field, original_text=rec.original_text, source_reference=rec.source_reference
                )
            if pos == "stirrup" and norm_field.startswith("tie_"):
                pos = "tie"
            grouped[(norm_field, pos, zone)].append(rec)

        covered_required_fields: set[str] = set()
        for (c_field, pos, zone), recs in sorted(
            grouped.items(), key=lambda kv: (kv[0][0], kv[0][1] or "", kv[0][2] or "")
        ):
            prop_key = make_property_key(ckey, c_field, pos, zone)
            saved_rev = reviews_by_key.get(
                _review_lookup_key(ckey, c_field, pos, zone)
            )
            if saved_rev is None:
                saved_rev = legacy_reviews_by_key.get(
                    (
                        (member_id or "").strip().upper(),
                        normalize_member_type(member_type),
                        c_field,
                        pos,
                        zone,
                    )
                )

            # Evaluate each observation against normalized value and provenance uniqueness
            parsed_entries: list[tuple[ExtractedRecord, str, Optional[str], Optional[str], str]] = []
            active_entries: list[tuple[ExtractedRecord, str, Optional[str], Optional[str], str]] = []
            for r in recs:
                comp_key, n_val, n_unit = _compute_comparable_value(
                    c_field, r.field_value, r.unit, project_default_units
                )
                origin_doc = str(
                    r.document_id
                    or (r.source_reference or "").split("#")[0].split("!")[0].strip()
                    or r.id
                )
                entry = (r, comp_key, n_val, n_unit, origin_doc)
                parsed_entries.append(entry)
                if r.verification_status != "rejected":
                    active_entries.append(entry)

            distinct_comp_keys = {e[1] for e in active_entries if e[1]}
            has_documented_conflict = any(
                r.verification_status == "conflicting"
                or (r.original_text and "conflict" in r.original_text.lower())
                for r, _, _, _, _ in active_entries
            )
            raw_has_conflict = len(distinct_comp_keys) > 1 or has_documented_conflict

            # Assign explicit evidence role to every supporting observation without deleting duplicates
            seen_source_sigs: set[tuple[str, str]] = set()
            seen_doc_method: set[tuple[str, str, str]] = set()
            origin_docs_seen: set[str] = set()
            distinct_doc_origins_all: dict[str, set[str]] = defaultdict(set)
            for _, ck, _, _, origin_doc in active_entries:
                if ck:
                    distinct_doc_origins_all[ck].add(origin_doc)

            dup_count_for_prop = 0
            evidence_out: list[dict[str, Any]] = []
            for r, ck, n_val, n_unit, origin_doc in parsed_entries:
                doc_obj = docs_by_id.get(r.document_id) if r.document_id else None
                locs = _parse_source_locators(r.source_reference)
                if r.verification_status == "rejected":
                    role = "rejected"
                elif raw_has_conflict:
                    if saved_rev and saved_rev.review_status == "verified" and saved_rev.selected_evidence_ids:
                        role = (
                            "primary"
                            if r.id in saved_rev.selected_evidence_ids
                            else "conflicting_value"
                        )
                    else:
                        role = "conflicting_value"
                else:
                    src_sig = f"{r.document_id or ''}:{r.source_reference or ''}"
                    if (ck, src_sig) in seen_source_sigs or (
                        ck,
                        origin_doc,
                        r.extraction_method,
                    ) in seen_doc_method:
                        role = "duplicate_copy"
                        dup_count_for_prop += 1
                    else:
                        seen_source_sigs.add((ck, src_sig))
                        seen_doc_method.add((ck, origin_doc, r.extraction_method))
                        if origin_doc not in origin_docs_seen:
                            role = "primary" if not origin_docs_seen else "independent_corroboration"
                            origin_docs_seen.add(origin_doc)
                        else:
                            # Same document, different extraction method -> keep observation, do not inflate independent count
                            role = "duplicate_copy"
                            dup_count_for_prop += 1

                evidence_out.append(
                    {
                        "record_id": r.id,
                        "document_id": r.document_id,
                        "document_filename": doc_obj.filename if doc_obj else None,
                        "document_category": doc_obj.category if doc_obj else None,
                        "original_field_name": r.field_name,
                        "raw_value": r.original_text or r.field_value,
                        "extracted_value": r.field_value,
                        "unit": r.unit,
                        "normalized_value": n_val or r.normalized_value,
                        "normalized_unit": n_unit or r.normalized_unit,
                        "source_reference": r.source_reference,
                        "page_number": locs["page_number"],
                        "table_number": locs["table_number"],
                        "sheet_name": locs["sheet_name"],
                        "row_number": locs["row_number"],
                        "original_text": r.original_text,
                        "extraction_method": r.extraction_method,
                        "confidence": r.confidence,
                        "verification_status": r.verification_status,
                        "is_inferred": r.is_inferred,
                        "revision": r.revision,
                        "evidence_role": role,
                        "reviewed_by": r.reviewed_by,
                        "reviewed_at": r.reviewed_at,
                        "notes": r.notes,
                        "created_at": r.created_at,
                    }
                )

            indep_sources_count = len(origin_docs_seen) if not raw_has_conflict else max(
                (len(s) for s in distinct_doc_origins_all.values()), default=0
            )
            corroborated = (not raw_has_conflict) and indep_sources_count >= 2

            # Consolidated value & effective review status
            primary_entry = active_entries[0] if active_entries else parsed_entries[0]
            cons_rec, _, cons_norm_val, cons_norm_unit, _ = primary_entry
            cons_value = cons_rec.field_value
            cons_unit = cons_rec.unit or cons_norm_unit

            # Determine effective review_status from canonical review + active observations
            if saved_rev is not None:
                rev_dt = _as_utc(saved_rev.reviewed_at)
                reviewed_val = (
                    saved_rev.corrected_value
                    if saved_rev.corrected_value is not None
                    else saved_rev.consolidated_value
                )
                reviewed_unit = (
                    saved_rev.corrected_unit
                    if saved_rev.corrected_value is not None
                    else saved_rev.consolidated_unit
                )
                reviewed_comp = (
                    _compute_comparable_value(
                        c_field, reviewed_val, reviewed_unit, project_default_units
                    )[0]
                    if reviewed_val is not None and str(reviewed_val).strip()
                    else ""
                )
                newer_disagree = any(
                    (_as_utc(r.created_at) or datetime.min.replace(tzinfo=timezone.utc))
                    > (rev_dt or datetime.min.replace(tzinfo=timezone.utc))
                    and _compute_comparable_value(
                        c_field, r.field_value, r.unit, project_default_units
                    )[0]
                    != reviewed_comp
                    for r, _, _, _, _ in active_entries
                )
                has_effective_verified_evidence = bool(reviewed_comp) and any(
                    r.verification_status in ELIGIBLE_VERIFICATION_STATUSES
                    and not r.is_inferred
                    and comp_key == reviewed_comp
                    for r, comp_key, _, _, _ in active_entries
                )
                if saved_rev.review_status == "verified":
                    if newer_disagree or raw_has_conflict:
                        eff_status = "conflict"
                    elif has_effective_verified_evidence:
                        eff_status = "verified"
                    else:
                        eff_status = "unverified"
                else:
                    eff_status = saved_rev.review_status
            elif raw_has_conflict:
                eff_status = "conflict"
            elif active_entries and any(
                r.verification_status == "needs_clarification" for r, _, _, _, _ in active_entries
            ):
                eff_status = "needs_clarification"
            elif not active_entries and all(r.verification_status == "rejected" for r in recs):
                eff_status = "rejected"
            elif any(
                r.verification_status in ELIGIBLE_VERIFICATION_STATUSES and not r.is_inferred
                for r, _, _, _, _ in active_entries
            ):
                eff_status = "verified"
            else:
                eff_status = "unverified"

            # Corrected / selected review values are authoritative only while review + evidence are verified.
            if (
                saved_rev is not None
                and saved_rev.review_status == "verified"
                and eff_status == "verified"
                and saved_rev.corrected_value is not None
            ):
                cons_value = saved_rev.corrected_value
                cons_unit = saved_rev.corrected_unit
                _, cons_norm_val, cons_norm_unit = _compute_comparable_value(
                    c_field, cons_value, cons_unit, project_default_units
                )
            elif (
                saved_rev is not None
                and saved_rev.review_status == "verified"
                and eff_status == "verified"
                and saved_rev.corrected_value is None
                and saved_rev.consolidated_value is not None
            ):
                cons_value = saved_rev.consolidated_value
                cons_unit = saved_rev.consolidated_unit
                _, cons_norm_val, cons_norm_unit = _compute_comparable_value(
                    c_field, cons_value, cons_unit, project_default_units
                )

            has_conflict_effective = eff_status == "conflict" or (
                raw_has_conflict and eff_status != "verified" and eff_status != "rejected"
            )
            distinct_val_strings = list(
                dict.fromkeys(
                    f"{r.field_value}{f' {r.unit}' if r.unit else ''}".strip()
                    for r, _, _, _, _ in active_entries
                    if r.field_value is not None
                )
            )
            has_ambig = member_type == "unknown" or cls_conf < 0.75

            total_duplicate_evidence += dup_count_for_prop
            if corroborated and eff_status not in {"conflict", "rejected"}:
                total_corroborated_props += 1
            if eff_status == "conflict":
                total_conflicting_props += 1
            elif eff_status == "verified":
                total_verified_props += 1
                covered_required_fields.add(c_field)
            elif eff_status == "rejected":
                total_rejected_props += 1
            elif eff_status == "needs_clarification":
                total_clarify_props += 1
                covered_required_fields.add(c_field)
            else:
                total_unverified_props += 1
                covered_required_fields.add(c_field)

            if eff_status != "rejected" and not has_conflict_effective:
                covered_required_fields.add(c_field)

            reviewed_by = (
                saved_rev.reviewed_by
                if saved_rev and saved_rev.reviewed_by
                else next((r.reviewed_by for r in recs if r.reviewed_by), None)
            )
            reviewed_at = (
                saved_rev.reviewed_at
                if saved_rev and saved_rev.reviewed_at
                else next((r.reviewed_at for r in recs if r.reviewed_at), None)
            )

            doc_refs: list[dict[str, Any]] = []
            seen_doc_ids_for_prop: set[str] = set()
            for ev in evidence_out:
                d_key = ev["document_id"] or (ev["source_reference"] or "manual")
                if d_key in seen_doc_ids_for_prop:
                    continue
                seen_doc_ids_for_prop.add(d_key)
                doc_refs.append(
                    {
                        "document_id": ev["document_id"],
                        "filename": ev["document_filename"] or ev["source_reference"] or "Source",
                        "file_extension": Path(ev["document_filename"]).suffix.lower()
                        if ev["document_filename"]
                        else None,
                    }
                )

            properties.append(
                {
                    "property_key": prop_key,
                    "canonical_member_key": ckey,
                    "member_id": member_id,
                    "member_type": member_type,
                    "member_type_label": MEMBER_TYPE_LABELS.get(member_type, member_type),
                    "level": level,
                    "canonical_field": c_field,
                    "display_label": _format_field_label(c_field),
                    "reinforcement_position": pos,
                    "reinforcement_zone": zone,
                    "consolidated_value": cons_value,
                    "consolidated_unit": cons_unit,
                    "normalized_value": cons_norm_val,
                    "normalized_unit": cons_norm_unit,
                    "review_status": eff_status,
                    "corroborated": corroborated,
                    "is_required": c_field in req_fields_for_member,
                    "has_conflict": has_conflict_effective,
                    "has_ambiguous_evidence": has_ambig,
                    "evidence_count": len(recs),
                    "duplicate_count": dup_count_for_prop,
                    "independent_source_count": indep_sources_count,
                    "distinct_values": distinct_val_strings,
                    "sources": sorted(
                        {(r.source_reference or r.extraction_method) for r in recs}
                    ),
                    "documents": doc_refs,
                    "reviewed_by": reviewed_by,
                    "reviewed_at": reviewed_at,
                    "review_notes": saved_rev.review_notes if saved_rev else None,
                    "corrected_value": saved_rev.corrected_value if saved_rev else None,
                    "corrected_unit": saved_rev.corrected_unit if saved_rev else None,
                    "correction_reason": saved_rev.correction_reason if saved_rev else None,
                    "correction_provenance": saved_rev.correction_provenance if saved_rev else None,
                    "evidence_records": evidence_out,
                }
            )

        if not is_scope_identifier(member_id) and member_type != "unknown":
            missing_required_count += len(req_fields_for_member - covered_required_fields)

    total_evidence_records = sum(1 for r in all_records if r.field_value is not None and str(r.field_value).strip() != "")
    unverified_ev_records = sum(
        1
        for r in all_records
        if r.field_value is not None
        and str(r.field_value).strip() != ""
        and (r.verification_status not in ELIGIBLE_VERIFICATION_STATUSES or r.is_inferred)
        and r.verification_status != "rejected"
    )
    verified_ev_records = sum(
        1
        for r in all_records
        if r.verification_status in ELIGIBLE_VERIFICATION_STATUSES
    )

    metrics = {
        "total_evidence_records": total_evidence_records,
        "unique_canonical_properties": len(properties),
        "duplicate_evidence_records": total_duplicate_evidence,
        "independently_corroborated_properties": total_corroborated_props,
        "conflicting_property_groups": total_conflicting_props,
        "missing_required_properties": missing_required_count,
        "unverified_canonical_properties": total_unverified_props + total_clarify_props,
        "verified_canonical_properties": total_verified_props,
        "rejected_properties": total_rejected_props,
        "needs_clarification_properties": total_clarify_props,
        "unverified_evidence_records": unverified_ev_records,
        "verified_evidence_records": verified_ev_records,
        "counting_explanation": (
            f"{len(properties)} unique canonical member properties consolidated from "
            f"{total_evidence_records} raw evidence observations "
            f"({total_duplicate_evidence} duplicate extraction copies, "
            f"{total_corroborated_props} independently corroborated across multiple sources)."
        ),
    }
    return properties, metrics


def filter_consolidated_properties(
    properties: list[dict[str, Any]],
    *,
    search: Optional[str] = None,
    member_id: Optional[str] = None,
    member_type: Optional[str] = None,
    field_name: Optional[str] = None,
    document_id: Optional[str] = None,
    extraction_method: Optional[str] = None,
    review_status: Optional[str] = None,
    conflicts_only: Optional[bool] = None,
    corroborated_only: Optional[bool] = None,
) -> list[dict[str, Any]]:
    out = properties
    if search and search.strip():
        q = search.strip().lower()
        out = [
            p
            for p in out
            if q in p["member_id"].lower()
            or q in p["canonical_field"].lower()
            or q in p["display_label"].lower()
            or q in (p["consolidated_value"] or "").lower()
            or any(
                q in (ev["source_reference"] or "").lower()
                or q in (ev["document_filename"] or "").lower()
                for ev in p["evidence_records"]
            )
        ]
    if member_id and member_id.strip():
        target = member_id.strip().upper()
        out = [p for p in out if p["member_id"].upper() == target]
    if member_type and member_type.strip() and member_type.strip().lower() != "all":
        mt = normalize_member_type(member_type)
        out = [p for p in out if p["member_type"] == mt]
    if field_name and field_name.strip():
        fn = field_name.strip().lower()
        out = [
            p
            for p in out
            if p["canonical_field"] == fn
            or any(ev["original_field_name"].lower() == fn for ev in p["evidence_records"])
        ]
    if document_id and document_id.strip() and document_id.strip().lower() != "all":
        did = document_id.strip()
        out = [
            p
            for p in out
            if any(ev["document_id"] == did for ev in p["evidence_records"])
        ]
    if extraction_method and extraction_method.strip() and extraction_method.strip().lower() != "all":
        em = extraction_method.strip()
        out = [
            p
            for p in out
            if any(ev["extraction_method"] == em for ev in p["evidence_records"])
        ]
    if review_status and review_status.strip() and review_status.strip().lower() != "all":
        rs = review_status.strip().lower()
        out = [p for p in out if p["review_status"] == rs]
    if conflicts_only:
        out = [p for p in out if p["has_conflict"] or p["review_status"] == "conflict"]
    if corroborated_only:
        out = [p for p in out if p["corroborated"]]
    return out


async def list_consolidated_properties_paginated(
    db: AsyncSession,
    *,
    project_id: str,
    owner_id: str,
    page: int = 1,
    page_size: int = 25,
    search: Optional[str] = None,
    member_id: Optional[str] = None,
    member_type: Optional[str] = None,
    field_name: Optional[str] = None,
    document_id: Optional[str] = None,
    extraction_method: Optional[str] = None,
    review_status: Optional[str] = None,
    conflicts_only: Optional[bool] = None,
    corroborated_only: Optional[bool] = None,
) -> tuple[list[dict[str, Any]], PaginationMeta, dict[str, Any]]:
    all_props, metrics = await build_consolidated_properties(
        db, project_id=project_id, owner_id=owner_id
    )
    filtered = filter_consolidated_properties(
        all_props,
        search=search,
        member_id=member_id,
        member_type=member_type,
        field_name=field_name,
        document_id=document_id,
        extraction_method=extraction_method,
        review_status=review_status,
        conflicts_only=conflicts_only,
        corroborated_only=corroborated_only,
    )
    total_items = len(filtered)
    total_pages = max(1, (total_items + page_size - 1) // page_size) if total_items > 0 else 1
    safe_page = min(page, total_pages)
    start = (safe_page - 1) * page_size
    items = filtered[start : start + page_size]
    pagination = PaginationMeta(
        page=safe_page,
        page_size=page_size,
        total_items=total_items,
        total_pages=total_pages,
        has_next=safe_page < total_pages,
        has_previous=safe_page > 1,
    )
    return items, pagination, metrics


def _validated_comparable_key(
    field_name: str,
    field_value: Optional[str],
    unit: Optional[str],
    project_default_units: str,
) -> Optional[str]:
    """Return a normalized comparable key only for non-empty, parseable evidence values."""
    raw = (field_value or "").strip()
    if not raw:
        return None
    if field_name in DIMENSIONAL_FIELDS or field_name == "bbs_bar_diameter":
        mm_val, _, err = parse_dimensional_value_to_mm(
            raw, unit, project_default_units=project_default_units, field_name=field_name
        )
        if err is not None or mm_val is None:
            return None
    elif field_name in COUNT_FIELDS:
        cnt_val, err = parse_count_value(raw, unit, field_name=field_name)
        if err is not None or cnt_val is None:
            return None
    key = _compute_comparable_value(field_name, raw, unit, project_default_units)[0]
    return key or None


async def _apply_single_property_review(
    db: AsyncSession,
    *,
    prop: dict[str, Any],
    project_id: str,
    owner_id: str,
    actor_email: str,
    action: str,
    selected_value: Optional[str] = None,
    selected_unit: Optional[str] = None,
    selected_evidence_ids: Optional[list[str]] = None,
    corrected_value: Optional[str] = None,
    corrected_unit: Optional[str] = None,
    reason: Optional[str] = None,
    provenance: Optional[str] = None,
    notes: Optional[str] = None,
) -> tuple[EngineeringPropertyReview, int]:
    now = datetime.now(timezone.utc)
    ckey = prop["canonical_member_key"]
    cfield = prop["canonical_field"]
    pos = prop["reinforcement_position"]
    zone = prop["reinforcement_zone"]

    existing = await db.scalar(
        select(EngineeringPropertyReview).where(
            EngineeringPropertyReview.project_id == project_id,
            EngineeringPropertyReview.owner_id == owner_id,
            EngineeringPropertyReview.canonical_member_key == ckey,
            EngineeringPropertyReview.canonical_field == cfield,
            EngineeringPropertyReview.reinforcement_position == pos,
            EngineeringPropertyReview.reinforcement_zone == zone,
        )
    )
    legacy_review: Optional[EngineeringPropertyReview] = None
    if existing is None:
        candidate_reviews = (
            await db.scalars(
                select(EngineeringPropertyReview)
                .where(
                    EngineeringPropertyReview.project_id == project_id,
                    EngineeringPropertyReview.owner_id == owner_id,
                    EngineeringPropertyReview.canonical_field == cfield,
                    EngineeringPropertyReview.reinforcement_position == pos,
                    EngineeringPropertyReview.reinforcement_zone == zone,
                )
                .order_by(EngineeringPropertyReview.id.asc())
            )
        ).all()
        target_type = normalize_member_type(prop["member_type"])
        target_mid = (prop["member_id"] or "").strip().upper()
        for candidate in candidate_reviews:
            if (candidate.canonical_member_key or "").strip():
                continue
            if (
                (candidate.member_id or "").strip().upper() == target_mid
                and normalize_member_type(candidate.member_type) == target_type
                and target_type != "unknown"
            ):
                legacy_review = candidate
                break

    rec_ids = list(dict.fromkeys(ev["record_id"] for ev in prop["evidence_records"]))
    loaded_records = list(
        (
            await db.scalars(
                select(ExtractedRecord).where(
                    ExtractedRecord.project_id == project_id,
                    ExtractedRecord.owner_id == owner_id,
                    ExtractedRecord.id.in_(rec_ids),
                )
            )
        ).all()
    ) if rec_ids else []
    records_by_id = {rec.id: rec for rec in loaded_records}
    db_records = [records_by_id[rid] for rid in rec_ids if rid in records_by_id]
    updated_evidence = 0

    def _ensure_review() -> EngineeringPropertyReview:
        nonlocal existing
        if existing is None:
            if legacy_review is not None:
                existing = legacy_review
                existing.canonical_member_key = ckey
            else:
                existing = EngineeringPropertyReview(
                    project_id=project_id,
                    owner_id=owner_id,
                    canonical_member_key=ckey,
                    member_id=prop["member_id"],
                    member_type=prop["member_type"],
                    canonical_field=cfield,
                    reinforcement_position=pos,
                    reinforcement_zone=zone,
                    consolidated_value=prop["consolidated_value"],
                    consolidated_unit=prop["consolidated_unit"],
                )
                db.add(existing)
        return existing

    project = await ProjectRepository.get_owned(db, project_id, owner_id)
    proj_units = project.default_units if project else "mm"

    if action == "correct_value":
        if not corrected_value or not str(corrected_value).strip():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="corrected_value is required.",
            )
        if not reason or not reason.strip():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="A mandatory engineering reason is required when correcting a property value.",
            )
        if not provenance or not provenance.strip():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="A mandatory source provenance is required when correcting a property value.",
            )

        clean_val = str(corrected_value).strip()
        clean_unit = (corrected_unit if corrected_unit is not None else prop["consolidated_unit"]) or None
        if _validated_comparable_key(cfield, clean_val, clean_unit, proj_units) is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="corrected_value/unit is not a valid normalized value for this engineering property.",
            )
        existing = _ensure_review()
        existing.review_status = "verified"
        existing.corrected_value = clean_val
        existing.corrected_unit = clean_unit
        existing.correction_reason = reason.strip()
        existing.correction_provenance = provenance.strip()
        existing.consolidated_value = clean_val
        existing.consolidated_unit = clean_unit
        existing.reviewed_by_user_id = owner_id
        existing.reviewed_by = actor_email
        existing.reviewed_at = now
        existing.review_notes = notes or reason.strip()

        # Preserve every historical record (mark active rows rejected; never rewrite rejected history)
        for rec in db_records:
            if rec.verification_status != "rejected":
                rec.verification_status = "rejected"
                rec.reviewed_by_user_id = owner_id
                rec.reviewed_by = actor_email
                rec.reviewed_at = now
                rec.review_reason = f"Superseded by engineer correction: {reason.strip()}"
                updated_evidence += 1

        _, norm_v, norm_u = _compute_comparable_value(cfield, clean_val, clean_unit, proj_units)
        correction_rec = ExtractedRecord(
            project_id=project_id,
            owner_id=owner_id,
            document_id=None,
            member_id=prop["member_id"],
            member_type=prop["member_type"],
            field_name=cfield,
            field_value=clean_val,
            unit=clean_unit,
            normalized_value=norm_v,
            normalized_unit=norm_u,
            level=prop["level"],
            reinforcement_position=pos,
            reinforcement_zone=zone,
            canonical_member_key=ckey,
            source_reference=f"user:{actor_email} | {provenance.strip()}",
            original_text=f"Engineer correction: {clean_val} {clean_unit or ''}".strip(),
            extraction_method="user_provided",
            confidence=1.0,
            verification_status="verified",
            is_inferred=False,
            reviewed_by_user_id=owner_id,
            reviewed_by=actor_email,
            reviewed_at=now,
            review_reason=reason.strip(),
            notes=notes or reason.strip(),
        )
        db.add(correction_rec)
        await db.flush()
        existing.selected_evidence_ids = [correction_rec.id]
        updated_evidence += 1
        return existing, updated_evidence

    if action == "verify":
        chosen_ids = [str(rid).strip() for rid in (selected_evidence_ids or [])]
        if any(not rid for rid in chosen_ids):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="selected_evidence_ids must contain non-empty evidence IDs.",
            )
        chosen_ids = list(dict.fromkeys(chosen_ids))
        selected_value_clean = (
            str(selected_value).strip() if selected_value is not None else None
        )
        if selected_value is not None and not selected_value_clean:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="selected_value must not be blank.",
            )
        selected_unit_clean = (
            str(selected_unit).strip() if selected_unit is not None else None
        )

        valid_candidates: list[tuple[ExtractedRecord, str]] = []
        active_value_keys: set[str] = set()
        for rec in db_records:
            if rec.verification_status == "rejected":
                continue
            comp = _validated_comparable_key(cfield, rec.field_value, rec.unit, proj_units)
            if comp is None:
                active_value_keys.add(
                    f"invalid:{(rec.field_value or '').strip().upper()}:"
                    f"{(rec.unit or '').strip().lower()}"
                )
            else:
                active_value_keys.add(comp)
                if not rec.is_inferred:
                    valid_candidates.append((rec, comp))
        active_has_conflict = len(active_value_keys) > 1

        if chosen_ids:
            selected_pairs: list[tuple[ExtractedRecord, str]] = []
            for rid in chosen_ids:
                rec = records_by_id.get(rid)
                if rec is None:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail=(
                            f"Selected evidence '{rid}' does not belong to canonical property "
                            f"'{prop['member_id']}.{cfield}'."
                        ),
                    )
                if rec.verification_status == "rejected":
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail=(
                            f"Selected evidence '{rid}' is historical rejected evidence and cannot be re-verified; "
                            "use an explicit engineer correction with provenance."
                        ),
                    )
                if rec.is_inferred:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail=(
                            f"Selected evidence '{rid}' is inferred and cannot be source-verified; "
                            "confirm explicit evidence or use an engineer correction with provenance."
                        ),
                    )
                if rec.field_value is None or str(rec.field_value).strip() == "":
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail=f"Selected evidence '{rid}' has an empty value and cannot be verified.",
                    )
                comp = _validated_comparable_key(cfield, rec.field_value, rec.unit, proj_units)
                if comp is None:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail=f"Selected evidence '{rid}' has an invalid value or unit and cannot be verified.",
                    )
                selected_pairs.append((rec, comp))

            comp_keys = {comp for _, comp in selected_pairs}
            if len(comp_keys) != 1:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        "Selected evidence records disagree after normalization; "
                        "select observations with one matching value or use Correct Value."
                    ),
                )
            selected_comp = next(iter(comp_keys))
            if selected_value is not None:
                check_unit = (
                    selected_unit_clean
                    if selected_unit_clean is not None
                    else selected_pairs[0][0].unit
                )
                check_comp = _validated_comparable_key(
                    cfield, selected_value_clean, check_unit, proj_units
                )
                if check_comp is None or check_comp != selected_comp:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail=(
                            "selected_value/selected_unit does not match the selected evidence "
                            "after normalization."
                        ),
                    )
            elif selected_unit_clean is not None:
                check_comp = _validated_comparable_key(
                    cfield, selected_pairs[0][0].field_value, selected_unit_clean, proj_units
                )
                if check_comp is None or check_comp != selected_comp:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail="selected_unit does not match the selected evidence after normalization.",
                    )
            selected_records = [rec for rec, _ in selected_pairs]
        elif selected_value_clean is not None:
            check_unit = (
                selected_unit_clean
                if selected_unit_clean is not None
                else prop["consolidated_unit"]
            )
            target_comp = _validated_comparable_key(
                cfield, selected_value_clean, check_unit, proj_units
            )
            if target_comp is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="selected_value/selected_unit is not a valid normalized engineering value.",
                )
            matches = [
                (rec, comp) for rec, comp in valid_candidates if comp == target_comp
            ]
            if not matches:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        f"selected_value '{selected_value_clean}' does not match any valid evidence "
                        f"for canonical property '{prop['member_id']}.{cfield}'."
                    ),
                )
            selected_records = [rec for rec, _ in matches]
        else:
            if prop["has_conflict"] or active_has_conflict:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        f"Property '{prop['member_id']}.{cfield}' has conflicting observations "
                        f"({', '.join(prop['distinct_values'])}). Select a winning value or use Correct Value."
                    ),
                )
            check_unit = (
                selected_unit_clean
                if selected_unit_clean is not None
                else prop["consolidated_unit"]
            )
            target_comp = _validated_comparable_key(
                cfield, prop["consolidated_value"], check_unit, proj_units
            )
            if target_comp is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        f"Property '{prop['member_id']}.{cfield}' has no valid non-empty evidence to verify."
                    ),
                )
            matches = [
                (rec, comp) for rec, comp in valid_candidates if comp == target_comp
            ]
            if not matches:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        f"Property '{prop['member_id']}.{cfield}' has no valid non-inferred evidence "
                        "matching the consolidated value."
                    ),
                )
            selected_records = [rec for rec, _ in matches]

        target_val = selected_records[0].field_value
        target_unit = selected_records[0].unit
        selected_record_ids = {rec.id for rec in selected_records}
        selected_comp = _validated_comparable_key(
            cfield,
            selected_records[0].field_value,
            selected_records[0].unit,
            proj_units,
        )

        existing = _ensure_review()
        accepted_ids: list[str] = []
        for rec in db_records:
            if rec.id in selected_record_ids:
                rec.verification_status = "verified"
                rec.reviewed_by_user_id = owner_id
                rec.reviewed_by = actor_email
                rec.reviewed_at = now
                rec.review_reason = reason or notes or "Verified selected canonical property evidence"
                accepted_ids.append(rec.id)
                updated_evidence += 1
            elif rec.verification_status != "rejected":
                rec_comp = _validated_comparable_key(
                    cfield, rec.field_value, rec.unit, proj_units
                )
                had_conflict = prop["has_conflict"] or active_has_conflict
                if (
                    had_conflict
                    or rec_comp != selected_comp
                    or rec.verification_status in {"conflicting", "needs_clarification"}
                ):
                    # Conflicting alternative not chosen is marked rejected while preserving provenance
                    rec.verification_status = "rejected"
                    rec.reviewed_by_user_id = owner_id
                    rec.reviewed_by = actor_email
                    rec.reviewed_at = now
                    rec.review_reason = reason or "Superseded during conflict verification"
                    updated_evidence += 1

        existing.review_status = "verified"
        existing.consolidated_value = target_val
        existing.consolidated_unit = target_unit
        existing.corrected_value = None
        existing.corrected_unit = None
        existing.correction_reason = None
        existing.correction_provenance = None
        existing.selected_evidence_ids = accepted_ids
        existing.reviewed_by_user_id = owner_id
        existing.reviewed_by = actor_email
        existing.reviewed_at = now
        existing.review_notes = notes or reason
        return existing, updated_evidence

    status_map = {
        "reject": ("rejected", "rejected"),
        "flag_conflict": ("conflict", "conflicting"),
        "needs_clarification": ("needs_clarification", "needs_clarification"),
        "reset_unverified": ("unverified", "unverified"),
    }
    prop_status, ev_status = status_map[action]
    existing = _ensure_review()
    existing.review_status = prop_status
    existing.reviewed_by_user_id = owner_id
    existing.reviewed_by = actor_email
    existing.reviewed_at = now
    existing.review_notes = notes or reason
    if action == "reset_unverified":
        existing.selected_evidence_ids = []
        existing.corrected_value = None
        existing.corrected_unit = None
        existing.correction_reason = None
        existing.correction_provenance = None
        existing.consolidated_value = None
        existing.consolidated_unit = None

    for rec in db_records:
        # Never overwrite historical rejected observations; update only active observations for this property.
        if rec.verification_status == "rejected":
            continue
        if rec.verification_status != ev_status:
            rec.verification_status = ev_status
            rec.reviewed_by_user_id = owner_id
            rec.reviewed_by = actor_email
            rec.reviewed_at = now
            rec.review_reason = reason or notes or f"Property marked {prop_status}"
            updated_evidence += 1

    return existing, updated_evidence


async def review_canonical_property(
    db: AsyncSession,
    *,
    project_id: str,
    owner_id: str,
    actor_email: str,
    property_key: str,
    action: str,
    selected_value: Optional[str] = None,
    selected_unit: Optional[str] = None,
    selected_evidence_ids: Optional[list[str]] = None,
    corrected_value: Optional[str] = None,
    corrected_unit: Optional[str] = None,
    reason: Optional[str] = None,
    provenance: Optional[str] = None,
    notes: Optional[str] = None,
) -> dict[str, Any]:
    all_props, _ = await build_consolidated_properties(
        db, project_id=project_id, owner_id=owner_id
    )
    target = next((p for p in all_props if p["property_key"] == property_key), None)
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Canonical property '{property_key}' was not found in this project.",
        )

    rev_row, updated_ev = await _apply_single_property_review(
        db,
        prop=target,
        project_id=project_id,
        owner_id=owner_id,
        actor_email=actor_email,
        action=action,
        selected_value=selected_value,
        selected_unit=selected_unit,
        selected_evidence_ids=selected_evidence_ids,
        corrected_value=corrected_value,
        corrected_unit=corrected_unit,
        reason=reason,
        provenance=provenance,
        notes=notes,
    )
    await record_audit_log(
        db,
        user_id=owner_id,
        project_id=project_id,
        action=f"PROPERTY_{action.upper()}",
        resource_type="engineering_property_review",
        resource_id=rev_row.id,
        details=(
            f"Property {target['member_id']}.{target['canonical_field']} -> {rev_row.review_status} "
            f"(value={rev_row.consolidated_value} {rev_row.consolidated_unit or ''}, "
            f"updated_evidence={updated_ev}, reason={reason or notes or 'none'})"
        ),
    )
    await db.commit()

    refreshed_props, _ = await build_consolidated_properties(
        db, project_id=project_id, owner_id=owner_id
    )
    updated_prop = next(
        (p for p in refreshed_props if p["property_key"] == property_key), target
    )
    return updated_prop


async def bulk_review_canonical_properties(
    db: AsyncSession,
    *,
    project_id: str,
    owner_id: str,
    actor_email: str,
    selection_scope: str,
    property_keys: list[str],
    filters: Optional[dict[str, Any]],
    action: str,
    reason: Optional[str] = None,
    notes: Optional[str] = None,
) -> dict[str, Any]:
    all_props, _ = await build_consolidated_properties(
        db, project_id=project_id, owner_id=owner_id
    )
    if selection_scope == "all_matching":
        f = filters or {}
        targets = filter_consolidated_properties(
            all_props,
            search=f.get("search"),
            member_id=f.get("member_id"),
            member_type=f.get("member_type"),
            field_name=f.get("field_name"),
            document_id=f.get("document_id"),
            extraction_method=f.get("extraction_method"),
            review_status=f.get("review_status"),
            conflicts_only=f.get("conflicts_only"),
            corroborated_only=f.get("corroborated_only"),
        )
    else:
        key_set = set(property_keys)
        targets = [p for p in all_props if p["property_key"] in key_set]

    if not targets:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No matching canonical engineering properties selected.",
        )

    updated_count = 0
    skipped_conflicting = 0
    for prop in targets:
        if action == "verify" and prop["has_conflict"]:
            skipped_conflicting += 1
            continue
        await _apply_single_property_review(
            db,
            prop=prop,
            project_id=project_id,
            owner_id=owner_id,
            actor_email=actor_email,
            action=action,
            reason=reason,
            notes=notes,
        )
        updated_count += 1

    await record_audit_log(
        db,
        user_id=owner_id,
        project_id=project_id,
        action="PROPERTY_BULK_REVIEWED",
        resource_type="engineering_property_review",
        details=(
            f"Bulk property review (scope={selection_scope}, action={action}): "
            f"requested={len(targets)}, updated={updated_count}, skipped_conflicts={skipped_conflicting}"
        ),
    )
    await db.commit()

    return {
        "requested_count": len(targets),
        "updated_count": updated_count,
        "skipped_conflicting_count": skipped_conflicting,
        "action": action,
        "selection_scope": selection_scope,
        "success": updated_count > 0,
    }


def _read_source_preview_sync(
    *,
    file_path: Optional[Path],
    filename: str,
    file_ext: str,
    source_reference: Optional[str],
    extracted_text: Optional[str],
    original_text: Optional[str],
) -> dict[str, Any]:
    locs = _parse_source_locators(source_reference)
    page_num = locs["page_number"]
    sheet_name = locs["sheet_name"]
    row_num = locs["row_number"]

    if file_path is not None and file_path.exists():
        ext = file_ext.lower()
        if ext == ".pdf":
            pdf = pymupdf.open(file_path)
            try:
                p_idx = max(0, min((page_num or 1) - 1, max(0, len(pdf) - 1)))
                page = pdf[p_idx]
                pix = page.get_pixmap(dpi=130)
                img_b64 = base64.b64encode(pix.tobytes("png")).decode("ascii")
                page_txt = page.get_text("text") or ""
                return {
                    "preview_kind": "pdf_page",
                    "page_number": p_idx + 1,
                    "sheet_name": None,
                    "row_number": row_num,
                    "page_image_base64": img_b64,
                    "text_excerpt": page_txt[:2500] or original_text,
                    "table_rows": [],
                    "highlighted_row_index": None,
                    "dxf_preview": None,
                }
            finally:
                pdf.close()

        if ext in {".xlsx", ".xlsm", ".csv"}:
            rows_all: list[list[str]] = []
            resolved_sheet = sheet_name
            if ext == ".csv":
                with file_path.open("r", encoding="utf-8", errors="replace", newline="") as f:
                    for r in csv.reader(f):
                        rows_all.append([str(c or "") for c in r])
                resolved_sheet = "CSV"
            else:
                wb = openpyxl.load_workbook(file_path, data_only=True, read_only=True)
                try:
                    ws = wb[sheet_name] if sheet_name and sheet_name in wb.sheetnames else wb.active
                    resolved_sheet = ws.title if ws else sheet_name
                    if ws is not None:
                        for r in ws.iter_rows(values_only=True):
                            rows_all.append(["" if c is None else str(c) for c in r])
                finally:
                    wb.close()

            target_idx = (row_num - 1) if row_num and row_num > 0 else None
            if target_idx is not None and len(rows_all) > 40:
                start_i = max(1, target_idx - 12)
                end_i = min(len(rows_all), start_i + 35)
                sliced = [rows_all[0]] + rows_all[start_i:end_i]
                hi_idx = (target_idx - start_i + 1) if start_i <= target_idx < end_i else None
            else:
                sliced = rows_all[:40]
                hi_idx = target_idx if target_idx is not None and target_idx < len(sliced) else None

            return {
                "preview_kind": "spreadsheet_rows",
                "page_number": None,
                "sheet_name": resolved_sheet,
                "row_number": row_num,
                "page_image_base64": None,
                "text_excerpt": original_text,
                "table_rows": sliced,
                "highlighted_row_index": hi_idx,
                "dxf_preview": None,
            }

        if ext == ".dxf":
            dxf_payload = extract_dxf_preview_payload(file_path)
            return {
                "preview_kind": "dxf_geometry",
                "page_number": None,
                "sheet_name": None,
                "row_number": row_num,
                "page_image_base64": None,
                "text_excerpt": original_text,
                "table_rows": [],
                "highlighted_row_index": None,
                "dxf_preview": dxf_payload,
            }

    excerpt = (extracted_text or "")[:2500] or original_text
    return {
        "preview_kind": "text_excerpt" if excerpt else "metadata_only",
        "page_number": page_num,
        "sheet_name": sheet_name,
        "row_number": row_num,
        "page_image_base64": None,
        "text_excerpt": excerpt,
        "table_rows": [],
        "highlighted_row_index": None,
        "dxf_preview": None,
    }


async def build_source_preview(
    db: AsyncSession,
    *,
    project_id: str,
    owner_id: str,
    record_id: str,
) -> dict[str, Any]:
    await ProjectRepository.get_owned(db, project_id, owner_id)
    rec = await db.scalar(
        select(ExtractedRecord).where(
            ExtractedRecord.id == record_id,
            ExtractedRecord.project_id == project_id,
            ExtractedRecord.owner_id == owner_id,
        )
    )
    if rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evidence record not found.")

    doc = (
        await db.scalar(
            select(Document).where(Document.id == rec.document_id, Document.owner_id == owner_id)
        )
        if rec.document_id
        else None
    )

    file_path: Optional[Path] = None
    if doc and doc.storage_key:
        try:
            file_path = safe_resolve_path(get_settings().upload_path, Path(doc.storage_key).name)
        except ValueError:
            file_path = None

    preview_data = await asyncio.to_thread(
        _read_source_preview_sync,
        file_path=file_path,
        filename=doc.filename if doc else (rec.source_reference or "manual"),
        file_ext=doc.file_extension if doc else "",
        source_reference=rec.source_reference,
        extracted_text=doc.extracted_text if doc else None,
        original_text=rec.original_text,
    )
    return {
        "record_id": rec.id,
        "document_id": doc.id if doc else None,
        "filename": doc.filename if doc else None,
        "file_extension": doc.file_extension if doc else None,
        "source_reference": rec.source_reference,
        **preview_data,
    }
