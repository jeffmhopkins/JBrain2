// What a watch says wherever the owner meets it (docs/plans/WIDGETS_PLAN.md §7, the watch UI;
// mock docs/mocks/widgets/watch-layouts.html): its title, cadence, newest news and time left.
// One place, so the Tasks tab's rows, the floating watch button and the chats list's pill never
// word the same watch two ways.

import { useEffect, useState } from "react";
import type { BoxWatch, WatchState } from "../api/client";

/** The fields of a watch the words are made from: the chat's own rows and the box's list
 *  both carry them. */
export type WatchLike = Pick<
  WatchState & BoxWatch,
  "name" | "state" | "every_seconds" | "expires_at" | "failing"
> &
  Partial<
    Pick<
      WatchState & BoxWatch,
      | "title"
      | "started_at"
      | "last_run_at"
      | "last_error"
      | "last_push_at"
      | "last_push_line"
      | "paused_at"
      | "last_ok_at"
      | "pushed_today"
    >
  >;

export type Tone = "ok" | "amb" | "bad" | "grey";

/** "wheres-the-iss" as "Wheres the iss": what a widget saved before titles reads as. */
export function prettyName(name: string): string {
  const words = name.replace(/[-_]+/g, " ").trim();
  return words ? words[0]?.toUpperCase() + words.slice(1) : "Widget";
}

export function watchTitle(w: Pick<WatchLike, "name" | "title">): string {
  return w.title?.trim() || prettyName(w.name);
}

export function clockOf(iso: string | null | undefined): string {
  if (!iso) return "";
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "";
  return at.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

/** "Every 5 min", "Every minute", "Every 90 s". */
export function cadence(seconds: number): string {
  if (seconds % 60 !== 0) return `Every ${seconds} s`;
  const min = seconds / 60;
  return min === 1 ? "Every minute" : `Every ${min} min`;
}

/** The pill beside the title: how often it runs, or that it doesn't. */
export function cadencePill(w: WatchLike): { text: string; tone: Tone } {
  if (w.state === "paused") return { text: "Paused", tone: "grey" };
  if (w.state === "asking") return { text: "Waits for you", tone: "grey" };
  if (w.failing) return { text: cadence(w.every_seconds), tone: "bad" };
  return { text: cadence(w.every_seconds), tone: w.pushed_today ? "amb" : "ok" };
}

/** The dot's and the bar's colour: red while failing, amber once it pushed today (the owner's
 *  day, as the box reads it: `pushed_today`), grey paused. An older push is news, not a
 *  warning, so it colours nothing. */
export function watchTone(w: WatchLike): Tone {
  if (w.state === "paused" || w.state === "asking") return "grey";
  if (w.failing) return "bad";
  return w.pushed_today ? "amb" : "ok";
}

/** "Dec 26, 9:12 PM": a push from before today names its day. */
function dayClockOf(iso: string): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "";
  return `${at.toLocaleDateString([], { month: "short", day: "numeric" })}, ${clockOf(iso)}`;
}

/** The newest news: failing, paused, pushed, or when it last looked. */
export function newsLine(w: WatchLike): { text: string; tone: Tone } {
  if (w.state === "asking")
    return { text: "Waits for your OK on its card in the chat", tone: "grey" };
  if (w.failing) {
    const good = clockOf(w.last_ok_at);
    const why = w.last_error ? `: ${w.last_error}` : "";
    return { text: `Failing${why}${good ? ` · last good ${good}` : ""}`, tone: "bad" };
  }
  if (w.state === "paused") {
    const at = clockOf(w.paused_at);
    return { text: at ? `Paused at ${at}` : "Paused", tone: "grey" };
  }
  if (w.last_push_at) {
    const line = w.last_push_line ? `: ${w.last_push_line}` : "";
    if (w.pushed_today) return { text: `Pushed ${clockOf(w.last_push_at)}${line}`, tone: "amb" };
    return { text: `Pushed ${dayClockOf(w.last_push_at)}${line}`, tone: "ok" };
  }
  const ran = clockOf(w.last_run_at);
  return {
    text: ran ? `Checked ${ran} · nothing pushed yet` : "Not run yet · nothing pushed yet",
    tone: "ok",
  };
}

/** How much of its time is left, 0 to 1, for the ring and the bar. */
export function leftFraction(w: WatchLike, now: number): number {
  const start = w.started_at ? Date.parse(w.started_at) : Number.NaN;
  const end = Date.parse(w.expires_at);
  if (Number.isNaN(start) || Number.isNaN(end) || end <= start) return 0;
  return Math.min(1, Math.max(0, (end - now) / (end - start)));
}

/** "1h 15m left", "40m left", "under a minute left". */
export function timeLeft(expiresAt: string, now: number): string {
  const ms = Date.parse(expiresAt) - now;
  if (Number.isNaN(ms) || ms <= 0) return "ending";
  const min = Math.floor(ms / 60_000);
  if (min < 1) return "under a minute left";
  const h = Math.floor(min / 60);
  const m = min % 60;
  return h ? `${h}h${m ? ` ${m}m` : ""} left` : `${m}m left`;
}

/** The chats pill's short form: "1:15" (hours and minutes), "0:28". */
export function shortLeft(expiresAt: string, now: number): string {
  const ms = Date.parse(expiresAt) - now;
  if (Number.isNaN(ms) || ms <= 0) return "0:00";
  const min = Math.ceil(ms / 60_000);
  return `${Math.floor(min / 60)}:${String(min % 60).padStart(2, "0")}`;
}

/** The time, moved on once a minute: the rows' "1h 15m left", the bars and the rings. */
export function useMinute(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 60_000);
    return () => window.clearInterval(id);
  }, []);
  return now;
}
