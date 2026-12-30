// The public widget-share entry: when the PWA is opened at /widget/s/{token} (a copied share
// link), this, not the full owner app, mounts. It shows the one library widget the link names:
// its title, its line of description and its picture, with when the picture was drawn. Opening
// the page asks the box to redraw it (the box does so at most every two minutes), and the page
// asks again every two minutes while it is on screen, so a countdown stays close to current.
// The visitor can't change its inputs, see its code or sources, or reach anything else.

import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { researchLabel } from "../agent/researchLabel";
import { parseWidgetSharePath } from "../agent/widgetShare";
import { ApiError, type SharedWidget, api, sharedWidgetPictureUrl } from "../api/client";
import { LinkIcon, LockIcon } from "../components/icons";

type State =
  | { phase: "loading" }
  | { phase: "gone" }
  | { phase: "error" }
  | { phase: "widget"; widget: SharedWidget };

// The box's own floor between redraws; asking more often than this only returns the same picture.
export const REDRAW_EVERY_MS = 120_000;

function drawnAt(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

export function WidgetShareApp(): ReactNode {
  const token = parseWidgetSharePath();
  const [state, setState] = useState<State>({ phase: "loading" });
  const [drawing, setDrawing] = useState(false);
  // Each run of the effect owns its own flag, so a StrictMode remount (or a new token) never
  // lets the first run's answers land after its cleanup.
  const active = useRef<{ on: boolean }>({ on: false });

  const redraw = useCallback(async () => {
    const run = active.current;
    if (!token || !run.on) return;
    setDrawing(true);
    try {
      const widget = await api.redrawWidgetShare(token);
      if (run.on) setState({ phase: "widget", widget });
    } catch (err) {
      if (run.on && err instanceof ApiError && err.status === 404) setState({ phase: "gone" });
      // Anything else (a rate limit, a dropped connection) keeps the picture already shown.
    } finally {
      if (run.on) setDrawing(false);
    }
  }, [token]);

  useEffect(() => {
    const run = { on: true };
    active.current = run;
    if (!token) {
      setState({ phase: "gone" });
      return;
    }
    void (async () => {
      try {
        const widget = await api.widgetShareView(token);
        if (!run.on) return;
        setState({ phase: "widget", widget });
        void redraw();
      } catch (err) {
        if (!run.on) return;
        setState({ phase: err instanceof ApiError && err.status === 404 ? "gone" : "error" });
      }
    })();
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void redraw();
    }, REDRAW_EVERY_MS);
    // A visitor coming back to the tab gets a current picture without waiting out the timer.
    const back = (): void => {
      if (document.visibilityState === "visible") void redraw();
    };
    document.addEventListener("visibilitychange", back);
    return () => {
      run.on = false;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", back);
    };
  }, [token, redraw]);

  if (state.phase === "loading") {
    return (
      <main className="cs-page">
        <p className="cs-empty" aria-live="polite">
          Loading…
        </p>
      </main>
    );
  }
  if (state.phase === "gone" || state.phase === "error") {
    const gone = state.phase === "gone";
    return (
      <main className="cs-page">
        <div className="cs-gone">
          <span className="cs-gone-disc" aria-hidden="true">
            <LinkIcon size={24} />
          </span>
          <h1 className="cs-gone-ttl">
            {gone ? "This link no longer works" : "Couldn’t load this widget"}
          </h1>
          <p className="cs-gone-sub">
            {gone
              ? "The owner stopped sharing this widget. Ask them for a new link if you still need it."
              : "Check your connection and reload the page."}
          </p>
        </div>
      </main>
    );
  }

  const { widget } = state;
  return (
    <main className="cs-page ws-page">
      <header className="cs-band">
        <div className="cs-kick">
          <LinkIcon size={14} /> Shared widget
        </div>
        <h1 className="cs-title">{widget.title}</h1>
        <div className="cs-who" aria-live="polite">
          {drawing ? (
            <span>Redrawing…</span>
          ) : widget.drawn_at ? (
            <span>Drawn {drawnAt(widget.drawn_at)}</span>
          ) : null}
        </div>
      </header>
      <div className="ws-body" style={{ maxWidth: widget.width + 28 }}>
        <div className="ws-pic">
          {widget.has_picture && token ? (
            <img
              src={sharedWidgetPictureUrl(token, widget.drawn_at)}
              alt={
                widget.drawn_at
                  ? `${widget.title}, drawn ${drawnAt(widget.drawn_at)}`
                  : widget.title
              }
            />
          ) : (
            <div className="wg-none">No picture yet</div>
          )}
        </div>
        {widget.research && <p className="ws-research">{researchLabel(widget.research)}</p>}
        {widget.description && <p className="ws-dsc">{widget.description}</p>}
      </div>
      <footer className="cs-foot">
        <LockIcon size={15} />
        <span>
          Shared from{" "}
          <b className="cs-wordmark">
            JBrain<span>.</span>
          </b>{" "}
          by its owner. You can see this widget; you can’t change it or see anything else in their
          account.
        </span>
      </footer>
    </main>
  );
}
