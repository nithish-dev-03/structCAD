import re
from collections import defaultdict
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

CanonicalMemberType = Literal[
    "isolated_footing",
    "deck_slab",
    "beam",
    "longitudinal_girder",
    "cross_beam",
    "column",
    "pier",
    "pile_cap",
    "bored_pile",
    "abutment",
    "staircase",
    "architectural_element",
    "unknown",
]

ALL_CANONICAL_MEMBER_TYPES: tuple[CanonicalMemberType, ...] = (
    "isolated_footing",
    "deck_slab",
    "beam",
    "longitudinal_girder",
    "cross_beam",
    "column",
    "pier",
    "pile_cap",
    "bored_pile",
    "abutment",
    "staircase",
    "architectural_element",
    "unknown",
)

LOW_CONFIDENCE_THRESHOLD = 0.75

MEMBER_TYPE_LABELS: dict[str, str] = {
    "isolated_footing": "Footing",
    "deck_slab": "Deck Slab",
    "beam": "Beam",
    "longitudinal_girder": "Longitudinal Girder",
    "cross_beam": "Cross Beam",
    "column": "Column",
    "pier": "Pier",
    "pile_cap": "Pile Cap",
    "bored_pile": "Bored Pile",
    "abutment": "Abutment",
    "staircase": "Staircase",
    "architectural_element": "Architectural Element",
    "unknown": "Unknown / Ambiguous",
}

_MEMBER_TYPE_ALIASES: dict[str, CanonicalMemberType] = {
    "isolated_footing": "isolated_footing",
    "footing": "isolated_footing",
    "pad_footing": "isolated_footing",
    "combined_footing": "isolated_footing",
    "strip_footing": "isolated_footing",
    "foundation": "isolated_footing",
    "deck_slab": "deck_slab",
    "deck": "deck_slab",
    "slab": "deck_slab",
    "approach_slab": "deck_slab",
    "bridge_deck": "deck_slab",
    "beam": "beam",
    "tie_beam": "beam",
    "plinth_beam": "beam",
    "grade_beam": "beam",
    "longitudinal_girder": "longitudinal_girder",
    "girder": "longitudinal_girder",
    "psc_girder": "longitudinal_girder",
    "rc_girder": "longitudinal_girder",
    "main_girder": "longitudinal_girder",
    "box_girder": "longitudinal_girder",
    "t_girder": "longitudinal_girder",
    "cross_beam": "cross_beam",
    "crossbeam": "cross_beam",
    "diaphragm": "cross_beam",
    "transverse_beam": "cross_beam",
    "column": "column",
    "rect_column": "column",
    "circular_column": "column",
    "pier": "pier",
    "pier_column": "pier",
    "pier_stem": "pier",
    "bridge_pier": "pier",
    "pile_cap": "pile_cap",
    "pilecap": "pile_cap",
    "abutment_pile_cap": "pile_cap",
    "pier_pile_cap": "pile_cap",
    "bored_pile": "bored_pile",
    "bored_pile_placeholder": "bored_pile",
    "pile": "bored_pile",
    "cast_in_situ_pile": "bored_pile",
    "driven_pile": "bored_pile",
    "drilled_shaft": "bored_pile",
    "abutment": "abutment",
    "abutment_wall": "abutment",
    "staircase": "staircase",
    "stair": "staircase",
    "stairs": "staircase",
    "rc_staircase": "staircase",
    "reinforced_concrete_staircase": "staircase",
    "architectural_element": "architectural_element",
    "architectural_opening": "architectural_element",
    "door": "architectural_element",
    "window": "architectural_element",
    "ventilator": "architectural_element",
    "unknown": "unknown",
    "ambiguous": "unknown",
    "general": "unknown",
    "project": "unknown",
    "other": "unknown",
}


def normalize_member_type(raw: str | None) -> CanonicalMemberType:
    """Normalize arbitrary raw labels or aliases to a canonical member type."""
    if not raw:
        return "unknown"
    key = re.sub(r"[\s\-]+", "_", raw.strip().lower())
    if key in _MEMBER_TYPE_ALIASES:
        return _MEMBER_TYPE_ALIASES[key]
    for alias, canonical in _MEMBER_TYPE_ALIASES.items():
        if alias != "unknown" and alias in key:
            return canonical
    return "unknown"


# Member-specific required field definitions.
# Tuple structure: (canonical_field_name, description, accepted_field_aliases)
FieldSpecTuple = tuple[str, str, tuple[str, ...]]

