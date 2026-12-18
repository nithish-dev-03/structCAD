from ezdxf.enums import TextEntityAlignment
from ezdxf.layouts import Modelspace

from app.cad_generation.ir import CADDrawingIR


def add_title_and_notes(
    msp: Modelspace,
    ir: CADDrawingIR,
    *,
    origin_x: float,
    origin_y: float,
    layers: dict[str, str],
) -> None:
    """Add drawing title header, engineering parameters, and approval watermark."""
    anno_layer = layers["annotations"]
    title_layer = layers["title_block"]

    msp.add_text(
        f"STRUCTURAL DETAIL: {ir.member_id} ({ir.drawing_type.replace('_', ' ').upper()})",
        height=45,
        dxfattribs={"layer": title_layer},
    ).set_placement((origin_x, origin_y), align=TextEntityAlignment.LEFT)

    notes_lines = [
        f"UNITS: {ir.units} | SCALE: {ir.scale} | LAYER STD: {ir.layer_standard}",
        f"CONCRETE: {ir.concrete_grade or 'UNSPECIFIED'} | STEEL: {ir.steel_grade or 'UNSPECIFIED'} | COVER: {ir.clear_cover_mm} mm",
        f"APPROVAL STATUS: {ir.approval_status.upper()} — FOR ENGINEER VERIFICATION",
    ]
    for idx, line in enumerate(notes_lines, start=1):
        msp.add_text(
            line,
            height=26,
            dxfattribs={"layer": anno_layer},
        ).set_placement((origin_x, origin_y - idx * 45), align=TextEntityAlignment.LEFT)


def add_label(
    msp: Modelspace,
    text: str,
    pos: tuple[float, float],
    layer: str,
    height: float = 30.0,
) -> None:
    msp.add_text(
        text,
        height=height,
        dxfattribs={"layer": layer},
    ).set_placement(pos, align=TextEntityAlignment.LEFT)
