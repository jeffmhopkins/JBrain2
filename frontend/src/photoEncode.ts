// A camera shot's JPEG, made without holding up the still or the composer. On the page's own
// thread Chrome encodes a canvas (toBlob, convertToBlob) only in the thread's idle time, and a
// live viewfinder and a sheet's animations leave little of it: the owner's phone waited about
// 13 s for a full-size shot's still, and 4 s more for its shrink (2026-12-29). A worker has its
// thread to itself.

import { photoSize } from "./voicePhoto";

interface Reply {
  id: number;
  blob?: Blob;
  error?: string;
}

/** How long the worker may go without answering while shots wait on it before it is given up on
 *  and the page encodes them: a worker that never answers would otherwise hold Count calories
 *  for good. */
export const WORKER_TIMEOUT_MS = 10_000;

type Waiting = { resolve: (b: Blob) => void; reject: (e: Error) => void };

let worker: Worker | null | undefined;
let next = 0;
const waiting = new Map<number, Waiting>();
// One watchdog for the worker, not a timer per shot: a shot queued behind another is waiting on
// the worker's turn, and only a worker silent for the whole stretch is stuck.
let watchdog: ReturnType<typeof setTimeout> | undefined;

/** Lets the worker go and sends everything waiting on it to the page. `retry`: the next shot
 *  may start a fresh one (it went quiet); otherwise it never loaded, and none is tried again. */
function giveUp(w: Worker, retry: boolean): void {
  if (worker !== w) return;
  clearTimeout(watchdog);
  watchdog = undefined;
  w.terminate();
  worker = retry ? undefined : null;
  const left = [...waiting.values()];
  waiting.clear();
  for (const ask of left) ask.reject(new Error("encoder gone"));
}

/** Restarts the watchdog while anything waits, and stops it once nothing does. */
function rearm(w: Worker): void {
  clearTimeout(watchdog);
  watchdog = waiting.size > 0 ? setTimeout(() => giveUp(w, true), WORKER_TIMEOUT_MS) : undefined;
}

function encoder(): Worker | null {
  if (worker !== undefined) return worker;
  worker = null;
  if (
    typeof Worker === "undefined" ||
    typeof OffscreenCanvas === "undefined" ||
    typeof createImageBitmap !== "function"
  )
    return null;
  try {
    const w = new Worker(new URL("./photoEncode.worker.ts", import.meta.url), { type: "module" });
    w.onmessage = (e: MessageEvent<Reply>) => {
      const ask = waiting.get(e.data.id);
      waiting.delete(e.data.id);
      rearm(w);
      if (!ask) return;
      if (e.data.blob) ask.resolve(e.data.blob);
      else ask.reject(new Error(e.data.error ?? "encode failed"));
    };
    w.onerror = () => giveUp(w, false);
    worker = w;
  } catch {
    worker = null;
  }
  return worker;
}

function onPage(src: HTMLCanvasElement, w: number, h: number, quality: number): Promise<Blob> {
  let canvas = src;
  if (w !== src.width || h !== src.height) {
    canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    if (!ctx) return Promise.reject(new Error("no 2d context"));
    ctx.drawImage(src, 0, 0, w, h);
  }
  return new Promise((resolve, reject) =>
    canvas.toBlob(
      (b) => (b ? resolve(b) : reject(new Error("encode failed"))),
      "image/jpeg",
      quality,
    ),
  );
}

/** The canvas as a JPEG no longer than `max` on its long side. */
export async function encodeJpeg(
  canvas: HTMLCanvasElement,
  max: number,
  quality = 0.85,
): Promise<Blob> {
  const { w, h } = photoSize(canvas.width, canvas.height, max);
  const enc = encoder();
  if (enc) {
    const id = next++;
    const answer = new Promise<Blob>((resolve, reject) => waiting.set(id, { resolve, reject }));
    // Armed before the bitmap, which can stall as well: only a watchdog not already running is
    // started, so a stream of shots can't keep a stuck worker alive.
    if (watchdog === undefined) rearm(enc);
    try {
      const gone = answer.then(() => {
        throw new Error("answered before asked");
      });
      gone.catch(() => undefined);
      const bmp = await Promise.race([createImageBitmap(canvas), gone]);
      if (!waiting.has(id)) {
        bmp.close();
        throw new Error("encoder gone");
      }
      enc.postMessage({ id, bmp, w, h, quality }, [bmp]);
      return await answer;
    } catch {
      // the page can still encode it, only slower
      if (waiting.delete(id) && worker === enc) rearm(enc);
    }
  }
  return onPage(canvas, w, h, quality);
}

/** A small picture of the canvas for a thumbnail, at once: synchronous, and small enough that
 *  its encode costs a few milliseconds. Empty where the browser can't draw. */
export function thumbnail(canvas: HTMLCanvasElement, max = 320): string {
  try {
    const { w, h } = photoSize(canvas.width, canvas.height, max);
    const small = document.createElement("canvas");
    small.width = w;
    small.height = h;
    const ctx = small.getContext("2d");
    if (!ctx) return "";
    ctx.drawImage(canvas, 0, 0, w, h);
    return small.toDataURL("image/jpeg", 0.7);
  } catch {
    return "";
  }
}

/** For tests: forget the worker so the next encode looks again. */
export function resetEncoder(): void {
  worker?.terminate();
  worker = undefined;
  clearTimeout(watchdog);
  watchdog = undefined;
  waiting.clear();
}