MEMBER_REQUIRED_FIELDS: dict[str, list[FieldSpecTuple]] = {
    "isolated_footing": [
        ("width", "Footing plan width (mm) is required.", ("width",)),
        ("length", "Footing plan length (mm) is required.", ("length",)),
        ("thickness", "Footing depth/thickness (mm) is required.", ("thickness", "depth")),
        (
            "clear_cover",
            "Concrete clear cover (mm) is required for footing detailing.",
            ("clear_cover",),
        ),
        (
            "bottom_bar_diameter",
            "Bottom reinforcement bar diameter (mm) is required.",
            ("bottom_bar_diameter", "bar_diameter"),
        ),
        (
            "bottom_bar_spacing",
            "Bottom reinforcement bar spacing (mm) is required.",
            ("bottom_bar_spacing", "bar_spacing"),
        ),
    ],
    "deck_slab": [
        ("thickness", "Deck slab thickness (mm) is required.", ("thickness", "slab_thickness")),
        (
            "clear_cover",
            "Deck slab concrete clear cover (mm) is required.",
            ("clear_cover",),
        ),
        (
            "reinforcement_direction",
            "Deck slab reinforcement distribution direction is required.",
            ("reinforcement_direction",),
        ),
        (
            "bottom_bar_diameter",
            "Deck slab bottom bar diameter (mm) is required.",
            ("bottom_bar_diameter", "bar_diameter"),
        ),
        (
            "bottom_bar_spacing",
            "Deck slab bottom bar spacing (mm) is required.",
            ("bottom_bar_spacing", "bar_spacing"),
        ),
        (
            "top_bar_diameter",
            "Deck slab top bar diameter (mm) is required.",
            ("top_bar_diameter",),
        ),
        (
            "top_bar_spacing",
            "Deck slab top bar spacing (mm) is required.",
            ("top_bar_spacing",),
        ),
    ],
    "beam": [
        ("width", "Beam web width (mm) is required.", ("width",)),
        ("thickness", "Beam overall depth (mm) is required.", ("thickness", "depth")),
        ("length", "Beam clear span / length (mm) is required.", ("length", "span")),
        ("clear_cover", "Beam clear cover (mm) is required.", ("clear_cover",)),
        (
            "bottom_bar_diameter",
            "Bottom longitudinal bar diameter (mm) is required.",
            ("bottom_bar_diameter", "bar_diameter"),
        ),
        (
            "bottom_bar_quantity",
            "Bottom longitudinal bar quantity is required.",
            ("bottom_bar_quantity", "bar_quantity"),
        ),
        ("top_bar_diameter", "Top longitudinal bar diameter (mm) is required.", ("top_bar_diameter",)),
        ("top_bar_quantity", "Top longitudinal bar quantity is required.", ("top_bar_quantity",)),
        ("stirrup_diameter", "Beam stirrup diameter (mm) is required.", ("stirrup_diameter",)),
        ("stirrup_spacing", "Beam stirrup spacing (mm) is required.", ("stirrup_spacing",)),
    ],
    "longitudinal_girder": [
        ("width", "Girder web width (mm) is required.", ("width",)),
        ("thickness", "Girder overall depth (mm) is required.", ("thickness", "depth")),
        ("length", "Girder span length (mm) is required.", ("length", "span")),
        ("clear_cover", "Girder concrete clear cover (mm) is required.", ("clear_cover",)),
        (
            "top_bar_diameter",
            "Girder top longitudinal bar diameter (mm) is required.",
            ("top_bar_diameter",),
        ),
        (
            "top_bar_quantity",
            "Girder top longitudinal bar quantity is required.",
            ("top_bar_quantity",),
        ),
        (
            "bottom_bar_diameter",
            "Girder bottom longitudinal bar diameter (mm) is required.",
            ("bottom_bar_diameter", "bar_diameter"),
        ),
        (
            "bottom_bar_quantity",
            "Girder bottom longitudinal bar quantity is required.",
            ("bottom_bar_quantity", "bar_quantity"),
        ),
        ("stirrup_diameter", "Girder stirrup diameter (mm) is required.", ("stirrup_diameter",)),
        (
            "stirrup_spacing",
            "Girder stirrup zone spacing (mm) is required.",
            ("stirrup_spacing", "stirrup_left_spacing", "stirrup_right_spacing"),
        ),
        (
            "anchorage_length",
            "Girder longitudinal anchorage / lap / coupler length (mm) is required.",
            ("anchorage_length", "lap_or_coupler_length"),
        ),
    ],
    "cross_beam": [
        ("width", "Cross beam width (mm) is required.", ("width",)),
        ("thickness", "Cross beam depth (mm) is required.", ("thickness", "depth")),
        ("clear_cover", "Cross beam clear cover (mm) is required.", ("clear_cover",)),
        (
            "top_bar_diameter",
            "Cross beam top reinforcement diameter (mm) is required.",
            ("top_bar_diameter",),
        ),
        (
            "top_bar_quantity",
            "Cross beam top bar quantity is required.",
            ("top_bar_quantity",),
        ),
        (
            "bottom_bar_diameter",
            "Cross beam bottom reinforcement diameter (mm) is required.",
            ("bottom_bar_diameter", "bar_diameter"),
        ),
        (
            "bottom_bar_quantity",
            "Cross beam bottom bar quantity is required.",
            ("bottom_bar_quantity", "bar_quantity"),
        ),
        (
            "stirrup_diameter",
            "Cross beam stirrup diameter (mm) is required.",
            ("stirrup_diameter",),
        ),
        (
            "stirrup_spacing",
            "Cross beam stirrup spacing (mm) is required.",
            ("stirrup_spacing",),
        ),
    ],
    "column": [
        ("width", "Column section width (mm) is required.", ("width",)),
        ("length", "Column section depth (mm) is required.", ("length",)),
        ("clear_cover", "Column clear cover (mm) is required.", ("clear_cover",)),
        (
            "bottom_bar_diameter",
            "Longitudinal bar diameter (mm) is required.",
            ("bottom_bar_diameter", "bar_diameter"),
        ),
        ("bar_quantity", "Longitudinal bar count (>= 4) is required.", ("bar_quantity",)),
        ("tie_diameter", "Column tie/stirrup diameter (mm) is required.", ("tie_diameter",)),
        ("tie_spacing", "Column tie/stirrup spacing (mm) is required.", ("tie_spacing",)),
    ],
    "pier": [
        ("width", "Pier section width or diameter (mm) is required.", ("width", "diameter")),
        ("length", "Pier section depth or diameter (mm) is required.", ("length", "diameter")),
        ("clear_cover", "Pier concrete clear cover (mm) is required.", ("clear_cover",)),
        (
            "bottom_bar_diameter",
            "Pier longitudinal bar diameter (mm) is required.",
            ("bottom_bar_diameter", "bar_diameter"),
        ),
        ("bar_quantity", "Pier longitudinal bar count is required.", ("bar_quantity",)),
        ("tie_diameter", "Pier transverse tie diameter (mm) is required.", ("tie_diameter",)),
        ("tie_spacing", "Pier tie/confinement spacing (mm) is required.", ("tie_spacing",)),
    ],
    "pile_cap": [
        ("width", "Pile cap plan width (mm) is required.", ("width",)),
        ("length", "Pile cap plan length (mm) is required.", ("length",)),
        ("thickness", "Pile cap depth/thickness (mm) is required.", ("thickness", "depth")),
        ("clear_cover", "Pile cap clear cover (mm) is required.", ("clear_cover",)),
        (
            "pile_arrangement",
            "Pile cap pile arrangement / pile count is required.",
            ("pile_arrangement",),
        ),
        (
            "bottom_bar_diameter",
            "Pile cap main reinforcement bar diameter (mm) is required.",
            ("bottom_bar_diameter", "bar_diameter"),
        ),
        (
            "bar_quantity",
            "Pile cap reinforcement bar quantity or spacing is required.",
            ("bar_quantity", "bottom_bar_spacing"),
        ),
        (
            "lap_or_coupler_length",
            "Pile cap bar lap/coupler length (mm) is required for BBS completeness.",
            ("lap_or_coupler_length", "anchorage_length"),
        ),
    ],
    "bored_pile": [
        ("diameter", "Bored pile shaft diameter (mm) is required.", ("diameter", "width")),
        (
            "length",
            "Bored pile length or toe elevation is required.",
            ("length", "toe_elevation", "pile_length"),
        ),
        ("clear_cover", "Bored pile clear cover (mm) is required.", ("clear_cover",)),
        (
            "bottom_bar_diameter",
            "Bored pile longitudinal bar diameter (mm) is required.",
            ("bottom_bar_diameter", "bar_diameter"),
        ),
        ("bar_quantity", "Bored pile longitudinal bar quantity is required.", ("bar_quantity",)),
        (
            "tie_diameter",
            "Bored pile spiral/helical tie diameter (mm) is required.",
            ("tie_diameter", "stirrup_diameter"),
        ),
        (
            "tie_spacing",
            "Bored pile spiral/helical pitch spacing (mm) is required.",
            ("tie_spacing", "stirrup_spacing"),
        ),
    ],
    "abutment": [
        ("width", "Abutment stem thickness (mm) is required.", ("width", "stem_thickness")),
        (
            "thickness",
            "Abutment stem height (mm) is required.",
            ("thickness", "stem_height"),
        ),
        (
            "base_width",
            "Abutment base geometry (base width/footing dims) is required.",
            ("base_width", "base_length"),
        ),
        ("clear_cover", "Abutment clear cover (mm) is required.", ("clear_cover",)),
        (
            "bottom_bar_diameter",
            "Abutment reinforcement bar diameter (mm) is required.",
            ("bottom_bar_diameter", "bar_diameter"),
        ),
        (
            "bottom_bar_spacing",
            "Abutment reinforcement spacing (mm) is required.",
            ("bottom_bar_spacing", "bar_spacing"),
        ),
    ],
    "staircase": [
        ("width", "Staircase flight width (mm) is required.", ("width",)),
        ("length", "Staircase flight span (mm) is required.", ("length", "flight_span", "span")),
        ("thickness", "Staircase waist slab thickness (mm) is required.", ("thickness", "waist_slab")),
        ("clear_cover", "Staircase concrete clear cover (mm) is required.", ("clear_cover",)),
        (
            "bottom_bar_diameter",
            "Staircase main reinforcement bar diameter (mm) is required.",
            ("bottom_bar_diameter", "bar_diameter"),
        ),
        (
            "bottom_bar_spacing",
            "Staircase main reinforcement spacing (mm) is required.",
            ("bottom_bar_spacing", "bar_spacing"),
        ),
        ("riser_mm", "Staircase riser height (mm) is required.", ("riser_mm",)),
        ("tread_mm", "Staircase tread depth (mm) is required.", ("tread_mm",)),
    ],
    "architectural_element": [
        ("arch_width", "Architectural opening/element width (mm) is required.", ("arch_width",)),
        ("arch_height", "Architectural opening/element height (mm) is required.", ("arch_height",)),
    ],
    "architectural_plan_review": [
        ("width", "Plan width dimension is required.", ("width",)),
        ("length", "Plan length dimension is required.", ("length",)),
    ],
    "unknown": [],
}


