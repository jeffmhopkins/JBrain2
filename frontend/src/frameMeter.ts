// Times the frames this device draws while a reply streams, and reports one summary to the box
// when the reply ends. Stutter in a long chat happens on the phone, where neither the box nor a
// test can see it; this is the only reading of it from the device that matters.

import { useEffect, useRef } from "react";
import { type StreamFrames, api } from "./api/client";

/** Shorter than this and a reply has too few frames for a 95th percentile to mean anything. */
const MIN_MS = 1_000;
/** About ten minutes at 120 Hz: a very long turn is judged on its first stretch. */
const MAX_FRAMES = 72_000;
const SLOW_MS = 50;

const round = (ms: number): number => Math.round(ms * 10) / 10;

export function summarizeFrames(gaps: readonly number[], turns: number): StreamFrames | null {
  const total = gaps.reduce((a, b) => a + b, 0);
  if (total < MIN_MS) return null;
  const sorted = [...gaps].sort((a, b) => a - b);
  const at = (q: number): number =>
    sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * q))] ?? 0;
  return {
    turns,
    duration_ms: Math.round(total),
    frames: gaps.length,
    p50_ms: round(at(0.5)),
    p95_ms: round(at(0.95)),
    max_ms: round(at(1)),
    over_50ms: gaps.filter((g) => g > SLOW_MS).length,
  };
}

/** Meter the frames for as long as `streaming` holds in `chatId`: leaving a chat ends its
 * reading, so two replies are never told as one. */
export function useStreamFrameMeter(
  streaming: boolean,
  turns: number,
  chatId: string | undefined,
): void {
  const turnsRef = useRef(turns);
  // biome-ignore lint/correctness/useExhaustiveDependencies: a different chat is a new reading.
  useEffect(() => {
    if (!streaming || typeof requestAnimationFrame === "undefined") return;
    const gaps: number[] = [];
    let last: number | null = null;
    let raf = 0;
    const tick = (now: number): void => {
      if (last !== null) gaps.push(now - last);
      last = now;
      if (gaps.length < MAX_FRAMES) raf = requestAnimationFrame(tick);
    };
    // No frames are drawn while the app is hidden, so the gap across it is not a slow frame.
    const onVisibility = (): void => {
      last = null;
    };
    document.addEventListener("visibilitychange", onVisibility);
    raf = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(raf);
      document.removeEventListener("visibilitychange", onVisibility);
      const reading = summarizeFrames(gaps, turnsRef.current);
      if (reading) void api.reportStreamFrames(reading);
    };
  }, [streaming, chatId]);
  // After the meter's effect, not during render: a switch of chat reports the old chat's
  // reading first, and it must carry the old chat's count.
  useEffect(() => {
    turnsRef.current = turns;
  }, [turns]);
}
