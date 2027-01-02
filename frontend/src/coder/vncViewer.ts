// The desktop viewer inside its sandboxed, opaque-origin frame (coder-vnc.html;
// CODER_SESSIONS_PLAN C6b). It dials the api's viewer socket, redeems its one-time ticket as
// the first message, then hands the socket to noVNC. View-only until the tab says the owner
// took control. The sandbox's clipboard is never read (no `clipboard` listener), and a
// server that asks for credentials is dropped: x11vnc runs without a password, so one that
// asks is not ours. On a touch screen the touches are this frame's own (vncTouch.ts): noVNC
// never sees them, and gets plain mouse events at the pointer instead.

import type RFB from "@novnc/novnc";
import { type ViewerEvent, parseViewerCommand, parseViewerHash } from "./vncMessages";
import { type DeskLayout, type DeskSurface, type Pt, TouchDesk } from "./vncTouch";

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
  const desk = mountTouch(win, target, tell);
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
    if ("control" in command) {
      // Giving back lets go of a held button first: noVNC sends nothing once view-only,
      // and the sandbox would keep it down under the agent's own clicks.
      if (!command.control) desk.setControl(false);
      rfb.viewOnly = !command.control;
      if (command.control) {
        desk.setControl(true);
        rfb.focus();
      }
    } else if ("mode" in command) desk.setMode(command.mode);
    else if ("click" in command) desk.click(command.click);
    else if ("hold" in command) desk.hold(command.hold);
    else if ("fit" in command) desk.fit();
    else if (!rfb.viewOnly) rfb.sendKey(command.key, null);
  });
}

const MINIMAP_W = 96;
const MINIMAP_MS = 300;
// noVNC's notch (rfb.js WHEEL_STEP).
const WHEEL_STEP = 50;
const POINTER_SVG =
  '<svg width="18" height="26" viewBox="0 0 18 26"><path d="M1 1v21l5.5-5.2 3.6 8 3.2-1.4-3.5-7.8H17z" ' +
  'fill="#fff" stroke="#111" stroke-width="1.5" stroke-linejoin="round"/></svg>';

