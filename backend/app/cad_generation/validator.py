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
