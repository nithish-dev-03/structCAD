from ezdxf.layouts import Modelspace


def draw_rectangle(
    msp: Modelspace, x: float, y: float, width: float, height: float, layer: str
) -> None:
    points = [
        (x, y),
        (x + width, y),
        (x + width, y + height),
        (x, y + height),
    ]
    msp.add_lwpolyline(points, close=True, dxfattribs={"layer": layer})


def draw_concrete_hatch(
    msp: Modelspace, x: float, y: float, width: float, height: float, layer: str
) -> None:
    hatch = msp.add_hatch(dxfattribs={"layer": layer})
    hatch.set_pattern_fill("AR-CONC", scale=max(width, height) / 200.0)
    hatch.paths.add_polyline_path(
        [(x, y), (x + width, y), (x + width, y + height), (x, y + height)],
        is_closed=True,
    )


def draw_center_lines(
    msp: Modelspace, cx: float, cy: float, half_w: float, half_h: float, layer: str
) -> None:
    msp.add_line(
        (cx - half_w - 150, cy),
        (cx + half_w + 150, cy),
        dxfattribs={"layer": layer},
    )
    msp.add_line(
        (cx, cy - half_h - 150),
        (cx, cy + half_h + 150),
        dxfattribs={"layer": layer},
    )


def draw_linear_dimension(
    msp: Modelspace,
    p1: tuple[float, float],
    p2: tuple[float, float],
    offset: float,
    angle: float,
    layer: str,
) -> None:
    base = (p1[0], p1[1] + offset) if angle == 0 else (p1[0] + offset, p1[1])
    dim = msp.add_linear_dim(
        base=base,
        p1=p1,
        p2=p2,
        angle=angle,
        dimstyle="EZDXF",
        dxfattribs={"layer": layer},
    )
    dim.render()
