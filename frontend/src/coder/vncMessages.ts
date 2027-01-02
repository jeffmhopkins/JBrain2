// What the desktop viewer's frame (coder-vnc.html) and the Desktop tab say to each other
// over postMessage. The frame parses a stream the sandbox writes, so the tab believes
// nothing from it but these shapes, and shows only its own words for them.

export type ViewerEvent =
  | { kind: "connected" }
  | { kind: "closed"; code: number }
  // How far the owner has pinched in, so the tab's chip can say "2×" or "Fit".
  | { kind: "zoom"; level: number };

export type PointerMode = "trackpad" | "tap";

export type ViewerCommand =
  | { control: boolean }
  | { mode: PointerMode }
  | { click: "left" | "right" }
  | { hold: boolean }
  | { fit: true }
  // One X keysym, pressed and released: the tab's own text box types through these.
  | { key: number };

export const MAX_ZOOM = 5;

export function parseViewerEvent(data: unknown): ViewerEvent | null {
  if (typeof data !== "object" || data === null) return null;
  const kind = (data as { kind?: unknown }).kind;
  if (kind === "connected") return { kind };
  const code = (data as { code?: unknown }).code;
  if (kind === "closed" && typeof code === "number" && Number.isInteger(code)) {
    return { kind, code };
  }
  const level = (data as { level?: unknown }).level;
  if (kind === "zoom" && typeof level === "number" && level >= 1 && level <= MAX_ZOOM) {
    return { kind, level };
  }
  return null;
}

export function parseViewerCommand(data: unknown): ViewerCommand | null {
  if (typeof data !== "object" || data === null) return null;
  const d = data as Record<string, unknown>;
  if (typeof d.control === "boolean") return { control: d.control };
  if (d.mode === "trackpad" || d.mode === "tap") return { mode: d.mode };
  if (d.click === "left" || d.click === "right") return { click: d.click };
  if (typeof d.hold === "boolean") return { hold: d.hold };
  if (d.fit === true) return { fit: true };
  if (typeof d.key === "number" && Number.isInteger(d.key) && d.key > 0 && d.key < 0x2000000) {
    return { key: d.key };
  }
  return null;
}

/** The X keysym that types one character: Latin-1 is its own code, the rest of Unicode
 * sits at 0x01000000 plus the code point (X11's rule, which x11vnc follows). */
export function keysymOf(ch: string): number | null {
  const cp = ch.codePointAt(0);
  if (cp === undefined) return null;
  if (ch === "\n") return KEYSYM.enter;
  if (ch === "\t") return KEYSYM.tab;
  if (cp < 0x20 || (cp >= 0x7f && cp < 0xa0)) return null;
  return cp < 0x100 ? cp : 0x01000000 + cp;
}

export const KEYSYM = { backspace: 0xff08, tab: 0xff09, enter: 0xff0d, escape: 0xff1b };

/** The frame's address: the session and its one-time ticket ride in the fragment, which
 * never leaves the browser. */
export function viewerSrc(sid: string, ticket: string): string {
  return `/coder-vnc.html#${new URLSearchParams({ sid, t: ticket }).toString()}`;
}

export function parseViewerHash(hash: string): { sid: string; ticket: string } | null {
  const params = new URLSearchParams(hash.replace(/^#/, ""));
  const sid = params.get("sid");
  const ticket = params.get("t");
  if (!sid || !ticket || !/^[a-z0-9]{11}$/.test(sid)) return null;
  return { sid, ticket };
}
