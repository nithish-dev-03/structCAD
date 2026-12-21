"""Task- and member-category-aware canonical engineering field normalization.

Maps legitimate extracted field aliases (for example `main_bar_diameter` or
`stirrup_spacing` on columns) to canonical schema keys without applying
indiscriminate cross-category rewrites across beams, slabs, footings, or piles.
"""

from __future__ import annotations

from typing import Optional

from app.engineering.member_taxonomy import normalize_member_type

CANONICAL_COLUMN_SCHEMA: tuple[str, ...] = (
    "width",
    "depth",
    "clear_cover",
    "longitudinal_bar_diameter",
    "longitudinal_bar_quantity",
    "tie_diameter",
    "tie_spacing",
)

COLUMN_LIKE_TYPES: frozenset[str] = frozenset({"column", "pier"})


def _is_explicit_longitudinal_column_context(ctx: str) -> bool:
    """Return True only when source context explicitly describes main/longitudinal column bars."""
    if not ctx:
        return False
    has_longitudinal = any(
        tok in ctx
        for tok in (
            "main",
            "longitudinal",
            "vert",
            "vertical",
            "col=main_dia",
            "col=main_bars_qty",
        )
    )
    has_non_column_bottom_or_tie = any(
        tok in ctx
        for tok in (
            "bottom",
            "bot bar",
            "bot.",
            "footing",
            "slab",
            "stirrup",
            "tie",
            "link",
            "shape_code",
            "shape 51",
        )
    )
    return has_longitudinal and not has_non_column_bottom_or_tie


def normalize_engineering_field_name(
    field_name: str,
    *,
    member_type: Optional[str] = None,
    task_type: Optional[str] = None,
    original_text: Optional[str] = None,
    source_reference: Optional[str] = None,
) -> str:
    """Return the canonical field name for a given member category and source context.

    Rules:
    - Applies column aliases only to `column` / `pier` members (or untyped items
      when explicitly validating `column_reinforcement_detail` using unambiguous
      column terminology such as `main_bar_*` or `stirrup_*`).
    - Never applies column normalization (`main_bar_*` -> `longitudinal_bar_*`,
      `stirrup_*` -> `tie_*`, `length` -> `depth`) to beams, girders, slabs,
      footings, pile caps, bored piles, or abutments.
    - Never blindly maps `bottom_bar_diameter` into `longitudinal_bar_diameter`
      for columns unless explicit longitudinal/main column semantics exist in
      the source provenance and it does not refer to bottom/footing/slab bars.
    """
    raw = (field_name or "").strip().lower()
    if not raw:
        return raw

    mtype = normalize_member_type(member_type) if member_type else "unknown"
    ctx = f"{original_text or ''} {source_reference or ''}".lower()
    is_column_context = mtype in COLUMN_LIKE_TYPES or (
        mtype == "unknown" and task_type == "column_reinforcement_detail"
    )

    if is_column_context:
        if raw in {
            "main_bar_diameter",
            "main_dia",
            "main_rebar_diameter",
            "longitudinal_bar_diameter",
            "longitudinal_bar_dia",
        }:
            return "longitudinal_bar_diameter"

        if raw in {
            "main_bar_quantity",
            "main_bars_qty",
            "main_bar_count",
            "longitudinal_bar_quantity",
            "longitudinal_bars_qty",
            "longitudinal_bar_count",
        }:
            return "longitudinal_bar_quantity"

        if raw in {
            "stirrup_diameter",
            "tie_diameter",
            "tie_dia",
            "link_diameter",
            "links_diameter",
        }:
            return "tie_diameter"

        if raw in {
            "stirrup_spacing",
            "tie_spacing",
            "tie_sp",
            "tie_sp_schedule",
            "link_spacing",
            "links_spacing",
        }:
            return "tie_spacing"

        # Rectangular columns represent section depth via `depth`; legacy `length`
        # maps to `depth` only when the record belongs to a confirmed/explicit column.
        if raw in {"depth", "column_depth", "section_depth"} or (
            raw == "length" and mtype in COLUMN_LIKE_TYPES
        ):
            return "depth"

        # Legacy schedule records or explicit main/longitudinal provenance
        if raw == "bottom_bar_diameter" and mtype in COLUMN_LIKE_TYPES:
            if _is_explicit_longitudinal_column_context(ctx):
                return "longitudinal_bar_diameter"
            return raw

        if raw == "bar_quantity" and mtype in COLUMN_LIKE_TYPES:
            if _is_explicit_longitudinal_column_context(ctx):
                return "longitudinal_bar_quantity"
            return raw

        if raw == "bar_diameter" and mtype in COLUMN_LIKE_TYPES:
            if any(tok in ctx for tok in ("stirrup", "tie", "link")):
                return "tie_diameter"
            if _is_explicit_longitudinal_column_context(ctx):
                return "longitudinal_bar_diameter"
            return raw

    return raw
