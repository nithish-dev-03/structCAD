from typing import Optional

# Conversion factors to millimeters (canonical CAD/engineering working unit)
LENGTH_UNITS_TO_MM: dict[str, float] = {
    "mm": 1.0,
    "millimeter": 1.0,
    "millimeters": 1.0,
    "cm": 10.0,
    "centimeter": 10.0,
    "centimeters": 10.0,
    "m": 1000.0,
    "meter": 1000.0,
    "meters": 1000.0,
    "in": 25.4,
    "inch": 25.4,
    "inches": 25.4,
    "ft": 304.8,
    "foot": 304.8,
    "feet": 304.8,
}

COUNT_UNITS: set[str] = {"nos", "no", "bar", "bars", "ea", "each", "pcs", ""}

DIMENSIONAL_FIELDS: set[str] = {
    "width",
    "length",
    "thickness",
    "depth",
    "diameter",
    "clear_cover",
    "side_cover",
    "bottom_bar_diameter",
    "bottom_bar_spacing",
    "bottom_transverse_diameter",
    "bottom_transverse_spacing",
    "longitudinal_bar_diameter",
    "main_bar_diameter",
    "top_bar_diameter",
    "top_bar_spacing",
    "stirrup_diameter",
    "stirrup_spacing",
    "stirrup_left_spacing",
    "stirrup_right_spacing",
    "tie_diameter",
    "tie_spacing",
    "confinement_spacing",
    "confinement_length",
    "lap_splice_length",
    "lap_or_coupler_length",
    "anchorage_length",
    "cut_length",
    "column_height",
    "column_width",
    "column_length",
    "stem_height",
    "stem_thickness",
    "base_width",
    "base_length",
    "span",
    "span_length",
    "toe_elevation",
    "bottom_elevation",
    "top_elevation",
    "bend_a",
    "bend_b",
    "bend_c",
    "bend_d",
    "top_cut_length",
    "riser_mm",
    "tread_mm",
    "arch_width",
    "arch_height",
    "distribution_bar_diameter",
    "distribution_bar_spacing",
}

SIGNED_DIMENSIONAL_FIELDS: set[str] = {
    "bottom_elevation",
    "top_elevation",
    "toe_elevation",
}

COUNT_FIELDS: set[str] = {
    "bar_quantity",
    "bottom_bar_quantity",
    "top_bar_quantity",
    "longitudinal_bar_quantity",
    "main_bar_quantity",
    "bars_per_member",
    "arch_quantity",
}

REBAR_DIAMETER_FIELDS: set[str] = {
    "bottom_bar_diameter",
    "bottom_transverse_diameter",
    "longitudinal_bar_diameter",
    "main_bar_diameter",
    "top_bar_diameter",
    "stirrup_diameter",
    "tie_diameter",
    "distribution_bar_diameter",
}


def parse_dimensional_value_to_mm(
    value_str: Optional[str],
    explicit_unit: Optional[str],
    *,
    project_default_units: str = "mm",
    field_name: str = "",
) -> tuple[Optional[float], Optional[str], Optional[str]]:
    """Convert an engineering length/dimension value cleanly to millimeters.

    Requirements:
    - Preserve original value and unit.
    - Explicit unit ALWAYS takes precedence over project_default_units (never interpret 'mm' as 'ft').
    - Reject unknown or incompatible units cleanly with a descriptive error string.
    """
    if value_str is None or str(value_str).strip() == "":
        return None, None, f"Missing numeric value for '{field_name}'."

    try:
        numeric_val = float(str(value_str).strip())
    except ValueError:
        return None, None, f"Non-numeric dimension '{value_str}' for '{field_name}'."

    raw_unit = explicit_unit.strip().lower() if explicit_unit is not None else ""
    if raw_unit:
        if raw_unit in LENGTH_UNITS_TO_MM:
            return numeric_val * LENGTH_UNITS_TO_MM[raw_unit], raw_unit, None
        return (
            None,
            raw_unit,
            f"Unknown or incompatible length unit '{explicit_unit}' for '{field_name}'. "
            "Supported length units: mm, cm, m, in, ft.",
        )

    # No explicit unit on record -> fall back to validated project_default_units
    fallback_unit = (project_default_units or "mm").strip().lower()
    if fallback_unit in LENGTH_UNITS_TO_MM:
        return (
            numeric_val * LENGTH_UNITS_TO_MM[fallback_unit],
            f"{fallback_unit} (project_default)",
            None,
        )
    return (
        None,
        fallback_unit,
        f"Unsupported project default unit '{project_default_units}' for '{field_name}'.",
    )


def parse_count_value(
    value_str: Optional[str],
    explicit_unit: Optional[str],
    *,
    field_name: str = "",
) -> tuple[Optional[int], Optional[str]]:
    """Validate an integer bar count with compatible unit ('nos', 'bars', None)."""
    if value_str is None or str(value_str).strip() == "":
        return None, f"Missing integer count for '{field_name}'."
    try:
        num = float(str(value_str).strip())
    except ValueError:
        return None, f"Non-numeric count '{value_str}' for '{field_name}'."
    if num != int(num):
        return None, f"Bar count for '{field_name}' must be a whole integer (got '{value_str}')."
    u = (explicit_unit or "").strip().lower()
    if u not in COUNT_UNITS:
        return (
            None,
            f"Incompatible unit '{explicit_unit}' for count field '{field_name}' (expected 'nos' or unitless).",
        )
    return int(num), None


def convert_length_from_mm(value_mm: float, target_unit: str) -> float:
    """Convert an internal millimeter length to target CAD/display unit."""
    u = (target_unit or "mm").strip().lower()
    factor = LENGTH_UNITS_TO_MM.get(u)
    if factor is None:
        raise ValueError(f"Unsupported target length unit '{target_unit}'.")
    return value_mm / factor
