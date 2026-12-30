import { type ReactNode, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { useTailWindow } from "../agent/tailWindow";
import { useStitchedTail } from "../agent/useStitchedTail";
import {
  ApiError,
  type BoxHealth,
  type BoxUpdates,
  type ContainerStatus,
  type GrowbotStatus,
  type HostSettings,
  type MetricRange,
  type MetricsHistory,
  type MinecraftStatus,
  type MinecraftVersion,
  type OpsMetrics,
  type PanelStatusOut,
  type UpdateStatus,
  type UpdateTarget,
  api,
} from "../api/client";
import { AddWatchSheet } from "../components/AddWatchSheet";
import { Dialog } from "../components/Dialog";
import { LocalEngineSection, engineGlance } from "../components/LocalEngineCard";
import { OpsCard } from "../components/OpsCard";
import { PageLayer } from "../components/PageLayer";
import { PickOne } from "../components/PickOne";
import { TimeSeriesPlot } from "../components/TimeSeriesPlot";
import {
  BotIcon,
  ClockIcon,
  CubeIcon,
  DatabaseIcon,
  LayersIcon,
  MemoryIcon,
  MonitorIcon,
  ShieldIcon,
} from "../components/icons";
import { bucketWidth, serverMetricSeries } from "../components/serverMetricSeries";
import { clearEngineFocus, useEngineSnapshot } from "../engineState";
import { useFootFollow, useStickToFoot } from "../footFollow";
import { robotState } from "../growbot";
import { useLastValue } from "../lastValue";
import {
  type ConfirmSpec,
  MC_SERVICE,
  type McLevel,
  confirmContext,
  confirmFor,
  glanceOf,
  tileOf,
} from "../minecraft";
import { usePacedText } from "../pacedText";
import { agoLabel, panelConcerns, panelFacts, panelHealth } from "../panelStatus";
import { TOOL_FADE_MS, useStreamFade } from "../streamFade";
import { isForeground, onForegroundSignals, useForeground, useForegroundRef } from "../visibility";
import { watchBridge } from "../watchWalk";
import { APP_URL, GETTING_MS } from "./DevicesSettings";
import { PanelLook } from "./PanelLook";
import { RunsScreen } from "./RunsScreen";
import { ON_MEANS_BY_ITSELF } from "./UpdateSettings";
import "./growbot.css";

function fmtBytes(n: number): string {
  if (n >= 2 ** 30) return `${(n / 2 ** 30).toFixed(1)} GB`;
  if (n >= 2 ** 20) return `${(n / 2 ** 20).toFixed(0)} MB`;
  return `${(n / 1024).toFixed(0)} KB`;
}

/** Split system memory the way the residency floor counts it (`host_metrics.read_memory_gb`):
 * page cache is USED. `free` is only MemFree plus reclaimable slab; `cache` (page cache +
 * buffers) is a named part of `used`, not of `free`. That is the one definition every memory
 * number in the app uses, so this tile, the history graph and the LLM settings meter agree.
 * It is not `free`/`htop`'s: on this box the cache is mostly a second copy of model weights,
 * and reclaiming it with the iGPU's GTT pinned is what livelocks the host, so calling it
 * available once read ~8 GB emptier here than the meter that decides whether a model loads.
 * Falls back to the kernel's MemAvailable when the supervisor doesn't report the breakdown. */
function memParts(m: OpsMetrics): {
  total: number;
  used: number;
  cache: number;
  free: number;
} {
  const total = m.mem_total_bytes;
  const mb = m.mem_breakdown;
  if (!mb || mb.MemFree === undefined) {
    const used = Math.max(0, total - m.mem_available_bytes);
    return { total, used, cache: 0, free: Math.max(0, m.mem_available_bytes) };
  }
  const free = Math.min(total, mb.MemFree + (mb.SReclaimable ?? 0));
  const used = Math.max(0, total - free);
  const cache = Math.min((mb.Cached ?? 0) + (mb.Buffers ?? 0), used);
  return { total, used, cache, free };
}

function fmtUptime(seconds: number): string {
  const d = Math.floor(seconds / 86400);
  const h = Math.floor((seconds % 86400) / 3600);
  return d > 0 ? `${d}d ${h}h` : `${h}h ${Math.floor((seconds % 3600) / 60)}m`;
}

// The gradient is anchored to the full track (an opaque overlay masks the unused
// right portion), so a bar's color reflects ABSOLUTE load — green low, red only
// near full — matching the LLM memory meter's look. `util` drops the red stop:
// a pegged GPU during inference is healthy, not alarming.
function Meter({
  used,
  total,
  tone = "resource",
}: {
  used: number;
  total: number;
  tone?: "resource" | "util";
}) {
  const pct = total > 0 ? Math.min(100, (used / total) * 100) : 0;
  return (
    <div className={`meter meter-${tone}`}>
      <div className="meter-empty" style={{ width: `${100 - pct}%` }} />
    </div>
  );
}

function errorMessage(err: unknown): string {
  return err instanceof ApiError ? err.message : "Request failed. Is the server reachable?";
}

function badgeClass(value: string): string {
  if (value === "running" || value === "healthy") return "badge ok";
  if (value === "exited" || value === "dead" || value === "unhealthy") return "badge bad";
  return "badge warn";
}

// ===== Health levels — the roll-up that colors service dots and group state =====

// "off" is a service stopped on purpose. It is drawn gray and never counts against its group,
// so a box with its opt-in extras switched off reads as healthy — before it did, AI and
// "AI - Optional" sat amber and red for good and the color stopped meaning anything.
type Level = "ok" | "warn" | "bad" | "off";
const LEVEL_RANK: Record<Level, number> = { off: 0, ok: 0, warn: 1, bad: 2 };

// Services the box runs only when switched on (a compose profile): stopped is their normal
// resting state. The chosen engine (Gufo) is the exception — it is opt-in to the stack but the
// one local AI runs on, so it stopping is a failure, not a choice (see `svcLevel`). The retired
// engines' services stay listed so a leftover container reads as off, never as down.
const OPT_IN_SERVICES = new Set([
  "local-llm",
  "flash-next",
  "gufo",
  "comfyui",
  "sdr",
  "mqtt",
  "mqtt-ingest",
  "cloudflared",
  "migrate",
  "wipe",
]);

/** `chosenEngine` is the compose service of the engine the owner chose, when known. */
function svcLevel(c: ContainerStatus, chosenEngine: string | null): Level {
  const stopped = c.state === "exited" || c.state === "created";
  if (stopped && OPT_IN_SERVICES.has(c.service) && c.service !== chosenEngine) return "off";
  if (c.state === "exited" || c.state === "dead") return "bad";
  if (c.health === "unhealthy") return "bad";
  if (c.health === "starting" || c.state === "restarting" || c.state === "created") return "warn";
  if (c.state === "running") return c.health === null || c.health === "healthy" ? "ok" : "warn";
  return "warn";
}

function worse(a: Level, b: Level): Level {
  return LEVEL_RANK[b] > LEVEL_RANK[a] ? b : a;
}

function groupLevel(items: ContainerStatus[], chosenEngine: string | null): Level {
  return items.reduce<Level>((w, c) => worse(w, svcLevel(c, chosenEngine)), "ok");
}

/** Services are grouped by what they are FOR, so the list stays scannable as the stack grows.
 * Grouping is frontend-only — the backend status payload is flat. Every compose service is
 * assigned a group here; anything unrecognized still falls into a trailing "Other" group, and
 * empty groups don't render. */
const SERVICE_GROUPS: { label: string; services: string[] }[] = [
  // The app itself and the way in: without any one of these the app is down or unreachable
  // (db/web/postgres are alias names some deploys use).
  {
    label: "Core",
    services: ["api", "worker", "supervisor", "db", "postgres", "web", "proxy", "cloudflared"],
  },
  // Everything that runs a model on the box, opt-in ones included — they show as off.
  {
    label: "Models",
    services: ["flash-next", "gufo", "local-llm", "embed", "tts-stt", "rapidocr", "comfyui"],
  },
  // What the assistant reaches for mid-answer.
  {
    label: "Assistant tools",
    services: [
      "searxng",
      "reader",
      "byparr",
      "browser",
      "egress",
      "htmlrender",
      "pysandbox",
      "videorender",
    ],
  },
  // Hardware and screens around the house, and the phones' location feed.
  {
    label: "Devices",
    services: ["wall", "endpoint", "growbot", "cast", "camaudio", "sdr", "mqtt", "mqtt-ingest"],
  },
  { label: "Apps", services: ["minecraft", "jlaunch"] },
  // Run-once maintenance containers — present only while one runs.
  { label: "One-shot jobs", services: ["migrate", "wipe"] },
];

// What each service is, in the owner's words, beside its compose name.
const SERVICE_WHAT: Record<string, string> = {
  api: "app server",
  worker: "background jobs",
  supervisor: "updates and restarts",
  db: "database",
  postgres: "database",
  proxy: "front door",
  cloudflared: "remote-access tunnel",
  // A leftover container of an engine retired for Gufo, until the box's next update removes it.
  "flash-next": "retired engine",
  gufo: "Gufo engine",
  "local-llm": "retired engine",
  embed: "search embeddings",
  "tts-stt": "speech in and out",
  rapidocr: "text from images",
  comfyui: "image generation",
  searxng: "web search",
  reader: "page reader",
  byparr: "bot-challenge solver",
  browser: "browse agent's browser",
  egress: "browser's filtered way out",
  htmlrender: "HTML to image",
  pysandbox: "runs Python",
  videorender: "HTML to video",
  wall: "wall display",
  endpoint: "panel and robot flasher",
  growbot: "desk robots",
  cast: "TVs in the house",
  sdr: "radio",
  mqtt: "location broker",
  "mqtt-ingest": "location feed",
  minecraft: "Bedrock server",
  jlaunch: "long compute jobs",
  migrate: "schema migration",
  wipe: "install reset",
};

function groupContainers(
  containers: ContainerStatus[],
): { label: string; items: ContainerStatus[] }[] {
  const groups = SERVICE_GROUPS.map((g) => ({ label: g.label, items: [] as ContainerStatus[] }));
  const other: ContainerStatus[] = [];
  for (const c of containers) {
    const group = groups.find((_, i) => SERVICE_GROUPS[i]?.services.includes(c.service));
    if (group) group.items.push(c);
    else other.push(c);
  }
  const result = groups.filter((g) => g.items.length > 0);
  if (other.length > 0) result.push({ label: "Other", items: other });
  return result;
}

// ===== Server update — the one Update on the screen, right under the vitals =====

type UpdatePhase =
  | { step: "idle" }
  | { step: "confirm" }
  | { step: "running"; log: string; unreachable: boolean }
  | { step: "done"; ok: boolean; log: string };

const UPDATE_POLL_MS = 3000;
// A status read that has not answered by now is dropped so the next tick can try again.
const UPDATE_READ_TIMEOUT_MS = 10_000;
// How long a finished update's result greets the owner when they reopen the app.
const UPDATE_RESULT_FRESH_MS = 60 * 60 * 1000;
const UPDATE_SEEN_KEY = "jbrain.ops.update-seen";
const LOG_FOLLOW_SLACK_PX = 40;
// A read's new lines are let out over a little more than the wait for the next read, so the
// log never stands still between reads (pacedText.ts).
const LOG_PACE_MS = UPDATE_POLL_MS * 1.25;
// Failed reads an idle card retries before waiting for the next open or resume.
const IDLE_RETRY_READS = 20;

function updateResultIsFresh(finishedAt: string | null | undefined): boolean {
  if (!finishedAt) return false;
  const ended = Date.parse(finishedAt);
  if (Number.isNaN(ended) || Date.now() - ended > UPDATE_RESULT_FRESH_MS) return false;
  try {
    return localStorage.getItem(UPDATE_SEEN_KEY) !== finishedAt;
  } catch {
    return true;
  }
}

function withTimeout<T>(promise: Promise<T>, ms: number): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const t = setTimeout(() => reject(new Error("timed out")), ms);
    promise.then(
      (v) => {
        clearTimeout(t);
        resolve(v);
      },
      (e: unknown) => {
        clearTimeout(t);
        reject(e instanceof Error ? e : new Error(String(e)));
      },
    );
  });
}

