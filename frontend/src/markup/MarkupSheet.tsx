// The Mark up screen (docs/mocks/phone-assistant/, A frame 3): a picture full screen with
// Circle, Crop and Draw, Undo, and Done, which hands back the marked-up picture as a new file.

import { type PointerEvent, type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useBackLayer } from "../backLayers";
import { PickOne } from "../components/PickOne";
import { CircleDashedIcon, CropIcon, PencilIcon, UndoIcon, XIcon } from "../components/icons";
import {
  EMPTY,
  type Markup,
  type Point,
  type Tool,
  addMark,
  changed,
  cropFrom,
  drawMarks,
  exportMarkup,
  fit,
  ringFrom,
  setCrop,
  strokeFor,
  undo,
} from "./markup";

const TOOLS: { tool: Tool; label: string; Icon: (p: { size?: number }) => ReactNode }[] = [
  { tool: "circle", label: "Circle", Icon: CircleDashedIcon },
  { tool: "crop", label: "Crop", Icon: CropIcon },
  { tool: "draw", label: "Draw", Icon: PencilIcon },
];

function steel(): string {
  const v = getComputedStyle(document.documentElement).getPropertyValue("--steel").trim();
  return v || "#7fa7c9";
}

export function MarkupSheet({
  file,
  onDone,
  onCancel,
}: {
  file: File;
  /** The marked-up picture, or the same file when nothing was marked. */
  onDone: (file: File) => void;
  onCancel: () => void;
}): ReactNode {
  // Back closes Mark up, never the screen under it (and with it the staged picture).
  useBackLayer(onCancel);
  const [image, setImage] = useState<HTMLImageElement | null>(null);
  const [failed, setFailed] = useState(false);
  const [tool, setTool] = useState<Tool>("circle");
  const [state, setState] = useState<Markup>(EMPTY);
  const [saving, setSaving] = useState(false);
  const stage = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [box, setBox] = useState({ w: 0, h: 0 });
  // The stroke or the crop corner being dragged right now, in the picture's pixels.
  const live = useRef<{ points: Point[] } | null>(null);
  const [, redraw] = useState(0);

  useEffect(() => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => setImage(img);
    img.onerror = () => setFailed(true);
    img.src = url;
    return () => URL.revokeObjectURL(url);
  }, [file]);

  useEffect(() => {
    const el = stage.current;
    if (!el) return;
    const measure = () => setBox({ w: el.clientWidth, h: el.clientHeight });
    measure();
    const watch = new ResizeObserver(measure);
    watch.observe(el);
    return () => watch.disconnect();
  }, []);

  const placed = image && box.w > 0 ? fit(image.width, image.height, box.w, box.h) : null;

  const paint = useCallback(() => {
    const el = canvas.current;
    if (!el || !image || !placed) return;
    const dpr = window.devicePixelRatio || 1;
    el.width = Math.round(placed.w * dpr);
    el.height = Math.round(placed.h * dpr);
    const ctx = el.getContext("2d");
    if (!ctx) return;
    const k = placed.scale * dpr;
    ctx.setTransform(k, 0, 0, k, 0, 0);
    ctx.drawImage(image, 0, 0);
    const color = steel();
    const long = Math.max(image.width, image.height);
    // On the preview the stroke keeps a finger's width, whatever the picture's size.
    const width = Math.max(strokeFor(long), 3 / placed.scale);
    drawMarks(ctx, state.marks, width, color);
    const drag = live.current;
    if (drag && tool !== "crop")
      drawMarks(ctx, [{ kind: "ink", points: drag.points }], width, color);
    const first = drag?.points[0];
    const last = drag?.points[drag.points.length - 1];
    const crop =
      tool === "crop" && first && last
        ? (cropFrom(first, last, image.width, image.height) ?? state.crop)
        : state.crop;
    if (crop) {
      ctx.save();
      ctx.fillStyle = "rgba(0,0,0,0.55)";
      ctx.beginPath();
      ctx.rect(0, 0, image.width, image.height);
      ctx.rect(crop.x, crop.y, crop.w, crop.h);
      ctx.fill("evenodd");
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 2 / placed.scale;
      ctx.strokeRect(crop.x, crop.y, crop.w, crop.h);
      ctx.restore();
    }
  }, [image, placed, state, tool]);

  useEffect(paint);

  const at = (e: PointerEvent<HTMLCanvasElement>): Point | null => {
    if (!placed) return null;
    const r = e.currentTarget.getBoundingClientRect();
    return { x: (e.clientX - r.left) / placed.scale, y: (e.clientY - r.top) / placed.scale };
  };

  const down = (e: PointerEvent<HTMLCanvasElement>) => {
    const p = at(e);
    if (!p) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    live.current = { points: [p] };
    redraw((n) => n + 1);
  };

  const move = (e: PointerEvent<HTMLCanvasElement>) => {
    const p = at(e);
    if (!p || !live.current) return;
    live.current.points.push(p);
    paint();
  };

  const up = () => {
    const drag = live.current;
    live.current = null;
    if (!drag || !image) return redraw((n) => n + 1);
    const long = Math.max(image.width, image.height);
    if (tool === "circle") {
      const ring = ringFrom(drag.points, long);
      if (ring) setState((s) => addMark(s, ring));
    } else if (tool === "draw") {
      if (drag.points.length > 1) setState((s) => addMark(s, { kind: "ink", points: drag.points }));
    } else {
      const first = drag.points[0];
      const last = drag.points[drag.points.length - 1];
      const crop = first && last ? cropFrom(first, last, image.width, image.height) : null;
      if (crop) setState((s) => setCrop(s, crop));
    }
    redraw((n) => n + 1);
  };

  const done = async () => {
    if (!image || saving) return;
    if (!changed(state)) return onDone(file);
    setSaving(true);
    try {
      onDone(await exportMarkup(image, state, file.name, steel()));
    } catch {
      // A picture the canvas can't read back is sent as it was rather than lost.
      onDone(file);
    }
  };

  return createPortal(
    <section className="markup" aria-label="Mark up">
      <div className="markup-top">
        <button type="button" className="markup-ibtn" onClick={onCancel} aria-label="Cancel">
          <XIcon size={22} />
        </button>
        <span className="markup-title">Mark up</span>
        <button
          type="button"
          className="markup-ibtn"
          onClick={() => setState(undo)}
          disabled={state.steps.length === 0}
          aria-label="Undo"
        >
          <UndoIcon size={22} />
        </button>
      </div>
      <div className="markup-stage" ref={stage}>
        {failed && <p className="markup-note">This picture can’t be marked up.</p>}
        {placed && (
          <canvas
            ref={canvas}
            className="markup-canvas"
            style={{ left: placed.x, top: placed.y, width: placed.w, height: placed.h }}
            onPointerDown={down}
            onPointerMove={move}
            onPointerUp={up}
            onPointerCancel={up}
          />
        )}
      </div>
      <div className="markup-foot">
        <PickOne
          label="Tool"
          className="markup-tools"
          options={TOOLS.map(({ tool: t, label, Icon }) => ({
            key: t,
            label: (
              <span className="markup-tool">
                <Icon size={16} />
                {label}
              </span>
            ),
          }))}
          value={tool}
          onPick={setTool}
        />
        <button type="button" className="markup-done" onClick={done} disabled={!image || saving}>
          Done
        </button>
      </div>
    </section>,
    document.body,
  );
}
