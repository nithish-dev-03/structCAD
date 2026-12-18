import math
from typing import Optional

from ezdxf.layouts import Modelspace
from pydantic import BaseModel, Field

from app.cad_generation.ir import (
    BeamDetailIR,
    BeamStirrupZone,
    CADDrawingIR,
    ColumnDetailIR,
    FootingDetailIR,
    ReinforcementSpec,
)


class BBSLineItem(BaseModel):
    member_id: str
    bar_mark: str
    bar_diameter_mm: float
    quantity: int
    quantity_source: str = "derived"
    cut_length_mm: float
    cut_length_source: str = "derived"
    shape_code: str
    bending_dimensions: dict[str, float]
    total_length_m: float
    total_weight_kg: float
    calculation_rule: str = ""
    source_reference: str
    provenance_notes: list[str] = Field(default_factory=list)


def steel_unit_weight_kg_per_m(diameter_mm: float) -> float:
    """Standard steel linear mass density (d^2 / 162.2 kg/m)."""
    if diameter_mm <= 0:
        raise ValueError("Bar diameter must be positive.")
    return (diameter_mm ** 2) / 162.2


def _compute_quantity_from_spacing(
    *,
    distribution_span_mm: float,
    spacing_mm: float,
    spec: ReinforcementSpec,
    context_label: str,
) -> tuple[int, str, str]:
    """Return (quantity, quantity_source, calculation_rule) without inventing defaults."""
    if spec.quantity is not None and spec.quantity_source == "source_provided":
        return (
            spec.quantity,
            "source_provided",
            f"Verified source quantity ({spec.quantity} nos) for {context_label}.",
        )
    if spacing_mm <= 0:
        raise ValueError(f"Invalid positive spacing_mm required for {context_label}.")
    if distribution_span_mm <= 0:
        raise ValueError(
            f"Insufficient distribution span ({distribution_span_mm} mm) after cover for {context_label}."
        )
    qty = math.floor(distribution_span_mm / spacing_mm) + 1
    rule = (
        f"floor({round(distribution_span_mm, 1)} / {round(spacing_mm, 1)}) + 1 = {qty} "
        f"(explicit spacing distribution rule for {context_label})"
    )
    return qty, "derived", rule