TASK_COMPATIBILITY_REGISTRY: dict[str, dict[str, Any]] = {
    "footing_reinforcement_detail": {
        "label": "Footing Reinforcement Detailing",
        "compatible_member_types": {"isolated_footing"},
        "cad_supported": True,
    },
    "beam_reinforcement_detail": {
        "label": "Beam / Girder Reinforcement Detailing",
        "compatible_member_types": {"beam", "longitudinal_girder", "cross_beam"},
        "cad_supported": True,
    },
    "column_reinforcement_detail": {
        "label": "Column Reinforcement Detailing",
        "compatible_member_types": {"column"},
        "cad_supported": True,
    },
    "pier_reinforcement_detail": {
        "label": "Pier / Pier Column Reinforcement Validation",
        "compatible_member_types": {"pier"},
        "cad_supported": False,
    },
    "deck_slab_reinforcement_detail": {
        "label": "Deck Slab Reinforcement Validation",
        "compatible_member_types": {"deck_slab"},
        "cad_supported": False,
    },
    "pile_cap_reinforcement_detail": {
        "label": "Pile Cap Reinforcement Validation",
        "compatible_member_types": {"pile_cap"},
        "cad_supported": False,
    },
    "bored_pile_reinforcement_detail": {
        "label": "Bored Pile Reinforcement Validation",
        "compatible_member_types": {"bored_pile"},
        "cad_supported": False,
    },
    "abutment_reinforcement_detail": {
        "label": "Abutment Reinforcement Validation",
        "compatible_member_types": {"abutment"},
        "cad_supported": False,
    },
    "staircase_reinforcement_detail": {
        "label": "Staircase Reinforcement Validation (CAD unsupported)",
        "compatible_member_types": {"staircase"},
        "cad_supported": False,
    },
    "architectural_plan_review": {
        "label": "Architectural Layout Review",
        "compatible_member_types": {"architectural_element"} | (set(ALL_CANONICAL_MEMBER_TYPES) - {"unknown"}),
        "cad_supported": False,
    },
    "all_members_validation": {
        "label": "All Structural Members Validation",
        "compatible_member_types": set(ALL_CANONICAL_MEMBER_TYPES) - {"unknown", "architectural_element"},
        "cad_supported": False,
    },
}