/** The version of the Android app this page is open in, or null in a browser. */
function appVersion(): number | null {
  const found = / JBrainOwner\/(\d+)/.exec(navigator.userAgent);
  return found ? Number(found[1]) : null;
}

/** A row of the card: the three switches, and the keyboard, which goes with the phone's. */
type UpdateRow = UpdateTarget | "keyboard";

const TARGETS: { id: UpdateRow; name: string; short: string; icon: string }[] = [
  { id: "server", name: "Server", short: "server", icon: "server" },
  { id: "phone", name: "Android app", short: "phone", icon: "phone" },
  // Owner 2026-12-26: "Can we maybe list the keyboard app here then too?"
  { id: "keyboard", name: "JBrain Keyboard", short: "keyboard", icon: "keyboard" },
  { id: "watch", name: "Pixel Watch", short: "watch", icon: "watch" },
];

/** The rows this box reports: one from before the keyboard's row has none for it. */
function rowsOf(u: BoxUpdates) {
  return TARGETS.filter((t) => (u as Partial<BoxUpdates>)[t.id] !== undefined);
}

function TargetIcon({ kind }: { kind: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7} aria-hidden="true">
      {kind === "server" && (
        <>
          <rect x="4" y="4" width="16" height="7" rx="2" />
          <rect x="4" y="13" width="16" height="7" rx="2" />
          <path d="M8 7.5h.01M8 16.5h.01" />
        </>
      )}
      {kind === "phone" && (
        <>
          <rect x="7" y="3" width="10" height="18" rx="2.5" />
          <path d="M11 18h2" />
        </>
      )}
      {kind === "keyboard" && (
        <>
          <rect x="3" y="6" width="18" height="12" rx="2.5" />
          <path d="M7 10h.01M10 10h.01M13 10h.01M16 10h.01M8 14h8" />
        </>
      )}
      {kind === "watch" && (
        <>
          <circle cx="12" cy="12" r="5.5" />
          <path d="M9 6.8 9.6 3h4.8l.6 3.8M9 17.2l.6 3.8h4.8l.6-3.8M12 10v2l1.3 1" />
        </>
      )}
    </svg>
  );
}