def calculate_footing_bbs(ir: CADDrawingIR) -> list[BBSLineItem]:
    """Deterministically compute Bar Bending Schedule from validated footing IR."""
    footing = ir.member_ir if isinstance(ir.member_ir, FootingDetailIR) else None
    width = footing.width_mm if footing else ir.dimensions_mm["width"]
    length = footing.length_mm if footing else ir.dimensions_mm["length"]
    thickness = footing.thickness_mm if footing else ir.dimensions_mm["thickness"]
    cover = footing.clear_cover_mm if footing else ir.clear_cover_mm
    side_cover = (footing.side_cover_mm if footing and footing.side_cover_mm else cover)

    if width - 2 * side_cover <= 0 or length - 2 * side_cover <= 0:
        raise ValueError("Side cover exceeds footing plan dimensions.")
    if thickness - 2 * cover <= 0:
        raise ValueError("Clear cover exceeds footing thickness.")

    layers_to_calc: list[tuple[str, ReinforcementSpec]] = []
    if footing:
        layers_to_calc.append(("bottom_longitudinal", footing.bottom_longitudinal))
        if footing.bottom_transverse is not None:
            layers_to_calc.append(("bottom_transverse", footing.bottom_transverse))
        if footing.top_reinforcement_specified:
            if footing.top_longitudinal is not None:
                layers_to_calc.append(("top_longitudinal", footing.top_longitudinal))
            if footing.top_transverse is not None:
                layers_to_calc.append(("top_transverse", footing.top_transverse))
    else:
        layers_to_calc = list(ir.reinforcement.items())

    items: list[BBSLineItem] = []
    for layer_key, spec in layers_to_calc:
        is_transverse = "transverse" in layer_key or "y" in layer_key.lower()
        if is_transverse:
            clear_bar_span = length - 2 * side_cover
            dist_span = width - 2 * side_cover
            # Inner orthogonal layer sits one bar diameter above outer layer
            hook_leg = max(0.0, thickness - 2 * cover - spec.diameter_mm)
        else:
            clear_bar_span = width - 2 * side_cover
            dist_span = length - 2 * side_cover
            hook_leg = max(0.0, thickness - 2 * cover)

        if clear_bar_span <= 0 or dist_span <= 0:
            raise ValueError(f"Invalid effective span after cover for '{layer_key}'.")

        if spec.spacing_mm is None and spec.quantity is None:
            raise ValueError(f"Missing both spacing and quantity for '{layer_key}'.")

        qty, qty_src, qty_rule = _compute_quantity_from_spacing(
            distribution_span_mm=dist_span,
            spacing_mm=spec.spacing_mm or 0.0,
            spec=spec,
            context_label=f"{ir.member_id}.{layer_key}",
        )

        # Preserve verified source cut length / shape code when available
        if spec.cut_length_mm is not None:
            cut_len_mm = round(spec.cut_length_mm, 1)
            cut_src = "source_provided"
            shape_code = spec.shape_code or "21"
            bend_dims = spec.bending_dimensions or {
                "A": round(hook_leg, 1),
                "B": round(clear_bar_span, 1),
                "C": round(hook_leg, 1),
            }
            calc_rule = f"{qty_rule}; verified source cut length ({cut_len_mm} mm)"
        else:
            # BS 8666 / IS 2502 Shape 21 straight-leg sum minus standard 90-deg bend allowance (2d per bend = 4d)
            shape_code = spec.shape_code or "21"
            bend_deduction = 4.0 * spec.diameter_mm
            cut_len_mm = round(clear_bar_span + 2.0 * hook_leg - bend_deduction, 1)
            cut_src = "derived"
            bend_dims = {
                "A": round(hook_leg, 1),
                "B": round(clear_bar_span, 1),
                "C": round(hook_leg, 1),
            }
            calc_rule = (
                f"{qty_rule}; cut_len = B({round(clear_bar_span, 1)}) + 2*A({round(hook_leg, 1)}) "
                f"- 4*d({round(bend_deduction, 1)}) = {cut_len_mm} mm [BS 8666 Shape {shape_code}]"
            )

        total_len_m = round((cut_len_mm * qty) / 1000.0, 3)
        weight_kg = round(total_len_m * steel_unit_weight_kg_per_m(spec.diameter_mm), 2)

        items.append(
            BBSLineItem(
                member_id=ir.member_id,
                bar_mark=spec.bar_mark,
                bar_diameter_mm=spec.diameter_mm,
                quantity=qty,
                quantity_source=qty_src,
                cut_length_mm=cut_len_mm,
                cut_length_source=cut_src,
                shape_code=shape_code,
                bending_dimensions=bend_dims,
                total_length_m=total_len_m,
                total_weight_kg=weight_kg,
                calculation_rule=calc_rule,
                source_reference=spec.source,
                provenance_notes=[
                    f"layer={layer_key}",
                    f"bar_mark_source={spec.bar_mark_source}",
                    f"verification_status={spec.verification_status}",
                ],
            )
        )
    return items