class ClassificationEvidence(BaseModel):
    signal_type: str
    inferred_type: str
    weight: float
    detail: str
    source_reference: Optional[str] = None


class MemberClassificationResult(BaseModel):
    member_id: str
    member_type: CanonicalMemberType
    confidence: float = Field(ge=0.0, le=1.0)
    is_ambiguous: bool = False
    needs_human_review: bool = False
    member_found: bool = True
    classification_source: str = "deterministic_context"
    classification_status: Literal[
        "confirmed", "pending_review", "ambiguous", "unclassified", "not_found"
    ] = "pending_review"
    review_status: Literal["approved", "needs_review", "pending"] = "pending"
    supporting_sources: list[str] = Field(default_factory=list)
    candidate_types: list[str] = Field(default_factory=list)
    evidence: list[ClassificationEvidence] = Field(default_factory=list)
    review_reason: Optional[str] = None


def is_generic_or_null_type(raw: Optional[str]) -> bool:
    """Return True if raw member_type is null, empty, or generic placeholder."""
    if raw is None:
        return True
    return raw.strip().lower() in {"", "none", "null", "general", "other", "unknown", "ambiguous"}


def is_scope_identifier(member_id: Optional[str]) -> bool:
    """Return True for project-wide, group-level, relationship, or span scope IDs."""
    if member_id is None:
        return True
    clean = re.sub(r"\s+", "-", member_id.strip().upper())
    if clean in {"", "DEFAULT", "PROJECT", "UNSPECIFIED"}:
        return True
    if clean.startswith(("SCOPE:", "GROUP:", "RELATIONSHIP:")):
        return True
    return bool(re.match(r"^SPAN-\d+$", clean))


def detect_group_label_ids(member_ids: set[str], explicit_groups: set[str] | None = None) -> set[str]:
    """Identify bare type/group tokens (e.g. 'F1') when concrete child members ('F1-A1') exist.

    Preserves single-member projects (e.g. F1_Input_S200 where F1 is the sole footing) while preventing
    multi-footing/beam/column group labels from being registered alongside F1-A1, F1-A4, etc.
    """
    normalized_ids = {m.strip().upper() for m in member_ids if m and m.strip()}
    groups = {g.strip().upper() for g in (explicit_groups or set()) if g and g.strip()}
    out: set[str] = set()
    for mid in normalized_ids:
        if re.match(r"^[FBCS]\d+$", mid):
            has_child = any(
                other != mid and (other.startswith(f"{mid}-") or other.startswith(f"{mid}_"))
                for other in normalized_ids
            )
            if has_child or mid in groups:
                out.add(mid)
    return out


