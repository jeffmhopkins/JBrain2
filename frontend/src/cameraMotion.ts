// Motion's words and rules for the camera wall (docs/plans/LAN_CAMERAS_PLAN.md W3c; mocks
// docs/mocks/camera-screens/motion-*.html, drawn over direction B and fitted to the wall), kept
// apart from the screens so they can be tested. The data shapes are W3b's
// (backend/src/jbrain/cameras/motion_rules.py): zones and boxes are percent of the picture.

import type {
  CameraActivity,
  CameraStatus,
  CameraZone,
  DetectionSettings,
  FollowClass,
  FollowRule,
  FollowStatus,
  IgnoreRule,
  MotionAction,
  MotionBox,
  MotionCounts,
  MotionEvent,
  ObjectClass,
  PackageVisit,
  QuietMode,
  WatchRule,
} from "./api/client";
import { clock, dayLabel } from "./cameras";
import { doorTarget } from "./doorTalk";

export const CLASSES: readonly ObjectClass[] = ["person", "vehicle", "animal", "package", "motion"];
/** What the microphone hears: offered to a watch zone only (an ignore zone covers a place in
 *  the picture, and a sound has none), and it needs no dwell or confidence. */
export const SOUND_CLASSES: readonly ObjectClass[] = ["knock", "doorbell", "speech"];

export const CLASS_LABEL: Record<ObjectClass, string> = {
  person: "Person",
  vehicle: "Vehicle",
  animal: "Animal",
  package: "Package",
  motion: "Motion",
  knock: "Knock",
  doorbell: "Doorbell",
  speech: "Speech",
};

export const CLASS_PLURAL: Record<ObjectClass, string> = {
  person: "People",
  vehicle: "Vehicles",
  animal: "Animals",
  package: "Packages",
  motion: "Motion",
  knock: "Knocks",
  doorbell: "The doorbell",
  speech: "Speech",
};

/** A class as a row's headline names it; an unknown one (a newer detector's) as itself. */
export function classLabel(cls: string | undefined): string {
  if (!cls) return "Motion";
  return CLASS_LABEL[cls as ObjectClass] ?? cls.charAt(0).toUpperCase() + cls.slice(1);
}

export const ACTIONS: { action: MotionAction; pick: string; sub: string }[] = [
  {
    action: "wake_jerv",
    pick: "Wake jerv",
    sub: "jerv looks at the still and decides whether to tell you",
  },
  { action: "notify", pick: "Tell me", sub: "No jerv, just the zone and what" },
  { action: "log", pick: "Just log", sub: "Shows in Activity, nobody is told" },
];

const ACTION_SHORT: Record<MotionAction, string> = {
  wake_jerv: "wakes jerv",
  notify: "tells you",
  log: "just logs",
};

export const QUIET_MODES: { mode: QuietMode; label: string }[] = [
  { mode: "jerv_decides", label: "jerv decides" },
  { mode: "log_only", label: "Log only" },
  { mode: "as_usual", label: "As usual" },
];

/** Why motion was dropped, or an alert only logged, in the row's words. */
const REASON_WORDS: Record<string, string> = {
  disabled: "detection off",
  unreachable: "camera didn't answer",
  no_watch_view: "no watch view",
  camera_moving: "camera moving",
  off_watch_view: "off watch view",
  no_zones: "no watch zones",
  nothing_found: "nothing found",
  low_confidence: "not sure enough",
  too_small: "too small",
  ignore_zone: "ignore zone",
  outside_zones: "outside the zones",
  class_not_watched: "not looked for there",
  outside_hours: "outside the zone's hours",
  too_short: "didn't stay",
  quiet_hours: "quiet hours",
  repeat: "same zone again",
  daily_cap: "daily cap reached",
};

export function reasonWord(reason: string): string {
  return REASON_WORDS[reason] ?? reason.replace(/_/g, " ");
}

// --- choices the settings and rules offer, each inside the backend's bounds

export const DWELL_CHOICES = [0, 2, 5, 30] as const;
export const RETURN_CHOICES = [60, 120, 600, null] as const;
export const REPEAT_CHOICES = [0, 60, 300, 900] as const;
export const RETENTION_CHOICES = [3, 7, 30] as const;
export const CAP_CHOICES = [5, 10, 20, 50] as const;

// --- the object model and packages at the door (W3g)

