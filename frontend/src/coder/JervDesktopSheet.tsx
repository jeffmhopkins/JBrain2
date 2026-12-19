// Jerv's desktop, opened from the chat with the owner already in control (owner, 2026-12-19:
// "an easy way for me to take control of the browser with one click from the chat"). The
// same viewer as the Coder session's Desktop tab (`DesktopPane`), over the chat in a portal,
// so signing in to a site Jerv opened is one tap rather than Coder → the session → Desktop
// → Take control. Which session is Jerv's is read when it opens, never carried by the card.

import { type ReactNode, useCallback, useContext, useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { ShareModeContext } from "../agent/shareMode";
import { api } from "../api/client";
import { useBackLayer } from "../backLayers";
import { DesktopPane } from "./DesktopPane";
import "../screens/coder.css";

type Target = { kind: "loading" } | { kind: "live"; sid: string } | { kind: "none"; note: string };

function noteFor(state: string | undefined): string {
  if (state === "creating") return "Jerv's desktop is still starting. Try again in a moment.";
  return "Jerv's desktop isn't running. Ask Jerv to start its desktop.";
}

export function JervDesktopSheet({ onClose }: { onClose: () => void }): ReactNode {
  const [target, setTarget] = useState<Target>({ kind: "loading" });
  // Bumped when the viewer says the session stopped: read again which one is Jerv's.
  const [read, setRead] = useState(0);

  // biome-ignore lint/correctness/useExhaustiveDependencies: read is the re-read trigger
  useEffect(() => {
    let live = true;
    api.coderJervDesktop().then(
      ({ sid, session }) => {
        if (!live) return;
        if (sid === null || session === null) {
          setTarget({ kind: "none", note: "Jerv has no desktop yet. Ask Jerv to start one." });
        } else if (session.state !== "running" || !session.desktop) {
          setTarget({ kind: "none", note: noteFor(session.state) });
        } else {
          setTarget({ kind: "live", sid });
        }
      },
      (err: unknown) => {
        if (!live) return;
        setTarget({
          kind: "none",
          note: err instanceof Error ? err.message : "Jerv's desktop could not be read.",
        });
      },
    );
    return () => {
      live = false;
    };
  }, [read]);

  useBackLayer(onClose);
  useEffect(() => {
    // Captured and stopped: the button also sits on cards inside other layers (the Artifacts
    // panel, the Lightbox), and one Escape must close this sheet, not that layer too.
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.stopImmediatePropagation();
      onClose();
    };
    window.addEventListener("keydown", onKey, true);
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", onKey, true);
      document.body.style.overflow = previousOverflow;
    };
  }, [onClose]);

  const onNotRunning = useCallback(() => setRead((n) => n + 1), []);

  return createPortal(
    // biome-ignore lint/a11y/useSemanticElements: a portal overlay like the Lightbox, not a native <dialog>
    <div className="jerv-desktop-sheet" role="dialog" aria-modal="true" aria-label="Jerv's desktop">
      <div className="jerv-desktop-head">
        <span className="jerv-desktop-title">Jerv's desktop</span>
        <button type="button" className="coder-btn" onClick={onClose}>
          Done
        </button>
      </div>
      {target.kind === "live" ? (
        <DesktopPane sid={target.sid} onNotRunning={onNotRunning} startInControl />
      ) : (
        <div className="coder-term-note">
          <p>{target.kind === "loading" ? "Opening Jerv's desktop…" : target.note}</p>
        </div>
      )}
    </div>,
    document.body,
  );
}

/** The chat's one-tap way onto Jerv's desktop: a turn that used its browser, and a
 * screenshot of it, carry this. A shared chat's visitor has no desktop to take. */
export function TakeControlButton({ className = "" }: { className?: string }): ReactNode {
  const shared = useContext(ShareModeContext);
  const [open, setOpen] = useState(false);
  const close = useCallback(() => setOpen(false), []);
  if (shared) return null;
  return (
    <>
      <button
        type="button"
        className={`jerv-take-control ${className}`.trim()}
        onClick={() => setOpen(true)}
      >
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M4 4l7 17 2.5-7L21 11.5z" />
        </svg>
        Take control
      </button>
      {open && <JervDesktopSheet onClose={close} />}
    </>
  );
}
