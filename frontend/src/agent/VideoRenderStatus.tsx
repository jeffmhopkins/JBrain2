// The live view of a video while the sidecar renders, drawn inside its generated_video card
// (owner, 2026-12-19: "D, but if I click on it, expand to B"). Collapsed it is one line: the
// frame the render has reached, where that is in the video, a bar and a time left. Tapped, it
// opens into a monitor: that frame big, over a filmstrip of the whole video that fills in as the
// render passes each still.
//
// The stills are snapshots the api takes of the page beside the render (the render pipes its
// frames into FFmpeg, so none sits on disk to show); the page is deterministic, so the still at
// a time is the frame the render makes there. They arrive a few seconds into the render, and
// the card is a plain counted bar until then. make_video returns as the render starts, so the
// card feeds this from the status and strip routes, not from the tool's progress.

import { type CSSProperties, type ReactNode, useEffect, useRef, useState } from "react";
import { fmtTime } from "../screens/MusicPlayer";
import type { StripStill } from "./types";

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

export function VideoRenderStatus({
  step,
  total,
  fps = 0,
  strip: stills = [],
}: {
  step: number;
  total: number;
  fps?: number;
  strip?: StripStill[];
}): ReactNode {
  // Only an image data URI is drawn: the api authors these, and nothing else may reach src.
  const strip = stills.filter((s) => s.src.startsWith("data:image/"));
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
  // A screen reader hears the render every tenth of the way, not every two-second tick.
  const said = !counted
    ? "Starting the render"
    : finishing
      ? "Finishing the video"
      : `Rendering, ${Math.floor(pct / 10) * 10}%`;

  // The bars are drawn for the eye; the status line below says the same to a screen reader.
  const bar = (
    <span className={`fb-vrender-bar${counted ? "" : " is-indeterminate"}`} aria-hidden="true">
      <span className="fb-vrender-fill" style={counted ? { width: `${pct}%` } : undefined} />
    </span>
  );

  // One button in both states, so a tap that opens or closes the card keeps its focus.
  return (
    <div className={open ? "fb-vrender-mon" : "fb-vrender"}>
      <button
        type="button"
        className={open ? "fb-vrender-screen" : "fb-vrender-pill"}
        aria-expanded={open}
        aria-label={open ? "Hide the video's frames" : "Show the video's frames"}
        onClick={() => setOpen((o) => !o)}
      >
        {open ? (
          <>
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
          </>
        ) : (
          <>
            <span className="fb-vrender-thumb">
              {current ? <img src={current.src} alt="" /> : <span className="fb-vrender-spin" />}
            </span>
            <span className="fb-vrender-mid">
              <span className="fb-vrender-line">
                <span>
                  Rendering · <b>{where}</b>
                </span>
                {left && <span className="fb-vrender-left">{left}</span>}
              </span>
              {bar}
            </span>
          </>
        )}
      </button>
      {open && strip.length > 0 && (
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
      {open && strip.length === 0 && bar}
      {open && (
        <div className="fb-vrender-meta" aria-hidden="true">
          <span>{frames ? `${frames} · ${pct}%` : where}</span>
          {left && <span>{left}</span>}
        </div>
      )}
      <output className="fb-vrender-said" aria-live="polite">
        {said}
      </output>
    </div>
  );
}