# Context phrase patterns (stronger than bare ID prefixes)
_TEXT_CONTEXT_PATTERNS: list[tuple[re.Pattern[str], CanonicalMemberType, str]] = [
    (re.compile(r"\bbored[\s\-]*pile", re.IGNORECASE), "bored_pile", "bored pile description"),
    (re.compile(r"\bpile[\s\-]*cap", re.IGNORECASE), "pile_cap", "pile cap description"),
    (re.compile(r"\bstaircase\b|\bwaist\s+slab\b", re.IGNORECASE), "staircase", "staircase description"),
    (re.compile(r"\b(?:deck|cantilever|two[\s\-]*way|one[\s\-]*way)\s+slab\b|\bbridge\s+deck\b", re.IGNORECASE), "deck_slab", "slab description"),
    (re.compile(r"\bcross[\s\-]*beam\b|\bdiaphragm\b", re.IGNORECASE), "cross_beam", "cross beam description"),
    (re.compile(r"\b(?:longitudinal\s+)?girder\b", re.IGNORECASE), "longitudinal_girder", "girder description"),
    (re.compile(r"\bpier\s+column\b|\bintermediate\s+pier\b|\bpier\b", re.IGNORECASE), "pier", "pier description"),
    (re.compile(r"\babutment\b", re.IGNORECASE), "abutment", "abutment description"),
    (re.compile(r"\bisolated\s+footing\b|\bpad\s+footing\b|\bfooting\b", re.IGNORECASE), "isolated_footing", "footing description"),
    (re.compile(r"\bcolumn\b", re.IGNORECASE), "column", "column description"),
    (re.compile(r"\bbeam\b", re.IGNORECASE), "beam", "beam description"),
]

# Weak ID prefix hints — NEVER authoritative on their own (triggers needs_human_review if uncorroborated)
_ID_HINT_PATTERNS: list[tuple[re.Pattern[str], CanonicalMemberType]] = [
    (re.compile(r"^ST[\-_]\d+", re.IGNORECASE), "staircase"),
    (re.compile(r"^BP[\-_]", re.IGNORECASE), "bored_pile"),
    (re.compile(r"^PC[\-_]", re.IGNORECASE), "pile_cap"),
    (re.compile(r"^(?:DS[\-_]?\d+|BAL[\-_]|S\d+[\-_](?:GF|FF|SF|TF))", re.IGNORECASE), "deck_slab"),
    (re.compile(r"^CB[\-_]", re.IGNORECASE), "cross_beam"),
    (re.compile(r"^G\d+[\-_]S\d+", re.IGNORECASE), "longitudinal_girder"),
    (re.compile(r"^P\d+[\-_]C\d+", re.IGNORECASE), "pier"),
    (re.compile(r"^A\d+$", re.IGNORECASE), "abutment"),
    (re.compile(r"^(?:CF|F)\d+(?:[\-_][A-Z]+\d+)?$", re.IGNORECASE), "isolated_footing"),
    (re.compile(r"^B\d+(?:[\-_][A-Z]+\d+)?", re.IGNORECASE), "beam"),
    (re.compile(r"^(?:C\d+|C[\-_][A-Z]+\d+[\-_])", re.IGNORECASE), "column"),
]


_ANY_CONTEXT_LINE_RE = re.compile(
    r"(?:bored[\s\-]*pile|pile[\s\-]*cap|staircase|waist\s+slab|"
    r"(?:deck|cantilever|two[\s\-]*way|one[\s\-]*way)\s+slab|bridge\s+deck|"
    r"cross[\s\-]*beam|diaphragm|girder|pier|abutment|footing|column|beam)",
    re.IGNORECASE,
)
_CTX_TOKEN_RE = re.compile(r"[A-Z0-9]+(?:[\-_/.][A-Z0-9]+)*")


def build_document_context_index(
    text_blobs: list[tuple[str, str]],
) -> dict[str, list[tuple[str, str, CanonicalMemberType, str]]]:
    """Single-pass O(lines) inverted index mapping tokens on context-bearing lines to member types."""
    index: dict[str, list[tuple[str, str, CanonicalMemberType, str]]] = defaultdict(list)
    for source_ref, blob in text_blobs:
        for raw_line in blob.splitlines():
            if not raw_line.strip() or not _ANY_CONTEXT_LINE_RE.search(raw_line):
                continue
            matched_type: CanonicalMemberType | None = None
            matched_desc = ""
            for pat, mtype, desc in _TEXT_CONTEXT_PATTERNS:
                if pat.search(raw_line):
                    matched_type = mtype
                    matched_desc = desc
                    break
            if matched_type is None:
                continue
            line_clean = raw_line.strip()
            seen_tokens: set[str] = set()
            for tok in _CTX_TOKEN_RE.findall(line_clean.upper()):
                if tok not in seen_tokens:
                    seen_tokens.add(tok)
                    index[tok].append((source_ref, line_clean, matched_type, matched_desc))
    return index


