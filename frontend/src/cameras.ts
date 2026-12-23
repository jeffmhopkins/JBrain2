// The camera wall's words and rules (docs/plans/LAN_CAMERAS_PLAN.md W3c; the owner's pick is
// mock A, docs/mocks/camera-screens/a-camera-wall.html), kept apart from the screen so they
// can be tested. Two cameras, always: nothing here pages, scrolls sideways or groups cameras.

import type { CameraActivity, CameraStatus } from "./api/client";

/** Nudge steps in percent of the camera's travel: a fine touch, the default, a big swing. */
export const STEPS = [3, 10, 25] as const;
export type Step = (typeof STEPS)[number];
export const STEP_DEFAULT: Step = 10;

/** How often a still refreshes. Every refresh is a login and a snapshot on the camera, so the
 *  wall is unhurried and only the Aim sheet, where the owner watches a move land, is quick. */
export const WALL_REFRESH_MS = 15_000;
export const AIM_REFRESH_MS = 3_000;

/** How old a still is, said on its badge. */
export function stillAge(at: number, now: number = Date.now()): string {
  const s = Math.max(0, Math.round((now - at) / 1000));
  if (s < 10) return "now";
  if (s < 60) return `${s} s ago`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} min ago`;
  return `${Math.floor(m / 60)} h ago`;
}

/** The tile's short age: "4m ago". */
export function shortAgo(iso: string, now: number = Date.now()): string {
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return "";
  const m = Math.max(0, Math.floor((now - t) / 60_000));
  if (m < 1) return "just now";
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ago`;
  return `${Math.floor(h / 24)}d ago`;
}

/** A 24-hour clock time, as the activity log and the mock write it. */
export function clock(iso: string, zone?: string): string {
  return new Date(iso).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
    ...(zone ? { timeZone: zone } : {}),
  });
}

export type Who = "jerv" | "task" | "you";

export function whoOf(a: CameraActivity): Who {
  if (a.actor === "owner") return "you";
  // The door's own switch is the owner's standing okay (W3e), and so is the follow switch.
  if (a.actor === "motion" && a.kind === "cast") return "you";
  if (a.actor === "follow") return "you";
  if (a.actor === "task") return "task";
  return "jerv";
}

/** Who did it, as the row names them: a task by its name. */
export function whoLabel(a: CameraActivity): string {
  const who = whoOf(a);
  if (who === "task") return a.task_name || "A task";
  if (a.actor === "motion" && a.kind === "cast") return "door switch";
  if (a.actor === "follow") return "follow";
  return who;
}

function pos(pan: number | null, tilt: number | null): string {
  return `pan ${Math.round(pan ?? 0)} · tilt ${Math.round(tilt ?? 0)}`;
}

/** A row's headline: the verb in bold, then the rest. */
export function activityTitle(a: CameraActivity): { verb: string; rest: string } {
  if (a.kind === "cast") {
    // A live cast (W3d/W3e): put up, given more time, refused, or the door's own taken off.
    if (a.action === "off") return { verb: "Took", rest: `${a.camera_name} off the TV` };
    if (!a.ok) return { verb: "Couldn't cast", rest: `${a.camera_name} live` };
    if (a.action === "extend") return { verb: "Kept", rest: `${a.camera_name} live on the TV` };
    return { verb: "Cast", rest: `${a.camera_name} live` };
  }
  if (a.kind === "look") {
    if (!a.ok) return { verb: "Couldn't look", rest: `· ${a.camera_name}` };
    return {
      verb: "Looked",
      rest: `· ${a.camera_name}${a.view_name ? `, at ${a.view_name}` : ""}`,
    };
  }
  if (!a.ok) return { verb: "Couldn't move", rest: a.camera_name };
  // A camera following someone (W3h): its start, its turns, and the way back.
  if (a.actor === "follow" && a.action === "follow_start")
    return { verb: "Started following", rest: `with ${a.camera_name}` };
  if (a.actor === "follow" && a.action === "follow")
    return { verb: "Followed", rest: `with ${a.camera_name} to ${pos(a.to_pan, a.to_tilt)}` };
  if (a.action === "home") return { verb: "Moved", rest: `${a.camera_name} home` };
  if (a.view_name) return { verb: "Moved", rest: `${a.camera_name} to ${a.view_name}` };
  return { verb: "Moved", rest: `${a.camera_name} to ${pos(a.to_pan, a.to_tilt)}` };
}

/** The row's second line after who: the time, then the chat it was asked in (or the task's
 *  note, or why it failed). */
export function activitySub(a: CameraActivity, zone?: string): string {
  const parts = [clock(a.created_at, zone)];
  // A cast's detail is its TVs and how long, or how it came off: always worth the line.
  if ((a.kind === "cast" || !a.ok || a.actor === "follow") && a.detail) parts.push(a.detail);
  else if (a.session_title && whoOf(a) === "jerv") parts.push(`“${a.session_title}”`);
  else if (whoOf(a) === "task") parts.push("scheduled task");
  return parts.join(" · ");
}