/** The follow's picks (W3h): how long at most, and how long without them before home. */
export const FOLLOW_FOR_CHOICES = [30, 60, 90, 180] as const;
export const FOLLOW_LOST_CHOICES = [5, 10, 30] as const;
export const FOLLOW_PACE_CHOICES = [1, 2, 4] as const;
export const FOLLOW_CLASSES: readonly FollowClass[] = ["person", "vehicle", "animal"];
export const DEFAULT_FOLLOW: FollowRule = {
  enabled: false,
  classes: ["person"],
  mode: "smooth",
  max_follow_s: 90,
  return_after_s: 10,
  move_every_s: 2,
  settle_s: 1.5,
  slow_move_s: 4,
  dead_zone_pct: 15,
  fov_pan_pct: 25,
  fov_tilt_pct: 30,
};

/** The follow's row line: what it does now, or why it does nothing. */
export function followLine(
  rule: FollowRule,
  status: FollowStatus | null | undefined,
  detector: boolean,
): string {
  if (!rule.enabled) return "Off: the camera stays on its watch view";
  if (!detector) return "Needs the object model on: it is how the box knows what to follow";
  if (status?.following) return status.note || "Following now";
  return status?.note || "Turns to keep them in the picture, then goes back";
}

/** How long nobody at the door ends a visit. */
export const GONE_CHOICES = [30, 60, 120, 300] as const;
/** Hours a package may stay out before a second line; null is never. */
export const STILL_OUT_CHOICES = [null, 2, 4, 8] as const;

/** The object model's row: what it does, or why it does nothing now. */
export function detectorLine(on: boolean, ready: boolean | null): string {
  if (!on) return "Off: everything that moves counts as plain motion";
  if (ready === false) return "Not answering: Ops → Update brings it; until then, plain motion";
  if (ready === null) return "Tells people, vehicles and animals apart; not asked yet";
  return "Tells people, vehicles and animals apart, on the box";
}

const PACKAGE_STATES: Record<string, string> = {
  visit: "Someone is at the door",
  pending: "Waiting for jerv to look",
  running: "jerv is looking",
  left: "Package left",
  taken: "Taken",
  none: "Nothing was left",
  failed: "jerv couldn't look",
};

const SKIP_REASONS: Record<string, string> = {
  off_door_view: "the camera pointed away from the door",
  no_door_view: "the door view is gone",
  no_before_still: "there was no still from before",
  unreachable: "the camera didn't answer",
  person_stayed: "someone stayed too long",
  disabled: "package alerts were switched off",
  camera_moving: "the camera was moving",
};

/** A package visit's state in words: *Package left*, *Skipped: the camera pointed away…*. */
export function packageState(v: PackageVisit): string {
  if (v.state === "skipped") return `Not checked: ${SKIP_REASONS[v.reason] ?? v.reason}`;
  if (v.state === "left" && v.closed_at === null && v.reminded_at) return "Still there";
  return PACKAGE_STATES[v.state] ?? v.state;
}

