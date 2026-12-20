// The live card for jerv's make_video while the sidecar renders (owner, 2026-12-19: "D, but if
// I click on it, expand to B"). Collapsed it is one line: the frame the render has reached, where
// that is in the video, a bar and a time left. Tapped, it opens into a monitor: that frame big,
// over a filmstrip of the whole video that fills in as the render passes each still.
//
// The stills are snapshots the api takes of the page beside the render (the render pipes its
// frames into FFmpeg, so none sits on disk to show); the page is deterministic, so the still at
// a time is the frame the render makes there. They arrive a few seconds into the render, and
// the card is a plain counted bar until then.

import { type CSSProperties, type ReactNode, useEffect, useRef, useState } from "react";
import { fmtTime } from "../screens/MusicPlayer";
import type { ToolActivity } from "./transcript";
import type { StripStill } from "./types";

export const VIDEO_RENDER_TOOL_NAMES = new Set(["make_video"]);

// A time left read off fewer seconds than this swings wildly, so none is shown before it.
const ETA_MIN_MS = 4000;

/** The still the render has reached: the last at or before `at` seconds, else the first, which
 * the render is on its way to. */
export function stillAt(strip: StripStill[], at: number): StripStill | undefined {
  let found: StripStill | undefined;
  for (const s of strip) {
    if (s.t <= at) found = s;
  }
  return found ?? strip[0];
}

/** "~2m left" / "~40s left" from the frames made since the first sighting; null until a rate
 * can be read. */
export function timeLeft(
  first: { step: number; at: number } | null,
  step: number,
  total: number,
  now: number,
): string | null {
  if (first === null || total <= 0 || step >= total) return null;
  const ms = now - first.at;
  const made = step - first.step;
  if (ms < ETA_MIN_MS || made <= 0) return null;
  const left = ((total - step) / made) * ms;
  const s = Math.max(1, Math.round(left / 1000));
  return s < 60 ? `~${s}s left` : `~${Math.round(s / 60)}m left`;
}

export function VideoRenderStatus({ tool }: { tool: ToolActivity }): ReactNode {
  const p = tool.progress;
  const step = p?.step ?? 0;
  const total = p?.total ?? 0;
  const fps = p?.fps ?? 0;
  const strip = p?.strip ?? [];
  const counted = total > 0;
  const finishing = counted && step >= total;
  const pct = counted ? Math.min(100, Math.round((step / total) * 100)) : 0;
  const at = fps > 0 ? step / fps : 0;
  const length = fps > 0 ? total / fps : 0;
  const current = strip.length > 0 ? stillAt(strip, at) : undefined;

  const [open, setOpen] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const first = useRef<{ step: number; at: number } | null>(null);
  useEffect(() => {
    if (first.current === null && counted && step > 0) first.current = { step, at: Date.now() };
  }, [counted, step]);
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);
  const left = timeLeft(first.current, step, total, now);

  const where = !counted
    ? "Starting the render"
    : finishing
      ? "Finishing the video"
      : fps > 0
        ? `${fmtTime(at)} of ${fmtTime(length)}`
        : `${pct}%`;
  const frames = counted ? `Frame ${step.toLocaleString()} of ${total.toLocaleString()}` : "";
  const toggle = () => setOpen((o) => !o);

  const bar = (
    // biome-ignore lint/a11y/useFocusableInteractive: a progressbar is a live status region.
    <span
      className={`fb-vrender-bar${counted ? "" : " is-indeterminate"}`}
      role="progressbar"
      aria-label="Rendering the video"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={counted ? pct : undefined}
    >
      <span className="fb-vrender-fill" style={counted ? { width: `${pct}%` } : undefined} />
    </span>
  );

  if (!open) {
    return (
      <button
        type="button"
        className="fb-vrender"
        aria-expanded={false}
        aria-label={`Rendering, ${where}. Show the frames`}
        onClick={toggle}
      >
        <span className="fb-vrender-thumb">
          {current ? <img src={current.src} alt="" /> : <span className="fb-vrender-spin" />}
        </span>
        <span className="fb-vrender-mid">
          <output className="fb-vrender-line" aria-live="polite">
            <span>
              Rendering · <b>{where}</b>
            </span>
            {left && <span className="fb-vrender-left">{left}</span>}
          </output>
          {bar}
        </span>
      </button>
    );
  }

  return (
    <div className="fb-vrender-mon">
      <button
        type="button"
        className="fb-vrender-screen"
        aria-expanded={true}
        aria-label="Hide the frames"
        onClick={toggle}
      >
        {current ? (
          <img src={current.src} alt={`The video at ${fmtTime(current.t)}`} />
        ) : (
          <span className="fb-vrender-wait">Pictures of the video are on their way</span>
        )}
        <span className="fb-vrender-badge">
          <span className="fb-vrender-dot" />
          {finishing ? "Finishing" : "Rendering"}
        </span>
        {fps > 0 && counted && (
          <span className="fb-vrender-tc">
            {fmtTime(at)} / {fmtTime(length)}
          </span>
        )}
      </button>
      {strip.length > 0 && (
        <div className="fb-vrender-strip" aria-hidden="true">
          {strip.map((s) => (
            <span key={s.t} className={s.t <= at ? "is-done" : undefined}>
              <img src={s.src} alt="" />
            </span>
          ))}
          {counted && (
            <span
              className="fb-vrender-head"
              style={{ "--at": Math.min(1, step / total) } as CSSProperties}
            />
          )}
        </div>
      )}
      {strip.length === 0 && bar}
      <output className="fb-vrender-meta" aria-live="polite">
        <span>{frames ? `${frames} · ${pct}%` : where}</span>
        {left && <span>{left}</span>}
      </output>
    </div>
  );
}