/** "Dec 24, 11:42 AM" for an ISO time; the raw text for anything else (an unknown build time). */
function builtLabel(iso: string): string {
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return iso;
  return new Date(t).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

/** Each row's two lines: what is new for it, and the versions behind that (owner 2026-12-24:
 *  "maybe also just show versions of things too"). */
function targetLines(
  id: UpdateRow,
  u: BoxUpdates,
  running: boolean,
): { text: string; tone: "new" | "ok" | ""; versions: string } {
  if (id === "server") {
    const s = u.server;
    const known = s.describe !== "unknown" ? s.describe : s.sha.slice(0, 7);
    const built = Number.isNaN(Date.parse(s.built)) ? "" : ` · built ${builtLabel(s.built)}`;
    const versions = known === "unknown" ? "Version not known" : `Running ${known}${built}`;
    if (running) return { text: "Updating…", tone: "new", versions };
    if (s.behind === null) return { text: "Pulls the latest main", tone: "", versions };
    if (s.behind === 0) return { text: "Up to date", tone: "ok", versions };
    return { text: `${s.behind} new on main`, tone: "new", versions };
  }
  const box = u[id].version;
  // Open in the phone app, the page knows the phone's version better than the box's last report.
  const mine = (id === "phone" ? appVersion() : null) ?? u[id].running;
  const versions = [
    mine !== null ? `Running ${mine}` : "Running version not reported yet",
    box !== null ? `box has ${box}` : null,
  ]
    .filter(Boolean)
    .join(" · ");
  if (box === null) return { text: "The box has none yet", tone: "", versions };
  if (mine !== null && mine >= box) return { text: "Up to date", tone: "ok", versions };
  if (mine !== null) return { text: `Version ${box} ready`, tone: "new", versions };
  return { text: `Version ${box} on the box`, tone: "", versions };
}

type Known = BoxUpdates | null | "failed";

/** The rows whose switch is on; all of them before the box has said. */
function switchedOn(u: Known): UpdateRow[] {
  if (u === null || u === "failed") return TARGETS.map((t) => t.id);
  return rowsOf(u)
    .filter((t) => u[t.id].auto)
    .map((t) => t.id);
}

/** "installs" for one target, "install" for two. */
function verb(targets: UpdateRow[], base: string): string {
  return targets.length === 1 ? `${base}s` : base;
}

/** What Update now will do, for its button: the targets switched on, in the order it does them. */
export function updateScope(on: UpdateRow[]): string {
  const apps = TARGETS.filter((t) => t.id !== "server" && on.includes(t.id)).map(
    (t) => `the ${t.short}`,
  );
  if (on.length === 0) return "Every switch is off";
  const server = on.includes("server");
  const text = server
    ? apps.length > 0
      ? `The server, then ${listed(apps)}`
      : "The server"
    : listed(apps);
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** The card's one line while closed (owner 2026-12-24: "a collapsed one-liner unless I open
 *  it"): whether anything has an update waiting, at a glance. */
export function updatesSummary(
  u: Known,
  phase: UpdatePhase["step"],
  ok?: boolean,
): { text: string; tone: "new" | "ok" | "" } {
  if (phase === "running") return { text: "Update running", tone: "new" };
  if (phase === "done")
    return ok ? { text: "Update complete", tone: "ok" } : { text: "Update failed", tone: "" };
  if (u === null) return { text: "Checking…", tone: "" };
  if (u === "failed") return { text: "Couldn't check", tone: "" };
  // Only what will update counts as waiting; a target switched off is named as off.
  const lines = rowsOf(u).map((t) => ({ t, on: u[t.id].auto, line: targetLines(t.id, u, false) }));
  const on = lines.filter((l) => l.on);
  // The keyboard goes with the phone's switch, so the phone named as off says it.
  const off = lines.filter((l) => !l.on && l.t.id !== "keyboard").map((l) => l.t.short);
  const offNote = off.length > 0 ? ` · ${listed(off)} off` : "";
  if (on.length === 0) return { text: "Every switch is off", tone: "" };
  const waiting = on.filter((l) => l.line.tone === "new").map((l) => l.t.short);
  if (waiting.length > 0) {
    return { text: `New for the ${listed(waiting)}${offNote}`, tone: "new" };
  }
  // A keyboard never put on (or a phone app too old to say) is no reason to doubt the rest.
  const counted = on.filter((l) => !(l.t.id === "keyboard" && u.keyboard.running === null));
  if (counted.every((l) => l.line.tone === "ok")) {
    return { text: off.length > 0 ? `Up to date${offNote}` : "All up to date", tone: "ok" };
  }
  return { text: `Nothing new found${offNote}`, tone: "" };
}

function listed(names: string[]): string {
  if (names.length < 2) return names.join("");
  return `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

/** The fallback tap for a phone whose quiet install didn't happen (an app from before it could):
 *  hands the file to Android's installer (android Updater.kt). Only inside the app, behind. */
function PhoneInstall() {
  const [getting, setGetting] = useState(false);
  // The page never hears how it ended, so after a while the tap is offered again.
  useEffect(() => {
    if (!getting) return;
    const t = setTimeout(() => setGetting(false), GETTING_MS);
    return () => clearTimeout(t);
  }, [getting]);
  return (
    <a
      className="ops-updates-fallback"
      href={APP_URL}
      download="jbrain.apk"
      aria-disabled={getting || undefined}
      onClick={(e) => {
        // A second tap would fetch the whole file again behind the first.
        if (getting) e.preventDefault();
        else setGetting(true);
      }}
    >
      {getting ? "Downloading… the installer opens when it's done" : "Install it now"}
    </a>
  );
}

/** The watch's own pointer for a build it may not install itself (moved here from the old
 *  Settings → Devices, owner 2026-12-24): walked on this page where the app's bridge can, else on
 *  the app's own screen. */
function UpdateWatch() {
  const [walking, setWalking] = useState(false);
  const bridge = watchBridge();
  if (!bridge && typeof window.__jbrainUpdateWatch !== "function") return null;
  return (
    <>
      <button
        type="button"
        className="ops-updates-fallback"
        onClick={() => (bridge ? setWalking(true) : window.__jbrainUpdateWatch?.())}
      >
        Update the watch
      </button>
      {walking && bridge && (
        <AddWatchSheet bridge={bridge} update={true} onClose={() => setWalking(false)} />
      )}
    </>
  );
}

/** The keyboard's own screen in the phone app, whose Update asks Android when a quiet install
 *  couldn't go in by itself. Only inside the app. */
function UpdateKeyboard() {
  if (typeof window.__jbrainKeyboard?.open !== "function") return null;
  return (
    <button
      type="button"
      className="ops-updates-fallback"
      onClick={() => window.__jbrainKeyboard?.open()}
    >
      Update the keyboard
    </button>
  );
}

/** The rows (owner 2026-12-24, mock docs/mocks/update-controls/ A): what is new for each.
 *  Which of them Update now takes in is a standing choice, so its switches are Server settings →
 *  Updates (settings sweep W2). */
function UpdateTargets({
  u,
  running,
  serverRun,
}: {
  u: Known;
  running: boolean;
  /** The run's status and log, opened right under the Server row (owner 2026-12-27). */
  serverRun: ReactNode;
}) {
  if (u === "failed") {
    return <p className="ops-updates-note">The box didn't say what's new. Open Ops again.</p>;
  }
  if (u === null) return null;
  return (
    <div className="ops-updates">
      {rowsOf(u).flatMap((t) => {
        const lines = targetLines(t.id, u, running);
        // Switched off, the row says so rather than offering what Update now won't install.
        const line = u[t.id].auto ? lines : { ...lines, text: "Left out of Update now", tone: "" };
        const row = (
          <div key={t.id} className="ops-updates-row">
            <span className="ops-updates-ico">
              <TargetIcon kind={t.icon} />
            </span>
            <span className="ops-updates-main">
              <span className="ops-updates-name">{t.name}</span>
              <span className={`ops-updates-line${line.tone ? ` ${line.tone}` : ""}`}>
                {line.text}
              </span>
              <span className="ops-updates-versions">{line.versions}</span>
              {t.id === "phone" && lines.tone === "new" && appVersion() !== null && (
                <PhoneInstall />
              )}
              {t.id === "keyboard" && lines.tone === "new" && <UpdateKeyboard />}
              {/* A watch already on the box's build has nothing to walk; a fresh install is
                  Settings → Devices. */}
              {t.id === "watch" && lines.tone !== "ok" && <UpdateWatch />}
            </span>
          </div>
        );
        return t.id === "server" && serverRun ? [row, serverRun] : [row];
      })}
    </div>
  );
}

function UpdateControl() {
  const [phase, setPhase] = useState<UpdatePhase>({ step: "idle" });
  const [refused, setRefused] = useState<string | null>(null);
  // Why the last Update now left the server alone: already current, or its switch is off.
  const [skipped, setSkipped] = useState<"current" | "off" | null>(null);
  const [open, setOpen] = useState(false);
  const [u, setU] = useState<Known>(null);
  const load = useCallback(() => {
    api
      .boxUpdates()
      .then((got) => alive.current && setU(got))
      .catch(() => alive.current && setU("failed"));
  }, []);
  const timer = useRef<ReturnType<typeof setInterval> | null>(null);
  // One status read at a time: a read that hangs while the stack restarts must not let
  // a pile of later ones land out of order and rewind the log.
  const inFlight = useRef(false);
  // Bumped by a new Update tap, so a read that began before it cannot end the new run.
  const generation = useRef(0);
  const alive = useRef(true);
  // Whether a run is being watched, and how many reads in a row failed while idle.
  const watching = useRef(false);
  const failedReads = useRef(0);
  const finishedAt = useRef<string | null>(null);
  const openedFor = useRef<string | null>(null);
  // Kept beside localStorage so a dismiss holds for this session even where storage throws.
  const dismissedAt = useRef<string | null>(null);
  const logRef = useRef<HTMLPreElement | null>(null);
  const { stick, onScroll: onLogScroll } = useStickToFoot(LOG_FOLLOW_SLACK_PX);
  // While the app is backgrounded the status poll goes silent; the server-side
  // update runs on regardless, and the next foreground tick picks it back up.
  const foregroundRef = useForegroundRef();

  const stopPolling = useCallback(() => {
    if (timer.current !== null) clearInterval(timer.current);
    timer.current = null;
  }, []);

  const poll = useCallback(async () => {
    if (!alive.current || !foregroundRef.current || inFlight.current) return;
    inFlight.current = true;
    const gen = generation.current;
    const arm = () => {
      if (timer.current === null) timer.current = setInterval(() => void poll(), UPDATE_POLL_MS);
    };
    let status: UpdateStatus;
    try {
      status = await withTimeout(api.opsUpdateStatus(), UPDATE_READ_TIMEOUT_MS);
    } catch {
      if (!alive.current || gen !== generation.current) return;
      // The stack restarts mid-update — the api going away briefly is expected, not a
      // failure. Keep polling, even from idle: an app opened inside that window has to
      // keep asking until it learns whether an update is running (for a minute or so
      // from idle, so a box that is simply down is not asked forever).
      failedReads.current += 1;
      setPhase((p) => (p.step === "running" ? { ...p, unreachable: true } : p));
      if (watching.current || failedReads.current <= IDLE_RETRY_READS) arm();
      return;
    } finally {
      inFlight.current = false;
    }
    if (!alive.current || gen !== generation.current) return;
    failedReads.current = 0;
    if (status.state === "running") {
      watching.current = true;
      setPhase({ step: "running", log: status.log_tail, unreachable: false });
      arm();
      return;
    }
    stopPolling();
    const watched = watching.current;
    watching.current = false;
    if (status.state !== "exited") {
      // No updater at all (one reaped as hung): nothing left to watch.
      setPhase((p) => (p.step === "running" ? { step: "idle" } : p));
      return;
    }
    const ended = status.finished_at ?? null;
    finishedAt.current = ended;
    const fresh = updateResultIsFresh(ended) && ended !== dismissedAt.current;
    // The rows were read before the update; what it brought in is read again.
    if (watched) load();
    // A failure is not left behind a closed card: its log says why.
    // Once per result: a card closed over it stays closed on the next return to the app.
    if (fresh && status.exit_code !== 0 && openedFor.current !== ended) {
      openedFor.current = ended;
      setOpen(true);
    }
    setPhase((p) =>
      // An update this screen watched always shows its result; one found on opening
      // the app shows it only if it ended recently and was not dismissed already.
      p.step === "running" || p.step === "done" || fresh
        ? { step: "done", ok: status.exit_code === 0, log: status.log_tail }
        : p,
    );
  }, [stopPolling, foregroundRef, load]);

  // Closing the app throws this component away, so on every open (and every return to
  // the foreground) ask the box whether an update is running and pick it back up.
  useEffect(() => {
    alive.current = true;
    load();
    void poll();
    const off = onForegroundSignals(() => {
      if (isForeground()) void poll();
    });
    return () => {
      alive.current = false;
      off();
      stopPolling();
    };
  }, [poll, stopPolling, load]);

  // The log streams in like an agent's reply (owner 2026-12-22): each read's tail is joined
  // onto the last so only the end grows, that growth is let out a word at a time over about
  // the wait for the next read, each word fades in, and the box follows its end by the pixel
  // unless the owner has scrolled up to read something.
  const log = phase.step === "running" || phase.step === "done" ? phase.log : "";
  const joined = useStitchedTail(log);
  const streamed = usePacedText(joined, LOG_PACE_MS);
  const shownLog = useTailWindow(streamed);
  // Still live while the last read's lines are being let out after the run has ended.
  const logLive = phase.step === "running" || streamed.length < joined.length;
  // The fade and its runway stay on once a run has ended, so the last words let out still fade
  // and the box's foot does not step as the runway goes.
  const logShown = phase.step === "running" || phase.step === "done";
  useStreamFade(logRef, logShown, streamed, {
    total: streamed.length,
    fadeExisting: false,
    fadeMs: TOOL_FADE_MS,
  });
  useFootFollow(logRef, logRef, logLive, streamed, stick);
  // A finished log, or one opened at rest, just sits at its foot.
  // biome-ignore lint/correctness/useExhaustiveDependencies: re-pin per log change; the effect reads the DOM
  useLayoutEffect(() => {
    const el = logRef.current;
    if (el !== null && stick.current && !logLive) el.scrollTop = el.scrollHeight;
  }, [shownLog, logLive]);
  // Under the Server row when the rows are listed; at the card's foot when they aren't. A move
  // between the two mounts a fresh box at its top, so a followed log is pinned again.
  const underServer = u !== null && u !== "failed" && u.server !== undefined;
  // biome-ignore lint/correctness/useExhaustiveDependencies: re-pin when the box moves or reopens
  useLayoutEffect(() => {
    const el = logRef.current;
    if (el !== null && stick.current) el.scrollTop = el.scrollHeight;
  }, [underServer, open]);

  function markSeen() {
    const ended = finishedAt.current;
    if (ended === null) return;
    dismissedAt.current = ended;
    try {
      localStorage.setItem(UPDATE_SEEN_KEY, ended);
    } catch {
      // Private mode: the ref still holds it for this session.
    }
  }

  function dismiss() {
    markSeen();
    setPhase({ step: "idle" });
  }

  async function start() {
    generation.current += 1;
    setRefused(null);
    setSkipped(null);
    let got: Awaited<ReturnType<typeof api.updateNow>>;
    try {
      // The box's update, and the apps told to install what they find (a running one is joined).
      got = await api.updateNow();
    } catch (err) {
      // The owner has no shell to find out why (CLAUDE.md #10): the box's own reason, on the card.
      setRefused(err instanceof ApiError ? err.message : "The box didn't answer. Try again.");
      setPhase({ step: "idle" });
      return;
    }
    if (got.server === "current" || got.server === "off") {
      // Already on the latest main (owner 2026-12-24: "they shouldn't update if they are up to
      // date"), or switched off: nothing restarts; the rows are read again, as the tap asked
      // GitHub afresh.
      setSkipped(got.server);
      setPhase({ step: "idle" });
      load();
      return;
    }
    // Again after the POST: a read that began during it may still describe the last run.
    generation.current += 1;
    watching.current = true;
    // A new run is followed from its start, wherever the last one was left.
    (stick as { current: boolean }).current = true;
    setPhase({ step: "running", log: "[update] starting", unreachable: false });
    stopPolling();
    timer.current = setInterval(() => void poll(), UPDATE_POLL_MS);
  }

  const on = switchedOn(u);
  const apps = on.filter((t) => t !== "server");
  const glance = updatesSummary(u, phase.step, phase.step === "done" ? phase.ok : undefined);
  // The heading holds the button (the WAI-ARIA disclosure), so it stays a heading to a reader.
  const head = (
    <h2 className="ops-updates-title">
      <button
        type="button"
        className={`ops-updates-head${open ? " open" : ""}`}
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        <span className="ops-updates-head-name">Updates</span>
        <span className={`ops-updates-line${glance.tone ? ` ${glance.tone}` : ""}`}>
          {glance.text}
        </span>
        <span className="ops-scaret" aria-hidden="true">
          ›
        </span>
      </button>
    </h2>
  );
  if (!open) return <div className="ops-update-row">{head}</div>;
  const run = (phase.step === "running" || phase.step === "done") && (
    <div key="run" className="ops-update-run">
      {/* A Server row that says Updating… needs no second one; only a restart adds to it. */}
      {phase.step === "running" && (phase.unreachable || !underServer || !u.server.auto) && (
        <p className="muted">{phase.unreachable ? "Stack restarting — hold on…" : "Updating…"}</p>
      )}
      {phase.step === "done" && (
        <p className={phase.ok ? "muted" : "ops-error"}>
          {phase.ok ? "Update complete." : "Update failed — see log."}
        </p>
      )}
      {/* One element for both views, so reopening mid-update or finishing keeps the
          follow position instead of remounting at the top. */}
      <pre className="ops-update-log" ref={logRef} onScroll={onLogScroll} data-stream-runway="">
        {shownLog}
      </pre>
    </div>
  );
  return (
    <div className="ops-update-row">
      {head}
      <UpdateTargets u={u} running={phase.step === "running"} serverRun={underServer && run} />
      {phase.step === "idle" && (
        <button
          type="button"
          className="ops-update-now"
          disabled={on.length === 0}
          onClick={() => setPhase({ step: "confirm" })}
        >
          Update now
          <small>{updateScope(on)}</small>
        </button>
      )}
      {phase.step === "confirm" && (
        <button
          type="button"
          className="ops-update-now danger"
          onClick={() => void start()}
          onBlur={() => setPhase({ step: "idle" })}
        >
          Tap again to update
          <small>
            {on.includes("server")
              ? "Pulls the latest main, rebuilds, restarts"
              : `${updateScope(on)} ${verb(on, "install")} what the box has`}
          </small>
        </button>
      )}
      {refused !== null && phase.step === "idle" && <p className="ops-error">{refused}</p>}
      {skipped !== null && phase.step === "idle" && (
        <p className="ops-updates-note">
          {skipped === "current"
            ? "The server is already on the latest main, so it was left alone."
            : "The server's switch is off, so it was left out."}
          {apps.length > 0 &&
            ` ${updateScope(apps)} ${verb(apps, "install")} anything newer the box has.`}
          {skipped === "off" &&
            apps.length > 0 &&
            " New app builds come in with the server's update, so they wait for it."}
        </p>
      )}
      {(phase.step === "idle" || phase.step === "confirm") && (
        <p className="ops-updates-note">
          Update now updates what is switched on and skips what is up to date. Off is off: nothing
          updates that one.
          {ON_MEANS_BY_ITSELF &&
            " On, it also updates by itself: the server at 5 AM when main has changed, the phone when you leave the app, the watch on its charger."}{" "}
          The switches: Server settings → Updates.
        </p>
      )}
      {phase.step !== "idle" && phase.step !== "confirm" && (
        <p className="ops-updates-note">
          The phone installs its new version when you leave the app, the watch on its charger or
          from the line on its screen.
        </p>
      )}
      {!underServer && run}
      {phase.step === "done" && (
        <>
          {phase.ok && (
            <button
              type="button"
              onClick={() => {
                markSeen();
                window.location.reload();
              }}
            >
              Reload app
            </button>
          )}
          <button type="button" onClick={dismiss}>
            Dismiss
          </button>
        </>
      )}
    </div>
  );
}

// ===== Vitals — the current readings, always open at the top =====

/** What of the metrics may stay on the device: not the process list, whose full command lines
 *  can carry a token or a password in a URL. Without it the Memory page's first paint falls
 *  back to per-container totals until the fresh read lands. */
export function keptMetrics(m: OpsMetrics): OpsMetrics {
  return { ...m, processes: [] };
}

/** "from 3 min ago" for a kept copy still on screen. */
export function keptLabel(at: number, now = Date.now()): string {
  const min = Math.floor((now - at) / 60_000);
  if (min < 1) return "from just now";
  if (min < 60) return `from ${min} min ago`;
  const h = Math.floor(min / 60);
  return `from ${h} h ago`;
}

function VitalsCard({
  metrics,
  keptAt,
  onRefresh,
  busy,
}: {
  metrics: OpsMetrics | null;
  /** When the numbers on screen were read, while they are still the last visit's copy. */
  keptAt: number | null;
  onRefresh: () => void;
  busy: boolean;
}) {
  const refresh = (
    <button type="button" className="ops-refresh" onClick={onRefresh} disabled={busy}>
      {busy ? "Refreshing…" : "Refresh"}
    </button>
  );
  if (metrics === null) {
    return (
      <section className="ops-card ops-vitals" aria-label="Vitals">
        <p className="muted ops-vitals-empty">metrics unavailable.</p>
        <div className="ops-vitals-foot">{refresh}</div>
      </section>
    );
  }
  // Page cache counts as used, exactly as the LLM settings meter counts it.
  const { used: memUsed, cache: memCache } = memParts(metrics);
  const diskUsed = metrics.disk_total_bytes - metrics.disk_free_bytes;
  const pct = (used: number, total: number) => (total > 0 ? Math.round((used / total) * 100) : 0);
  return (
    <section className="ops-card ops-vitals" aria-label="Vitals">
      <div className="ops-vitals-grid">
        {metrics.cpu_busy_percent != null && (
          <div className="ops-vital">
            <span className="ops-vk">CPU</span>
            <span className="ops-vital-v">
              {Math.round(metrics.cpu_busy_percent)}%
              {metrics.cpu_threads ? <small> of {metrics.cpu_threads} threads</small> : null}
              <Temp c={metrics.temps_c?.CPU} />
            </span>
            <Meter used={metrics.cpu_busy_percent} total={100} tone="util" />
          </div>
        )}
        <div className="ops-vital">
          <span className="ops-vk">GPU</span>
          <span className="ops-vital-v">
            {metrics.gpu_busy_percent != null ? `${Math.round(metrics.gpu_busy_percent)}%` : "—"}
            <Temp c={metrics.temps_c?.GPU} />
          </span>
          {metrics.gpu_busy_percent != null && (
            <Meter used={metrics.gpu_busy_percent} total={100} tone="util" />
          )}
        </div>
        <div className="ops-vital">
          <span className="ops-vk">Disk</span>
          <span className="ops-vital-v">
            {pct(diskUsed, metrics.disk_total_bytes)}%{" "}
            <small>
              {fmtBytes(diskUsed)} / {fmtBytes(metrics.disk_total_bytes)}
            </small>
          </span>
          <Meter used={diskUsed} total={metrics.disk_total_bytes} />
        </div>
        <div className="ops-vital">
          <span className="ops-vk">Power</span>
          {/* APU/SoC package power (amdgpu), not wall power — a readout, no meter. */}
          <span className="ops-vital-v">
            {metrics.apu_power_w != null ? (
              <>
                {metrics.apu_power_w.toFixed(1)} <small>W APU</small>
              </>
            ) : (
              "—"
            )}
          </span>
        </div>
        <div className="ops-vital ops-vital-wide">
          <span className="ops-vk">Memory</span>
          <span className="ops-vital-v">
            {pct(memUsed, metrics.mem_total_bytes)}%{" "}
            <small>
              {fmtBytes(memUsed)} / {fmtBytes(metrics.mem_total_bytes)}
              {memCache > 0 ? ` · ${fmtBytes(memCache)} cache` : ""}
            </small>
          </span>
          <Meter used={memUsed} total={metrics.mem_total_bytes} />
        </div>
      </div>
      <div className="ops-vitals-foot">
        <span>
          load {metrics.load_1m.toFixed(2)} · {metrics.load_5m.toFixed(2)} ·{" "}
          {metrics.load_15m.toFixed(2)}
          {metrics.cpu_threads ? ` running or waiting, of ${metrics.cpu_threads} threads` : ""} · up{" "}
          {fmtUptime(metrics.uptime_seconds)}
          {keptAt !== null ? ` · ${keptLabel(keptAt)}` : ""}
        </span>
        {refresh}
      </div>
    </section>
  );
}

// Matches the box health check's warning line, where the firmware starts to throttle; a
// lower mark would call a long build's routine heat hot.
const HOT_C = 95;

function Temp({ c }: { c: number | undefined }) {
  if (c == null) return null;
  // Judged on the shown figure, so "95 °C" is never shown without "hot".
  const shown = Math.round(c);
  const hot = shown >= HOT_C;
  return (
    <small className={hot ? "ops-temp-hot" : undefined}>
      {" · "}
      {shown} °C{hot ? " hot" : ""}
    </small>
  );
}

// ===== Storage — the slower-moving numbers that left the vitals =====

function StorageRows({ metrics }: { metrics: OpsMetrics | null }) {
  if (metrics === null) return <p className="muted ops-vrow-empty">metrics unavailable.</p>;
  const diskUsed = metrics.disk_total_bytes - metrics.disk_free_bytes;
  const swapUsed = metrics.swap_total_bytes - metrics.swap_free_bytes;
  return (
    <>
      <div className="ops-vrow">
        <span className="ops-vk">Database</span>
        <div className="ops-vmid">
          {metrics.db ? (
            <>
              <span className="ops-vv">{fmtBytes(metrics.db.db_size_bytes)}</span>
              <span className="ops-vsub">
                {metrics.db.note_count} notes · {metrics.db.attachment_count} files
                {metrics.blobs ? ` · ${fmtBytes(metrics.blobs.total_bytes)} blobs` : ""}
              </span>
            </>
          ) : (
            <span className="ops-vsub">unavailable</span>
          )}
        </div>
      </div>
      <div className="ops-vrow">
        <span className="ops-vk">Disk</span>
        <div className="ops-vmid">
          <span className="ops-vv">
            {fmtBytes(diskUsed)} <small>/ {fmtBytes(metrics.disk_total_bytes)}</small>
          </span>
          <Meter used={diskUsed} total={metrics.disk_total_bytes} />
        </div>
      </div>
      {metrics.swap_total_bytes > 0 && (
        <div className="ops-vrow">
          <span className="ops-vk">Swap</span>
          <div className="ops-vmid">
            <span className="ops-vv">
              {fmtBytes(swapUsed)} <small>/ {fmtBytes(metrics.swap_total_bytes)}</small>
            </span>
          </div>
        </div>
      )}
      {metrics.fan_rpm && Object.keys(metrics.fan_rpm).length > 0 && (
        <div className="ops-vrow">
          <span className="ops-vk">Fans</span>
          <div className="ops-vmid">
            {/* RPM has no fixed ceiling, so this is a text readout (no meter). */}
            <span className="ops-vv">
              {Object.entries(metrics.fan_rpm)
                .map(([label, rpm]) => `${label} ${rpm}rpm`)
                .join(" · ")}
            </span>
          </div>
        </div>
      )}
    </>
  );
}

// ===== Service group + row, each row carrying its own pullable log tail =====

const LOG_TAIL = 200;
const LEVEL_WORD: Record<Level, string> = {
  ok: "all up",
  off: "all up",
  warn: "degraded",
  bad: "down",
};

/** What the growbot row says beyond its container: who is connected, and a way to the screen. */
interface GrowbotRowView {
  status: GrowbotStatus | null;
  onOpen?: (() => void) | undefined;
}

function ServiceGroup({
  group,
  chosenEngine,
  memByService,
  onRestart,
  onLifecycle,
  growbot,
}: {
  group: { label: string; items: ContainerStatus[] };
  chosenEngine: string | null;
  memByService: Map<string, number>;
  onRestart: (service: string) => void;
  onLifecycle: (service: string, action: "start" | "stop") => void;
  growbot?: GrowbotRowView;
}) {
  const level = groupLevel(group.items, chosenEngine);
  const off = group.items.filter((c) => svcLevel(c, chosenEngine) === "off").length;
  // A group of only switched-off extras is "off", not "all up": nothing in it is running.
  const allOff = off === group.items.length;
  return (
    <OpsCard
      title={group.label}
      bodyClassName="ops-srows"
      headerRight={
        <>
          <span className="ops-gcount">{group.items.length}</span>
          {off > 0 && !allOff && (
            <span className="ops-gstate ops-gstate-off">
              <span className="ops-gdot" />
              {off} off
            </span>
          )}
          <span className={`ops-gstate ops-gstate-${allOff ? "off" : level}`}>
            <span className="ops-gdot" />
            {allOff ? "off" : LEVEL_WORD[level]}
          </span>
        </>
      }
    >
      {group.items.map((c) => (
        <ServiceRow
          key={c.service}
          c={c}
          level={svcLevel(c, chosenEngine)}
          memBytes={memByService.get(c.service) ?? null}
          onRestart={onRestart}
          onLifecycle={onLifecycle}
          growbot={c.service === "growbot" ? growbot : undefined}
        />
      ))}
    </OpsCard>
  );
}

function ServiceRow({
  c,
  level,
  memBytes,
  onRestart,
  onLifecycle,
  growbot,
}: {
  c: ContainerStatus;
  level: Level;
  memBytes: number | null;
  onRestart: (service: string) => void;
  onLifecycle: (service: string, action: "start" | "stop") => void;
  growbot?: GrowbotRowView | undefined;
}) {
  const [open, setOpen] = useState(false);
  const what = SERVICE_WHAT[c.service];
  // A down growbot is said as its consequence, because what the owner needs to know is that
  // the robots are cut off, not that a container exited.
  const robots = growbot?.status?.robots ?? [];
  const connected = robots.filter((r) => r.connected && !r.revoked_at).length;
  const gbLine = !growbot
    ? null
    : level === "bad"
      ? "Down — no robot can connect until it is back."
      : growbot.status
        ? `${connected} of ${robots.length} robot${robots.length === 1 ? "" : "s"} connected now`
        : null;
  return (
    <div className="ops-srow">
      <button
        type="button"
        className={`ops-shead${open ? " open" : ""}`}
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        <span className={`ops-sdot ops-sdot-${level}`} />
        <span className="ops-sinfo">
          <span className="ops-sline">
            <span className="ops-snm">{c.service}</span>
            {level === "off" ? (
              <span className="badge off">off</span>
            ) : (
              <>
                <span className={badgeClass(c.state)}>{c.state}</span>
                {c.health && <span className={badgeClass(c.health)}>{c.health}</span>}
              </>
            )}
          </span>
          <span className="ops-smeta">
            {what ?? c.image}
            {level !== "off" &&
              c.started_at &&
              ` · since ${new Date(c.started_at).toLocaleString()}`}
          </span>
          {gbLine && (
            <span className={`ops-smeta ops-smeta-two${level === "bad" ? " bad" : ""}`}>
              {gbLine}
            </span>
          )}
        </span>
        {memBytes !== null && <span className="ops-smem">{fmtBytes(memBytes)}</span>}
        <span className="ops-scaret">›</span>
      </button>
      {open && growbot && (
        <div className="gb-ops">
          {robots.length > 0 && (
            <ul className="gb-rlist" aria-label="Robots">
              {robots.map((r) => {
                const st = robotState(r, level !== "bad");
                return (
                  <li key={r.code}>
                    <span className={`gb-dot ${st.level}`} aria-hidden="true" />
                    <span className="gb-nm">{r.name || r.code}</span>
                    <span className="gb-when">{st.text}</span>
                  </li>
                );
              })}
            </ul>
          )}
          {growbot.onOpen && (
            <button type="button" className="gb-btn primary" onClick={growbot.onOpen}>
              Open the GrowBot screen
            </button>
          )}
        </div>
      )}
      {open && (
        <ServiceBody c={c} memBytes={memBytes} onRestart={onRestart} onLifecycle={onLifecycle} />
      )}
    </div>
  );
}

function ServiceBody({
  c,
  memBytes,
  onRestart,
  onLifecycle,
}: {
  c: ContainerStatus;
  memBytes: number | null;
  onRestart: (service: string) => void;
  onLifecycle: (service: string, action: "start" | "stop") => void;
}) {
  const [lines, setLines] = useState<string[] | null>(null);
  const [follow, setFollow] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const logRef = useRef<HTMLPreElement>(null);
  // A `tail -f` SSE relay never terminates on its own, so a backgrounded app
  // would hold it (and its upstream) open indefinitely. Close it while hidden
  // and re-open on return — the followed log resumes from "now" (lines emitted
  // while hidden aren't replayed), which is fine for a live debug tail.
  const foreground = useForeground();

  // Opening the row pulls this service's tail; the stream attaches only while
  // Follow is on (the old shared LogViewer, now scoped to one service).
  useEffect(() => {
    let cancelled = false;
    api
      .opsLogs(c.service, LOG_TAIL)
      .then((text) => {
        if (!cancelled) setLines(text.split("\n"));
      })
      .catch((err) => {
        if (!cancelled) setError(errorMessage(err));
      });
    return () => {
      cancelled = true;
    };
  }, [c.service]);

  useEffect(() => {
    if (!follow || !foreground) return;
    const source = api.opsLogStream(c.service);
    source.onmessage = (event: MessageEvent<string>) => {
      setLines((prev) => [...(prev ?? []), event.data]);
    };
    source.onerror = () => setError("Log stream disconnected.");
    return () => source.close();
  }, [follow, c.service, foreground]);

  // Auto-scroll so a followed log behaves like `tail -f`.
  // biome-ignore lint/correctness/useExhaustiveDependencies: re-run on every new line; the effect reads the DOM, not `lines`.
  useEffect(() => {
    const el = logRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [lines]);

  async function copyLogs() {
    const text = (lines ?? []).join("\n");
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // Clipboard blocked (insecure context / denied) — leave the button as-is.
      setError("Couldn't copy — clipboard unavailable.");
    }
  }

  return (
    <div className="ops-sbody">
      <div className="ops-kv">
        <span>image</span>
        <span>{c.image}</span>
      </div>
      {c.started_at && (
        <div className="ops-kv">
          <span>uptime since</span>
          <span>{new Date(c.started_at).toLocaleString()}</span>
        </div>
      )}
      {memBytes !== null && (
        <div className="ops-kv">
          <span>memory</span>
          <span>{fmtBytes(memBytes)}</span>
        </div>
      )}
      {c.health_log && (
        // The probe's own words: a container's log says nothing about why it is unhealthy.
        <div className="ops-kv ops-health-log">
          <span>health check</span>
          <span>{c.health_log}</span>
        </div>
      )}

      <div className="ops-logbar">
        <span className="ops-logtitle">Logs · {c.service}</span>
        <label className="ops-follow">
          <input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} />
          Follow
        </label>
        <button
          type="button"
          className="ops-copy"
          onClick={() => void copyLogs()}
          disabled={lines === null}
        >
          {copied ? "Copied" : "Copy logs"}
        </button>
      </div>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <pre className="ops-log" ref={logRef} aria-label={`Logs for ${c.service}`}>
        {lines === null ? "loading…" : lines.join("\n")}
      </pre>

      <div className="ops-sactions">
        <button type="button" className="danger ops-srestart" onClick={() => onRestart(c.service)}>
          Restart {c.service}
        </button>
        {c.state === "running" || c.state === "restarting" ? (
          <button
            type="button"
            className="ops-slifecycle"
            onClick={() => onLifecycle(c.service, "stop")}
          >
            Stop
          </button>
        ) : (
          <button
            type="button"
            className="ops-slifecycle"
            onClick={() => onLifecycle(c.service, "start")}
          >
            Start
          </button>
        )}
      </div>
    </div>
  );
}

// ===== History card — time-series graphs over a selectable window =====

const HISTORY_RANGES: MetricRange[] = ["6h", "24h", "7d", "30d", "1y"];

// ===== The panels, as they last described themselves =====
//
// THE PANEL HAS REPORTED RICHLY FOR MONTHS AND NOBODY COULD READ IT. Everything below arrives
// in a telemetry body every fifteen minutes, and until this card the only reader was `grep`
// over the box's structured log — reachable through the debug API and a terminal, neither of
// which the owner has (CLAUDE.md #10). "Is her panel alive, did the update land, is it still
// drawing" were questions he had to hand to somebody with a shell, and "just your update only
// has 0.2.88" is what that cost on a panel that had updated forty minutes earlier.
//
// On Ops rather than beside the messages, because these are the questions asked ABOUT a panel
// rather than through it — next to the update that put the version there.

/** The Panels tile's line, and whether any panel needs a look. */
function panelsGlance(
  panels: PanelStatusOut[] | null,
  error: string | null,
): { word: string; unwell: number } {
  const unwell = (panels ?? []).filter((p) => panelHealth(p.age_s) !== "ok").length;
  const word = error
    ? "unavailable"
    : panels === null
      ? "checking…"
      : panels.length === 0
        ? "none flashed"
        : unwell === 0
          ? `${panels.length} reporting`
          : `${unwell} not reporting`;
  return { word, unwell };
}

// The fleet is fetched by the screen (refetched on every Refresh — the press right after an
// update is the owner asking whether the new version landed), so the tile can say "2 not
// reporting" without the page being open.
function PanelsBody({ panels, error }: { panels: PanelStatusOut[] | null; error: string | null }) {
  return (
    <section className="ops-card">
      {error && <p className="muted ops-vrow-empty">{error}</p>}
      {panels?.length === 0 && (
        <p className="muted ops-vrow-empty">
          No panels flashed against this box yet — the Flash tab on the jpanel screen adds one.
        </p>
      )}
      {/* READ-ONLY, deliberately. This card is where a fault is NOTICED — a version that did not
          move, a unit that has gone quiet — and jpanel is where a panel is named or retired. Two
          places to revoke would be two places to get it wrong, and jpanel is the door the owner
          already thinks of as "the panels in my house". Snapshot and Screenshot keep that: they
          read a panel and change nothing on it. */}
      {panels !== null && panels.length > 0 && (
        <p className="muted ops-panel-note ops-panel-intro">
          Rename or revoke a panel on the <strong>jpanel</strong> screen, Panels tab.
        </p>
      )}
      {panels?.map((p) => {
        const state = panelHealth(p.age_s);
        const concerns = panelConcerns(p.report);
        return (
          <div key={p.device_id} className={`ops-panel-row${state === "ok" ? "" : " bad"}`}>
            <div className="ops-panel-head">
              <span className="ops-panel-name">{p.name}</span>
              {/* Only a display is badged. A pet is the ordinary case and every panel in the
                  house is one, so badging both would put a word on every row that answers a
                  question nobody asked; the badge earns its place by marking the exception. */}
              {p.role === "display" && <span className="ops-panel-role">display</span>}
              <span className="ops-panel-version">{p.version || "—"}</span>
              <span className="ops-panel-seen">{agoLabel(p.age_s)}</span>
            </div>
            {state === "never" ? (
              /* A DIFFERENT FAULT FROM HAVING GONE QUIET, and a different first move: this
                 one was flashed and never came up, so the question is whether it was
                 provisioned against this box at all. */
              <p className="ops-panel-note">Flashed, but has never reported.</p>
            ) : (
              <p className="ops-panel-facts">{panelFacts(p.report).join(" · ") || "no detail"}</p>
            )}
            {concerns.map((c) => (
              <p className="ops-panel-concern" key={c}>
                {c}
              </p>
            ))}
            {p.look && (
              <PanelLook deviceId={p.device_id} name={p.name} online={p.look === "online"} />
            )}
          </div>
        );
      })}
    </section>
  );
}

/** The box health check: what this boot's kernel log and the GPU's sensors say is wrong.
 *  It sits above the settings because a GPU reset or an OOM kill is news, and a setting
 *  is not. A check that could not run says so rather than reading as clean. */
function HealthRows({ health }: { health: BoxHealth | null }) {
  if (health === null) {
    return <p className="ops-host-row muted">The box health check could not run.</p>;
  }
  return (
    <>
      {health.findings.map((f) => (
        <div
          key={f.id}
          className={`ops-host-row${f.severity === "note" ? "" : " bad"} ops-health-${f.severity}`}
        >
          <div className="ops-host-head">
            <span className="ops-host-key">{f.title}</span>
            <span className="ops-host-value">{f.severity}</span>
          </div>
          <p className="ops-host-impact">{f.advice}</p>
          {f.evidence.map((line, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: identical log lines repeat, and the list never reorders.
            <p key={i} className="ops-host-impact">
              <code>{line}</code>
            </p>
          ))}
        </div>
      ))}
      {!health.findings.some((f) => f.severity !== "note") && (
        <p className="ops-host-row muted">
          {health.log_read
            ? `No ${health.findings.length > 0 ? "current " : ""}problems in the kernel log${reachLabel(health.log_reaches_s)} or the GPU sensors.`
            : "No problems from the GPU sensors. The kernel log could not be read."}
        </p>
      )}
    </>
  );
}

function reachLabel(s: number | null): string {
  if (s === null || s < 3600) return "";
  return s < 86400
    ? ` (since ${Math.floor(s / 3600)} h after boot)`
    : ` (since ${Math.floor(s / 86400)} d after boot)`;
}

/** Host settings the app depends on and cannot always apply.
 *
 *  This card exists because the setting that mattered was invisible. Our own installer put
 *  `ttm.pages_limit` at 124 GiB on a 121 GiB box — which DISABLES it, since the GTT
 *  over-commit it refuses can never occur above total RAM — and the product said nothing.
 *  It surfaced weeks later, from reading a shell script, after a freeze that cost a power
 *  cycle. A boot parameter cannot be changed from a phone; being told it is wrong can.
 *
 *  Its Ops tile turns red and names the count when something does not hold: a health panel
 *  nobody opens is not a health panel. */
function HostBody({ data, error }: { data: HostSettings | null; error: string | null }) {
  return (
    <section className="ops-card">
      {error && <p className="muted ops-vrow-empty">{error}</p>}
      {data && <HealthRows health={data.health ?? null} />}
      {data?.settings.map((c) => (
        <div key={c.key} className={`ops-host-row${c.ok ? "" : " bad"}`}>
          <div className="ops-host-head">
            <span className="ops-host-key">{c.key}</span>
            <span className="ops-host-value">
              {c.current}
              {c.ok ? "" : ` — want ${c.expected}`}
            </span>
          </div>
          {!c.ok && (
            <>
              <p className="ops-host-impact">{c.impact}</p>
              {c.remedy && (
                <p className="muted ops-host-remedy">
                  {/* Named explicitly, because "needs the host" is the difference between
                      something the owner can fix now and something they must plan for. */}
                  {c.needs_host ? "Needs host access: " : ""}
                  {c.remedy}
                </p>
              )}
            </>
          )}
        </div>
      ))}
    </section>
  );
}

/** The range buttons drive the refetch; the note tells the operator how wide each bucket is,
 * which follows the tier the server read (5 s raw, minute or hourly rollup). */
function HistoryBody({ refreshKey }: { refreshKey: number }) {
  const [range, setRange] = useState<MetricRange>("6h");
  const [history, setHistory] = useState<MetricsHistory | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  // Refetch on a range change AND whenever the top Refresh bumps `refreshKey`, so
  // the graphs stay in step with the rest of the page rather than only updating on
  // mount or a range switch.
  // biome-ignore lint/correctness/useExhaustiveDependencies: refreshKey is a re-run trigger, not read in the effect
  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    api
      .opsMetricsHistory(range)
      .then((h) => {
        if (!cancelled) {
          setHistory(h);
          setError(null);
        }
      })
      .catch((err) => {
        if (!cancelled) setError(errorMessage(err));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [range, refreshKey]);

  const points = history?.points ?? [];
  return (
    <>
      <PickOne
        label="History range"
        className="ops-range"
        options={HISTORY_RANGES.map((r) => ({ key: r, label: r }))}
        value={range}
        onPick={setRange}
      />
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {points.length === 0 ? (
        <p className="muted ops-vrow-empty">
          {loading ? "Loading…" : "No samples recorded for this range yet."}
        </p>
      ) : (
        <>
          <TimeSeriesPlot series={serverMetricSeries(points)} />
          {history && (
            <p className="ops-chart-note">
              {`${points.length} buckets of ${bucketWidth(history.step_seconds)}`}
            </p>
          )}
        </>
      )}
    </>
  );
}

// Always open: the graphs are half of what the owner opens Ops to see.
function HistoryCard({ refreshKey }: { refreshKey: number }) {
  return (
    <section className="ops-card" aria-label="History">
      <div className="ops-card-static">History</div>
      <div className="ops-card-body ops-graph-body">
        <HistoryBody refreshKey={refreshKey} />
      </div>
    </section>
  );
}

// ===== Memory card — per-process RAM breakdown (stacked bar + sortable table) =====
// Driven by /ops/metrics `processes` (the supervisor's `docker top`), this is the
// only view that splits an engine container into its processes, so a model's own footprint
// is legible here.

type MemItem = { service: string; rss_bytes: number; command: string };

const MEM_GROUPS: { services: string[]; cls: string }[] = [
  {
    services: ["flash-next", "gufo", "local-llm", "embed", "comfyui", "tts-stt", "rapidocr"],
    cls: "ai",
  },
  { services: ["api", "worker", "supervisor", "db", "postgres", "web"], cls: "core" },
];
function memGroup(service: string): string {
  return MEM_GROUPS.find((g) => g.services.includes(service))?.cls ?? "infra";
}
// An engine's argv carries the model path; surface its folder as the row's detail.
function procLabel(p: MemItem): { name: string; detail: string } {
  const head = p.command.split(/\s+/)[0]?.split("/").pop() || p.service;
  const model = /\/([\w.-]+)\/[\w.-]+\.gguf/.exec(p.command);
  return { name: head, detail: model?.[1] ?? p.service };
}

function MemoryCard({
  metrics,
  onRefresh,
  busy,
}: {
  metrics: OpsMetrics | null;
  onRefresh: () => void;
  busy: boolean;
}) {
  const [sort, setSort] = useState<"rss" | "name">("rss");
  const [view, setView] = useState<"table" | "donut">("table");

  if (!metrics) {
    return (
      <section className="ops-card">
        <p className="muted ops-vrow-empty">metrics unavailable.</p>
      </section>
    );
  }

  // `used` includes the page cache (see memParts), so cache is a slice of used here.
  const { total, used, cache, free } = memParts(metrics);
  const pct = total > 0 ? Math.round((used / total) * 100) : 0;
  // Per-process when the supervisor offers it; else fall back to per-container.
  const items: MemItem[] =
    metrics.processes.length > 0
      ? metrics.processes.map((p) => ({
          service: p.service,
          rss_bytes: p.rss_bytes,
          command: p.command,
        }))
      : metrics.containers.map((c) => ({
          service: c.service,
          rss_bytes: c.mem_bytes,
          command: "",
        }));
  const accounted = items.reduce((s, p) => s + p.rss_bytes, 0);

  // Split `used` for the bar/donut: page cache + iGPU (GTT/VRAM, no per-process RSS) +
  // process RSS + the kernel remainder, which sum to `used`. Cache and iGPU are measured
  // pools and go first; RSS goes last and is scaled into what is left, because it counts
  // file-mapped pages that are also page cache, and summing both ran the bar past `used`.
  const gpu = Math.min(
    metrics.gpu_mem ? metrics.gpu_mem.gtt_used_bytes + metrics.gpu_mem.vram_used_bytes : 0,
    used - cache,
  );
  const apps = Math.min(accounted, used - cache - gpu);
  const appScale = accounted > 0 ? apps / accounted : 0;
  const kernel = Math.max(0, used - apps - gpu - cache);

  const byRss = [...items].sort((a, b) => b.rss_bytes - a.rss_bytes);
  const rows =
    sort === "rss"
      ? byRss
      : [...items].sort((a, b) => (a.service + a.command).localeCompare(b.service + b.command));
  const maxRss = byRss[0]?.rss_bytes ?? 1;

  // Donut composition over the whole total (free is the uncovered remainder), as
  // cumulative dash offsets: process groups, then iGPU, kernel, and cache slices.
  const groupTotals = new Map<string, number>();
  for (const p of items)
    groupTotals.set(
      memGroup(p.service),
      (groupTotals.get(memGroup(p.service)) ?? 0) + p.rss_bytes * appScale,
    );
  if (gpu > 0) groupTotals.set("gpu", gpu);
  if (kernel > 0) groupTotals.set("kernel", kernel);
  if (cache > 0) groupTotals.set("cache", cache);
  let offset = 0;
  const arcs = [...groupTotals.entries()].map(([cls, v]) => {
    const len = total > 0 ? (v / total) * 100 : 0;
    const arc = { cls, dash: `${len} ${100 - len}`, off: -offset };
    offset += len;
    return arc;
  });

  return (
    <section className="ops-card ops-mem">
      <div className="ops-mem-head">
        <span className="ops-mem-pct">{pct}%</span>
        <span className="ops-mem-cap">
          {fmtBytes(used)} used <small>/ {fmtBytes(total)}</small>
        </span>
      </div>
      <div className="ops-mem-stack">
        {byRss.map((p, i) => (
          <span
            key={`${p.service}-${i}`}
            className={`ops-mem-seg g-${memGroup(p.service)}`}
            style={{ width: `${((p.rss_bytes * appScale) / total) * 100}%` }}
            title={`${procLabel(p).name} · ${fmtBytes(p.rss_bytes)}`}
          />
        ))}
        {gpu > 0 && (
          <span
            className="ops-mem-seg g-gpu"
            style={{ width: `${(gpu / total) * 100}%` }}
            title={`iGPU ${fmtBytes(gpu)} — loaded model weights in GTT/VRAM (no per-process RSS)`}
          />
        )}
        <span
          className="ops-mem-seg g-kernel"
          style={{ width: `${(kernel / total) * 100}%` }}
          title={`kernel & other ${fmtBytes(kernel)}`}
        />
        <span
          className="ops-mem-seg g-cache"
          style={{ width: `${(cache / total) * 100}%` }}
          title={`page cache ${fmtBytes(cache)} — counted as used: on this box reclaiming it under GPU pressure is what freezes the host`}
        />
      </div>

      <div className="ops-mem-tools">
        <fieldset className="seg-row ops-seg" aria-label="Memory view">
          <button
            type="button"
            aria-pressed={view === "table"}
            className={`seg${view === "table" ? " seg-on" : ""}`}
            onClick={() => setView("table")}
          >
            Table
          </button>
          <button
            type="button"
            aria-pressed={view === "donut"}
            className={`seg${view === "donut" ? " seg-on" : ""}`}
            onClick={() => setView("donut")}
          >
            Donut
          </button>
        </fieldset>
        <button type="button" className="ops-mem-refresh" onClick={onRefresh} disabled={busy}>
          {busy ? "Refreshing…" : "↻ Refresh"}
        </button>
      </div>

      {view === "donut" ? (
        <div className="ops-mem-donutwrap">
          <svg
            className="ops-mem-donut"
            viewBox="0 0 42 42"
            role="img"
            aria-label="Memory by group"
          >
            <title>Memory by group</title>
            <circle className="ring-bg" cx="21" cy="21" r="15.915" />
            {arcs.map((a) => (
              <circle
                key={a.cls}
                className={`ring g-${a.cls}`}
                cx="21"
                cy="21"
                r="15.915"
                strokeDasharray={a.dash}
                strokeDashoffset={a.off}
              />
            ))}
            <text className="ops-mem-donut-cap" x="21" y="20.5" textAnchor="middle">
              {fmtBytes(used)}
            </text>
            <text className="ops-mem-donut-cap2" x="21" y="26" textAnchor="middle">
              of {fmtBytes(total)}
            </text>
          </svg>
        </div>
      ) : (
        <table className="ops-mem-table">
          <thead>
            <tr>
              <th>
                <button
                  type="button"
                  className="ops-mem-sort"
                  onClick={() => setSort("name")}
                  aria-pressed={sort === "name"}
                >
                  Process
                </button>
              </th>
              <th className="r">
                <button
                  type="button"
                  className="ops-mem-sort"
                  onClick={() => setSort("rss")}
                  aria-pressed={sort === "rss"}
                >
                  RSS {sort === "rss" ? "▾" : ""}
                </button>
              </th>
              <th className="r">Share</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((p, i) => {
              const { name, detail } = procLabel(p);
              return (
                <tr key={`${p.service}-${i}`}>
                  <td>
                    <span className="ops-mem-pname">
                      <span className={`ops-mem-sw g-${memGroup(p.service)}`} />
                      <span>
                        <span className="ops-mem-nm">{name}</span>
                        <span className="ops-mem-svc">
                          {p.service}
                          {detail && detail !== p.service ? ` · ${detail}` : ""}
                        </span>
                      </span>
                    </span>
                  </td>
                  <td className="r">
                    <span className="ops-mem-spark">
                      <i
                        className={`g-${memGroup(p.service)}`}
                        style={{ width: `${(p.rss_bytes / maxRss) * 100}%` }}
                      />
                    </span>
                    {fmtBytes(p.rss_bytes)}
                  </td>
                  <td className="r ops-mem-share">
                    {used > 0
                      ? ((p.rss_bytes / used) * 100).toFixed(p.rss_bytes / used < 0.01 ? 1 : 0)
                      : 0}
                    %
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}

      <p className="ops-mem-foot">
        <b>{fmtBytes(used)}</b> used (<b>{fmtBytes(accounted)}</b> {items.length}{" "}
        {metrics.processes.length > 0 ? "processes" : "containers"}
        {gpu > 0 && (
          <>
            {" · "}
            <b>{fmtBytes(gpu)}</b> iGPU
          </>
        )}
        {cache > 0 && (
          <>
            {" · "}
            <b>{fmtBytes(cache)}</b> page cache
          </>
        )}
        {" · "}
        <b>{fmtBytes(kernel)}</b> kernel){" · "}
        <b>{fmtBytes(free)}</b> free
      </p>
      <p className="ops-mem-note">
        <b>Page cache</b> counts as used, the same way the LLM settings meter and the model-load
        floor count it: on this box it is mostly a second copy of model weights, and reclaiming it
        while the iGPU holds its memory is what freezes the host. <b>iGPU</b> memory holding loaded
        model weights is real usage but has no per-process RSS, so it shows as its own slice, not in
        the rows above.
      </p>
    </section>
  );
}

// Ops opens on live vitals, the one Update, and the graphs; everything else sits behind a
// launcher-style tile that pushes its own page (docs/mocks/ops-launcher/ops-launcher.html).
type OpsPage = "services" | "memory" | "engine" | "panels" | "host" | "storage";

const PAGE_TITLE: Record<OpsPage, string> = {
  services: "Services",
  memory: "Memory",
  engine: "Engine",
  panels: "Panels",
  host: "Host",
  storage: "Storage",
};

interface OpsTile {
  id: string;
  title: string;
  icon: ReactNode;
  sub: string;
  /** A longer line for the tile's label, where the tile itself has room for one word. */
  detail?: string;
  /** A live state dot shown even when all is well — Minecraft's, the same dot its launcher
   *  tile carries, so "running" reads green in both places. */
  dot?: McLevel | undefined;
  tone: "" | "warn" | "bad";
  onOpen: () => void;
}

// The Minecraft tile's glance doesn't need the screen's 5 s beat; it only has to be current enough
// that "who's on" isn't stale when the owner looks.
const MC_POLL_MS = 15_000;

/** The vitals (and the Memory page, which reads the same snapshot) re-read the box on their
 *  own at the history sampler's beat: any faster and the CPU figure, a delta since the last
 *  read of a counter the sampler shares, just measures a shorter window. */
export const VITALS_POLL_MS = 5_000;

interface McSnapshot {
  status: MinecraftStatus | null;
  version: MinecraftVersion | null;
  error: string | null;
}

export function OpsScreen({
  onOpenMinecraft,
  onOpenGrowbot,
}: { onOpenMinecraft?: () => void; onOpenGrowbot?: () => void } = {}) {
  const [containers, setContainers] = useState<ContainerStatus[] | null>(null);
  // Opens on the numbers the last visit read, so the cards are full at once and the fresh read
  // replaces them; the vitals foot says how old they are until it does.
  const [metrics, setMetrics, metricsKeptAt] = useLastValue<OpsMetrics>("ops.metrics", keptMetrics);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // Bumped on every top-level refresh so self-fetching sub-cards (the History
  // graphs, which own their range + fetch) refetch too — the top Refresh button
  // means "refresh everything", not just the status + metrics fetched here.
  const [refreshKey, setRefreshKey] = useState(0);
  // The Runs surface (Direction C) is an Ops sub-screen: it slides over Ops and
  // its back chevron returns here, matching the mock.
  const [showRuns, setShowRuns] = useState(false);
  // The tile whose page is pushed over the grid, if any.
  const [page, setPage] = useState<OpsPage | null>(null);
  const foreground = useForeground();
  const engine = useEngineSnapshot();

  // Panels and host settings are read here rather than in their pages so their tiles can say
  // what needs a look without being opened.
  const [panels, setPanels] = useState<PanelStatusOut[] | null>(null);
  const [panelsError, setPanelsError] = useState<string | null>(null);
  const [host, setHost] = useState<HostSettings | null>(null);
  // The growbot row's robots. Null on a box without GrowBot, where the row is absent anyway.
  const [growbot, setGrowbot] = useState<GrowbotStatus | null>(null);
  const [hostError, setHostError] = useState<string | null>(null);

  // Minecraft has its own screen, but its container is also stoppable from here — the
  // service row and Restart all — so Ops keeps a snapshot to warn before bouncing players.
  const [mc, setMc] = useState<McSnapshot>({ status: null, version: null, error: null });
  const mcRef = useRef(mc);
  mcRef.current = mc;
  const [mcConfirm, setMcConfirm] = useState<{
    spec: ConfirmSpec;
    run: () => Promise<void>;
  } | null>(null);

  /** A fresh Minecraft read for a confirm decision, falling back to the last one. */
  const loadMc = useCallback(async (): Promise<McSnapshot | null> => {
    try {
      const [status, version] = await Promise.all([
        api.minecraftStatus(),
        api.minecraftVersion(false).catch(() => mcRef.current.version),
      ]);
      const next = { status, version, error: null };
      setMc(next);
      return next;
    } catch (err) {
      setMc((m) => ({ ...m, error: errorMessage(err) }));
      return mcRef.current.status ? mcRef.current : null;
    }
  }, []);

  // biome-ignore lint/correctness/useExhaustiveDependencies: refreshKey is the "refresh everything" signal.
  useEffect(() => {
    if (!foreground) return;
    void loadMc();
    const id = setInterval(() => void loadMc(), MC_POLL_MS);
    return () => clearInterval(id);
  }, [foreground, loadMc, refreshKey]);

  // Every metrics read takes a number and only the newest may land, so a slow background read
  // can't paint over the fresher one Refresh (or a later tick) already showed.
  const metricsSeq = useRef(0);
  const metricsArmed = useRef(false);

  const refresh = useCallback(async () => {
    setBusy(true);
    setError(null);
    setRefreshKey((k) => k + 1);
    try {
      // Both at once: the numbers no longer wait behind the service list.
      const n = ++metricsSeq.current;
      await Promise.all([
        api.opsStatus().then((r) => setContainers(r.containers)),
        api.opsMetrics().then((m) => {
          if (n === metricsSeq.current) setMetrics(m);
        }),
      ]);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }, [setMetrics]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // A quiet re-read of the metrics alone: no busy button, no refresh of everything else, and an
  // error stays silent because the next tick (or Refresh) tries again. Only while the numbers
  // are on screen — the grid or the Memory page, with the app in the foreground. The next read
  // is scheduled when one lands, so a slow box never has reads stacked up behind each other;
  // coming back to the numbers reads at once (the mount's read is Refresh's).
  const metricsVisible = !showRuns && (page === null || page === "memory");
  useEffect(() => {
    if (!foreground || !metricsVisible) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const read = async () => {
      const n = ++metricsSeq.current;
      try {
        const m = await api.opsMetrics();
        if (!stopped && n === metricsSeq.current) setMetrics(m);
      } catch {
        // Quiet by design; see above.
      }
      if (!stopped) timer = setTimeout(() => void read(), VITALS_POLL_MS);
    };
    if (metricsArmed.current) void read();
    else timer = setTimeout(() => void read(), VITALS_POLL_MS);
    metricsArmed.current = true;
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [foreground, metricsVisible, setMetrics]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: refreshKey is the "refresh everything" signal.
  useEffect(() => {
    let cancelled = false;
    api
      .panelStatus()
      .then((r) => {
        if (!cancelled) {
          setPanels(r.panels);
          setPanelsError(null);
        }
      })
      .catch((err) => {
        if (!cancelled) setPanelsError(errorMessage(err));
      });
    api
      .opsHostSettings()
      .then((r) => {
        if (!cancelled) {
          setHost(r);
          setHostError(null);
        }
      })
      .catch((err) => {
        if (!cancelled) setHostError(errorMessage(err));
      });
    api
      .growbotStatus()
      .then((r) => {
        if (!cancelled) setGrowbot(r);
      })
      .catch(() => {
        if (!cancelled) setGrowbot(null);
      });
    return () => {
      cancelled = true;
    };
  }, [refreshKey]);

  // The engine banner's "Details" (and a recovery the banner arms) lands on the Engine page.
  useEffect(() => {
    if (!engine.focus && engine.armed === null) return;
    setPage("engine");
    clearEngineFocus();
  }, [engine.focus, engine.armed]);

  /** Act on the Minecraft container through its own API, so the world is saved first. */
  const runMc = useCallback(
    async (act: () => Promise<unknown>) => {
      setError(null);
      try {
        await act();
      } catch (err) {
        setError(errorMessage(err));
      }
      await refresh();
      void loadMc();
    },
    [refresh, loadMc],
  );

  const restart = useCallback(
    async (service: string) => {
      // Neither path may bounce players silently: the confirm is the Minecraft screen's own.
      if (service === "all" || service === MC_SERVICE) {
        const snap = await loadMc();
        if (snap) {
          const ctx = confirmContext(snap.status, snap.version);
          if (service === MC_SERVICE) {
            const spec = confirmFor("restart", ctx);
            const run = () => runMc(() => api.minecraftRestart());
            if (spec) setMcConfirm({ spec, run });
            else await run();
            return;
          }
          const spec = confirmFor("all", ctx);
          if (spec) {
            setMcConfirm({ spec, run: () => runMc(() => api.opsRestart("all")) });
            return;
          }
        }
      }
      const target = service === "all" ? "ALL services" : service;
      if (!window.confirm(`Restart ${target}?`)) return;
      setError(null);
      try {
        await api.opsRestart(service);
        await refresh();
      } catch (err) {
        setError(errorMessage(err));
      }
    },
    [refresh, loadMc, runMc],
  );

  // Power a single container off/on. Stop is disruptive, so it confirms; Start is safe.
  const lifecycle = useCallback(
    async (service: string, action: "start" | "stop") => {
      if (action === "stop" && service === MC_SERVICE) {
        const snap = await loadMc();
        if (snap) {
          const spec = confirmFor("stop", confirmContext(snap.status, snap.version));
          const run = () => runMc(() => api.minecraftStop());
          if (spec) setMcConfirm({ spec, run });
          else await run();
          return;
        }
      }
      if (action === "stop" && !window.confirm(`Stop ${service}?`)) return;
      setError(null);
      try {
        await (action === "stop" ? api.opsStop(service) : api.opsStart(service));
        await refresh();
      } catch (err) {
        setError(errorMessage(err));
      }
    },
    [refresh, loadMc, runMc],
  );

  const groups = groupContainers(containers ?? []);
  const memByService = new Map((metrics?.containers ?? []).map((x) => [x.service, x.mem_bytes]));
  const es = engine.state;
  const chosenEngine = es ? (es.services[es.desired]?.service ?? null) : null;

  // The banner names only real trouble: an "off" service never raises it.
  const troubled = (containers ?? []).filter((c) => {
    const l = svcLevel(c, chosenEngine);
    return l === "bad" || l === "warn";
  });
  const troubleLevel = troubled.reduce<Level>((w, c) => worse(w, svcLevel(c, chosenEngine)), "ok");
  const offCount = (containers ?? []).filter((c) => svcLevel(c, chosenEngine) === "off").length;

  const mem = metrics ? memParts(metrics) : null;
  const memPct = mem && mem.total > 0 ? Math.round((mem.used / mem.total) * 100) : null;
  const engineTile = engineGlance(es, engine.error, engine.dismissed);
  const panelTile = panelsGlance(panels, panelsError);
  const hostBad = host
    ? host.settings.filter((c) => !c.ok).length +
      (host.health?.findings.filter((f) => f.severity !== "note").length ?? 0)
    : 0;
  const showMc =
    onOpenMinecraft !== undefined &&
    mc.status?.container !== null &&
    (mc.status !== null || mc.error);
  // The launcher tile's word (it flags a waiting update), with the glance's line — who's on, or
  // the lockout — carried in the tile's label.
  const mcGlance = glanceOf(mc.status, mc.version, mc.error);
  const mcTile = tileOf(mc.status, mc.version);
  const mcTone: OpsTile["tone"] =
    mcGlance.tone || (mcGlance.level === "bad" || mcGlance.level === "warn" ? mcGlance.level : "");

  const tiles: OpsTile[] = [
    {
      id: "services",
      title: "Services",
      icon: <LayersIcon size={24} />,
      sub:
        containers === null
          ? "checking…"
          : troubled.length > 0
            ? `${troubled.length} ${troubleLevel === "bad" ? "down" : "degraded"}`
            : `${containers.length - offCount} up${offCount > 0 ? ` · ${offCount} off` : ""}`,
      tone: troubled.length > 0 ? (troubleLevel === "bad" ? "bad" : "warn") : "",
      onOpen: () => setPage("services"),
    },
    {
      id: "memory",
      title: "Memory",
      icon: <MemoryIcon size={24} />,
      sub: memPct === null ? "unavailable" : `${memPct}% used`,
      tone: memPct !== null && memPct >= 95 ? "bad" : memPct !== null && memPct >= 85 ? "warn" : "",
      onOpen: () => setPage("memory"),
    },
    {
      id: "engine",
      title: "Engine",
      icon: <BotIcon size={24} />,
      sub: engineTile.word,
      tone: engineTile.tone,
      onOpen: () => setPage("engine"),
    },
    ...(showMc && onOpenMinecraft
      ? [
          {
            id: "minecraft",
            title: "Minecraft",
            icon: <CubeIcon size={24} />,
            sub: mcTile?.word ?? mcGlance.word,
            detail: mcGlance.meta,
            tone: mcTone,
            dot: mcTile?.level,
            onOpen: onOpenMinecraft,
          },
        ]
      : []),
    {
      id: "panels",
      title: "Panels",
      icon: <MonitorIcon size={24} />,
      sub: panelTile.word,
      tone: panelTile.unwell > 0 ? "warn" : "",
      onOpen: () => setPage("panels"),
    },
    {
      id: "host",
      title: "Host",
      icon: <ShieldIcon size={24} />,
      sub: hostError
        ? "unavailable"
        : host === null
          ? "checking…"
          : hostBad === 0
            ? "all good"
            : `${hostBad} ${hostBad === 1 ? "issue" : "issues"}`,
      tone: hostBad > 0 ? "bad" : "",
      onOpen: () => setPage("host"),
    },
    {
      id: "runs",
      title: "Runs",
      icon: <ClockIcon size={24} />,
      sub: "workflows",
      tone: "",
      onOpen: () => setShowRuns(true),
    },
    {
      id: "storage",
      title: "Storage",
      icon: <DatabaseIcon size={24} />,
      sub: metrics?.db ? `DB ${fmtBytes(metrics.db.db_size_bytes)}` : "database",
      tone: "",
      onOpen: () => setPage("storage"),
    },
  ];

  return (
    <section className="ops">
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}

      <VitalsCard
        metrics={metrics}
        keptAt={metricsKeptAt}
        onRefresh={() => void refresh()}
        busy={busy}
      />

      {troubled.length > 0 && (
        <button
          type="button"
          className={`ops-attn ops-attn-${troubleLevel}`}
          onClick={() => setPage("services")}
        >
          <span className={`ops-sdot ops-sdot-${troubleLevel}`} />
          <span className="ops-attn-text">
            <b>
              {troubled.map((c) => c.service).join(", ")}{" "}
              {troubleLevel === "bad" ? "down" : "degraded"}
            </b>
          </span>
          <span className="ops-scaret">›</span>
        </button>
      )}

      <section className="ops-card ops-update-card" aria-label="Updates">
        <UpdateControl />
      </section>

      <HistoryCard refreshKey={refreshKey} />

      <div className="tile-grid ops-tiles">
        {tiles.map((t) => (
          <div key={t.id} className="tile-slot">
            <button
              type="button"
              className="tile"
              onClick={t.onOpen}
              aria-label={`${t.title}: ${t.sub}${t.detail ? ` — ${t.detail}` : ""}`}
            >
              {t.dot ? (
                <span className={`mc-tile-dot ${t.dot}`} aria-hidden="true" />
              ) : (
                t.tone && <span className={`ops-tile-dot ${t.tone}`} aria-hidden="true" />
              )}
              <span className="tile-icon">{t.icon}</span>
              <span className="tile-title">{t.title}</span>
              <span className={`tile-sub${t.tone ? ` ${t.tone}` : ""}`}>{t.sub}</span>
            </button>
          </div>
        ))}
      </div>

      {page !== null && (
        <PageLayer title={PAGE_TITLE[page]} onBack={() => setPage(null)}>
          {page === "services" &&
            (containers === null && !error ? (
              <p className="muted">Loading status…</p>
            ) : (
              <>
                {groups.map((g) => (
                  <ServiceGroup
                    key={g.label}
                    group={g}
                    chosenEngine={chosenEngine}
                    memByService={memByService}
                    onRestart={restart}
                    onLifecycle={lifecycle}
                    growbot={{ status: growbot, onOpen: onOpenGrowbot }}
                  />
                ))}
                <section className="ops-card ops-restart-all">
                  <span className="ops-restart-all-text">
                    <b>Restart all</b>
                    <span className="muted">
                      Restarts every running service. The app drops briefly.
                    </span>
                  </span>
                  <button
                    type="button"
                    className="danger"
                    onClick={() => void restart("all")}
                    disabled={containers === null}
                  >
                    Restart all
                  </button>
                </section>
              </>
            ))}
          {page === "memory" && <MemoryCard metrics={metrics} onRefresh={refresh} busy={busy} />}
          {page === "engine" && <LocalEngineSection />}
          {page === "panels" && <PanelsBody panels={panels} error={panelsError} />}
          {page === "host" && <HostBody data={host} error={hostError} />}
          {page === "storage" && (
            <section className="ops-card">
              <StorageRows metrics={metrics} />
            </section>
          )}
        </PageLayer>
      )}

      {showRuns && <RunsScreen onClose={() => setShowRuns(false)} />}

      {mcConfirm && (
        <Dialog
          title={mcConfirm.spec.title}
          confirmLabel={mcConfirm.spec.confirmLabel}
          tone={mcConfirm.spec.tone}
          onCancel={() => setMcConfirm(null)}
          onConfirm={() => {
            const { run } = mcConfirm;
            setMcConfirm(null);
            void run();
          }}
        >
          {mcConfirm.spec.body}
        </Dialog>
      )}
    </section>
  );
}
