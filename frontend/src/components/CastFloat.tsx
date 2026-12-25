// The floating cast button (owner's pick, docs/mocks/cast-float/): while anything of the box's
// is on a TV, a round button floats top right on every screen, under the tucked timer bell when
// a chat has one. A cast belongs to the house, not to the chat that started it, so it shows
// everywhere. A tap drops a panel with one row per TV, a Stop for each, and the TV's volume
// (the set's own, so it works under a YouTube video in the TV's app too).

import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { type CastNow, api, castFrameUrl } from "../api/client";
import { fromWords, showing, stopsByCast, tvsWords, whenWords } from "../castNow";
import { useForeground } from "../visibility";
import { CastIcon, ChevronUpIcon, MinusIcon, PlusIcon, SpeakerIcon, StopIcon } from "./icons";

/** Nothing casting: a cast started elsewhere (a chat, a rule) shows within this. */
const IDLE_POLL_MS = 15_000;
/** Something up: how soon a cast that ended on its own leaves the button. */
const SHOWING_POLL_MS = 8_000;
/** The panel open: the owner is watching it, so a Stop shows its result quickly. */
const OPEN_POLL_MS = 3_000;
/** A second tap on Stop all within this confirms it. */
const CONFIRM_MS = 4_000;
/** How far one tap of − or + moves a TV's volume. */
const VOLUME_STEP = 5;
/** How long a level asked for is shown over a TV reading that doesn't match it. */
const VOLUME_HOLD_MS = 6_000;
/** How long a refused change's reason stays under the slider. */
const VOLUME_NOTE_MS = 8_000;
/** Said under the slider when the TV didn't take a change. */
const VOLUME_WHY: Record<string, string> = {
  fixed: "Only the TV's remote changes its volume",
  busy: "The TV is busy starting a cast; try again",
  no_answer: "The TV didn't answer; try again",
  not_ours: "That cast is no longer on the TV",
};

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
                    {busy ? null : <Volume row={r} />}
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

/** The TV's volume: a slider sent when it is let go, and − / + for a step at a time. The TV's
 *  own reading lags a change (and a set may round it to its own steps), so the level asked for
 *  is shown until the reading matches it or a few seconds pass, then the TV's reading again. */
function Volume({ row }: { row: CastNow }): ReactNode {
  const [drag, setDrag] = useState<number | null>(null);
  const [asked, setAsked] = useState<number | null>(null);
  const [note, setNote] = useState("");
  const [sending, setSending] = useState(false);
  const read = row.volume ?? null;
  useEffect(() => {
    if (asked !== null && read === asked) setAsked(null);
  }, [read, asked]);
  useEffect(() => {
    if (asked === null || sending) return;
    const id = window.setTimeout(() => setAsked(null), VOLUME_HOLD_MS);
    return () => window.clearTimeout(id);
  }, [asked, sending]);
  useEffect(() => {
    if (!note) return;
    const id = window.setTimeout(() => setNote(""), VOLUME_NOTE_MS);
    return () => window.clearTimeout(id);
  }, [note]);
  if (read === null) return null;
  const level = drag ?? asked ?? read;
  const fixed = row.volume_fixed === true;

  const send = async (to: number) => {
    const next = Math.max(0, Math.min(100, Math.round(to)));
    setDrag(null);
    if (sending || next === (asked ?? read)) return;
    setAsked(next);
    setSending(true);
    try {
      const out = await api.castVolume(row.notice_id, row.tv_id, next);
      if (out.set) {
        setNote("");
      } else {
        setNote(VOLUME_WHY[out.why] ?? "The volume wasn't changed");
        setAsked(null);
      }
    } catch {
      setNote("Couldn't reach the box; try again");
      setAsked(null);
    } finally {
      setSending(false);
    }
  };
  // A drag that ends any way but a release (a touch turned scroll, focus moving off) still
  // sends where it was left, so the slider never sits at a level the TV was never told.
  const settle = () => {
    if (drag !== null) void send(drag);
  };

  const name = `${row.tv_name} volume`;
  return (
    <div className="cast-float-vol">
      <SpeakerIcon size={15} />
      {fixed ? (
        <span className="cast-float-vol-note">Volume {read} · only the TV's remote changes it</span>
      ) : (
        <>
          <button
            type="button"
            className="cast-float-vol-step"
            aria-label={`Turn ${row.tv_name} down`}
            disabled={sending || level <= 0}
            onClick={() => void send(level - VOLUME_STEP)}
          >
            <MinusIcon size={14} />
          </button>
          <input
            type="range"
            min={0}
            max={100}
            value={level}
            aria-label={name}
            disabled={sending}
            onChange={(e) => setDrag(Number(e.target.value))}
            onPointerUp={(e) => void send(Number(e.currentTarget.value))}
            onPointerCancel={settle}
            onBlur={settle}
            onKeyUp={(e) => void send(Number(e.currentTarget.value))}
          />
          <button
            type="button"
            className="cast-float-vol-step"
            aria-label={`Turn ${row.tv_name} up`}
            disabled={sending || level >= 100}
            onClick={() => void send(level + VOLUME_STEP)}
          >
            <PlusIcon size={14} />
          </button>
          <span className="cast-float-vol-n" aria-live="polite">
            {level}
          </span>
        </>
      )}
      {note ? <div className="cast-float-vol-why">{note}</div> : null}
    </div>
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
