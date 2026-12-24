// Mark up a picture before it goes to jerv: circle what matters, crop to it, or draw on it.
// Everything here works in the picture's own pixels, so what is drawn on a phone-sized
// preview lands in the same place on the full-size picture the turn carries.

export type Tool = "circle" | "crop" | "draw";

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
  | { kind: "ring"; cx: number; cy: number; rx: number; ry: number }
  | { kind: "ink"; points: Point[] };

/** One undoable step: a mark added, or the crop moved from `prev`. */
export type Step = { kind: "mark"; mark: Mark } | { kind: "crop"; prev: Rect | null };

export interface Markup {
  marks: Mark[];
  crop: Rect | null;
  steps: Step[];
}

export const EMPTY: Markup = { marks: [], crop: null, steps: [] };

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

/** A loop drawn round something becomes a clean ring a little outside it: a finger's circle is
 * never round, and one that grazes the thing it means reads as crossing it out. */
export function ringFrom(points: Point[], longSide: number): Mark | null {
  if (points.length < 2) return null;
  const xs = points.map((p) => p.x);
  const ys = points.map((p) => p.y);
  const left = Math.min(...xs);
  const right = Math.max(...xs);
  const top = Math.min(...ys);
  const bottom = Math.max(...ys);
  // Smaller than this is a tap, not a circle.
  if (Math.max(right - left, bottom - top) < longSide * 0.03) return null;
  const pad = 1.06;
  return {
    kind: "ring",
    cx: (left + right) / 2,
    cy: (top + bottom) / 2,
    rx: ((right - left) / 2) * pad,
    ry: ((bottom - top) / 2) * pad,
  };
}

/** The box two corners span, kept on the picture. Null when too thin to be a crop someone meant. */
export function cropFrom(a: Point, b: Point, imageW: number, imageH: number): Rect | null {
  const clampX = (v: number) => Math.min(Math.max(v, 0), imageW);
  const clampY = (v: number) => Math.min(Math.max(v, 0), imageH);
  const x0 = clampX(Math.min(a.x, b.x));
  const x1 = clampX(Math.max(a.x, b.x));
  const y0 = clampY(Math.min(a.y, b.y));
  const y1 = clampY(Math.max(a.y, b.y));
  const least = Math.max(imageW, imageH) * 0.05;
  if (x1 - x0 < least || y1 - y0 < least) return null;
  return { x: x0, y: y0, w: x1 - x0, h: y1 - y0 };
}

export function addMark(state: Markup, mark: Mark): Markup {
  return {
    ...state,
    marks: [...state.marks, mark],
    steps: [...state.steps, { kind: "mark", mark }],
  };
}

export function setCrop(state: Markup, crop: Rect | null): Markup {
  return { ...state, crop, steps: [...state.steps, { kind: "crop", prev: state.crop }] };
}

export function undo(state: Markup): Markup {
  const last = state.steps[state.steps.length - 1];
  if (!last) return state;
  const steps = state.steps.slice(0, -1);
  if (last.kind === "crop") return { ...state, crop: last.prev, steps };
  return { ...state, marks: state.marks.filter((m) => m !== last.mark), steps };
}

export const changed = (state: Markup): boolean => state.marks.length > 0 || state.crop !== null;

/** Thick enough to read once the picture is shrunk into a chat bubble. */
export const strokeFor = (longSide: number): number => Math.max(3, longSide / 160);

/** Draws the marks on a context whose units are the picture's pixels. */
export function drawMarks(
  ctx: CanvasRenderingContext2D,
  marks: Mark[],
  width: number,
  color: string,
): void {
  ctx.save();
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  for (const mark of marks) {
    ctx.beginPath();
    if (mark.kind === "ring") {
      ctx.ellipse(mark.cx, mark.cy, Math.max(mark.rx, 1), Math.max(mark.ry, 1), 0, 0, Math.PI * 2);
    } else {
      const [first, ...rest] = mark.points;
      if (!first) continue;
      ctx.moveTo(first.x, first.y);
      for (const p of rest) ctx.lineTo(p.x, p.y);
    }
    ctx.stroke();
  }
  ctx.restore();
}

/** The marked-up picture as a file: the crop (or the whole picture) with the marks burned in. */
export async function exportMarkup(
  image: CanvasImageSource & { width: number; height: number },
  state: Markup,
  name: string,
  color: string,
): Promise<File> {
  const area = state.crop ?? { x: 0, y: 0, w: image.width, h: image.height };
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(area.w);
  canvas.height = Math.round(area.h);
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("no canvas");
  ctx.translate(-area.x, -area.y);
  ctx.drawImage(image, 0, 0);
  drawMarks(ctx, state.marks, strokeFor(Math.max(image.width, image.height)), color);
  const blob = await new Promise<Blob | null>((done) => canvas.toBlob(done, "image/jpeg", 0.9));
  if (!blob) throw new Error("no picture");
  return new File([blob], markedName(name), { type: "image/jpeg" });
}

/** `photo.png` → `photo-marked.jpg`; marking an already marked one keeps one suffix. */
export function markedName(name: string): string {
  const base = name.replace(/\.[^.]+$/, "").replace(/-marked$/, "") || "picture";
  return `${base}-marked.jpg`;
}
