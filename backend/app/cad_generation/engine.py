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
from app.cad_generation.ir import (
    BeamDetailIR,
    CADDrawingIR,
    ColumnDetailIR,
    FootingDetailIR,
)
from app.cad_generation.layers import setup_layers
from app.cad_generation.reinforcement import (
    BBSLineItem,
    calculate_beam_bbs,
    calculate_column_bbs,
    calculate_footing_bbs,
    compute_column_perimeter_bar_positions,
    draw_beam_stirrup_zones,
    draw_footing_rebar_plan,
    draw_footing_rebar_section,
)
from app.cad_generation.validator import validate_dxf_file


class CadGenerationEngine:
    """Modular DXF CAD generator consuming validated member-specific IR payloads."""

    def generate(
        self, ir: CADDrawingIR, output_path: Path
    ) -> tuple[dict[str, Any], list[BBSLineItem]]:
        doc = ezdxf.new("R2010", setup=True)
        # All modelspace CAD entities are generated strictly in millimeter coordinates ($INSUNITS = 4)
        # so geometry, bar spacing, and BBS cut lengths remain 1:1 consistent regardless of display unit.
        doc.header["$INSUNITS"] = 4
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
        report["cad_modelspace_units"] = "mm"
        report["requested_display_units"] = ir.units
        return report, bbs_items

    def _render_footing_detail(
        self, msp, ir: CADDrawingIR, layers: dict[str, str]
    ) -> list[BBSLineItem]:
        footing = ir.member_ir if isinstance(ir.member_ir, FootingDetailIR) else None
        if footing is None:
            if "width" not in ir.dimensions_mm or "length" not in ir.dimensions_mm or "thickness" not in ir.dimensions_mm:
                raise ValueError("Footing CAD generation requires validated width, length, and thickness.")
            bot_long = ir.reinforcement.get("bottom_longitudinal")
            if bot_long is None:
                raise ValueError("Footing CAD generation requires bottom_longitudinal reinforcement.")
            width = ir.dimensions_mm["width"]
            length = ir.dimensions_mm["length"]
            thickness = ir.dimensions_mm["thickness"]
            cover = ir.clear_cover_mm
            side_cover = cover
            bot_trans = ir.reinforcement.get("bottom_transverse", bot_long)
            top_long = None
            top_trans = None
            top_specified = False
        else:
            width = footing.width_mm
            length = footing.length_mm
            thickness = footing.thickness_mm
            cover = footing.clear_cover_mm
            side_cover = footing.side_cover_mm or cover
            bot_long = footing.bottom_longitudinal
            bot_trans = footing.bottom_transverse or bot_long
            top_long = footing.top_longitudinal
            top_trans = footing.top_transverse
            top_specified = footing.top_reinforcement_specified

        if bot_long.spacing_mm is None or bot_trans.spacing_mm is None:
            raise ValueError("Footing plan mesh requires explicit bar spacing.")

        bbs_items = calculate_footing_bbs(ir)
        bbs_by_mark = {b.bar_mark: b for b in bbs_items}

        # 1. Plan View at (0, 0)
        draw_rectangle(msp, 0, 0, width, length, layers["concrete"])
        draw_center_lines(
            msp, width / 2.0, length / 2.0, width / 2.0, length / 2.0, layers["centerlines"]
        )
        draw_footing_rebar_plan(
            msp,
            x0=0,
            y0=0,
            width=width,
            length=length,
            cover=side_cover,
            spacing_x=bot_long.spacing_mm,
            spacing_y=bot_trans.spacing_mm,
            layer=layers["rebar_main"],
        )
        draw_linear_dimension(msp, (0, 0), (width, 0), -250, 0, layers["dimensions"])
        draw_linear_dimension(msp, (0, 0), (0, length), -250, 90, layers["dimensions"])
        add_label(msp, f"PLAN - FOOTING {ir.member_id}", (0, length + 80), layers["annotations"])

        b1_bbs = bbs_by_mark.get(bot_long.bar_mark)
        b2_bbs = bbs_by_mark.get(bot_trans.bar_mark)
        b1_qty_txt = f"{b1_bbs.quantity}-" if b1_bbs else ""
        b2_qty_txt = f"{b2_bbs.quantity}-" if b2_bbs else ""
        add_label(
            msp,
            f"BOT X: {b1_qty_txt}T{int(bot_long.diameter_mm)}-{bot_long.bar_mark}@{int(bot_long.spacing_mm)}",
            (0, length + 35),
            layers["annotations"],
            height=24.0,
        )
        add_label(
            msp,
            f"BOT Y: {b2_qty_txt}T{int(bot_trans.diameter_mm)}-{bot_trans.bar_mark}@{int(bot_trans.spacing_mm)}",
            (0, -140),
            layers["annotations"],
            height=24.0,
        )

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
            top_layer=layers["rebar_top"] if top_specified and top_long else None,
            top_dia_mm=top_long.diameter_mm if top_specified and top_long else None,
            top_spacing_mm=(top_long.spacing_mm if top_long else None)
            or (top_trans.spacing_mm if top_trans else None),
        )
        draw_linear_dimension(
            msp, (sec_x, sec_y), (sec_x + width, sec_y), -250, 0, layers["dimensions"]
        )
        draw_linear_dimension(
            msp,
            (sec_x + width, sec_y),
            (sec_x + width, sec_y + thickness),
            250,
            90,
            layers["dimensions"],
        )
        sec_note = (
            f"SECTION A-A: BOT T{int(bot_long.diameter_mm)}@{int(bot_long.spacing_mm)} c/c"
            + (
                f" | TOP T{int(top_long.diameter_mm)}@{int(top_long.spacing_mm)} c/c"
                if top_specified and top_long and top_long.spacing_mm
                else " | TOP STEEL: NOT SPECIFIED"
            )
        )
        add_label(
            msp,
            sec_note,
            (sec_x, sec_y + thickness + 80),
            layers["annotations"],
        )

        # 3. Title & Engineering Metadata Block
        add_title_and_notes(msp, ir, origin_x=0, origin_y=-500, layers=layers)
        return bbs_items

    def _render_beam_detail(
        self, msp, ir: CADDrawingIR, layers: dict[str, str]
    ) -> list[BBSLineItem]:
        if not isinstance(ir.member_ir, BeamDetailIR):
            raise ValueError("Beam CAD generation requires a validated BeamDetailIR payload.")
        beam = ir.member_ir
        width = beam.width_mm
        depth = beam.depth_mm
        span = beam.span_mm
        cover = beam.clear_cover_mm
        bot = beam.bottom_longitudinal
        top = beam.top_longitudinal

        if bot.quantity is None or bot.quantity < 2:
            raise ValueError(
                f"Beam '{beam.member_id}' requires explicit bottom longitudinal bar quantity >= 2."
            )
        if top.quantity is None or top.quantity < 2:
            raise ValueError(
                f"Beam '{beam.member_id}' requires explicit top longitudinal bar quantity >= 2."
            )
        if not beam.stirrup_zones:
            raise ValueError(f"Beam '{beam.member_id}' requires at least one stirrup spacing zone.")

        max_st_dia = max(z.diameter_mm for z in beam.stirrup_zones)
        core_w = width - 2.0 * cover - 2.0 * max_st_dia
        core_d = depth - 2.0 * cover - 2.0 * max_st_dia
        if core_w <= 0 or core_d <= 0:
            raise ValueError(
                f"Beam '{beam.member_id}' clear cover and stirrup diameter exceed section dimensions."
            )

        # Validate & compute BBS prerequisites before emitting DXF geometry
        bbs_items = calculate_beam_bbs(beam)

        # 1. Longitudinal Elevation at (0, 0)
        draw_rectangle(msp, 0, 0, span, depth, layers["concrete"])
        bot_y = cover + max_st_dia + bot.diameter_mm / 2.0
        top_y = depth - cover - max_st_dia - top.diameter_mm / 2.0
        msp.add_line(
            (cover, bot_y),
            (span - cover, bot_y),
            dxfattribs={"layer": layers["rebar_main"]},
        )
        msp.add_line(
            (cover, top_y),
            (span - cover, top_y),
            dxfattribs={"layer": layers["rebar_top"]},
        )
        if beam.side_face_reinforcement:
            mid_y = depth / 2.0
            msp.add_line(
                (cover, mid_y),
                (span - cover, mid_y),
                dxfattribs={"layer": layers["rebar_top"]},
            )

        draw_beam_stirrup_zones(
            msp,
            x0=0,
            y0=0,
            span=span,
            depth=depth,
            cover=cover,
            zones=beam.stirrup_zones,
            layer=layers["rebar_top"],
        )
        draw_linear_dimension(msp, (0, 0), (span, 0), -220, 0, layers["dimensions"])
        draw_linear_dimension(msp, (0, 0), (0, depth), -220, 90, layers["dimensions"])

        zone_summary = " | ".join(
            f"{z.zone_name}: T{int(z.diameter_mm)}@{int(z.spacing_mm)}" for z in beam.stirrup_zones
        )
        anchorage_note = (
            f" | ANCH: {int(beam.anchorage_length_mm)} mm"
            if beam.anchorage_length_mm is not None
            else ""
        )
        add_label(
            msp,
            f"ELEVATION - BEAM {beam.member_id} | BOT: {bot.quantity}-T{int(bot.diameter_mm)} ({bot.bar_mark}) | TOP: {top.quantity}-T{int(top.diameter_mm)} ({top.bar_mark}){anchorage_note}",
            (0, depth + 80),
            layers["annotations"],
        )
        add_label(
            msp,
            f"STIRRUPS: {zone_summary}",
            (0, depth + 35),
            layers["annotations"],
            height=22.0,
        )

        # 2. Cross-Section View positioned to the right
        sec_x = span + 600
        draw_rectangle(msp, sec_x, 0, width, depth, layers["concrete"])
        draw_concrete_hatch(msp, sec_x, 0, width, depth, layers["hatch"])
        draw_rectangle(
            msp,
            sec_x + cover,
            cover,
            width - 2 * cover,
            depth - 2 * cover,
            layers["rebar_top"],
        )
        # Render exact bottom and top bar counts without any silent fallback
        for row_y, qty, dia, layer_key in [
            (bot_y, bot.quantity, bot.diameter_mm, "rebar_main"),
            (top_y, top.quantity, top.diameter_mm, "rebar_top"),
        ]:
            r = max(5.0, dia / 2.0)
            x_start = sec_x + cover + max_st_dia + r
            x_end = sec_x + width - cover - max_st_dia - r
            if x_end < x_start:
                raise ValueError(
                    f"Beam '{beam.member_id}' bars (dia={dia} mm) do not fit inside cover/stirrup core."
                )
            for i in range(qty):
                bx = x_start if qty == 1 else x_start + (i / (qty - 1)) * (x_end - x_start)
                msp.add_circle((bx, row_y), radius=r, dxfattribs={"layer": layers[layer_key]})

        draw_linear_dimension(
            msp, (sec_x, 0), (sec_x + width, 0), -220, 0, layers["dimensions"]
        )
        draw_linear_dimension(
            msp, (sec_x + width, 0), (sec_x + width, depth), 220, 90, layers["dimensions"]
        )
        add_label(
            msp,
            f"SECTION {int(width)}x{int(depth)} mm",
            (sec_x, depth + 80),
            layers["annotations"],
        )

        add_title_and_notes(msp, ir, origin_x=0, origin_y=-480, layers=layers)
        return bbs_items

    def _render_column_detail(
        self, msp, ir: CADDrawingIR, layers: dict[str, str]
    ) -> list[BBSLineItem]:
        if not isinstance(ir.member_ir, ColumnDetailIR):
            raise ValueError("Column CAD generation requires a validated ColumnDetailIR payload.")
        col = ir.member_ir
        width = col.width_mm
        depth = col.depth_mm
        cover = col.clear_cover_mm
        bar = col.longitudinal_bars
        qty = bar.quantity
        if qty is None or qty < 4:
            raise ValueError(
                f"Column '{col.member_id}' requires explicit longitudinal bar quantity >= 4."
            )

        # 1. Column Cross-Section at (0, 0)
        draw_rectangle(msp, 0, 0, width, depth, layers["concrete"])
        draw_concrete_hatch(msp, 0, 0, width, depth, layers["hatch"])
        draw_center_lines(msp, width / 2.0, depth / 2.0, width / 2.0, depth / 2.0, layers["centerlines"])
        draw_rectangle(
            msp,
            cover,
            cover,
            width - 2 * cover,
            depth - 2 * cover,
            layers["rebar_top"],
        )

        r = max(6.0, bar.diameter_mm / 2.0)
        bar_positions = compute_column_perimeter_bar_positions(
            x0=0,
            y0=0,
            width=width,
            depth=depth,
            cover=cover,
            bar_radius=r,
            quantity=qty,
        )
        for cx, cy in bar_positions:
            msp.add_circle((cx, cy), radius=r, dxfattribs={"layer": layers["rebar_main"]})

        draw_linear_dimension(msp, (0, 0), (width, 0), -180, 0, layers["dimensions"])
        draw_linear_dimension(msp, (0, 0), (0, depth), -180, 90, layers["dimensions"])
        add_label(
            msp,
            f"COLUMN {col.member_id} SECTION ({int(width)}x{int(depth)} mm): {qty}-T{int(bar.diameter_mm)} ({bar.bar_mark})",
            (0, depth + 80),
            layers["annotations"],
        )
        tie_note = f"TIES: T{int(col.tie_diameter_mm)}@{int(col.tie_spacing_mm)} c/c ({col.tie_configuration})"
        if col.confinement_zone_spacing_mm:
            tie_note += f" | CONFINEMENT @{int(col.confinement_zone_spacing_mm)}"
        add_label(msp, tie_note, (0, depth + 35), layers["annotations"], height=22.0)

        # 2. Optional Elevation if column height is provided in verified inputs
        if col.height_mm is not None:
            elev_x = width + 600
            draw_rectangle(msp, elev_x, 0, width, col.height_mm, layers["concrete"])
            msp.add_line(
                (elev_x + cover + r, 0),
                (elev_x + cover + r, col.height_mm),
                dxfattribs={"layer": layers["rebar_main"]},
            )
            msp.add_line(
                (elev_x + width - cover - r, 0),
                (elev_x + width - cover - r, col.height_mm),
                dxfattribs={"layer": layers["rebar_main"]},
            )
            y_tie = cover
            while y_tie <= col.height_mm - cover + 1e-6:
                msp.add_line(
                    (elev_x + cover, y_tie),
                    (elev_x + width - cover, y_tie),
                    dxfattribs={"layer": layers["rebar_top"]},
                )
                y_tie += col.tie_spacing_mm
            draw_linear_dimension(
                msp, (elev_x + width, 0), (elev_x + width, col.height_mm), 200, 90, layers["dimensions"]
            )
            add_label(msp, f"ELEVATION H={int(col.height_mm)} mm", (elev_x, col.height_mm + 60), layers["annotations"])

        add_title_and_notes(msp, ir, origin_x=0, origin_y=-420, layers=layers)
        if col.height_mm is not None or bar.cut_length_mm is not None:
            return calculate_column_bbs(col)
        return []
