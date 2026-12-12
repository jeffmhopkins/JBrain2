// The interactive terminal both code surfaces share: jcode's session and the Coder session.
// They differ only in where the shell's socket is and the shape of its resize frame, so
// those are props and the xterm lifecycle and the mobile key row live here once.

import "@xterm/xterm/css/xterm.css";
import { type MouseEvent, useEffect, useRef, useState } from "react";
import {
  type Modifier,
  type ResizeEncoder,
  type SpecialKey,
  type TerminalHandle,
  attachTerminal,
  guardMobileInput,
  jcodeResize,
} from "./terminal";

// The bottom helper row for the interactive terminal: keys a soft keyboard can't send on
// its own (Esc, Tab, arrows) plus sticky Ctrl/Alt/Shift that fold the next keystroke — so
// Shift then Tab sends the back-tab, Ctrl/Alt/Shift then an arrow the modified cursor key.
// Shown only on touch devices (a physical keyboard sends these directly) via CSS. The keys
// use onMouseDown→preventDefault so tapping never blurs the terminal — the soft keyboard
// stays up and the modifier applies to the very next keystroke.
function TerminalKeys({
  mod,
  onKey,
  onMod,
}: {
  mod: Modifier | null;
  onKey: (key: SpecialKey) => void;
  onMod: (mod: Modifier) => void;
}) {
  const keep = (e: MouseEvent) => e.preventDefault();
  const MODS: { id: Modifier; label: string }[] = [
    { id: "ctrl", label: "ctrl" },
    { id: "alt", label: "alt" },
    { id: "shift", label: "shift" },
  ];
  const ARROWS: { key: SpecialKey; label: string; glyph: string }[] = [
    { key: "left", label: "Left", glyph: "←" },
    { key: "up", label: "Up", glyph: "↑" },
    { key: "down", label: "Down", glyph: "↓" },
    { key: "right", label: "Right", glyph: "→" },
  ];
  return (
    <div className="jcode-keys" role="toolbar" aria-label="Terminal keys">
      <button type="button" className="jcode-key" onMouseDown={keep} onClick={() => onKey("esc")}>
        esc
      </button>
      <button type="button" className="jcode-key" onMouseDown={keep} onClick={() => onKey("tab")}>
        tab
      </button>
      {MODS.map((m) => (
        <button
          key={m.id}
          type="button"
          className={`jcode-key${mod === m.id ? " on" : ""}`}
          aria-pressed={mod === m.id}
          onMouseDown={keep}
          onClick={() => onMod(m.id)}
        >
          {m.label}
        </button>
      ))}
      {ARROWS.map((a) => (
        <button
          key={a.key}
          type="button"
          className="jcode-key"
          aria-label={a.label}
          onMouseDown={keep}
          onClick={() => onKey(a.key)}
        >
          {a.glyph}
        </button>
      ))}
    </div>
  );
}

