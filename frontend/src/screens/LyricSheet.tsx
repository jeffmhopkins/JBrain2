// The lyric check under a sung track's player (docs/mocks/lyric-check, the owner's pick A
// "Lyric sheet", 2026-12-15): a Lyrics chip that says how many lines the render sang, and opens
// the timed lyric sheet. The sheet follows the playhead line by line, shows a changed line with
// what was heard under it and a skipped line struck through in amber, and seeks on a tap. The
// chat card and the Music launcher's result and playback panes share it.
//
// The check runs on the box after the render (music/lyric_checker.py, about a minute for three
// minutes of music), so a fresh track's chip starts as "Checking lyrics" and polls until done.

import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import {
  ApiError,
  type GeneratedMusicOut,
  type LyricCheck,
  type LyricLine,
  api,
} from "../api/client";
import {
  AlertTriangleIcon,
  CheckIcon,
  ChevronDownIcon,
  DiceIcon,
  MicIcon,
  RefreshIcon,
} from "../components/icons";
import { type TrackPlayer, fmtTime } from "./MusicPlayer";

const POLL_MS = 3000;
// About ten minutes: past any check of an 8 min track on the box's CPU.
const MAX_POLLS = 200;
// A line counts as playing a little before it starts and a little after it ends, so the
// highlight doesn't flicker off in the breath between two lines.
const LEAD_MS = 300;
const TAIL_MS = 600;
const HAND_SCROLL_MS = 4000;

/** Whether the lyrics sing anything: a tag-only or blank text is an instrumental. */
export function singsWords(lyrics: string): boolean {
  return lyrics.split("\n").some((l) => {
    const line = l.trim();
    return line !== "" && !/^\[[^\]]*\]$/.test(line) && /[\p{L}\p{N}]/u.test(line);
  });
}

/** The lyric check of one track: fetched once, polled while it runs, re-run on request. A
 *  failed read while a check runs keeps the last state and tries again on the next tick; one
 *  that outlasts every poll reads as failed, so Check again is offered rather than a spinner
 *  that never stops. */
export function useLyricCheck(
  trackId: string,
  wanted: boolean,
): { check: LyricCheck | null; recheck: () => void } {
  const [check, setShown] = useState<LyricCheck | null>(null);
  const [round, setRound] = useState(0);
  const shownFor = useRef("");
  // What is shown, for the error path to read without an updater that has side effects.
  const latest = useRef<LyricCheck | null>(null);
  const setCheck = useCallback((next: LyricCheck | null) => {
    latest.current = next;
    setShown(next);
  }, []);

  // biome-ignore lint/correctness/useExhaustiveDependencies: a new `round` is a re-check to poll
  useEffect(() => {
    // A new track starts blank; a re-check of the same one keeps its chip while it reads.
    if (shownFor.current !== trackId) {
      shownFor.current = trackId;
      setCheck(null);
    }
    if (!trackId || !wanted) return;
    let stale = false;
    let polls = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const again = (): void => {
      polls += 1;
      if (polls < MAX_POLLS) timer = setTimeout(read, POLL_MS);
      else setCheck({ version: 1, state: "failed", error: "The check is taking too long." });
    };
    const read = (): void => {
      api.getMusicLyrics(trackId).then(
        (found) => {
          if (stale) return;
          setCheck(found);
          if (found.state === "running") again();
        },
        (err: unknown) => {
          if (stale) return;
          if (err instanceof ApiError && err.status === 404) {
            setCheck(null);
            return;
          }
          // A blip mid-check, or before the first answer: keep what is shown and ask again.
          const shown = latest.current;
          if (shown === null || shown.state === "running") again();
        },
      );
    };
    read();
    return () => {
      stale = true;
      if (timer) clearTimeout(timer);
    };
  }, [trackId, wanted, round, setCheck]);

  const recheck = useCallback(() => {
    if (!trackId) return;
    setCheck({ version: 1, state: "running" });
    api.checkMusicLyrics(trackId).then(
      () => setRound((r) => r + 1),
      (err: unknown) =>
        setCheck({
          version: 1,
          state: "failed",
          error:
            err instanceof ApiError && err.message ? err.message : "The check couldn't be started.",
        }),
    );
  }, [trackId, setCheck]);

  return { check, recheck };
}

