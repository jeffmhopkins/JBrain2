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
  useMemo,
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
  NO_ZOOM,
  type Point,
  type Rect,
  SIZES,
  TEXT_FONT,
  type Tool,
  type View,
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
  pinchView,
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
  | { kind: "crop"; handle: Handle; start: Point; from: Rect; rect: Rect | null }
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
  const viewEl = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [box, setBox] = useState({ w: 0, h: 0 });
  const live = useRef<Drag | null>(null);
  // Bumped when the live drag (a ref) changes what is drawn.
  const [drawn, redraw] = useState(0);
  // Two fingers zoom and pan the picture whatever the tool (owner, 2026-12-27: "pinch zoom with
  // two fingers, even if I'm on a tool or a crop"). The canvas is scaled by CSS while the
  // fingers move and drawn again sharp at the new zoom (`sharpZ`) once they lift.
  const [view, setView] = useState<View>(NO_ZOOM);
  const [sharpZ, setSharpZ] = useState(1);
  const viewRef = useRef(view);
  viewRef.current = view;
  const touches = useRef(new Map<number, Point>());
  const pinch = useRef<{ from: View; a: Point; b: Point; ids: [number, number] } | null>(null);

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

  // Kept the same between renders, so a pinch (which changes only the view) never repaints.
  const whole: Rect | null = useMemo(
    () => (image ? { x: 0, y: 0, w: image.width, h: image.height } : null),
    [image],
  );
  // Crop shows the whole picture to crop from; every other tool works on the crop alone.
  const area = tool === "crop" ? whole : (state.crop ?? whole);
  const placed = useMemo(
    () =>
      area && box.w > 2 * PAD && box.h > 2 * PAD
        ? fit(area.w, area.h, box.w - 2 * PAD, box.h - 2 * PAD)
        : null,
    [area, box.w, box.h],
  );
  const longSide = image ? Math.max(image.width, image.height) : 1;
  // Crop and the other tools show different pictures (the whole, the crop), so a zoom on one
  // would land somewhere else on the other.
  // An undone crop changes the picture too.
  const cropping = tool === "crop";
  // biome-ignore lint/correctness/useExhaustiveDependencies: reset when the picture shown changes
  useEffect(() => {
    setView(NO_ZOOM);
    setSharpZ(1);
  }, [area, cropping]);
  // A stage that changed size (the keyboard came up) keeps the zoom, but not a pan past its edges.
  useEffect(() => {
    setView((v) => {
      const x = Math.min(0, Math.max(box.w - box.w * v.z, v.x));
      const y = Math.min(0, Math.max(box.h - box.h * v.z, v.y));
      return x === v.x && y === v.y ? v : { ...v, x, y };
    });
  }, [box.w, box.h]);

  const paint = useCallback(() => {
    const el = canvas.current;
    if (!el || !image || !placed || !area || !whole) return;
    const cw = placed.w + 2 * PAD;
    const ch = placed.h + 2 * PAD;
    // Pixels for the zoom it is shown at, short of a canvas too big for a phone to hold.
    const dpr = Math.min((window.devicePixelRatio || 1) * sharpZ, 4096 / Math.max(cw, ch));
    // Resizing a canvas reallocates it, so only when the size really changed.
    const pw = Math.round(cw * dpr);
    const ph = Math.round(ch * dpr);
    if (el.width !== pw) el.width = pw;
    if (el.height !== ph) el.height = ph;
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
  }, [
    image,
    placed,
    area,
    whole,
    state,
    tool,
    draftCrop,
    editing,
    colors,
    sizes,
    longSide,
    sharpZ,
  ]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: `drawn` stands for the live drag
  useEffect(paint, [paint, drawn]);

  const at = (e: PointerEvent): Point | null => {
    const el = canvas.current;
    if (!placed || !area || !el) return null;
    // The canvas's box on screen is already zoomed; its own pixels are not.
    const r = el.getBoundingClientRect();
    const z = viewRef.current.z;
    return {
      x: area.x + ((e.clientX - r.left) / z - PAD) / placed.scale,
      y: area.y + ((e.clientY - r.top) / z - PAD) / placed.scale,
    };
  };

  // A fingertip's reach on screen, so it shrinks on the picture as the picture is zoomed.
  const reach = placed ? REACH / (placed.scale * view.z) : 0;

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

  // The words being typed as they will stand once typing ends.
  const withText = (s: Markup, e: Editing): Markup => {
    const text = e.text.trim();
    const mark: TextMark = { kind: "text", x: e.x, y: e.y, text, color: e.color, size: e.size };
    if (e.at === null) return text ? addMark(s, mark) : s;
    const was = s.marks[e.at];
    const same =
      was?.kind === "text" && was.text === text && was.color === e.color && was.size === e.size;
    return same ? s : replaceMark(s, e.at, text ? mark : null);
  };

  // Typing ends by Enter, a tap, a tool or Save, and the input's blur can follow any of them
  // from a render that still holds the words: the ref lets only the first one keep them.
  const editRef = useRef<Editing | null>(null);
  editRef.current = editing;
  const commitText = () => {
    const e = editRef.current;
    if (!e) return;
    editRef.current = null;
    setEditing(null);
    setState((s) => withText(s, e));
  };

  // One finger draws at a time; a second (a pinch, a resting palm) is ignored until it lifts.
  const finger = useRef<number | null>(null);

  const stagePoint = (e: PointerEvent): Point => {
    const r = stage.current?.getBoundingClientRect();
    return { x: e.clientX - (r?.left ?? 0), y: e.clientY - (r?.top ?? 0) };
  };

  const down = (e: PointerEvent<HTMLDivElement>) => {
    // The words being typed and the colour card sit on the stage too; they keep their taps.
    if (e.target !== canvas.current && e.target !== e.currentTarget && e.target !== viewEl.current)
      return;
    // No mouse events after a touch: their mousedown would take focus from the words a tap
    // with Text has just opened.
    e.preventDefault();
    if (e.pointerType === "touch") {
      touches.current.set(e.pointerId, stagePoint(e));
      e.currentTarget.setPointerCapture(e.pointerId);
      if (touches.current.size === 2) {
        // A second finger makes it a pinch: the first finger's stroke, crop or move is
        // dropped, never left behind as a stray mark.
        finger.current = null;
        live.current = null;
        setDraftCrop(null);
        const [[ia, a], [ib, b]] = [...touches.current.entries()] as [
          [number, Point],
          [number, Point],
        ];
        pinch.current = { from: viewRef.current, a, b, ids: [ia, ib] };
        redraw((n) => n + 1);
        return;
      }
      // A third finger, or the one left after a pinch put down again, does nothing.
      if (touches.current.size > 2 || pinch.current) return;
    }
    if (live.current || (e.pointerType === "mouse" && e.button !== 0)) return;
    const p = at(e);
    if (!p || !image || !whole || !area) return;
    // Beside the picture is still the stage (two fingers zoom from anywhere on it), but only
    // Crop's handles, which sit just outside the picture, take a single finger there.
    const outside = p.x < area.x || p.y < area.y || p.x > area.x + area.w || p.y > area.y + area.h;
    if (outside && tool !== "crop") return;
    setPanel(false);
    // The tap that ends typing only ends it.
    if (editRef.current) return commitText();
    let drag: Drag | null = null;
    if (tool === "crop") {
      const from = state.crop ?? whole;
      const handle = handleAt(from, p, reach);
      if (handle) drag = { kind: "crop", handle, start: p, from, rect: null };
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
    if (!e.currentTarget.hasPointerCapture?.(e.pointerId))
      e.currentTarget.setPointerCapture(e.pointerId);
    finger.current = e.pointerId;
    live.current = drag;
    redraw((n) => n + 1);
  };

  const move = (e: PointerEvent<HTMLDivElement>) => {
    if (touches.current.has(e.pointerId)) touches.current.set(e.pointerId, stagePoint(e));
    const p0 = pinch.current;
    if (p0) {
      const a = touches.current.get(p0.ids[0]);
      const b = touches.current.get(p0.ids[1]);
      if (a && b) setView(pinchView(p0.from, p0.a, p0.b, a, b, box.w, box.h));
      return;
    }
    if (e.pointerId !== finger.current) return;
    const p = at(e);
    const drag = live.current;
    if (!p || !drag || !image) return;
    if (drag.kind === "crop") {
      const dx = p.x - drag.start.x;
      const dy = p.y - drag.start.y;
      // Kept on the drag as well: the release can come before this render does.
      drag.rect = dragCrop(
        drag.from,
        drag.handle,
        dx,
        dy,
        image.width,
        image.height,
        longSide * 0.08,
      );
      setDraftCrop(drag.rect);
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

  // The system took the gesture: nothing it started is kept.
  // A finger lifted (or taken by the system): a pinch ends with either of its two, and the
  // other draws nothing until it lifts too.
  const lift = (e: PointerEvent): boolean => {
    touches.current.delete(e.pointerId);
    if (!pinch.current) return false;
    if (pinch.current.ids.includes(e.pointerId)) {
      pinch.current = null;
      setSharpZ(viewRef.current.z);
    }
    return true;
  };

  const cancelDrag = (e: PointerEvent<HTMLDivElement>) => {
    if (lift(e)) return;
    if (e.pointerId !== finger.current) return;
    finger.current = null;
    live.current = null;
    setDraftCrop(null);
    redraw((n) => n + 1);
  };

  const up = (e: PointerEvent<HTMLDivElement>) => {
    if (lift(e)) return;
    if (e.pointerId !== finger.current) return;
    finger.current = null;
    const drag = live.current;
    live.current = null;
    if (!drag || !image) return redraw((n) => n + 1);
    if (drag.kind === "crop") {
      const next = drag.rect ? cropOrNone(drag.rect, image.width, image.height) : state.crop;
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
    const typed = editRef.current;
    const final = typed ? withText(state, typed) : state;
    if (typed) commitText();
    if (!changed(final)) return onDone(file);
    setSaving(true);
    try {
      onDone(await exportMarkup(image, final, file.name));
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
      if (e.target instanceof HTMLInputElement || editRef.current) return;
      const mod = e.ctrlKey || e.metaKey;
      const k = e.key.toLowerCase();
      if (e.key === "Escape") cancel.current();
      else if (mod && (k === "y" || (k === "z" && e.shiftKey))) setState(redo);
      else if (mod && k === "z") setState(undo);
      else return;
      // Caught first and kept here, so a sheet under Mark up doesn't close on the same Escape.
      e.preventDefault();
      e.stopPropagation();
    };
    window.addEventListener("keydown", keys, true);
    return () => window.removeEventListener("keydown", keys, true);
  }, []);

  const textKeys = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter") commitText();
    else if (e.key === "Escape") {
      // Dropped, not kept: the blur that follows must not keep the words. Only the words: the
      // sheets under Mark up close on Escape too.
      e.stopPropagation();
      editRef.current = null;
      setEditing(null);
    }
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
      <div
        className="markup-stage"
        ref={stage}
        onPointerDown={down}
        onPointerMove={move}
        onPointerUp={up}
        onPointerCancel={cancelDrag}
      >
        {failed && <p className="markup-note">This picture can’t be marked up.</p>}
        <div
          className="markup-view"
          ref={viewEl}
          style={{ transform: `translate(${view.x}px, ${view.y}px) scale(${view.z})` }}
        >
          {placed && (
            <canvas
              ref={canvas}
              className="markup-canvas"
              style={canvasStyle}
              // A backstop for a browser that still sends a touch's mousedown: it would take
              // focus from the words being typed.
              onMouseDown={(e) => e.preventDefault()}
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
        </div>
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
                  aria-pressed={(editing?.color ?? colors[marker]) === c}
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
                  aria-pressed={
                    editing ? textSize(i, longSide) === editing.size : sizes[marker] === i
                  }
                  onPointerDown={keepFocus}
                  onClick={() => setSize(i)}
                >
                  <span
                    style={{
                      width: 6 + i * 4,
                      height: 6 + i * 4,
                      background: editing?.color ?? colors[marker],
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