// A real shell over xterm.js and a WebSocket. xterm is dynamically imported so it (and its
// CSS) only load when used, and so tests can mock it without the canvas renderer touching
// jsdom. The WS pump + resize wiring lives in terminal.ts; this owns the xterm lifecycle and
// the mobile key row. A host keeps it mounted across tab switches (hidden with CSS, not
// unmounted) so flipping away and back keeps the SAME shell — `visible` lets it re-fit when
// shown again. `onClosed` fires when the socket closes while still mounted (a shell exit, a
// server pause, a refusal close code) — NOT on our own unmount, which sets `disposed` first.
export function TerminalPane({
  url,
  visible,
  onClosed,
  encodeResize = jcodeResize,
}: {
  url: string;
  visible: boolean;
  onClosed?: (code: number) => void;
  encodeResize?: ResizeEncoder;
}) {
  const host = useRef<HTMLDivElement>(null);
  const handle = useRef<TerminalHandle | null>(null);
  const fitRef = useRef<{ fit: () => void } | null>(null);
  const termRef = useRef<{ focus: () => void } | null>(null);
  const onClosedRef = useRef(onClosed);
  onClosedRef.current = onClosed;
  const encodeRef = useRef(encodeResize);
  encodeRef.current = encodeResize;
  // The armed soft-keyboard modifier, mirrored into state so the key row can highlight it
  // (the handle owns the source of truth and reports changes — including auto-clear after a
  // key is folded — back through onModifierChange).
  const [mod, setMod] = useState<Modifier | null>(null);
  useEffect(() => {
    const el = host.current;
    if (!el) return;
    let disposed = false;
    let cleanup = () => {};
    void (async () => {
      const [{ Terminal }, { FitAddon }] = await Promise.all([
        import("@xterm/xterm"),
        import("@xterm/addon-fit"),
      ]);
      if (disposed || !host.current) return;
      const term = new Terminal({
        fontSize: 8,
        fontFamily: "ui-monospace, Menlo, Consolas, monospace",
        cursorBlink: true,
        theme: { background: "#0b0b0c", foreground: "#e6e6e6" },
      });
      const fit = new FitAddon();
      fitRef.current = fit;
      termRef.current = term;
      term.loadAddon(fit);
      term.open(el);
      fit.fit();
      // Neutralize the mobile OS's text substitution on xterm's helper textarea (iOS's
      // double-space→". " shortcut and autocorrect duplicate the whole line otherwise).
      const ta = el.querySelector<HTMLTextAreaElement>("textarea.xterm-helper-textarea");
      const unguard = ta ? guardMobileInput(ta) : () => {};
      const ws = new WebSocket(url);
      const h = attachTerminal(term, ws, setMod, (size) => encodeRef.current(size));
      handle.current = h;
      // The fit above ran before the socket opened, and a resize sent then is dropped, so
      // the shell would keep its default size until the next resize: send it on open.
      ws.onopen = () => {
        ws.send(encodeRef.current({ cols: term.cols, rows: term.rows }));
      };
      ws.onclose = (ev: CloseEvent) => {
        if (!disposed) {
          term.write("\r\n\x1b[2m— session ended —\x1b[0m\r\n");
          onClosedRef.current?.(ev?.code ?? 1000);
        }
      };
      // Refit on the panel's ACTUAL size, not just window resizes. A share-link recipient
      // on desktop gets a full-width screen (.jcode-screen--wide), but the window never
      // resizes after load — so a mount-time fit that measured before the wide layout
      // settled would leave the terminal frozen at a narrow mobile column, the rest of the
      // panel bare background. Observing the host refits the moment its real width lands
      // (the observer fires on first observe) and on every later change, filling the panel.
      const ro = new ResizeObserver(() => fit.fit());
      ro.observe(el);
      term.focus();
      cleanup = () => {
        ro.disconnect();
        unguard();
        h.detach();
        handle.current = null;
        fitRef.current = null;
        termRef.current = null;
        ws.close();
        term.dispose();
      };
    })();
    return () => {
      disposed = true;
      cleanup();
    };
  }, [url]);

  // Re-fit + refocus when the terminal becomes visible again (switching back from another
  // tab). While hidden the host is display:none, so a window resize in the meantime couldn't
  // lay the terminal out; refit on show so the PTY's winsize matches the panel again.
  useEffect(() => {
    if (visible) {
      fitRef.current?.fit();
      termRef.current?.focus();
    }
  }, [visible]);

  // Tapping a modifier toggles it (tap again to disarm); a control key sends straight through.
  const toggleMod = (m: Modifier) => handle.current?.setModifier(mod === m ? null : m);
  const sendKey = (key: SpecialKey) => handle.current?.sendKey(key);

  return (
    <>
      <div className="jcode-cli" ref={host} />
      <TerminalKeys mod={mod} onKey={sendKey} onMod={toggleMod} />
    </>
  );
}