/** What a row opens: jerv's chat (a task's run is a chat too), else the task, else nothing
 *  (the owner's own moves from this screen have neither). */
export function opensTo(a: CameraActivity): { session: string } | { task: string } | null {
  if (a.session_id) return { session: a.session_id };
  if (a.task_id) return { task: a.task_id };
  return null;
}

/** The line under a camera's name on the wall: the newest thing done with it. */
export function cardLine(rows: readonly CameraActivity[], cameraId: string, zone?: string) {
  const a = rows.find((r) => r.camera_id === cameraId && r.ok);
  if (!a) return null;
  const who = whoOf(a);
  const verb =
    a.kind === "look"
      ? "looked"
      : a.kind !== "cast"
        ? "moved it"
        : a.action === "off"
          ? "took it off the TV"
          : "cast it live";
  const name =
    who === "task"
      ? `${whoLabel(a)} task`
      : a.actor === "motion" && a.kind === "cast"
        ? "The door switch"
        : a.actor === "follow"
          ? "Follow"
          : who === "you"
            ? "You"
            : "jerv";
  const said = who === "jerv" && a.session_title ? ` · “${a.session_title}”` : "";
  return `${name} ${verb} ${clock(a.created_at, zone)}${said}`;
}

/** The launcher tile's second line: how many cameras answer, and when jerv (or a task) last
 *  looked. Null with no cameras, so a box without any shows a bare tile. */
export function camerasTile(
  cameras: readonly CameraStatus[] | null,
  rows: readonly CameraActivity[] | null,
  now: number = Date.now(),
): string | null {
  if (!cameras || cameras.length === 0) return null;
  const online = cameras.filter((c) => c.online).length;
  const count = online === cameras.length ? `${online}` : `${online} of ${cameras.length}`;
  const look = rows?.find((r) => r.kind === "look" && r.ok && r.actor !== "owner");
  if (!look) return count;
  return `${count} · ${look.actor === "task" ? "task" : "jerv"} ${shortAgo(look.created_at, now)}`;
}

export interface ActivityFilter {
  camera: string | null;
  /** A who chip shows only the camera log's rows by them; "events" only motion. */
  who: Who | "events" | null;
}

export const NO_FILTER: ActivityFilter = { camera: null, who: null };

export function filterActivity(
  rows: readonly CameraActivity[],
  f: ActivityFilter,
): CameraActivity[] {
  return rows.filter(
    (r) =>
      (f.camera === null || r.camera_id === f.camera) && (f.who === null || whoOf(r) === f.who),
  );
}

function dayKey(d: Date): string {
  return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
}

export function dayLabel(iso: string, now: number = Date.now()): string {
  const d = new Date(iso);
  const today = new Date(now);
  const yesterday = new Date(now - 86_400_000);
  if (dayKey(d) === dayKey(today)) return "Today";
  if (dayKey(d) === dayKey(yesterday)) return "Yesterday";
  return d.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });
}

/** Rows (newest first) in runs of one day each, labelled. */
export function byDay(
  rows: readonly CameraActivity[],
  now: number = Date.now(),
): { day: string; rows: CameraActivity[] }[] {
  const out: { day: string; rows: CameraActivity[] }[] = [];
  for (const r of rows) {
    const day = dayLabel(r.created_at, now);
    const last = out[out.length - 1];
    if (last && last.day === day) last.rows.push(r);
    else out.push({ day, rows: [r] });
  }
  return out;
}

/** A Blob as bare base64, the shape the cast API takes a picture in. */
export function blobBase64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).replace(/^data:[^,]*,/, ""));
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(blob);
  });
}

/** How long a cast still stays on the TV: the mock's three picks. */
export const CAST_SECONDS = [15, 30, 60] as const;

/** How long a camera stays live on the TV (LAN_CAMERAS_PLAN.md W3d); the last is "until I
 *  stop", bounded box-side at two hours. */
export const LIVE_SECONDS = [60, 300, 900, 7200] as const;
export const LIVE_UNTIL_STOP = 7200;
/** +5 min on a live cast. */
export const LIVE_MORE_S = 300;

export function liveSecondsLabel(s: number): string {
  return s >= LIVE_UNTIL_STOP ? "Until I stop" : `${Math.round(s / 60)} min`;
}

/** A live cast's line on its camera card: where it is up and the time left. */
export function liveLine(live: { until: string; tvs: { name: string }[] }, now: number): string {
  const where = live.tvs.length === 1 ? `On ${live.tvs[0]?.name}` : `On ${live.tvs.length} TVs`;
  // The screen's clock ticks every few seconds, so minutes, not a jumpy m:ss.
  const m = Math.ceil(Math.max(0, Date.parse(live.until) - now) / 60_000);
  const span =
    m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min left` : m >= 1 ? `${m} min left` : "ending";
  return `${where} · ${span}`;
}
