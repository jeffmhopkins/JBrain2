// narration_lines — the lines jerv's `video_assets` recorded in one call, in the owner's voice
// (owner 2026-12-17: "Recorded lines of narration should show as an artifact too … grouped into
// one icon"). One card per recording: the count and total length, then each line as a row whose
// play button speaks it. No mock gate: it takes the document card's head and the music card's
// one-player-at-a-time rule, and adds no new pattern. Data-only slots {manifest_id, lines:
// [{name, text, duration_s}]}: each line's audio comes from the owner-only route by manifest id
// and name (invariant #9, never a digest or a model URL).

import { type ReactNode, useEffect, useRef, useState } from "react";
import { narrationLineUrl } from "../../api/client";
import { MicIcon, PauseSolidIcon, PlaySolidIcon } from "../../components/icons";
import { fmtTime } from "../../screens/MusicPlayer";
import { claimPlayer, releasePlayer } from "./chatPlayers";

export interface NarrationLine {
  name: string;
  text: string;
  durationS: number;
}

export function narrationLines(data: Record<string, unknown>): NarrationLine[] {
  if (!Array.isArray(data.lines)) return [];
  return data.lines.flatMap((l): NarrationLine[] => {
    if (!l || typeof l !== "object") return [];
    const o = l as Record<string, unknown>;
    const name = typeof o.name === "string" ? o.name : "";
    if (!name) return [];
    const d = typeof o.duration_s === "number" && o.duration_s > 0 ? o.duration_s : 0;
    return [{ name, text: typeof o.text === "string" ? o.text : "", durationS: d }];
  });
}

// A long recording (a 35-line news briefing) would fill the chat, so past COLLAPSE_AFTER lines
// the card shows the first PREVIEW_LINES and the rest opens on tap, as the document card does
// (owner 2026-12-22). A cut of one or two lines would save nothing, hence the gap.
const PREVIEW_LINES = 2;
const COLLAPSE_AFTER = 4;

export function NarrationCard({
  data,
  full = false,
}: {
  data: Record<string, unknown>;
  /** Opened from the Artifacts panel: every line, never collapsed. */
  full?: boolean;
}): ReactNode {
  const manifest = typeof data.manifest_id === "string" ? data.manifest_id : "";
  const lines = narrationLines(data);
  const audioRef = useRef<HTMLAudioElement>(null);
  const [playing, setPlaying] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const el = audioRef.current;
    return () => {
      if (el) releasePlayer(el);
    };
  }, []);
  if (!manifest || lines.length === 0) return null;
  const total = lines.reduce((s, l) => s + l.durationS, 0);
  const long = !full && lines.length > COLLAPSE_AFTER;
  const shown = long && !open ? lines.slice(0, PREVIEW_LINES) : lines;
  const toggle = (name: string) => {
    const audio = audioRef.current;
    if (!audio) return;
    if (playing === name) {
      audio.pause();
      return;
    }
    const url = narrationLineUrl(manifest, name);
    // A paused line picks up where it stopped; another line starts from its beginning.
    if (audio.getAttribute("src") !== url) {
      audio.pause();
      audio.src = url;
    }
    setPlaying(name);
    audio.play().catch((e: unknown) => {
      // Switching lines aborts the last line's play() while it still loads: that is not
      // this line failing, so only a real failure clears the row, and only its own.
      if (e instanceof DOMException && e.name === "AbortError") return;
      setPlaying((p) => (p === name ? null : p));
    });
  };
  return (
    <div className="tv-narr">
      <div className="tv-narr-head">
        <span className="tv-narr-ic" aria-hidden="true">
          <MicIcon size={16} />
        </span>
        <span className="tv-narr-title">
          Narration · {lines.length} line{lines.length === 1 ? "" : "s"}
        </span>
        {total > 0 && <span className="tv-narr-meta">{fmtTime(total)}</span>}
      </div>
      <ol className="tv-narr-lines">
        {shown.map((l) => {
          const on = playing === l.name;
          return (
            <li key={l.name} className={`tv-narr-line${on ? " on" : ""}`}>
              <button
                type="button"
                className="tv-narr-play"
                aria-label={`${on ? "Pause" : "Play"} line: ${l.text || l.name}`}
                aria-pressed={on}
                onClick={() => toggle(l.name)}
              >
                {on ? <PauseSolidIcon size={14} /> : <PlaySolidIcon size={14} />}
              </button>
              <span className="tv-narr-text">{l.text || l.name}</span>
              {l.durationS > 0 && <span className="tv-narr-len">{fmtTime(l.durationS)}</span>}
            </li>
          );
        })}
      </ol>
      {long && (
        <button
          type="button"
          className="tv-doc-more"
          aria-expanded={open}
          onClick={() => {
            // Folding away the playing row would leave its voice with no pause button.
            if (open && playing && !lines.slice(0, PREVIEW_LINES).some((l) => l.name === playing))
              audioRef.current?.pause();
            setOpen((v) => !v);
          }}
        >
          {open ? "Show less" : `Show all ${lines.length} lines`}
        </button>
      )}
      {/* biome-ignore lint/a11y/useMediaCaption: each line's words are the row beside it */}
      <audio
        ref={audioRef}
        preload="none"
        hidden
        // A pause raised by switching lines lands after the next line started: only a pause
        // that left the player stopped clears the row.
        onPlay={(e) => claimPlayer(e.currentTarget)}
        onPause={(e) => {
          if (!e.currentTarget.paused) return;
          releasePlayer(e.currentTarget);
          setPlaying(null);
        }}
        onEnded={(e) => {
          releasePlayer(e.currentTarget);
          setPlaying(null);
        }}
      />
    </div>
  );
}
