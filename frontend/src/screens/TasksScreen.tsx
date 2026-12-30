// The Tasks surface — saved prompts that spawn an agent session on a schedule or on
// demand. Organization is GUI Direction B (docs/mocks/task-grouping/b-chips-move-sheet):
// grouping is a *filter* (a chip row switches buckets), filing a task is a deliberate
// ⋯ → Move-to sheet (never a drag across the screen), and an Organize toggle arms a
// lightweight reorder *within the current view* (drag the grip, or arrow-key it) plus
// inline rename / delete of the owner's groups. In the "All" view each category
// header folds its cards away — a device-local, persisted collapse (see tasks/collapsed).
// Cards still read "agent · schedule" with an enable toggle + next/last-run meta and
// the docked "latest result" band.
// Reflects live state — cards come from /api/tasks, buckets from /api/task-groups.

import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { Initial, MODES, SharedPadsSheet } from "../agent/SharedPads";
import {
  ApiError,
  type BoxWatch,
  type CastTv,
  type CommandKey,
  type DeviceTransition,
  type FutureTaskBoard,
  type FutureTaskRow,
  type LanDevices,
  type PlaceGeofence,
  type PlaceTransition,
  type RuleDraft,
  type RuleGroup,
  type ScheduleFreq,
  type ScheduleKind,
  type SharedPad,
  type SharedPadMode,
  type Task,
  type TaskAgent,
  type TaskAttachment,
  type TaskGroup,
  type TaskInput,
  type TaskRun,
  type TileTracker,
  type WidgetTasks,
  api,
} from "../api/client";
import { useBackLayer } from "../backLayers";
import { CommandKeySheet } from "../components/CommandKeySheet";
import { EngineBanner } from "../components/EngineBanner";
import { MoveTaskSheet } from "../components/MoveTaskSheet";
import { PickOne } from "../components/PickOne";
import { Sheet } from "../components/Sheet";
import {
  BellIcon,
  CheckIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  ClipIcon,
  ClockIcon,
  GripIcon,
  MoreIcon,
  PencilIcon,
  PlayIcon,
  PlusIcon,
  PuzzleIcon,
  RefreshIcon,
  ReorderIcon,
  ShieldCheckIcon,
  StopIcon,
  TrashIcon,
  XIcon,
} from "../components/icons";
import { DeviceTrigger } from "../tasks/DeviceTrigger";
import { FutureTaskSheet } from "../tasks/FutureTaskSheet";
import { RuleBlocks, SayIt, tidyRule } from "../tasks/TriggerRule";
import { UpcomingSection, upcomingCount } from "../tasks/Upcoming";
import { WatchingSection } from "../tasks/Watching";
import { WidgetTasksSection } from "../tasks/WidgetTasks";
import { UNGROUPED_KEY, loadCollapsed, writeCollapsed } from "../tasks/collapsed";
import { isUnviewed, loadViewed, writeViewed } from "../tasks/viewed";
import { TaskAttachmentsFlow, attachmentsSummary } from "./TaskAttachments";

// What the server records as a stopped run's error (tasks/runner.py STOPPED_ERROR).
const STOPPED_ERROR = "Stopped before it finished";

function errorMessage(err: unknown): string {
  return err instanceof ApiError ? err.message : "Request failed. Is the server reachable?";
}

// The agents that can hold the owner's yes to follow his location, so a place trigger can run.
const PLACE_AGENTS: readonly TaskAgent[] = ["jerv", "curator"];

const AGENT_LABEL: Record<TaskAgent, string> = {
  jerv: "Jerv",
  curator: "Curator",
  teacher: "Teacher",
  archivist: "Archivist",
  jmolt_observer: "jmolt observer",
};
const AGENT_DESC: Record<TaskAgent, string> = {
  jerv: "Web chatbot — reads the open internet, not your notes.",
  curator: "Your Full Brain — reads your notes, facts, lists.",
  teacher: "A Socratic tutor — works from the prompt only.",
  archivist: "Organizes your Gmail — labels and archives, never deletes.",
  jmolt_observer: "Read-only lens on jmolt — reviews its nights, notes, and actions.",
};
const DAY_LABELS = ["S", "M", "T", "W", "T", "F", "S"]; // Sunday=0 … Saturday=6
const DAY_KEYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"]; // stable keys for the chips

/** The chip filter value: everything, one group, or the trailing ungrouped bucket. */
const ALL = "all";
const UNGROUPED = "ungrouped";
const UPCOMING = "upcoming";
const WATCHING = "watching";
const WIDGETS = "widgets";

