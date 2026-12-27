// Mark up a picture before it goes to jerv, the way a Pixel's screenshot editor does: crop,
// pen, highlighter, eraser and text, each mark in a colour and size of its own, with undo and
// redo. Everything here works in the picture's own pixels, so what is drawn on a phone-sized
// preview lands in the same place on the full-size picture the turn carries.

export type Tool = "crop" | "pen" | "highlighter" | "eraser" | "text";

export interface Point {
  x: number;
  y: number;
}

export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

export type Mark =
  | { kind: "ink"; points: Point[]; color: string; width: number; highlight: boolean }
  | { kind: "text"; x: number; y: number; text: string; color: string; size: number };

interface Snapshot {
  marks: Mark[];
  crop: Rect | null;
}

/** What is on the picture now, and every earlier and undone state of it. */
export interface Markup extends Snapshot {
  past: Snapshot[];
  future: Snapshot[];
}

export const EMPTY: Markup = { marks: [], crop: null, past: [], future: [] };

/** Google's own marker colours, white and black first: a mark must read on any screenshot. */
export const COLORS = [
  "#ffffff",
  "#202124",
  "#ea4335",
  "#fbbc04",
  "#34a853",
  "#4285f4",
  "#a142f4",
] as const;

/** Five sizes, smallest first; the stored width is this share of the picture's long side, so a
 * mark is as thick on a small screenshot as on a big photo. */
export const SIZES = [0.004, 0.007, 0.011, 0.017, 0.026] as const;

export const inkWidth = (size: number, longSide: number, highlight: boolean): number =>
  Math.max(2, (SIZES[size] ?? SIZES[1]) * longSide * (highlight ? 3.5 : 1));

export const textSize = (size: number, longSide: number): number =>
  Math.max(10, (SIZES[size] ?? SIZES[1]) * longSide * 2.2 + longSide * 0.008);

/** Where a picture sits, scaled to fit inside a box and centred in it. */
export function fit(
  imageW: number,
  imageH: number,
  boxW: number,
  boxH: number,
): Rect & { scale: number } {
  const scale = Math.min(boxW / imageW, boxH / imageH);
  const w = imageW * scale;
  const h = imageH * scale;
  return { x: (boxW - w) / 2, y: (boxH - h) / 2, w, h, scale };
}

/** Any change goes through here, so undo can walk back to it and a new change ends redo. */
export function commit(state: Markup, next: Partial<Snapshot>): Markup {
  return {
    marks: next.marks ?? state.marks,
    crop: next.crop === undefined ? state.crop : next.crop,
    past: [...state.past, { marks: state.marks, crop: state.crop }],
    future: [],
  };
}

export const addMark = (state: Markup, mark: Mark): Markup =>
  commit(state, { marks: [...state.marks, mark] });

/** `null` takes the crop off. */
export const setCrop = (state: Markup, crop: Rect | null): Markup => commit(state, { crop });

export function replaceMark(state: Markup, at: number, mark: Mark | null): Markup {
  const marks = state.marks.flatMap((m, i) => (i !== at ? [m] : mark ? [mark] : []));
  return commit(state, { marks });
}

export function undo(state: Markup): Markup {
  const prev = state.past[state.past.length - 1];
  if (!prev) return state;
  return {
    ...prev,
    past: state.past.slice(0, -1),
    future: [{ marks: state.marks, crop: state.crop }, ...state.future],
  };
}

export function redo(state: Markup): Markup {
  const [next, ...rest] = state.future;
  if (!next) return state;
  return { ...next, past: [...state.past, { marks: state.marks, crop: state.crop }], future: rest };
}

export const changed = (state: Markup): boolean => state.marks.length > 0 || state.crop !== null;

export type Handle = "nw" | "n" | "ne" | "e" | "se" | "s" | "sw" | "w" | "move";

/** Which part of the crop box a finger at `p` takes hold of; `reach` is a fingertip in picture
 * pixels. Corners win over edges, and edges over the inside, so a small crop stays resizable. */
