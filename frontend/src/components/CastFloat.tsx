// The floating cast button (owner's pick, docs/mocks/cast-float/): while anything of the box's
// is on a TV, a round button floats top right on every screen, under the tucked timer bell when
// a chat has one. A cast belongs to the house, not to the chat that started it, so it shows
// everywhere. A tap drops a panel with one row per TV, a Stop for each, and the TV's volume
// (the set's own, so it works under a YouTube video in the TV's app too). A row whose cast
// has a player (a video, a track, a camera) also opens a remote under it: where it is, play
// and pause, a jump back and ahead, and mute (owner, 2026-12-24). The button drags to another
// spot, and dropped on the delete target it stops every cast (owner, 2026-12-26).

import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { type CastControlOp, type CastNow, api, castFrameUrl } from "../api/client";
import { fromWords, showing, stopsByCast, tvsWords, whenWords } from "../castNow";
import { useForeground } from "../visibility";
import {
  CastIcon,
  ChevronDownIcon,
  ChevronUpIcon,
  JumpAheadIcon,
  JumpBackIcon,
  MinusIcon,
  MutedIcon,
  PauseSolidIcon,
  PlaySolidIcon,
  PlusIcon,
  RepeatIcon,
  SpeakerIcon,
  StopIcon,
} from "./icons";
import { useSnapFloat } from "./snapFloat";

