// The lyric check under a sung track's player (docs/mocks/lyric-check, the owner's pick A
// "Lyric sheet", 2026-12-15): a Lyrics chip that says how many lines the render sang, and opens
// the timed lyric sheet. The sheet follows the playhead line by line, shows a changed line with
// what was heard under it and a skipped line struck through in amber, and seeks on a tap. The
// chat card and the Music launcher's result and playback panes share it.
//
// The check runs on the box after the render (music/lyric_checker.py, about a minute for three
// minutes of music), so a fresh track's chip starts as "Checking lyrics" and polls until done.

import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { type GeneratedMusicOut, type LyricCheck, type LyricLine, api } from "../api/client";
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

/** Whether the lyrics sing anything: a tag-only or blank text is an instrumental. */
export function singsWords(lyrics: string): boolean {
  return lyrics.split("\n").some((l) => {
    const line = l.trim();
    return line !== "" && !/^\[[^\]]*\]$/.test(line) && /[\p{L}\p{N}]/u.test(line);
  });
}

/** The lyric check of one track: fetched once, polled while it runs, re-run on request. */
export function useLyricCheck(
  trackId: string,
  wanted: boolean,
): { check: LyricCheck | null; recheck: () => void } {
  const [check, setCheck] = useState<LyricCheck | null>(null);
  const [round, setRound] = useState(0);

  // biome-ignore lint/correctness/useExhaustiveDependencies: a new `round` is a re-check to poll
  useEffect(() => {
    setCheck(null);
    if (!trackId || !wanted) return;
    let stale = false;
    let polls = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const read = (): void => {
      api.getMusicLyrics(trackId).then(
        (found) => {
          if (stale) return;
          setCheck(found);
          polls += 1;
          if (found.state === "running" && polls < MAX_POLLS) timer = setTimeout(read, POLL_MS);
        },
        () => {
          if (!stale) setCheck(null);
        },
      );
    };
    read();
    return () => {
      stale = true;
      if (timer) clearTimeout(timer);
    };
  }, [trackId, wanted, round]);

  const recheck = useCallback(() => {
    if (!trackId) return;
    setCheck({ version: 1, state: "running" });
    api.checkMusicLyrics(trackId).then(
      () => setRound((r) => r + 1),
      () => setCheck({ version: 1, state: "failed", error: "The check couldn't be started." }),
    );
  }, [trackId]);

  return { check, recheck };
}

function counts(lines: LyricLine[]): { skipped: number; percent: number } {
  const skipped = lines.filter((l) => l.status === "skipped").length;
  const percent = lines.length ? Math.round(((lines.length - skipped) / lines.length) * 100) : 100;
  return { skipped, percent };
}

/** The line playing at `ms`, if any. */
export function lineAt(lines: LyricLine[], ms: number): LyricLine | undefined {
  return lines.find(
    (l) =>
      l.start_ms !== null &&
      l.end_ms !== null &&
      ms >= l.start_ms - LEAD_MS &&
      ms <= l.end_ms + TAIL_MS,
  );
}

export function LyricCheckPanel({
  track,
  player,
  onNewSeed,
}: {
  track: GeneratedMusicOut;
  player: TrackPlayer;
  /** Render the same song again with a new seed; the launcher has it, the chat card doesn't. */
  onNewSeed?: () => void;
}): ReactNode {
  const wanted = track.loopBars === null && singsWords(track.lyrics);
  const { check, recheck } = useLyricCheck(track.id, wanted);
  const [open, setOpen] = useState(false);
  const sheetRef = useRef<HTMLDivElement>(null);
  const lines = check?.lines ?? [];
  const playingHere = player.now.id === track.id;
  const now = playingHere ? lineAt(lines, player.now.t * 1000) : undefined;

  // Keep the playing line in view while the sheet is open, without scrolling the chat.
  useEffect(() => {
    if (!open || !now) return;
    const box = sheetRef.current;
    const row = box?.querySelector<HTMLElement>(`[data-line="${now.n}"]`);
    if (!box || !row) return;
    const top = row.offsetTop - box.offsetTop;
    if (top < box.scrollTop || top + row.offsetHeight > box.scrollTop + box.clientHeight) {
      box.scrollTop = Math.max(0, top - box.clientHeight / 3);
    }
  }, [open, now]);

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
          <div className="lyc-sheet" ref={sheetRef}>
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
                    className={`lyc-line${cls}${now === l ? " now" : ""}`}
                    disabled={at === null}
                    aria-current={now === l ? "true" : undefined}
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