def calculate_beam_bbs(beam: BeamDetailIR) -> list[BBSLineItem]:
    """Deterministically compute BBS for beam longitudinal steel and stirrup zones."""
    items: list[BBSLineItem] = []
    anchorage = beam.anchorage_length_mm if beam.anchorage_length_mm is not None else 0.0
    main_clear = beam.span_mm - 2.0 * beam.clear_cover_mm
    if main_clear <= 0:
        raise ValueError("Beam clear cover exceeds span.")

    for label, spec, shape in [
        ("bottom_longitudinal", beam.bottom_longitudinal, "00" if anchorage == 0 else "11"),
        ("top_longitudinal", beam.top_longitudinal, "00" if anchorage == 0 else "11"),
    ]:
        qty = spec.quantity
        if qty is None:
            raise ValueError(f"Beam '{beam.member_id}' {label} requires explicit bar quantity.")
        if spec.cut_length_mm is not None:
            cut_len = round(spec.cut_length_mm, 1)
            cut_src = "source_provided"
            rule = f"Verified source cut length for {label}."
        else:
            cut_len = round(main_clear + 2.0 * anchorage, 1)
            cut_src = "derived"
            rule = f"cut_len = span({beam.span_mm}) - 2*cover({beam.clear_cover_mm}) + 2*anchorage({anchorage})"
        total_m = round((cut_len * qty) / 1000.0, 3)
        weight_kg = round(total_m * steel_unit_weight_kg_per_m(spec.diameter_mm), 2)
        items.append(
            BBSLineItem(
                member_id=beam.member_id,
                bar_mark=spec.bar_mark,
                bar_diameter_mm=spec.diameter_mm,
                quantity=qty,
                quantity_source=spec.quantity_source,
                cut_length_mm=cut_len,
                cut_length_source=cut_src,
                shape_code=spec.shape_code or shape,
                bending_dimensions={"A": round(main_clear, 1), "B": round(anchorage, 1)},
                total_length_m=total_m,
                total_weight_kg=weight_kg,
                calculation_rule=rule,
                source_reference=spec.source,
                provenance_notes=[f"layer={label}", f"verification_status={beam.verification_status}"],
            )
        )

    stirrup_w = beam.width_mm - 2.0 * beam.clear_cover_mm
    stirrup_d = beam.depth_mm - 2.0 * beam.clear_cover_mm
    if stirrup_w <= 0 or stirrup_d <= 0:
        raise ValueError("Beam cover exceeds section dimensions.")

    for idx, zone in enumerate(beam.stirrup_zones, start=1):
        zone_len = max(0.0, (zone.end_ratio - zone.start_ratio) * main_clear)
        qty = math.floor(zone_len / zone.spacing_mm) + 1
        hook = 10.0 * zone.diameter_mm
        cut_len = round(2.0 * (stirrup_w + stirrup_d) + 2.0 * hook, 1)
        total_m = round((cut_len * qty) / 1000.0, 3)
        weight_kg = round(total_m * steel_unit_weight_kg_per_m(zone.diameter_mm), 2)
        items.append(
            BBSLineItem(
                member_id=beam.member_id,
                bar_mark=zone.bar_mark or f"{beam.member_id}-ST{idx}",
                bar_diameter_mm=zone.diameter_mm,
                quantity=qty,
                quantity_source="derived",
                cut_length_mm=cut_len,
                cut_length_source="derived",
                shape_code="51",
                bending_dimensions={"A": round(stirrup_w, 1), "B": round(stirrup_d, 1)},
                total_length_m=total_m,
                total_weight_kg=weight_kg,
                calculation_rule=(
                    f"Zone '{zone.zone_name}': floor({round(zone_len, 1)}/{zone.spacing_mm})+1={qty}; "
                    f"perimeter 2*(w+d)+2*10d [BS 8666 Shape 51]"
                ),
                source_reference=zone.source,
                provenance_notes=[f"zone={zone.zone_name}", f"legs={zone.legs}"],
            )
        )
    return items


