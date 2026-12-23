// What the floating cast button says about each TV (owner's pick, docs/mocks/cast-float/):
// the rows the box lists, in words, kept apart from the button so they can be tested.

import type { CastNow } from "./api/client";
import { senderLabel } from "./cast";

/** Inside this much time left, the row counts down instead of naming the time it comes down. */
const COUNTDOWN_UNDER_MS = 5 * 60_000;

/** The rows still worth showing: the box has not seen the cast leave the TV (it stamps
 *  `ended_at` when it does) and its time is not up. A TV it can't reach stays listed, since
 *  the cast may well still be up there. */
export function showing(rows: readonly CastNow[], now = Date.now()): CastNow[] {
  return rows.filter((r) => !r.ended_at && Date.parse(r.until) > now);
}

/** Who put it up, under its title: the owner's own screens by name, anyone else by theirs. */
export function fromWords(r: CastNow): string {
  if (r.sender === "owner") return r.kind === "live" ? "from Cameras" : "from Cast";
  if (r.sender === "jerv") return "started by Jerv";
  if (r.sender.startsWith("workflow:")) return `rule: ${senderLabel(r.sender)}`;
  return `from ${senderLabel(r.sender)}`;
}

function sinceWords(ms: number): string {
  const min = Math.floor(ms / 60_000);
  if (min < 1) return "just now";
  if (min < 60) return `${min} min`;
  const h = Math.floor(min / 60);
  return min % 60 ? `${h} h ${min % 60} min` : `${h} h`;
}

/** How long it has been up, and when it comes down: a countdown in its last minutes, the
 *  time of day before that. */
export function whenWords(r: CastNow, now = Date.now(), zone?: string): string {
  const since = sinceWords(now - Date.parse(r.started_at));
  const left = Date.parse(r.until) - now;
  if (left < COUNTDOWN_UNDER_MS) {
    const s = Math.max(0, Math.ceil(left / 1000));
    return `${since} · ${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")} left`;
  }
  const at = new Date(r.until).toLocaleTimeString([], {
    hour: "numeric",
    minute: "2-digit",
    ...(zone ? { timeZone: zone } : {}),
  });
  return `${since} · comes down by ${at}`;
}

export function tvsWords(n: number): string {
  return n === 1 ? "1 TV" : `${n} TVs`;
}

/** Stop all, as one request per cast with the TVs it is showing on. */
export function stopsByCast(rows: readonly CastNow[]): Map<string, string[]> {
  const out = new Map<string, string[]>();
  for (const r of rows) out.set(r.notice_id, [...(out.get(r.notice_id) ?? []), r.tv_id]);
  return out;
}