def _match_member_context(
    member_id: str,
    text_blobs: list[tuple[str, str]],
    context_index: dict[str, list[tuple[str, str, CanonicalMemberType, str]]] | None = None,
) -> list[ClassificationEvidence]:
    """Search document/text lines referencing member_id for engineering type descriptors."""
    findings: list[ClassificationEvidence] = []
    escaped = re.escape(member_id)
    id_re = re.compile(rf"\b{escaped}\b", re.IGNORECASE)
    if context_index is not None:
        for source_ref, line, mtype, desc in context_index.get(member_id.strip().upper(), []):
            if id_re.search(line):
                findings.append(
                    ClassificationEvidence(
                        signal_type="document_context",
                        inferred_type=mtype,
                        weight=0.82,
                        detail=f"Matched {desc} alongside '{member_id}': {line[:120]}",
                        source_reference=source_ref,
                    )
                )
        return findings

    for source_ref, blob in text_blobs:
        for line in blob.splitlines():
            if not id_re.search(line):
                continue
            for pat, mtype, desc in _TEXT_CONTEXT_PATTERNS:
                if pat.search(line):
                    findings.append(
                        ClassificationEvidence(
                            signal_type="document_context",
                            inferred_type=mtype,
                            weight=0.82,
                            detail=f"Matched {desc} alongside '{member_id}': {line.strip()[:120]}",
                            source_reference=source_ref,
                        )
                    )
                    break
    return findings


