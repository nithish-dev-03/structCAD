from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel

from app.cad_generation.ir import CADDrawingIR


class AutoCADCommandEnvelope(BaseModel):
    """Serializable contract consumable by a future C# AutoCAD .NET plugin."""

    command_name: str
    drawing_ir: CADDrawingIR
    target_dxf_path: str | None = None
    metadata: dict[str, Any] = {}


class AutoCADPluginPort(ABC):
    """Future integration boundary for an external C# AutoCAD .NET add-in.

    The core application never depends on a local AutoCAD installation.
    """

    @abstractmethod
    def build_command_envelope(
        self, ir: CADDrawingIR, dxf_path: str | None = None
    ) -> AutoCADCommandEnvelope:
        ...


class DefaultAutoCADPluginStub(AutoCADPluginPort):
    """Produces deterministic command envelopes without coupling to AutoCAD COM/.NET."""

    def build_command_envelope(
        self, ir: CADDrawingIR, dxf_path: str | None = None
    ) -> AutoCADCommandEnvelope:
        return AutoCADCommandEnvelope(
            command_name="STRUCTCAD_GENERATE_DETAIL",
            drawing_ir=ir,
            target_dxf_path=dxf_path,
            metadata={"transport": "dxf_handoff_v1", "requires_autocad_runtime": False},
        )
