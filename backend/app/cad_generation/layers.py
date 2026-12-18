from dataclasses import dataclass

from ezdxf.document import Drawing


@dataclass(frozen=True)
class LayerSpec:
    name: str
    color: int
    linetype: str = "CONTINUOUS"


LAYER_STANDARDS: dict[str, dict[str, LayerSpec]] = {
    "AIA_STRUCTURAL": {
        "concrete": LayerSpec("S-CONC-OUTLINE", 7),
        "rebar_main": LayerSpec("S-REBR-BOTT", 1),
        "rebar_top": LayerSpec("S-REBR-TOP", 3),
        "hatch": LayerSpec("S-CONC-HATCH", 8),
        "dimensions": LayerSpec("S-DIMS", 2),
        "annotations": LayerSpec("S-ANNO-TEXT", 4),
        "title_block": LayerSpec("S-TTLB", 7),
        "centerlines": LayerSpec("S-GRID-CNTR", 6, "CENTER"),
    },
    "ISO_13567": {
        "concrete": LayerSpec("S--20----E", 7),
        "rebar_main": LayerSpec("S--28----E", 1),
        "rebar_top": LayerSpec("S--28--T-E", 3),
        "hatch": LayerSpec("S--20--H-E", 8),
        "dimensions": LayerSpec("S--90--D-E", 2),
        "annotations": LayerSpec("S--90--T-E", 4),
        "title_block": LayerSpec("S--95----E", 7),
        "centerlines": LayerSpec("S--10--C-E", 6, "CENTER"),
    },
    "BS_1192": {
        "concrete": LayerSpec("S-StrCon-G-Outline", 7),
        "rebar_main": LayerSpec("S-Rebar-G-Bottom", 1),
        "rebar_top": LayerSpec("S-Rebar-G-Top", 3),
        "hatch": LayerSpec("S-StrCon-G-Hatch", 8),
        "dimensions": LayerSpec("S-Anno-G-Dim", 2),
        "annotations": LayerSpec("S-Anno-G-Text", 4),
        "title_block": LayerSpec("S-Anno-G-Title", 7),
        "centerlines": LayerSpec("S-Grid-G-Center", 6, "CENTER"),
    },
}


def setup_layers(doc: Drawing, standard: str) -> dict[str, str]:
    """Register standard CAD layers and return semantic role -> DXF layer name map."""
    if "CENTER" not in doc.linetypes:
        doc.linetypes.add("CENTER", pattern=[1.0, 0.5, -0.1, 0.1, -0.1])

    palette = LAYER_STANDARDS.get(standard, LAYER_STANDARDS["AIA_STRUCTURAL"])
    mapping: dict[str, str] = {}
    for role, spec in palette.items():
        if spec.name not in doc.layers:
            doc.layers.add(
                name=spec.name,
                color=spec.color,
                linetype=spec.linetype if spec.linetype in doc.linetypes else "CONTINUOUS",
            )
        mapping[role] = spec.name
    return mapping