function fmtAgo(iso: string): string {
  const s = Math.round((Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 45) return "just now";
  const m = Math.round(s / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.round(m / 60);
  if (h < 24) return `${h}h ago`;
  return `${Math.round(h / 24)}d ago`;
}

function fmtNext(iso: string): string {
  const diff = new Date(iso).getTime() - Date.now();
  if (diff <= 0) return "due now";
  const m = Math.round(diff / 60000);
  if (m < 60) return `in ${Math.max(1, m)}m`;
  const h = Math.round(m / 60);
  if (h < 24) return `in ${h}h`;
  return `in ${Math.round(h / 24)}d`;
}

/** Saved places by id, for naming a place task's place on its card. Empty until read. */
const PlaceNames = createContext<Record<string, string>>({});
/** The owner's Tiles by id, for naming a Tile's place task on its card. */
const TileNames = createContext<Record<string, string>>({});
/** The watched devices' names by id, for naming a device task's device on its card. */
const DeviceNames = createContext<Record<string, string>>({});

/** "When I arrive at Home" / "When I leave Work", or for a Tile "When Keys arrives at Home". */
function placeLabel(
  transition: PlaceTransition | null | undefined,
  name: string,
  tile?: string | null,
): string {
  if (tile) return `When ${tile} ${transition === "exit" ? "leaves" : "arrives at"} ${name}`;
  return `When I ${transition === "exit" ? "leave" : "arrive at"} ${name}`;
}

/** The schedule headline, e.g. "Weekdays · 7:00" or "Once · Jun 26, 9:00". */
function scheduleLabel(
  t: Task,
  places: Record<string, string> = {},
  tiles: Record<string, string> = {},
  devices: Record<string, string> = {},
): string {
  if (t.schedule_kind === "on_demand") return "On demand";
  if (t.schedule_kind === "on_place") {
    const id = t.place_entity_id ?? "";
    const tile = t.place_tile_uuid ? (tiles[t.place_tile_uuid] ?? "a Tile") : null;
    return placeLabel(t.place_transition, places[id] ?? "a saved place", tile);
  }
  if (t.schedule_kind === "on_device") {
    return deviceLabel(t.device_transition, t.device_id, devices[t.device_id ?? ""]);
  }
  if (t.schedule_kind === "on_command") {
    // The word is the headline because it is what the owner actually keys into a radio.
    return `On command · ${t.command_word ?? "—"} · ${commandArmed(t)}`;
  }
  if (t.schedule_kind === "once") {
    if (!t.run_at) return "Once";
    const d = new Date(t.run_at);
    return `Once · ${d.toLocaleDateString([], { month: "short", day: "numeric" })}, ${d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}`;
  }
  const time = t.schedule_time ?? "";
  if (t.schedule_freq === "daily") return `Daily · ${time}`;
  if (t.schedule_freq === "weekdays") return `Weekdays · ${time}`;
  const days = t.schedule_days.map((d) => DAY_LABELS[d]).join("");
  return `Weekly ${days} · ${time}`;
}

/** A device task's headline: "When Jeff's Pixel goes offline", or "a device" until the
 * watched devices are read (they live behind the location firewall on their own routes). */
function deviceLabel(
  transition: DeviceTransition | null | undefined,
  id?: string | null,
  name?: string,
): string {
  if (!id) return "When a device changes · no longer watched";
  const who = name ?? "a device";
  return transition === "online" ? `When ${who} comes back online` : `When ${who} goes offline`;
}

/** When a command is LISTENING, in the words the mock uses. The days matter: a command
 * armed Mon–Fri and one armed daily used to read identically here, which is the same
 * class of omission as a health line that cannot tell quiet from dead. */
function commandArmed(t: Task): string {
  if (t.command_once) return "armed once";
  if (!t.command_from || !t.command_until) return "armed always";
  return `armed ${commandDaysLabel(t.command_days)} ${t.command_from}–${t.command_until}`;
}

function commandDaysLabel(days: number[]): string {
  if (days.length === 0 || days.length === 7) return "daily";
  const sorted = [...days].sort((a, b) => a - b);
  if (sorted.join() === "1,2,3,4,5") return "weekdays";
  return sorted.map((d) => DAY_LABELS[d]).join("");
}

/** The dim status + next-run meta under the headline. */
function metaLine(t: Task): string {
  const parts: string[] = [];
  if (!t.enabled) parts.push("paused");
  else if (t.schedule_kind === "on_demand") parts.push("run it any time");
  else if (t.schedule_kind === "on_place") parts.push("armed");
  else if (t.schedule_kind === "on_device") parts.push(t.device_id ? "armed" : "never fires");
  else if (t.schedule_kind === "on_command") {
    // A lockout is the one thing on this card the owner has to act on, so it displaces
    // everything else rather than sitting third in a list of statuses.
    parts.push(t.command_locked ? "locked — too many failed attempts" : "armed");
  } else parts.push("scheduled");
  if (t.enabled && t.next_run_at) parts.push(`next ${fmtNext(t.next_run_at)}`);
  else if (t.last_run_at) parts.push(`last ran ${fmtAgo(t.last_run_at)}`);
  return parts.join(" · ");
}

function runDot(status: TaskRun["status"]): string {
  return status === "error" ? "failed" : status === "running" ? "running" : "ok";
}

/** The card's "latest result" band — a one-tap dock to the newest run's session,
 * shown only while that result is unviewed. Once its session has been opened on this
 * device the band disappears and the card collapses to its header; the full run
 * history still lives in the expanded body. A task that has never run shows an inert
 * "No runs yet" placeholder. */
function TaskBand({
  task,
  unviewed,
  onOpenRun,
}: {
  task: Task;
  unviewed: boolean;
  onOpenRun: (run: TaskRun) => void;
}) {
  const latest = task.latest_run;
  if (latest === null) {
    return (
      <div className="task-band empty">
        <span className="task-bd idle" aria-hidden="true" />
        <span className="task-bt">No runs yet</span>
      </div>
    );
  }
  if (!unviewed) return null;
  const text =
    latest.status === "error" ? (latest.error ?? "failed") : latest.summary || "(no output)";
  const dot =
    latest.status === "error" ? "failed" : latest.status === "running" ? "running" : "new";
  const body = (
    <>
      <span className={`task-bd ${dot}`} aria-hidden="true" />
      <span className="task-bt">
        <span className="task-band-new">NEW</span>
        {text}
      </span>
      <span className="task-bm">
        {latest.step_count > 0
          ? `${latest.step_count} turn${latest.step_count === 1 ? "" : "s"} · `
          : ""}
        {fmtAgo(latest.started_at)}
      </span>
    </>
  );
  if (latest.session_id === null) {
    return <div className="task-band inert unviewed">{body}</div>;
  }
  return (
    <button
      type="button"
      className="task-band unviewed"
      onClick={() => onOpenRun(latest)}
      aria-label={`Open latest session: ${text}`}
    >
      {body}
      <ChevronRightIcon size={15} />
    </button>
  );
}

interface CardProps {
  task: Task;
  open: boolean;
  running: boolean;
  reordering: boolean;
  unviewed: boolean;
  runs: TaskRun[] | null;
  onToggleOpen: () => void;
  onFlip: () => void;
  onRun: () => void;
  /** Ends the in-flight run, scheduled or manual. Shown only while one is running. */
  onStop: () => void;
  onEdit: () => void;
  onMove: () => void;
  /** Radio commands only: make a new key (the old one stops working) and clear a
   * lockout. Both are here rather than in the editor because they are ACTS, not
   * settings — saving an edit must never silently re-key the truck. */
  onNewKey: () => void;
  onUnlock: () => void;
  onOpenRun: (run: TaskRun) => void;
  onDragStart: (e: React.PointerEvent) => void;
  onNudge: (dir: -1 | 1) => void;
}

function TaskCard({
  task,
  open,
  running,
  reordering,
  unviewed,
  runs,
  onToggleOpen,
  onFlip,
  onRun,
  onStop,
  onEdit,
  onMove,
  onNewKey,
  onUnlock,
  onOpenRun,
  onDragStart,
  onNudge,
}: CardProps) {
  const placeNames = useContext(PlaceNames);
  const tileNames = useContext(TileNames);
  const deviceNames = useContext(DeviceNames);
  const dot = running ? "running" : !task.enabled ? "idle" : "ok";
  return (
    <div
      className={`task-card${task.enabled ? "" : " off"}${open ? " open" : ""}${reordering ? " reordering" : ""}`}
      data-task-id={task.id}
    >
      <div className="task-head">
        {reordering && (
          <button
            type="button"
            className="task-grab"
            aria-label={`Reorder ${task.name || "task"} (drag, or use the arrow keys)`}
            onPointerDown={onDragStart}
            onKeyDown={(e) => {
              if (e.key === "ArrowUp") {
                e.preventDefault();
                onNudge(-1);
              } else if (e.key === "ArrowDown") {
                e.preventDefault();
                onNudge(1);
              }
            }}
          >
            <GripIcon size={18} />
          </button>
        )}
        <button type="button" className="task-headbtn" onClick={onToggleOpen} disabled={reordering}>
          <span className={`task-dot ${dot}`} aria-hidden="true" />
          <span className="task-main">
            <span className="task-name">{task.name || "Untitled task"}</span>
            <span className="task-when">
              <span className={`task-ag ${task.agent}`}>
                {AGENT_LABEL[task.agent]}
                {task.agent === "curator" && task.domain_scopes.length > 0
                  ? ` · ${task.domain_scopes.length === 4 ? "everything" : task.domain_scopes.join(", ")}`
                  : ""}
              </span>
              <span>{scheduleLabel(task, placeNames, tileNames, deviceNames)}</span>
            </span>
            <span className="task-meta">{metaLine(task)}</span>
          </span>
          {!reordering && <ChevronRightIcon size={15} />}
        </button>
        {!reordering && (
          <>
            <button
              type="button"
              role="switch"
              aria-checked={task.enabled}
              aria-label={`${task.enabled ? "Pause" : "Resume"} ${task.name || "task"}`}
              className="task-sw"
              onClick={onFlip}
            >
              <span className="task-knob" />
            </button>
            <button
              type="button"
              className="task-kebab"
              aria-label={`Move ${task.name || "task"} to a group`}
              onClick={onMove}
            >
              <MoreIcon size={18} />
            </button>
          </>
        )}
      </div>
      {open && !reordering && (
        <div className="task-body">
          <div className="task-blab">Prompt</div>
          <div className="task-prompt">{task.prompt}</div>
          {cardAllowance(task) && <p className="task-allow">{cardAllowance(task)}</p>}
          <div className="task-blab">Recent runs → sessions</div>
          {runs === null ? (
            <p className="muted task-norun">Loading runs…</p>
          ) : runs.length === 0 ? (
            <p className="muted task-norun">No runs yet.</p>
          ) : (
            runs.map((r) =>
              r.session_id ? (
                <button
                  type="button"
                  key={r.id}
                  className="task-run task-run-link"
                  onClick={() => onOpenRun(r)}
                  aria-label={`Open session: ${r.summary || r.status}`}
                >
                  <span className={`task-rd ${runDot(r.status)}`} aria-hidden="true" />
                  <span className="task-rt">
                    {r.status === "error" ? (r.error ?? "failed") : r.summary || "(no output)"}
                  </span>
                  <span className="task-rm">
                    {r.step_count > 0
                      ? `${r.step_count} turn${r.step_count === 1 ? "" : "s"} · `
                      : ""}
                    {fmtAgo(r.started_at)}
                  </span>
                  <ChevronRightIcon size={14} />
                </button>
              ) : (
                <div key={r.id} className="task-run">
                  <span className={`task-rd ${runDot(r.status)}`} aria-hidden="true" />
                  <span className="task-rt">
                    {r.status === "error" ? (r.error ?? "failed") : r.summary || "(no output)"}
                  </span>
                  <span className="task-rm">
                    {r.step_count > 0
                      ? `${r.step_count} turn${r.step_count === 1 ? "" : "s"} · `
                      : ""}
                    {fmtAgo(r.started_at)}
                  </span>
                </div>
              ),
            )
          )}
          {task.schedule_kind === "on_command" && (
            <div className="task-cmd">
              <span className="task-cmdline">
                Heard <b>{task.command_word}</b>
                {task.command_callsign ? ` from ${task.command_callsign}` : " from any station"} ·{" "}
                {task.command_counter} code
                {task.command_counter === 1 ? "" : "s"} used
                {task.command_failures > 0 ? ` · ${task.command_failures} failed` : ""}
              </span>
              {task.command_locked && (
                <span className="task-cmdlock">
                  Locked after too many failed attempts. Nothing will fire until you unlock it.
                </span>
              )}
            </div>
          )}
          <div className="task-acts">
            <button type="button" onClick={onEdit}>
              <PencilIcon size={14} />
              Edit
            </button>
            {task.schedule_kind === "on_command" && task.command_locked && (
              <button type="button" onClick={onUnlock}>
                Unlock
              </button>
            )}
            {task.schedule_kind === "on_command" && (
              <button type="button" onClick={onNewKey}>
                New key
              </button>
            )}
            <button
              type="button"
              className={`task-runbtn${running ? " running" : ""}`}
              disabled={running || !task.enabled}
              onClick={onRun}
            >
              {running ? <RefreshIcon size={14} /> : <PlayIcon size={14} />}
              {running ? "running…" : "Run now"}
            </button>
            {running && (
              <button type="button" className="task-stopbtn" onClick={onStop}>
                <StopIcon size={14} />
                Stop
              </button>
            )}
          </div>
        </div>
      )}
      <TaskBand task={task} unviewed={unviewed} onOpenRun={onOpenRun} />
    </div>
  );
}

// ---- the editor ----

const SCOPE_PRESETS: { id: string; label: string; set: string[] | null }[] = [
  {
    id: "everything",
    label: "Everything",
    set: ["general", "health", "finance", "location"],
  },
  { id: "general", label: "General", set: ["general"] },
  { id: "medical", label: "Medical", set: ["general", "health"] },
  { id: "financial", label: "Financial", set: ["general", "finance"] },
  { id: "custom", label: "Custom…", set: null },
];
const DOMAINS: { code: string; label: string }[] = [
  { code: "general", label: "General" },
  { code: "health", label: "Medical" },
  { code: "finance", label: "Financial" },
  { code: "location", label: "Location" },
];

interface Draft {
  id: string | null;
  name: string;
  prompt: string;
  agent: TaskAgent;
  scopes: string[];
  kind: ScheduleKind;
  freq: ScheduleFreq;
  days: number[];
  time: string;
  date: string;
  notifyPush: boolean;
  homeCard: boolean;
  enabled: boolean;
  /** The radio command (kind `on_command`). `word` is what gets keyed into a mobile
   * head; `callsign` narrows who is worth listening to and is not a credential. */
  word: string;
  callsign: string;
  /** The arming window. "always" is the default; "window" adds days + a time range,
   * evaluated when a command arrives rather than when the task would run. */
  armed: "always" | "once" | "window";
  commandDays: number[];
  from: string;
  until: string;
  /** What a jerv run may do without a card (tasks/allowances.py on the box). */
  castTvs: string[];
  searchChats: boolean;
  toolsOff: ToolGroup[];
  /** Opt-in groups switched on (off unless listed). */
  toolsOn: OptInGroup[];
  /** Shared pads its runs may use, by id; a pad left out is Off. */
  sharedPads: Record<string, "read" | "edit">;
  taskPad: boolean;
  foodLog: boolean;
  /** The saved place and the crossing that fire it (kind `on_place`). */
  placeId: string;
  placeTransition: PlaceTransition;
  /** Whose crossing: one of the owner's Tiles by id, or "" for their own phone. */
  placeTile: string;
  /** The "only if" rule a crossing must also meet (src/tasks/TriggerRule.tsx). */
  conditions: RuleGroup | null;
  /** The watched device and its change (kind `on_device`, tasks/DeviceTrigger.tsx). */
  deviceId: string;
  deviceTransition: DeviceTransition;
  /** A device task whose device the owner stopped watching: it may save without one. */
  deviceOrphan: boolean;
}

function tomorrowISODate(): string {
  const d = new Date(Date.now() + 86400000);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function draftFrom(task: Task | null): Draft {
  if (task === null) {
    return {
      id: null,
      name: "",
      prompt: "",
      agent: "jerv",
      scopes: ["general", "health", "finance", "location"],
      kind: "repeat",
      freq: "weekdays",
      days: [1, 2, 3, 4, 5],
      time: "07:00",
      date: tomorrowISODate(),
      notifyPush: true,
      homeCard: true,
      enabled: true,
      word: "",
      callsign: "",
      armed: "always",
      commandDays: [1, 2, 3, 4, 5],
      from: "06:00",
      until: "09:00",
      castTvs: [],
      searchChats: false,
      toolsOff: [],
      toolsOn: [],
      sharedPads: {},
      taskPad: false,
      foodLog: true,
      placeId: "",
      placeTransition: "enter",
      placeTile: "",
      conditions: null,
      deviceId: "",
      deviceTransition: "offline",
      deviceOrphan: false,
    };
  }
  return {
    id: task.id,
    name: task.name,
    prompt: task.prompt,
    agent: task.agent,
    scopes: task.domain_scopes.length ? task.domain_scopes : ["general"],
    kind: task.schedule_kind,
    freq: task.schedule_freq ?? "weekdays",
    days: task.schedule_days.length ? task.schedule_days : [1, 2, 3, 4, 5],
    time: task.schedule_time ?? "07:00",
    date: task.run_at ? task.run_at.slice(0, 10) : tomorrowISODate(),
    notifyPush: task.notify_push,
    homeCard: task.home_card,
    enabled: task.enabled,
    word: task.command_word ?? "",
    callsign: task.command_callsign ?? "",
    armed: task.command_once
      ? "once"
      : task.command_from && task.command_until
        ? "window"
        : "always",
    commandDays: task.command_days.length ? task.command_days : [1, 2, 3, 4, 5],
    from: task.command_from ?? "06:00",
    until: task.command_until ?? "09:00",
    castTvs: task.allowances?.cast_tvs ?? [],
    searchChats: task.allowances?.search_chats ?? false,
    toolsOff: task.allowances?.tools_off ?? [],
    toolsOn: (task.allowances?.tools_on ?? []).filter((g): g is OptInGroup =>
      OPT_IN_GROUPS.some((o) => o.id === g),
    ),
    sharedPads: task.allowances?.shared_pads ?? {},
    taskPad: task.allowances?.task_pad ?? false,
    foodLog: task.allowances?.food_log !== false,
    placeId: task.place_entity_id ?? "",
    placeTransition: task.place_transition ?? "enter",
    placeTile: task.place_tile_uuid ?? "",
    conditions: task.conditions ?? null,
    deviceId: task.device_id ?? "",
    deviceTransition: task.device_transition ?? "offline",
    deviceOrphan: task.schedule_kind === "on_device" && !task.device_id,
  };
}

function presetForScopes(scopes: string[]): string {
  for (const p of SCOPE_PRESETS) {
    if (p.set && p.set.length === scopes.length && p.set.every((c) => scopes.includes(c))) {
      return p.id;
    }
  }
  return "custom";
}

function draftToInput(d: Draft): TaskInput {
  const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  const base: TaskInput = {
    name: d.name.trim(),
    prompt: d.prompt.trim(),
    agent: d.agent,
    domain_scopes: d.agent === "curator" ? d.scopes : [],
    schedule_kind: d.kind,
    schedule_freq: null,
    schedule_days: [],
    schedule_time: null,
    run_at: null,
    timezone,
    enabled: d.enabled,
    notify_push: d.notifyPush,
    home_card: d.homeCard,
    command_word: null,
    command_callsign: null,
    command_days: [],
    command_from: null,
    command_until: null,
    command_once: false,
    place_entity_id: null,
    place_transition: null,
    place_tile_uuid: null,
    // Another agent holds none of these tools, so its task stores none: a jerv task switched
    // to the curator and back starts from nothing allowed rather than from a forgotten grant.
    allowances:
      d.agent === "jerv"
        ? {
            cast_tvs: d.castTvs,
            search_chats: d.searchChats,
            tools_off: d.toolsOff,
            tools_on: d.toolsOn,
            shared_pads: d.sharedPads,
            task_pad: d.taskPad,
            food_log: d.foodLog,
          }
        : {
            cast_tvs: [],
            search_chats: false,
            tools_off: [],
            tools_on: [],
            shared_pads: {},
            task_pad: false,
          },
  };
  if (d.kind === "repeat") {
    base.schedule_freq = d.freq;
    base.schedule_time = d.time;
    base.schedule_days = d.freq === "weekly" ? d.days : [];
  } else if (d.kind === "once") {
    // Combine the local date + time into an absolute instant.
    base.run_at = new Date(`${d.date}T${d.time}`).toISOString();
  } else if (d.kind === "on_place") {
    base.place_entity_id = d.placeId || null;
    base.place_transition = d.placeTransition;
    base.place_tile_uuid = d.placeTile || null;
    base.conditions = tidyRule(d.conditions);
  } else if (d.kind === "on_device") {
    base.device_id = d.deviceId || null;
    base.device_transition = d.deviceTransition;
  } else if (d.kind === "on_command") {
    base.command_word = d.word.trim().toUpperCase() || null;
    base.command_callsign = d.callsign.trim().toUpperCase() || null;
    base.command_once = d.armed === "once";
    if (d.armed === "window") {
      // An empty day set means EVERY day to the box, so a window with no chips selected
      // would silently widen the very thing the owner was narrowing. Saving all seven
      // makes the stored spec say what the screen showed.
      base.command_days = d.commandDays.length > 0 ? d.commandDays : [0, 1, 2, 3, 4, 5, 6];
      base.command_from = d.from;
      base.command_until = d.until;
    }
  }
  return base;
}

type EditorSheet = "agent" | "schedule" | "allowed" | "tools" | "pads" | "attachments" | "after";

type ToolGroup =
  | "web"
  | "cast"
  | "chats"
  | "making"
  | "reminders"
  | "radio"
  | "pc"
  | "cameras"
  | "helpers";

/** jerv's tool groups a task can switch off; the box owns which tools each one holds. */
const TOOL_GROUPS: { id: ToolGroup; title: string; desc?: string }[] = [
  { id: "web", title: "Web, news and weather", desc: "Search, read pages, news feeds, forecast." },
  {
    id: "cast",
    title: "TV casting",
    desc: "Casting to a TV, notices on the panel, and ringing a Tile.",
  },
  { id: "chats", title: "Past chats", desc: "Searching your chats, and asking one a question." },
  {
    id: "making",
    title: "Making pictures, music and video",
    desc: "Uses the box's GPU; a run can take minutes.",
  },
  { id: "reminders", title: "Reminders on my phone" },
  { id: "radio", title: "Radio" },
  { id: "pc", title: "My PC" },
  { id: "cameras", title: "Cameras", desc: "Looking through and turning the home cameras." },
  { id: "helpers", title: "Helpers", desc: "Sub-agents jerv starts for a big job." },
];

type OptInGroup = "health" | "location";

/** Your own data a task's runs may read, each off until switched on in Without asking (owner,
 * 2026-12-27: standing permissions belong in the task's own screen). The box owns which tools
 * each holds; jerv can never switch one on itself. */
const OPT_IN_GROUPS: { id: OptInGroup; title: string; desc: string; reads: string }[] = [
  {
    id: "location",
    title: "My location history",
    desc: "Where your phone has been: your stops, how long, and when you were at a place. Yours only.",
    reads: "your location",
  },
  {
    id: "health",
    title: "Health statistics",
    desc: "Your food, weight, sleep and heart rate from JHealth.",
    reads: "your health statistics",
  },
];

/** "your location and health statistics", in the order the sheet lists them. */
function readsPhrase(on: readonly string[]): string {
  const picked = OPT_IN_GROUPS.filter((g) => on.includes(g.id));
  // Both on: one "your" for the pair.
  if (picked.length === 2) return "your location and health statistics";
  return picked.map((g) => g.reads).join(" and ");
}

function agentSummary(d: Draft): string {
  if (d.agent !== "curator") return AGENT_LABEL[d.agent];
  const preset = SCOPE_PRESETS.find((p) => p.id === presetForScopes(d.scopes));
  const reads = preset && preset.id !== "custom" ? preset.label : d.scopes.join(", ");
  return `Curator · ${reads.toLowerCase()}`;
}

function scheduleSummary(
  d: Draft,
  places: PlaceGeofence[] | null = null,
  devices: LanDevices | null = null,
): string {
  if (d.kind === "on_demand") return "On demand";
  if (d.kind === "on_command") return `On command · ${d.word.trim() || "no word yet"}`;
  if (d.kind === "on_device") {
    if (!d.deviceId && !d.deviceOrphan) return "When a device changes · none picked";
    const name = devices?.devices.find((x) => x.id === d.deviceId)?.name;
    return deviceLabel(d.deviceTransition, d.deviceId, name);
  }
  if (d.kind === "on_place") {
    if (!d.placeId) return "At a place · none picked";
    const name = places?.find((p) => p.place_entity_id === d.placeId)?.name ?? "a saved place";
    return placeLabel(d.placeTransition, name, d.placeTile ? "a Tile" : null);
  }
  // A cleared time or date input would otherwise read "Invalid Date" in the row.
  const time = d.time
    ? new Date(`2000-01-01T${d.time}`).toLocaleTimeString([], {
        hour: "numeric",
        minute: "2-digit",
      })
    : "no time set";
  if (d.kind === "once") {
    if (!d.date) return "Once · no date set";
    const day = new Date(`${d.date}T${d.time || "00:00"}`).toLocaleDateString([], {
      month: "short",
      day: "numeric",
    });
    return `Once · ${day}, ${time}`;
  }
  if (d.freq === "daily") return `Daily · ${time}`;
  if (d.freq === "weekdays") return `Weekdays · ${time}`;
  if (d.days.length === 0) return `Weekly, no days picked · ${time}`;
  return `${commandDaysLabel(d.days)} · ${time}`;
}

/** The card's one line on what a jerv task may do without asking, or null for nothing. */
function cardAllowance(task: Task): string | null {
  const allow = task.allowances;
  if (task.agent !== "jerv" || !allow) return null;
  const parts: string[] = [];
  const n = allow.cast_tvs.length;
  if (n > 0 && !allow.tools_off.includes("cast"))
    parts.push(`Casts to ${n === 1 ? "1 TV" : `${n} TVs`}`);
  if (allow.search_chats && !allow.tools_off.includes("chats")) {
    parts.push(parts.length ? "searches past chats" : "Searches past chats");
  }
  const timed = parts.length
    ? `${parts.join(" and ")} without asking, for 30 minutes from each run's start.`
    : "";
  const reads = readsPhrase(allow.tools_on ?? []);
  const data = reads ? `Reads ${reads} on every run.` : "";
  return [timed, data].filter(Boolean).join(" ") || null;
}

function tvName(id: string, tvs: CastTv[] | null): string {
  return tvs?.find((t) => t.id === id)?.name ?? id;
}

function allowedSummary(d: Draft, tvs: CastTv[] | null): string {
  const parts: string[] = [];
  const [only] = d.castTvs;
  if (!d.toolsOff.includes("cast")) {
    if (d.castTvs.length === 1 && only) parts.push(`Casts to ${tvName(only, tvs)}`);
    else if (d.castTvs.length > 1) parts.push(`Casts to ${d.castTvs.length} TVs`);
  }
  if (d.searchChats && !d.toolsOff.includes("chats")) {
    parts.push(parts.length ? "searches past chats" : "Searches past chats");
  }
  const reads = readsPhrase(d.toolsOn);
  if (reads) parts.push(parts.length ? `reads ${reads}` : `Reads ${reads}`);
  return parts.length ? parts.join(", ") : "Nothing, asks first";
}

function toolsSummary(d: Draft): string {
  const all = TOOL_GROUPS.length;
  const on = all - d.toolsOff.length;
  return on === all ? "All tools" : `${on} of ${all} groups`;
}

function padsSummary(d: Draft): string {
  const n = Object.keys(d.sharedPads).length;
  const parts = [d.taskPad && "Its own pad", n > 0 && `${n} shared`].filter(Boolean);
  return parts.length ? parts.join(", ") : "None";
}

/** Which shared pads a task's runs may use, and its own pad (docs/archive/SHARED_PADS_PLAN.md
 * S4). The choices are the draft's, saved with the task; only the own pad's text is read here. */
function PadsFields({
  draft,
  set,
}: {
  draft: Draft;
  set: (patch: Partial<Draft>) => void;
}) {
  const [pads, setPads] = useState<SharedPad[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [own, setOwn] = useState<SharedPad | null>(null);
  const [viewing, setViewing] = useState(false);
  useEffect(() => {
    let live = true;
    api.sharedPads().then(
      (all) => {
        if (live) setPads(all);
      },
      () => {
        if (live) setFailed(true);
      },
    );
    if (draft.id) {
      api.taskPad(draft.id).then(
        (r) => {
          if (live) setOwn(r.pad);
        },
        () => undefined,
      );
    }
    return () => {
      live = false;
    };
  }, [draft.id]);
  function pick(id: string, mode: SharedPadMode): void {
    const next = { ...draft.sharedPads };
    if (mode === "off") delete next[id];
    else next[id] = mode;
    set({ sharedPads: next });
  }
  // A stored pad the list no longer holds (deleted since) stays, so it can be set Off.
  const listed = pads ?? [];
  const gone = Object.keys(draft.sharedPads).filter((id) => !listed.some((p) => p.id === id));
  return (
    <div className="ted-sheet">
      <div className="ted-deliv">
        <DeliveryRow
          title="Its own pad"
          desc="A pad only this task's runs write, kept from one run to the next: what it did last time, what to look at next."
          on={draft.taskPad}
          onToggle={() => set({ taskPad: !draft.taskPad })}
        />
      </div>
      {own && (
        <button type="button" className="plan-mini ted-padopen" onClick={() => setViewing(true)}>
          Open {own.name}
        </button>
      )}
      {draft.taskPad && !own && (
        <p className="ted-hint">Saving the task makes the pad, empty, for its first run to fill.</p>
      )}
      <span className="ted-lab ted-sublab">Shared pads</span>
      {failed ? (
        <p className="ted-hint">Couldn't read the shared pads.</p>
      ) : pads === null ? (
        <p className="ted-hint">Reading the shared pads…</p>
      ) : listed.length + gone.length === 0 ? (
        <p className="ted-hint">No shared pads yet. Settings, Assistant, Shared pads makes one.</p>
      ) : (
        <div className="ted-deliv">
          {[
            ...listed.map((p) => [p.id, p.name] as const),
            ...gone.map((id) => [id, "A deleted pad"] as const),
          ].map(([id, name]) => {
            const mode: SharedPadMode = draft.sharedPads[id] ?? "off";
            return (
              <div key={id} className="spad-mode-row">
                <Initial name={name} mode={mode} />
                <span className="cp-meta">
                  <b>{name}</b>
                </span>
                <PickOne
                  label={`${name} on this task's runs`}
                  className="spad-pick"
                  options={MODES}
                  value={mode}
                  onPick={(m) => pick(id, m)}
                />
              </div>
            );
          })}
        </div>
      )}
      <p className="ted-warn ted-window">
        Only in this task's own runs, and only for 30 minutes from when a run starts. A run changes
        what a pad says; it never makes, renames, merges or deletes one, its own pad included.
      </p>
      {viewing && own && <SharedPadsSheet padId={own.id} task onClose={() => setViewing(false)} />}
    </div>
  );
}

function deliverySummary(d: Draft): string {
  const parts = [d.notifyPush && "Push", d.homeCard && "home card"].filter(Boolean);
  return parts.length ? parts.join(", ") : "History only";
}

function SummaryRow({
  icon,
  title,
  value,
  tone,
  onOpen,
}: {
  icon: React.ReactNode;
  title: string;
  value: string;
  tone?: "ok";
  onOpen?: (() => void) | undefined;
}) {
  return (
    <button
      type="button"
      className="ted-delivrow ted-row"
      disabled={onOpen === undefined}
      onClick={onOpen}
    >
      <span className="ted-rowic" aria-hidden="true">
        {icon}
      </span>
      <span className="ted-dt ted-rowt">{title}</span>
      <span className={`ted-rowv${tone === "ok" && !value.startsWith("Nothing") ? " ok" : ""}`}>
        {value}
      </span>
      <ChevronRightIcon size={15} />
    </button>
  );
}

function SheetDone({ onDone }: { onDone: () => void }) {
  return (
    <button type="button" className="ted-save ted-sheetdone" onClick={onDone}>
      Done
    </button>
  );
}

function AllowedFields({
  draft,
  tvs,
  set,
}: {
  draft: Draft;
  tvs: CastTv[] | null;
  set: (patch: Partial<Draft>) => void;
}) {
  // A stored TV the sidecar no longer lists stays visible, so it can be switched off.
  const known = tvs ?? [];
  const ids = [
    ...known.map((t) => t.id),
    ...draft.castTvs.filter((id) => !known.some((t) => t.id === id)),
  ];
  const castOn = draft.castTvs.length > 0;
  const castOff = draft.toolsOff.includes("cast");
  const chatsOff = draft.toolsOff.includes("chats");
  function toggleTv(id: string): void {
    set({
      castTvs: draft.castTvs.includes(id)
        ? draft.castTvs.filter((t) => t !== id)
        : [...draft.castTvs, id],
    });
  }
  return (
    <div className="ted-sheet">
      {castOff ? (
        <p className="ted-hint">
          TV casting is switched off in Tools, so this task can't cast at all. Turn it back on there
          to pick TVs it may cast to without asking.
        </p>
      ) : (
        <div className="ted-deliv">
          <div className="ted-delivrow ted-castrow">
            <span className="ted-dm">
              <span className="ted-dt">Cast to these TVs</span>
              <span className="ted-dd">
                Pictures, words and YouTube. It still leaves a TV alone if something is already
                playing on it.
              </span>
            </span>
          </div>
          <div className="ted-castpick">
            {tvs === null ? (
              <p className="ted-hint">Looking for TVs…</p>
            ) : ids.length === 0 ? (
              <p className="ted-hint">No TVs found on the network.</p>
            ) : (
              <div className="ted-grid">
                {ids.map((id) => (
                  <button
                    type="button"
                    key={id}
                    className={`ted-dom${draft.castTvs.includes(id) ? " on" : ""}`}
                    aria-pressed={draft.castTvs.includes(id)}
                    onClick={() => toggleTv(id)}
                  >
                    {tvName(id, tvs)}
                  </button>
                ))}
              </div>
            )}
            {castOn && (
              <p className="ted-hint">
                {draft.castTvs.length === 1 ? "1 TV" : `${draft.castTvs.length} TVs`} picked.
              </p>
            )}
          </div>
        </div>
      )}
      {chatsOff ? (
        <p className="ted-hint">
          Past chats are switched off in Tools, so this task can't search them at all.
        </p>
      ) : (
        <div className="ted-deliv">
          <DeliveryRow
            title="Search my past chats"
            desc="Read earlier chats, like yesterday's news brief. Only chats open to search, and only until the run ends."
            on={draft.searchChats}
            onToggle={() => set({ searchChats: !draft.searchChats })}
          />
        </div>
      )}
      {draft.searchChats && !chatsOff && !draft.toolsOff.includes("web") && (
        <p className="ted-hint">
          This run can read the web too, with no one watching. A page could try to talk it into
          sending what it found somewhere, so switch Web off in Tools if the task doesn't need it.
        </p>
      )}
      <span className="ted-lab ted-sublab">Your data</span>
      <div className="ted-deliv">
        {OPT_IN_GROUPS.map((g) => (
          <DeliveryRow
            key={g.id}
            title={g.title}
            desc={g.desc}
            on={draft.toolsOn.includes(g.id)}
            onToggle={() =>
              set({
                toolsOn: draft.toolsOn.includes(g.id)
                  ? draft.toolsOn.filter((x) => x !== g.id)
                  : [...draft.toolsOn, g.id],
              })
            }
          />
        ))}
        {/* A part of health (owner, 2026-12-27): on by default, and covered while health is. */}
        <DeliveryRow
          sub
          title="Food log"
          desc={
            draft.toolsOn.includes("health")
              ? "Included while health statistics are on."
              : "What you ate, readable with the rest of health off."
          }
          on={draft.foodLog || draft.toolsOn.includes("health")}
          disabled={draft.toolsOn.includes("health")}
          onToggle={() => set({ foodLog: !draft.foodLog })}
        />
      </div>
      {(draft.toolsOn.length > 0 || draft.foodLog) && !draft.toolsOff.includes("web") && (
        <p className="ted-hint">
          What a run reads here can reach a web search, like a stop's name in a search for its
          hours. Switch Web off in Tools if the task doesn't need it.
        </p>
      )}
      <p className="ted-warn ted-window">
        Only in this task's own runs. Your data is read on every run until you switch it off here.
        The rest lasts 30 minutes from when a run starts: after that the run's chat asks again, and
        a scheduled run that starts more than 30 minutes late asks from the start. A radio command
        that starts this task gets the same.
      </p>
      <span className="ted-lab ted-sublab">Always asks</span>
      <div className="ted-deliv">
        <div className="ted-delivrow fixed">
          <span className="ted-dm">
            <span className="ted-dt">Deleting things</span>
            <span className="ted-dd">Videos, reports, anything that can't come back.</span>
          </span>
          <span className="ted-lock">asks</span>
        </div>
        <div className="ted-delivrow fixed">
          <span className="ted-dm">
            <span className="ted-dt">Sending your details off the box</span>
            <span className="ted-dd">Lookups that carry something of yours out.</span>
          </span>
          <span className="ted-lock">asks</span>
        </div>
      </div>
    </div>
  );
}

function ToolsFields({
  draft,
  set,
}: {
  draft: Draft;
  set: (patch: Partial<Draft>) => void;
}) {
  return (
    <div className="ted-sheet">
      <div className="ted-deliv">
        {TOOL_GROUPS.map((g) => (
          <DeliveryRow
            key={g.id}
            title={g.title}
            desc={g.desc}
            on={!draft.toolsOff.includes(g.id)}
            onToggle={() =>
              set({
                toolsOff: draft.toolsOff.includes(g.id)
                  ? draft.toolsOff.filter((x) => x !== g.id)
                  : [...draft.toolsOff, g.id],
              })
            }
          />
        ))}
      </div>
      <p className="ted-hint">
        A group that's off isn't offered to jerv on this task's runs at all. Your location and
        health statistics are switched on in Without asking.
      </p>
    </div>
  );
}

/** The place trigger's half of the Schedule sheet: which saved place, and arrive or leave. */
function PlaceTrigger({
  draft,
  set,
  places,
}: {
  draft: Draft;
  set: (patch: Partial<Draft>) => void;
  places: PlaceGeofence[] | null;
}) {
  const usable = (places ?? []).filter((p) => p.enabled);
  const [tiles, setTiles] = useState<TileTracker[]>([]);
  useEffect(() => {
    let live = true;
    api
      .listTiles()
      .then((t) => {
        if (live) setTiles(t);
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, []);
  const tileName = tiles.find((t) => t.id === draft.placeTile)?.name;
  const [heard, setHeard] = useState<RuleDraft | null>(null);
  const place = usable.find((p) => p.place_entity_id === draft.placeId) ?? null;
  return (
    <>
      <SayIt
        onRead={(d) => {
          setHeard(d);
          set({
            placeTransition: d.transition,
            placeId: d.place_entity_id ?? draft.placeId,
            // A Tile it couldn't match keeps the one picked; "me" clears it.
            placeTile: d.place_tile_uuid ?? (d.who_is_me ? "" : draft.placeTile),
            conditions: d.conditions,
          });
        }}
      />
      {heard && (heard.assumed.length > 0 || heard.unknown.length > 0) && (
        <output className="trule-check">
          {heard.assumed.map((a) => (
            <p key={a}>Check: {a}.</p>
          ))}
          {heard.unknown.map((u) => (
            <p key={u}>I don't know "{u}" yet. Pick it below.</p>
          ))}
        </output>
      )}
      {(tiles.length > 0 || draft.placeTile) && (
        <select
          className="ted-input"
          style={{ marginBottom: 10 }}
          aria-label="Who"
          value={draft.placeTile}
          onChange={(e) => set({ placeTile: e.target.value })}
        >
          <option value="">Me (my phone)</option>
          {tiles.map((t) => (
            <option key={t.id} value={t.id}>
              {t.name}
            </option>
          ))}
          {draft.placeTile && !tileName && (
            <option value={draft.placeTile}>A Tile no longer linked</option>
          )}
        </select>
      )}
      <PickOne
        label="When"
        className="ted-seg ted-seg-gap"
        options={(["enter", "exit"] as PlaceTransition[]).map((t) => ({
          key: t,
          label: draft.placeTile
            ? t === "enter"
              ? "It arrives"
              : "It leaves"
            : t === "enter"
              ? "I arrive"
              : "I leave",
        }))}
        value={draft.placeTransition}
        onPick={(t) => set({ placeTransition: t })}
      />
      {places === null ? (
        <p className="ted-hint">Loading your saved places…</p>
      ) : usable.length === 0 ? (
        <p className="ted-hint">
          No saved places yet. Save one on the Location screen, then pick it here.
        </p>
      ) : (
        <select
          className="ted-input"
          style={{ marginTop: 10 }}
          aria-label="Place"
          value={draft.placeId}
          onChange={(e) => set({ placeId: e.target.value })}
        >
          <option value="">Pick a place</option>
          {usable.map((p) => (
            <option key={p.place_entity_id} value={p.place_entity_id}>
              {p.name}
            </option>
          ))}
        </select>
      )}
      {draft.placeTile && (
        <p className="ted-hint">
          A Tile arrives where your phone or the box hears it inside the place, and leaves when it
          is heard well outside. At Home, where the box listens, it also leaves once the box hasn't
          heard it for 20 minutes.
        </p>
      )}
      <p className="ted-hint">
        Runs once each time {draft.placeTile ? (tileName ?? "the Tile") : "your phone"}{" "}
        {draft.placeTransition === "enter" ? "arrives at" : "leaves"} the place, about a minute
        after. A fix that wobbles at the edge doesn't count, and an arrival the box hears about late
        (more than 15 minutes) is skipped. This turns on{" "}
        {draft.agent === "curator" ? "the location scope" : "My location history"} for the task.
      </p>
      <RuleBlocks
        rule={draft.conditions}
        onChange={(conditions) => set({ conditions })}
        tiles={tiles}
        transition={draft.placeTransition}
        place={place}
        who={draft.placeTile ? (tileName ?? "the Tile") : null}
      />
    </>
  );
}

interface EditorProps {
  draft: Draft;
  onChange: (d: Draft) => void;
  onClose: () => void;
  onSave: () => void;
  saving: boolean;
}

function Editor({ draft, onChange, onClose, onSave, saving }: EditorProps) {
  // The editor is a full-screen layer over the task list; the back gesture closes it
  // back to the list (not the whole Tasks card). It mounts only while editing, so the
  // registration tracks its own visibility — like the shared Sheet.
  useBackLayer(onClose);
  const set = (patch: Partial<Draft>) => onChange({ ...draft, ...patch });
  const preset = presetForScopes(draft.scopes);
  const [sheet, setSheet] = useState<EditorSheet | null>(null);
  const closeSheet = useCallback(() => setSheet(null), []);
  // The house's TVs, for naming the ones a task may cast to. Null while loading or on a box
  // without the cast sidecar; a stored TV id the list no longer names still shows, by id.
  const [tvs, setTvs] = useState<CastTv[] | null>(null);
  useEffect(() => {
    let live = true;
    api
      .castTvs()
      .then((r) => {
        if (live) setTvs(r.tvs);
      })
      .catch(() => {
        if (live) setTvs([]);
      });
    return () => {
      live = false;
    };
  }, []);
  // The saved places a place trigger picks from. Null while loading; [] on a failed read.
  const [places, setPlaces] = useState<PlaceGeofence[] | null>(null);
  useEffect(() => {
    let live = true;
    api
      .listLocationPlaces()
      .then((r) => {
        if (live) setPlaces(r);
      })
      .catch(() => {
        if (live) setPlaces([]);
      });
    return () => {
      live = false;
    };
  }, []);
  // The watched devices a device trigger picks from, with a week of history for its dry run.
  // Read once the schedule is opened or the task already is one; a failed read says so, with
  // a retry, rather than reading as "no devices".
  const [lanDevices, setLanDevices] = useState<LanDevices | null>(null);
  const [lanError, setLanError] = useState("");
  const [lanAsk, setLanAsk] = useState(0);
  const wantsDevices = sheet === "schedule" || draft.kind === "on_device";
  const lanRead = lanDevices !== null;
  useEffect(() => {
    if (!wantsDevices || lanRead) return;
    let live = true;
    // A retry counts as a dependency so a failed read is asked again.
    void lanAsk;
    setLanError("");
    api
      .lanDevices("7d")
      .then((r) => {
        if (live) setLanDevices(r);
      })
      .catch((e: unknown) => {
        if (live) setLanError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      live = false;
    };
  }, [wantsDevices, lanRead, lanAsk]);
  // The devices landing after the Device tab was picked: the first one, so the sentence reads
  // whole, as picking the tab with them already read does.
  const firstDevice = lanDevices?.devices[0]?.id ?? "";
  const needsDevice = draft.kind === "on_device" && !draft.deviceId && !draft.deviceOrphan;
  useEffect(() => {
    if (needsDevice && firstDevice) onChange({ ...draft, deviceId: firstDevice });
  }, [needsDevice, firstDevice, draft, onChange]);
  // Picking a place trigger is the owner saying this task may follow where he goes, so it
  // turns on the standing permission the box asks for: a Jerv task's My location history, a
  // Brain task's location scope. He can still see it, and switch it off, in Without asking.
  function placeYes(agent: TaskAgent): Partial<Draft> {
    if (agent === "curator") {
      return {
        scopes: draft.scopes.includes("location") ? draft.scopes : [...draft.scopes, "location"],
      };
    }
    return {
      toolsOn: draft.toolsOn.includes("location") ? draft.toolsOn : [...draft.toolsOn, "location"],
    };
  }
  function pickPlaceKind(): void {
    set({ kind: "on_place", ...placeYes(draft.agent) });
  }
  // A device's comings and goings are location data too, so the same yes comes with it; the
  // first watched device is picked, so the sentence reads whole from the first tap.
  function pickDeviceKind(): void {
    const first = lanDevices?.devices[0]?.id ?? "";
    set({ kind: "on_device", ...placeYes(draft.agent), deviceId: draft.deviceId || first });
  }
  // Only Jerv and Brain can hold the owner's yes to follow his location, so switching a place
  // or device task to another agent drops the trigger, and switching between the two carries
  // the yes over (a device's comings and goings are location data too).
  function pickAgent(agent: TaskAgent): void {
    if (draft.kind !== "on_place" && draft.kind !== "on_device") set({ agent });
    else if (PLACE_AGENTS.includes(agent)) set({ agent, ...placeYes(agent) });
    else set({ agent, kind: "on_demand" });
  }
  // The task's attachments live on the box, not in the draft: each change saves at once, so a
  // new task has none until it is saved and has an id to hang them on.
  // A failed read is said as such, never as *None*, and opening the row asks again.
  const [attachments, setAttachments] = useState<TaskAttachment[] | null>(null);
  const [attachmentsFailed, setAttachmentsFailed] = useState(false);
  const [attachmentsAsk, setAttachmentsAsk] = useState(0);
  useEffect(() => {
    if (!draft.id) return;
    let live = true;
    setAttachmentsFailed(false);
    // A re-ask counts as a dependency so a failed read is asked again.
    void attachmentsAsk;
    api
      .taskAttachments(draft.id)
      .then((list) => {
        if (live) setAttachments(list);
      })
      .catch(() => {
        if (live) setAttachmentsFailed(true);
      });
    return () => {
      live = false;
    };
  }, [draft.id, attachmentsAsk]);
  // A command with no word is armed against nothing while looking, in the list, exactly
  // like one that works — so it cannot be saved.
  const canSave =
    draft.prompt.trim().length > 0 &&
    !saving &&
    (draft.kind !== "on_command" || draft.word.trim().length > 0) &&
    (draft.kind !== "on_place" || draft.placeId.length > 0) &&
    (draft.kind !== "on_device" || draft.deviceId.length > 0 || draft.deviceOrphan);

  function pickScope(id: string): void {
    const found = SCOPE_PRESETS.find((p) => p.id === id);
    if (found?.set) set({ scopes: found.set });
    else set({ scopes: draft.scopes.length ? draft.scopes : ["general"] }); // custom: keep current
  }
  function toggleDomain(code: string): void {
    const has = draft.scopes.includes(code);
    set({
      scopes: has ? draft.scopes.filter((c) => c !== code) : [...draft.scopes, code],
    });
  }
  function toggleDay(day: number): void {
    const has = draft.days.includes(day);
    set({
      days: has ? draft.days.filter((d) => d !== day) : [...draft.days, day].sort(),
    });
  }

  return (
    <section className="ted">
      <header className="runs-bar">
        <button type="button" className="icon-btn" onClick={onClose} aria-label="Cancel">
          <ChevronLeftIcon size={22} />
        </button>
        <h2 className="runs-bar-title">{draft.id ? "Edit task" : "New task"}</h2>
      </header>
      <div className="ted-body">
        <input
          className="ted-input ted-name"
          aria-label="Name"
          value={draft.name}
          placeholder="Name, e.g. Morning TV"
          onChange={(e) => set({ name: e.target.value })}
        />
        <textarea
          className="ted-input ted-area"
          aria-label="Prompt"
          value={draft.prompt}
          placeholder="Tell the agent what to do on each run…"
          onChange={(e) => set({ prompt: e.target.value })}
        />

        <div className="ted-deliv ted-rows">
          <SummaryRow
            icon={<span className={`ted-rowav ${draft.agent}`}>{AGENT_LABEL[draft.agent][0]}</span>}
            title="Agent"
            value={agentSummary(draft)}
            onOpen={() => setSheet("agent")}
          />
          <SummaryRow
            icon={<ClockIcon size={16} />}
            title="Schedule"
            value={scheduleSummary(draft, places, lanDevices)}
            onOpen={() => setSheet("schedule")}
          />
          {draft.agent === "jerv" && (
            <SummaryRow
              icon={<ShieldCheckIcon size={16} />}
              tone="ok"
              title="Without asking"
              value={allowedSummary(draft, tvs)}
              onOpen={() => setSheet("allowed")}
            />
          )}
          {draft.agent === "jerv" && (
            <SummaryRow
              icon={<PuzzleIcon size={16} />}
              title="Tools"
              value={toolsSummary(draft)}
              onOpen={() => setSheet("tools")}
            />
          )}
          {draft.agent === "jerv" && (
            <SummaryRow
              icon={<PencilIcon size={16} />}
              title="Pads"
              value={padsSummary(draft)}
              onOpen={() => setSheet("pads")}
            />
          )}
          <SummaryRow
            icon={<ClipIcon size={16} />}
            title="Attachments"
            value={
              !draft.id
                ? "Save the task first"
                : attachmentsFailed
                  ? "Couldn't load · tap to retry"
                  : attachmentsSummary(attachments)
            }
            onOpen={
              !draft.id || (attachments === null && !attachmentsFailed)
                ? undefined
                : attachmentsFailed
                  ? () => setAttachmentsAsk((n) => n + 1)
                  : () => setSheet("attachments")
            }
          />
          <SummaryRow
            icon={<BellIcon size={16} />}
            title="When it finishes"
            value={deliverySummary(draft)}
            onOpen={() => setSheet("after")}
          />
        </div>
      </div>
      <div className="ted-foot">
        <button type="button" className="ted-save" disabled={!canSave} onClick={onSave}>
          {saving ? "Saving…" : draft.id ? "Save changes" : "Save task"}
        </button>
      </div>
      {sheet === "agent" && (
        <Sheet title="Agent" onClose={closeSheet}>
          <div className="ted-sheet">
            <div className="ted-agents">
              {(["jerv", "curator", "teacher", "archivist", "jmolt_observer"] as TaskAgent[]).map(
                (a) => (
                  <button
                    type="button"
                    key={a}
                    className={`ted-agent ${a}${draft.agent === a ? " on" : ""}`}
                    aria-pressed={draft.agent === a}
                    onClick={() => pickAgent(a)}
                  >
                    <span className="ted-av">{AGENT_LABEL[a][0]}</span>
                    <span className="ted-am">
                      <span className="ted-at">{AGENT_LABEL[a]}</span>
                      <span className="ted-ad">{AGENT_DESC[a]}</span>
                    </span>
                    <span className="ted-ck" aria-hidden="true">
                      <CheckIcon size={12} />
                    </span>
                  </button>
                ),
              )}
            </div>
            {draft.agent === "curator" && (
              <div className="ted-scope">
                <span className="ted-lab">Reads</span>
                <div className="ted-presets">
                  {SCOPE_PRESETS.map((p) => (
                    <button
                      type="button"
                      key={p.id}
                      className={`ted-preset${preset === p.id ? " on" : ""}`}
                      aria-pressed={preset === p.id}
                      onClick={() => pickScope(p.id)}
                    >
                      {p.label}
                    </button>
                  ))}
                </div>
                {preset === "custom" && (
                  <div className="ted-grid">
                    {DOMAINS.map((d) => (
                      <button
                        type="button"
                        key={d.code}
                        className={`ted-dom${draft.scopes.includes(d.code) ? " on" : ""}`}
                        aria-pressed={draft.scopes.includes(d.code)}
                        onClick={() => toggleDomain(d.code)}
                      >
                        {d.label}
                      </button>
                    ))}
                  </div>
                )}
                {draft.kind === "on_command" && draft.scopes.some((c) => c !== "general") && (
                  <div className="ted-warn">
                    This task reads a firewalled domain and something sent over the air can start
                    it. Only a verified command can — the code is checked before anything runs — and
                    the box never transmits, so the answer never goes back out. These scopes are the
                    cap.
                  </div>
                )}
              </div>
            )}
            <SheetDone onDone={closeSheet} />
          </div>
        </Sheet>
      )}
      {sheet === "schedule" && (
        <Sheet title="Schedule" onClose={closeSheet}>
          <div className="ted-sheet">
            <div className="seg-row ted-seg" role="tablist">
              {(
                [
                  "on_demand",
                  "once",
                  "repeat",
                  "on_place",
                  "on_device",
                  "on_command",
                ] as ScheduleKind[]
              )
                .filter(
                  (k) =>
                    (k !== "on_place" && k !== "on_device") || PLACE_AGENTS.includes(draft.agent),
                )
                .map((k) => (
                  <button
                    type="button"
                    key={k}
                    role="tab"
                    aria-selected={draft.kind === k}
                    className={`seg${draft.kind === k ? " seg-on" : ""}`}
                    onClick={() =>
                      k === "on_place"
                        ? pickPlaceKind()
                        : k === "on_device"
                          ? pickDeviceKind()
                          : set({ kind: k })
                    }
                  >
                    {k === "on_demand"
                      ? "On demand"
                      : k === "once"
                        ? "Once"
                        : k === "repeat"
                          ? "Repeats"
                          : k === "on_place"
                            ? "Place"
                            : k === "on_device"
                              ? "Device"
                              : "On command"}
                  </button>
                ))}
            </div>
            {draft.kind === "on_demand" && (
              <p className="ted-hint">No schedule — run it yourself from the task list.</p>
            )}
            {draft.kind === "on_place" && <PlaceTrigger draft={draft} set={set} places={places} />}
            {draft.kind === "on_device" && (
              <DeviceTrigger
                devices={lanDevices}
                error={lanError}
                onRetry={() => setLanAsk((n) => n + 1)}
                deviceId={draft.deviceId}
                transition={draft.deviceTransition}
                orphan={draft.deviceOrphan}
                onChange={set}
              />
            )}
            {draft.kind === "once" && (
              <div className="ted-row2">
                <input
                  className="ted-input"
                  type="date"
                  value={draft.date}
                  onChange={(e) => set({ date: e.target.value })}
                />
                <input
                  className="ted-input"
                  type="time"
                  value={draft.time}
                  onChange={(e) => set({ time: e.target.value })}
                />
              </div>
            )}
            {draft.kind === "repeat" && (
              <>
                <PickOne
                  label="How often"
                  className="ted-seg ted-seg-gap"
                  options={(["daily", "weekdays", "weekly"] as ScheduleFreq[]).map((f) => ({
                    key: f,
                    label: f === "daily" ? "Daily" : f === "weekdays" ? "Weekdays" : "Weekly",
                  }))}
                  value={draft.freq}
                  onPick={(f) => set({ freq: f })}
                />
                {draft.freq === "weekly" && (
                  <div className="ted-days">
                    {DAY_KEYS.map((dayKey, i) => (
                      <button
                        type="button"
                        key={dayKey}
                        className={`ted-day${draft.days.includes(i) ? " on" : ""}`}
                        aria-pressed={draft.days.includes(i)}
                        aria-label={dayKey}
                        onClick={() => toggleDay(i)}
                      >
                        {DAY_LABELS[i]}
                      </button>
                    ))}
                  </div>
                )}
                <input
                  className="ted-input"
                  style={{ marginTop: 10 }}
                  type="time"
                  value={draft.time}
                  onChange={(e) => set({ time: e.target.value })}
                />
              </>
            )}
            {draft.kind === "on_command" && (
              <>
                <div className="ted-row2" style={{ marginTop: 10 }}>
                  <input
                    className="ted-input mono"
                    placeholder="WORD"
                    aria-label="Command word"
                    value={draft.word}
                    onChange={(e) => set({ word: e.target.value.toUpperCase() })}
                  />
                  <input
                    className="ted-input mono"
                    placeholder="Any callsign"
                    aria-label="Callsign"
                    value={draft.callsign}
                    onChange={(e) => set({ callsign: e.target.value.toUpperCase() })}
                  />
                </div>
                <p className="ted-hint">
                  Sent as <b>{draft.word.trim() || "WORD"} 7K2M9</b> — the word, then the one-time
                  code. The callsign narrows who is worth listening to; it is not what proves the
                  sender, so leaving it blank costs nothing.
                </p>
                <div className="ted-tier">
                  <b>Verified only.</b> The code is an HMAC over a counter that only moves forward,
                  so a replay is a spent code and a forged callsign fails. Nothing heard over the
                  air is ever put into the prompt.
                </div>
                <PickOne
                  label="When it listens"
                  className="ted-seg ted-seg-gap"
                  options={(["always", "once", "window"] as const).map((a) => ({
                    key: a,
                    label:
                      a === "always"
                        ? "Armed always"
                        : a === "once"
                          ? "Armed once"
                          : "Armed in a window",
                  }))}
                  value={draft.armed}
                  onPick={(a) => set({ armed: a })}
                />
                {draft.armed === "once" && (
                  <p className="ted-hint">
                    Fires once and then disarms itself — hand out one code for one job. Arm it again
                    from here when you need it.
                  </p>
                )}
                {draft.armed === "window" && (
                  <>
                    <div className="ted-days">
                      {DAY_KEYS.map((dayKey, i) => (
                        <button
                          type="button"
                          key={dayKey}
                          className={`ted-day${draft.commandDays.includes(i) ? " on" : ""}`}
                          aria-pressed={draft.commandDays.includes(i)}
                          aria-label={dayKey}
                          onClick={() =>
                            set({
                              commandDays: draft.commandDays.includes(i)
                                ? draft.commandDays.filter((d) => d !== i)
                                : [...draft.commandDays, i].sort(),
                            })
                          }
                        >
                          {DAY_LABELS[i]}
                        </button>
                      ))}
                    </div>
                    <div className="ted-row2" style={{ marginTop: 10 }}>
                      <input
                        className="ted-input"
                        type="time"
                        aria-label="Armed from"
                        value={draft.from}
                        onChange={(e) => set({ from: e.target.value })}
                      />
                      <input
                        className="ted-input"
                        type="time"
                        aria-label="Armed until"
                        value={draft.until}
                        onChange={(e) => set({ until: e.target.value })}
                      />
                    </div>
                    <p className="ted-hint">
                      Outside these hours the command does not exist — it is refused, not held. A
                      security control, not a convenience.
                    </p>
                  </>
                )}
              </>
            )}
            <SheetDone onDone={closeSheet} />
          </div>
        </Sheet>
      )}
      {sheet === "allowed" && (
        <Sheet title="Without asking" onClose={closeSheet}>
          <AllowedFields draft={draft} tvs={tvs} set={set} />
          <SheetDone onDone={closeSheet} />
        </Sheet>
      )}
      {sheet === "pads" && (
        <Sheet title="Pads" onClose={closeSheet}>
          <PadsFields draft={draft} set={set} />
          <SheetDone onDone={closeSheet} />
        </Sheet>
      )}
      {sheet === "tools" && (
        <Sheet title="Tools" onClose={closeSheet}>
          <ToolsFields draft={draft} set={set} />
          <SheetDone onDone={closeSheet} />
        </Sheet>
      )}
      {sheet === "attachments" && draft.id && attachments !== null && (
        <TaskAttachmentsFlow
          taskId={draft.id}
          items={attachments}
          onItems={(change) => setAttachments((prev) => change(prev ?? []))}
          onClose={closeSheet}
        />
      )}
      {sheet === "after" && (
        <Sheet title="When it finishes" onClose={closeSheet}>
          <div className="ted-sheet">
            <div className="ted-deliv">
              <DeliveryRow
                title="Push notification"
                desc="Ping me when a scheduled run finishes or errors."
                on={draft.notifyPush}
                onToggle={() => set({ notifyPush: !draft.notifyPush })}
              />
              <DeliveryRow
                title="Home feed card"
                desc="Drop the latest run's summary on my home screen."
                on={draft.homeCard}
                onToggle={() => set({ homeCard: !draft.homeCard })}
              />
              <div className="ted-delivrow fixed">
                <span className="ted-dm">
                  <span className="ted-dt">Saved to history</span>
                  <span className="ted-dd">Every run becomes a session you can open later.</span>
                </span>
                <span className="ted-lock">always on</span>
              </div>
            </div>
            <SheetDone onDone={closeSheet} />
          </div>
        </Sheet>
      )}
    </section>
  );
}

function DeliveryRow({
  title,
  desc,
  on,
  onToggle,
  disabled = false,
  sub = false,
}: {
  title: string;
  desc?: string | undefined;
  on: boolean;
  onToggle: () => void;
  disabled?: boolean;
  /** A part of the row above it, indented under it. */
  sub?: boolean;
}) {
  return (
    <div className={`ted-delivrow${sub ? " sub" : ""}`}>
      <span className="ted-dm">
        <span className="ted-dt">{title}</span>
        {desc && <span className="ted-dd">{desc}</span>}
      </span>
      <button
        type="button"
        role="switch"
        aria-checked={on}
        aria-label={title}
        className="task-sw"
        disabled={disabled}
        onClick={onToggle}
      >
        <span className="task-knob" />
      </button>
    </div>
  );
}

// ---- the screen ----

interface TasksScreenProps {
  onClose: () => void;
  /** Open the agent session a run produced (hands off to Full Brain). */
  onOpenSession: (sessionId: string, agent: TaskAgent) => void;
  /** A task to open in the editor once the list is read (from a watched device's page). */
  openTaskId?: string | null | undefined;
  onOpenTaskDone?: (() => void) | undefined;
}

export function TasksScreen({
  onClose,
  onOpenSession,
  openTaskId = null,
  onOpenTaskDone,
}: TasksScreenProps) {
  const [tasks, setTasks] = useState<Task[] | null>(null);
  const [groups, setGroups] = useState<TaskGroup[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<string>(ALL);
  const [reordering, setReordering] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);
  const [running, setRunning] = useState<Set<string>>(new Set());
  const [runsByTask, setRunsByTask] = useState<Record<string, TaskRun[]>>({});
  const [toast, setToast] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [saving, setSaving] = useState(false);
  const [viewed, setViewed] = useState<Record<string, string>>(loadViewed);
  const [collapsed, setCollapsed] = useState<Set<string>>(loadCollapsed);
  const [moveFor, setMoveFor] = useState<Task | null>(null);
  // The one-time key reveal. Held in state rather than fetched by the sheet so the key
  // exists in exactly one place and disappears with the sheet.
  const [keyReveal, setKeyReveal] = useState<CommandKey | null>(null);
  const [renamingGroup, setRenamingGroup] = useState<string | null>(null);
  const [renameText, setRenameText] = useState("");
  const [armedDelete, setArmedDelete] = useState<string | null>(null);
  const dragId = useRef<string | null>(null);
  // Every chat's future tasks (FUTURE_TASKS_PLAN §7): null until read, or when the read failed,
  // which leaves the standing tasks as they were.
  const [board, setBoard] = useState<FutureTaskBoard | null>(null);
  const [sheetRow, setSheetRow] = useState<FutureTaskRow | null>(null);
  // Every chat's open watches (WIDGETS_PLAN §7): only a count and the chats that hold them, for
  // the Watching chip. Null until read, or when the read failed, which shows no chip.
  const [watching, setWatching] = useState<{ watches: BoxWatch[]; max: number } | null>(null);
  // Every chat's scheduled widgets and helpers (WIDGET_HELPERS_PLAN §6): null until read, or
  // when the read failed, which shows no chip.
  const [widgetTasks, setWidgetTasks] = useState<WidgetTasks | null>(null);
  // Saved places by id, read only once a place task is listed, to name its place on the card.
  const [placeNames, setPlaceNames] = useState<Record<string, string>>({});
  const [tileNames, setTileNames] = useState<Record<string, string>>({});
  const hasPlaceTask = (tasks ?? []).some((t) => t.schedule_kind === "on_place");
  const [deviceNames, setDeviceNames] = useState<Record<string, string>>({});
  // The watched devices the list names, as a stable key, so a poll that changes nothing
  // doesn't read Home network again.
  const deviceKey = [
    ...new Set(
      (tasks ?? []).flatMap((t) =>
        t.schedule_kind === "on_device" && t.device_id ? [t.device_id] : [],
      ),
    ),
  ]
    .sort()
    .join(",");
  // Renamed on Home network since: the names are read again whenever this screen comes back
  // into view, and when the list's set of watched devices changes.
  const [namesAsk, setNamesAsk] = useState(0);
  useEffect(() => {
    const back = () => {
      if (document.visibilityState === "visible") setNamesAsk((n) => n + 1);
    };
    document.addEventListener("visibilitychange", back);
    return () => document.removeEventListener("visibilitychange", back);
  }, []);
  useEffect(() => {
    if (!deviceKey) return;
    let live = true;
    void namesAsk;
    api
      .lanDevices()
      .then((r) => {
        if (live) setDeviceNames(Object.fromEntries(r.devices.map((d) => [d.id, d.name])));
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [deviceKey, namesAsk]);
  const hasTileTask = (tasks ?? []).some((t) => t.place_tile_uuid);
  useEffect(() => {
    if (!hasTileTask) return;
    let live = true;
    api
      .listTiles()
      .then((r) => {
        if (live) setTileNames(Object.fromEntries(r.map((t) => [t.id, t.name])));
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [hasTileTask]);
  useEffect(() => {
    if (!hasPlaceTask) return;
    let live = true;
    api
      .listLocationPlaces()
      .then((r) => {
        if (live) setPlaceNames(Object.fromEntries(r.map((p) => [p.place_entity_id, p.name])));
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [hasPlaceTask]);

  // Opening the newest run's session clears that task's "new" band on this device.
  // Persist OUTSIDE the state updater: opening a session unmounts this screen, and
  // React never runs a queued updater for an unmounting component — so a write inside
  // it would be lost and the band would re-show "new". Writing synchronously here lands
  // before the unmount.
  const markViewed = useCallback((task: Task) => {
    const latest = task.latest_run;
    if (latest === null) return;
    const startedAt = latest.started_at;
    setViewed((m) => ({ ...m, [task.id]: startedAt }));
    writeViewed(task.id, startedAt);
  }, []);

  function openRun(task: Task, run: TaskRun): void {
    if (run.session_id === null) return;
    if (task.latest_run !== null && run.id === task.latest_run.id) markViewed(task);
    onOpenSession(run.session_id, task.agent);
  }

  const refresh = useCallback(async () => {
    setError(null);
    try {
      const [t, g, b, w, wt] = await Promise.all([
        api.tasks(),
        api.taskGroups(),
        api.futureTaskBoard().catch(() => null),
        api.boxWatches().catch(() => null),
        api.widgetTasks().catch(() => null),
      ]);
      setTasks(t);
      setGroups(g);
      setBoard(b);
      setWatching(w);
      setWidgetTasks(wt);
    } catch (err) {
      setError(errorMessage(err));
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // Opened from elsewhere on one task: its editor, once the list has it.
  useEffect(() => {
    if (!openTaskId || tasks === null) return;
    const t = tasks.find((x) => x.id === openTaskId);
    if (t) setDraft(draftFrom(t));
    onOpenTaskDone?.();
  }, [openTaskId, tasks, onOpenTaskDone]);

  // The last watch ended or was stopped while its filter was open: back to everything, rather
  // than an empty view behind a chip that is gone.
  const noWatches = watching === null || watching.watches.length === 0;
  useEffect(() => {
    if (noWatches && filter === WATCHING) setFilter(ALL);
  }, [noWatches, filter]);
  const noWidgetTasks = widgetTasks === null || widgetTasks.widgets.length === 0;
  useEffect(() => {
    if (noWidgetTasks && filter === WIDGETS) setFilter(ALL);
  }, [noWidgetTasks, filter]);

  // While anything is running, re-read the list so a finished run's band lands and its Stop
  // goes away without a manual refresh.
  const anyRunning = tasks?.some((t) => t.running) ?? false;
  // Slower while idle, so a scheduled run that starts with the screen open still gets its Stop.
  useEffect(() => {
    const id = window.setInterval(() => void refresh(), anyRunning ? 10_000 : 45_000);
    return () => window.clearInterval(id);
  }, [anyRunning, refresh]);

  const loadRuns = useCallback(async (taskId: string) => {
    try {
      const runs = await api.taskRuns(taskId);
      setRunsByTask((m) => ({ ...m, [taskId]: runs }));
    } catch {
      setRunsByTask((m) => ({ ...m, [taskId]: [] }));
    }
  }, []);

  function toggleOpen(taskId: string): void {
    setOpenId((id) => {
      const next = id === taskId ? null : taskId;
      if (next !== null && runsByTask[next] === undefined) void loadRuns(next);
      return next;
    });
  }

  // Optimistic enable/disable: flip locally, persist; revert + surface on failure.
  async function flip(task: Task): Promise<void> {
    const next = !task.enabled;
    setTasks((list) => list?.map((t) => (t.id === task.id ? { ...t, enabled: next } : t)) ?? null);
    try {
      const updated = await api.setTaskEnabled(task.id, next);
      setTasks((list) => list?.map((t) => (t.id === task.id ? updated : t)) ?? null);
    } catch (err) {
      setTasks(
        (list) =>
          list?.map((t) => (t.id === task.id ? { ...t, enabled: task.enabled } : t)) ?? null,
      );
      setToast(errorMessage(err));
    }
  }

  async function runNow(task: Task): Promise<void> {
    setRunning((s) => new Set(s).add(task.id));
    try {
      const run = await api.runTask(task.id);
      // A Stop pressed mid-run resolves this request too; its own toast already said so.
      if (run.status === "done") setToast(`Ran “${task.name || "task"}” — see recent runs.`);
      else if (run.error !== STOPPED_ERROR) setToast(run.error ?? "The run failed.");
      await loadRuns(task.id);
      await refresh();
    } catch (err) {
      setToast(errorMessage(err));
    } finally {
      setRunning((s) => {
        const n = new Set(s);
        n.delete(task.id);
        return n;
      });
    }
  }

  async function stopNow(task: Task): Promise<void> {
    try {
      await api.stopTask(task.id);
      setToast(`Stopped “${task.name || "task"}”.`);
    } catch (err) {
      setToast(errorMessage(err));
    }
    await loadRuns(task.id);
    await refresh();
  }

  async function showKey(task: Task): Promise<void> {
    try {
      setKeyReveal(await api.rotateCommandKey(task.id));
    } catch (err) {
      setToast(errorMessage(err));
    }
  }

  async function unlock(task: Task): Promise<void> {
    try {
      await api.unlockCommand(task.id);
      await refresh();
      setToast("Command unlocked.");
    } catch (err) {
      setToast(errorMessage(err));
    }
  }

  async function remove(task: Task): Promise<void> {
    try {
      await api.deleteTask(task.id);
      setTasks((list) => list?.filter((t) => t.id !== task.id) ?? null);
      setToast(`Deleted “${task.name || "task"}”.`);
    } catch (err) {
      setToast(errorMessage(err));
    }
  }

  async function save(): Promise<void> {
    if (draft === null) return;
    setSaving(true);
    try {
      const body = draftToInput(draft);
      let created: Task | null = null;
      if (draft.id) await api.replaceTask(draft.id, body);
      else created = await api.createTask(body);
      setDraft(null);
      await refresh();
      if (created && created.schedule_kind === "on_command") {
        // The box generated the secret; this is the one moment the owner can read it.
        // Shown by rotating so there is a single code path — the same one they use
        // later to replace a key they think is compromised.
        setKeyReveal(await api.rotateCommandKey(created.id));
      } else {
        setToast(draft.id ? "Task saved." : "Task created.");
      }
    } catch (err) {
      setToast(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  // ---- grouping + ordering ----

  const groupIdOf = (t: Task): string | null => t.group_id;
  const tasksInBucket = (bucket: string | null): Task[] =>
    (tasks ?? []).filter((t) => groupIdOf(t) === bucket);

  // Persist the current in-array order of a bucket as its authoritative order/positions.
  async function persistOrder(bucket: string | null, next: Task[]): Promise<void> {
    const ids = next.filter((t) => groupIdOf(t) === bucket).map((t) => t.id);
    try {
      await api.reorderTasks(bucket, ids);
    } catch (err) {
      setToast(errorMessage(err));
      await refresh();
    }
  }

  // Move `task` into `bucket` (null = Ungrouped), appended to that bucket's end.
  async function moveTo(task: Task, bucket: string | null): Promise<void> {
    setMoveFor(null);
    if (task.group_id === bucket) return;
    const next = (tasks ?? [])
      .filter((t) => t.id !== task.id)
      .concat([{ ...task, group_id: bucket }]);
    setTasks(next);
    const label = bucket === null ? "Ungrouped" : (groups.find((g) => g.id === bucket)?.name ?? "");
    setToast(`Moved to “${label}”.`);
    await persistOrder(bucket, next);
  }

  async function moveToNewGroup(task: Task, name: string): Promise<void> {
    setMoveFor(null);
    try {
      const g = await api.createTaskGroup(name);
      setGroups((gs) => [...gs, g]);
      await moveTo(task, g.id);
      // moveTo's own toast can't see the just-created group's name (stale closure).
      setToast(`Created “${g.name}” — task moved.`);
    } catch (err) {
      setToast(errorMessage(err));
      await refresh();
    }
  }

  // Reorder a task within its bucket by one step (the arrow-key path; drag uses the
  // same persist). Swapping in the array is enough — the bucket renders in array order.
  function nudge(task: Task, dir: -1 | 1): void {
    if (tasks === null) return;
    const bucket = task.group_id;
    const inBucket = tasksInBucket(bucket);
    const idx = inBucket.findIndex((t) => t.id === task.id);
    const swapWith = inBucket[idx + dir];
    if (!swapWith) return;
    const next = tasks.filter((t) => t.id !== task.id);
    const at = next.indexOf(swapWith) + (dir === 1 ? 1 : 0);
    next.splice(at, 0, task);
    setTasks(next);
    void persistOrder(bucket, next);
  }

  // Pointer drag: reorder within the same bucket by hovering another card. Uses
  // elementFromPoint over live state (no manual DOM), so React owns the reflow.
  function startDrag(task: Task, e: React.PointerEvent): void {
    e.preventDefault();
    dragId.current = task.id;
    const bucket = task.group_id;
    const onMoveEv = (ev: PointerEvent) => {
      const el = document.elementFromPoint(ev.clientX, ev.clientY);
      const card = el?.closest<HTMLElement>("[data-task-id]");
      const overId = card?.dataset.taskId;
      if (!overId || overId === dragId.current) return;
      setTasks((list) => {
        if (list === null) return list;
        const dragging = list.find((t) => t.id === dragId.current);
        const over = list.find((t) => t.id === overId);
        if (!dragging || !over || over.group_id !== bucket || dragging.group_id !== bucket) {
          return list;
        }
        const next = list.filter((t) => t.id !== dragging.id);
        next.splice(next.indexOf(over), 0, dragging);
        return next;
      });
    };
    const onUp = () => {
      window.removeEventListener("pointermove", onMoveEv);
      window.removeEventListener("pointerup", onUp);
      dragId.current = null;
      // Persist the bucket's settled order.
      setTasks((list) => {
        if (list !== null) void persistOrder(bucket, list);
        return list;
      });
    };
    window.addEventListener("pointermove", onMoveEv);
    window.addEventListener("pointerup", onUp);
  }

  async function commitRename(groupId: string): Promise<void> {
    const name = renameText.trim();
    setRenamingGroup(null);
    const current = groups.find((g) => g.id === groupId);
    if (!name || name === current?.name) return;
    setGroups((gs) => gs.map((g) => (g.id === groupId ? { ...g, name } : g)));
    try {
      await api.renameTaskGroup(groupId, name);
    } catch (err) {
      setToast(errorMessage(err));
      await refresh();
    }
  }

  async function deleteGroup(groupId: string): Promise<void> {
    setArmedDelete(null);
    try {
      await api.deleteTaskGroup(groupId);
      setToast("Group deleted — its tasks moved to Ungrouped.");
      if (filter === groupId) setFilter(ALL);
      await refresh();
    } catch (err) {
      setToast(errorMessage(err));
    }
  }

  // Fold/unfold a category, persisting the choice on this device. Keyed by the bucket
  // (a group id, or the Ungrouped sentinel). Reordering force-expands, so this only
  // fires from the settled "All" view header.
  function toggleCollapse(bucket: string | null): void {
    const key = bucket ?? UNGROUPED_KEY;
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      writeCollapsed(next);
      return next;
    });
  }

  function renderBucket(bucket: string | null, name: string, showHeader: boolean) {
    const list = tasksInBucket(bucket);
    if (list.length === 0 && bucket === null) return null; // no empty Ungrouped header
    // Collapse applies only where headers show (the "All" view) and never mid-reorder,
    // so a folded category can't hide the cards you're dragging.
    const isCollapsed = showHeader && !reordering && collapsed.has(bucket ?? UNGROUPED_KEY);
    return (
      <div key={bucket ?? UNGROUPED} className="task-bucket">
        {showHeader && (
          <div className="task-grouphdr">
            {reordering && bucket !== null && renamingGroup === bucket ? (
              <>
                <input
                  className="task-grename"
                  // biome-ignore lint/a11y/noAutofocus: the header morphed into an input on the user's tap.
                  autoFocus
                  aria-label="Rename group"
                  value={renameText}
                  onChange={(e) => setRenameText(e.target.value)}
                  onBlur={() => void commitRename(bucket)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") void commitRename(bucket);
                    if (e.key === "Escape") setRenamingGroup(null);
                  }}
                />
                <span className="task-gcount">{list.length}</span>
              </>
            ) : reordering ? (
              <>
                <h3 className="task-gname">{name}</h3>
                <span className="task-gcount">{list.length}</span>
              </>
            ) : (
              <button
                type="button"
                className="task-gtoggle"
                aria-expanded={!isCollapsed}
                aria-label={`${isCollapsed ? "Expand" : "Collapse"} ${name}`}
                onClick={() => toggleCollapse(bucket)}
              >
                <span className={`task-gchev${isCollapsed ? "" : " open"}`}>
                  <ChevronRightIcon size={14} />
                </span>
                <h3 className="task-gname">{name}</h3>
                <span className="task-gcount">{list.length}</span>
              </button>
            )}
            {reordering && bucket !== null && renamingGroup !== bucket && (
              <span className="task-gacts">
                <button
                  type="button"
                  className="task-gact"
                  aria-label={`Rename ${name}`}
                  onClick={() => {
                    setRenameText(name);
                    setRenamingGroup(bucket);
                  }}
                >
                  <PencilIcon size={15} />
                </button>
                <button
                  type="button"
                  className={`task-gact${armedDelete === bucket ? " armed" : ""}`}
                  aria-label={armedDelete === bucket ? `Confirm delete ${name}` : `Delete ${name}`}
                  onClick={() =>
                    armedDelete === bucket ? void deleteGroup(bucket) : setArmedDelete(bucket)
                  }
                >
                  {armedDelete === bucket ? "delete?" : <TrashIcon size={15} />}
                </button>
              </span>
            )}
          </div>
        )}
        {!isCollapsed &&
          list.map((task) => (
            <TaskCard
              key={task.id}
              task={task}
              open={openId === task.id}
              // A scheduled run shows as running too (the server says so), so the card offers
              // Stop for it, not only for a "Run now" started on this screen.
              running={running.has(task.id) || task.running}
              reordering={reordering}
              unviewed={isUnviewed(task, viewed)}
              runs={openId === task.id ? (runsByTask[task.id] ?? null) : null}
              onToggleOpen={() => toggleOpen(task.id)}
              onFlip={() => void flip(task)}
              onRun={() => void runNow(task)}
              onStop={() => void stopNow(task)}
              onEdit={() => setDraft(draftFrom(task))}
              onMove={() => setMoveFor(task)}
              onNewKey={() => void showKey(task)}
              onUnlock={() => void unlock(task)}
              onOpenRun={(run) => openRun(task, run)}
              onDragStart={(e) => startDrag(task, e)}
              onNudge={(dir) => nudge(task, dir)}
            />
          ))}
      </div>
    );
  }

  if (draft !== null) {
    return (
      <Editor
        draft={draft}
        onChange={setDraft}
        onClose={() => setDraft(null)}
        onSave={() => void save()}
        saving={saving}
      />
    );
  }

  const ungroupedCount = tasksInBucket(null).length;
  const hasAny = (tasks?.length ?? 0) > 0;
  const futureCount = upcomingCount(board);
  const watchCount = watching?.watches.length ?? 0;
  const widgetTaskCount = widgetTasks?.widgets.length ?? 0;
  const upcoming = (only: boolean) =>
    board !== null && (only || futureCount > 0 || board.ran.length > 0) ? (
      <UpcomingSection
        board={board}
        only={only}
        onOpenChat={(sid, agent) => onOpenSession(sid, agent as TaskAgent)}
        onOpenTask={setSheetRow}
        onChanged={() => void refresh()}
        onToast={setToast}
      />
    ) : null;

  return (
    <PlaceNames.Provider value={placeNames}>
      <TileNames.Provider value={tileNames}>
        <DeviceNames.Provider value={deviceNames}>
          <section className="runs-screen">
            <header className="runs-bar">
              <button
                type="button"
                className="icon-btn"
                onClick={onClose}
                aria-label="Back to launcher"
              >
                <ChevronLeftIcon size={22} />
              </button>
              <h2 className="runs-bar-title">Tasks</h2>
              <button
                type="button"
                className={`icon-btn${reordering ? " on" : ""}`}
                onClick={() => {
                  setReordering((r) => !r);
                  setRenamingGroup(null);
                  setArmedDelete(null);
                }}
                aria-label={reordering ? "Done organizing" : "Organize groups and order"}
                aria-pressed={reordering}
              >
                <ReorderIcon size={20} />
              </button>
              <button
                type="button"
                className="icon-btn"
                onClick={() => setDraft(draftFrom(null))}
                aria-label="New task"
              >
                <PlusIcon size={22} />
              </button>
              <button type="button" className="icon-btn" onClick={refresh} aria-label="Refresh">
                <RefreshIcon size={20} />
              </button>
            </header>
            <EngineBanner />

            {(hasAny || futureCount > 0 || watchCount > 0 || widgetTaskCount > 0) && (
              <div className="task-chiprow" role="tablist" aria-label="Group filter">
                <button
                  type="button"
                  role="tab"
                  aria-selected={filter === ALL}
                  className={`task-chip${filter === ALL ? " on" : ""}`}
                  onClick={() => setFilter(ALL)}
                >
                  All <span className="task-chip-n">{tasks?.length ?? 0}</span>
                </button>
                {board !== null && (
                  <button
                    type="button"
                    role="tab"
                    aria-selected={filter === UPCOMING}
                    className={`task-chip upcoming${filter === UPCOMING ? " on" : ""}`}
                    onClick={() => setFilter(UPCOMING)}
                  >
                    Upcoming <span className="task-chip-n">{futureCount}</span>
                  </button>
                )}
                {watchCount > 0 && (
                  <button
                    type="button"
                    role="tab"
                    aria-selected={filter === WATCHING}
                    className={`task-chip watching${filter === WATCHING ? " on" : ""}`}
                    onClick={() => setFilter(WATCHING)}
                  >
                    Watching <span className="task-chip-n">{watchCount}</span>
                  </button>
                )}
                {widgetTaskCount > 0 && (
                  <button
                    type="button"
                    role="tab"
                    aria-selected={filter === WIDGETS}
                    className={`task-chip widgets${filter === WIDGETS ? " on" : ""}`}
                    onClick={() => setFilter(WIDGETS)}
                  >
                    Widgets <span className="task-chip-n">{widgetTaskCount}</span>
                  </button>
                )}
                {groups.map((g) => (
                  <button
                    type="button"
                    key={g.id}
                    role="tab"
                    aria-selected={filter === g.id}
                    className={`task-chip${filter === g.id ? " on" : ""}`}
                    onClick={() => setFilter(g.id)}
                  >
                    {g.name} <span className="task-chip-n">{tasksInBucket(g.id).length}</span>
                  </button>
                ))}
                {ungroupedCount > 0 && (
                  <button
                    type="button"
                    role="tab"
                    aria-selected={filter === UNGROUPED}
                    className={`task-chip${filter === UNGROUPED ? " on" : ""}`}
                    onClick={() => setFilter(UNGROUPED)}
                  >
                    Ungrouped <span className="task-chip-n">{ungroupedCount}</span>
                  </button>
                )}
              </div>
            )}

            <div className="runs-body">
              {error !== null && (
                <p className="error" role="alert">
                  {error}
                </p>
              )}

              {reordering && (
                <p className="task-reorder-note">
                  Drag the grip to reorder within a group, or focus it and use ↑ ↓. Rename or delete
                  a group from its header.
                </p>
              )}

              {tasks === null && error === null ? (
                <p className="muted">Loading tasks…</p>
              ) : filter === UPCOMING ? (
                upcoming(true)
              ) : filter === WATCHING ? (
                watching && watching.watches.length > 0 ? (
                  <WatchingSection
                    rows={watching.watches}
                    max={watching.max}
                    onOpenChat={(sid, agent) => onOpenSession(sid, agent as TaskAgent)}
                    onChanged={() => void refresh()}
                  />
                ) : (
                  <p className="muted runs-empty">No watches run on the box now.</p>
                )
              ) : filter === WIDGETS ? (
                widgetTasks && widgetTasks.widgets.length > 0 ? (
                  <WidgetTasksSection
                    data={widgetTasks}
                    onOpenChat={(sid, agent) => onOpenSession(sid, agent as TaskAgent)}
                    onChanged={setWidgetTasks}
                  />
                ) : (
                  <p className="muted runs-empty">No widget runs on a schedule or has a helper.</p>
                )
              ) : !hasAny ? (
                <>
                  {upcoming(false)}
                  <p className="muted runs-empty">
                    No tasks yet — create one to have an agent run a prompt for you.
                  </p>
                </>
              ) : filter === ALL ? (
                <>
                  {upcoming(false)}
                  {groups.map((g) => renderBucket(g.id, g.name, true))}
                  {renderBucket(null, "Ungrouped", true)}
                </>
              ) : filter === UNGROUPED ? (
                renderBucket(null, "Ungrouped", false)
              ) : (
                renderBucket(filter, groups.find((g) => g.id === filter)?.name ?? "", false)
              )}

              {openId !== null && !reordering && tasks?.some((t) => t.id === openId) && (
                <div className="task-delwrap">
                  <button
                    type="button"
                    className="task-del"
                    onClick={() => {
                      const t = tasks?.find((x) => x.id === openId);
                      if (t) void remove(t);
                    }}
                  >
                    Delete this task
                  </button>
                </div>
              )}
            </div>

            {sheetRow !== null && (
              <FutureTaskSheet
                row={sheetRow}
                onClose={() => setSheetRow(null)}
                onChanged={() => void refresh()}
                onOpenChat={(sid, agent) => onOpenSession(sid, agent as TaskAgent)}
              />
            )}

            {keyReveal !== null && (
              <CommandKeySheet keyed={keyReveal} onClose={() => setKeyReveal(null)} />
            )}

            {moveFor !== null && (
              <MoveTaskSheet
                taskName={moveFor.name || "task"}
                currentGroupId={moveFor.group_id}
                groups={groups}
                onMove={(gid) => void moveTo(moveFor, gid)}
                onCreateAndMove={(name) => void moveToNewGroup(moveFor, name)}
                onClose={() => setMoveFor(null)}
              />
            )}

            {toast !== null && (
              <output className="runs-toast">
                <CheckIcon size={16} />
                {toast}
                <button
                  type="button"
                  className="runs-toast-x"
                  onClick={() => setToast(null)}
                  aria-label="Dismiss"
                >
                  <XIcon size={14} />
                </button>
              </output>
            )}
          </section>
        </DeviceNames.Provider>
      </TileNames.Provider>
    </PlaceNames.Provider>
  );
}
