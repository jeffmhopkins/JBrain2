// Decouple the streamed answer's *reveal* cadence from its network arrival, so a
// fast model's big chunks read as steady typing rather than jumpy block-paste. The
// caller hands us `target` (everything received so far) and whether the turn is
// still streaming; we return the prefix that has been "typed" so far, catching up
// to `target` at the user's configured tokens/second (tokenRate.ts). Once the turn
// settles, motion is reduced, or pacing is off, the full text shows at once — so a
// replayed transcript and a short answer never lag behind themselves.

import { type MutableRefObject, useEffect, useRef, useState } from "react";
import { getTokenRate } from "../tokenRate";

// Tokens are a feel knob, not a billing count — convert to characters at a rough
// English average so the rate maps to a visible reveal speed.
const CHARS_PER_TOKEN = 4;
// The reveal never trails the arrived text by more than about this long: when a fast model or a
// burst outruns the configured rate, the drip speeds up to close the gap instead of falling
// further behind and then snapping the rest in at the end.
const MAX_LAG_S = 0.75;

function instant(): boolean {
  return (
    getTokenRate() === 0 ||
    // jsdom has no matchMedia — optional-chain so the hook is test-safe.
    window.matchMedia?.("(prefers-reduced-motion: reduce)").matches === true
  );
}

export function usePacedText(target: string, streaming: boolean): string {
  // Fractional accumulator so a low rate still advances a fraction of a char per
  // frame; the rendered length is its floor.
  const shown = useRef(0);
  const targetRef = useRef(target);
  // The reveal assumes the text only grows. When it is replaced instead (a research run's Revise
  // draft after its Write draft, a restarted stream), typing resumes from what the two share, so
  // the new text is paced rather than shown whole up to the old length.
  if (target !== targetRef.current) {
    const prev = targetRef.current;
    const kept = Math.floor(shown.current);
    if (!target.startsWith(prev.slice(0, kept))) {
      let common = 0;
      while (common < kept && prev[common] === target[common]) common++;
      shown.current = common;
    }
  }
  targetRef.current = target;

  // Pace only an actively streaming turn (and only when pacing is on). A settled
  // turn — including a replayed transcript — and the instant/reduced-motion cases
  // resolve to the full text at render time, with no effect-driven lag.
  const pacing = streaming && !instant();
  const len = useDrip(shown, target.length, pacing, target);
  return pacing ? target.slice(0, len) : target;
}

/** The same reveal over a running count rather than a string: how many of the `total`
 * characters streamed so far have been "typed". For text whose front is trimmed as it grows
 * (a tool call's argument tail), where a string's prefix is not stable but its count is. */
export function usePacedCount(total: number, streaming: boolean): number {
  const shown = useRef(0);
  // A count that went backwards is a new stream; start its reveal from where it now is.
  if (total < shown.current) shown.current = total;
  const pacing = streaming && !instant();
  const len = useDrip(shown, total, pacing, total);
  return pacing ? len : total;
}

// The animation loop both reveals share: advances `shown` toward `targetLen` once a frame at
// the configured rate (faster when it trails by more than MAX_LAG_S), and re-renders on each
// whole character. `kick` is whatever changes on each delta, to restart a loop that idled at a
// caught-up length.
function useDrip(
  shown: MutableRefObject<number>,
  targetLen: number,
  pacing: boolean,
  kick: unknown,
): number {
  const [shownLen, setShownLen] = useState(0);
  const lenRef = useRef(targetLen);
  lenRef.current = targetLen;
  const raf = useRef<number | null>(null);
  const last = useRef<number | null>(null);

  // The loop reads lenRef live, so growing text doesn't tear down and restart the loop
  // (which would stutter the cadence).
  // biome-ignore lint/correctness/useExhaustiveDependencies: kick re-starts an idled drip
  useEffect(() => {
    if (!pacing || raf.current !== null) return;
    const tick = (now: number) => {
      const len = lenRef.current;
      if (shown.current >= len) {
        // Caught up — idle until the next delta re-runs this effect and re-kicks us.
        raf.current = null;
        last.current = null;
        return;
      }
      if (last.current === null) last.current = now;
      const dt = (now - last.current) / 1000;
      last.current = now;
      const rate = Math.max(getTokenRate() * CHARS_PER_TOKEN, (len - shown.current) / MAX_LAG_S);
      shown.current = Math.min(len, shown.current + rate * dt);
      setShownLen(Math.floor(shown.current));
      raf.current = requestAnimationFrame(tick);
    };
    raf.current = requestAnimationFrame(tick);
  }, [kick, pacing]);

  // Stop dripping the instant pacing ends (settle / instant / unmount).
  useEffect(() => {
    if (pacing) return;
    if (raf.current !== null) {
      cancelAnimationFrame(raf.current);
      raf.current = null;
    }
    last.current = null;
  }, [pacing]);

  // Clear the handle too: StrictMode's dev remount re-runs the drip effect, which would
  // otherwise see a stale handle, take the loop as running, and never start it.
  useEffect(
    () => () => {
      if (raf.current !== null) cancelAnimationFrame(raf.current);
      raf.current = null;
      last.current = null;
    },
    [],
  );

  return Math.min(shownLen, Math.floor(shown.current), targetLen);
}
