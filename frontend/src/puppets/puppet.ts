// The Puppets screen runs the renderer's own driver (a byte-for-byte copy of
// backend/src/jbrain/video/jb_puppet.js, pinned by a backend test), so what the owner sees
// here is what a video draws. The driver expects a GSAP timeline; the screen has none, so a
// stand-in timeline hands back the driver's draw and the screen calls it with the clock.
import "./jb_puppet.js";
import type { Puppet, PuppetSaid } from "../api/client";

interface PuppetSpec {
  key: string;
  mouth: Puppet["mouth"];
  motion: Puppet["motion"];
  seed: number;
  duration: number;
  lines: {
    start: number;
    dur: number;
    cues: [number, number, string][];
    gestures?: [number, string][];
  }[];
}

interface Driver {
  mount(tl: unknown, spec: PuppetSpec): { draw(t: number): void };
}

declare global {
  interface Window {
    JBPuppet?: Driver;
  }
}

const TIMELINE = { duration: () => 1, fromTo: () => undefined };

/** Mount `puppet`, already inlined, and return a draw for any time in seconds; a `said` line
 *  makes it talk from 0 to its length, and without one it idles (blinks and bob). */
export function mountPuppet(
  puppet: Puppet,
  key: string,
  said: PuppetSaid | null,
): ((t: number) => void) | null {
  const driver = window.JBPuppet;
  if (!driver) return null;
  const lines = said
    ? [
        {
          start: 0,
          dur: said.duration_s,
          cues: said.cues.map((c) => [c.start, c.end, c.value] as [number, number, string]),
          gestures: (said.gestures ?? []).map((g) => [g.start, g.gesture] as [number, string]),
        },
      ]
    : [];
  try {
    return driver.mount(TIMELINE, {
      key,
      mouth: puppet.mouth,
      motion: puppet.motion,
      seed: puppet.seed,
      duration: said ? said.duration_s : 1,
      lines,
    }).draw;
  } catch {
    // A rig the driver cannot find its parts in still shows, just without moving.
    return null;
  }
}

/** `svg`, fenced on the box under `from`, with every id and reference under `to` instead.
 *  The box writes a part's id only as `id="<key>-…"` and refers to one only as
 *  `url(#<key>-…)` or `href="#<key>-…"`, with any other text escaped, so these three forms
 *  and the root's id are the whole of it. */
export function rekey(svg: string, from: string, to: string): string {
  return svg
    .replaceAll(`id="${from}-`, `id="${to}-`)
    .replaceAll(`url(#${from}-`, `url(#${to}-`)
    .replaceAll(`href="#${from}-`, `href="#${to}-`)
    .replace(`id="${from}"`, `id="${to}"`);
}

let made = 0;

/** A key no other drawing on the page has, for a stage that may share the page with another
 *  of the same puppet. */
export function freshKey(key: string): string {
  made += 1;
  return `${key}c${made}`;
}
