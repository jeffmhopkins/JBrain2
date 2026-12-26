// The Mark up screen, after a Pixel's screenshot editor (owner, 2026-12-25): Delete, Undo, Redo
// and Save across the top; the picture with rounded crop corners on it; one pill of Crop · Pen ·
// Highlighter · Eraser · Text at the bottom, and a colour and size card over it for the marking
// tools. Save hands back the marked-up picture as a new file.

import {
  type KeyboardEvent,
  type PointerEvent,
  type ReactNode,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import { useBackLayer } from "../backLayers";
import {
  CropIcon,
  EraserIcon,
  HighlighterIcon,
  PencilIcon,
  RedoIcon,
  TextIcon,
  TrashIcon,
  UndoIcon,
  XIcon,
} from "../components/icons";
import {
  COLORS,
  EMPTY,
  type Handle,
  type Mark,
  type Markup,
  type Point,
  type Rect,
  SIZES,
  TEXT_FONT,
  type Tool,
  addMark,
  changed,
  commit,
  cropOrNone,
  dragCrop,
  drawMarks,
  exportMarkup,
  fit,
  handleAt,
  hits,
  inkWidth,
  redo,
  replaceMark,
  setCrop,
  textSize,
  undo,
} from "./markup";

type Marker = "pen" | "highlighter" | "text";
type TextMark = Extract<Mark, { kind: "text" }>;

const TOOLS: { tool: Tool; label: string; Icon: (p: { size?: number }) => ReactNode }[] = [
  { tool: "crop", label: "Crop", Icon: CropIcon },
  { tool: "pen", label: "Pen", Icon: PencilIcon },
  { tool: "highlighter", label: "Highlighter", Icon: HighlighterIcon },
  { tool: "eraser", label: "Eraser", Icon: EraserIcon },
  { tool: "text", label: "Text", Icon: TextIcon },
];

const COLOR_NAMES: Record<string, string> = {
  "#ffffff": "White",
  "#202124": "Black",
  "#ea4335": "Red",
  "#fbbc04": "Yellow",
  "#34a853": "Green",
  "#4285f4": "Blue",
  "#a142f4": "Purple",
};

const SIZE_NAMES = ["Extra small", "Small", "Medium", "Large", "Extra large"];

// Room round the picture for the crop corners, which sit just outside it, and for a finger on them.
const PAD = 14;
// How far from a crop edge or a mark a fingertip still takes hold of it, in screen pixels.
const REACH = 24;

const isMarker = (t: Tool): t is Marker => t === "pen" || t === "highlighter" || t === "text";

let measurer: CanvasRenderingContext2D | null | undefined;
function measure(m: TextMark): number {
  if (measurer === undefined) measurer = document.createElement("canvas").getContext("2d");
  if (!measurer) return m.text.length * m.size * 0.55;
  measurer.font = TEXT_FONT(m.size);
  return measurer.measureText(m.text).width;
}

type Drag =
  | { kind: "crop"; handle: Handle; start: Point; from: Rect }
  | { kind: "ink"; points: Point[] }
  | { kind: "erase"; hit: Set<number> }
  | { kind: "text"; at: number | null; start: Point; moved: Point | null };

interface Editing {
  at: number | null;
  x: number;
  y: number;
  text: string;
  color: string;
  size: number;
}

export function MarkupSheet({
  file,
  onDone,
  onCancel,
  onDelete,
}: {
  file: File;
  /** The marked-up picture, or the same file when nothing was marked. */
  onDone: (file: File) => void;
  /** Leaves with the picture as it came. */
  onCancel: () => void;
  /** Takes the picture out of the message altogether; without it the corner is a plain ✕. */
  onDelete?: () => void;
}): ReactNode {
  // Back closes Mark up, never the screen under it (and with it the staged picture).
  useBackLayer(onCancel);
  const [image, setImage] = useState<HTMLImageElement | null>(null);
  const [failed, setFailed] = useState(false);
  // Crop first, as the Pixel opens: the corners are already on the picture.
  const [tool, setTool] = useState<Tool>("crop");
  const [colors, setColors] = useState<Record<Marker, string>>({
    pen: "#ea4335",
    highlighter: "#fbbc04",
    text: "#ffffff",
  });
  const [sizes, setSizes] = useState<Record<Marker, number>>({ pen: 1, highlighter: 2, text: 2 });
  const [panel, setPanel] = useState(false);
  const [state, setState] = useState<Markup>(EMPTY);
  const [editing, setEditing] = useState<Editing | null>(null);
  const [draftCrop, setDraftCrop] = useState<Rect | null>(null);
  const [saving, setSaving] = useState(false);
  const stage = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [box, setBox] = useState({ w: 0, h: 0 });
  const live = useRef<Drag | null>(null);
  const [, redraw] = useState(0);

  useEffect(() => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => setImage(img);
    img.onerror = () => setFailed(true);
    img.src = url;
    return () => {
      // A picture let go of mid-load (React's second mount in development) errors as its URL
      // is revoked; that must not mark the picture that replaces it as unreadable.
      img.onload = null;
      img.onerror = null;
      URL.revokeObjectURL(url);
    };
  }, [file]);

  useEffect(() => {
    const el = stage.current;
    if (!el) return;
    const measureBox = () => setBox({ w: el.clientWidth, h: el.clientHeight });
    measureBox();
    const watch = new ResizeObserver(measureBox);
    watch.observe(el);
    return () => watch.disconnect();
  }, []);

  const whole: Rect | null = image ? { x: 0, y: 0, w: image.width, h: image.height } : null;
  // Crop shows the whole picture to crop from; every other tool works on the crop alone.
  const area = tool === "crop" ? whole : (state.crop ?? whole);
  const placed =
    area && box.w > 2 * PAD && box.h > 2 * PAD
      ? fit(area.w, area.h, box.w - 2 * PAD, box.h - 2 * PAD)
      : null;
  const longSide = image ? Math.max(image.width, image.height) : 1;

  const paint = useCallback(() => {
    const el = canvas.current;
    if (!el || !image || !placed || !area || !whole) return;
    const dpr = window.devicePixelRatio || 1;
    const cw = placed.w + 2 * PAD;
    const ch = placed.h + 2 * PAD;
    el.width = Math.round(cw * dpr);
    el.height = Math.round(ch * dpr);
    const ctx = el.getContext("2d");
    if (!ctx) return;
    const s = placed.scale;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cw, ch);
    ctx.save();
    ctx.translate(PAD, PAD);
    ctx.scale(s, s);
    ctx.translate(-area.x, -area.y);
    ctx.beginPath();
    ctx.rect(area.x, area.y, area.w, area.h);
    ctx.clip();
    ctx.drawImage(image, 0, 0);
    const drag = live.current;
    const shown = state.marks.flatMap((m, i): Mark[] => {
      if (editing?.at === i) return [];
      if (drag?.kind === "erase" && drag.hit.has(i)) return [];
      if (drag?.kind === "text" && drag.at === i && drag.moved && m.kind === "text")
        return [{ ...m, x: m.x + drag.moved.x, y: m.y + drag.moved.y }];
      return [m];
    });
    if (drag?.kind === "ink" && isMarker(tool) && tool !== "text") {
      shown.push({
        kind: "ink",
        points: drag.points,
        color: colors[tool],
        width: inkWidth(sizes[tool], longSide, tool === "highlighter"),
        highlight: tool === "highlighter",
      });
    }
    drawMarks(ctx, shown);
    ctx.restore();

    if (tool !== "crop") return;
    const crop = draftCrop ?? state.crop ?? whole;
    const x = PAD + crop.x * s;
    const y = PAD + crop.y * s;
    const w = crop.w * s;
    const h = crop.h * s;
    ctx.save();
    ctx.fillStyle = "rgba(0,0,0,0.6)";
    ctx.beginPath();
    ctx.rect(PAD, PAD, placed.w, placed.h);
    ctx.rect(x, y, w, h);
    ctx.fill("evenodd");
    ctx.strokeStyle = "rgba(255,255,255,0.7)";
    ctx.lineWidth = 1;
    ctx.strokeRect(x, y, w, h);
    // The Pixel's rounded corners, a little outside the box so they never cover the picture.
    ctx.strokeStyle = "#ffffff";
    ctx.lineWidth = 4;
    ctx.lineCap = "round";
    const arm = Math.min(26, w / 3, h / 3);
    const o = 5;
    const r = 12;
    const corners: [number, number, number, number][] = [
      [x - o, y - o, 1, 1],
      [x + w + o, y - o, -1, 1],
      [x - o, y + h + o, 1, -1],
      [x + w + o, y + h + o, -1, -1],
    ];
    for (const [cx, cy, dx, dy] of corners) {
      ctx.beginPath();
      ctx.moveTo(cx, cy + dy * (arm + r));
      ctx.arcTo(cx, cy, cx + dx * (arm + r), cy, r);
      ctx.lineTo(cx + dx * (arm + r), cy);
      ctx.stroke();
    }
    ctx.restore();
  }, [image, placed, area, whole, state, tool, draftCrop, editing, colors, sizes, longSide]);

  useEffect(paint);

  const at = (e: PointerEvent<HTMLCanvasElement>): Point | null => {
    if (!placed || !area) return null;
    const r = e.currentTarget.getBoundingClientRect();
    return {
      x: area.x + (e.clientX - r.left - PAD) / placed.scale,
      y: area.y + (e.clientY - r.top - PAD) / placed.scale,
    };
  };

  const reach = placed ? REACH / placed.scale : 0;

  const textAt = (p: Point): number | null => {
    for (let i = state.marks.length - 1; i >= 0; i--) {
      const m = state.marks[i];
      if (m?.kind === "text" && hits(m, p, reach / 2, measure)) return i;
    }
    return null;
  };

  const eraseAt = (p: Point, hit: Set<number>) => {
    state.marks.forEach((m, i) => {
      if (!hit.has(i) && hits(m, p, reach / 2, measure)) hit.add(i);
    });
  };

  const commitText = () => {
    const e = editing;
    if (!e) return;
    setEditing(null);
    const text = e.text.trim();
    const mark: TextMark = { kind: "text", x: e.x, y: e.y, text, color: e.color, size: e.size };
    if (e.at === null) {
      if (text) setState((s) => addMark(s, mark));
    } else {
      const was = state.marks[e.at];
      const same =
        was?.kind === "text" && was.text === text && was.color === e.color && was.size === e.size;
      if (!same) setState((s) => replaceMark(s, e.at as number, text ? mark : null));
    }
  };

  const down = (e: PointerEvent<HTMLCanvasElement>) => {
    const p = at(e);
    if (!p || !image || !whole) return;
    setPanel(false);
    // The tap that ends typing only ends it; the input's blur keeps the words.
    if (editing) return;
    let drag: Drag | null = null;
    if (tool === "crop") {
      const from = state.crop ?? whole;
      const handle = handleAt(from, p, reach);
      if (handle) drag = { kind: "crop", handle, start: p, from };
    } else if (tool === "pen" || tool === "highlighter") {
      drag = { kind: "ink", points: [p] };
    } else if (tool === "eraser") {
      const hit = new Set<number>();
      eraseAt(p, hit);
      drag = { kind: "erase", hit };
    } else {
      drag = { kind: "text", at: textAt(p), start: p, moved: null };
    }
    if (!drag) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    live.current = drag;
    redraw((n) => n + 1);
  };

  const move = (e: PointerEvent<HTMLCanvasElement>) => {
    const p = at(e);
    const drag = live.current;
    if (!p || !drag || !image) return;
    if (drag.kind === "crop") {
      const dx = p.x - drag.start.x;
      const dy = p.y - drag.start.y;
      setDraftCrop(
        dragCrop(drag.from, drag.handle, dx, dy, image.width, image.height, longSide * 0.08),
      );
      return;
    }
    if (drag.kind === "ink") drag.points.push(p);
    else if (drag.kind === "erase") eraseAt(p, drag.hit);
    else if (drag.at !== null) {
      const dx = p.x - drag.start.x;
      const dy = p.y - drag.start.y;
      if (drag.moved || Math.hypot(dx, dy) > reach / 3) drag.moved = { x: dx, y: dy };
    }
    paint();
  };

  const up = (e: PointerEvent<HTMLCanvasElement>) => {
    const drag = live.current;
    live.current = null;
    if (!drag || !image) return redraw((n) => n + 1);
    if (drag.kind === "crop") {
      const next = draftCrop ? cropOrNone(draftCrop, image.width, image.height) : state.crop;
      setDraftCrop(null);
      if (JSON.stringify(next) !== JSON.stringify(state.crop)) setState((s) => setCrop(s, next));
    } else if (drag.kind === "ink" && (tool === "pen" || tool === "highlighter")) {
      const mark: Mark = {
        kind: "ink",
        points: drag.points,
        color: colors[tool],
        width: inkWidth(sizes[tool], longSide, tool === "highlighter"),
        highlight: tool === "highlighter",
      };
      setState((s) => addMark(s, mark));
    } else if (drag.kind === "erase") {
      if (drag.hit.size > 0)
        setState((s) => commit(s, { marks: s.marks.filter((_, i) => !drag.hit.has(i)) }));
    } else if (drag.kind === "text") {
      const was = drag.at === null ? null : state.marks[drag.at];
      if (was?.kind === "text" && drag.moved) {
        const moved = { ...was, x: was.x + drag.moved.x, y: was.y + drag.moved.y };
        setState((s) => replaceMark(s, drag.at as number, moved));
      } else if (was?.kind === "text") {
        setEditing({ ...was, at: drag.at });
      } else {
        const size = textSize(sizes.text, longSide);
        const p = at(e) ?? drag.start;
        setEditing({ at: null, x: p.x, y: p.y - size * 0.6, text: "", color: colors.text, size });
      }
    }
    redraw((n) => n + 1);
  };

  const pick = (t: Tool) => {
    if (editing) commitText();
    if (t === tool) {
      setPanel((open) => isMarker(t) && !open);
      return;
    }
    setTool(t);
    setPanel(isMarker(t));
  };

  const marker = isMarker(tool) ? tool : null;

  const setColor = (c: string) => {
    if (!marker) return;
    setColors((prev) => ({ ...prev, [marker]: c }));
    if (editing) setEditing({ ...editing, color: c });
  };

  const setSize = (i: number) => {
    if (!marker) return;
    setSizes((prev) => ({ ...prev, [marker]: i }));
    if (editing) setEditing({ ...editing, size: textSize(i, longSide) });
  };

  const save = async () => {
    if (!image || saving) return;
    if (editing) return commitText();
    if (!changed(state)) return onDone(file);
    setSaving(true);
    try {
      onDone(await exportMarkup(image, state, file.name));
    } catch {
      // A picture the canvas can't read back is sent as it was rather than lost.
      onDone(file);
    }
  };

  // Escape leaves, and the desktop's undo and redo keys work, unless the words are being typed.
  const cancel = useRef(onCancel);
  cancel.current = onCancel;
  useEffect(() => {
    const keys = (e: globalThis.KeyboardEvent) => {
      if (e.target instanceof HTMLInputElement) return;
      const mod = e.ctrlKey || e.metaKey;
      const k = e.key.toLowerCase();
      if (e.key === "Escape") cancel.current();
      else if (mod && (k === "y" || (k === "z" && e.shiftKey))) setState(redo);
      else if (mod && k === "z") setState(undo);
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", keys);
    return () => window.removeEventListener("keydown", keys);
  }, []);

  const textKeys = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter") commitText();
    else if (e.key === "Escape") setEditing(null);
  };

  // A tap on a card's buttons must not take focus from the words being typed.
  const keepFocus = (e: PointerEvent) => e.preventDefault();

  const canvasStyle = placed
    ? {
        left: placed.x,
        top: placed.y,
        width: placed.w + 2 * PAD,
        height: placed.h + 2 * PAD,
      }
    : undefined;

  return createPortal(
    <section className={`markup markup-on-${tool}`} aria-label="Mark up">
      <div className="markup-top">
        {onDelete ? (
          <button type="button" className="markup-round" onClick={onDelete} aria-label="Delete">
            <TrashIcon size={22} />
          </button>
        ) : (
          <button type="button" className="markup-round" onClick={onCancel} aria-label="Cancel">
            <XIcon size={22} />
          </button>
        )}
        <div className="markup-history">
          <button
            type="button"
            className="markup-ibtn"
            onClick={() => setState(undo)}
            disabled={state.past.length === 0 || editing !== null}
            aria-label="Undo"
          >
            <UndoIcon size={22} />
          </button>
          <button
            type="button"
            className="markup-ibtn"
            onClick={() => setState(redo)}
            disabled={state.future.length === 0 || editing !== null}
            aria-label="Redo"
          >
            <RedoIcon size={22} />
          </button>
        </div>
        <button
          type="button"
          className="markup-save"
          onPointerDown={keepFocus}
          onClick={save}
          disabled={!image || saving}
        >
          Save
        </button>
      </div>
      <div className="markup-stage" ref={stage}>
        {failed && <p className="markup-note">This picture can’t be marked up.</p>}
        {placed && (
          <canvas
            ref={canvas}
            className="markup-canvas"
            style={canvasStyle}
            onPointerDown={down}
            onPointerMove={move}
            onPointerUp={up}
            onPointerCancel={up}
          />
        )}
        {placed && area && editing && (
          <input
            className="markup-text"
            // biome-ignore lint/a11y/noAutofocus: a tap with Text placed the words right here
            autoFocus
            aria-label="Text"
            value={editing.text}
            onChange={(e) => setEditing({ ...editing, text: e.target.value })}
            onBlur={commitText}
            onKeyDown={textKeys}
            style={{
              left: placed.x + PAD + (editing.x - area.x) * placed.scale,
              top: placed.y + PAD + (editing.y - area.y) * placed.scale,
              fontSize: editing.size * placed.scale,
              color: editing.color,
              width: `${Math.max(2, editing.text.length + 1)}ch`,
            }}
          />
        )}
        {(panel || editing) && marker && (
          <fieldset className="markup-panel" aria-label={`${marker} colour and size`}>
            <div className="markup-swatches">
              {COLORS.map((c) => (
                <button
                  key={c}
                  type="button"
                  className="markup-swatch"
                  style={{ background: c }}
                  aria-label={COLOR_NAMES[c]}
                  aria-pressed={colors[marker] === c}
                  onPointerDown={keepFocus}
                  onClick={() => setColor(c)}
                />
              ))}
            </div>
            <div className="markup-sizes">
              {SIZES.map((_, i) => (
                <button
                  // biome-ignore lint/suspicious/noArrayIndexKey: the five sizes never move
                  key={i}
                  type="button"
                  className="markup-size"
                  aria-label={SIZE_NAMES[i]}
                  aria-pressed={sizes[marker] === i}
                  onPointerDown={keepFocus}
                  onClick={() => setSize(i)}
                >
                  <span
                    style={{
                      width: 6 + i * 4,
                      height: 6 + i * 4,
                      background: colors[marker],
                      opacity: marker === "highlighter" ? 0.6 : 1,
                    }}
                  />
                </button>
              ))}
            </div>
          </fieldset>
        )}
      </div>
      <div className="markup-foot">
        <div className="markup-tools" role="toolbar" aria-label="Tools">
          {TOOLS.map(({ tool: t, label, Icon }) => (
            <button
              key={t}
              type="button"
              className="markup-tool"
              aria-label={label}
              aria-pressed={tool === t}
              onPointerDown={keepFocus}
              onClick={() => pick(t)}
            >
              <Icon size={24} />
              {isMarker(t) && (
                <span className="markup-tool-dot" style={{ background: colors[t] }} />
              )}
            </button>
          ))}
        </div>
      </div>
    </section>,
    document.body,
  );
}