/** Where the button was dragged to, kept across reloads. */
const SPOT_KEY = "jb.floatSpot.cast";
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
  /** When `rows` was read: a playing video's place moves on from it. */
  const [readAt, setReadAt] = useState(() => Date.now());
  const [remotes, setRemotes] = useState<ReadonlySet<string>>(new Set());
  const foreground = useForeground();
  const buttonRef = useRef<HTMLButtonElement>(null);

  const load = useCallback(async () => {
    try {
      const next = await api.castNow();
      setRows(next);
      const at = Date.now();
      setNow(at);
      setReadAt(at);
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

  const snap = useSnapFloat(buttonRef, {
    storageKey: SPOT_KEY,
    shown: visible.length > 0,
    deleteLabel: visible.length > 1 ? "Let go to stop all casts" : "Let go to stop the cast",
    onDelete: () => {
      close();
      void stop(stopsByCast(visible));
    },
  });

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
        {...snap.bind}
      >
        <CastIcon size={19} />
        <span className="cast-float-live" aria-hidden="true" />
        {visible.length > 1 ? (
          <span className="cast-float-badge" aria-hidden="true">
            {visible.length}
          </span>
        ) : null}
      </button>
      {snap.tray}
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
                        {r.on_screen === "lost" ? "The box restarted and lost track of it · " : ""}
                        {whenWords(r, now)}
                      </div>
                    </div>
                    {busy || !hasPlayer(r) ? null : (
                      <button
                        type="button"
                        className="cast-float-remote-toggle"
                        aria-label={`Remote for ${r.tv_name}`}
                        aria-expanded={remotes.has(key(r))}
                        aria-controls={remoteId(r)}
                        onClick={() =>
                          setRemotes((s) => {
                            const next = new Set(s);
                            if (!next.delete(key(r))) next.add(key(r));
                            return next;
                          })
                        }
                      >
                        {remotes.has(key(r)) ? (
                          <ChevronUpIcon size={14} />
                        ) : (
                          <ChevronDownIcon size={14} />
                        )}
                        Remote
                      </button>
                    )}
                    {busy ? null : (
                      <button
                        type="button"
                        className="cast-float-stop"
                        aria-label={`${r.on_screen === "lost" ? "Dismiss" : "Stop"} ${r.title} on ${r.tv_name}`}
                        onClick={() => void stop(new Map([[r.notice_id, [r.tv_id]]]))}
                      >
                        <StopIcon size={12} />
                        {/* A lost cast can't be taken down from here, only off this list. */}
                        {r.on_screen === "lost" ? "Dismiss" : "Stop"}
                      </button>
                    )}
                    {/* None while the TV can't be read, or our cast isn't on it: the volume
                        is then somebody else's. */}
                    {busy || r.volume == null ? null : <Volume row={r} />}
                    {!busy && hasPlayer(r) && remotes.has(key(r)) ? (
                      <Remote id={remoteId(r)} row={r} readAt={readAt} now={now} onDone={load} />
                    ) : null}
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

/** How far the remote's jumps go, back and ahead. */
const JUMP_BACK_S = 10;
const JUMP_AHEAD_S = 30;
const REMOTE_WHY: Record<string, string> = {
  not_ours: "That cast is no longer on the TV",
  cant_pause: "This can't be paused",
  cant_seek: "This can't be moved through",
  fixed: "Only the TV's remote mutes it",
  busy: "The TV is busy starting a cast; try again",
  no_answer: "The TV didn't answer; try again",
  refused: "The TV's player turned it down",
  cant_loop: "Only a YouTube video can loop",
};

/** The keys that move a range input: a scrub commits on these, not on Tab or Shift. */
const SCRUB_KEYS = new Set([
  "ArrowLeft",
  "ArrowRight",
  "ArrowUp",
  "ArrowDown",
  "Home",
  "End",
  "PageUp",
  "PageDown",
]);
/** Arrow presses close together are one seek. */
const SCRUB_KEY_MS = 400;
/** Within this much of live reads LIVE: live playback always trails a little, and a gap
 *  smaller than one jump ahead is one that jump couldn't close anyway. */
const LIVE_MARGIN_S = JUMP_AHEAD_S;

/** "40 s behind", "59 min behind", "2 h 5 min behind". */
function behindWords(seconds: number): string {
  const whole = Math.max(0, Math.round(seconds));
  if (whole < 60) return `${whole} s behind`;
  const h = Math.floor(whole / 3600);
  const m = Math.floor((whole % 3600) / 60);
  return h ? `${h} h${m ? ` ${m} min` : ""} behind` : `${m} min behind`;
}

function hasPlayer(r: CastNow): boolean {
  const state = r.player_state ?? "";
  return ["PLAYING", "PAUSED", "BUFFERING"].includes(state) && (!!r.can_pause || !!r.can_seek);
}

function clock(seconds: number): string {
  const whole = Math.max(0, Math.floor(seconds));
  const h = Math.floor(whole / 3600);
  const m = Math.floor((whole % 3600) / 60);
  const s = String(whole % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`;
}

/** The remote for one TV's cast: where it is (a scrub bar when it can be moved through), play
 *  and pause, back 10 s and ahead 30 s, mute, and loop for a YouTube video. A live stream says LIVE, or how far behind
 *  live it is with a tap back to live, and its bar spans only what it can rewind. Each press
 *  waits for the TV and then reads the TV's state again; a playing video's place runs on
 *  between reads. */
function Remote({
  id,
  row,
  readAt,
  now,
  onDone,
}: {
  id: string;
  row: CastNow;
  readAt: number;
  now: number;
  onDone: () => Promise<void>;
}): ReactNode {
  const [scrub, setScrub] = useState<number | null>(null);
  const [sending, setSending] = useState(false);
  const [note, setNote] = useState("");
  useEffect(() => {
    if (!note) return;
    const id = window.setTimeout(() => setNote(""), VOLUME_NOTE_MS);
    return () => window.clearTimeout(id);
  }, [note]);
  const playing = row.player_state === "PLAYING";
  const duration = row.duration ?? null;
  const since = Math.max(0, (now - readAt) / 1000);
  const ran = playing ? since : 0;
  // A live stream's duration is no end (the YouTube app's stays where it was at load):
  // its end is live, which runs on whether this TV plays or not.
  const liveEnd = row.live && row.live_end != null ? row.live_end + since : null;
  const live = liveEnd !== null;
  const liveStart = liveEnd === null ? null : (row.live_start ?? row.live_end ?? 0) + since;
  const at =
    row.position === null || row.position === undefined
      ? null
      : Math.min(liveEnd ?? duration ?? Number.POSITIVE_INFINITY, row.position + ran);
  const seekable = !live && !!row.can_seek && duration !== null && at !== null;
  const liveSeekable =
    liveEnd !== null && !!row.can_seek && at !== null && liveEnd > (liveStart ?? liveEnd);
  const behind = liveEnd !== null && at !== null ? liveEnd - (scrub ?? at) : 0;
  const caughtUp = behind < LIVE_MARGIN_S;

  const keyTimer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(keyTimer.current), []);

  // Set before the state is: a drag's pointerup and its mouseup or touchend come as two
  // events, and the second must find the first already sending.
  const inFlight = useRef(false);
  const press = async (op: CastControlOp, seconds?: number) => {
    if (inFlight.current) return;
    inFlight.current = true;
    setSending(true);
    try {
      const out = await api.castControl(row.notice_id, row.tv_id, op, seconds);
      setNote(out.done ? "" : (REMOTE_WHY[out.why] ?? "The TV didn't take it"));
      await onDone();
    } catch {
      setNote("Couldn't reach the box; try again");
    } finally {
      inFlight.current = false;
      setSending(false);
      setScrub(null);
    }
  };
  // A live stream's place is hours of media time in, past what a seek may name, so it is
  // moved by how far instead.
  const goTo = (to: number) => void (live ? press("jump", to - (at ?? to)) : press("seek", to));
  const letGo = () => {
    window.clearTimeout(keyTimer.current);
    if (scrub !== null) goTo(scrub);
  };
  const keyed = (e: { key: string; currentTarget: HTMLInputElement }) => {
    if (!SCRUB_KEYS.has(e.key)) return;
    const to = Number(e.currentTarget.value);
    window.clearTimeout(keyTimer.current);
    keyTimer.current = window.setTimeout(() => goTo(to), SCRUB_KEY_MS);
  };
  // Held inside the bar: a live stream paused past its window is still somewhere.
  const bar = (min: number, max: number) => (
    <input
      type="range"
      min={Math.floor(min)}
      max={Math.floor(max)}
      value={Math.floor(Math.min(max, Math.max(min, scrub ?? at ?? 0)))}
      aria-label={`Where ${row.title} is on ${row.tv_name}`}
      onChange={(e) => setScrub(Number(e.target.value))}
      onPointerUp={letGo}
      onPointerCancel={letGo}
      onTouchEnd={letGo}
      onMouseUp={letGo}
      onKeyUp={keyed}
      onBlur={letGo}
    />
  );
  const livePill = <span className="cast-float-live-pill">LIVE</span>;

  return (
    <fieldset id={id} className="cast-float-remote" aria-label={`${row.tv_name} remote`}>
      {seekable ? (
        <div className="cast-float-scrub">
          <span>{clock(scrub ?? at ?? 0)}</span>
          {bar(0, duration ?? 0)}
          <span>{clock(duration ?? 0)}</span>
        </div>
      ) : liveSeekable ? (
        <div className="cast-float-scrub">
          {bar(liveStart ?? 0, liveEnd ?? 0)}
          {caughtUp ? (
            livePill
          ) : (
            <button
              type="button"
              className="cast-float-behind"
              aria-label={`${behindWords(behind)} live: jump to live on ${row.tv_name}`}
              disabled={sending}
              onClick={() => void press("jump", Math.ceil(behind) + LIVE_MARGIN_S)}
            >
              {behindWords(behind)}
            </button>
          )}
        </div>
      ) : at !== null && (live || !duration) ? (
        <div className="cast-float-scrub-live">
          {livePill}
          {playing ? null : <span>Paused</span>}
        </div>
      ) : null}
      <div className="cast-float-keys">
        {seekable || liveSeekable ? (
          <button
            type="button"
            aria-label={`Back ${JUMP_BACK_S} seconds on ${row.tv_name}`}
            disabled={sending}
            onClick={() => void press("jump", -JUMP_BACK_S)}
          >
            <JumpBackIcon size={18} />
            <span className="cast-float-key-n">{JUMP_BACK_S}</span>
          </button>
        ) : null}
        {row.can_pause || !playing ? (
          <button
            type="button"
            className="cast-float-key-main"
            aria-label={`${playing ? "Pause" : "Play"} ${row.title} on ${row.tv_name}`}
            disabled={sending}
            onClick={() => void press(playing ? "pause" : "play")}
          >
            {playing ? <PauseSolidIcon size={20} /> : <PlaySolidIcon size={20} />}
          </button>
        ) : null}
        {seekable || liveSeekable ? (
          <button
            type="button"
            aria-label={`Ahead ${JUMP_AHEAD_S} seconds on ${row.tv_name}`}
            disabled={sending || (liveSeekable && caughtUp)}
            onClick={() => void press("jump", JUMP_AHEAD_S)}
          >
            <JumpAheadIcon size={18} />
            <span className="cast-float-key-n">{JUMP_AHEAD_S}</span>
          </button>
        ) : null}
        {row.volume_fixed ? null : (
          <button
            type="button"
            aria-label={`${row.muted ? "Unmute" : "Mute"} ${row.tv_name}`}
            aria-pressed={!!row.muted}
            disabled={sending}
            onClick={() => void press(row.muted ? "unmute" : "mute")}
          >
            {row.muted ? <MutedIcon size={18} /> : <SpeakerIcon size={18} />}
          </button>
        )}
        {row.can_loop ? (
          <button
            type="button"
            className={row.loop ? "cast-float-key-on" : undefined}
            aria-label={`Loop ${row.title} on ${row.tv_name}`}
            aria-pressed={!!row.loop}
            disabled={sending}
            onClick={() => void press(row.loop ? "unloop" : "loop")}
          >
            <RepeatIcon size={18} />
          </button>
        ) : null}
      </div>
      {note ? <div className="cast-float-vol-why">{note}</div> : null}
    </fieldset>
  );
}

function remoteId(r: CastNow): string {
  return `cast-remote-${key(r).replace(/[^A-Za-z0-9_-]/g, "-")}`;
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