def classify_structural_member(
    *,
    member_id: str,
    records: list[Any],
    document_texts: list[tuple[str, str]] | None = None,
    context_index: dict[str, list[tuple[str, str, CanonicalMemberType, str]]] | None = None,
    existing_member: Any | None = None,
) -> MemberClassificationResult:
    """Classify a structural member using multi-signal provenance (registry, labels, context, fields).

    - Never fabricates an isolated_footing (or any type) for a member absent from project data.
    - Never relies exclusively on bare ID prefixes without corroboration.
    - Treats null/generic member types as unconfirmed/pending human review.
    """
    clean_id = member_id.strip().upper()
    if is_scope_identifier(clean_id):
        return MemberClassificationResult(
            member_id=clean_id or "PROJECT",
            member_type="unknown",
            confidence=0.1,
            is_ambiguous=True,
            needs_human_review=True,
            member_found=bool(records),
            classification_source="non_member_scope",
            classification_status="unclassified",
            review_status="needs_review",
            candidate_types=["unknown"],
            evidence=[
                ClassificationEvidence(
                    signal_type="identifier_scope",
                    inferred_type="unknown",
                    weight=0.1,
                    detail=f"Identifier '{clean_id}' represents project/span scope rather than an individual member.",
                )
            ],
            review_reason=f"'{clean_id}' is a project/span-level identifier rather than an individual structural member.",
        )

    # Authoritative engineer-confirmed classification in StructuralMember registry takes precedence
    if existing_member is not None:
        reg_meta = (getattr(existing_member, "dimensions_json", None) or {}).get(
            "_classification", {}
        )
        reg_type = normalize_member_type(getattr(existing_member, "member_type", None))
        if (
            reg_type != "unknown"
            and (
                reg_meta.get("classification_status") == "confirmed"
                or getattr(existing_member, "approval_status", "") == "classification_confirmed"
            )
        ):
            refs = list(reg_meta.get("supporting_sources") or [])
            return MemberClassificationResult(
                member_id=clean_id,
                member_type=reg_type,
                confidence=1.0,
                is_ambiguous=False,
                needs_human_review=False,
                member_found=True,
                classification_source=reg_meta.get("classification_source", "engineer_confirmed"),
                classification_status="confirmed",
                review_status="approved",
                supporting_sources=refs,
                candidate_types=[reg_type],
                evidence=[
                    ClassificationEvidence(
                        signal_type="registry_confirmed",
                        inferred_type=reg_type,
                        weight=1.0,
                        detail=f"Authoritative member registry confirms '{clean_id}' as '{reg_type}'.",
                    )
                ],
                review_reason=None,
            )

    # Member does not exist in project records or StructuralMember registry -> DO NOT guess from ID!
    if not records and existing_member is None:
        return MemberClassificationResult(
            member_id=clean_id,
            member_type="unknown",
            confidence=0.0,
            is_ambiguous=False,
            needs_human_review=False,
            member_found=False,
            classification_source="not_found",
            classification_status="not_found",
            review_status="needs_review",
            supporting_sources=[],
            candidate_types=[],
            evidence=[],
            review_reason=(
                f"Member '{clean_id}' was not found in this project's extracted records or structural member registry."
            ),
        )

    scores: dict[CanonicalMemberType, float] = defaultdict(float)
    strong_types: set[CanonicalMemberType] = set()
    evidence: list[ClassificationEvidence] = []

    # 1. Explicit labels & verified user entries on ExtractedRecord
    for rec in records:
        raw_mtype = getattr(rec, "member_type", None)
        method = getattr(rec, "extraction_method", "deterministic_parser")
        ver_status = getattr(rec, "verification_status", "unverified")
        src_ref = getattr(rec, "source_reference", None)
        orig = getattr(rec, "original_text", None) or ""
        norm_type = normalize_member_type(raw_mtype)

        if norm_type != "unknown":
            if ver_status == "verified" or method == "user_provided":
                w = 0.96
            elif method in {"deterministic_parser", "deterministic_table_extraction", "merged_extraction", "ezdxf_entity_extraction"}:
                w = 0.92
            elif method in {"ai_structured_extraction", "gemini_structured_extraction"}:
                w = max(0.65, min(0.9, float(getattr(rec, "confidence", None) or 0.78)))
            elif method in {"deterministic_regex_extraction", "pdf_text_extraction"}:
                w = max(0.60, min(0.85, float(getattr(rec, "confidence", None) or 0.78)))
            elif method in {"gemini_vision_ocr", "tesseract_ocr"}:
                w = max(0.55, min(0.74, float(getattr(rec, "confidence", None) or 0.70)))
            else:
                w = 0.55
            scores[norm_type] = max(scores[norm_type], w)
            if w >= 0.75:
                strong_types.add(norm_type)
            evidence.append(
                ClassificationEvidence(
                    signal_type=f"record_label:{method}",
                    inferred_type=norm_type,
                    weight=w,
                    detail=f"Record '{getattr(rec, 'field_name', '')}' carries label '{raw_mtype}' ({ver_status}).",
                    source_reference=src_ref,
                )
            )

        # Original snippet context if it names a type
        if orig:
            for pat, mtype, desc in _TEXT_CONTEXT_PATTERNS:
                if pat.search(orig):
                    scores[mtype] = max(scores[mtype], 0.85)
                    strong_types.add(mtype)
                    evidence.append(
                        ClassificationEvidence(
                            signal_type="snippet_context",
                            inferred_type=mtype,
                            weight=0.85,
                            detail=f"Original snippet matched {desc}: {orig[:100]}",
                            source_reference=src_ref,
                        )
                    )
                    break

    # 2. Field signature evidence (domain-specific attributes)
    field_names = {getattr(r, "field_name", "") for r in records if getattr(r, "field_value", None)}
    if "toe_elevation" in field_names:
        scores["bored_pile"] = max(scores["bored_pile"], 0.86)
        strong_types.add("bored_pile")
        evidence.append(
            ClassificationEvidence(
                signal_type="field_signature",
                inferred_type="bored_pile",
                weight=0.86,
                detail="Field 'toe_elevation' indicates a pile foundation element.",
            )
        )
    if "stem_height" in field_names or "base_width" in field_names:
        scores["abutment"] = max(scores["abutment"], 0.84)
        strong_types.add("abutment")
        evidence.append(
            ClassificationEvidence(
                signal_type="field_signature",
                inferred_type="abutment",
                weight=0.84,
                detail="Fields 'stem_height'/'base_width' indicate an abutment wall.",
            )
        )
    if "pile_arrangement" in field_names:
        scores["pile_cap"] = max(scores["pile_cap"], 0.86)
        strong_types.add("pile_cap")
        evidence.append(
            ClassificationEvidence(
                signal_type="field_signature",
                inferred_type="pile_cap",
                weight=0.86,
                detail="Field 'pile_arrangement' indicates a pile cap.",
            )
        )
    if "reinforcement_direction" in field_names:
        scores["deck_slab"] = max(scores["deck_slab"], 0.82)
        strong_types.add("deck_slab")
        evidence.append(
            ClassificationEvidence(
                signal_type="field_signature",
                inferred_type="deck_slab",
                weight=0.82,
                detail="Field 'reinforcement_direction' indicates a slab member.",
            )
        )

    # 3. Document text / GA drawing context mentioning member_id
    if context_index is not None or document_texts:
        ctx_hits = _match_member_context(
            clean_id, document_texts or [], context_index=context_index
        )
        for hit in ctx_hits[:6]:
            inferred = hit.inferred_type  # type: ignore[assignment]
            scores[inferred] = max(scores[inferred], hit.weight)  # type: ignore[index]
            strong_types.add(inferred)  # type: ignore[arg-type]
            evidence.append(hit)

    # 4. Supporting ID pattern hint (weakest signal: <= 0.55 on its own)
    id_hint: CanonicalMemberType | None = None
    for pat, mtype in _ID_HINT_PATTERNS:
        if pat.match(clean_id):
            id_hint = mtype
            # Only boosts confidence moderately if alone; corroborates if already seen
            if mtype in scores:
                scores[mtype] = min(0.98, scores[mtype] + 0.05)
            else:
                scores[mtype] = max(scores[mtype], 0.55)
            evidence.append(
                ClassificationEvidence(
                    signal_type="member_id_hint",
                    inferred_type=mtype,
                    weight=0.55,
                    detail=f"Member ID '{clean_id}' naming pattern suggests '{mtype}' (corroboration required).",
                )
            )
            break

    # Remove 'unknown' if real candidates exist
    scores.pop("unknown", None)
    strong_types.discard("unknown")

    if not scores:
        return MemberClassificationResult(
            member_id=clean_id,
            member_type="unknown",
            confidence=0.2,
            is_ambiguous=False,
            needs_human_review=True,
            member_found=True,
            classification_source="unclassified",
            classification_status="unclassified",
            review_status="needs_review",
            supporting_sources=sorted(
                {str(getattr(r, "source_reference", "")) for r in records if getattr(r, "source_reference", None)}
            ),
            candidate_types=["unknown"],
            evidence=evidence,
            review_reason=(
                f"Member '{clean_id}' has only null/generic member_type labels and no confirmed classification."
            ),
        )

    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    top_type, top_conf = ranked[0]

    # Check genuine ambiguity (conflicting strong labels across sources, e.g. pier vs footing)
    is_ambiguous = False
    if len(strong_types) > 1:
        beam_family = {"beam", "longitudinal_girder", "cross_beam"}
        col_family = {"column", "pier"}
        non_compat = [
            t
            for t in strong_types
            if not (
                (top_type in beam_family and t in beam_family)
                or (top_type in col_family and t in col_family)
            )
        ]
        if len(non_compat) > 1 or (non_compat and non_compat[0] != top_type):
            is_ambiguous = True
            top_conf = min(top_conf, 0.48)

    needs_review = is_ambiguous or top_type == "unknown" or top_conf < LOW_CONFIDENCE_THRESHOLD
    if is_ambiguous:
        cls_status: Literal["confirmed", "pending_review", "ambiguous", "unclassified", "not_found"] = "ambiguous"
        rev_status: Literal["approved", "needs_review", "pending"] = "needs_review"
    elif top_type == "unknown":
        cls_status = "unclassified"
        rev_status = "needs_review"
    elif needs_review:
        cls_status = "pending_review"
        rev_status = "needs_review"
    else:
        cls_status = "confirmed"
        rev_status = "pending"

    review_reason = None
    if is_ambiguous:
        review_reason = (
            f"Ambiguous classification for '{clean_id}': conflicting evidence for "
            + ", ".join(sorted(strong_types))
            + ". Confirm exact member type before validation/CAD."
        )
    elif top_conf < LOW_CONFIDENCE_THRESHOLD:
        review_reason = (
            f"Low-confidence classification for '{clean_id}' ({top_type}, conf={int(top_conf * 100)}%) "
            f"without explicit schedule category or verified context ({id_hint or 'partial signal'}). Engineer confirmation required."
        )

    supporting_sources = sorted(
        {e.source_reference for e in evidence if e.source_reference}
        | {str(getattr(r, "source_reference", "")) for r in records if getattr(r, "source_reference", None)}
    )

    return MemberClassificationResult(
        member_id=clean_id,
        member_type=top_type,
        confidence=round(float(top_conf), 3),
        is_ambiguous=is_ambiguous,
        needs_human_review=needs_review,
        member_found=True,
        classification_source="multi_signal" if len(evidence) > 1 else (evidence[0].signal_type if evidence else "heuristic"),
        classification_status=cls_status,
        review_status=rev_status,
        supporting_sources=supporting_sources,
        candidate_types=[t for t, _ in ranked],
        evidence=evidence[:10],
        review_reason=review_reason,
    )