export function handleAt(crop: Rect, p: Point, reach: number): Handle | null {
  const near = (a: number, b: number) => Math.abs(a - b) <= reach;
  const inX = p.x >= crop.x - reach && p.x <= crop.x + crop.w + reach;
  const inY = p.y >= crop.y - reach && p.y <= crop.y + crop.h + reach;
  if (!inX || !inY) return null;
  const left = near(p.x, crop.x);
  const right = near(p.x, crop.x + crop.w);
  const top = near(p.y, crop.y);
  const bottom = near(p.y, crop.y + crop.h);
  if (top && left) return "nw";
  if (top && right) return "ne";
  if (bottom && left) return "sw";
  if (bottom && right) return "se";
  if (top) return "n";
  if (bottom) return "s";
  if (left) return "w";
  if (right) return "e";
  return "move";
}

/** The crop box with one handle dragged by (dx, dy), kept on the picture and no smaller than
 * `least` on a side. */
export function dragCrop(
  crop: Rect,
  handle: Handle,
  dx: number,
  dy: number,
  imageW: number,
  imageH: number,
  least: number,
): Rect {
  if (handle === "move") {
    const x = Math.min(Math.max(crop.x + dx, 0), imageW - crop.w);
    const y = Math.min(Math.max(crop.y + dy, 0), imageH - crop.h);
    return { ...crop, x, y };
  }
  // A side can't be asked to keep more than the picture has, on a very wide or tall one.
  const leastX = Math.min(least, imageW);
  const leastY = Math.min(least, imageH);
  let x0 = crop.x;
  let y0 = crop.y;
  let x1 = crop.x + crop.w;
  let y1 = crop.y + crop.h;
  if (handle.includes("w")) x0 = Math.min(Math.max(x0 + dx, 0), x1 - leastX);
  if (handle.includes("e")) x1 = Math.max(Math.min(x1 + dx, imageW), x0 + leastX);
  if (handle.includes("n")) y0 = Math.min(Math.max(y0 + dy, 0), y1 - leastY);
  if (handle.includes("s")) y1 = Math.max(Math.min(y1 + dy, imageH), y0 + leastY);
  return { x: x0, y: y0, w: x1 - x0, h: y1 - y0 };
}

/** Null when the box covers the whole picture: nothing to crop. */
export function cropOrNone(crop: Rect, imageW: number, imageH: number): Rect | null {
  const whole = crop.x <= 0.5 && crop.y <= 0.5 && crop.w >= imageW - 1 && crop.h >= imageH - 1;
  return whole ? null : crop;
}

function segmentDistance(p: Point, a: Point, b: Point): number {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const len = dx * dx + dy * dy;
  const t = len === 0 ? 0 : Math.min(1, Math.max(0, ((p.x - a.x) * dx + (p.y - a.y) * dy) / len));
  return Math.hypot(p.x - (a.x + t * dx), p.y - (a.y + t * dy));
}

/** The box a text mark fills; `measure` gives a line's width at the mark's size. */
export function textBox(
  mark: Extract<Mark, { kind: "text" }>,
  measure: (m: typeof mark) => number,
) {
  return { x: mark.x, y: mark.y, w: measure(mark), h: mark.size * 1.25 };
}

/** Whether a finger at `p`, `reach` wide, touches the mark. */
export function hits(
  mark: Mark,
  p: Point,
  reach: number,
  measure: (m: Extract<Mark, { kind: "text" }>) => number,
): boolean {
  if (mark.kind === "text") {
    const b = textBox(mark, measure);
    return (
      p.x >= b.x - reach &&
      p.x <= b.x + b.w + reach &&
      p.y >= b.y - reach &&
      p.y <= b.y + b.h + reach
    );
  }
  const r = mark.width / 2 + reach;
  const [first, ...rest] = mark.points;
  if (!first) return false;
  if (rest.length === 0) return Math.hypot(p.x - first.x, p.y - first.y) <= r;
  let prev = first;
  for (const q of rest) {
    if (segmentDistance(p, prev, q) <= r) return true;
    prev = q;
  }
  return false;
}

export const TEXT_FONT = (size: number) =>
  `600 ${size}px system-ui, -apple-system, "Segoe UI", Roboto, sans-serif`;

/** A light colour gets a dark edge and a dark one a light edge, so text reads on any screen. */
export const isLight = (hex: string): boolean => {
  const n = Number.parseInt(hex.replace("#", ""), 16);
  const lum = 0.299 * ((n >> 16) & 255) + 0.587 * ((n >> 8) & 255) + 0.114 * (n & 255);
  return lum > 150;
};

