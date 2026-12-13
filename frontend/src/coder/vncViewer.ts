// The desktop viewer inside its sandboxed, opaque-origin frame (coder-vnc.html;
// CODER_SESSIONS_PLAN C6b). It dials the api's viewer socket, redeems its one-time ticket as
// the first message, then hands the socket to noVNC. View-only until the tab says the owner
// took control. The sandbox's clipboard is never read (no `clipboard` listener), and a
// server that asks for credentials is dropped: x11vnc runs without a password, so one that
// asks is not ours.

import type RFB from "@novnc/novnc";
import { type ViewerEvent, parseViewerCommand, parseViewerHash } from "./vncMessages";

type RfbCtor = new (target: HTMLElement, channel: WebSocket) => RFB;

export interface ViewerEnv {
  win: Window;
  target: HTMLElement;
  Rfb: RfbCtor;
  socket: (url: string) => WebSocket;
}

// A frame whose fragment is unusable is told so with the api's own "no ticket" code.
const CLOSE_NO_TICKET = 4401;

export function startViewer(env: ViewerEnv): void {
  const { win, target } = env;
  const tell = (event: ViewerEvent) => win.parent.postMessage(event, "*");
  const found = parseViewerHash(win.location.hash);
  // The ticket is single-use, but it still need not sit in the frame's address. Some
  // engines refuse history edits in an opaque-origin document; the viewer runs regardless.
  try {
    win.history.replaceState(null, "", win.location.pathname);
  } catch {
    // Left in the fragment: redeemed by the time anyone could read it.
  }
  if (found === null) {
    tell({ kind: "closed", code: CLOSE_NO_TICKET });
    return;
  }
  const scheme = win.location.protocol === "https:" ? "wss" : "ws";
  const ws = env.socket(`${scheme}://${win.location.host}/api/coder/sessions/${found.sid}/vnc`);
  let rfb: RFB | null = null;
  ws.addEventListener("open", () => {
    ws.send(found.ticket);
    rfb = new env.Rfb(target, ws);
    rfb.viewOnly = true;
    rfb.scaleViewport = true;
    rfb.resizeSession = false;
    rfb.addEventListener("connect", () => tell({ kind: "connected" }));
    rfb.addEventListener("credentialsrequired", () => rfb?.disconnect());
  });
  ws.addEventListener("close", (e) => tell({ kind: "closed", code: e.code }));
  win.addEventListener("message", (e) => {
    if (e.source !== win.parent) return;
    const command = parseViewerCommand(e.data);
    if (command === null || rfb === null) return;
    rfb.viewOnly = !command.control;
    if (command.control) rfb.focus();
  });
}