/** "2 s", "1 min", "15 min", "1 h"; null is "Never". */
export function seconds(s: number | null): string {
  if (s === null) return "Never";
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.round(s / 60)} min`;
  return `${Math.round(s / 3600)} h`;
}

// --- events

/** A row's headline: what was seen in bold, then the zone it was in, if any. */
export function eventTitle(e: MotionEvent): { verb: string; rest: string } {
  const verb = classLabel(e.classes[0]);
  // A drop outside every zone says why in its tag; the headline need not say it twice.
  return { verb, rest: e.zone_name ?? "" };
}

export type Tone = "violet" | "steel" | "gray";

const WAKE_STATE: Record<string, string> = {
  pending: "waiting",
  running: "looking",
  sent: "told you",
  quiet: "stayed quiet",
  expired: "told you late",
  failed: "told you",
};

/** What came of an event, as its tag says it: violet for jerv, steel for the phone. */
export function outcomeTag(e: MotionEvent): { text: string; tone: Tone } {
  if (e.outcome === "wake") {
    const state = e.alert_state ? WAKE_STATE[e.alert_state] : undefined;
    return { text: state ? `woke jerv · ${state}` : "woke jerv", tone: "violet" };
  }
  if (e.outcome === "notify") return { text: "told you", tone: "steel" };
  if (e.outcome === "logged") {
    return { text: e.reason ? `logged · ${reasonWord(e.reason)}` : "logged", tone: "gray" };
  }
  return { text: reasonWord(e.reason || "nothing_found"), tone: "gray" };
}

/** "Person 91%": the label on an event's box. */
export function boxLabel(e: MotionEvent): string {
  const what = classLabel(e.classes[0]);
  return e.confidence === null ? what : `${what} ${Math.round(e.confidence * 100)}%`;
}

/** Today's date as the counts API keys it, in the owner's zone. */
export function dayKeyIn(timezone: string, now: number = Date.now()): string {
  try {
    return new Intl.DateTimeFormat("en-CA", { timeZone: timezone }).format(new Date(now));
  } catch {
    return new Date(now).toISOString().slice(0, 10);
  }
}

/** Whether a time falls on today in `timezone`, the owner's day the counts API counts in. */
export function todayIn(iso: string, timezone: string, now: number = Date.now()): boolean {
  const at = Date.parse(iso);
  return !Number.isNaN(at) && dayKeyIn(timezone, at) === dayKeyIn(timezone, now);
}

export interface TodayCounts {
  motion: number;
  dropped: number;
  logged: number;
  notify: number;
  woke: number;
}

export function todayCounts(counts: MotionCounts | null, now: number = Date.now()): TodayCounts {
  const zero = { motion: 0, dropped: 0, logged: 0, notify: 0, woke: 0 };
  if (!counts) return zero;
  const day = counts.days.find((d) => d.day === dayKeyIn(counts.timezone, now));
  if (!day) return zero;
  return {
    motion: day.motion,
    dropped: day.dropped,
    logged: day.logged,
    notify: day.notify,
    woke: day.wake,
  };
}

export interface DropWhy {
  key: string;
  /** "Street (ignore zone)", "Nothing found": the Dropped sheet's line. */
  label: string;
  /** "Street", "nothing found": the folded row's word. */
  short: string;
  count: number;
}

/** Why a run of dropped motion was dropped, most first: an ignore zone by its name. */
export function dropReasons(events: readonly MotionEvent[]): DropWhy[] {
  const by = new Map<string, DropWhy>();
  for (const e of events) {
    const reason = e.reason || "nothing_found";
    const zone = reason === "ignore_zone" ? e.zone_name : null;
    const key = zone ? `${reason}:${zone}` : reason;
    const had = by.get(key);
    if (had) {
      had.count += 1;
      continue;
    }
    const word = reasonWord(reason);
    by.set(key, {
      key,
      label: zone ? `${zone} (ignore zone)` : word.charAt(0).toUpperCase() + word.slice(1),
      short: zone ?? word,
      count: 1,
    });
  }
  return [...by.values()].sort((a, b) => b.count - a.count);
}

/** The folded row's second line: "Street 51 · nothing found 11 · camera moving 2". */
export function dropSummary(events: readonly MotionEvent[], most = 3): string {
  return dropReasons(events)
    .slice(0, most)
    .map((w) => `${w.short} ${w.count}`)
    .join(" · ");
}

/** "11:05 to 14:40", oldest first, or one time for one event. */
export function timeSpan(events: readonly MotionEvent[], zone?: string): string {
  const first = events[events.length - 1];
  const last = events[0];
  if (!first || !last) return "";
  const a = clock(first.created_at, zone);
  const b = clock(last.created_at, zone);
  return a === b ? a : `${a} to ${b}`;
}

// --- the Activity feed: the camera log, motion events and folded runs of dropped motion

export type FeedItem =
  | { kind: "activity"; at: string; key: string; a: CameraActivity }
  | { kind: "event"; at: string; key: string; e: MotionEvent }
  | { kind: "dropped"; at: string; key: string; events: MotionEvent[] };

/** Rows newest first, by day; dropped events next to each other on one day fold into one
 *  row, so a busy street is a line, not two hundred. */
export function buildFeed(
  activity: readonly CameraActivity[],
  events: readonly MotionEvent[],
  now: number = Date.now(),
): { day: string; items: FeedItem[] }[] {
  const flat: FeedItem[] = [
    ...activity.map((a) => ({ kind: "activity" as const, at: a.created_at, key: `a-${a.id}`, a })),
    ...events.map((e) => ({ kind: "event" as const, at: e.created_at, key: `e-${e.id}`, e })),
  ].sort((x, y) => byTime(y.at, x.at));
  const out: { day: string; items: FeedItem[] }[] = [];
  for (const item of flat) {
    const day = dayLabel(item.at, now);
    let group = out[out.length - 1];
    if (!group || group.day !== day) {
      group = { day, items: [] };
      out.push(group);
    }
    const last = group.items[group.items.length - 1];
    if (item.kind === "event" && item.e.outcome === "dropped") {
      if (last?.kind === "dropped") last.events.push(item.e);
      else
        group.items.push({ kind: "dropped", at: item.at, key: `d-${item.e.id}`, events: [item.e] });
      continue;
    }
    group.items.push(item);
  }
  return out;
}

/** Two of the API's times in order, as instants: a page's times needn't share one offset or
 *  one count of fraction digits, so their text doesn't sort. Unreadable ones sort first. */
export function byTime(a: string, b: string): number {
  return (Date.parse(a) || 0) - (Date.parse(b) || 0);
}

/** The oldest time both lists cover: past it, the list with more to page could still hold
 *  rows that belong between the shown ones, so nothing older than it is shown yet. */
export function feedFloor(
  activity: readonly CameraActivity[],
  activityMore: boolean,
  events: readonly MotionEvent[],
  eventsMore: boolean,
): string | null {
  const ends: string[] = [];
  const lastA = activity[activity.length - 1];
  const lastE = events[events.length - 1];
  if (activityMore && lastA) ends.push(lastA.created_at);
  if (eventsMore && lastE) ends.push(lastE.created_at);
  if (ends.length === 0) return null;
  return ends.sort(byTime)[ends.length - 1] ?? null;
}

// --- zones and the picture

export type Pt = [number, number];

function clamp(n: number): number {
  return Math.max(0, Math.min(100, Math.round(n * 10) / 10));
}

/** A tap on the picture in percent of it, clamped to the frame. */
export function pctOf(
  clientX: number,
  clientY: number,
  rect: DOMRect | { left: number; top: number; width: number; height: number },
): Pt {
  const x = rect.width ? ((clientX - rect.left) / rect.width) * 100 : 0;
  const y = rect.height ? ((clientY - rect.top) / rect.height) * 100 : 0;
  return [clamp(x), clamp(y)];
}

/** A box dragged from one corner to the other, as the four corners a zone keeps. */
export function boxFrom(a: Pt, b: Pt): Pt[] {
  const [x0, x1] = [Math.min(a[0], b[0]), Math.max(a[0], b[0])];
  const [y0, y1] = [Math.min(a[1], b[1]), Math.max(a[1], b[1])];
  return [
    [x0, y0],
    [x1, y0],
    [x1, y1],
    [x0, y1],
  ];
}

/** An event's box grown a little on each side, as an ignore zone's corners: the same thing
 *  rarely stands in quite the same place twice. */
export function zoneAround(box: MotionBox, pad = 4): Pt[] {
  return boxFrom(
    [clamp(box.x - pad), clamp(box.y - pad)],
    [clamp(box.x + box.w + pad), clamp(box.y + box.h + pad)],
  );
}

/** The most corners a zone keeps: the API's MAX_ZONE_POINTS (cameras/motion_rules.py). */
export const MAX_ZONE_POINTS = 32;

/** The longest zone name the API takes: its MAX_NAME_CHARS * 2 (api/camera_motion.py). */
export const MAX_ZONE_NAME = 80;

/** Whether a tap lands on the first corner, which closes the shape. Points are percent of
 *  each axis, so the height's tolerance is scaled by the picture's width over its height to
 *  make the target as tall as it is wide on screen. */
export function closesAt(p: Pt, first: Pt | undefined, aspect = 16 / 9, tol = 4): boolean {
  if (!first) return false;
  return Math.abs(p[0] - first[0]) <= tol && Math.abs(p[1] - first[1]) <= tol * aspect;
}

/** Whether a drawn shape has any area: the box refuses a zone without it. */
export function hasArea(points: readonly Pt[]): boolean {
  if (points.length < 3) return false;
  let a = 0;
  for (let i = 0; i < points.length; i++) {
    const [x1, y1] = points[i] as Pt;
    const [x2, y2] = points[(i + 1) % points.length] as Pt;
    a += x1 * y2 - x2 * y1;
  }
  return Math.abs(a / 2) >= 0.01;
}

export function svgPoints(points: readonly Pt[]): string {
  return points.map(([x, y]) => `${x},${y}`).join(" ");
}

/** Where an event stood: the bottom-center of its box, as the rules engine places it. */
export function footOf(box: MotionBox): Pt {
  return [box.x + box.w / 2, box.y + box.h];
}

/** A watch zone's rule; null for an ignore zone. The kind says which shape `rule` has. */
export function watchRule(z: CameraZone): WatchRule | null {
  return z.kind === "watch" ? (z.rule as WatchRule) : null;
}

/** A zone's row line: "Watch · Person, Package · wakes jerv", "Ignore · everything". */
export function zoneSummary(z: CameraZone): string {
  const w = watchRule(z);
  if (w) {
    const what = w.classes.length ? w.classes.map(classLabel).join(", ") : "nothing";
    const bits = ["Watch", what];
    if (w.min_dwell_s > 0) bits.push(`stays ${seconds(w.min_dwell_s)}`);
    if (w.hours) bits.push(`${w.hours.start}–${w.hours.end}`);
    bits.push(ACTION_SHORT[w.action]);
    if (w.answer) bits.push("answers the door");
    return bits.join(" · ");
  }
  // null is everything; an empty list (the API allows one) drops nothing at all.
  const classes = (z.rule as IgnoreRule).classes;
  if (classes === null || classes === undefined) return "Ignore · everything";
  if (classes.length === 0) return "Ignore · nothing";
  return `Ignore · ${classes.map((c) => classLabel(c).toLowerCase()).join(", ")}`;
}

/** Every class some watch zone alerts on: what the camera looks for. */
export function lookingFor(zones: readonly CameraZone[]): ObjectClass[] {
  const seen = new Set<ObjectClass>();
  for (const z of zones) for (const c of watchRule(z)?.classes ?? []) seen.add(c);
  return [...CLASSES, ...SOUND_CLASSES].filter((c) => seen.has(c));
}

/** How many watch zones end in each action: who hears about this camera. */
export function whoHears(zones: readonly CameraZone[]): Record<MotionAction, number> {
  const out: Record<MotionAction, number> = { wake_jerv: 0, notify: 0, log: 0 };
  for (const z of zones) {
    const w = watchRule(z);
    if (w) out[w.action] += 1;
  }
  return out;
}

export function zoneCounts(zones: readonly CameraZone[]): string {
  const watch = zones.filter((z) => z.kind === "watch").length;
  const ignore = zones.length - watch;
  if (zones.length === 0) return "None yet";
  return [watch && `${watch} watch`, ignore && `${ignore} ignore`].filter(Boolean).join(" · ");
}

// --- the camera card

/** Detection is on, the camera has a watch view, and it points somewhere else: its alerts are
 *  paused until it goes back. */
export function notWatching(c: CameraStatus, s: DetectionSettings | null | undefined): boolean {
  return !!s?.enabled && !!c.watch_view && c.online && c.view !== c.watch_view;
}

/** The amber note's second half: when the box sends it back, counted from its last move. */
export function backLine(
  c: CameraStatus,
  s: DetectionSettings,
  activity: readonly CameraActivity[],
  now: number = Date.now(),
): string {
  const watch = c.watch_view ?? "";
  if (s.return_after_s === null) return `Stays until it's sent back to ${watch}`;
  const move = activity.find((a) => a.camera_id === c.id && a.kind === "move" && a.ok);
  if (!move) return `Back to ${watch} after ${seconds(s.return_after_s)} still`;
  const left = Date.parse(move.created_at) + s.return_after_s * 1000 - now;
  if (Number.isNaN(left) || left <= 0) return `Going back to ${watch}`;
  const m = Math.floor(left / 60_000);
  const sec = Math.floor((left % 60_000) / 1000);
  return `Back to ${watch} in ${m}:${String(sec).padStart(2, "0")}`;
}

