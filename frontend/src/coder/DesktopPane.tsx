// The Desktop tab (CODER_SESSIONS_PLAN C6b): the session's desktop, live, in a sandboxed
// frame with an opaque origin (coder-vnc.html), because the viewer parses a stream the
// sandbox writes and must not run with the owner's origin. Each connect mints a one-time
// ticket the frame redeems; the frame says only "connected" and "closed", checked against
// a fixed shape, and this pane words them itself. View-only until Take control, unless the
// owner opened it from the chat's Take control (`startInControl`), where watching first is a
// second tap for nothing.

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import { parseViewerEvent, viewerSrc } from "./vncMessages";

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
  // Bumped by Reconnect: a fresh ticket and a fresh frame.
  const [attempt, setAttempt] = useState(0);

  // biome-ignore lint/correctness/useExhaustiveDependencies: attempt is the reconnect trigger
  useEffect(() => {
    let live = true;
    setSrc(null);
    setControl(false);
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

  const sendControl = useCallback((next: boolean) => {
    setControl(next);
    // The frame's origin is opaque, so "*" is the only target there is; the command is a
    // boolean and the frame checks it came from this window.
    frame.current?.contentWindow?.postMessage({ control: next }, "*");
  }, []);

  const onMessage = useCallback(
    (e: MessageEvent) => {
      if (frame.current === null || e.source !== frame.current.contentWindow) return;
      const event = parseViewerEvent(e.data);
      if (event === null) return;
      if (event.kind === "connected") {
        setStatus({ kind: "live" });
        if (startInControl) sendControl(true);
        return;
      }
      setStatus({ kind: "closed", note: closedNote(event.code) });
      setSrc(null);
      if (event.code === CLOSE_NOT_RUNNING) onNotRunning();
    },
    [onNotRunning, startInControl, sendControl],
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
          <iframe
            ref={frame}
            key={src}
            className="coder-desktop-frame"
            title="Session desktop"
            src={src}
            sandbox="allow-scripts"
            referrerPolicy="no-referrer"
          />
        )
      )}
    </div>
  );
}
