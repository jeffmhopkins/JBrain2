// The live tracker for jerv's generate_music and make_loop: shown from the moment the tool is
// called until the track's card lands, so a composition that takes a minute or more reads as
// work in progress, the way a video render does (owner, 2026-12-15). The look is the video
// card's rendering state, a bar and a meta line, under the music card's title.
//
// ACE-Step reports only its sampler's steps. The model load and the planner that writes the
// audio codes come before them, and the audio decode after, all without ticks of their own. So
// the bar sweeps until the first step, the steps fill most of it, and once the last step lands
// it creeps toward full on a clock while the decode runs, the image preview's own pattern.

import { type ReactNode, useEffect, useState } from "react";
import { api } from "../api/client";
import { fmtTime } from "../screens/MusicPlayer";
import type { ToolActivity } from "./transcript";

export const MUSIC_TOOL_NAMES = new Set(["generate_music", "make_loop"]);

const SAMPLE_SHARE = 85;
const FINISH_TAU_MS = 4000;

/** The bar's fill, 0–100, or null while no step has landed (an indeterminate sweep). */
export function composeProgress(step: number, total: number, finishingMs: number): number | null {
  if (total <= 0) return null;
  const f = Math.min(1, Math.max(0, step / total));
  if (f < 1) return SAMPLE_SHARE * f;
  const creep = 1 - Math.exp(-Math.max(0, finishingMs) / FINISH_TAU_MS);
  return SAMPLE_SHARE + (99 - SAMPLE_SHARE) * creep;
}

// The model may send a number as a string; the tool reads both, so the tracker does too.
function num(v: unknown): number | null {
  const n = typeof v === "string" && v.trim() ? Number(v) : v;
  return typeof n === "number" && Number.isFinite(n) && n > 0 ? n : null;
}

export function MusicComposeStatus({ tool }: { tool: ToolActivity }): ReactNode {
  const args = tool.args ?? {};
  const p = tool.progress;
  const loopOnly = tool.name === "make_loop" && Boolean(args.source_music_id);
  // A count-less label is a phase past the sampler (make_loop's cut, generate_music's lyric
  // check), never a compose step.
  const phaseLabel = p !== undefined && p.total <= 0 ? p.label : undefined;
  const cutting = loopOnly || Boolean(phaseLabel);
  const sampling = p !== undefined && p.total > 0 && !cutting;
  const finishing = sampling && p !== undefined && p.step >= p.total;

  const [startedAt] = useState(() => Date.now());
  const [finishedAt, setFinishedAt] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [stopping, setStopping] = useState(false);
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 250);
    return () => clearInterval(id);
  }, []);
  useEffect(() => {
    if (finishing) setFinishedAt((t) => t ?? Date.now());
  }, [finishing]);

  const pct =
    sampling && p !== undefined
      ? composeProgress(p.step, p.total, finishedAt === null ? 0 : now - finishedAt)
      : null;
  const shown = pct === null ? null : Math.round(pct);

  const phase = stopping
    ? "Stopping…"
    : cutting
      ? (phaseLabel ?? "Cutting a seamless loop")
      : finishing
        ? "Finishing the track"
        : sampling && p !== undefined
          ? `Composing · step ${p.step} of ${p.total}`
          : "Getting ready to compose";

  const title =
    typeof args.title === "string" && args.title.trim()
      ? args.title.trim()
      : tool.name === "make_loop"
        ? "Seamless loop"
        : "New track";
  const seconds = num(args.seconds);
  const bars = num(args.bars);
  const bpm = num(args.bpm);
  const frame = [
    seconds !== null ? fmtTime(seconds) : "",
    bars !== null ? `${bars} bars` : "",
    bpm !== null ? `${bpm} BPM` : "",
  ].filter(Boolean);

  const stop = () => {
    setStopping(true);
    // Best-effort: a 409/502 means the render runs on, and its card lands either way.
    void api.interruptImageRender().catch(() => {});
  };

  return (
    <div className="tv-music tv-music-live">
      <div className="tv-music-title">{title}</div>
      {/* biome-ignore lint/a11y/useFocusableInteractive: a progressbar is a live status
          region, not a focus target. */}
      <div
        className={`tv-task-bar${shown === null ? " is-indeterminate" : ""}`}
        role="progressbar"
        aria-label={cutting ? (phaseLabel ?? "Cutting the loop") : "Composing"}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={shown ?? undefined}
      >
        <div className="tv-task-fill" style={shown === null ? undefined : { width: `${shown}%` }} />
      </div>
      <output className="tv-music-meta" aria-live="polite">
        <b>{phase}</b>
        {shown !== null && <span>{shown}%</span>}
        <span>{fmtTime(Math.max(0, (now - startedAt) / 1000))}</span>
        {frame.map((f) => (
          <span key={f}>{f}</span>
        ))}
      </output>
      {!cutting && !stopping && (
        <div className="tv-music-acts">
          <button type="button" className="tv-music-chip" onClick={stop}>
            <span className="fb-genprev-sq" aria-hidden="true" /> Stop
          </button>
        </div>
      )}
    </div>
  );
}