def calculate_column_bbs(col: ColumnDetailIR) -> list[BBSLineItem]:
    """Deterministically compute BBS for column longitudinal bars and closed ties."""
    items: list[BBSLineItem] = []
    qty = col.longitudinal_bars.quantity
    if qty is None or qty < 4:
        raise ValueError("Column longitudinal bar quantity >= 4 is required.")

    if col.longitudinal_bars.cut_length_mm is not None:
        bar_len = round(col.longitudinal_bars.cut_length_mm, 1)
        bar_len_src = "source_provided"
        bar_rule = "Verified source longitudinal bar cut length."
    elif col.height_mm is not None:
        lap = col.lap_splice_length_mm or 0.0
        bar_len = round(col.height_mm + lap, 1)
        bar_len_src = "derived"
        bar_rule = f"height({col.height_mm}) + lap({lap}) = {bar_len} mm"
    else:
        raise ValueError(
            f"Column '{col.member_id}' requires either verified cut_length or column height_mm to compute BBS length."
        )

    bar_total_m = round((bar_len * qty) / 1000.0, 3)
    bar_wt = round(bar_total_m * steel_unit_weight_kg_per_m(col.longitudinal_bars.diameter_mm), 2)
    items.append(
        BBSLineItem(
            member_id=col.member_id,
            bar_mark=col.longitudinal_bars.bar_mark,
            bar_diameter_mm=col.longitudinal_bars.diameter_mm,
            quantity=qty,
            quantity_source=col.longitudinal_bars.quantity_source,
            cut_length_mm=bar_len,
            cut_length_source=bar_len_src,
            shape_code=col.longitudinal_bars.shape_code or ("11" if col.lap_splice_length_mm else "00"),
            bending_dimensions={"A": bar_len},
            total_length_m=bar_total_m,
            total_weight_kg=bar_wt,
            calculation_rule=bar_rule,
            source_reference=col.longitudinal_bars.source,
            provenance_notes=[f"bar_count={qty}"],
        )
    )

    tie_w = col.width_mm - 2.0 * col.clear_cover_mm
    tie_d = col.depth_mm - 2.0 * col.clear_cover_mm
    if tie_w <= 0 or tie_d <= 0:
        raise ValueError("Column clear cover exceeds section width or depth.")
    if col.height_mm is not None:
        tie_qty = math.floor(col.height_mm / col.tie_spacing_mm) + 1
        tie_cut = round(2.0 * (tie_w + tie_d) + 20.0 * col.tie_diameter_mm, 1)
        tie_total_m = round((tie_cut * tie_qty) / 1000.0, 3)
        tie_wt = round(tie_total_m * steel_unit_weight_kg_per_m(col.tie_diameter_mm), 2)
        items.append(
            BBSLineItem(
                member_id=col.member_id,
                bar_mark=col.tie_bar_mark or f"{col.member_id}-TIE",
                bar_diameter_mm=col.tie_diameter_mm,
                quantity=tie_qty,
                quantity_source="derived",
                cut_length_mm=tie_cut,
                cut_length_source="derived",
                shape_code="51",
                bending_dimensions={"A": round(tie_w, 1), "B": round(tie_d, 1)},
                total_length_m=tie_total_m,
                total_weight_kg=tie_wt,
                calculation_rule=f"floor({col.height_mm}/{col.tie_spacing_mm})+1={tie_qty}; 2*(w+d)+20d [Shape 51]",
                source_reference=col.longitudinal_bars.source,
                provenance_notes=[f"tie_config={col.tie_configuration}"],
            )
        )
    return items


def compute_column_perimeter_bar_positions(
    *,
    x0: float,
    y0: float,
    width: float,
    depth: float,
    cover: float,
    bar_radius: float,
    quantity: int,
) -> list[tuple[float, float]]:
    """Distribute exact `quantity` longitudinal bars symmetrically around rectangular column perimeter."""
    if quantity < 4:
        raise ValueError("Rectangular column requires at least 4 corner bars.")

    x_min = x0 + cover + bar_radius
    x_max = x0 + width - cover - bar_radius
    y_min = y0 + cover + bar_radius
    y_max = y0 + depth - cover - bar_radius

    if x_max <= x_min or y_max <= y_min:
        raise ValueError("Column clear cover and bar radius exceed section dimensions.")

    coords: list[tuple[float, float]] = [
        (x_min, y_min),
        (x_max, y_min),
        (x_max, y_max),
        (x_min, y_max),
    ]
    remaining = quantity - 4
    if remaining == 0:
        return coords

    # Distribute remaining bars across opposite faces proportionally to width vs depth
    pairs = remaining // 2
    odd_extra = remaining % 2
    nx_pairs = round(pairs * (width / (width + depth))) if pairs > 0 else 0
    ny_pairs = pairs - nx_pairs

    for i in range(1, nx_pairs + 1):
        frac = i / (nx_pairs + 1)
        bx = x_min + frac * (x_max - x_min)
        coords.append((bx, y_min))
        coords.append((bx, y_max))

    for j in range(1, ny_pairs + 1):
        frac = j / (ny_pairs + 1)
        by = y_min + frac * (y_max - y_min)
        coords.append((x_min, by))
        coords.append((x_max, by))

    if odd_extra:
        coords.append(((x_min + x_max) / 2.0, y_min))

    return coords


