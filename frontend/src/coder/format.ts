// Pure helpers for the Coder screens, kept out of the components so they are unit-testable.

import type { CoderSession, CoderState, HoldReason, NetworkMode } from "./types";

/** The three network modes, each with the one line the new-session sheet and the network
 * sheet both say (CODER_SESSIONS_PLAN C2b; binding mock a-own-screen.html). */
export const NETWORK_MODES: readonly { id: NetworkMode; label: string; line: string }[] = [
  { id: "off", label: "Off", line: "Model only. Nothing the sandbox asks for leaves the box." },
  {
    id: "code",
    label: "Code",
    line: "Git hosts and package registries (GitHub, PyPI, npm, crates.io, Go). The default.",
  },
  { id: "web", label: "Web", line: "Any public site." },
];

export function networkLabel(mode: NetworkMode): string {
  return NETWORK_MODES.find((m) => m.id === mode)?.label ?? mode;
}

/** "acme/widgets" from "https://github.com/acme/widgets.git": the host is the same few
 * code hosts every time, and the owner/name pair is what tells two sessions apart. */
export function repoLabel(url: string): string {
  // A session started with no repo works in an empty, freshly initialized folder.
  if (!url) return "Empty workspace";
  const bare = url
    .replace(/^https?:\/\//, "")
    .replace(/\.git$/, "")
    .replace(/\/+$/, "");
  const parts = bare.split("/").filter(Boolean);
  return parts.length >= 3 ? parts.slice(1).join("/") : bare;
}

/** What the owner typed, as the https URL the api is sent, or null when it is not one. The
 * field shows `https://` as a prefix, so a bare `github.com/acme/widgets` is the common case;
 * any other scheme is refused here as well as by the api (public https repos only). */
export function normalizeRepoUrl(typed: string): string | null {
  const t = typed.trim();
  if (!t) return null;
  if (/^[a-z][a-z0-9+.-]*:/i.test(t)) return /^https:\/\/[^/\s]+\/\S+/i.test(t) ? t : null;
  return /^[a-z0-9-]+(\.[a-z0-9-]+)+\/\S+$/i.test(t) ? `https://${t}` : null;
}

export const LIVE_STATES: ReadonlySet<CoderState> = new Set(["creating", "running"]);
/** States the screen polls through until they settle. */
export const MOVING_STATES: ReadonlySet<CoderState> = new Set(["creating", "deleting"]);

/** The word under a session's name. `creating` is "starting": to the owner it is the
 * sandbox coming up, whether this is its first start or a restart on its disk. */
export function stateLabel(state: CoderState): string {
  return state === "creating" ? "starting" : state;
}

/** The dot's flag (its color lives in the stylesheet). */
export function stateDot(state: CoderState): "run" | "start" | "stop" | "lost" {
  if (state === "running") return "run";
  if (state === "creating" || state === "deleting") return "start";
  if (state === "lost") return "lost";
  return "stop";
}

const HOLD_TEXT: Record<HoldReason, string> = {
  busy: "Waiting for the model",
  update: "Waiting for the box update to finish",
  reattach: "Reconnecting",
};

export function holdText(reason: HoldReason): string {
  return HOLD_TEXT[reason] ?? "Waiting";
}

/** "0:42", "12:05", "1:02:09": how long a held turn has waited. */
export function elapsed(sinceIso: string, now: number): string {
  const total = Math.max(0, Math.floor((now - Date.parse(sinceIso)) / 1000));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = String(total % 60).padStart(2, "0");
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`;
}

function sameDay(a: Date, b: Date): boolean {
  return (
    a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate()
  );
}

/** Today's sessions, by the owner's last activity in them; everything else is Older. */
export function isToday(row: CoderSession, now: Date = new Date()): boolean {
  return sameDay(new Date(row.last_owner_activity_at), now);
}

export function relative(iso: string, now: number = Date.now()): string {
  const min = Math.floor((now - Date.parse(iso)) / 60000);
  if (min < 1) return "now";
  if (min < 60) return `${min}m`;
  const hr = Math.floor(min / 60);
  if (hr < 24) return `${hr}h`;
  return new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

/** The row's second line after its state and mode: what is happening, or why it stopped. */
export function rowDetail(row: CoderSession): string {
  if (row.state === "creating") {
    if (row.started_at) return "Starting on its disk…";
    return row.repo_url ? "Cloning…" : "Setting up…";
  }
  if (row.state === "deleting") return "Erasing its disk…";
  if (row.state === "running") return row.hold ? holdText(row.hold.reason) : "";
  return row.stopped_reason ?? "";
}

// What the desktop switch means, said the same way at create and at a restart.
export const DESKTOP_LINE =
  "A screen with Chromium the agent can see and click, and you can watch. Uses 1 GB more " +
  "memory and needs a model that can see images.";
