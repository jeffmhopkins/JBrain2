// The amber chip that says a chat has timers going (owner's pick A of
// `docs/mocks/timer-indicator/`): the soonest one's countdown and, past one, how many, on its
// Chats row. Only there: another chat's timers in the top bar read as this chat's (owner
// 2026-12-21). The chip ticks on its own so a countdown never re-renders the list around it.

import { type ReactNode, useEffect, useState } from "react";
import { ClockIcon } from "../components/icons";
import { countdown } from "./ReminderStrip";

/** Inside ten minutes the countdown reads m:ss and needs a tick a second; above that it
 *  reads whole minutes and a tick every 15 s keeps it within a minute. */
const FAST_UNDER_MS = 10 * 60_000;

interface Props {
  /** The soonest pending reminder's time (ISO). */
  at: string;
  count: number;
  className?: string;
}

export function useTicker(at: string): number {
  const [now, setNow] = useState(() => Date.now());
  const left = Date.parse(at) - now;
  const fast = left < FAST_UNDER_MS;
  // Once due it reads "now" until its turn starts (a busy chat or the night hold can keep it
  // there a while); the session reload that follows brings the next time, so stop ticking.
  const due = left <= 0;
  useEffect(() => {
    if (due) return;
    const id = window.setInterval(() => setNow(Date.now()), fast ? 1000 : 15_000);
    return () => window.clearInterval(id);
  }, [fast, due]);
  return now;
}

export function timerLabel(at: string, count: number, now: number): string {
  const left = countdown(at, now);
  const when = left === "now" ? "going off now" : `next in ${left}`;
  return `${count} timer${count === 1 ? "" : "s"}, ${when}`;
}

export function TimerChip({ at, count, className }: Props): ReactNode {
  const now = useTicker(at);
  return (
    <span
      className={`timer-chip${className ? ` ${className}` : ""}`}
      role="img"
      aria-label={timerLabel(at, count, now)}
    >
      <ClockIcon size={11} />
      <span className="timer-chip-t">{countdown(at, now)}</span>
      {count > 1 ? <span className="timer-chip-n">·{count}</span> : null}
    </span>
  );
}
