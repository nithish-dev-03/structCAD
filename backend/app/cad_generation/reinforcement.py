import math

from ezdxf.layouts import Modelspace
from pydantic import BaseModel

from app.cad_generation.ir import CADDrawingIR


class BBSLineItem(BaseModel):
    member_id: str
    bar_mark: str
    bar_diameter_mm: float
    quantity: int
    cut_length_mm: float
    shape_code: str
    bending_dimensions: dict[str, float]
    total_length_m: float
    total_weight_kg: float
    source_reference: str


def steel_unit_weight_kg_per_m(diameter_mm: float) -> float:
    """Standard steel linear mass density (d^2 / 162.2 kg/m)."""
    return (diameter_mm ** 2) / 162.2


def calculate_footing_bbs(ir: CADDrawingIR) -> list[BBSLineItem]:
    """Deterministically compute Bar Bending Schedule from validated footing IR."""
    width = ir.dimensions_mm["width"]
    length = ir.dimensions_mm["length"]
    thickness = ir.dimensions_mm["thickness"]
    cover = ir.clear_cover_mm

    items: list[BBSLineItem] = []
    hook_leg = max(0.0, thickness - 2 * cover)

    for layer_key, spec in ir.reinforcement.items():
        if "transverse" in layer_key or "y" in layer_key.lower():
            clear_bar_span = max(100.0, length - 2 * cover)
            dist_span = max(100.0, width - 2 * cover)
        else:
            clear_bar_span = max(100.0, width - 2 * cover)
            dist_span = max(100.0, length - 2 * cover)

        qty = spec.quantity or (math.floor(dist_span / spec.spacing_mm) + 1)
        # BS 8666 / IS 2502 Shape 21 (U-bar / straight with two 90-degree end hooks)
        bend_deduction = 4.0 * spec.diameter_mm
        cut_len_mm = round(clear_bar_span + 2.0 * hook_leg - bend_deduction, 1)
        total_len_m = round((cut_len_mm * qty) / 1000.0, 3)
        weight_kg = round(total_len_m * steel_unit_weight_kg_per_m(spec.diameter_mm), 2)

        items.append(
            BBSLineItem(
                member_id=ir.member_id,
                bar_mark=spec.bar_mark,
                bar_diameter_mm=spec.diameter_mm,
                quantity=qty,
                cut_length_mm=cut_len_mm,
                shape_code="21",
                bending_dimensions={
                    "A": round(hook_leg, 1),
                    "B": round(clear_bar_span, 1),
                    "C": round(hook_leg, 1),
                },
                total_length_m=total_len_m,
                total_weight_kg=weight_kg,
                source_reference=spec.source,
            )
        )
    return items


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

    # Representative bars in X direction (spaced along Y)
    y = inner_y0
    while y <= inner_y1 + 1e-6:
        msp.add_line((inner_x0, y), (inner_x1, y), dxfattribs={"layer": layer})
        y += spacing_y

    # Representative bars in Y direction (spaced along X)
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
) -> None:
    """Draw bottom longitudinal bar with 90-deg hooks + transverse bar circles in section."""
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
