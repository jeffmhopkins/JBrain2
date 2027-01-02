// The Desktop tab (CODER_SESSIONS_PLAN C6b): the session's desktop, live, in a sandboxed
// frame with an opaque origin (coder-vnc.html), because the viewer parses a stream the
// sandbox writes and must not run with the owner's origin. Each connect mints a one-time
// ticket the frame redeems; the frame says only "connected" and "closed", checked against
// a fixed shape, and this pane words them itself. View-only until Take control, unless the
// owner opened it from the chat's Take control (`startInControl`), where watching first is a
// second tap for nothing. On a phone the frame takes the touches (vncTouch.ts): pinch zooms,
// and one finger steers the pointer like a trackpad or, on the chip's Tap, clicks where it
// lands; the strip under the desktop clicks, holds the button for a drag, and types.

import { type KeyboardEvent, useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import {
  KEYSYM,
  type PointerMode,
  type ViewerCommand,
  keysymOf,
  parseViewerEvent,
  viewerSrc,
} from "./vncMessages";

// The api's viewer close codes (`vnc_bridge.py`).
const CLOSE_NO_TICKET = 4401;
const CLOSE_NOT_RUNNING = 4404;
const CLOSE_TOO_MANY = 4429;
// A frame that never reports (its script refused, a dead socket that never closed) would
// otherwise leave the pane on Connecting… with no way to retry.
export const CONNECT_TIMEOUT_MS = 20_000;

type Status = { kind: "connecting" } | { kind: "live" } | { kind: "closed"; note: string };

function closedNote(code: number): string {
  if (code === CLOSE_TOO_MANY) return "The desktop is already open in two places. Close one first.";
  if (code === CLOSE_NOT_RUNNING) return "The session is not running with the desktop.";
  if (code === CLOSE_NO_TICKET) return "The viewer could not sign in. Reconnect to try again.";
  return "The desktop view closed.";
}

export function DesktopPane({
  sid,
  onNotRunning,
  startInControl = false,
}: {
  sid: string;
  /** The api says the session is no longer running its desktop: re-read the row. */
  onNotRunning: () => void;
  /** Hand the owner control the moment the viewer connects. */
  startInControl?: boolean;
}) {
  const frame = useRef<HTMLIFrameElement>(null);
  const [src, setSrc] = useState<string | null>(null);
  const [status, setStatus] = useState<Status>({ kind: "connecting" });
  const [control, setControl] = useState(false);
  const [mode, setMode] = useState<PointerMode>("trackpad");
  const [held, setHeld] = useState(false);
  const [zoom, setZoom] = useState(1);
  const keys = useRef<HTMLTextAreaElement>(null);
  // What the keyboard box held after its last input: the next one is typed as the difference.
  const typed = useRef("");
  // Bumped by Reconnect: a fresh ticket and a fresh frame.
  const [attempt, setAttempt] = useState(0);

  // biome-ignore lint/correctness/useExhaustiveDependencies: attempt is the reconnect trigger
  useEffect(() => {
    let live = true;
    setSrc(null);
    setControl(false);
    setHeld(false);
    setZoom(1);
    typed.current = "";
    setStatus({ kind: "connecting" });
    api.coderVncTicket(sid).then(
      (ticket) => {
        if (live) setSrc(viewerSrc(sid, ticket));
      },
      (err: unknown) => {
        if (!live) return;
        setStatus({
          kind: "closed",
          note: err instanceof Error ? err.message : "The desktop could not be opened.",
        });
      },
    );
    return () => {
      live = false;
    };
  }, [sid, attempt]);

  // The frame's origin is opaque, so "*" is the only target there is; each command is a
  // fixed shape and the frame checks it came from this window.
  const send = useCallback((command: ViewerCommand) => {
    frame.current?.contentWindow?.postMessage(command, "*");
  }, []);
  const sendControl = useCallback(
    (next: boolean) => {
      setControl(next);
      setHeld(false);
      // The strip and its box unmount with control, not always with a blur to clear this.
      typed.current = "";
      send({ control: next });
    },
    [send],
  );

  const onMessage = useCallback(
    (e: MessageEvent) => {
      if (frame.current === null || e.source !== frame.current.contentWindow) return;
      const event = parseViewerEvent(e.data);
      if (event === null) return;
      if (event.kind === "zoom") {
        setZoom(event.level);
        return;
      }
      if (event.kind === "connected") {
        setStatus({ kind: "live" });
        if (mode !== "trackpad") send({ mode });
        if (startInControl) sendControl(true);
        return;
      }
      setStatus({ kind: "closed", note: closedNote(event.code) });
      setSrc(null);
      if (event.code === CLOSE_NOT_RUNNING) onNotRunning();
    },
    [onNotRunning, startInControl, sendControl, send, mode],
  );
  useEffect(() => {
    if (src === null || status.kind !== "connecting") return;
    const timer = setTimeout(() => {
      setStatus({ kind: "closed", note: "The desktop did not answer. Reconnect to try again." });
      setSrc(null);
    }, CONNECT_TIMEOUT_MS);
    return () => clearTimeout(timer);
  }, [src, status.kind]);
  useEffect(() => {
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [onMessage]);

  function toggleControl() {
    sendControl(!control);
  }

  function toggleMode() {
    const next = mode === "trackpad" ? "tap" : "trackpad";
    setMode(next);
    send({ mode: next });
  }

  function toggleHold() {
    setHeld(!held);
    send({ hold: !held });
  }

  // A phone's keyboard composes words and corrects them, so its keys are not reliable here:
  // the box's text is, and the change since the last input is what gets typed.
  function onKeysInput(value: string) {
    // By character, not UTF-16 unit: one emoji is one backspace on the desktop.
    const before = Array.from(typed.current);
    const after = Array.from(value);
    let same = 0;
    while (same < before.length && same < after.length && before[same] === after[same]) same++;
    for (let i = same; i < before.length; i++) send({ key: KEYSYM.backspace });
    for (const ch of after.slice(same)) {
      const keysym = keysymOf(ch);
      if (keysym !== null) send({ key: keysym });
    }
    typed.current = value;
  }

  function onKeysDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    const special: Record<string, number> = {
      Enter: KEYSYM.enter,
      Tab: KEYSYM.tab,
      Escape: KEYSYM.escape,
    };
    const keysym =
      special[e.key] ??
      (e.key === "Backspace" && typed.current === "" ? KEYSYM.backspace : undefined);
    if (keysym === undefined) return;
    e.preventDefault();
    send({ key: keysym });
    // Enter ends a line; what came before it is typed and needs no undoing.
    if (e.key === "Enter" && keys.current) {
      keys.current.value = "";
      typed.current = "";
    }
  }

  const live = status.kind === "live";
  return (
    <div className="coder-desktop">
      <div className="coder-desktop-bar">
        <span className="coder-desktop-status" aria-live="polite">
          {status.kind === "live"
            ? control
              ? "You have control"
              : "Watching"
            : status.kind === "connecting"
              ? "Connecting…"
              : "Closed"}
        </span>
        <button
          type="button"
          className="coder-btn"
          aria-pressed={control}
          disabled={status.kind !== "live"}
          onClick={toggleControl}
        >
          {control ? "Give back control" : "Take control"}
        </button>
      </div>
      {control && status.kind === "live" && (
        <p className="coder-desktop-warn">
          Your keys go to the sandbox's screen. Never type a password or secret there.
        </p>
      )}
      {status.kind === "closed" ? (
        <div className="coder-term-note">
          <p>{status.note}</p>
          <button type="button" className="coder-btn" onClick={() => setAttempt((n) => n + 1)}>
            Reconnect
          </button>
        </div>
      ) : (
        src !== null && (
          <div className="coder-desktop-stage">
            <iframe
              ref={frame}
              key={src}
              className="coder-desktop-frame"
              title="Session desktop"
              src={src}
              sandbox="allow-scripts"
              referrerPolicy="no-referrer"
            />
            {live && (control || zoom > 1) && (
              <div className="coder-desktop-chip">
                {control && (
                  <button
                    type="button"
                    aria-label={`Pointer: ${mode === "trackpad" ? "trackpad" : "tap to click"}`}
                    onClick={toggleMode}
                  >
                    {mode === "trackpad" ? "Trackpad" : "Tap"}
                  </button>
                )}
                {zoom > 1 && (
                  <button
                    type="button"
                    aria-label="Zoom to fit"
                    onClick={() => send({ fit: true })}
                  >
                    {`${zoom.toFixed(1).replace(/\.0$/, "")}× · Fit`}
                  </button>
                )}
              </div>
            )}
          </div>
        )
      )}
      {live && control && (
        <div className="coder-desktop-strip">
          <button type="button" className="coder-btn" onClick={() => send({ click: "left" })}>
            Left
          </button>
          <button type="button" className="coder-btn" onClick={() => send({ click: "right" })}>
            Right
          </button>
          <button type="button" className="coder-btn" aria-pressed={held} onClick={toggleHold}>
            {held ? "Let go" : "Hold · drag"}
          </button>
          <button type="button" className="coder-btn" onClick={() => keys.current?.focus()}>
            Keyboard
          </button>
          <textarea
            ref={keys}
            className="coder-desktop-keys"
            aria-label="Type on the desktop"
            autoCapitalize="off"
            autoComplete="off"
            autoCorrect="off"
            spellCheck={false}
            onChange={(e) => onKeysInput(e.target.value)}
            onKeyDown={onKeysDown}
            onBlur={(e) => {
              e.target.value = "";
              typed.current = "";
            }}
          />
        </div>
      )}
    </div>
  );
}
