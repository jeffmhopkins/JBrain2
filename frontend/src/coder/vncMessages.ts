// What the desktop viewer's frame (coder-vnc.html) and the Desktop tab say to each other
// over postMessage. The frame parses a stream the sandbox writes, so the tab believes
// nothing from it but these shapes, and shows only its own words for them.

export type ViewerEvent = { kind: "connected" } | { kind: "closed"; code: number };

export type ViewerCommand = { control: boolean };

export function parseViewerEvent(data: unknown): ViewerEvent | null {
  if (typeof data !== "object" || data === null) return null;
  const kind = (data as { kind?: unknown }).kind;
  if (kind === "connected") return { kind };
  const code = (data as { code?: unknown }).code;
  if (kind === "closed" && typeof code === "number" && Number.isInteger(code)) {
    return { kind, code };
  }
  return null;
}

export function parseViewerCommand(data: unknown): ViewerCommand | null {
  if (typeof data !== "object" || data === null) return null;
  const control = (data as { control?: unknown }).control;
  return typeof control === "boolean" ? { control } : null;
}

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
