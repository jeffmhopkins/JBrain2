// The floating watch button (owner's pick, screens f1-f3 of docs/mocks/widgets/watch-layouts.html):
// while any widget watch is open on the box, a round button floats top right on every screen,
// the cast button's size, stacked under the timer bell and the cast button so none overlap. Its
// ring empties as the watch runs down; an eye sits in it. After a push it turns amber with a
// pulse and a badge until opened; red with "!" while any watch is failing; several watches share
// the one button with a count. A tap drops a panel with one row per watch: its widget's newest
// picture, title, time left and newest news, Pause or Resume, a tap-twice Stop, and Go to chat,
// which opens the chat at the turn that set the watch. It drags like the cast button.

import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { requestWatchJump } from "../agent/watchJump";
import {
  type Tone,
  leftFraction,
  newsLine,
  timeLeft,
  watchTitle,
  watchTone,
} from "../agent/watchWords";
import { ApiError, type BoxWatch, api, generatedImageSmallUrl } from "../api/client";
import { useForeground } from "../visibility";
import { ChevronUpIcon, EyeIcon, PauseSolidIcon } from "./icons";
import { useSnapFloat } from "./snapFloat";

/** Where the button was dragged to, kept across reloads. */
const SPOT_KEY = "jb.floatSpot.watch";
/** When the owner last opened the panel: a push after it lights the button. */
const SEEN_KEY = "jb.watchFloat.seen";
/** No watch open: a watch Dave sets in a chat shows within this. */
const IDLE_POLL_MS = 30_000;
/** A watch open: its ring and news move about this often. */
const SHOWING_POLL_MS = 15_000;
/** The panel open: a Pause or Stop shows its result quickly. */
const OPEN_POLL_MS = 4_000;
/** A second tap on Stop within this confirms it. */
const ARM_MS = 3_000;

function readSeen(): number {
  try {
    return Number(localStorage.getItem(SEEN_KEY)) || 0;
  } catch {
    return 0;
  }
}

function writeSeen(at: number): void {
  try {
    localStorage.setItem(SEEN_KEY, String(at));
  } catch {
    // Private mode or a full store: the button stays lit until the page reloads.
  }
}

/** The watches whose newest push came today and after the owner last looked: an older one
 *  lights nothing, as it colours no row (`watchTone`). */
export function unseenPushes(rows: readonly BoxWatch[], seen: number): BoxWatch[] {
  return rows.filter((w) => w.pushed_today && w.last_push_at && Date.parse(w.last_push_at) > seen);
}

/** The button's look: its tone, the glyph in the ring, how full the ring is, and its badge. */
export function floatLook(
  rows: readonly BoxWatch[],
  seen: number,
  now: number,
): { tone: Tone; glyph: "eye" | "bang" | "pause"; left: number; badge: number; fired: boolean } {
  const failing = rows.some((w) => w.failing);
  const fresh = unseenPushes(rows, seen).length;
  const running = rows.filter((w) => w.state === "watching");
  // The ring counts down the running watch that ends first.
  const soonest = [...(running.length ? running : rows)].sort(
    (a, b) => Date.parse(a.expires_at) - Date.parse(b.expires_at),
  )[0];
  const left = soonest ? leftFraction(soonest, now) : 0;
  if (failing) return { tone: "bad", glyph: "bang", left, badge: rows.length, fired: false };
  if (fresh) return { tone: "amb", glyph: "eye", left, badge: fresh, fired: true };
  if (running.length === 0)
    return { tone: "grey", glyph: "pause", left, badge: rows.length, fired: false };
  return { tone: "ok", glyph: "eye", left, badge: rows.length, fired: false };
}

/** A ring of `left` (0 to 1) around a glyph, as the mock draws it. */
export function Ring({
  left,
  tone,
  size,
  glyph,
}: {
  left: number;
  tone: Tone;
  size: number;
  glyph: "eye" | "bang" | "pause";
}): ReactNode {
  const r = size / 2 - 2.5;
  const c = 2 * Math.PI * r;
  return (
    <span className={`wf-ring ${tone}`} style={{ width: size, height: size }} aria-hidden="true">
      <svg viewBox={`0 0 ${size} ${size}`} width={size} height={size} aria-hidden="true">
        <circle className="wf-trk" cx={size / 2} cy={size / 2} r={r} />
        <circle
          className="wf-arc"
          cx={size / 2}
          cy={size / 2}
          r={r}
          strokeDasharray={c.toFixed(1)}
          strokeDashoffset={(c * (1 - left)).toFixed(1)}
          transform={`rotate(-90 ${size / 2} ${size / 2})`}
        />
      </svg>
      <span className="wf-glyph">
        {glyph === "eye" ? (
          <EyeIcon size={Math.round(size * 0.42)} />
        ) : glyph === "bang" ? (
          "!"
        ) : (
          <PauseSolidIcon size={Math.round(size * 0.36)} />
        )}
      </span>
    </span>
  );
}