/** Draws the marks on a context whose units are the picture's pixels. */
export function drawMarks(ctx: CanvasRenderingContext2D, marks: Mark[]): void {
  for (const mark of marks) {
    ctx.save();
    if (mark.kind === "text") {
      ctx.font = TEXT_FONT(mark.size);
      ctx.textBaseline = "top";
      ctx.lineJoin = "round";
      ctx.lineWidth = Math.max(2, mark.size / 7);
      ctx.strokeStyle = isLight(mark.color) ? "rgba(0,0,0,0.75)" : "rgba(255,255,255,0.85)";
      ctx.strokeText(mark.text, mark.x, mark.y + mark.size * 0.1);
      ctx.fillStyle = mark.color;
      ctx.fillText(mark.text, mark.x, mark.y + mark.size * 0.1);
    } else {
      const [first, ...rest] = mark.points;
      if (!first) {
        ctx.restore();
        continue;
      }
      // One path stroked once, so a highlighter's see-through ink doesn't darken where it
      // crosses itself; its flat tip is a highlighter's chisel.
      ctx.globalAlpha = mark.highlight ? 0.4 : 1;
      ctx.strokeStyle = mark.color;
      ctx.lineWidth = mark.width;
      ctx.lineCap = mark.highlight ? "butt" : "round";
      ctx.lineJoin = "round";
      ctx.beginPath();
      ctx.moveTo(first.x, first.y);
      if (rest.length === 0) ctx.lineTo(first.x + 0.01, first.y);
      for (const p of rest) ctx.lineTo(p.x, p.y);
      ctx.stroke();
    }
    ctx.restore();
  }
}

/** The marked-up picture as a file: the crop (or the whole picture) with the marks burned in. */
export async function exportMarkup(
  image: CanvasImageSource & { width: number; height: number },
  state: Markup,
  name: string,
): Promise<File> {
  const area = state.crop ?? { x: 0, y: 0, w: image.width, h: image.height };
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(area.w);
  canvas.height = Math.round(area.h);
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("no canvas");
  ctx.translate(-area.x, -area.y);
  ctx.drawImage(image, 0, 0);
  drawMarks(ctx, state.marks);
  const blob = await new Promise<Blob | null>((done) => canvas.toBlob(done, "image/jpeg", 0.9));
  if (!blob) throw new Error("no picture");
  return new File([blob], markedName(name), { type: "image/jpeg" });
}

/** `photo.png` → `photo-marked.jpg`; marking an already marked one keeps one suffix. */
export function markedName(name: string): string {
  const base = name.replace(/\.[^.]+$/, "").replace(/-marked$/, "") || "picture";
  return `${base}-marked.jpg`;
}

/** How the stage is zoomed and panned: a stage point p is drawn at `p * z + (x, y)`. */
export interface View {
  z: number;
  x: number;
  y: number;
}

export const NO_ZOOM: View = { z: 1, x: 0, y: 0 };

/** The closest Mark up zooms in. */
export const MAX_ZOOM = 6;

/** The view a two-finger pinch makes: the point first under the fingers' midpoint stays under
 *  it, scaled by how far the fingers have spread. Never smaller than the fitted picture, and
 *  never panned so far that the picture leaves the stage (`w`, `h`). */
export function pinchView(
  from: View,
  a0: Point,
  b0: Point,
  a: Point,
  b: Point,
  w: number,
  h: number,
): View {
  const d0 = Math.hypot(b0.x - a0.x, b0.y - a0.y) || 1;
  const d = Math.hypot(b.x - a.x, b.y - a.y);
  const z = Math.min(MAX_ZOOM, Math.max(1, (from.z * d) / d0));
  const m0 = { x: (a0.x + b0.x) / 2, y: (a0.y + b0.y) / 2 };
  const m = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
  // The stage point that was under the midpoint, drawn under it again at the new zoom.
  const px = (m0.x - from.x) / from.z;
  const py = (m0.y - from.y) / from.z;
  const clamp = (v: number, size: number) => Math.min(0, Math.max(size - size * z, v));
  return { z, x: clamp(m.x - px * z, w), y: clamp(m.y - py * z, h) };
}