export function counts(lines: LyricLine[]): { skipped: number; percent: number } {
  const skipped = lines.filter((l) => l.status === "skipped").length;
  const percent = lines.length ? Math.round(((lines.length - skipped) / lines.length) * 100) : 100;
  return { skipped, percent };
}

/** The line playing at `ms`, if any: one sung at that moment, else the nearest whose padding
 * covers it, so back-to-back lines hand over at the real start, not after the tail. */
export function lineAt(lines: LyricLine[], ms: number): LyricLine | undefined {
  const timed = lines.filter((l) => l.start_ms !== null && l.end_ms !== null);
  const sung = timed.find((l) => ms >= (l.start_ms ?? 0) && ms <= (l.end_ms ?? 0));
  if (sung) return sung;
  let near: LyricLine | undefined;
  for (const l of timed) {
    if (ms >= (l.start_ms ?? 0) - LEAD_MS && ms <= (l.end_ms ?? 0) + TAIL_MS) near = l;
  }
  return near;
}

/** Whether a track gets a lyric check: a sung track, never a loop. */
export function wantsLyricCheck(track: GeneratedMusicOut): boolean {
  return track.loopBars === null && singsWords(track.lyrics);
}

export function LyricCheckPanel({
  track,
  player,
  onNewSeed,
  lyric,
  startOpen = false,
}: {
  track: GeneratedMusicOut;
  player: TrackPlayer;
  /** Render the same song again with a new seed; the launcher has it, the chat card doesn't. */
  onNewSeed?: () => void;
  /** A check the caller already holds (the chat card reads it for its lyric window), so the
   *  panel doesn't fetch and poll the same check a second time. */
  lyric?: { check: LyricCheck | null; recheck: () => void };
  startOpen?: boolean;
}): ReactNode {
  const wanted = wantsLyricCheck(track);
  const own = useLyricCheck(track.id, wanted && !lyric);
  const { check, recheck } = lyric ?? own;
  const [open, setOpen] = useState(startOpen);
  const sheetRef = useRef<HTMLDivElement>(null);
  // When the owner last scrolled the sheet by hand: following the playhead waits a while after.
  const handScrolled = useRef(0);
  const lines = check?.lines ?? [];
  const playingHere = player.now.id === track.id;
  const now = playingHere ? lineAt(lines, player.now.t * 1000) : undefined;

  // Keep the playing line in view while the sheet is open, without scrolling the chat.
  const nowN = now?.n;
  useEffect(() => {
    if (!open || nowN === undefined || Date.now() - handScrolled.current < HAND_SCROLL_MS) return;
    const box = sheetRef.current;
    const row = box?.querySelector<HTMLElement>(`[data-line="${nowN}"]`);
    if (!box || !row) return;
    const top = row.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop;
    if (top < box.scrollTop || top + row.offsetHeight > box.scrollTop + box.clientHeight) {
      box.scrollTop = Math.max(0, top - box.clientHeight / 3);
    }
  }, [open, nowN]);

  if (!wanted || !check || check.state === "none") return null;

  if (check.state === "running") {
    return (
      <div className="lyc">
        <output className="lyc-pill">
          <span className="lyc-spin" aria-hidden="true" /> Checking lyrics
        </output>
      </div>
    );
  }

  if (check.state === "failed") {
    return (
      <div className="lyc">
        <div className="lyc-row">
          <output className="lyc-pill">
            <MicIcon size={14} /> Lyrics not checked
          </output>
          <button type="button" className="lyc-again" onClick={recheck}>
            <RefreshIcon size={14} /> Check again
          </button>
        </div>
        {check.error && <p className="lyc-why">{check.error}</p>}
      </div>
    );
  }

  const { skipped, percent } = counts(lines);
  let section = "";
  return (
    <div className="lyc">
      <button
        type="button"
        className={`lyc-pill ${skipped ? "warn" : "ok"}`}
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        {skipped ? <AlertTriangleIcon size={14} /> : <CheckIcon size={14} />}
        <span>
          Lyrics {percent}%{skipped ? ` · ${skipped} skipped` : ""}
        </span>
        <span className={`lyc-caret${open ? " open" : ""}`}>
          <ChevronDownIcon size={14} />
        </span>
      </button>
      {open && (
        <>
          <div
            className="lyc-sheet"
            ref={sheetRef}
            onWheel={() => {
              handScrolled.current = Date.now();
            }}
            onTouchStart={() => {
              handScrolled.current = Date.now();
            }}
          >
            {lines.map((l) => {
              const head = l.section && l.section !== section ? l.section : "";
              section = l.section || section;
              const at = l.start_ms;
              const cls = l.status === "skipped" ? " skip" : l.status === "changed" ? " chg" : "";
              return (
                <div key={l.n}>
                  {head && <div className="lyc-sec">{head}</div>}
                  <button
                    type="button"
                    data-line={l.n}
                    className={`lyc-line${cls}${nowN === l.n ? " now" : ""}`}
                    disabled={at === null}
                    aria-current={nowN === l.n ? "true" : undefined}
                    onClick={() => at !== null && player.seek(track, at / 1000)}
                  >
                    <span className="lyc-tm">{at === null ? "–" : fmtTime(at / 1000)}</span>
                    <span className="lyc-tx">
                      <span className="lyc-words">{l.text}</span>
                      {l.status !== "sung" && <span className="lyc-tag">{l.status}</span>}
                      {l.status === "changed" && l.heard && (
                        <span className="lyc-heard">heard: “{l.heard}”</span>
                      )}
                    </span>
                  </button>
                </div>
              );
            })}
          </div>
          {skipped > 0 && (
            <div className="lyc-retry">
              <AlertTriangleIcon size={14} />
              <span>
                {skipped === 1 ? "1 line wasn't sung" : `${skipped} lines weren't sung`}
                {onNewSeed ? "" : ". Ask jerv for another take."}
              </span>
              {onNewSeed && (
                <button type="button" className="lyc-again" onClick={onNewSeed}>
                  <DiceIcon size={14} /> New seed
                </button>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}

// Each line of the window is one fixed-height row (.lyw-line's height in styles.css), so the
// scroll is a whole-row translate.
const WINDOW_ROW_PX = 30;

/** The chat card's lyric window (owner's pick G2, 2026-12-15): three timed lines, the one
 *  being sung in the middle and larger, rolling up as the song plays. Skipped lines never
 *  sounded, so they stay out of it; the whole window is one button that opens the sheet. */
export function LyricWindow({
  track,
  player,
  lines,
  onOpen,
}: {
  track: GeneratedMusicOut;
  player: TrackPlayer;
  lines: LyricLine[];
  onOpen: () => void;
}): ReactNode {
  const timed = lines.filter((l) => l.start_ms !== null);
  if (!timed.length) return null;
  const playingHere = player.now.id === track.id;
  const ms = playingHere ? player.now.t * 1000 : -1;
  let at = -1;
  if (playingHere) {
    timed.forEach((l, i) => {
      if (ms >= (l.start_ms ?? 0) - LEAD_MS) at = i;
    });
  }
  // Before the first line the window rests on it, unlit, so the opening words are what shows.
  const shift = Math.max(at, 0) * WINDOW_ROW_PX;
  const now = timed[at];
  return (
    <button
      type="button"
      className="lyw"
      onClick={onOpen}
      aria-label={now ? `Lyrics: ${now.text}. Open the lyric sheet` : "Open the lyric sheet"}
    >
      <span
        className="lyw-track"
        aria-hidden="true"
        style={{ transform: `translateY(-${shift}px)` }}
      >
        <span className="lyw-line" />
        {timed.map((l, i) => (
          <span key={l.n} className={`lyw-line${i === at ? " now" : ""}`}>
            {l.text}
          </span>
        ))}
      </span>
    </button>
  );
}
