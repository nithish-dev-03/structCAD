import React from "react";
import { AlertTriangle, Eye, EyeOff, RotateCcw, ZoomIn, ZoomOut } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import type { DxfPreviewPayload } from "@/types/api";

interface DxfPreviewViewerProps {
  preview: DxfPreviewPayload;
  filename: string;
}

const INSUNITS_LABEL: Record<number, string> = {
  0: "unitless",
  1: "in",
  2: "ft",
  4: "mm",
  5: "cm",
  6: "m",
};

export function DxfPreviewViewer({ preview, filename }: DxfPreviewViewerProps) {
  const [zoom, setZoom] = React.useState(1);
  const [pan, setPan] = React.useState({ x: 0, y: 0 });
  const [dragging, setDragging] = React.useState(false);
  const dragOrigin = React.useRef<{ x: number; y: number; panX: number; panY: number } | null>(
    null
  );
  const [hiddenLayers, setHiddenLayers] = React.useState<Set<string>>(() => new Set());

  React.useEffect(() => {
    setZoom(1);
    setPan({ x: 0, y: 0 });
    setHiddenLayers(new Set());
  }, [filename]);

  const { bounds } = preview;
  const spanX = Math.max(bounds.max_x - bounds.min_x, 100);
  const spanY = Math.max(bounds.max_y - bounds.min_y, 100);
  const pad = Math.max(spanX, spanY) * 0.08;

  // Flip Y axis (CAD +Y is up, SVG +Y is down)
  const vbWidth = spanX + pad * 2;
  const vbHeight = spanY + pad * 2;
  const baseMinX = bounds.min_x - pad;
  const baseMinY = -(bounds.max_y + pad);

  const viewW = vbWidth / zoom;
  const viewH = vbHeight / zoom;
  const viewX = baseMinX + (vbWidth - viewW) / 2 - pan.x;
  const viewY = baseMinY + (vbHeight - viewH) / 2 - pan.y;

  const strokeWidth = Math.max(Math.max(spanX, spanY) / 450 / zoom, 0.8);

  const toggleLayer = (name: string) => {
    setHiddenLayers((prev) => {
      const next = new Set(prev);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  };

  return (
    <div className="space-y-3 rounded-md border bg-slate-950 p-3 text-slate-100">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-mono font-semibold text-white">{filename}</span>
          <Badge variant="outline" className="border-slate-700 text-slate-300">
            {preview.dxf_version}
          </Badge>
          <Badge variant="outline" className="border-slate-700 text-slate-300">
            Units: {INSUNITS_LABEL[preview.insunits] ?? preview.insunits}
          </Badge>
          <Badge variant="outline" className="border-slate-700 text-slate-300">
            {preview.primitives.length} renderable primitives
          </Badge>
        </div>
        <div className="flex items-center gap-1">
          <Button
            type="button"
            size="icon"
            variant="ghost"
            className="h-7 w-7 text-slate-200 hover:bg-slate-800 hover:text-white"
            title="Zoom in"
            onClick={() => setZoom((z) => Math.min(8, Number((z * 1.25).toFixed(2))))}
          >
            <ZoomIn className="h-3.5 w-3.5" />
          </Button>
          <Button
            type="button"
            size="icon"
            variant="ghost"
            className="h-7 w-7 text-slate-200 hover:bg-slate-800 hover:text-white"
            title="Zoom out"
            onClick={() => setZoom((z) => Math.max(0.4, Number((z / 1.25).toFixed(2))))}
          >
            <ZoomOut className="h-3.5 w-3.5" />
          </Button>
          <Button
            type="button"
            size="sm"
            variant="ghost"
            className="h-7 px-2 text-xs text-slate-200 hover:bg-slate-800 hover:text-white"
            onClick={() => {
              setZoom(1);
              setPan({ x: 0, y: 0 });
            }}
          >
            <RotateCcw className="mr-1 h-3 w-3" />
            Reset
          </Button>
        </div>
      </div>

      {preview.unsupported_entities.length > 0 && (
        <div className="flex items-center gap-2 rounded border border-amber-700/70 bg-amber-950/60 px-2.5 py-1.5 text-[11px] text-amber-200">
          <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-400" />
          <span>
            Unsupported DXF entities omitted from browser preview:{" "}
            <strong>{preview.unsupported_entities.join(", ")}</strong>. Download the DXF for full CAD inspection.
          </span>
        </div>
      )}

      <div
        className="relative h-80 w-full cursor-grab overflow-hidden rounded border border-slate-800 bg-slate-900 active:cursor-grabbing"
        onWheel={(e) => {
          e.preventDefault();
          const factor = e.deltaY < 0 ? 1.15 : 1 / 1.15;
          setZoom((z) => Math.min(8, Math.max(0.4, Number((z * factor).toFixed(2)))));
        }}
        onMouseDown={(e) => {
          setDragging(true);
          dragOrigin.current = { x: e.clientX, y: e.clientY, panX: pan.x, panY: pan.y };
        }}
        onMouseMove={(e) => {
          if (!dragging || !dragOrigin.current) return;
          const dx = ((e.clientX - dragOrigin.current.x) / 600) * viewW;
          const dy = ((e.clientY - dragOrigin.current.y) / 320) * viewH;
          setPan({ x: dragOrigin.current.panX + dx, y: dragOrigin.current.panY + dy });
        }}
        onMouseUp={() => {
          setDragging(false);
          dragOrigin.current = null;
        }}
        onMouseLeave={() => {
          setDragging(false);
          dragOrigin.current = null;
        }}
      >
        <svg
          className="h-full w-full select-none"
          viewBox={`${viewX} ${viewY} ${viewW} ${viewH}`}
          preserveAspectRatio="xMidYMid meet"
        >
          {preview.primitives.map((prim, idx) => {
            if (hiddenLayers.has(prim.layer)) return null;
            if (prim.type === "line") {
              return (
                <line
                  key={idx}
                  x1={prim.x1}
                  y1={-prim.y1}
                  x2={prim.x2}
                  y2={-prim.y2}
                  stroke={prim.color}
                  strokeWidth={strokeWidth}
                />
              );
            }
            if (prim.type === "polyline") {
              const pts = prim.points.map(([px, py]) => `${px},${-py}`).join(" ");
              return prim.closed ? (
                <polygon
                  key={idx}
                  points={pts}
                  fill="none"
                  stroke={prim.color}
                  strokeWidth={strokeWidth}
                />
              ) : (
                <polyline
                  key={idx}
                  points={pts}
                  fill="none"
                  stroke={prim.color}
                  strokeWidth={strokeWidth}
                />
              );
            }
            if (prim.type === "circle") {
              return (
                <circle
                  key={idx}
                  cx={prim.cx}
                  cy={-prim.cy}
                  r={prim.r}
                  fill="none"
                  stroke={prim.color}
                  strokeWidth={strokeWidth}
                />
              );
            }
            return (
              <text
                key={idx}
                x={prim.x}
                y={-prim.y}
                fill={prim.color}
                fontSize={Math.max(prim.height, 14)}
                fontFamily="monospace"
              >
                {prim.text}
              </text>
            );
          })}
        </svg>
      </div>

      <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
        <span className="mr-1 text-slate-400">Layers:</span>
        {preview.layers.map((layer) => {
          const hidden = hiddenLayers.has(layer.name);
          return (
            <button
              key={layer.name}
              type="button"
              onClick={() => toggleLayer(layer.name)}
              className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 font-mono transition-opacity ${
                hidden
                  ? "border-slate-800 bg-slate-900 text-slate-500 opacity-60"
                  : "border-slate-700 bg-slate-800 text-slate-200"
              }`}
            >
              <span
                className="h-2 w-2 rounded-full"
                style={{ backgroundColor: layer.color }}
              />
              {layer.name}
              {hidden ? <EyeOff className="h-3 w-3" /> : <Eye className="h-3 w-3" />}
            </button>
          );
        })}
      </div>
    </div>
  );
}
