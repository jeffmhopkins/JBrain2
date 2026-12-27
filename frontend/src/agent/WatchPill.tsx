// A Chats row's watch pill (screen cl of docs/mocks/widgets/watch-layouts.html): a chat with an
// open watch shows a small ring for the time the watch has left and "1:15", or "pushed" (amber,
// after a push today), "failing" (red) or "paused" (grey), with "2" when it holds several. The
// box leaves it off once the last watch ends. It ticks on its own, like the timer chip.

import type { ReactNode } from "react";
import { Ring } from "../components/WatchFloat";
import type { WatchPill as Pill } from "./types";
import { type Tone, leftFraction, shortLeft, useMinute } from "./watchWords";

const TONE: Record<Pill["state"], Tone> = {
  watching: "ok",
  pushed: "amb",
  failing: "bad",
  paused: "grey",
  asking: "grey",
};

const WORD: Record<Pill["state"], string> = {
  watching: "",
  pushed: "pushed",
  failing: "failing",
  paused: "paused",
  asking: "waits",
};

export function pillLabel(pill: Pill, now: number): string {
  const n = pill.count === 1 ? "A watch" : `${pill.count} watches`;
  const left = shortLeft(pill.expires_at, now);
  if (pill.state === "watching") return `${n} running, ${left} left`;
  if (pill.state === "asking") return `${n} waiting for your OK`;
  return `${n}: ${WORD[pill.state]}`;
}

export function WatchPillChip({ pill }: { pill: Pill }): ReactNode {
  const now = useMinute();
  const tone = TONE[pill.state];
  const left = leftFraction(
    {
      name: "",
      state: "watching",
      every_seconds: 60,
      failing: false,
      started_at: pill.started_at,
      expires_at: pill.expires_at,
    },
    now,
  );
  const glyph = pill.state === "failing" ? "bang" : pill.state === "paused" ? "pause" : "eye";
  return (
    <span className={`watch-pill ${tone}`} role="img" aria-label={pillLabel(pill, now)}>
      <Ring left={left} tone={tone} size={16} glyph={glyph} />
      <span className="watch-pill-t">{WORD[pill.state] || shortLeft(pill.expires_at, now)}</span>
      {pill.count > 1 ? <span className="watch-pill-n">·{pill.count}</span> : null}
    </span>
  );
}