// --- notifications

declare global {
  interface Window {
    /** A host app's notification tap: open what `kind` and `ref` name; false when nothing. */
    __jbrainNotification?: ((kind: string, ref: string) => boolean) | undefined;
  }
}

const NOTIFICATION_REF = /^[A-Za-z0-9_-]{1,64}$/;

export type NotificationTarget =
  | { event: string }
  | { session: string }
  | { package: string }
  | { door: { camera: string; talk: string } };

/** Where a tapped notification goes: a motion alert to its event, a woken jerv's line to its
 *  Camera alerts chat, a package alert to its visit (the after still), a door conversation's
 *  word to that camera's live view. Other kinds keep
 *  opening the app as they did. */
export function notificationTarget(kind: string, ref: string): NotificationTarget | null {
  // A conversation at the door opens that camera's live view (DOOR_TALK_PLAN.md A4).
  const door = doorTarget(kind, ref);
  if (door) return { door };
  // A ref is an id the box made (a uuid or a short token); anything else is not ours to open.
  if (!NOTIFICATION_REF.test(ref)) return null;
  if (kind === "camera_motion") return { event: ref };
  if (kind === "camera_alert") return { session: ref };
  if (kind === "camera_package") return { package: ref };
  return null;
}

/** A notification tap handed over as the page's address: `?notify=<kind>&ref=<ref>`. */
export function notificationFromUrl(search: string): { kind: string; ref: string } | null {
  const q = new URLSearchParams(search);
  const kind = q.get("notify");
  const ref = q.get("ref");
  return kind && ref ? { kind, ref } : null;
}