def get_member_required_specs(member_type: str, task_type: str) -> list[FieldSpecTuple]:
    """Return member-specific validation specs appropriate for member_type and task_type."""
    if task_type == "architectural_plan_review":
        return MEMBER_REQUIRED_FIELDS["architectural_plan_review"]
    canonical = normalize_member_type(member_type)
    return MEMBER_REQUIRED_FIELDS.get(canonical, MEMBER_REQUIRED_FIELDS["unknown"])


def is_member_compatible_with_task(member_type: str, task_type: str) -> tuple[bool, str | None]:
    """Check whether a classified member belongs to the selected engineering task."""
    canonical = normalize_member_type(member_type)
    if canonical == "unknown":
        return (
            False,
            "Excluded because member type is unknown/unclassified and requires engineer classification review.",
        )

    task_cfg = TASK_COMPATIBILITY_REGISTRY.get(task_type)
    if not task_cfg:
        return True, None

    compat_types: set[str] = task_cfg["compatible_member_types"]
    if canonical in compat_types:
        return True, None

    compat_labels = ", ".join(MEMBER_TYPE_LABELS.get(t, t) for t in sorted(compat_types))
    m_label = MEMBER_TYPE_LABELS.get(canonical, canonical)
    task_label = task_cfg["label"]
    suggested = get_compatible_task_for_member_type(canonical)
    hint = f" Use '{suggested}' instead." if suggested else ""
    return (
        False,
        f"Excluded from '{task_label}': classified as {m_label} (task applies only to {compat_labels}).{hint}",
    )


def get_compatible_task_for_member_type(member_type: str) -> str | None:
    canonical = normalize_member_type(member_type)
    mapping = {
        "isolated_footing": "footing_reinforcement_detail",
        "beam": "beam_reinforcement_detail",
        "longitudinal_girder": "beam_reinforcement_detail",
        "cross_beam": "beam_reinforcement_detail",
        "column": "column_reinforcement_detail",
        "pier": "pier_reinforcement_detail",
        "deck_slab": "deck_slab_reinforcement_detail",
        "pile_cap": "pile_cap_reinforcement_detail",
        "bored_pile": "bored_pile_reinforcement_detail",
        "abutment": "abutment_reinforcement_detail",
        "staircase": "staircase_reinforcement_detail",
        "architectural_element": "architectural_plan_review",
    }
    return mapping.get(canonical)
