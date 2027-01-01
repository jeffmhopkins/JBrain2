// What the Edit tab reads out of a painted puppet's rig (backend video/puppet_picture.py
// build_rig): which mouths it has, and where its mouth box sits. The rig is the box's own
// sanitized SVG, so these are reads of a known shape, never a parse of anything else.

/** The rig's coordinates: the face is SIDE pixels square, drawn TOP below the view's top. */
export const SIDE = 512;
export const TOP = 88;
export const VIEW_H = SIDE + TOP;
/** The mouth box the box will repaint into (puppet_picture.repaint MIN_BOX, MAX_BOX). */
export const MIN_BOX = 24;
export const MAX_BOX = 300;

export type Box = [number, number, number, number];

/** The driver's mouth names in the order the Edit tab shows them, with what each reads as. */
const MOUTHS: [string, string][] = [
  ["mm", "Shut"],
  ["ee", "Ee"],
  ["eh", "Eh"],
  ["ah", "Ah"],
  ["oh", "Oh"],
  ["oo", "Oo"],
  ["fv", "F/V"],
];

export function mouthLabel(name: string): string {
  return MOUTHS.find(([n]) => n === name)?.[1] ?? name;
}

/** A painted puppet carries its pictures in its rig; a drawn one is all shapes. */
export function isPainted(svg: string): boolean {
  return svg.includes("<image");
}

/** A waist-up painted puppet, whose face lies in a square of its picture, has arm poses and
 *  isn't repainted from the Edit tab yet. */
export function isBodyRig(svg: string, key: string): boolean {
  return svg.includes(`id="${key}-figure"`);
}

/** The mouths this painted rig holds, in the Edit tab's order: felt has only two. */
export function mouthsOf(svg: string, key: string): string[] {
  return MOUTHS.map(([n]) => n).filter((n) => svg.includes(`id="${key}-mouth-${n}"`));
}

/** The rig's mouth box in the face picture's own pixels (x1, y1, x2, y2), or null for a rig
 *  without one where the box writes it. */
export function mouthBox(svg: string, key: string): Box | null {
  const tag = new RegExp(`<rect[^>]*\\bid="${key}-mouth"[^>]*>`).exec(svg)?.[0];
  if (!tag) return null;
  const num = (name: string) => Number(new RegExp(`\\b${name}="(-?[\\d.]+)"`).exec(tag)?.[1]);
  const [x, y, w, h] = [num("x"), num("y"), num("width"), num("height")];
  if (![x, y, w, h].every(Number.isFinite)) return null;
  return [x, y - TOP, x + w, y - TOP + h];
}

/** A painted puppet's look, as near as its rig tells: felt holds only its two mouths, and
 *  clay, cartoon and comic hold the same seven, so Try again paints those in clay. A clay puppet can
 *  miss a mouth the image model barely changed, so any of felt's missing five says clay, as
 *  the box's own look_of reads it. */
export function lookOf(svg: string, key: string): "picture" | "felt" {
  const has = mouthsOf(svg, key);
  return ["mm", "ah", "oh", "oo", "fv"].some((n) => has.includes(n)) ? "picture" : "felt";
}

/** Whether a dragged box is one the box will repaint into. */
export function boxFits([x1, y1, x2, y2]: Box): boolean {
  const [w, h] = [x2 - x1, y2 - y1];
  return w >= MIN_BOX && h >= MIN_BOX && w <= MAX_BOX && h <= MAX_BOX;
}

// The box takes a photo of 12 MB at most; a phone's photo is bigger, and the box only paints
// from 1024 pixels of it, so the phone shrinks it first.
const PHOTO_SIDE = 1024;
const PHOTO_MAX = 12 * 1024 * 1024;

function base64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const url = String(reader.result);
      resolve(url.slice(url.indexOf(",") + 1));
    };
    reader.onerror = () => reject(reader.error ?? new Error("the photo could not be read"));
    reader.readAsDataURL(blob);
  });
}

async function shrunk(file: File): Promise<Blob | null> {
  if (typeof createImageBitmap !== "function") return null;
  try {
    const bitmap = await createImageBitmap(file);
    const scale = Math.min(1, PHOTO_SIDE / Math.max(bitmap.width, bitmap.height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(bitmap.width * scale);
    canvas.height = Math.round(bitmap.height * scale);
    const ctx = canvas.getContext("2d");
    if (!ctx) return null;
    ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    bitmap.close();
    return await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.9));
  } catch {
    // A format this browser can't decode goes to the box as it is, which may still read it.
    return null;
  }
}

/** A photo as the base64 the box takes, shrunk on the phone to 1024 pixels where it can be. */
export async function readPhoto(file: File): Promise<string> {
  const blob = (await shrunk(file)) ?? file;
  if (blob.size > PHOTO_MAX) throw new Error("that photo is too big; attach a smaller one");
  return base64(blob);
}

/** A point on an element drawing the rig's view (meet-scaled, centered), in the face
 *  picture's pixels, kept inside the picture. Null while the element has no size. */
export function pictureAt(el: Element, clientX: number, clientY: number): [number, number] | null {
  const r = el.getBoundingClientRect();
  const scale = Math.min(r.width / SIDE, r.height / VIEW_H);
  if (!(scale > 0)) return null;
  const x = (clientX - r.left - (r.width - SIDE * scale) / 2) / scale;
  const y = (clientY - r.top - (r.height - VIEW_H * scale) / 2) / scale - TOP;
  const clamp = (v: number) => Math.round(Math.min(SIDE, Math.max(0, v)));
  return [clamp(x), clamp(y)];
}
