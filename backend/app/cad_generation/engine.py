from pathlib import Path
from typing import Any

import ezdxf

from app.cad_generation.annotation import add_label, add_title_and_notes
from app.cad_generation.geometry import (
    draw_center_lines,
    draw_concrete_hatch,
    draw_linear_dimension,
    draw_rectangle,
)
from app.cad_generation.ir import CADDrawingIR
from app.cad_generation.layers import setup_layers
from app.cad_generation.reinforcement import (
    BBSLineItem,
    calculate_footing_bbs,
    draw_footing_rebar_plan,
    draw_footing_rebar_section,
)
from app.cad_generation.validator import validate_dxf_file


class CadGenerationEngine:
    """Modular DXF CAD generator consuming validated CADDrawingIR payloads."""

    def generate(
        self, ir: CADDrawingIR, output_path: Path
    ) -> tuple[dict[str, Any], list[BBSLineItem]]:
        doc = ezdxf.new("R2010", setup=True)
        doc.header["$INSUNITS"] = {"mm": 4, "m": 6, "in": 1}.get(ir.units, 4)
        layers = setup_layers(doc, ir.layer_standard)
        msp = doc.modelspace()

        if ir.drawing_type == "footing_reinforcement_detail":
            bbs_items = self._render_footing_detail(msp, ir, layers)
        elif ir.drawing_type == "beam_reinforcement_detail":
            bbs_items = self._render_beam_detail(msp, ir, layers)
        else:
            bbs_items = self._render_column_detail(msp, ir, layers)

        output_path.parent.mkdir(parents=True, exist_ok=True)
        doc.saveas(str(output_path))
        report = validate_dxf_file(output_path, list(layers.values()))
        return report, bbs_items

    def _render_footing_detail(
        self, msp, ir: CADDrawingIR, layers: dict[str, str]
    ) -> list[BBSLineItem]:
        width = ir.dimensions_mm["width"]
        length = ir.dimensions_mm["length"]
        thickness = ir.dimensions_mm["thickness"]
        cover = ir.clear_cover_mm

        bot_long = ir.reinforcement.get("bottom_longitudinal") or next(
            iter(ir.reinforcement.values())
        )
        bot_trans = ir.reinforcement.get("bottom_transverse", bot_long)

        # 1. Plan View at (0, 0)
        draw_rectangle(msp, 0, 0, width, length, layers["concrete"])
        draw_center_lines(msp, width / 2.0, length / 2.0, width / 2.0, length / 2.0, layers["centerlines"])
        draw_footing_rebar_plan(
            msp,
            x0=0,
            y0=0,
            width=width,
            length=length,
            cover=cover,
            spacing_x=bot_long.spacing_mm,
            spacing_y=bot_trans.spacing_mm,
            layer=layers["rebar_main"],
        )
        draw_linear_dimension(msp, (0, 0), (width, 0), -250, 0, layers["dimensions"])
        draw_linear_dimension(msp, (0, 0), (0, length), -250, 90, layers["dimensions"])
        add_label(msp, f"PLAN - FOOTING {ir.member_id}", (0, length + 80), layers["annotations"])

        # 2. Cross-Section View positioned to the right of Plan View
        sec_x = width + 700
        sec_y = 0.0
        draw_rectangle(msp, sec_x, sec_y, width, thickness, layers["concrete"])
        draw_concrete_hatch(msp, sec_x, sec_y, width, thickness, layers["hatch"])
        draw_footing_rebar_section(
            msp,
            x0=sec_x,
            y0=sec_y,
            width=width,
            thickness=thickness,
            cover=cover,
            dia_mm=bot_long.diameter_mm,
            spacing_mm=bot_long.spacing_mm,
            layer=layers["rebar_main"],
        )
        draw_linear_dimension(
            msp, (sec_x, sec_y), (sec_x + width, sec_y), -250, 0, layers["dimensions"]
        )
        draw_linear_dimension(
            msp, (sec_x + width, sec_y), (sec_x + width, sec_y + thickness), 250, 90, layers["dimensions"]
        )
        add_label(
            msp,
            f"SECTION A-A: {bot_long.bar_mark} T{int(bot_long.diameter_mm)}@{int(bot_long.spacing_mm)} c/c",
            (sec_x, sec_y + thickness + 80),
            layers["annotations"],
        )

        # 3. Title & Engineering Metadata Block
        add_title_and_notes(
            msp, ir, origin_x=0, origin_y=-500, layers=layers
        )
        return calculate_footing_bbs(ir)

    def _render_beam_detail(
        self, msp, ir: CADDrawingIR, layers: dict[str, str]
    ) -> list[BBSLineItem]:
        width = ir.dimensions_mm.get("width", 300.0)
        depth = ir.dimensions_mm.get("thickness", 500.0)
        span = ir.dimensions_mm.get("length", 4000.0)
        cover = ir.clear_cover_mm
        bot = ir.reinforcement.get("bottom_longitudinal") or next(iter(ir.reinforcement.values()))

        # Longitudinal elevation
        draw_rectangle(msp, 0, 0, span, depth, layers["concrete"])
        msp.add_line(
            (cover, cover + bot.diameter_mm / 2),
            (span - cover, cover + bot.diameter_mm / 2),
            dxfattribs={"layer": layers["rebar_main"]},
        )
        draw_linear_dimension(msp, (0, 0), (span, 0), -200, 0, layers["dimensions"])

        # Cross section
        sec_x = span + 600
        draw_rectangle(msp, sec_x, 0, width, depth, layers["concrete"])
        draw_rectangle(
            msp,
            sec_x + cover,
            cover,
            max(40.0, width - 2 * cover),
            max(40.0, depth - 2 * cover),
            layers["rebar_top"],
        )
        add_title_and_notes(msp, ir, origin_x=0, origin_y=-450, layers=layers)
        return []

    def _render_column_detail(
        self, msp, ir: CADDrawingIR, layers: dict[str, str]
    ) -> list[BBSLineItem]:
        width = ir.dimensions_mm.get("width", 400.0)
        length = ir.dimensions_mm.get("length", 400.0)
        cover = ir.clear_cover_mm
        bar = ir.reinforcement.get("bottom_longitudinal") or next(iter(ir.reinforcement.values()))

        draw_rectangle(msp, 0, 0, width, length, layers["concrete"])
        draw_rectangle(
            msp,
            cover,
            cover,
            max(40.0, width - 2 * cover),
            max(40.0, length - 2 * cover),
            layers["rebar_top"],
        )
        # Corner bars
        r = max(6.0, bar.diameter_mm / 2.0)
        for cx, cy in [
            (cover + r, cover + r),
            (width - cover - r, cover + r),
            (width - cover - r, length - cover - r),
            (cover + r, length - cover - r),
        ]:
            msp.add_circle((cx, cy), radius=r, dxfattribs={"layer": layers["rebar_main"]})
        draw_linear_dimension(msp, (0, 0), (width, 0), -180, 0, layers["dimensions"])
        add_title_and_notes(msp, ir, origin_x=0, origin_y=-400, layers=layers)
        return []
