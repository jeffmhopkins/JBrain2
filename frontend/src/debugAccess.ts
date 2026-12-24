// Plain-words times for Server settings → Access's debug tokens (DESIGN.md "Server settings
// and Device settings").
// A full locale timestamp with seconds on every row was the page's loudest noise; the
// owner reads these to decide what to revoke, so "expires in 19h · used 41 min ago" is
// all a row needs.

import type { DebugToken } from "./api/client";

const MIN = 60_000;
const HOUR = 60 * MIN;
const DAY = 24 * HOUR;

/** The name a token gets when the owner leaves it blank, so a list of them tells apart. */
export function defaultTokenLabel(now: Date = new Date()): string {
  const when = now.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
  return `Claude · ${when}`;
}

// Rounded, not floored: a 24h token minted a second ago reads "24h", not "23h".
function span(ms: number): string {
  if (ms < MIN) return "under a minute";
  if (Math.round(ms / MIN) < 60) return `${Math.round(ms / MIN)} min`;
  if (ms < 2 * DAY) return `${Math.round(ms / HOUR)}h`;
  return `${Math.round(ms / DAY)} days`;
}

function usedWords(iso: string | null, now: number): string {
  if (!iso) return "never used";
  const ago = now - Date.parse(iso);
  if (ago < MIN) return "used just now";
  if (ago < DAY) return `used ${span(ago)} ago`;
  if (ago < 2 * DAY) return "used yesterday";
  const date = new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  return `used ${date}`;
}

/** The row's meta line: when it stops working and when it was last used. */
export function tokenWhen(t: DebugToken, now: number = Date.now()): string {
  const expires = t.expires_at ? `expires in ${span(Date.parse(t.expires_at) - now)}` : "no expiry";
  if (t.suspended_at) return `off · ${expires}`;
  return `${expires} · ${usedWords(t.last_used_at, now)}`;
}

/** Live = still able to work once resumed: not revoked and not past its expiry. */
export function isLiveToken(t: DebugToken, now: number = Date.now()): boolean {
  return t.revoked_at == null && !(t.expires_at != null && Date.parse(t.expires_at) < now);
}