/** The pointer, the minimap and the touch listeners, over noVNC's screen. */
function mountTouch(win: Window, target: HTMLElement, tell: (e: ViewerEvent) => void): TouchDesk {
  const doc = target.ownerDocument;
  const layer = doc.createElement("div");
  layer.className = "touch-layer";
  const pointer = doc.createElement("div");
  pointer.className = "touch-pointer";
  pointer.innerHTML = POINTER_SVG;
  pointer.hidden = true;
  const mini = doc.createElement("canvas");
  mini.className = "touch-minimap";
  mini.hidden = true;
  layer.append(mini, pointer);
  doc.body?.append(layer);

  let view = { z: 1, tx: 0, ty: 0 };
  let lastLevel = 1;
  let miniTimer: ReturnType<typeof setInterval> | null = null;
  const canvasOf = () => target.querySelector("canvas");

  const layout = (): DeskLayout | null => {
    const c = canvasOf();
    if (c === null || c.width === 0) return null;
    const r = c.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) return null;
    const t = target.getBoundingClientRect();
    return {
      boxW: target.clientWidth,
      boxH: target.clientHeight,
      canvasX: (r.left - t.left) / view.z,
      canvasY: (r.top - t.top) / view.z,
      canvasW: r.width / view.z,
      canvasH: r.height / view.z,
      fbW: c.width,
      fbH: c.height,
    };
  };

  // noVNC reads a mouse event's spot against the canvas's on-screen box but divides by its
  // own fit scale only, so under this frame's zoom the event carries the unzoomed offset.
  const client = (c: HTMLCanvasElement, x: number, y: number) => {
    const r = c.getBoundingClientRect();
    const s = r.width / view.z / c.width;
    return { clientX: r.left + x * s, clientY: r.top + y * s };
  };

  const drawMini = () => {
    const l = layout();
    const c = canvasOf();
    const ctx = mini.getContext("2d");
    if (l === null || c === null || !ctx) return;
    const k = MINIMAP_W / l.boxW;
    mini.width = MINIMAP_W;
    mini.height = Math.round(l.boxH * k);
    ctx.fillStyle = "#0e0f11";
    ctx.fillRect(0, 0, mini.width, mini.height);
    ctx.drawImage(c, l.canvasX * k, l.canvasY * k, l.canvasW * k, l.canvasH * k);
    ctx.strokeStyle = "#7fa7c9";
    ctx.lineWidth = 1.5;
    ctx.strokeRect(
      (-view.tx / view.z) * k,
      (-view.ty / view.z) * k,
      (l.boxW / view.z) * k,
      (l.boxH / view.z) * k,
    );
  };

  const surface: DeskSurface = {
    layout,
    setView(z, tx, ty) {
      view = { z, tx, ty };
      target.style.transformOrigin = "0 0";
      target.style.transform = z === 1 ? "" : `translate(${tx}px, ${ty}px) scale(${z})`;
      const zoomed = z > 1.01;
      mini.hidden = !zoomed;
      if (zoomed) {
        drawMini();
        miniTimer ??= setInterval(drawMini, MINIMAP_MS);
      } else if (miniTimer !== null) {
        clearInterval(miniTimer);
        miniTimer = null;
      }
    },
    mouse(kind, x, y, buttons, button) {
      const c = canvasOf();
      if (c === null) return;
      c.dispatchEvent(
        new MouseEvent(kind, {
          ...client(c, x, y),
          buttons,
          button,
          bubbles: true,
          cancelable: true,
        }),
      );
    },
    wheel(x, y, dy, buttons) {
      const c = canvasOf();
      if (c === null) return;
      // noVNC turns one wheel event into at most one notch, so a flick is sent as several.
      let left = dy;
      while (Math.abs(left) > 0.5) {
        const step = Math.sign(left) * Math.min(WHEEL_STEP, Math.abs(left));
        left -= step;
        c.dispatchEvent(
          new WheelEvent("wheel", {
            ...client(c, x, y),
            deltaY: step,
            deltaMode: 0,
            buttons,
            bubbles: true,
            cancelable: true,
          }),
        );
      }
    },
    pointer(at) {
      pointer.hidden = at === null;
      doc.body?.classList.toggle("touch-pointing", at !== null);
      if (at !== null) pointer.style.transform = `translate(${at.x}px, ${at.y}px)`;
    },
    zoomed(level) {
      if (level === lastLevel) return;
      lastLevel = level;
      tell({ kind: "zoom", level });
    },
    now: () => win.performance?.now() ?? Date.now(),
    after(ms, fn) {
      const id = setTimeout(fn, ms);
      return () => clearTimeout(id);
    },
  };
  const desk = new TouchDesk(surface);

  const pts = (list: TouchList): Pt[] =>
    Array.from(list, (t) => ({ id: t.identifier, x: t.clientX, y: t.clientY }));
  let onMini = false;
  const inMini = (p: Pt) => {
    if (mini.hidden) return false;
    const r = mini.getBoundingClientRect();
    return p.x >= r.left && p.x <= r.right && p.y >= r.top && p.y <= r.bottom;
  };
  const panFromMini = (p: Pt) => {
    const r = mini.getBoundingClientRect();
    const l = layout();
    if (l === null || r.width === 0) return;
    const k = l.boxW / r.width;
    desk.centerOn((p.x - r.left) * k, (p.y - r.top) * k);
  };
  const onTouch = (e: TouchEvent) => {
    // The frame's own: noVNC's gesture handler and the browser's page zoom see none of it.
    e.preventDefault();
    e.stopPropagation();
    const active = pts(e.touches);
    const first = active[0];
    if (e.type === "touchstart" && active.length === 1 && first && inMini(first)) onMini = true;
    if (onMini) {
      if (first && e.type !== "touchend" && e.type !== "touchcancel") panFromMini(first);
      if (active.length === 0) onMini = false;
      return;
    }
    if (e.type === "touchstart") desk.down(active);
    else if (e.type === "touchmove") desk.move(active);
    else desk.up(active, e.type === "touchcancel");
  };
  const opts = { capture: true, passive: false };
  for (const type of ["touchstart", "touchmove", "touchend", "touchcancel"]) {
    win.addEventListener(type, onTouch as EventListener, opts);
  }
  // A real mouse goes straight to noVNC, which knows nothing of this zoom.
  win.addEventListener(
    "mousemove",
    (e) => {
      if (e.isTrusted && view.z > 1) desk.fit();
    },
    { capture: true },
  );
  win.addEventListener("resize", () => desk.resized());
  return desk;
}
