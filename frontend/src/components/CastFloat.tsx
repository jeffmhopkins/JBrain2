// The floating cast button (owner's pick, docs/mocks/cast-float/): while anything of the box's
// is on a TV, a round button floats top right on every screen, under the tucked timer bell when
// a chat has one. A cast belongs to the house, not to the chat that started it, so it shows
// everywhere. A tap drops a panel with one row per TV and a Stop for each.

import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { type CastNow, api, castFrameUrl } from "../api/client";
import { fromWords, showing, stopsByCast, tvsWords, whenWords } from "../castNow";
import { useForeground } from "../visibility";
import { CastIcon, ChevronUpIcon, StopIcon } from "./icons";

/** Nothing casting: a cast started elsewhere (a chat, a rule) shows within this. */
const IDLE_POLL_MS = 15_000;
/** Something up: how soon a cast that ended on its own leaves the button. */
const SHOWING_POLL_MS = 8_000;
/** The panel open: the owner is watching it, so a Stop shows its result quickly. */
const OPEN_POLL_MS = 3_000;
/** A second tap on Stop all within this confirms it. */
const CONFIRM_MS = 4_000;

export function CastFloat(): ReactNode {
  const [rows, setRows] = useState<CastNow[]>([]);
  const [open, setOpen] = useState(false);
  const [stopping, setStopping] = useState<ReadonlySet<string>>(new Set());
  const [confirmAll, setConfirmAll] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const foreground = useForeground();
  const buttonRef = useRef<HTMLButtonElement>(null);

  const load = useCallback(async () => {
    try {
      const next = await api.castNow();
      setRows(next);
      setNow(Date.now());
      // A row that is gone is no longer stopping; one still listed keeps its "Stopping…".
      setStopping((s) => new Set([...s].filter((k) => next.some((r) => key(r) === k))));
    } catch {
      // The box away or the sidecar down: keep what was shown until the next read.
    }
  }, []);

  const visible = showing(rows, now);
  // The last cast ended with the panel open: the panel goes with the button.
  useEffect(() => {
    if (visible.length === 0) setOpen(false);
  }, [visible.length]);
  const delay = open ? OPEN_POLL_MS : visible.length ? SHOWING_POLL_MS : IDLE_POLL_MS;
  useEffect(() => {
    if (!foreground) return;
    void load();
    const id = window.setInterval(() => void load(), delay);
    return () => window.clearInterval(id);
  }, [foreground, delay, load]);

  // The countdowns tick between reads while the panel is open.
  useEffect(() => {
    if (!open) return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [open]);

  useEffect(() => {
    if (!confirmAll) return;
    const id = window.setTimeout(() => setConfirmAll(false), CONFIRM_MS);
    return () => window.clearTimeout(id);
  }, [confirmAll]);

  const close = useCallback(() => {
    setOpen(false);
    setConfirmAll(false);
    buttonRef.current?.focus();
  }, []);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") close();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, close]);

  const stop = async (stops: Map<string, string[]>) => {
    const keys = [...stops].flatMap(([id, tvs]) => tvs.map((tv) => `${id}:${tv}`));
    setStopping((s) => new Set([...s, ...keys]));
    const out = await Promise.allSettled([...stops].map(([id, tvs]) => api.castStop(id, tvs)));
    // A stop that never reached the box gives the row its Stop back to try again.
    const failed = [...stops]
      .filter((_, i) => out[i]?.status === "rejected")
      .flatMap(([id, tvs]) => tvs.map((tv) => `${id}:${tv}`));
    if (failed.length) setStopping((s) => new Set([...s].filter((k) => !failed.includes(k))));
    await load();
  };

  if (visible.length === 0) return null;

  const tvs = tvsWords(visible.length);
  return (
    <>
      <button
        ref={buttonRef}
        type="button"
        className="cast-float"
        aria-label={`Casting to ${tvs}: show what's on`}
        aria-expanded={open}
        onClick={() => (open ? close() : setOpen(true))}
      >
        <CastIcon size={19} />
        <span className="cast-float-live" aria-hidden="true" />
        {visible.length > 1 ? (
          <span className="cast-float-badge" aria-hidden="true">
            {visible.length}
          </span>
        ) : null}
      </button>
      {open ? (
        <>
          {/* biome-ignore lint/a11y/useKeyWithClickEvents: scrim tap is a pointer enhancement; Escape is the keyboard path. */}
          <div className="cast-float-scrim" role="presentation" onClick={close} />
          <section className="cast-float-panel" aria-label="What's on the TVs">
            <header className="cast-float-head">
              <CastIcon size={16} />
              <b>Casting to {tvs}</b>
              <button type="button" className="cast-float-close" aria-label="Close" onClick={close}>
                <ChevronUpIcon size={16} />
              </button>
            </header>
            <ul className="cast-float-rows">
              {visible.map((r) => {
                const busy = stopping.has(key(r));
                return (
                  <li key={key(r)} className={`cast-float-row${busy ? " stopping" : ""}`}>
                    <Thumb row={r} />
                    <div className="cast-float-words">
                      <div className="cast-float-t1">{r.title}</div>
                      <div className="cast-float-t2">
                        {r.tv_name} · {busy ? "stopping…" : fromWords(r)}
                      </div>
                      <div className="cast-float-t3">
                        {r.on_screen === "unknown" ? "Can't reach the TV right now · " : ""}
                        {whenWords(r, now)}
                      </div>
                    </div>
                    {busy ? null : (
                      <button
                        type="button"
                        className="cast-float-stop"
                        aria-label={`Stop ${r.title} on ${r.tv_name}`}
                        onClick={() => void stop(new Map([[r.notice_id, [r.tv_id]]]))}
                      >
                        <StopIcon size={12} />
                        Stop
                      </button>
                    )}
                  </li>
                );
              })}
            </ul>
            {visible.length > 1 ? (
              <footer className="cast-float-foot">
                <span>Every TV, wherever it was cast from</span>
                <button
                  type="button"
                  className="cast-float-all"
                  onClick={() => {
                    if (!confirmAll) {
                      setConfirmAll(true);
                      return;
                    }
                    setConfirmAll(false);
                    void stop(stopsByCast(visible));
                  }}
                >
                  {confirmAll ? "Tap again to stop all" : "Stop all"}
                </button>
              </footer>
            ) : null}
          </section>
        </>
      ) : null}
    </>
  );
}

function key(r: CastNow): string {
  return `${r.notice_id}:${r.tv_id}`;
}

/** The frame the TV was cast (a YouTube video's poster, a camera's still), else the icon. */
function Thumb({ row }: { row: CastNow }): ReactNode {
  const [failed, setFailed] = useState(false);
  return (
    <span className="cast-float-thumb" aria-hidden="true">
      {failed ? (
        <CastIcon size={16} />
      ) : (
        <img src={castFrameUrl(row.notice_id)} alt="" onError={() => setFailed(true)} />
      )}
      {row.kind === "live" ? <span className="cast-float-tag">LIVE</span> : null}
    </span>
  );
}