def draw_footing_rebar_plan(
    msp: Modelspace,
    *,
    x0: float,
    y0: float,
    width: float,
    length: float,
    cover: float,
    spacing_x: float,
    spacing_y: float,
    layer: str,
) -> None:
    """Draw orthogonal reinforcement mesh inside footing plan."""
    inner_x0 = x0 + cover
    inner_x1 = x0 + width - cover
    inner_y0 = y0 + cover
    inner_y1 = y0 + length - cover
    if inner_x1 <= inner_x0 or inner_y1 <= inner_y0:
        raise ValueError("Cover exceeds footing plan dimensions.")

    y = inner_y0
    while y <= inner_y1 + 1e-6:
        msp.add_line((inner_x0, y), (inner_x1, y), dxfattribs={"layer": layer})
        y += spacing_y

    x = inner_x0
    while x <= inner_x1 + 1e-6:
        msp.add_line((x, inner_y0), (x, inner_y1), dxfattribs={"layer": layer})
        x += spacing_x


def draw_footing_rebar_section(
    msp: Modelspace,
    *,
    x0: float,
    y0: float,
    width: float,
    thickness: float,
    cover: float,
    dia_mm: float,
    spacing_mm: float,
    layer: str,
    top_layer: Optional[str] = None,
    top_dia_mm: Optional[float] = None,
    top_spacing_mm: Optional[float] = None,
) -> None:
    """Draw bottom longitudinal U-bar + transverse circles (and top mesh only when specified)."""
    bar_y = y0 + cover + dia_mm / 2.0
    hook_top_y = y0 + thickness - cover
    x_left = x0 + cover
    x_right = x0 + width - cover

    msp.add_lwpolyline(
        [(x_left, hook_top_y), (x_left, bar_y), (x_right, bar_y), (x_right, hook_top_y)],
        dxfattribs={"layer": layer, "const_width": max(4.0, dia_mm * 0.4)},
    )

    x = x_left + dia_mm
    while x <= x_right - dia_mm + 1e-6:
        msp.add_circle(
            center=(x, bar_y + dia_mm),
            radius=max(4.0, dia_mm / 2.0),
            dxfattribs={"layer": layer},
        )
        x += spacing_mm

    if top_layer and top_dia_mm and top_spacing_mm:
        top_y = y0 + thickness - cover - top_dia_mm / 2.0
        hook_bot_y = y0 + cover
        msp.add_lwpolyline(
            [(x_left, hook_bot_y), (x_left, top_y), (x_right, top_y), (x_right, hook_bot_y)],
            dxfattribs={"layer": top_layer, "const_width": max(4.0, top_dia_mm * 0.4)},
        )
        tx = x_left + top_dia_mm
        while tx <= x_right - top_dia_mm + 1e-6:
            msp.add_circle(
                center=(tx, top_y - top_dia_mm),
                radius=max(4.0, top_dia_mm / 2.0),
                dxfattribs={"layer": top_layer},
            )
            tx += top_spacing_mm


def draw_beam_stirrup_zones(
    msp: Modelspace,
    *,
    x0: float,
    y0: float,
    span: float,
    depth: float,
    cover: float,
    zones: list[BeamStirrupZone],
    layer: str,
) -> None:
    """Draw stirrup vertical legs in beam elevation across each configured spacing zone."""
    y_bot = y0 + cover
    y_top = y0 + depth - cover
    clear_span = span - 2.0 * cover
    for zone in zones:
        zx0 = x0 + cover + zone.start_ratio * clear_span
        zx1 = x0 + cover + zone.end_ratio * clear_span
        x = zx0
        while x <= zx1 + 1e-6:
            msp.add_line((x, y_bot), (x, y_top), dxfattribs={"layer": layer})
            x += zone.spacing_mm
