from pathlib import Path
from typing import Any

import ezdxf


def validate_dxf_file(file_path: Path, expected_layers: list[str]) -> dict[str, Any]:
    """Read back generated DXF and audit structure, layers, and entities."""
    if not file_path.exists():
        return {"valid": False, "errors": ["DXF file does not exist."]}

    try:
        doc = ezdxf.readfile(str(file_path))
        auditor = doc.audit()
        msp = doc.modelspace()
        entity_count = len(msp)
        present_layers = {layer.dxf.name for layer in doc.layers}
        missing_layers = [
            layer_name for layer_name in expected_layers if layer_name not in present_layers
        ]

        errors = [str(err) for err in auditor.errors]
        if entity_count == 0:
            errors.append("Modelspace contains zero CAD entities.")
        if missing_layers:
            errors.append(f"Missing expected layers: {missing_layers}")

        return {
            "valid": len(errors) == 0,
            "dxf_version": doc.dxfversion,
            "entity_count": entity_count,
            "layer_count": len(present_layers),
            "audit_fixes": len(auditor.fixes),
            "errors": errors,
        }
    except Exception as exc:
        return {"valid": False, "errors": [f"DXF validation exception: {exc}"]}


# Standard AutoCAD ACI index -> legible preview hex colors
ACI_COLOR_MAP = {
    1: "#ef4444",
    2: "#eab308",
    3: "#22c55e",
    4: "#06b6d4",
    5: "#3b82f6",
    6: "#d946ef",
    7: "#e2e8f0",
    8: "#94a3b8",
}


def extract_dxf_preview_payload(file_path: Path) -> dict[str, Any]:
    """Extract renderable 2D vector primitives, layers, and unsupported entity notices for browser preview."""
    doc = ezdxf.readfile(str(file_path))
    msp = doc.modelspace()

    layers: list[dict[str, Any]] = []
    layer_colors: dict[str, str] = {}
    for layer in doc.layers:
        col = ACI_COLOR_MAP.get(int(layer.color), "#cbd5e1")
        layer_colors[layer.dxf.name] = col
        layers.append({"name": layer.dxf.name, "color": col})

    primitives: list[dict[str, Any]] = []
    unsupported: set[str] = set()
    xs: list[float] = []
    ys: list[float] = []

    def _track(x: float, y: float) -> None:
        xs.append(float(x))
        ys.append(float(y))

    def _ingest_entity(entity, fallback_layer: str | None = None) -> None:
        etype = entity.dxftype()
        layer = getattr(entity.dxf, "layer", fallback_layer or "0")
        color = layer_colors.get(layer, "#cbd5e1")

        if etype == "LINE":
            s, e = entity.dxf.start, entity.dxf.end
            _track(s.x, s.y)
            _track(e.x, e.y)
            primitives.append(
                {
                    "type": "line",
                    "layer": layer,
                    "color": color,
                    "x1": round(float(s.x), 2),
                    "y1": round(float(s.y), 2),
                    "x2": round(float(e.x), 2),
                    "y2": round(float(e.y), 2),
                }
            )
        elif etype == "LWPOLYLINE":
            pts = [[round(float(x), 2), round(float(y), 2)] for x, y in entity.get_points("xy")]
            for px, py in pts:
                _track(px, py)
            if pts:
                primitives.append(
                    {
                        "type": "polyline",
                        "layer": layer,
                        "color": color,
                        "points": pts,
                        "closed": bool(entity.closed),
                    }
                )
        elif etype == "CIRCLE":
            c = entity.dxf.center
            r = float(entity.dxf.radius)
            _track(c.x - r, c.y - r)
            _track(c.x + r, c.y + r)
            primitives.append(
                {
                    "type": "circle",
                    "layer": layer,
                    "color": color,
                    "cx": round(float(c.x), 2),
                    "cy": round(float(c.y), 2),
                    "r": round(r, 2),
                }
            )
        elif etype == "ARC":
            c = entity.dxf.center
            r = float(entity.dxf.radius)
            _track(c.x - r, c.y - r)
            _track(c.x + r, c.y + r)
            pts = [
                [round(float(v.x), 2), round(float(v.y), 2)]
                for v in entity.flattening(max(r / 12.0, 2.0))
            ]
            if pts:
                primitives.append(
                    {
                        "type": "polyline",
                        "layer": layer,
                        "color": color,
                        "points": pts,
                        "closed": False,
                    }
                )
        elif etype in {"TEXT", "MTEXT"}:
            txt = (
                entity.dxf.text if etype == "TEXT" else entity.plain_text()
            ) or ""
            pos = entity.get_placement()[1] if etype == "TEXT" else entity.dxf.insert
            h = float(getattr(entity.dxf, "height", 24.0) or getattr(entity.dxf, "char_height", 24.0) or 24.0)
            if pos is not None and txt.strip():
                _track(pos.x, pos.y)
                primitives.append(
                    {
                        "type": "text",
                        "layer": layer,
                        "color": color,
                        "x": round(float(pos.x), 2),
                        "y": round(float(pos.y), 2),
                        "height": round(h, 2),
                        "text": txt.strip(),
                    }
                )
        elif etype in {"DIMENSION", "INSERT"}:
            for sub in entity.virtual_entities():
                _ingest_entity(sub, fallback_layer=layer)
        elif etype == "HATCH":
            # Render hatch boundary loops cleanly
            for path in entity.paths:
                if hasattr(path, "vertices"):
                    pts = [[round(float(v[0]), 2), round(float(v[1]), 2)] for v in path.vertices]
                    for px, py in pts:
                        _track(px, py)
                    if pts:
                        primitives.append(
                            {
                                "type": "polyline",
                                "layer": layer,
                                "color": color,
                                "points": pts,
                                "closed": True,
                            }
                        )
        elif etype == "SOLID":
            pts = []
            for attr in ("vtx0", "vtx1", "vtx2", "vtx3"):
                v = getattr(entity.dxf, attr, None)
                if v is not None:
                    pts.append([round(float(v.x), 2), round(float(v.y), 2)])
                    _track(v.x, v.y)
            if pts:
                primitives.append(
                    {
                        "type": "polyline",
                        "layer": layer,
                        "color": color,
                        "points": pts,
                        "closed": True,
                    }
                )
        else:
            unsupported.add(etype)

    for ent in msp:
        _ingest_entity(ent)

    bounds = (
        {
            "min_x": round(min(xs), 2),
            "min_y": round(min(ys), 2),
            "max_x": round(max(xs), 2),
            "max_y": round(max(ys), 2),
        }
        if xs and ys
        else {"min_x": 0.0, "min_y": 0.0, "max_x": 1000.0, "max_y": 1000.0}
    )

    return {
        "dxf_version": doc.dxfversion,
        "insunits": int(doc.header.get("$INSUNITS", 0) or 0),
        "layers": layers,
        "bounds": bounds,
        "primitives": primitives,
        "unsupported_entities": sorted(unsupported),
    }