export function WatchFloat({
  onOpenChat,
}: {
  onOpenChat: (sessionId: string, agent: string) => void;
}): ReactNode {
  const [rows, setRows] = useState<BoxWatch[]>([]);
  const [open, setOpen] = useState(false);
  const [seen, setSeen] = useState(readSeen);
  const [now, setNow] = useState(() => Date.now());
  const foreground = useForeground();
  const buttonRef = useRef<HTMLButtonElement>(null);

  const load = useCallback(async () => {
    try {
      const got = await api.boxWatches();
      setRows(got.watches);
      setNow(Date.now());
    } catch {
      // The box away: keep what was shown until the next read.
    }
  }, []);

  const shown = rows.length > 0;
  useEffect(() => {
    if (!shown) setOpen(false);
  }, [shown]);
  const delay = open ? OPEN_POLL_MS : shown ? SHOWING_POLL_MS : IDLE_POLL_MS;
  useEffect(() => {
    if (!foreground) return;
    void load();
    const id = window.setInterval(() => void load(), delay);
    return () => window.clearInterval(id);
  }, [foreground, delay, load]);

  const close = useCallback(() => {
    setOpen(false);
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

  const stopAll = async () => {
    await Promise.allSettled(rows.map((w) => api.changeWatch(w.id, "stop")));
    await load();
  };

  const snap = useSnapFloat(buttonRef, {
    storageKey: SPOT_KEY,
    shown,
    deleteLabel: rows.length > 1 ? "Let go to stop every watch" : "Let go to stop the watch",
    onDelete: () => {
      close();
      void stopAll();
    },
  });

  if (!shown) return null;

  const look = floatLook(rows, seen, now);
  const opened = () => {
    const at = Date.now();
    writeSeen(at);
    setSeen(at);
    setOpen(true);
  };
  const count = rows.length;
  const label = look.fired
    ? `A watch pushed: show ${count === 1 ? "the watch" : `the ${count} watches`}`
    : look.tone === "bad"
      ? `A watch is failing: show ${count === 1 ? "it" : `the ${count} watches`}`
      : `Watching ${count === 1 ? watchTitle(rows[0] as BoxWatch) : `${count} widgets`}: show`;
  return (
    <>
      <button
        ref={buttonRef}
        type="button"
        className={`watch-float ${look.tone}${look.fired ? " fired" : ""}`}
        aria-label={label}
        aria-expanded={open}
        onClick={() => (open ? close() : opened())}
        {...snap.bind}
      >
        <Ring left={look.left} tone={look.tone} size={40} glyph={look.glyph} />
        {look.fired || count > 1 ? (
          <span
            className={`watch-float-badge ${look.fired ? "amb" : look.tone}`}
            aria-hidden="true"
          >
            {look.badge}
          </span>
        ) : null}
      </button>
      {snap.tray}
      {open ? (
        <>
          {/* biome-ignore lint/a11y/useKeyWithClickEvents: scrim tap is a pointer enhancement; Escape is the keyboard path. */}
          <div className="cast-float-scrim" role="presentation" onClick={close} />
          <section className="cast-float-panel watch-float-panel" aria-label="Watches">
            <header className="cast-float-head">
              <EyeIcon size={16} />
              <b>
                Watching {count} {count === 1 ? "widget" : "widgets"}
              </b>
              <button type="button" className="cast-float-close" aria-label="Close" onClick={close}>
                <ChevronUpIcon size={16} />
              </button>
            </header>
            <ul className="cast-float-rows">
              {rows.map((w) => (
                <FloatRow
                  key={w.id}
                  watch={w}
                  now={now}
                  onChanged={load}
                  onGo={() => {
                    close();
                    requestWatchJump(w.session_id, w.id);
                    onOpenChat(w.session_id, w.agent);
                  }}
                />
              ))}
            </ul>
          </section>
        </>
      ) : null}
    </>
  );
}

function FloatRow({
  watch,
  now,
  onChanged,
  onGo,
}: {
  watch: BoxWatch;
  now: number;
  onChanged: () => Promise<void>;
  onGo: () => void;
}): ReactNode {
  const [busy, setBusy] = useState(false);
  const [armed, setArmed] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!armed) return;
    const t = window.setTimeout(() => setArmed(false), ARM_MS);
    return () => window.clearTimeout(t);
  }, [armed]);
  const name = watchTitle(watch);
  const tone = watchTone(watch);
  const news = newsLine(watch);
  const paused = watch.state === "paused";
  const act = async (verb: "pause" | "resume" | "stop") => {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await api.changeWatch(watch.id, verb);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn’t reach the box. Try again.");
    }
    setBusy(false);
    await onChanged();
  };
  return (
    <li className={`watch-float-row ${watch.state}`}>
      <span className="watch-float-pic" aria-hidden="true">
        {watch.image_id ? (
          <img src={generatedImageSmallUrl(watch.image_id, 640)} alt="" />
        ) : (
          <EyeIcon size={16} />
        )}
      </span>
      <div className="watch-float-words">
        <div className="watch-float-t">
          <b>{name}</b>
          <span className={`watch-float-left ${tone}`}>
            {paused ? "paused" : timeLeft(watch.expires_at, now)}
          </span>
        </div>
        <div className={`watch-float-news ${news.tone}`}>{news.text}</div>
        <div className="watch-float-acts">
          {watch.state === "watching" || paused ? (
            <button
              type="button"
              className="wr-btn"
              disabled={busy}
              aria-label={`${paused ? "Resume" : "Pause"} ${name}`}
              onClick={() => void act(paused ? "resume" : "pause")}
            >
              {paused ? "Resume" : "Pause"}
            </button>
          ) : null}
          <button
            type="button"
            className={`wr-btn stop${armed ? " armed" : ""}`}
            disabled={busy}
            aria-label={armed ? `Tap again to stop ${name}` : `Stop ${name}`}
            onClick={() => {
              if (!armed) {
                setArmed(true);
                return;
              }
              setArmed(false);
              void act("stop");
            }}
          >
            {armed ? "Tap again" : "Stop"}
          </button>
          <button type="button" className="wr-btn go" onClick={onGo}>
            Go to chat
          </button>
        </div>
        {error && (
          <p className="pc-error" role="alert">
            {error}
          </p>
        )}
      </div>
    </li>
  );
}
