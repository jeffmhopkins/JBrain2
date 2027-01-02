// Single fetch wrapper for the backend API. Auth is a httpOnly session
// cookie, so every request sends credentials and a 401 anywhere means the
// session is gone — the app-level handler flips back to the login screen.
// Types are hand-written until Phase 1 introduces OpenAPI-generated clients
// (docs/reference/DEVELOPMENT.md, "Code standards / TypeScript").
//
// `npm run dev:mock` (VITE_MOCK=1) swaps the transport for in-memory
// fixtures so UI work never needs a backend (docs/reference/DESIGN.md, "UI
// development process"). The flag is a build-time constant and the mock
// module loads via dynamic import, so fixtures never ship in real builds.

import { LIVE_TURN_IDLE_MS, parseChatStream } from "../agent/chat";
import { StreamedClip } from "../agent/streamedClip";
import { cachedTranscript, forgetTranscript, takeTranscript } from "../agent/transcriptCache";
import type {
  AgentSession,
  ChatAttachment,
  ChatEvent,
  ChatRelay,
  ChatRelayAnswer,
  ChatRelayQuestion,
  ChatRequest,
  Decision,
  EnactResult,
  HealthStatsAnswer,
  LinkedItem,
  LiveMeter,
  LiveRun,
  PastChatAnswer,
  PastChatAsk,
  ProposalDetail,
  RetentionAction,
  RunAnnouncement,
  SessionCreate,
  SessionPolicy,
  StripStill,
  TranscriptTurn,
  TurnMarker,
  ViewPayload,
} from "../agent/types";
import type { AprsCommandState, AprsLogState, AprsToggleResult } from "../aprsLog";
import type { AprsRoster, AprsStationDetail } from "../aprsStations";
import type {
  CoderCreate,
  CoderPreviewOn,
  CoderPreviewState,
  CoderSession,
  CoderSessionDetail,
  CoderSettings,
  NetworkMode,
} from "../coder/types";
import type { ExternalMint, ExternalSession } from "../externalLlm";
import type {
  BurnedDay,
  Favourite,
  FoodDay,
  FoodLog,
  FoodRefSource,
  FoodTrends,
  HeartDay,
  HeartLine,
  ItemPatch,
  LogKind,
  Meal,
  MealLiveEvent,
  NewItem,
  NewMeal,
  NewWeight,
  SleepSession,
  WeightEntry,
  WeightPatch,
} from "../food/types";
import type {
  IntakeConfig,
  IntakeConfigPatch,
  IntakeConfirmOut,
  IntakeLink,
  IntakeMintRequest,
  IntakeMintResult,
  IntakeSessionRow,
  IntakeSubmission,
  IntakeSubmissionDetail,
} from "../intake/types";
import { jlaunchLiveUrl } from "../jlaunch/live";
import type {
  JlaunchJob,
  JlaunchLiveFile,
  JlaunchProgress,
  JlaunchRefresh,
  JlaunchShare,
  JlaunchShareToken,
  JlaunchSpec,
  PublicJlaunchRun,
} from "../jlaunch/types";
import { clearMediaCache, forgetCached } from "../mediaCacheClient";
import { track } from "./inflight";
import { mockCardCropUrl } from "./mockCards";
import { mockFoodPhotoUrl } from "./mockMedia";

import type { JControlAccess, JControlPc, JControlState, Offering } from "../jcontrol";
import type { PanelReport } from "../panelStatus";
import { publicOrigin } from "../publicOrigin";
import type { SdrBands, SpectrumRange } from "../sdrBands";
import type { SdrRadios } from "../sdrRadios";
import type { SdrListening, SdrRecordingState, SdrState } from "../sdrSession";
import { rememberVoiceNames } from "../voices";

/** The surface a chat background is shown on: each skips the pictures it had lately. */
export type BackdropView = "research" | "fullbrain" | "entry" | "notes";

/** Where an artifact stands in the work: a finished piece, an approved part a final was
 * built from, or (unmarked) a draft. */
export type ArtifactRole = "" | "final" | "source";

/** A name, note and Final / Source mark on one of a chat's artifacts (`agent/artifacts.ts`
 * keys). A source's `source_for` is the key of the final it fed. */
export interface ArtifactLabel {
  key: string;
  name: string;
  note: string;
  role: ArtifactRole;
  source_for: string;
  /** The owner's Keep tag: saved to the Kept shelf when the chat is deleted. An older server
   * omits it. */
  kept?: boolean;
}

/** What deleting a chat would do (`GET /api/sessions/{id}/delete-preview`). */
export interface DeletePreview {
  kept: number;
  images: number;
  tracks: number;
  videos: number;
}

/** A kept artifact whose chat was deleted (the Kept shelf, CHAT_PANEL_TABS_PLAN W3): the card
 * the chat showed it with, its label, the chat's title, and whether a file is kept with it. */
export interface KeptArtifact {
  id: string;
  key: string;
  kind: "image" | "audio" | "video" | "report" | "document" | "plan" | "file";
  title: string;
  name: string;
  note: string;
  role: ArtifactRole;
  chat_title: string;
  view: ViewPayload | null;
  has_file: boolean;
  filename: string;
  media_type: string;
  size_bytes: number;
  kept_at: string;
}

/** One of a chat's reminders whose turn has not run (agent/remindertools.py), for the strip
 * pinned under the chat's title. `notified`: the phone has pinged and jerv's turn waits for the
 * chat to be free. */
export interface ChatReminder {
  id: string;
  message: string;
  fire_at: string;
  created_at: string | null;
  notified: boolean;
  /** A repeating one: minutes apart, and this is `repeat_index` + 1 of `repeat_count`. */
  every_minutes?: number | null;
  repeat_index?: number | null;
  repeat_count?: number | null;
  /** `task` for a future task (listed with `kind=task`), with its title, jerv's note, and
   * whether it still waits for the owner's OK. */
  kind?: "reminder" | "task";
  title?: string | null;
  note?: string | null;
  awaiting_approval?: boolean;
}

/** Where one future task stands now (FUTURE_TASKS_PLAN §8): what its card in the chat shows.
 * A repeat is one booking: `id` is its series', `fire_at` its open run's. */
/** Where a widget stands, for its approval card (api/widgets.py WidgetOut). */
export interface WidgetState {
  id: string;
  name: string;
  /** The name the owner reads: its title, else its slug prettified. */
  title?: string;
  approved: boolean;
  waiting: boolean;
  /** The addresses the open ask would fetch, or with none open, the widget's own. */
  sources: { name: string; url: string }[];
  /** The controls the open ask would give it (or its own), word for word. */
  controls?: WidgetControl[];
  /** What an answer is bound to: the exact list the card showed. */
  digest: string;
}

/** One declared control of a widget (WIDGETS_PLAN.md §5b), as the server canonicalised it. */
export type WidgetControl =
  | {
      type: "number";
      name: string;
      label: string;
      min: number;
      max: number;
      step: number;
      unit: string;
      default: number;
    }
  | { type: "choice"; name: string; label: string; options: string[]; default: string }
  | { type: "toggle"; name: string; label: string; default: boolean }
  | { type: "text"; name: string; label: string; default: string }
  | { type: "button"; label: string; action: string }
  | { type: "ask"; label: string; message: string };

export type WidgetValue = number | string | boolean;

/** A widget card's newest state (`/api/agent/widgets/{id}`): its picture, the times the chip
 * shows, the last run's error, its controls with the owner's values, and the ask button's
 * message filled with them. */
export interface WidgetCardState {
  id: string;
  session_id: string;
  name: string;
  /** The name the owner reads: its title, else its slug prettified. */
  title?: string;
  approved: boolean;
  running: boolean;
  image_id: string | null;
  as_of: string | null;
  fetched_at: string | null;
  ran_at: string | null;
  ok_at: string | null;
  error: string | null;
  controls: WidgetControl[];
  values: Record<string, WidgetValue>;
  ask: string | null;
  /** The widget's open watch, for the card's "Watching every 2 min until 6:15 PM" line. */
  watch?: WidgetWatchLine | null;
  /** Its standing schedule (api/widgets.py ScheduleLine), or null for none. */
  schedule?: WidgetScheduleLine | null;
  /** Its research helper (api/widgets.py HelperLine), or null for none. */
  helper?: WidgetHelperLine | null;
  /** When Dave's code-only save replaced the code, while the card's Undo still applies. */
  undo_at?: string | null;
  /** The chat image of the newest canvas figure Dave showed for it, its "big view". */
  big_view_id?: string | null;
}

/** One widget with a schedule or a helper, under its chat, for the Tasks page's Widgets view. */
export interface StandingWidget {
  id: string;
  session_id: string;
  chat_title: string;
  agent: string;
  name: string;
  title: string;
  image_id: string | null;
  approved: boolean;
  schedule: WidgetScheduleLine | null;
  helper: WidgetHelperLine | null;
}

/** The Tasks page's Widgets view: the list, the box's helper count and cap, and whether
 * Pause all helpers is on. */
export interface WidgetTasks {
  widgets: StandingWidget[];
  helpers: number;
  max_helpers: number;
  paused: boolean;
}

/** A widget's standing schedule, in the box's words and the parts the editor fills. */
export interface WidgetScheduleLine {
  words: string;
  freq: "daily" | "weekdays" | "weekly" | "hours";
  /** For hours, its one time is the first run's. */
  times: string[];
  /** 0 (Sunday) to 6, for weekly. */
  days: number[];
  /** For hours: how many hours apart. */
  every?: number;
  /** The last local day it runs, YYYY-MM-DD, or null for good. */
  until?: string | null;
  /** Its until has passed, so it runs no more. */
  ended?: boolean;
  tz: string;
  next_run_at: string | null;
  failures: number;
}

/** A widget's research helper as its chip and Helper tab show it. */
export interface WidgetHelperLine {
  brief: string;
  name: string;
  /** When the result the code reads was found, or null before its first good run. */
  produced_at: string | null;
  tried_at: string | null;
  stale: boolean;
  /** The sites its rows cite, as plain text: never links. */
  hosts: string[];
  /** Why the last run didn't finish, in the box's words. */
  error: string | null;
  /** The helper's own chat, where each run's steps and thinking are kept. */
  session_id: string | null;
  running: boolean;
  shape: string;
  /** `fixed`: the box searches only `queries`, word for word; `agent`: a sub-agent searches. */
  mode: "agent" | "fixed";
  queries: string[];
  rows: number;
  max_age_h: number;
  items: number;
}

/** One of a helper's past runs (`GET /api/agent/widgets/{id}/research/runs`). */
export interface WidgetHelperRun {
  run_id: string;
  started_at: string;
  ended_at: string | null;
  status: string;
  stop_reason: string | null;
  steps: number;
}

/** A widget in the box-wide library as its row shows it (api/widget_library.py ItemOut). */
export interface LibraryItem {
  id: string;
  name: string;
  title: string;
  description: string;
  /** One short word it is grouped under (Space, Weather), or "". */
  topic: string;
  /** The firewall domain of the chat it was saved from; only chats that see it may hold it. */
  domain: string;
  hosts: string[];
  sources: number;
  files: { name: string; filename: string; size: number }[];
  inputs: number;
  buttons: number;
  alert: boolean;
  has_preview: boolean;
  /** When the picture was drawn (at its save, or by a Refresh since); null for one saved before
   * that was kept, whose picture is as old as its save. */
  preview_at: string | null;
  used_in: number;
  created_at: string;
  updated_at: string;
  /** Whether it carries a helper's research, kept current by the widget it was saved from. */
  has_research?: boolean;
  research?: ResearchLabel | null;
}

/** A helper's research as the box labels it off its chat: the hosts it cited, when, and whether
 * the widget whose helper fed it is gone. */
export interface ResearchLabel {
  hosts: string[];
  at: string;
  stopped: boolean;
}

/** A library widget's page: its row, the chats that use it and the chat it came from. */
export interface LibraryDetail extends LibraryItem {
  chats: { id: string; title: string }[];
  saved_from: { id: string; title: string } | null;
  input_labels: string[];
}

/** The save card's Save: saved, or the name the library holds already (`taken`). */
export interface LibrarySaveResult {
  item: LibraryItem | null;
  taken?: { id: string; title: string } | null;
}

/** A library widget's own copy of its newest picture. `version` (its `preview_at`) changes the
 * address when a Refresh draws a new one, so the browser never shows the old one it holds. */
export function libraryPreviewUrl(id: string, version?: string | null): string {
  const base = `/api/agent/widget-library/${encodeURIComponent(id)}/preview`;
  return version ? `${base}?v=${encodeURIComponent(version)}` : base;
}

/** A library widget's share link (api/widget_library.py): the chat share's shape. */
export type WidgetShareLink = ChatShareLink;
export type MintedWidgetShare = MintedChatShare;

/** What a widget-share visitor sees (GET /api/widget-share/{token}). */
export interface SharedWidget {
  title: string;
  description: string;
  has_picture: boolean;
  drawn_at: string | null;
  width: number;
  research?: ResearchLabel | null;
}

/** A shared widget's picture; `version` (its `drawn_at`) changes the address on a redraw. */
export function sharedWidgetPictureUrl(token: string, version?: string | null): string {
  const base = `/api/widget-share/${encodeURIComponent(token)}/picture`;
  return version ? `${base}?v=${encodeURIComponent(version)}` : base;
}

/** A widget's watch as its card shows it (api/widgets.py WatchLine). */
export interface WidgetWatchLine {
  id: string;
  state: WatchStanding;
  every_seconds: number;
  expires_at: string;
  pushes_today: number;
  wakes_today: number;
}

export type WatchStanding = "asking" | "watching" | "paused" | "ended";

/** A watch as its receipt card shows it (api/widgets.py WatchOut, WIDGETS_PLAN.md §6). */
export interface WatchState {
  id: string;
  session_id: string;
  widget_id: string;
  name: string;
  state: WatchStanding;
  every_seconds: number;
  expires_at: string;
  push_when: string;
  wake_when: string;
  /** Runs in a row an alert must hold before it fires. */
  hold: number;
  /** What an answer to an ask is bound to: the cadence, end and rules the card showed. */
  digest: string;
  /** The widget's code was last set by a turn other than the owner's clean one. */
  code_changed: boolean;
  pushes_today: number;
  wakes_today: number;
  /** Three runs in a row failed; it keeps trying at the slower pace. */
  failing: boolean;
  last_error: string | null;
  last_run_at: string | null;
  /** When it started counting toward its end, for the Tasks tab's bar. */
  started_at?: string | null;
  /** Its next run, while it runs (not while paused or asking). */
  next_run_at?: string | null;
  /** The widget's title as the owner reads it. */
  title?: string;
  /** Its newest push and the words it carried, for "Pushed 9:12 AM: …". */
  last_push_at?: string | null;
  last_push_line?: string | null;
  /** When it was paused, and the widget's last good run (a failing watch's "last good"). */
  paused_at?: string | null;
  last_ok_at?: string | null;
  /** Whether its newest push was on the owner's day: the one rule amber is colored by. */
  pushed_today?: boolean;
}

/** One open watch on the Tasks page's *Watching* view (api/widgets.py BoxWatchOut). */
export interface BoxWatch {
  id: string;
  session_id: string;
  chat_title: string;
  agent: string;
  name: string;
  state: WatchStanding;
  every_seconds: number;
  expires_at: string;
  failing: boolean;
  widget_id?: string;
  /** The widget's title as the owner reads it. */
  title?: string;
  /** The widget's newest picture, for the floating watch button's rows. */
  image_id?: string | null;
  push_when?: string;
  started_at?: string | null;
  last_run_at?: string | null;
  last_error?: string | null;
  last_push_at?: string | null;
  last_push_line?: string | null;
  paused_at?: string | null;
  last_ok_at?: string | null;
  /** Whether its newest push was on the owner's day: the one rule amber is colored by. */
  pushed_today?: boolean;
}

export interface FutureTaskState {
  id: string;
  state: "asking" | "scheduled" | "expired" | "declined" | "canceled" | "ran";
  title: string;
  note: string;
  fire_at: string;
  every_minutes?: number | null;
  repeat_count?: number | null;
  runs_left: number;
  outcome?: string | null;
  /** Its chat shows its future tasks on the Tasks page. */
  listed?: boolean;
}

/** A row's place on the Tasks page (FUTURE_TASKS_PLAN §7): due and waiting on its busy chat,
 * queued in the lane, running, asking for the owner's OK, missed or failed with actions, or done. */
export type FutureTaskRowState =
  | "asking"
  | "scheduled"
  | "waiting"
  | "queued"
  | "running"
  | "missed"
  | "failed"
  | "done";

/** One future-task run on the Tasks page. A repeat shows only its open run (and a missed one). */
export interface FutureTaskRow {
  id: string;
  series_id: string | null;
  session_id: string;
  chat_title: string;
  agent: string;
  domain: string;
  title: string;
  note: string;
  fire_at: string;
  state: FutureTaskRowState;
  /** Its place in the lane's line while due; 1 is next. */
  place: number | null;
  /** 0 is *Skip it*; otherwise how many hours late it may still start. */
  late_hours: number;
  late_until: string | null;
  notify_done: boolean;
  every_minutes: number | null;
  repeat_count: number | null;
  repeat_index: number | null;
  runs_left: number | null;
  next_at: string | null;
  last_at: string | null;
  finished_at: string | null;
  last_error: string | null;
  set_by: string;
  created_at: string | null;
}

export interface FutureTaskChat {
  session_id: string;
  title: string;
  agent: string;
  domain: string;
  /** Off when the chat's Settings hide it from Tasks: its rows still run and count. */
  listed: boolean;
  rows: FutureTaskRow[];
}

/** `GET /api/future-tasks`: Upcoming by chat, what ran this week, the budget, the hidden count. */
export interface FutureTaskBoard {
  upcoming: FutureTaskChat[];
  ran: FutureTaskRow[];
  open: number;
  max: number;
  hidden: number;
}

/** The detail sheet's Save: only the fields that changed. */
export interface FutureTaskEdit {
  fire_at?: string;
  title?: string;
  note?: string;
  late_hours?: number;
  notify_done?: boolean;
  repeat_count?: number;
}

/** One of a chat's pad files (agent/padtools.py): text the agent keeps and edits in place.
 * `version` is its newest kept version; a versions list carries one row per version. */
export interface PadFile {
  name: string;
  size: number;
  lines: number;
  version: number;
  updated_at: string;
  /** A version's note of what saved it ("pad_edit, 2 changes", "restored v3"). */
  note?: string;
  /** Who saved it: "jerv", "owner", or "helper:<child session id>" (absent: an older box). */
  author?: string;
}

export interface PadText {
  name: string;
  version: number;
  content: string;
  /** Set when `content` is the unified diff from this version to `version`. */
  diff_from?: number | null;
}

/** The fields a label change sets; the rest keep their value. */
export interface ArtifactLabelChange {
  name?: string;
  note?: string;
  role?: ArtifactRole;
  source_for?: string;
  kept?: boolean;
}

export interface Principal {
  principal_id: string;
  kind: string;
  label: string;
}

/** A host-vitals sample (GET /api/ops/vitals, and each frame of its stream).
 *  `gpu_busy_percent` is null when the box exposes no amdgpu gauge — "no telemetry
 *  here", which the top bar renders as an absent reading rather than an idle GPU. */
export interface HostVitals {
  gpu_busy_percent: number | null;
  /** The model coming onto the box right now, or null. Rides the vitals reading because
   *  it answers the same question at the same cadence — "what is the box doing this
   *  second" — and so needs no stream, poll, or endpoint of its own. */
  loading?: ModelLoad | null;
}

/** Work the box is doing on the GPU right now, which a status line shows in the present
 *  tense. `percent` (0..1) is null when nothing has measured it yet — on a box with no
 *  page-cache reading, or for a model the catalog cannot size — which the surfaces render
 *  as "working, no figure", never as 0%. */
export interface ModelLoad {
  model: string;
  /** When it started, so a status line counts up from THIS work rather than from
   *  whatever phase it interrupted. */
  at_ms: number;
  percent: number | null;
  /** `model_load` covers both halves of a load — the weights read, then the priming
   *  warm-up. `prefill` is a turn eating a long prompt with no load involved. Absent on
   *  an older box, which is read as a load. */
  kind?: "model_load" | "prefill";
  /** `prefill` only: what the box is reading, in the box's own words — "your prompt" on the
   *  first round of a turn, "what web_fetch returned" once a tool loop is running, since a
   *  later round's prompt is cached except for the result that just came back. Absent on an
   *  older box, which reads as the prompt. */
  reading?: string | null;
  /** The prefill's speed in tokens/sec, off the engine's exact counter — the top bar's
   *  prefill trace. Null until the counter has moved twice, and through a weights read. Absent
   *  on an older box. */
  tps?: number | null;
  /** `prefill` only: whose wait it is — "chat:<uuid>", "task:<uuid>" — or null when its run
   *  named none. A chat shows only its own (`loadForChat`). Absent on an older box. */
  ref?: string | null;
  /** `prefill` only, and only from an engine that counts (Gufo): the whole prompt, the part of
   *  it the cache answered, and how far it is read, the cached part included. */
  prompt_tokens?: number | null;
  cached_tokens?: number | null;
  read_tokens?: number | null;
  /** The prefills running beside this one: a helper's is often the newest, and a chat finds its
   *  own here (`loadForChat`). Absent on an older box. */
  others?: ModelLoad[];
}

/** What a turn was asked to do, resolved at its start (backend migration 0166). Every
 *  field is optional — a run predating the column, or one whose driver doesn't stamp,
 *  still lists and renders whatever it has. There is no verbatim prompt here: it is
 *  assembled per model call and stored nowhere. */
export interface TurnCall {
  provider?: string | null;
  model?: string | null;
  reasoning_effort?: string | null;
  context_window?: number | null;
  vision?: boolean | null;
  persona?: string | null;
  /** null is the registry WILDCARD ("every in-scope tool"), not the empty allowlist. */
  tools?: string[] | null;
  user_message?: string | null;
  user_message_truncated?: boolean | null;
  label?: string | null;
}

/** One run in flight, for the vitals detail roster. `parent_run_id` nests a
 *  deep-research fan's children under the turn that spawned them. */
export interface LiveTurn {
  id: string;
  kind: string;
  status: string;
  name: string;
  started_at: string;
  /** Null while the turn is running; set once it settles. The roster splits on it, and
   *  `elapsed_ms` is the total duration rather than time-so-far once it is set. */
  ended_at: string | null;
  elapsed_ms: number;
  step_count: number;
  cost_tokens: number;
  progress_note: string | null;
  parent_run_id: string | null;
  session_id: string | null;
  domain_code: string | null;
  ran_as: string;
  prompt_version: string | null;
  /** The pipeline of the trigger that fired it; null means the owner started it. */
  trigger_pipeline: string | null;
  call: TurnCall | null;
}

/** One step of a turn's trail. `ok` is null while the step is still in flight — a
 *  running tool call, not a failed one. */
export interface TurnStep {
  idx: number;
  kind: string;
  name: string;
  ok: boolean | null;
  cost_tokens: number;
  error: string | null;
}

/** A turn's raw output. `live` says it came from the in-flight render accumulator (a
 *  parent /chat turn mid-answer) rather than the stored transcript, so the surface can
 *  label a streaming turn honestly instead of implying a finished answer. */
export interface TurnOutput {
  live: boolean;
  answer: string;
  reasoning: string;
  steps: TurnStep[];
}

/** The assembled prompt a run last sent to the model. Kept in memory server-side for
 *  the life of the process, so it is absent for a run that predates a restart, was
 *  evicted by a newer one, or never reached a model call. */
export interface CapturedPrompt {
  system: string;
  messages: { role: string; content: string }[];
  tools: string[];
  round_index: number;
  truncated: boolean;
  system_chars: number;
  message_chars: number;
}

export interface TurnDetail {
  steps: TurnStep[];
  output: TurnOutput | null;
  prompt: CapturedPrompt | null;
}

/** One second of recorded GPU load. `gpu` is null where the gauge could not be read —
 *  a gap in the plot, never a zero. */
export interface VitalsHistorySample {
  at_ms: number;
  gpu: number | null;
  /** A downsampled point's peak; absent on one-second samples. */
  gpu_max?: number | null;
  /** The box-wide prefill speed that second; null while nothing reads a prompt, and absent
   *  on the host history's downsampled points. */
  prefill?: number | null;
  /** Each writing model's decode speed that second, its streams summed; null while
   *  nothing writes, absent on downsampled points and from an older box. */
  decode?: Record<string, number> | null;
  /** The whole box's decode speed that second, every writing slot summed; null while nothing
   *  writes, absent on downsampled points and from an older box. */
  output?: number | null;
}

/** One thing the box DID that the GPU trace can be read against — a model load, the
 *  eviction that made room for it, an image render. `ended_ms` is null while it is still
 *  happening, which is what lets the surface say "loading gpt-oss-120b…" during the spike
 *  instead of accounting for it a minute later. */
export interface BoxEvent {
  at_ms: number;
  ended_ms: number | null;
  kind: string;
  /** The model or image model it happened to. */
  subject: string;
  /** WHY, when the caller knew — "to make room for gpt-oss-120b", "you unloaded it". */
  detail: string;
  /** running | ok | failed | stale — `stale` is a row whose process died mid-load. */
  status: string;
  /** Which half of the box did it: "api" or "worker". */
  source: string;
  /** How far a still-running load has got (0..1). Absent on settled rows — a finished
   *  load has no fraction to report. */
  percent?: number | null;
}

/** The feature a model call served, which the vitals page colors by. */
export type CallActivity = "chat" | "games" | "coder" | "jobs";

/** Every call in the window for one thing (a chat, a campaign, a Coder session, a job
 *  kind), from one caller, on one model (GET /api/ops/vitals/calls). */
export interface ModelCallGroup {
  activity: string;
  /** What kind of work ("Campaign GM"), the thing it belongs to ("The Sunken Keep"), and a
   *  link to it ("campaign:<id>"). Empty for a call made outside any described scope. */
  kind: string;
  subject: string;
  ref: string;
  /** assistant | creature | code | external | pet | background. */
  caller: string;
  /** A creature's persona name, else its robot; empty for everything else. */
  who: string;
  label: string;
  model: string;
  /** Who set the work going when it was not the owner's own app ("debug token"), else "". */
  via: string;
  /** The first lines of what the group's newest described call was asked, else "". */
  preview: string;
  /** What the card stands for: "turn:<run>" (one turn), "call:<id>" (an assistant call no
   *  turn made), or "" (calls grouped by what they are, a creature's thinks). */
  card: string;
  /** The turn's run when the card is a turn, else "". */
  turn: string;
  /** On the box's GPU, or a cloud model the trace never sees. */
  local: boolean;
  calls: number;
  running: number;
  failed: number;
  /** How long these calls held a model inside the window, summed. Calls can overlap, so
   *  the groups may add up to more than the window. */
  busy_ms: number;
  input_tokens: number;
  cached_tokens: number;
  output_tokens: number;
  /** Tokens a second over the group (total tokens over total seconds); null when nothing
   *  in it could be timed. Prefill counts only the prompt read fresh, not from cache. */
  prefill_tps: number | null;
  decode_tps: number | null;
  last_ms: number | null;
}

/** One model call, newest first. `ended_ms` is null while it runs. */
/** One slice of a running call's words off Box vitals' live stream: `offset` is where `text`
 *  starts in everything the call has written, in UTF-16 units; `end` means it settled. */
export interface CallLiveFrame {
  type: "delta" | "end";
  call: string;
  turn: string;
  offset: number;
  text: string;
}

export interface ModelCall {
  id: string;
  started_ms: number;
  ended_ms: number | null;
  caller: string;
  who: string;
  label: string;
  task: string;
  model: string;
  local: boolean;
  /** running | ok | failed | stopped (canceled, timed out, or cut off by a restart). */
  status: string;
  error: string;
  source: string;
  activity: string;
  kind: string;
  subject: string;
  ref: string;
  /** Why it ran, in the owner's words. */
  purpose: string;
  /** Who set it going when it was not the owner's own app ("debug token"), else "". */
  via: string;
  /** The first lines of what the turn was asked (up to two), else "". */
  preview: string;
  /** A render's whole prompt and its size and steps ("1024×1024, 4 steps"); "" for a model
   *  call, and absent from a server older than renders being listed. */
  prompt?: string;
  detail?: string;
  /** The card it is listed on (as on `ModelCallGroup`) and the turn that made it, else "". */
  card: string;
  turn: string;
  input_tokens: number | null;
  cached_tokens: number | null;
  output_tokens: number | null;
  /** A running call's output so far, estimated from what has streamed. */
  live_tokens: number | null;
  /** The newest of what a running call is writing, as the row last kept it: the record,
   *  never the live view, which streams (`opsVitalsCallsLive`). */
  live_text: string | null;
  /** When the model started answering; before it, the call was reading its prompt. */
  first_token_ms: number | null;
  prefill_tps: number | null;
  decode_tps: number | null;
  /** True when the speeds are the engine's own timings; false when split at the first
   *  token, which counts a cold model load as reading. */
  timed_by_engine: boolean;
}

/** One feature's share of the window. `busy_ms` is on-box model time only. */
export interface ModelCallActivity {
  activity: string;
  calls: number;
  busy_ms: number;
  output_tokens: number;
  /** Calls to a cloud model, which hold no GPU. */
  cloud: number;
}

export interface ModelCalls {
  groups: ModelCallGroup[];
  activities: ModelCallActivity[];
  /** Every call still open, however long ago it started. */
  running: ModelCall[];
  /** The newest calls one by one; the groups cover the whole window. */
  calls: ModelCall[];
}

/** The GPU history for a range: one-second samples up to an hour, the host history's
 *  30-second-or-wider points past it (`gpu_max` keeps each point's peak). */
export interface VitalsRangeHistory {
  samples: VitalsHistorySample[];
  step_seconds: number;
}

/** Each feature's on-box model-busy seconds per bucket, oldest first
 *  (GET /api/ops/vitals/attribution): what the graph is colored by. */
export interface CallAttribution {
  start_ms: number;
  step_ms: number;
  busy_s: Record<string, number[]>;
}

export interface ModelSpeed {
  model: string;
  local: boolean;
  calls: number;
  /** Medians over the window's timeable calls, tokens a second. */
  prefill_tps: number | null;
  decode_tps: number | null;
  ttft_ms: number | null;
  /** Share of prompt tokens served from the prompt cache. */
  cache_reuse: number | null;
  input_tokens: number;
  output_tokens: number;
  /** The window's newest timeable calls, oldest first, each over its own span. */
  points: SpeedPoint[];
  /** Decode speed per column from the calls' output over time (null past eighteen hours; a null
   *  column had no writing to time). */
  decode_cols?: (number | null)[] | null;
}

export interface SpeedPoint {
  at_ms: number;
  /** When it began writing: prefill ran before it, decode after (null if it never did). */
  first_token_ms: number | null;
  end_ms: number;
  prefill_tps: number | null;
  decode_tps: number | null;
}

export interface TurnTool {
  /** The model's call id, so a live result lands on its row. */
  id: string;
  name: string;
  /** The argument that says what the call was about, and the start of what came back. */
  arg: string;
  result: string;
  /** Null while the tool runs. */
  ok: boolean | null;
  ms: number | null;
}

export interface TurnSaid {
  reasoning: string;
  text: string;
}

/** One turn read like its conversation (GET /api/ops/vitals/turns/{turn}). */
export interface TurnPeek {
  turn: string;
  running: boolean;
  activity: string;
  kind: string;
  subject: string;
  ref: string;
  via: string;
  label: string;
  asked: string;
  /** Each round the model made a call in, then the answer once written. */
  rounds: (TurnSaid & { tools: TurnTool[] })[];
  answer: TurnSaid | null;
  /** The newest words of the call writing now. */
  writing: string | null;
  /** "live", "saved", or "calls" when no transcript holds the turn. */
  source: string;
  calls: ModelCall[];
  /** A live turn's stream position when `rounds` was read: the sheet follows its events
   *  from there. Null unless `source` is "live". */
  frames: number | null;
}

/** One call's speed over its own duration (GET /api/ops/vitals/calls/{id}/trace). */
export interface CallTrace {
  started_ms: number;
  first_token_ms: number | null;
  ended_ms: number | null;
  /** The engine's own prefill time, when it sent one. */
  prompt_ms: number | null;
  input_tokens: number | null;
  cached_tokens: number | null;
  /** [ms since the call started, output tokens so far], oldest first: every 2 s, coarser
   *  on a long call (a few hundred pairs at most, evenly spaced). */
  points: [number, number][];
}

/** Prefill and decode speed per model over a window (GET /api/ops/vitals/speed). */
export interface CallSpeed {
  start_ms: number;
  /** The column grid each model's `decode_cols` is cut on: whole steps of the box's clock. */
  grid_start_ms: number;
  step_ms: number;
  models: ModelSpeed[];
  /** The slowest on-box calls by decode speed, slowest first. */
  slowest: ModelCall[];
}

export interface LiveTurns {
  turns: LiveTurn[];
  /** Carried with the roster so the surface can say "busy box, no turns" in one
   *  breath — GPU busy covers the whole box, image generation included. */
  gpu_busy_percent: number | null;
}

/** A deferred media analysis' live state (GET /api/chat/deferred/{id}), polled by the
 * task_status card. `result` is the finished video_analysis card data once `status` is
 * `done`; `progress` drives the bar/label while running. */
export interface DeferredResult {
  result_id: string;
  status: "running" | "done" | "failed" | "canceled";
  progress: { step?: number; total?: number; label?: string };
  result: Record<string, unknown> | null;
  error: string | null;
  /** ISO start time (row creation) — the card's elapsed timer reads this so a reopen
   * mid-run shows true elapsed, not time-since-reopen. */
  started_at?: string;
}

/** A provisioned device with its location activity (GET /api/locations/devices).
 * `id` is the device's subject id; activity fields are null until its first fix. */
export interface DeviceSummary {
  id: string;
  label: string;
  created_at: string;
  revoked: boolean;
  last_seen: string | null;
  /** Seconds since the latest fix; null until the device reports one. */
  age_seconds: number | null;
  /** True when an active device has gone dark past the liveness horizon — its
   * tracker may have been killed in the background. */
  silent: boolean;
  battery_pct: number | null;
  connection: string | null;
  /** Speed (m/s) of the device's latest fix; null until it reports one. */
  velocity_mps: number | null;
  fix_count: number;
  /** "app" for the JBrain Android app, "owntracks" for a legacy tracker. Absent from a
   * box that predates the app as a location source. */
  source?: "app" | "owntracks";
  /** The app phone's own report of whether it CAN track; null for a legacy tracker. */
  app?: DeviceAppReport | null;
  /** The app install behind an app phone, for moving it onto another history. */
  owner_device_id?: string | null;
}

/** The app phone's own word on its tracking. Every field is null when an older app didn't
 * send it. */
export interface DeviceAppReport {
  background_ok: boolean | null;
  precise_ok: boolean | null;
  battery_saver: boolean | null;
  /** What the tracker is doing, as the app reports it. */
  tracking: "on" | "paused" | "off" | "no_permission" | null;
  /** Fixes the phone holds that have not reached the box yet. */
  queued: number | null;
  app_version: number | null;
  reported_at: string | null;
}

/** The owner's one location-sharing switch (GET/PUT /api/locations/sharing). Every app
 * phone obeys it: paused and off stop the phone recording, and the box drops a fix
 * captured while not "on". "paused" carries `until` and reads back as "on" after it. */
export type SharingState = "on" | "paused" | "off";

export interface LocationSharing {
  state: SharingState;
  until: string | null;
  changed_at: string;
}

/** Where one of the owner's Tiles was heard: by the box's radio, by the owner's phone, or
 * by Tile's own network of other people's phones. */
export interface TileSighting {
  at: string;
  // Null when the hearer had no position to give: the box hears a Tile but knows no place of
  // its own ("Near the box"), so such a sighting is listed but can't go on the map.
  lat: number | null;
  lon: number | null;
  accuracy_m: number | null;
  by: "box" | "phone" | "network";
  place_name: string | null;
}

/** One of the owner's linked Tiles, from GET /api/tile-trackers. Only the owner's own: the
 * family's Tiles are never stored. `signal` is set only while the box or the phone
 * heard it moments ago; `recent` is newest first. */
export interface TileTracker {
  id: string;
  name: string;
  last_heard: TileSighting | null;
  signal: { rssi: number; at: string; by: "box" | "phone" } | null;
  recent: TileSighting[];
}

/** The closest street address to a pin, offered as a guess. `near` names the place it
 * belongs to, when that is a business rather than a likely home office. */
export interface AddressGuess {
  address: string;
  near: string | null;
}

/** A stop or a trip, from GET /api/locations/visits (worked out from fixes on the box). A
 * stay is named by saved place first, else its street address; lat/lon are for drawing. */
export type LocationVisit =
  | {
      kind: "stay";
      started_at: string;
      ended_at: string;
      /** The saved place it was at, else the offline town lookup's "Cocoa, Florida, …". */
      place_name: string | null;
      place_entity_id?: string | null;
      near: string | null;
      lat: number;
      lon: number;
      radius_m: number;
    }
  | {
      kind: "trip";
      started_at: string;
      ended_at: string;
      distance_m: number;
      max_speed_mps: number | null;
      /** No fixes between the two stops, so the route is unknown. */
      gap?: boolean;
    };

/** A minted pairing code (POST /api/pairing/codes). `payload` is the self-contained
 * string the phone scans/pastes — it embeds the server URL + the code, so the app
 * needs nothing configured. `code` is the human-readable form; `expires_at` its TTL. */
export interface PairingCode {
  code: string;
  expires_at: string;
  payload: string;
}

/** One geofence crossing for the Timeline feed (GET /api/locations/timeline).
 * `subject_id` is the device; `transition` is "enter" | "exit". */
export interface TimelineEntry {
  occurred_at: string;
  subject_id: string;
  transition: string;
  place_entity_id: string;
  place_name: string;
}

/** One stored fix for the map (GET /api/locations/fixes), trimmed to what the
 * map draws — never the raw OwnTracks metadata. */
export interface LocationFix {
  captured_at: string;
  latitude: number;
  longitude: number;
  accuracy_m: number | null;
  battery_pct: number | null;
  /** Speed (m/s) at this fix; null when the device didn't report one. Drives the
   * speed-colored trail. */
  velocity_mps: number | null;
  /** Heading (degrees, 0–360); per-fix telemetry for the tap-to-inspect popup. */
  course_deg: number | null;
  /** Absolute linear acceleration (m/s²), 0.2 s-filtered. */
  acceleration_mps2: number | null;
  /** Altitude (m). */
  altitude_m: number | null;
}

export interface LatLon {
  lat: number;
  lon: number;
}

/** A geofenced place for the map overlay (GET /api/locations/places): a circle
 * (center + radius_m) or a polygon (ring of points). */
export interface PlaceGeofence {
  place_entity_id: string;
  name: string;
  enabled: boolean;
  center: LatLon | null;
  radius_m: number | null;
  polygon: LatLon[] | null;
}

/** One bar on a day's place-track in the digest (L7a): a place name (null = a
 * no-signal gap) and the fraction of the local day [0,1] it spans. Names + times
 * only — there is no coordinate anywhere in the digest. */
export interface PlaceSegment {
  place_name: string | null;
  start: number;
  width: number;
  entered_at: string;
  exited_at: string;
}

/** One local civil day as a place-track: its segments, whether the owner was home
 * for any part of it, and whether it carried any signal at all. */
export interface DayTrack {
  day: string;
  segments: PlaceSegment[];
  home: boolean;
  has_data: boolean;
}

export interface PlaceSeen {
  place_name: string;
  first_seen: string;
  last_seen: string;
}

export interface Trip {
  place_name: string;
  day: string;
  entered_at: string;
  exited_at: string;
  seconds: number;
}

/** The owner's place digest (GET /api/locations/digest) — a compute-on-read rollup
 * of recent place activity, names + times only. `period` is "week" (default) or
 * "night". Owner-only; no coordinates. */
export interface LocationDigest {
  period: string;
  since: string;
  until: string;
  timezone: string;
  days: DayTrack[];
  nights_home: number;
  nights_total: number;
  places_visited: number;
  longest_trip: Trip | null;
  seen: PlaceSeen[];
  computed_at: string;
}

export interface ContainerStatus {
  service: string;
  state: string;
  health: string | null;
  started_at: string | null;
  image: string;
  /** What the newest failed healthcheck printed; absent when the last one passed. */
  health_log?: string | null;
}

export interface OpsStatus {
  containers: ContainerStatus[];
}

// ===== Minecraft (the owner's Bedrock server, /api/minecraft) =====
// Times are epoch seconds (floats) unless named `*_at` as an ISO string below.

export type MinecraftServerState =
  | "installing"
  | "install_failed"
  | "starting"
  | "running"
  | "stopping"
  | "stopped";

export type MinecraftUpdateState =
  | "idle"
  | "backing_up"
  | "downloading"
  | "restarting"
  | "done"
  /** The download or install failed: still on `from`, restarted if it had been running. */
  | "failed"
  /** The new version wouldn't start, so `from` was reinstalled and the world restored. */
  | "rolled_back";

export interface MinecraftUpdate {
  state: MinecraftUpdateState;
  from: string | null;
  to: string | null;
  /** The pre-update backup's file name, once taken. */
  backup: string | null;
  error: string | null;
  started_at: number;
  finished_at: number | null;
}

export interface MinecraftOnlinePlayer {
  name: string;
  xuid: string;
  joined_at: number;
  /** The bot's own body: listed like a player, but no one a stop or a load puts out. */
  bot?: boolean;
}

export interface MinecraftServer {
  state: MinecraftServerState;
  /** Whether the game server should be running; a stop is remembered across a reboot. */
  run: boolean;
  install_error: string | null;
  version: string | null;
  level_name: string;
  server_name: string;
  gamemode: string;
  difficulty: string;
  allow_list: boolean;
  lan_ip: string | null;
  /** What the internet sees the box at, looked up every 10 minutes. Older boxes omit it. */
  public_ip?: string | null;
  /** The address the server tells joining players to use for game traffic
   *  (`server-udp-ports`); internet play breaks when it isn't `public_ip`. */
  announced_ip?: string | null;
  port: number;
  uptime_s: number | null;
  players: MinecraftOnlinePlayer[];
  update: MinecraftUpdate;
  auto_update: boolean;
  /** Whether a world the box makes starts at the crash site; a world's sheet can override
   *  it. Saved at once, no restart. Older boxes omit it (treated as on). */
  spawn_wreck?: boolean;
  /** A world operation in flight. Every device sees it, and a second one is refused (409). */
  job?: MinecraftJob | null;
  /** server.properties keys saved since the last start ("gamemode", "allow-cheats",
   *  "allow-list", "difficulty", "max-players", "server-name", "view-distance"): what the
   *  next restart changes. The same on every device. */
  pending_restart?: string[];
  /** How the last world operation ended — the outcome of one that answered `accepted`. */
  last_job?: MinecraftLastJob | null;
}

export interface MinecraftLastJob {
  what: string;
  ok: boolean;
  detail: string | null;
  finished_at: number;
}

/** A load, reset, restore or import still running after the box's ~20 s wait: follow
 *  `server.job`, then read `server.last_job`. */
export interface MinecraftAccepted {
  accepted: true;
  what: string;
}

export function isAccepted(body: unknown): body is MinecraftAccepted {
  return !!body && typeof body === "object" && (body as { accepted?: unknown }).accepted === true;
}

export interface MinecraftJob {
  /** e.g. "loading a world", "importing a world", "restoring a backup", "restart". */
  what: string;
  /** "warning players", "backing up", "stopping", "writing", "starting", or null. */
  phase: string | null;
  started_at: number | null;
}

/** One of the five world slots (GET /api/minecraft/worlds). An empty slot has
 *  `exists: false` and `name: null`; a created-but-never-loaded one has a name and a seed. */
export interface MinecraftSlot {
  id: string;
  folder: string;
  name: string | null;
  exists: boolean;
  active: boolean;
  /** Null on an existing world means its level.dat couldn't be read. */
  seed: string | null;
  gamemode: string;
  difficulty: string;
  cheats: boolean;
  origin: "new" | "imported" | "reset" | "restored" | null;
  created_at?: number | null;
  last_loaded?: number | null;
  bytes: number;
  last_played: number | null;
  backups: number;
  last_backup: number | null;
  last_download: number | null;
  /** The crash site at spawn: "armed" builds on the world's first start, "done" is built,
   *  "skipped" is passed over (made before crash sites, or the build gave up), null none. */
  wreck?: MinecraftWreck;
  /** While armed, how far the build has got: "loaded", "pod", "ship" or "failed". */
  wreck_phase?: string | null;
  /** Made over the debug API to test the crash site; cleared once the owner resets,
   *  imports or restores over it. */
  test?: boolean;
  /** The world's "Power Pack keeps inventory" switch (plan §M10); absent from older sidecars. */
  power_pack_keep?: boolean;
  /** The world's "Power Pack teleport" switch (plan §M10): on by default; absent from older
   *  sidecars, which reads as on. */
  power_pack_transport?: boolean;
  /** The owner's saved rule choices, re-applied at every load. While the Power Pack switch is
   *  on, `keepInventory` here is the plain choice it hands back when turned off. */
  rules?: Record<string, MinecraftRuleValue>;
}

/** PUT /worlds/{slot}/power-pack: the slot as saved, and whether it reached the running
 *  world ("now") or waits for a start or load ("next load"). */
export type MinecraftPowerPackResult = MinecraftSlot & { applies: "now" | "next load" };

export type MinecraftWreck = "armed" | "done" | "skipped" | null;

export interface MinecraftWorlds {
  active: string;
  keep_per_slot: number;
  slots: MinecraftSlot[];
}

// ---- the world map (MINECRAFT_BEDROCK_PLAN §M8) ----

export type MinecraftDim = "overworld" | "nether" | "the_end";

export interface MinecraftExtent {
  min_x: number;
  max_x: number;
  min_z: number;
  max_z: number;
  chunks: number;
}

/** GET /map/info: the explored (generated) extent in one dimension, or null where nobody
 *  has been, and whether ground beyond it is drawn from the seed (the satellite survey). */
export interface MinecraftMapInfo {
  slot: string;
  dimension: MinecraftDim;
  extent: MinecraftExtent | null;
  tile_blocks: number;
  max_zoom: number;
  layers: string[];
  predicted: boolean;
  /** The world spawn from level.dat, Overworld only (no y). Absent from older sidecars. */
  spawn?: { x: number; z: number } | null;
}

/** GET /map/point: one column. `survey` is the seed's prediction, its y an estimate. */
export interface MinecraftMapPoint {
  x: number;
  z: number;
  dimension: MinecraftDim;
  source: "explored" | "survey" | "unknown";
  biome?: string;
  biome_id?: string;
  y?: number;
}

/** One player's newest travel-log sample in the world (GET /map/players). */
export interface MinecraftMapPlayer {
  xuid: string;
  gamertag: string;
  dim: MinecraftDim;
  x: number;
  y: number;
  z: number;
  at: number;
  online: boolean;
  /** Where Dave has their Tricorder pointed, until they reach it; null for none. */
  target?: MinecraftTricorderTarget | null;
  /** The Tricorder's live scan (§M25), kept while they're offline; null for none. While
   *  it's on, the arrow points at what it found, not at `target`. */
  scan?: MinecraftLiveScan | null;
}

/** A live scan as the pack last reported it: `set` (nothing heard yet), `found` with the
 *  block, or `none` within reach. `at` is the last scan heard (epoch s; the pack resends a
 *  steady result once a minute, so it stays true). */
export interface MinecraftLiveScan {
  label: string;
  state: "set" | "found" | "none";
  found: { dim: MinecraftDim; x: number; y: number; z: number } | null;
  at: number | null;
  set_at: number | null;
}

/** A Tricorder target: a block (y when it matters, like an ore) and Dave's label for it. */
export interface MinecraftTricorderTarget {
  dim: MinecraftDim;
  x: number;
  y: number | null;
  z: number;
  label: string;
  set_at: number;
}

export interface MinecraftMapPlayers {
  slot: string;
  world: string;
  /** The world is loaded and the server running: online players' positions are live. */
  live: boolean;
  players: MinecraftMapPlayer[];
}

export interface MinecraftStructure {
  structure: string;
  x: number;
  z: number;
}

export interface MinecraftSweep {
  state: "idle" | "running" | "done" | "failed";
  done?: number;
  total?: number;
  found?: number;
  error?: string;
}

/** GET /map/structures: the world's saved sweep (the server's own `locate`) in one
 *  dimension. `stale` says why it no longer covers the world, or null. */
export interface MinecraftMapStructures {
  slot: string;
  dimension: MinecraftDim;
  structures: MinecraftStructure[];
  swept_at: number | null;
  stale: string | null;
  sweep: MinecraftSweep;
}

/** A No-Spawn Beacon as the pack last reported it (§M26). `placed_by` is the placer's
 *  gamertag, "" when the pack didn't record one; `placed_at` null when only a snapshot
 *  ever named it. */
export interface MinecraftBeacon {
  dim: MinecraftDim;
  x: number;
  y: number;
  z: number;
  placed_by: string;
  placed_at: number | null;
}

/** Where an open wormhole gate leads: one of its planter's saved places. */
export interface MinecraftGateTarget {
  place: string;
  dim: MinecraftDim;
  x: number;
  y: number;
  z: number;
}

/** A wormhole gate (§M12): `x, y, z` is its ring's lowest corner and `axis` the way the
 *  ring runs; `target` is null while it is dormant. */
export interface MinecraftGate {
  id: number;
  dim: MinecraftDim;
  x: number;
  y: number;
  z: number;
  axis: "x" | "z";
  planter: string;
  state: "open" | "dormant";
  target: MinecraftGateTarget | null;
  planted_at: number | null;
  aimed_at: number | null;
}

/** What stood at a player's respawn point when the pack last looked (§M8, beds): `other`
 *  is a point with no bed or anchor seen there (a /spawnpoint, or a bed broken since — the
 *  game keeps the point until the next death); `none` is no point, so no place. */
export type MinecraftSpawnKind = "bed" | "anchor" | "other" | "none";

/** One change of a player's respawn point, as the drain kept it. Epoch seconds. */
export interface MinecraftSpawnChange {
  xuid: string;
  at: number;
  kind: MinecraftSpawnKind;
  dim: MinecraftDim | null;
  x: number | null;
  y: number | null;
  z: number | null;
}

/** A player's current respawn point: `set_at` when they got this place, `at` the latest
 *  change (a bed read as `other` since, say). */
export interface MinecraftSpawnPoint extends MinecraftSpawnChange {
  gamertag: string;
  set_at: number;
}

/** GET /map/markers: a world's beacons and gates, kept by the api from the pack's own
 *  lines, so they answer for a world that isn't loaded; `as_of` is the newest report. With
 *  them (owner-only, like the route), each player's respawn point and its recent changes;
 *  absent from an api older than beds. */
export interface MinecraftMapMarkers {
  slot: string;
  world: string;
  beacons: MinecraftBeacon[];
  gates: MinecraftGate[];
  as_of: number | null;
  spawns?: MinecraftSpawnPoint[];
  spawn_log?: MinecraftSpawnChange[];
}

/** A No-Spawn Beacon that covers a saved place (the pack's chunk rule). */
export interface MinecraftPlaceCover {
  x: number;
  y: number;
  z: number;
  placed_by: string;
}

/** A saved place (`app.mc_places`) as the map draws it (GUI gate minecraft-map-layers,
 *  places A). `gamertag` is the player's newest, `saved_at` when it was put here (saving a
 *  name again moves it); `gates` lead to its block, `gates_moved` are named for it but
 *  still aimed where it was. */
export interface MinecraftPlace {
  id: string;
  xuid: string;
  gamertag: string;
  name: string;
  dim: MinecraftDim;
  x: number;
  y: number | null;
  z: number;
  saved_at: number;
  moved: boolean;
  covered: MinecraftPlaceCover[];
  gates: number[];
  gates_moved: number[];
}

/** GET /map/places: every player's saved places in one world, owner-only. */
export interface MinecraftMapPlaces {
  slot: string;
  world: string;
  places: MinecraftPlace[];
  as_of: number | null;
}

/** A group of villagers within 48 blocks of each other (the sidecar's single link). */
export interface MinecraftVillage {
  id: string;
  x: number;
  z: number;
  count: number;
  jobs: Record<string, number>;
}

/** A villager on the map, without its trades (GET /map/villager has them). */
export interface MinecraftVillager {
  id: string;
  job: string;
  level: number;
  locked_in: boolean;
  name: string;
  x: number;
  y: number;
  z: number;
  village: string;
  trades: number;
  /** The enchanted books it offers now ("mending"), for the filter chips. */
  enchants: string[];
}

/** A tamed animal or a named mob, as the saved world has it. `owner` is the owner's
 *  script id, `owner_name` their gamertag where the world knows it (they've asked Dave). */
export interface MinecraftMob {
  id: string;
  kind: string;
  name: string;
  tamed: boolean;
  owner: string | null;
  owner_name?: string;
  sitting: boolean;
  baby: boolean;
  coat: string[];
  x: number;
  y: number;
  z: number;
}

/** GET /map/entities: villagers, pets and named mobs in one dimension, from the saved
 *  world (§M4e). `as_of` is the newest write to the world's files; `live` says the world
 *  is the running one, where that age undersells how old a mob's position can be. */
export interface MinecraftMapEntities {
  dimension: MinecraftDim;
  villages: MinecraftVillage[];
  villagers: MinecraftVillager[];
  villagers_truncated: boolean;
  pets: MinecraftMob[];
  named: MinecraftMob[];
  traders: number;
  live: boolean;
  as_of: number | null;
  age_s: number | null;
}

/** One trade a villager offers now: [item id, count] stacks. */
export interface MinecraftTrade {
  tier: number;
  buy: [string, number];
  buy2: [string, number] | null;
  sell: [string, number];
  enchantments: [string, number][];
  uses: number;
  max_uses: number;
  used_up: boolean;
}

/** GET /map/villager: one villager's card, every trade it offers now; `found` is null when
 *  the saved world no longer has it. */
export interface MinecraftVillagerCard {
  found: {
    id: string;
    job: string;
    level: number;
    level_name: string;
    locked_in: boolean;
    name: string;
    x: number;
    y: number;
    z: number;
    dimension: MinecraftDim;
    trades: MinecraftTrade[];
    locked_trades: number;
  } | null;
  as_of: number | null;
  age_s: number | null;
}

// ---- the timeline (§M8a): one world's travel log over a range, epoch seconds ----

/** A run of one player's trail inside one session, one dimension and one life: the client
 *  interpolates inside a segment and never draws a line between two. Points are
 *  [t, x, y, z]. */
export interface MinecraftTrailSegment {
  session: string | null;
  dim: MinecraftDim;
  points: [number, number, number, number][];
}

export interface MinecraftTrail {
  xuid: string;
  gamertag: string;
  samples: number;
  /** Fewer points than samples were sent, so a gap no longer means "standing still". */
  downsampled: boolean;
  segments: MinecraftTrailSegment[];
}

export type MinecraftEventKind = "join" | "leave" | "death" | "respawn" | "dimension";

export interface MinecraftTimelineEvent {
  kind: MinecraftEventKind;
  xuid: string;
  gamertag: string;
  at: number;
  dim: MinecraftDim | null;
  x: number | null;
  y: number | null;
  z: number | null;
  /** A death's damage cause as the game names it (`lava`, `entityAttack`, …). */
  cause?: string | null;
  /** A death's killer entity type (`minecraft:zombie`), when there was one. */
  killer?: string | null;
  /** A dimension change's origin. */
  from_dim?: MinecraftDim;
}

export interface MinecraftSession {
  id: string;
  xuid: string;
  gamertag: string;
  start: number;
  /** Null while the player is on now. */
  end: number | null;
  last_seen: number;
  /** Blocks walked per dimension, never counting a respawn's jump. */
  distance: Partial<Record<MinecraftDim, number>>;
  dims: MinecraftDim[];
  deaths: number;
  /** Where the session's first sample was, to center the map on loading it. */
  first: { dim: MinecraftDim; x: number; z: number } | null;
}

export interface MinecraftExplored {
  dim: MinecraftDim;
  /** [chunk x, chunk z, first seen]. */
  chunks: [number, number, number][];
  truncated: boolean;
}

export interface MinecraftTimeline {
  slot: string;
  world: string;
  from: number;
  to: number;
  now: number;
  trails?: MinecraftTrail[];
  truncated?: boolean;
  events?: MinecraftTimelineEvent[];
  sessions?: MinecraftSession[];
  explored?: MinecraftExplored;
}

export type MinecraftTimelinePart = "trails" | "events" | "sessions" | "explored";

/** A map tile of one base layer: built by the client, never authored by a model (DESIGN
 *  "minecraft_map"). */
export function minecraftTileUrl(
  slot: string,
  dim: MinecraftDim,
  zoom: number,
  tx: number,
  tz: number,
  layer: "surface" | "biomes" = "surface",
): string {
  return `/api/minecraft/map/tile/${dim}/${zoom}/${tx}/${tz}.png?slot=${encodeURIComponent(slot)}&layer=${layer}`;
}

/** A map share link: a no-login view of one world's map, opened on one player, until
 *  revoked. The token itself is shown only once, at mint. */
export interface MinecraftMapShare {
  id: string;
  slot: string;
  xuid: string;
  gamertag: string;
  created_at: number;
  last_viewed_at: number | null;
  view_count: number;
}

export interface MinecraftMapShareToken extends MinecraftMapShare {
  token: string;
}

/** What a shared map opens with (GET /api/mc-share/{token}). */
export interface MinecraftShareView {
  slot: string;
  name: string | null;
  active: boolean;
  last_played: number | null;
  focus: { xuid: string; gamertag: string };
}

/** A shared map's tile: the token, never a slot, picks the world. */
export function mcShareTileUrl(
  token: string,
  dim: MinecraftDim,
  zoom: number,
  tx: number,
  tz: number,
  layer: "surface" | "biomes" = "surface",
): string {
  return `${mcShareBase(token)}/map/tile/${dim}/${zoom}/${tx}/${tz}.png?layer=${layer}`;
}

function mcShareBase(token: string): string {
  return `/api/mc-share/${encodeURIComponent(token)}`;
}

type TimelineOpts = {
  include?: MinecraftTimelinePart[];
  players?: string[];
  dim?: MinecraftDim;
};

function timelineQuery(from: number, to: number, opts: TimelineOpts): URLSearchParams {
  const q = new URLSearchParams({ from: String(Math.floor(from)), to: String(Math.ceil(to)) });
  if (opts.include) q.set("include", opts.include.join(","));
  if (opts.players?.length) q.set("players", opts.players.join(","));
  if (opts.dim) q.set("dim", opts.dim);
  return q;
}

async function timelineBody(response: Response): Promise<MinecraftTimeline> {
  const body = (await response.json()) as MinecraftTimeline;
  if (!body || typeof body.from !== "number") {
    throw new ApiError(502, "Unexpected response from the Minecraft timeline.");
  }
  return body;
}

async function playersBody(response: Response): Promise<MinecraftMapPlayers> {
  const body = (await response.json()) as MinecraftMapPlayers;
  if (!body || !Array.isArray(body.players)) {
    throw new ApiError(502, "Unexpected response from the Minecraft map's players.");
  }
  return body;
}

/** PATCH /worlds/{slot}: the slot, plus when a change takes effect. */
export type MinecraftSlotUpdated = MinecraftSlot & { applies?: "next restart" | "next load" };

export type MinecraftRuleValue = boolean | number | string;

/** GET|PUT /worlds/{slot}/rules. `live` is "loaded AND running"; otherwise the values are
 *  the last seen plus saved changes, and `pending` lists the ones waiting for a start or load. */
export interface MinecraftRules {
  slot: string;
  live: boolean;
  rules: Record<string, MinecraftRuleValue>;
  defaults: Record<string, MinecraftRuleValue>;
  pending: string[];
  /** Rules a box feature holds, e.g. `{keepInventory: true}` while the Power Pack switch is
   *  on; a write to one is refused. Absent from older sidecars. */
  managed?: Record<string, MinecraftRuleValue>;
}

export interface MinecraftNewWorld {
  name: string;
  seed?: string;
  gamemode: string;
  difficulty: string;
  cheats: boolean;
  rules?: Record<string, MinecraftRuleValue>;
  /** The crash site at spawn; omitted follows the server's `spawn_wreck`. */
  wreck?: boolean;
  /** Power Pack teleport; omitted is on. */
  power_pack_transport?: boolean;
}

/** PUT /settings: the box's own settings, which apply at once. */
export interface MinecraftSettings {
  auto_update: boolean;
  spawn_wreck: boolean;
}

export type MinecraftResetMode = "same_seed" | "new_seed" | "empty";

/** A backup (GET /backups), newest first. `auto` ones carry their `pre-…` reason as label. */
export interface MinecraftBackup {
  name: string;
  bytes: number;
  created: number;
  folder: string;
  label: string;
  auto: boolean;
  pinned: boolean;
  downloaded_at: number | null;
  /** An automatic backup's reason in words ("before loading Creative test"); "" otherwise. */
  note?: string;
}

export interface MinecraftAllowlist {
  enabled: boolean;
  players: string[];
  applies?: string;
}

/** GET /server-settings. The values are server.properties text, so numbers may arrive as
 *  strings. */
export interface MinecraftServerSettings {
  server_name: string | null;
  max_players: number | string | null;
  view_distance: number | string | null;
  applies?: string;
}

/** GET /api/minecraft. Start/Stop/Restart act on the game server inside the container, so
 *  a stopped server is still a `server` (state "stopped"). A null or down `container` is a
 *  deploy-level problem; `server_error` is set when the container runs but its wrapper is
 *  unreachable. */
export interface MinecraftStatus {
  container: { state: string; health: string | null; started_at: string | null } | null;
  server: MinecraftServer | null;
  server_error: string | null;
}

export interface MinecraftNotes {
  version: string;
  title: string;
  url: string;
  /** ISO timestamp. */
  published_at: string;
  /** Mojang's own bullets, verbatim, at most four. */
  lines: string[];
}

/** GET /api/minecraft/version. `notes` is about `latest` when an update is available,
 *  otherwise `running`; null means Mojang hasn't published the article yet. */
export interface MinecraftVersion {
  running: string | null;
  latest: string | null;
  update_available: boolean;
  checked_at: number | null;
  check_error: string | null;
  notes: MinecraftNotes | null;
  notes_fallback_url: string;
}

export interface MinecraftPlayer {
  xuid: string;
  gamertag: string;
  online: boolean;
  session_started_at: number | null;
  /** Includes the live session. */
  total_seconds: number;
  /** Includes the live session. */
  sessions: number;
  first_seen: number;
  /** "Now" for an online player. */
  last_seen: number;
}

/** A player's goal (`app.mc_goals`, plan §M24). Look-only: players change goals by asking
 *  Dave in game. `world` is the world folder it's for (a goal from before goals recorded one
 *  reads as the loaded world's); `loaded` is null when the server couldn't say. */
export interface MinecraftGoal {
  id: string;
  title: string;
  notes: string;
  status: "open" | "done" | "abandoned";
  world: string | null;
  world_name: string | null;
  loaded: boolean | null;
  /** Counts an item: both set, or neither. */
  item: string | null;
  item_count: number | null;
  created_at: number;
  finished_at: number | null;
}

/** One line of a player's journal (`app.mc_goal_log`): `player` is what they typed in game. */
export interface MinecraftJournalEntry {
  id: string;
  goal_id: string | null;
  at: number;
  text: string;
  source: "player" | "dave" | "owner" | "auto";
}

export interface MinecraftPlayerGoals {
  xuid: string;
  gamertag: string;
  goals: MinecraftGoal[];
  /** Newest first, the latest few per goal (and for no goal). */
  journal: MinecraftJournalEntry[];
}

export interface MinecraftGoals {
  /** The loaded world's folder; null when the server couldn't say. */
  world: string | null;
  players: MinecraftPlayerGoals[];
}

/** One chest source: the containers within 48 blocks of one saved place. */
export interface MinecraftGoalChests {
  place: string;
  count: number;
  /** Blocks from where the player stands; null when they're off, or in another dimension. */
  distance: number | null;
  /** In game this place would take a deep scan (one per check, for all far places). */
  far: boolean;
}

/** One open counted goal, counted now by the app (never a deep scan). */
export interface MinecraftGoalCount {
  id: string;
  world: string | null;
  world_name: string | null;
  loaded: boolean;
  item: string;
  need: number;
  /** null when nothing could be counted. */
  have: number | null;
  carried: number | null;
  carried_why: "offline" | "not_loaded" | "failed" | null;
  /** Shulker boxes carried: what's inside isn't counted. */
  boxes: number;
  chests: MinecraftGoalChests[];
  /** The containers within 48 blocks of where the player stands; null when that isn't known. */
  here: number | null;
  chests_why: "no_places" | "no_world" | "failed" | null;
  detail: string | null;
  age_s: number | null;
  as_of: number | null;
  flush: string | null;
}

export interface MinecraftGoalProgress {
  xuid: string;
  online: boolean;
  goals: MinecraftGoalCount[];
}

export interface MinecraftPlayers {
  players: MinecraftPlayer[];
  /** False until the companion add-on feeds lifetime stats. */
  stats_available: boolean;
}

/** POST /api/minecraft/start | /restart. With auto-update on and an update waiting, the act
 *  runs the backed-up update first and returns it; `deferred` means the container is still
 *  booting and will start the server on its own. */
export interface MinecraftLifecycleResult {
  action: string;
  update?: MinecraftUpdate;
  deferred?: boolean;
}

/** POST /api/minecraft/update: the update now running, or "current" when there's nothing
 *  newer to install. */
export type MinecraftUpdateStarted = MinecraftUpdate | { state: "current"; running: string };

/** One host setting the app depends on, and whether that dependency currently holds.
 *  Mirrors `jbrain.host_settings.HostSetting`. */
export interface HostSetting {
  key: string;
  current: string;
  expected: string;
  ok: boolean;
  /** What breaks when it is wrong — the reason the row is worth showing. */
  impact: string;
  /** What the owner has to do about it. Empty when there is nothing to do. */
  remedy: string;
  /** Applying it needs a shell the owner does not have, so no button will help. */
  needs_host: boolean;
}

/** One finding of the read-only box health check (supervisor.box_health): something this
 *  boot's kernel log or the GPU's sensors say is wrong, with the lines that show it. */
export interface HealthFinding {
  id: string;
  /** A note is worth knowing but asks for nothing, so it is not counted as an issue. */
  severity: "warning" | "critical" | "note";
  title: string;
  advice: string;
  evidence: string[];
}

export interface BoxHealth {
  findings: HealthFinding[];
  /** False when the kernel log could not be read, so its rules did not run. */
  log_read: boolean;
  /** Seconds since boot of the oldest kernel message still held, or null. */
  log_reaches_s: number | null;
}

export interface HostSettings {
  settings: HostSetting[];
  ok: boolean;
  needs_host: string[];
  /** Absent from an older api; null when the supervisor could not run the check. */
  health?: BoxHealth | null;
}

export interface OpsMetrics {
  mem_total_bytes: number;
  mem_available_bytes: number;
  swap_total_bytes: number;
  swap_free_bytes: number;
  disk_total_bytes: number;
  disk_free_bytes: number;
  load_1m: number;
  load_5m: number;
  load_15m: number;
  uptime_seconds: number;
  /** iGPU/dGPU utilization 0-100, or null when the host exposes no GPU telemetry. */
  gpu_busy_percent: number | null;
  /** Whole-box CPU busy 0-100 across every hardware thread, over a short window; and
   * the thread count. Absent from an older supervisor; null when unreadable. */
  cpu_busy_percent?: number | null;
  cpu_threads?: number | null;
  /** Fan speeds in RPM keyed by sensor label, or null when the host exposes no fan telemetry. */
  fan_rpm: Record<string, number> | null;
  /** APU/SoC package power in watts (amdgpu power1_average), or null when absent. */
  apu_power_w: number | null;
  /** Chip temperatures in °C: "GPU" (amdgpu edge), "CPU" (the hottest core die, else Tdie)
   * and "CPU Tctl", which is recorded but not shown: on this chip it reads its 98 °C limit at
   * idle. Absent from an older supervisor; null when the host exposes no sensor. */
  temps_c?: { GPU?: number; CPU?: number; "CPU Tctl"?: number } | null;
  /** iGPU unified-memory usage (bytes): GTT is the bulk of a loaded model's device
   * footprint, which no process RSS shows. null off AMD / when /sys isn't exposed. */
  gpu_mem: {
    gtt_used_bytes: number;
    gtt_total_bytes: number;
    vram_used_bytes: number;
    vram_total_bytes: number;
  } | null;
  /** Curated /proc/meminfo lines (bytes) — Cached/Buffers/Shmem/… — so the memory
   * breakdown can name the reclaimable cache the "used" total folds in. null when
   * meminfo is unreadable. Keys are the raw meminfo labels. */
  mem_breakdown: Record<string, number> | null;
  containers: { service: string; mem_bytes: number }[];
  /** Per-process RSS (via the supervisor's `docker top`), biggest first — the raw
   * breakdown behind each container, e.g. the engine's own server process
   * beside its proxy. Empty when the supervisor predates /processes. */
  processes: { service: string; pid: number; rss_bytes: number; command: string }[];
  db: {
    db_size_bytes: number;
    note_count: number;
    attachment_count: number;
    attachment_bytes: number;
  } | null;
  blobs: { file_count: number; total_bytes: number } | null;
}

/** The history-graph windows the Ops screen offers (mirror of the backend's set). */
export type MetricRange = "6h" | "24h" | "2d" | "7d" | "30d" | "90d" | "1y";

/** One downsampled bucket. mem/swap/disk are *used* bytes alongside their totals;
 * any field is null when the host didn't report it (e.g. no GPU/fans). The `_max`
 * fields carry the bucket's peak (the line is the average) so a spike shorter than
 * a bucket still shows as the chart's peak band rather than being averaged away. */
export interface MetricPoint {
  t: string;
  load_1m: number | null;
  load_1m_max: number | null;
  load_5m: number | null;
  load_15m: number | null;
  mem_used_bytes: number | null;
  mem_used_max_bytes: number | null;
  mem_total_bytes: number | null;
  /** Page cache, already inside `mem_used_bytes`; null for a bucket from before it was kept. */
  mem_cached_bytes: number | null;
  /** The bucket's peak of used memory outside the page cache. */
  mem_in_use_max_bytes: number | null;
  swap_used_bytes: number | null;
  disk_used_bytes: number | null;
  disk_used_max_bytes: number | null;
  disk_total_bytes: number | null;
  gpu_busy_percent: number | null;
  gpu_busy_max: number | null;
  fan_rpm_max: number | null;
  power_w: number | null;
  power_w_max: number | null;
  /** Network + disk throughput in bytes/sec — the bucket PEAK (max), so spikes
   * survive downsampling. null before the first post-restart sample has a prior
   * counter to diff (or when the host didn't report a counter). */
  net_rx_bps: number | null;
  net_tx_bps: number | null;
  disk_read_bps: number | null;
  disk_write_bps: number | null;
  /** Chip temperatures in °C, bucket mean and peak; absent from an older server, null
   * before the box kept them or without the sensor. */
  gpu_temp_c?: number | null;
  gpu_temp_max_c?: number | null;
  cpu_temp_c?: number | null;
  cpu_temp_max_c?: number | null;
}

export interface MetricsHistory {
  /** Which tier was read: 5 s samples up to two days, the minute rollup up to thirty, then
   *  the hourly one. `step_seconds` is how wide each returned bucket is. */
  resolution: "raw" | "minute" | "hourly";
  step_seconds: number;
  since: string;
  until: string;
  points: MetricPoint[];
}

/** GET /api/ops/updates: the box, the phone app and the watch app, each with its switch for
 *  updating by itself (backend box_updates.py), and the phone keyboard, which the phone app
 *  installs and so goes with the phone's switch. */
export type UpdateTarget = "server" | "phone" | "watch";
export interface BoxUpdates {
  /** `behind`: commits on main the box doesn't run yet, null when GitHub couldn't say. */
  /** `describe`: `git describe` of the running build; `built`: when it was built. */
  server: { sha: string; describe: string; built: string; behind: number | null; auto: boolean };
  /** `version`: the build the box offers, null before an update has made one; `running`: what
   *  the app last said it runs, null before it has. */
  phone: { version: number | null; running: number | null; auto: boolean };
  watch: { version: number | null; running: number | null; auto: boolean };
  /** `auto` is the phone's switch: it has none of its own. */
  keyboard: { version: number | null; running: number | null; auto: boolean };
  /** An Update now in the last day: the apps install what they find, switches aside. */
  wanted: boolean;
}

export interface UpdateStatus {
  state: "none" | "running" | "exited";
  exit_code: number | null;
  log_tail: string;
  // The system update's status alone carries these (an older supervisor omits them).
  started_at?: string | null;
  finished_at?: string | null;
}

export interface ImageProvisionStatus extends UpdateStatus {
  /** What the run was for: "" the whole set, "download <id>" or "remove <id>" one model. */
  target?: string | null;
}

/** Whether this connection may restore a backup; if not, the box's address at home and the
 * address the box sees this connection come from. */
export interface ImportAllowed {
  allowed: boolean;
  home_url: string;
  seen_as: string;
}

export interface ExportStatus extends UpdateStatus {
  /** Set only once the export one-shot has exited cleanly. */
  filename: string | null;
}

export interface AttachmentOut {
  id: string;
  filename: string;
  media_type: string;
  size_bytes: number;
  /** True once the vision pipeline cached OCR/caption text for this file. */
  has_extracts: boolean;
  /** True once a non-empty description is cached (full image analysis). */
  has_description: boolean;
}

/** One vision-cache row, served lazily for the manifest expansion. */
export interface AttachmentExtract {
  kind: string;
  text: string;
  tool: string;
  confidence: number | null;
  created_at: string;
  /** Per-word transcript breakdown ({text, start_ms, end_ms, confidence}), for the
   * karaoke transcript card. Present on transcript rows only; null otherwise. */
  words: { text: string; start_ms: number; end_ms: number; confidence: number }[] | null;
}

// The box's dictation engines (`api/dictate.py`): Parakeet TDT hears each phrase once it ends;
// Parakeet Unified shows the words while they are said (docs/plans/LIVE_DICTATION_PLAN.md).
export type DictationEngineId = "parakeet" | "parakeet-unified";

export interface DictationEngine {
  id: DictationEngineId;
  label: string;
  live: boolean;
  available: boolean;
  loaded: boolean;
  disk_gb: number;
}

export interface DictationEngines {
  active: DictationEngineId;
  engines: DictationEngine[];
}

/** One of the owner's own themes as the box stores it (api/themes.py): twelve colors keyed
 *  by token name. The phone checks the shape again before it paints one (theme.ts). */
export interface ThemeOut {
  id: string;
  name: string;
  colors: Record<string, string>;
  background?: {
    dim: number;
    idea: string;
    count: number;
    nightly: boolean;
    size?: { w: number; h: number };
    images: string[];
    next?: number;
    vary?: "color" | "time" | "season" | "look" | "none";
    palette?: "wheel" | "theme";
  };
}

/** One picture's place in a series: what changes in it, and its swatch's hue (none for a
 *  look, which has no color of its own). */
export interface ThemeSeriesTake {
  label: string;
  hue: number | null;
}

/** A set of background pictures being made on the box (api/themes.py). */
export interface ThemeBackgroundJob {
  id: string;
  theme_id: string;
  count: number;
  made: number;
  failed: number;
  state: "waiting" | "making" | "done" | "failed";
  error: string;
  nightly: boolean;
}

export interface ThemeBackgroundJobs {
  /** Whether this box has an image model to make pictures with. */
  available: boolean;
  jobs: ThemeBackgroundJob[];
}

/** Server-synced user settings (extensible object). */
export interface AppSettings {
  // The owner's IANA display timezone (e.g. "America/New_York"), or null when
  // unset. Server-rendered times (the agent's appointment prose) localize to it
  // so they match the cards the client localizes to the browser zone.
  owner_timezone: string | null;
  /** The owner's amateur callsign, upper-cased, or null when unset. It is what makes
   * "my traffic" mean anything in an APRS log that is mostly other people. A filter,
   * never an identity — a callsign is plain bytes on the air and forges trivially. */
  owner_callsign: string | null;
  /** The owner's own Minecraft gamertag, or null when unset. A new Minecraft_Dave chat
   * starts out about this player; the chat can still switch to anyone else. */
  minecraft_gamertag: string | null;
  // Stream real prompt/answer text to the on-box wall display (:8800). OFF by
  // default — it puts owner text on the unauthenticated display, so only turn it on
  // for a display bound to the box's own monitor / localhost.
  brain_llm_stream: boolean;
  // A talking GrowBot creature pauses the box's background model work. ON by default; an
  // older server omits it.
  growbot_priority?: boolean;
  /** Jerv's plans approve themselves as they are saved. */
  plans_auto_approve?: boolean;
  /** How long a new chat is kept after its last message (null: forever), and what then. An
   * older server omits both, which reads as forever. */
  chat_retention_days?: number | null;
  chat_retention_action?: RetentionAction;
  // Read the streamed wall-display turns aloud (Kokoro TTS on the box). OFF by
  // default — the runtime companion to brain_llm_stream, same localhost-only caveat.
  brain_read_aloud: boolean;
  // The Kokoro voice id the read-aloud speaks answers in — a voice id from
  // brainVoices() (e.g. "kokoro-af_heart"). The in-chat read-aloud renders each turn
  // on the box in this voice.
  brain_answer_voice: string;
  // The voice a video's narration speaks in, apart from read-aloud; "" follows
  // brain_answer_voice. A puppet's lines are always its own voice.
  video_narrator_voice: string;
  // Which engine the read-aloud renders with: "piper" (a legacy marker meaning on-box
  // Kokoro, falls back to the device's native voice when the box is unreachable) or
  // "native" (always the browser's own Web Speech voice).
  brain_read_aloud_engine: "piper" | "native";
  // Read-aloud voice effects (applied to the PWA read-aloud AND the wall display). speed is
  // Kokoro's native rate (0.5–2.0×); pitch (semitones, ±12) + chorus + robot are post-render
  // ffmpeg effects on the box (a native-voice read maps speed/pitch onto the Web Speech utterance).
  // Defaults are no-ops (1.0× / 0 / off).
  brain_answer_speed: number;
  brain_answer_pitch: number;
  brain_answer_chorus: boolean;
  brain_answer_robot: boolean;
  /** Whether an update, about once a week, rebuilds the box's images on freshly pulled base
   *  images so OS security fixes reach it. ON by default. */
  base_image_refresh: boolean;
  /** The owner's chat compaction levels in tokens (suggest Compact now, compact by itself);
   *  null is the window's default, and 0 sent puts it back. Absent from an older server. */
  llm_compact_suggest_tokens?: number | null;
  llm_compact_force_tokens?: number | null;
  // The owner's read-aloud respelling map {word: "say it like"} — the api applies it as
  // a whole-word substitution before a clip renders. Empty by default.
  pronunciation_lexicon: Record<string, string>;
  /** Each voice's own sound by voice id ("native" for the phone's voice; a Qwen3 voice by its
   *  GPU id, shared by both chips). A voice not listed speaks with the default sound. The voice
   *  reading to you always matches the brain_answer_* sound above. Absent from an older box. */
  voice_sounds?: Record<string, VoiceSound>;
}

/** How one voice sounds wherever it speaks (Voice → the deck). */
export interface VoiceSound {
  speed: number;
  pitch: number;
  chorus: boolean;
  robot: boolean;
}

/** A settings save. `voice_sounds` merges: a sound sets that voice's, null resets it. */
export type SettingsPatch = Partial<Omit<AppSettings, "voice_sounds">> & {
  voice_sounds?: Record<string, VoiceSound | null>;
};

/** The on-box read-aloud engine's health (GET /api/brain/tts/health), driving the
 * Pronunciations panel's voice-engine chip. `g2p` is the grapheme-to-phoneme backend
 * the box resolved: "misaki" (best), "espeak" (degraded — respellings still apply,
 * quality limited), or "unavailable". The endpoint 503s when the box is unreachable,
 * so the client falls back to the all-off shape and the panel hides its chip. */
/** One of the owner's cloned voices: `voice` and `voice_npu` are the ids read-aloud takes. */
export interface VoiceClone {
  id: string;
  name: string;
  transcript: string;
  seconds: number;
  created_at: string;
  voice: string;
  voice_npu: string;
}

export interface BrainTtsHealth {
  kokoro_available: boolean;
  g2p: "misaki" | "espeak" | "unavailable";
  lexicon_entries: number;
  voice_count: number;
}

/** The read-only appointments ICS feed: enabled state + the URL token (owner-only). */
export interface FeedConfig {
  enabled: boolean;
  token: string | null;
}

/** The archivist's Gmail connection (GET /api/settings/gmail). Booleans only — the
 * secret/refresh token are stored server-side and never returned. */
export interface GmailSettings {
  client_id_set: boolean;
  client_secret_set: boolean;
  refresh_token_set: boolean;
  connected: boolean;
}

/** Partial credential write — omit a field to leave it unchanged. The refresh token is
 * minted only by Connect. */
export interface GmailCredsPatch {
  client_id?: string;
  client_secret?: string;
}

/** Result of POST /api/settings/gmail/test — did the saved credentials work. */
export interface GmailTestResult {
  ok: boolean;
  detail: string;
}

/** The hosted Tavily Extract tier (GET /api/settings/tavily). The API key is stored
 * server-side and NEVER returned — only whether one is present. `wired` = the tier
 * exists on this box; `effective` = it would actually run (wired AND enabled AND keyed). */
export interface TavilySettings {
  enabled: boolean;
  key_set: boolean;
  wired: boolean;
  effective: boolean;
  /** The key's last observed health: `ok`, `quota` (plan credits spent), `rate_limited` or
   * `key_rejected`. `health_since` (ISO) is when it began, `health_detail` why. */
  health: "ok" | "quota" | "rate_limited" | "key_rejected";
  health_since: string;
  health_detail: string;
  /** This billing cycle's credits as Tavily counts them (its own `/usage`); null with no key
   * or when it could not be read, `usage_error` saying why. `limit` null = unlimited. */
  usage: TavilyUsage | null;
  usage_error: string;
}

export interface TavilyUsage {
  used: number;
  limit: number | null;
  plan: string;
  paygo_used: number;
  paygo_limit: number | null;
  read_at: string;
}

/** Partial Tavily write — omit a field to leave it unchanged. Send a non-empty `api_key`
 * to set the key; `clear_key` removes the stored key (reverting to the env fallback). */
export interface TavilyPatch {
  enabled?: boolean;
  api_key?: string;
  clear_key?: boolean;
}

/** Result of POST /api/settings/tavily/test — did the live Tavily tier read a page. */
export interface TavilyTestResult {
  ok: boolean;
  detail: string;
}

/** A LAN camera as Device settings → Cameras shows it (GET /api/settings/cameras). Its password is
 * stored server-side and NEVER returned — only whether one is set. */
export interface CameraSetting {
  id: string;
  name: string;
  host: string;
  user: string;
  has_password: boolean;
}

/** One camera in a save (PUT /api/settings/cameras). `id` names a saved camera; leaving
 * `password` out or blank keeps that camera's saved password. */
export interface CameraInput {
  id?: string;
  name: string;
  host: string;
  user: string;
  password?: string;
}

/** POST /api/settings/cameras/test: did a still and the motor position come back. `image` is a
 * data: URL thumbnail when a still did. */
export interface CameraTestResult {
  ok: boolean;
  detail: string;
  image: string | null;
  pan_pct: number | null;
  tilt_pct: number | null;
}

/** One camera on the wall (GET /api/cameras): whether it answered a short probe, and where it
 * points in percent of its travel. `view` is the saved view it sits at; `watch_view` is the one
 * marked as its watch view. */
export interface CameraStatus {
  id: string;
  name: string;
  online: boolean;
  /** The camera's error when it did not answer. */
  detail: string;
  pan_pct: number | null;
  tilt_pct: number | null;
  view: string | null;
  watch_view: string | null;
}

/** One camera in a chat's Settings tab (GET /api/cameras/chat/{id}, DOOR_TALK_PLAN.md A1b). */
export interface ChatCamera {
  id: string;
  name: string;
  /** Stills and moves without asking in this chat. */
  on: boolean;
  /** A task run's window (epoch seconds); null: on until switched off. */
  until: number | null;
  /** This chat holds the microphone and speaker until then (epoch seconds). */
  talk_until: number | null;
  /** Another chat holds them now. */
  talk_elsewhere: boolean;
}

export interface ChatCameras {
  cameras: ChatCamera[];
  /** Whether this box can hear and speak through a camera at all. */
  audio: boolean;
}

/** One TV in a chat's Settings tab (GET /api/cast/chat/{id}): whether Jerv casts to it here
 * without a card. */
export interface ChatTv {
  id: string;
  name: string;
  /** Casts without a card here: always, or until `until`. */
  on: boolean;
  /** Switched on in this chat's Settings, with no end. */
  always: boolean;
  /** A card's "This chat" or a task run's window (epoch seconds); null with none. */
  until: number | null;
}

export interface ChatTvs {
  /** Every TV, those added later included. */
  all: boolean;
  tvs: ChatTv[];
  /** False when the box couldn't read its TVs: `tvs` is then only those already on. */
  reachable: boolean;
}

/** A camera live on TVs (GET /api/cameras/live-casts, LAN_CAMERAS_PLAN.md W3d): the TVs that
 * took it and when the box takes it down. */
export interface CameraLiveCast {
  notice_id: string;
  camera_id: string;
  camera_name: string;
  sender: string;
  until: string;
  tvs: { tv_id: string; name: string; outcome: string; why: string }[];
}

/** POST /api/cameras/{id}/cast-live and .../extend: how each TV took it, and what is live now
 * (null when no TV took it). */
export interface CameraLiveResult {
  notice_id: string;
  tvs: { tv_id: string; name: string; outcome: string; why: string }[];
  live: CameraLiveCast | null;
}

export type CameraMoveAction = "nudge" | "goto" | "home" | "where" | "view";
export type CameraDirection = "left" | "right" | "up" | "down";

/** POST /api/cameras/{id}/move. */
export interface CameraMoveIn {
  action: CameraMoveAction;
  direction?: CameraDirection;
  amount_pct?: number;
  pan_pct?: number;
  tilt_pct?: number;
  view?: string;
}

/** Where a move left the camera. `ok` false with a reason (at an end, no such view) is an
 * answer, not an error: the camera did not move. */
export interface CameraPosition {
  ok: boolean;
  detail: string;
  pan_pct: number | null;
  tilt_pct: number | null;
  view: string | null;
}

export interface CameraView {
  id: string;
  camera_id: string;
  name: string;
  pan_pct: number;
  tilt_pct: number;
  is_watch: boolean;
}

/** A view to save: with neither pan nor tilt, where the camera points now. */
export interface CameraViewIn {
  name: string;
  pan_pct?: number;
  tilt_pct?: number;
  watch?: boolean;
}

export interface CameraViewPatch {
  name?: string;
  pan_pct?: number;
  tilt_pct?: number;
  watch?: boolean;
}

/** One look or move from the camera activity log (GET /api/cameras/activity), newest first.
 * `actor` is jerv in a chat, a scheduled task's run, or the owner in the PWA. */
export interface CameraActivity {
  id: string;
  camera_id: string;
  camera_name: string;
  kind: "look" | "move" | string;
  action: string;
  actor: "jerv" | "task" | "owner" | string;
  session_id: string | null;
  session_title: string | null;
  task_id: string | null;
  task_name: string | null;
  from_pan: number | null;
  from_tilt: number | null;
  to_pan: number | null;
  to_tilt: number | null;
  view_name: string | null;
  image_id: string | null;
  ok: boolean;
  detail: string;
  created_at: string;
}

// Motion detection (docs/plans/LAN_CAMERAS_PLAN.md W3b): the shapes of
// backend/src/jbrain/cameras/motion_rules.py and api/camera_motion.py. Zones are percent of
// the picture (0-100, y down), drawn on the camera's watch view.
export type ObjectClass =
  | "person"
  | "vehicle"
  | "animal"
  | "package"
  | "motion"
  // What the camera's microphone hears (DOOR_TALK_PLAN.md A2): a watch zone only, no dwell.
  | "knock"
  | "doorbell"
  | "speech";
/** What a watch zone does with a hit: wake jerv with the still, tell the phone straight
 *  away, or only log it. */
export type MotionAction = "wake_jerv" | "notify" | "log";
export type QuietMode = "jerv_decides" | "log_only" | "as_usual";
export type ZoneKind = "watch" | "ignore";
export type MotionOutcome = "dropped" | "logged" | "notify" | "wake";

/** A daily window, `HH:MM` to `HH:MM`; an end before the start runs past midnight. */
export interface MotionHours {
  start: string;
  end: string;
}

export interface WatchRule {
  classes: ObjectClass[];
  min_dwell_s: number;
  hours: MotionHours | null;
  action: MotionAction;
  /** The door agent may answer an alert from this zone, on a camera whose `answer_door` is
   *  on (DOOR_TALK_PLAN.md A3b). Absent from an older box. */
  answer?: boolean;
}

/** Null classes drop everything in the zone. */
export interface IgnoreRule {
  classes: ObjectClass[] | null;
}

/** Package drop-offs at the door (W3g): off until switched on. `view_id` null is the watch
 *  view; `zone_id` null is every watch zone on it. */
export interface PackageRule {
  enabled: boolean;
  view_id: string | null;
  zone_id: string | null;
  gone_after_s: number;
  still_out_after_h: number | null;
  tell_taken: boolean;
}

/** A pan/tilt camera following what it sees from its watch view, then going back
 *  (LAN_CAMERAS_PLAN.md W3h). Off until switched on. */
export type FollowClass = "person" | "vehicle" | "animal";
export interface FollowRule {
  enabled: boolean;
  classes: FollowClass[];
  /** smooth: small moves keep it centered; views: a jump to the nearest saved view. */
  mode: "smooth" | "views";
  max_follow_s: number;
  /** Nothing followed seen for this long: back to the watch view. */
  return_after_s: number;
  move_every_s: number;
  settle_s: number;
  slow_move_s: number;
  dead_zone_pct: number;
  fov_pan_pct: number;
  fov_tilt_pct: number;
}

/** The camera's follow now: how it follows (views once its moves proved too slow) and why. */
export interface FollowStatus {
  following: boolean;
  mode: "smooth" | "views";
  note: string;
}

export interface DetectionSettings {
  enabled: boolean;
  sensitivity: number;
  /** Ask the box's object model what moved; off, motion is plain "motion". */
  detector: boolean;
  quiet_hours: MotionHours | null;
  quiet_mode: QuietMode;
  repeat_s: number;
  daily_wake_cap: number;
  retention_days: number;
  keep_dropped_stills: boolean;
  history_days: number;
  return_after_s: number | null;
  packages: PackageRule;
  /** A person in a watch zone casts this camera live to `cast_tvs`, with no card (W3e). */
  cast_live: boolean;
  cast_tvs: string[];
  /** Hear knocks, the doorbell and speech at the door (DOOR_TALK_PLAN.md A2). Keeps nothing. */
  listen?: boolean;
  /** The door agent answers an alert from a zone that asks it to, after `answer_wait_s`. */
  answer_door?: boolean;
  answer_wait_s?: number;
  /** Absent from an older box. */
  follow?: FollowRule;
}

/** What the front-door screen opens on (GET /api/cameras/{id}/door, DOOR_TALK_PLAN.md A4). */
export interface DoorState {
  /** The door agent will answer an alert unless the owner chooses first. */
  waiting: boolean;
  /** Seconds until it does; null with nothing waiting. */
  answers_in_s: number | null;
  /** The conversation running on the camera now. */
  talk_id: string | null;
}

export interface DoorLine {
  /** "visitor", "jerv" or "owner". */
  who: string;
  text: string;
}

export interface DoorTalk {
  id: string;
  camera_id: string;
  camera_name: string;
  event_id: string | null;
  started_by: string;
  live: boolean;
  /** The owner is talking themselves. */
  taken_over: boolean;
  end_reason: string;
  summary: string;
  lines: DoorLine[];
  /** Seconds of recording, once it has ended with one. */
  audio_s: number | null;
  created_at: string;
  ended_at: string | null;
}

export interface MotionSettingsOut {
  camera_id: string;
  settings: DetectionSettings;
  has_webhook: boolean;
  /** Whether the object model answered its last call; null before the first. */
  detector_ready: boolean | null;
  /** Whether the box reads the cameras' streams (the camaudio relay is set up): a package
   *  visit's before still comes only from the stream. Absent from an older box. */
  stream_ready?: boolean;
  /** Null on a box with no follow; absent from an older one. */
  follow?: FollowStatus | null;
}

/** One visit to a camera's door (GET /api/cameras/motion/packages/{id}): visit, pending,
 *  running, left, taken, none, skipped or failed; `reason` says why one was skipped. */
export interface PackageVisit {
  id: string;
  camera_id: string;
  camera_name: string;
  view_id: string | null;
  state: string;
  reason: string;
  before_image_id: string | null;
  after_image_id: string | null;
  box: MotionBox | null;
  started_at: string;
  last_seen_at: string;
  checked_at: string | null;
  told_at: string | null;
  reminded_at: string | null;
  closed_at: string | null;
  alert_session_id: string | null;
  jerv_said: string;
  created_at: string;
}

/** The webhook's token, shown this once: the box keeps only its hash. */
export interface MotionWebhookToken {
  token: string;
  path: string;
}

export interface CameraZone {
  id: string;
  camera_id: string;
  view_id: string;
  name: string;
  kind: ZoneKind;
  points: [number, number][];
  rule: WatchRule | IgnoreRule;
}

export interface CameraZones {
  /** The view the zones are drawn on; null when the camera has no watch view yet. */
  view_id: string | null;
  zones: CameraZone[];
}

export interface CameraZoneIn {
  name: string;
  kind: ZoneKind;
  points: [number, number][];
  rule?: Partial<WatchRule> | IgnoreRule;
  view_id?: string;
}

export interface CameraZonePatch {
  name?: string;
  points?: [number, number][];
  rule?: Partial<WatchRule> | IgnoreRule;
}

/** A box in percent of the picture: left, top, width, height. */
export interface MotionBox {
  x: number;
  y: number;
  w: number;
  h: number;
}

/** One motion event (GET /api/cameras/motion/events), newest first. `reason` says why it was
 *  dropped or only logged; `alert_state` is a woken jerv's progress (pending, running, sent,
 *  quiet, expired, failed) or "sent" for a zone that told the phone. */
export interface MotionEvent {
  id: string;
  camera_id: string;
  camera_name: string;
  source: string;
  outcome: MotionOutcome;
  reason: string;
  zone_id: string | null;
  zone_name: string | null;
  classes: string[];
  confidence: number | null;
  box: MotionBox | null;
  quiet: boolean;
  image_id: string | null;
  alert_state: string | null;
  alert_session_id: string | null;
  jerv_said: string;
  created_at: string;
}

export interface MotionDay {
  day: string;
  motion: number;
  dropped: number;
  logged: number;
  notify: number;
  wake: number;
  /** Why motion was dropped, or an alert only logged: reason → count. */
  reasons: Record<string, number>;
}

export interface MotionCounts {
  timezone: string;
  /** Oldest first; today last. A day with no motion is left out. */
  days: MotionDay[];
}

/** The Brave Search tier (GET /api/settings/brave) — web_search's metered middle tier. The API
 * key is stored server-side and NEVER returned; `key_source` says whether the stored key or the
 * env fallback is in use. `effective` = a search would reach Brave now (wired, enabled, keyed and
 * under this month's budget). Usage is counted per UTC calendar month (`month`, "YYYY-MM"). */
export interface BraveSettings {
  enabled: boolean;
  key_present: boolean;
  key_source: "stored" | "env" | "none";
  wired: boolean;
  effective: boolean;
  /** What the server learned from Brave itself: the key was refused, or the plan's credit ran
   * out this month. "" = neither. */
  blocked: "" | "key_rejected" | "credit_spent";
  budget: number;
  used_this_month: number;
  month: string;
  /** The last key/credit failure Brave reported ("" = none since the last success). */
  last_error: string;
  last_error_at: string;
}

/** Partial Brave write — omit a field to leave it unchanged. A non-empty `api_key` sets the key;
 * `""` removes the stored key (reverting to the env fallback). */
export interface BravePatch {
  enabled?: boolean;
  api_key?: string;
  monthly_budget?: number;
}

/** The Reddit Data API key (GET /api/settings/reddit): the owner's own approved app. The
 * secret never comes back; `configured` = both halves are set, so Reddit URLs read via the API. */
export interface RedditSettings {
  client_id: string;
  secret_present: boolean;
  configured: boolean;
}

/** Partial Reddit write: omit a field to leave it; "" clears it. */
export interface RedditPatch {
  client_id?: string;
  secret?: string;
}

/** The Tile (Life360) sign-in and the Tiles it linked (GET /api/settings/tiles). The
 * password and each Tile's key never come back; `email` shows which account is linked. */
export interface TileSettings {
  email: string;
  password_present: boolean;
  linked: boolean;
  /** `id` is absent from a box older than the Ring button. */
  tiles: { id?: string; name: string; archetype: string }[];
}

/** POST /api/tile-trackers/{id}/ring: what ringing one Tile from the box came to. */
export interface TileRingResult {
  status: "rang" | "not_heard" | "busy" | "limited" | "no_radio" | "failed";
  message: string;
}

/** Result of POST /api/settings/reddit/test: a token fetched and one post read. */
export interface RedditTestResult {
  ok: boolean;
  detail: string;
}

/** Result of POST /api/settings/brave/test — one real (counted) query. */
export interface BraveTestResult {
  ok: boolean;
  hits: number;
  detail: string;
}

/** jmolt's Moltbook account + operating switches (GET /api/settings/moltbook). The bearer
 * key is stored server-side and NEVER returned — only whether one is set. `autonomy` is
 * the queue-vs-auto switch (default off); `killed` is the global pause; `disclosure` is
 * the fixed honest bio header. */
export interface MoltbookSettings {
  key_set: boolean;
  handle: string;
  autonomy: boolean;
  killed: boolean;
  disclosure: string;
  /** The integrity watcher's last-observed account state: "ok" | "suspended" |
   * "moderated" | "tamper" — surfaced so the panel can show why writing paused. */
  account_state: string;
  /** Consecutive verification-failure streak (M11); at the limit all writes stop. */
  verify_fail_streak: number;
  /** Whether the nightly run fires, independent of the global pause. */
  night_enabled: boolean;
  /** The owner-local hour (0–23) the nightly run wakes. */
  night_hour: number;
  /** The owner's advisory note TO jmolt — free text injected (fenced, as trusted-owner
   * DATA) into the first sitting of the next night. Advisory, not command. "" when unset. */
  advisory_note: string;
  /** Computed schedule/drip status (all derived server-side). ISO strings, or null. */
  night_next_run: string | null;
  night_last_run: string | null;
  night_running_until: string | null;
  drip_last_swept: string | null;
  // The last scheduled night did not happen (C4). The pill read healthy either way: the
  // last-run row was plain text and nothing compared it against the schedule, so a night
  // that crashed in preflight or never fired looked identical to a successful one.
  night_missed: boolean;
  // ISO of the tamper watch's last completed pass, or null if it has NEVER run (C3). The
  // watch wrote state only on a transition, so silence proved nothing.
  integrity_last_pass: string | null;
}

/** One staged write in jmolt's review queue (GET /api/settings/moltbook/outbox). `payload`
 * is jmolt-authored / third-party content — render it as INERT TEXT only (M15), never as
 * HTML. */
export interface MoltbookOutboxItem {
  id: string;
  kind: string;
  status: string;
  publish_at: string | null;
  payload: Record<string, unknown>;
  error: string | null;
}

/** Partial Moltbook write — omit a field to leave it unchanged. `clear_key` disconnects
 * the account (reverts to the env fallback); `clear_streak` resets the verify-fail streak
 * so writing resumes after the owner has looked. */
export interface MoltbookPatch {
  autonomy?: boolean;
  killed?: boolean;
  disclosure?: string;
  clear_key?: boolean;
  clear_streak?: boolean;
  /** Toggle the nightly run (independent of the pause). */
  night_enabled?: boolean;
  /** Owner-local hour (0–23) the nightly run wakes. */
  night_hour?: number;
  /** The owner's advisory note to jmolt. Unlike `disclosure`, a blank string is meaningful
   * — it CLEARS the note. */
  advisory_note?: string;
}

/** Result of POST /api/settings/moltbook/register — non-secret claim material only (the
 * key is never returned). The owner opens `claim_url` to verify email + post the X
 * verification tweet that activates the account. */
export interface MoltbookRegisterResult {
  claim_url: string;
  verification_code: string;
  handle: string;
}

/** Live claim status from Moltbook (pending_claim | claimed | …). */
export interface MoltbookClaimStatus {
  status: string;
}

/** One of jmolt's nights (GET /api/settings/moltbook/nights) — a nightly session with its
 * run outcome. The date spine of the history browser. */
export interface MoltbookNight {
  session_id: string;
  title: string;
  at: string | null;
  status: string | null;
  stop_reason: string | null;
  /** Steps + cost are summed across the night's sittings; `sittings` counts them. */
  steps: number | null;
  cost_tokens: number | null;
  sittings: number;
}

/** One turn of a night's transcript. `content`/`reasoning` are jmolt-authored — render as
 * INERT TEXT only (M15), never HTML. */
export interface MoltbookTurn {
  role: string;
  content: string;
  reasoning: string;
  tools: unknown;
  at: string | null;
}

/** One entry of jmolt's action ledger — what it did and the third-party content it reacted
 * to. `target`/`reacted_to` are one hop from attacker text — render INERT (M15). */
export interface MoltbookAction {
  action: string;
  target: string | null;
  reacted_to: string | null;
  at: string | null;
  /** The ledger seq — pass the oldest loaded row's value back as `cursor` to page older. */
  seq: number;
}

/** A (family, kind) count over the action ledger — for the filter chips' honest totals,
 * independent of what the filtered list currently shows. */
export interface MoltbookActionStat {
  family: string;
  kind: string;
  count: number;
}

/** Server-side filters for the action ledger, so a busy night stays legible. */
export interface MoltbookActionQuery {
  family?: "stage" | "publish";
  kinds?: string[];
  sinceDays?: number;
  cursor?: number;
  limit?: number;
}

/** One row of jmolt's Activity feed (GET /api/settings/moltbook/activity) — sourced from the
 * OUTBOX, so it carries its own lifecycle `state` and a `link` to the item on moltbook.com,
 * neither of which the action ledger can provide. `verb`/`subject`/`body`/`error` are
 * jmolt-authored or third-party text — render INERT (M15). `link` is a server-built pinned
 * moltbook.com URL (never model text) — safe to use as an href as-is. */
export interface MoltbookActivity {
  id: string;
  /** Keyset cursor — pass the last loaded row's value back as `cursor` to page older. */
  seq: number;
  kind: string;
  /** The badge state: "published" | "scheduled" | "drafted" | "failed". */
  state: string;
  verb: string;
  subject: string;
  body: string | null;
  link: string | null;
  error: string | null;
  at: string | null;
}

/** A per-kind count over the full (non-discarded) activity set — for the filter chips' honest
 * totals, independent of the drafted/published segment currently selected. */
export interface MoltbookActivityStat {
  kind: string;
  count: number;
}

/** Server-side filters for the activity feed. */
export interface MoltbookActivityQuery {
  status?: "all" | "drafted" | "published";
  kinds?: string[];
  cursor?: number;
  limit?: number;
}

/** A scratchpad file (jmolt's notebook), listed with size + last-write time. */
export interface MoltbookScratchFile {
  filename: string;
  bytes: number;
  updated_at: string | null;
}

/** The current contents of one scratchpad file. `content` is jmolt-authored — render INERT
 * (M15). Null when the file does not exist. */
export interface MoltbookScratchContent {
  filename: string;
  content: string | null;
}

/** A prior version of a scratchpad file from the append-only archive (newest first). */
export interface MoltbookScratchVersion {
  filename: string;
  op: string;
  bytes: number;
  at: string | null;
  content: string;
}

/** One journal entry — jmolt's own line to its human, newest first. `content` is
 * jmolt-authored, one hop from forum text it may quote — render INERT (M15). */
export interface MoltbookJournalEntry {
  content: string;
  at: string | null;
}

// ----- Debug-console capability tokens (owner mints; an assistant uses) -----

export interface DebugToken {
  id: string;
  label: string;
  created_at: string;
  expires_at: string | null;
  last_used_at: string | null;
  revoked_at: string | null;
  suspended_at: string | null;
}

/** The mint response — `payload` (server URL + key) is shown exactly once. */
export interface DebugTokenMint {
  id: string;
  label: string;
  expires_at: string | null;
  payload: string;
}

// ----- Owner phones (Device settings → Phones & watch) -----

/** One owner phone. A new one is pending (`confirmed: false`) until the owner checks `words`
 *  against the phone and confirms it; until then it cannot reach the box. */
export interface OwnerApp {
  version: number;
  size: number;
  /** The owner's hold: the phone and watch apps leave this build for a tap on Update. */
  held?: boolean;
}

export interface OwnerDevice {
  id: string;
  label: string;
  enrolled_at: string;
  last_seen_at: string | null;
  last_ingress: string | null;
  revoked: boolean;
  confirmed: boolean;
  /** Waited too long to be confirmed: it can only be scanned again. */
  lapsed: boolean;
  words: string[];
  /** When the owner let it in, on the box's clock. */
  confirmed_at?: string | null;
}

/** The address share links start with; `env_url` is the box's setup default under it. */
export interface PublicUrlSetting {
  url: string;
  env_url: string;
}

// ----- The on-box engine switch (GET/POST /api/settings/llm/engine) -----

/** The on-box LLM engine. Gufo is the only one since the Standard and Pooled engines were
 * retired; the wire keeps the engine fields so a switch record from before the retirement
 * still parses, and the PWA reads any other value through `engineLabel`. */
export type EngineId = "gufo";

/** Where a switch is. Walks draining → stopping → starting → loading → smoke, then ends at
 * `done`, `rolled_back` (the previous engine was put back) or `failed` (it could not be). */
export type EngineSwitchStage =
  | "draining"
  | "stopping"
  | "starting"
  | "loading"
  | "smoke"
  | "done"
  | "rolled_back"
  | "failed"
  /** The owner canceled while it was still draining — nothing was stopped. */
  | "cancelled";

export interface EngineSmokeResult {
  probe: string;
  ok: boolean;
  detail: string;
}

export interface EngineSwitchStatus {
  id: string;
  /** Who started it: "owner" (the PWA) or "debug" (the debug console). */
  source: string;
  target: EngineId;
  previous: EngineId;
  force: boolean;
  stage: EngineSwitchStage;
  /** Why it rolled back or failed; null otherwise. */
  reason: string | null;
  started_at: string;
  updated_at: string;
  ended_at: string | null;
  /** Every stage entered, with its ISO timestamp, in order. */
  stages: { stage: EngineSwitchStage; at: string }[];
  /** The served model the switch loaded and smoke-tested, when there was one. */
  model: string | null;
  smoke: EngineSmokeResult[];
  notes: string[];
  /** A model change on Gufo: the model asked for and the one it replaces. Absent from a
   * server that predates model selection; null on a plain restart. */
  flash_model?: string | null | undefined;
  flash_model_previous?: string | null | undefined;
  /** Set on a `failed` switch that left NO local engine running (neither the target nor the
   * previous engine could be brought up). Absent from a server that predates it. */
  no_engine_up?: boolean | undefined;
}

/** One model Gufo can serve (Qwen4 35B-A3B, Qwen3.8 Flash-Next). */
export interface GufoModel {
  id: string;
  label: string;
  quant: string;
  installed: boolean;
  /** The pool it is served with (tokens) and the sizes it may be set to. */
  pool_cells: number;
  pool_choices: number[];
  /** Its served slot count (`-np`); each model has its own. */
  n_slots: number;
  /** Device memory a load books at that pool, GiB (estimated until it has served). */
  load_gb: number;
  supports_vision: boolean;
  /** The K/V cache type it serves with, the types it offers and its default (Gufo's q8_0,
   * f16 and the q8 types on trial); null and empty where the type is fixed. Absent from an older server. */
  kv_type?: string | null | undefined;
  kv_types?: string[] | undefined;
  default_kv_type?: string | null | undefined;
  /** `load_gb` at every pool size and K/V type it may be set to, priced by the server. */
  load_choices?: { pool_cells: number; kv_type: string | null; load_gb: number }[] | undefined;
  /** Memory kept for chat checkpoints (on top of `load_gb`), and the sizes it may be set to with
   * the longest chat each fits per K/V type, 0 GB for off. Null and empty where the size is fixed; absent from
   * an older server. */
  cache_ram_gb?: number | null | undefined;
  cache_ram_choices?:
    | { gb: number; tokens: Record<string, number>; host_gb?: number | undefined }[]
    | undefined;
  /** System memory the engine's prompt cache takes as served, on top of `load_gb` and never GTT;
   * set where the size is fixed too. A choice's `host_gb` is what it would take. */
  cache_host_gb?: number | undefined;
  /** Switched off in LLM Settings: installed, but kept out of Change (a switch to it is a 409).
   * Absent from an older server. */
  switched_off?: boolean | undefined;
}

export interface EngineState {
  /** The owner's choice — what the update one-shot tries to bring up. */
  desired: EngineId;
  /** The engine recorded as actually started — what every load and list follows. */
  effective: EngineId;
  /** Per engine: its compose service and Docker state ("missing" = never provisioned). */
  services: Record<EngineId, { service: string; state: string }>;
  /** Engines whose container is actually up — exactly `[effective]` on a healthy box. */
  running: EngineId[];
  consistent: boolean;
  /** Whether each engine has weights installed to serve. */
  installed: Record<EngineId, boolean>;
  /** The supervisor one-shot in flight (update, refresh, …) — a switch waits for it. */
  oneshot: string | null;
  /** A switch is running in the api right now. */
  switching: boolean;
  /** Local admission: closed while a switch (or a debug job) holds the engine. `until` is
   * epoch seconds. */
  admission: { closed: boolean; reason: string | null; until: number | null };
  /** GB; any field null when unreadable. GTT is the iGPU's pool — what an engine holds. */
  memory: {
    gtt_used_gb: number | null;
    gtt_total_gb: number | null;
    gtt_free_gb: number | null;
    host_total_gb: number | null;
    host_used_gb: number | null;
  };
  /** Why a switch would be refused right now without `force` (a workflow run, the nightly
   * window), or null. */
  guard: string | null;
  /** The in-flight switch, else the last one. */
  switch: EngineSwitchStatus | null;
  /** Why the last start fell back (desired ≠ effective), when known — never set since Gufo is
   * the only engine. Absent from a server that predates it. */
  fallback_reason?: string | null | undefined;
  /** When the effective engine started serving (ISO), when known. */
  effective_since?: string | null | undefined;
  /** The serving engine's last decode rate (tok/s), null while none serves. */
  decode_tps?: number | null | undefined;
  /** The model the Gufo engine serves (its selection, else its first installed one), and every
   * model it can. Absent from a server that predates them. */
  gufo_model?: string | null | undefined;
  gufo_models?: GufoModel[] | undefined;
}

/** The server has no cancel route for an engine switch (it predates it). */
export class EngineCancelUnsupported extends Error {
  constructor() {
    super("This server can't cancel a switch");
    this.name = "EngineCancelUnsupported";
  }
}

// ----- Per-task LLM routing (GET/PUT /api/settings/llm) -----

/**
 * One id per provisioned on-box catalog model (or the generic "local" when none is
 * provisioned), so the set is open — keep it a string.
 */
export type LlmProviderId = string;
export type ReasoningEffort = "none" | "low" | "medium" | "high";

export interface LlmProvider {
  id: LlmProviderId;
  label: string;
  /** Whether this model honors a reasoning level (a reasoning model like gpt-oss/GLM);
   * the UI hides the control otherwise. */
  supports_reasoning: boolean;
  /** Vision tasks only offer vision-capable (VL) models. */
  supports_vision: boolean;
}

/** One routable task: which model runs it, and (reasoning models only) how hard it thinks. */
export interface LlmTask {
  id: string;
  label: string;
  provider: LlmProviderId;
  /** null whenever the model takes no reasoning level — the wire mirrors the UI's disabling. */
  reasoning_effort: ReasoningEffort | null;
  /** The "provider:model" the task actually RUNS on with the active engine — equal to the
   * pick unless the engine remaps it. The pick itself is never rewritten. Absent from an
   * older server. */
  effective_spec?: string | undefined;
  /** True when the active engine remaps this pick, with the owner's sentence for it
   * ("→ Gufo (engine active)"). */
  remapped?: boolean | undefined;
  remap_note?: string | null | undefined;
}

/** A catalog model for the "Manage local models" drawer (read-only — weights
 * are provisioned server-side, off by default). */
export interface LocalModelInfo {
  id: string;
  label: string;
  /** Provisioned on the box (weights installed) — it CAN be made available. */
  enabled: boolean;
  /** Effective-available to the router: provisioned AND not toggled off by the operator.
   * Only these show in the Available/Resident tabs and can be staged/loaded. */
  available: boolean;
  /** Queued for install from the PWA but not yet on the box — the next update
   * provisions it. Mutually exclusive with `enabled`. */
  queued: boolean;
  /** Queued for uninstall: a provisioned model the operator has asked to remove
   * from LOCAL_MODELS (and prune its weights) on the next update. True only while
   * still `enabled`; the flag clears once the update drops it from the catalog. */
  remove_queued: boolean;
  /** Runtime state from the gateway (best-effort): resident in memory right now. */
  loaded: boolean;
  supports_vision: boolean;
  supports_tools: boolean;
  /** Honors a reasoning level — the chat panel's Settings shows its per-conversation
   * effort control only for these (mirrors the provider-level flag). */
  supports_reasoning: boolean;
  tiers: string[];
  quant: string;
  /** Catalog's nominal download estimate — used for models not installed here. */
  size_gb: number;
  /** Real measured weights size on disk, or null when the model isn't provisioned. */
  disk_gb: number | null;
  /** Bytes on disk for the model's dir (partial downloads included), in GB, or null
   * when nothing is downloaded / hosting off. Numerator of the live install bar:
   * download_gb / size_gb is the percentage while a queued model provisions. */
  download_gb: number | null;
  /** What an install downloads into this model's own folder: size_gb, except for an entry that
   * serves another model's files too (Gufo's), the progress bar's denominator. Absent from an
   * older api. */
  own_size_gb?: number;
  /** The K/V cache type it serves with (Gufo's `--kv-type`), and the types the owner may pick;
   * null and empty for a model whose type is fixed. Absent from an older api. */
  kv_type?: string | null;
  kv_types?: string[];
  note: string;
  /** The model's catalog default context window — the gateway's `-c` absent an
   * override (the picker's "no override" value). */
  context_window: number;
  /** The model's native maximum window — the ceiling the size picker caps at, so
   * the operator can raise `-c` toward what the weights support. */
  max_context_window: number;
  /** The operator's per-model override (tokens), or null to use the default. */
  context_window_override: number | null;
  /** GB of weights a load pins — disk_gb less what the engine maps from disk. Absent on
   * older servers. */
  resident_weights_gb?: number;
  /** Estimated KV-cache GB at the effective window. */
  kv_gb: number;
  /** Keep this model resident: the evictor picks pinned models LAST. Which model matters is
   * what you use it FOR, and no ranking by size can know that — the evictor used to rank
   * biggest-first and threw a 59 GB assistant out to seat a 4.3 GB pet model. A last resort,
   * not a lock: a model big enough that nothing else frees the room still evicts a pinned
   * one, so a forgotten pin can never refuse a load you asked for. */
  keep_loaded: boolean;
  /** `--image-min-tokens`: the floor an image is encoded to, and the knob for whether small
   * text in a photo survives to the model. null on a text-only entry — no projector, so a
   * floor would do nothing and the control is not rendered. */
  image_min_tokens: number | null;
  /** The catalog's own floor, so the drawer can mark it "(default)" and persist null for it
   * instead of a redundant override row. */
  image_min_tokens_default: number | null;
  /** Which on-box engine serves this model ("gufo"). Absent from an older server. */
  engine?: string | undefined;
  /** Whether Stage/Load can work RIGHT NOW, and if not the sentence saying why — the same
   * text the load route's 409 carries, so the control is disabled with a reason instead of
   * failing. Absent from an older server — read as loadable. */
  loadable_now?: boolean | undefined;
  blocked_reason?: string | null | undefined;
  /** Gufo's shared KV pool and the roles sharing its sessions. Its size is set from Ops →
   * Engine, so the row shows it read-only. Absent from an older server — read as null. */
  kv_pool?: KvPool | null | undefined;
}

/** One of the pool's slots as the Context sheet reads it: only its live fill, since Gufo's
 * sessions float and none is a chat's. The server's other per-slot fields are not read. */
export interface ContextSlot {
  used?: number | null;
  /** The engine is reading or decoding in it; absent from an older server. */
  busy?: boolean;
}

/** Gufo's shared KV pool as the Context sheet reads it. */
export interface ContextPool {
  n_ctx: number;
  /** Absent from a server that no longer reports per-slot rows. */
  slots?: ContextSlot[];
  /** The server's clock when read, which a stream's `last_used` is on. */
  now?: number;
  /** Every stream that ran on the engine in the last hour, from the box's record of its model
   * calls. Absent from an older server. */
  streams?: ContextStream[];
  /** The engine's own K/V pool and prompt cache, from its `/metrics`. */
  engine_cache?: EngineCache | null;
}

/** One stream on an engine whose sessions float: a chat, a helper, a creature or a job. */
export interface ContextStream {
  whose: "this chat" | "helper" | "other";
  title: string;
  kind: string;
  /** The newest call's prompt, and how much of it the engine's prompt cache served. */
  prompt: number | null;
  cached: number | null;
  calls: number;
  running: boolean;
  /** Server wall-clock seconds of its last call. */
  last_used: number;
}

/** Gufo's own pool and cache. Its sessions share one block of K/V memory, and an idle session
 * keeps its prompt there until a new request needs the room. Null where the build exports no
 * such gauge. */
export interface EngineCache {
  shared_bytes: number | null;
  held_bytes: number | null;
  idle_bytes: number | null;
  ram_bytes: number | null;
  reused_tokens: number | null;
  prompt_tokens: number | null;
  disk_tier: boolean;
}

/** Where the chat stands against its compaction levels; local routes only. */
export interface CompactionView {
  window: number;
  /** The chat slot's fill after the last turn. */
  prompt: number;
  suggest: number;
  force: number;
  keep: number;
  /** The levels the window alone gives, whether the owner's own is in force for each, and the
   * highest level the box takes for this window. Absent from an older server. */
  suggest_default?: number;
  force_default?: number;
  suggest_custom?: boolean;
  force_custom?: boolean;
  max_level?: number;
}

export interface SessionContextView {
  model: {
    label: string;
    /** The on-box catalog id, for the Disk cache tab; null on a cloud route. Absent from an
     * older server. */
    model_id?: string | null;
    engine: string | null;
    reasoning_effort: string | null;
  } | null;
  pool: ContextPool | null;
  compaction?: CompactionView | null;
}

/** One starting prompt Gufo keeps on the SSD, named by the keeper's prime that wrote it. */
export interface DiskPrompt {
  name: string;
  tokens: number;
  bytes: number;
  /** Unix seconds: when a prime last wrote it, and when Gufo last restored it. */
  saved_at: number | null;
  used_at: number | null;
  current: boolean;
}

/** What one Gufo model keeps of starting prompts on the SSD (`llm/gufo_disk.py`). `status` says
 * why nothing is listed: "no_disk_tier", "not_loaded" or "unreadable". */
export interface PromptDisk {
  model: string;
  status: "ok" | "no_disk_tier" | "not_loaded" | "unreadable";
  budget_bytes: number;
  held_bytes: number;
  prompts: DiskPrompt[];
  older: DiskPrompt[];
  other_count: number;
  other_bytes: number;
  /** Bytes every on-box call queued for the SSD per local day, oldest first, today last. */
  writes: { day: string; bytes: number }[];
}

/** One role sharing a KV pool: which job it serves and the most one of its slots may hold. */
export interface KvPoolSlot {
  slot: number;
  role: string;
  label: string;
  cap: number;
}

/** Gufo's shared KV pool: `n_ctx` tokens shared by `n_slots` sessions that float between the
 * roles in `slots`, one row per role with the most one call of it may hold. The caps may add
 * up to more than the pool. An older server omits `n_slots`. */
export interface KvPool {
  n_ctx: number;
  slots: KvPoolSlot[];
  n_slots?: number;
}

/** One model a staged load would evict — catalog id, label, and resident footprint (GB),
 * so the screen can mark it on the memory bar during the preview. */
export interface EvictionVictim {
  id: string;
  label: string;
  gb: number;
}

/** The dry-run for the "stage" preview: what loading a model would evict right now, and
 * where the box would land — no side effects. `measured` is false when the box can't be
 * read (hosting off / gateway or meminfo down), so the screen just offers the load. */
export interface LoadPlan {
  model_id: string;
  measured: boolean;
  already_resident: boolean;
  fits: boolean;
  /** Even evicting everything leaves it over the free-RAM floor — it takes the box alone. */
  over: boolean;
  /** Even evicting everything, it can't fit total RAM — the load is refused (Load 409s). */
  over_box: boolean;
  victims: EvictionVictim[];
  resident_gb: number;
  projected_gb: number;
  ceiling_gb: number;
  total_gb: number;
}

/** Result of an unload: the catalog ids still resident, and whether the gateway answered. */
export interface LoadedLocalModels {
  loaded: string[];
  reachable: boolean;
}

export interface LlmSettings {
  providers: LlmProvider[];
  reasoning_efforts: ReasoningEffort[];
  reasoning_default: ReasoningEffort;
  tasks: LlmTask[];
  local_hosting_enabled: boolean;
  local_models: LocalModelInfo[];
  /** Live unified-memory gauge for the drawer meter; null when hosting is off / off-Linux. */
  /** `cache_gb` is page cache, which `used_gb` INCLUDES — broken out so the meter can name it
   *  rather than folding it into the system segment (with `--no-mmap` it is mostly a second
   *  copy of model weights). Null when /proc/meminfo can't be read. `gpu_used_gb` is what the
   *  iGPU holds (GTT + VRAM, device-wide, measured); its GTT part is inside `used_gb`. Null when the
   *  supervisor can't be read. */
  host_memory: {
    total_gb: number;
    used_gb: number;
    cache_gb?: number | null;
    gpu_used_gb?: number | null;
  } | null;
  /** Why llama-swap is serving flags that no longer match the saved settings, or null when it
   *  is up to date. The re-stamp happens once, right before a load, and is best-effort — so
   *  without surfacing this a failed write leaves a model quietly running at a window the
   *  screen claims it is not. */
  gateway_config_error?: string | null;
  /** The residency free-RAM floor (headroom the evictor keeps free). `fraction` is the
   * effective value (override when set, else `default`); `override` is null when the
   * effective value is the config default. Always present; the card shows only when hosting
   * is on. */
  free_ram: { fraction: number; default: number; override: number | null };
  /** End-of-turn restore: true = the box puts displaced models back once a turn ends;
   * false = it stops, and a model comes back only when a turn actually needs it. */
  auto_restore: boolean;
  /** The client-side ceiling on a local call, in seconds. REPORTED, not settable — it is
   * env-only. Surfaced because it masquerades as a hung model: a cold prefill at a large
   * window can exceed it and the turn fails as a client timeout, with nothing saying the
   * model was still working. */
  local_llm_timeout_s?: number | null;
  /** The owner's reasoning levels per engine (only "gufo"), kept apart from the per-task
   * picks above. Absent from an older server, and empty for an engine with no levels to offer. */
  engine_efforts?: Record<string, EngineEffortInfo> | undefined;
}

export interface EngineEffortInfo {
  label: string;
  /** The catalog label of the one model the engine serves, or null when it serves a roster.
   * Absent from an older server. */
  model_label?: string | null | undefined;
  /** This engine is serving now. */
  active: boolean;
  /** The levels its model honors, in display order. */
  levels: ReasoningEffort[];
  /** What the model really runs at when no level is sent (Flash-Next's template thinks hard
   * by default), or null when unknown. Absent from an older server. */
  model_default?: ReasoningEffort | null | undefined;
  /** The owner's one level for every task on this engine, or null: the model's own default. */
  level?: ReasoningEffort | null | undefined;
  /** What every call on this engine carries absent a per-call pick (an agent turn's, GrowBot's
   * dial): `level`, else `model_default`. */
  effective?: ReasoningEffort | null | undefined;
  /** Whether the engine's model is shown its own earlier thinking on each step: the owner's
   * toggle, on unless turned off. Absent from an older server, which always replayed where the
   * template allowed. */
  replay_reasoning?: boolean | undefined;
  /** Whether the model's template can take that replay at all; while false the toggle does
   * nothing. Absent from an older server. */
  replay_supported?: boolean | undefined;
}

/** One task's desired routing; reasoning_effort applies only to a reasoning-capable
 * provider/model (grok, or a local gpt-oss/GLM) and is dropped otherwise. */
export interface LlmTaskPatch {
  provider: LlmProviderId;
  reasoning_effort?: ReasoningEffort;
}

/** A partial update keyed by task id — only the touched tasks travel. */
export interface LlmSettingsPatch {
  tasks: Record<string, LlmTaskPatch>;
}

/** One on-box image model for the settings drawer (GET /api/settings/image). */
export interface ImageModelInfo {
  id: string;
  label: string;
  /** "generate" (text→image) or "edit" (image→image). */
  kind: string;
  /** Offered to jerv (in the provisioned set) on this box. */
  enabled: boolean;
  recommended: boolean;
  /** Catalog's nominal download estimate. */
  size_gb: number;
  /** Real measured on-disk size, or null when not provisioned here. */
  disk_gb: number | null;
  /** Resident unified-memory footprint estimate — the RAM-budget reservation. */
  vram_gb: number;
  note: string;
  /** Rendered only by the debug probe until it is measured (YuE2 before Y1); the Music screen
   * doesn't offer it. Absent from an older api. */
  probe_only?: boolean;
  /** YuE2 only: one stretch of a song can be re-rendered and cut in (its beat is checked). */
  redo_part?: boolean;
  /** Switched off by the owner in Settings: no render uses it, installed or not. Absent from an
   * older api, which has no switch. */
  off?: boolean;
  /** Whether Settings offers its on/off switch (every model, on a current api). */
  switchable?: boolean;
  /** A recommended model the owner removed, which Update leaves out until it is downloaded
   * again by name. Absent from an older api. */
  removed?: boolean;
}

/** The ComfyUI image service's state — its catalog models, reachability, and the
 * real VRAM gauge from /system_stats (shares the LLM drawer's unified-memory bar). */
export interface ImageSettings {
  enabled: boolean;
  reachable: boolean;
  models: ImageModelInfo[];
  /** Real VRAM total/free from ComfyUI; null when unreachable or unreported. */
  /** `total_gb - free_gb` is DEVICE-WIDE (ComfyUI asks the driver, which counts the LLM
   *  engine's models too); `process_gb` is ComfyUI's own reserved pool, the only figure that is
   *  the image service's share. */
  memory: { total_gb: number; free_gb: number; process_gb?: number | null } | null;
}

/** One attendee on an appointment — name plus optional iCalendar params. */
export interface AttendeeOut {
  name: string;
  entity_id: string | null;
  role: string | null;
  status: string | null;
  required: boolean | null;
}

/** One appointment from the projection (read-only; ISO times, status is a flag).
 * `location` is present only when the session can see its (location) domain. */
export interface AppointmentOut {
  id: string;
  title: string;
  domain: string;
  start: string;
  end: string | null;
  all_day: boolean;
  status: string;
  location: string | null;
  organizer: string | null;
  attendance_mode: string | null;
  online_url: string | null;
  description: string | null;
  appointment_type: string | null;
  rrule: string | null;
  recurring: boolean;
  attendees: AttendeeOut[];
  source_note_id: string | null;
}

export interface NoteOut {
  id: string;
  client_id: string;
  domain: string;
  destination: string | null;
  body: string;
  created_at: string;
  tz_offset_minutes: number | null;
  ingest_state: string;
  /** True once the analyze_note job has written the note_analysis row. */
  analyzed: boolean;
  /** "human" (owner-captured) or "agent" (enacted from a Proposal). Drives the
   * stream's "assistant" tag; attribution is metadata, never body prose. */
  provenance: string;
  /** Hidden from the home stream (still searchable); toggled via hide/unhide. */
  hidden: boolean;
  attachments: AttachmentOut[];
  // Owner-eyes capture location (Phase 7 scoped tokens never receive these).
  latitude: number | null;
  longitude: number | null;
  accuracy_m: number | null;
}

/** One appended D6 clarification block. Two shapes, and `kind` says which: an `answer`
 * pairs a question the agent asked with what Jeff typed back, an `addition` is something
 * he said unprompted, with no question at all (backend migration 0203).
 *
 * Either way it IS the note's text once appended — chunked, embedded, searchable,
 * citable — so a block that carried a password or a diagnosis has to be identifiable
 * before it can be removed. The note screen renders blocks as prose (D6 changes no
 * screen), which is why the ids only exist here. */
export interface ClarificationOut {
  id: string;
  seq: number;
  kind: "answer" | "addition";
  /** null on an `addition` — nobody asked. Switch on `kind`, not on this. */
  question: string | null;
  answer: string;
  created_at: string;
}

/** A note's conversation, so the note screen can open it (backend `GET
 * /notes/{id}/thread`). null when the note has never been read — a note captured seconds
 * ago, or one whose ingest is still pending. */
export interface NoteThreadOut {
  session_id: string;
  /** The persona hosting it, so the handoff lands on the tab that shows it. */
  agent: string;
  state: string;
  /** When the thread last MOVED — the signal that its transcript may have grown. Only a
   * state change bumps it, which is exactly the set of moments a note conversation gains
   * turns: the unattended pass, the re-reading a reply triggers, and the reply itself. */
  updated_at: string;
}

export interface NotesPage {
  notes: NoteOut[];
  next_cursor: string | null;
}

export interface NoteCreate {
  client_id: string;
  domain: string;
  destination?: string | null;
  body: string;
  /** Capture instant (ISO 8601). Sent so the offline outbox keeps true time. */
  created_at?: string;
  /** Capture-time UTC offset in minutes east of UTC (negated getTimezoneOffset). */
  tz_offset_minutes?: number;
  latitude?: number;
  longitude?: number;
  accuracy_m?: number;
  /**
   * How many attachments this note will upload on follow-up requests. Lets the
   * server defer integration until they land, so a note-plus-image capture is
   * extracted once with its OCR text instead of a premature body-only pass.
   */
  attachments_expected?: number;
}

export interface NoteUpdate {
  body?: string;
  domain?: string;
  /** Explicit null clears the destination; an absent key leaves it. */
  destination?: string | null;
}

// ===== Phase 3: analysis, entities, review, LLM usage (docs/reference/ANALYSIS.md) =====

export type FactKind =
  | "event"
  | "measurement"
  | "state"
  | "attribute"
  | "preference"
  | "relationship";

export type FactStatus = "active" | "superseded" | "pending_review" | "retracted";

export interface FactOut {
  id: string;
  entity_id: string;
  entity_name: string;
  predicate: string;
  qualifier: string | null;
  kind: FactKind;
  statement: string;
  value_json: unknown;
  assertion: string;
  status: FactStatus;
  pinned: boolean;
  confidence: number;
  valid_from: string | null;
  valid_to: string | null;
  reported_at: string;
  temporal_precision: string;
  /** A relationship fact's object node: the value IS this entity (me.owns →
   * the F-150), so the edge links to it instead of rendering the statement.
   * Null for scalar facts, or when the object isn't visible to the session. */
  object_entity_id: string | null;
  object_entity_name: string | null;
  /** May carry literal <mark> around the source words, like search snippets. */
  source_snippet: string | null;
}

export interface AnalysisEntity {
  id: string;
  kind: string;
  name: string;
  status: string;
}

export interface TemporalTokenOut {
  id: string;
  surface_phrase: string;
  kind: string;
  resolved_start: string | null;
  resolved_end: string | null;
  temporal_precision: string;
}

export interface NoteAnalysis {
  note_id: string;
  title: string | null;
  tags: string[];
  /** null = the extraction pass hasn't run yet. */
  analyzed_at: string | null;
  extractor: string | null;
  facts: FactOut[];
  entities: AnalysisEntity[];
  temporal_tokens: TemporalTokenOut[];
}

export interface EntityPredicate {
  predicate: string;
  qualifier: string | null;
  current: FactOut | null;
  /** Full supersession chain, newest first (includes the current fact). */
  history: FactOut[];
}

export interface InboundEdge {
  entity_id: string;
  name: string;
  predicate: string;
  statement: string;
}

export interface EntityMention {
  note_id: string;
  snippet: string;
  created_at: string;
}

export interface EntityOut {
  id: string;
  kind: string;
  canonical_name: string;
  status: string;
  aliases: string[];
  domain: string;
  /** The owner-set profile image sha (served by GET /api/entities/{id}/image). */
  image_sha?: string | null;
  predicates: EntityPredicate[];
  inbound: InboundEdge[];
  mentions: EntityMention[];
}

export interface EntityListItem {
  id: string;
  kind: string;
  canonical_name: string;
  status: string;
  /** Live edges only: active + pending-review facts with this subject. */
  fact_count: number;
  mention_count: number;
  /** Newest reported_at across the entity's facts; null = mentions only. */
  last_seen: string | null;
}

export interface EntityList {
  items: EntityListItem[];
}

// ----- Graph view (the ego subgraph; GET /api/entities/{id}/neighbors) -----

/** One node in the ego subgraph; mirrors the browse-list shape, no facts. */
export interface GraphNode {
  id: string;
  kind: string;
  canonical_name: string;
  status: string;
  domain: string;
}

/** A directed relationship edge source --predicate--> target. */
export interface GraphEdge {
  source: string;
  target: string;
  predicate: string;
}

export interface EgoGraph {
  /** The entity the view centers on; "" when the whole graph has no "Me". */
  root: string;
  /** Hops traversed (ego: 1–2); 0 marks the whole-graph default. */
  depth: number;
  nodes: GraphNode[];
  edges: GraphEdge[];
}

// ===== Lists (the owner's structured records; /api/lists) =====

export interface ListItemOut {
  id: string;
  body: string;
  checked: boolean;
}

/** One JShare upload (`/api/jshare/items`). `url` is the full public link the box minted —
 *  copied and opened as given, never rebuilt here, since only the box knows its public host. */
export type ShareKind = "image" | "audio" | "video" | "html" | "site" | "file";

export interface ShareItem {
  id: string;
  slug: string;
  title: string;
  kind: ShareKind;
  filename: string;
  media_type: string;
  size_bytes: number;
  /** The box's public link, or "" when the box has no public URL configured. */
  url: string;
  created_at: string;
  last_viewed_at: string | null;
  view_count: number;
}

/** Every other live share link on the box (`/api/jshare/links`): chats, research, maps, job
 *  results, code sessions and intake forms. No URL: those features keep only a hash of each
 *  token, so a link is shown once when it is made and can only be revoked from here. */
export type SharedLinkKind = "chat" | "research" | "minecraft" | "jlaunch" | "widget" | "intake";

export interface SharedLink {
  kind: SharedLinkKind;
  id: string;
  title: string;
  created_at: string;
  expires_at: string | null;
  last_viewed_at: string | null;
  /** null where the feature does not count opens. */
  view_count: number | null;
  detail: string;
}

export interface SharedLinks {
  links: SharedLink[];
  /** Kinds the box could not read just now. */
  unavailable: SharedLinkKind[];
}

/** A share's link for other people. Without a configured public URL the box cannot know its own
    scheme behind the tunnel (it sees plain HTTP), so the page's own origin names it. */
export function shareLink(item: Pick<ShareItem, "url" | "slug">): string {
  return item.url || `${publicOrigin()}/s/${item.slug}/`;
}

/** Card values (`/api/cards`, docs/plans/CARD_VALUES_PLAN.md): a stack is one clip or a set of
 *  photos the box scanned for trading cards; each card is what it read, the printing it matched
 *  (or the candidates it is asking about) and its price. */
export interface CardPrice {
  source: string;
  variant: string;
  currency: string;
  market: number;
  low: number | null;
  updated: string | null;
  /** The finishes the catalog prices this printing in, for the sheet's finish buttons. */
  finishes?: CardFinish[];
}

export type CardFinish = "holo" | "reverse_holo" | "non_holo";

/** What graded copies of a printing sell for, in dollars: sold slabs tracked by
 *  PokemonPriceTracker. A grade with no sales is left out, never guessed. */
export interface CardGrade {
  company: GradeCompany;
  grade: string;
  price: number;
  sales: number;
  confidence: string | null;
}

export type GradeCompany = "PSA" | "CGC" | "BGS" | "SGC";

export interface CardMatch {
  catalog_id: string;
  name: string;
  number: string;
  set_name: string;
  set_total: number | null;
  rarity: string | null;
  types: string[];
  price: CardPrice | null;
  graded?: CardGrade[];
  /** When the graded prices were asked for; null when they never were. */
  graded_at?: string | null;
}

export type CardCondition = "NM" | "LP" | "MP" | "HP" | "unknown";

export interface StackCard {
  id: string;
  kind: string;
  name: string;
  number: string | null;
  set_name: string | null;
  illustrator: string | null;
  hp: number | null;
  attacks: string[];
  rarity: string | null;
  first_edition: boolean;
  condition: CardCondition;
  condition_notes: string;
  confidence: number;
  timestamp_ms: number | null;
  seen: number;
  has_crop: boolean;
  crop_sha256: string | null;
  match: CardMatch | null;
  candidates: CardMatch[];
  /** What the box could not settle, in words; "" once the card is matched. */
  question: string;
  /** The owner said it is none of the candidates: unmatched, but not asked about again. */
  rejected: boolean;
  removed: boolean;
  value: number | null;
  currency: string | null;
  /** The picture it was read from: a photo, or the still a clip was held on. */
  source_sha256?: string | null;
  /** The owner answered about it, so a rescan keeps the answer. */
  fixed?: boolean;
  /** Being read again on its own, or why the last try failed. */
  rereading?: boolean;
  reread_error?: string | null;
  reread_at?: string | null;
  /** A slabbed copy: its company and grade, and its value is that grade's price. */
  grade_company?: GradeCompany | null;
  grade?: string | null;
  /** Which copy of the printing it is, read off the card or the owner's; priced as that. */
  finish?: CardFinish | "unknown";
}

export type StackStatus = "scanning" | "ready" | "failed";

export interface CardStack {
  id: string;
  title: string;
  source_kind: "video" | "photos" | "mixed";
  status: StackStatus;
  error: string | null;
  frames: number;
  stills: number;
  created_at: string;
  scanned_at: string | null;
  /** The running scan, so the screen reopens its live stream for a new one. */
  scan_id?: string;
  card_count: number;
  open_questions: number;
  /** Dollars only: a euro-priced card is listed in euros, not added in. */
  total_value: number;
  /** The public page while it is up: a full URL, or a bare `/s/<slug>/` path when the box has
   *  no public host configured. */
  share_url: string | null;
  cards: StackCard[];
  /** The scan's steps, live while it runs and kept after; empty in the list of stacks. */
  trace?: TraceStep[];
  /** The page was built before the stack last changed. */
  share_stale?: boolean;
  source_count?: number;
  /** The newest reel's render, followed through `getGeneratedVideo`; null before the first. */
  reel_video_id?: string | null;
  /** The reel the share page was built with; a newer finished one is not on it yet. */
  shared_reel_video_id?: string | null;
}

/** A frame of a scan's live stream: a slice of one step's thinking at its offset (UTF-16 units),
 *  `end` once the scan stops, `unavailable` when the box has no feed right now. */
export type CardLiveEvent =
  | { type: "delta"; step: number; run: number; offset: number; text: string }
  | { type: "end" }
  | { type: "unavailable" };

/** One thing a card scan did: pull stills from a clip, read a frame, zoom in on a number, look a
 *  card up, or its last word. `cards` names the cards it was about ("name number"). */

export interface TraceStep {
  kind: "frames" | "read" | "zoom" | "match" | "graded" | "done" | "stopped" | string;
  title: string;
  cards: string[];
  detail: string | null;
  /** The model's thinking for the step, as it streamed. */
  reasoning: string;
  state: "active" | "done" | "failed";
  started_at: string;
  ms: number | null;
}

export interface CardUpload {
  sha256: string;
  media_type: string;
  size_bytes: number;
}

export interface CardAnswer {
  catalog_id?: string;
  none_of_these?: boolean;
  condition?: CardCondition;
  removed?: boolean;
  /** Both together: the slab it is in. `raw` says it is in none. */
  grade_company?: GradeCompany;
  grade?: string;
  raw?: boolean;
  finish?: CardFinish;
}

/** The graded-price key (GET /api/settings/card-prices). The key itself never comes back. */
export interface CardPricesSettings {
  key_present: boolean;
}

/** A stack page's link for other people: the box's own when it has a public host, else this
 *  page's origin in front of the path. */
export function stackShareLink(url: string): string {
  return url.startsWith("/") ? `${publicOrigin()}${url}` : url;
}

/** A scanned card's picture: only one of that stack's own cards, never a blob by digest. */
export function cardSourceUrl(stackId: string, sha256: string): string {
  if (MOCK_MODE) return mockCardCropUrl(sha256);
  return `/api/cards/stacks/${encodeURIComponent(stackId)}/sources/${encodeURIComponent(sha256)}`;
}

export function cardCropUrl(stackId: string, sha256: string): string {
  if (MOCK_MODE) return mockCardCropUrl(sha256);
  return `/api/cards/stacks/${encodeURIComponent(stackId)}/crops/${encodeURIComponent(sha256)}`;
}

export interface ListOut {
  id: string;
  title: string;
  domain: string;
  archived: boolean;
  items: ListItemOut[];
}

/** A jerv conversation plan (docs/archive/JERV_PLANNING_TOOL_PLAN.md). `status` is the
 * flag enum the card colors (`not_approved | approved | in_work`); `approved` is the
 * ONE transition jerv can't make itself. The continuation fields drive the in-card
 * auto-resume countdown: `continuation_due_at` is when the next step auto-fires (null =
 * none pending), `awaiting_owner` means jerv paused for the owner's call, and the
 * counters bound the chain. Every plan endpoint returns this shape. */
/** One appended entry in a plan's step-results scratchpad (append-only, index-ordered). */
export interface PlanResult {
  heading?: string;
  note: string;
  /** The task a structured plan's note belongs to; absent on a note about the whole plan. */
  task_id?: string;
  /** Wall-clock seconds the step took (start of its turn → result recorded), when timed. */
  secs?: number;
}

export type PlanTaskStatus = "todo" | "active" | "done" | "blocked" | "skipped";

/** One short progress line jerv wrote on a task while working it (`update_task`). */
export interface PlanProgress {
  text: string;
  at?: string;
}

/** One task of a structured plan, with one level of sub-tasks. Times are the server's. */
export interface PlanTask {
  id: string;
  title: string;
  status: PlanTaskStatus;
  result?: string;
  started_at?: string;
  finished_at?: string;
  /** The latest progress lines, oldest first; the server keeps a dozen. */
  progress?: PlanProgress[];
  subtasks?: PlanTask[];
}

export interface PlanOut {
  /** The plan's own identity — a card polls/mutates by it; many plans may share a session. */
  plan_id: string;
  session_id: string;
  /** The structured plan (JERV_PLANS_AND_TASKS_PLAN.md P1); null on an older Markdown plan,
   * which `body` alone describes. `body` is rendered from `tasks` when they are set. */
  title?: string | null;
  tasks?: PlanTask[] | null;
  body: string;
  status: string;
  updated_at: string;
  /** The append-only step-results scratchpad, in append order — the card's Results section. */
  results: PlanResult[];
  continuation_due_at: string | null;
  awaiting_owner: boolean;
  continuations_used: number;
  max_continuations: number;
  /** The chain's other budgets (JERV_PLANS_AND_TASKS_PLAN.md P2) and whether the owner
   * approved it to run in the background. `budget_spent`: the chain stopped for the owner. */
  background?: boolean;
  chain_tokens?: number;
  max_chain_tokens?: number;
  chain_started_at?: string | null;
  max_chain_seconds?: number;
  budget_spent?: boolean;
}

export type ReviewKind =
  | "fact_conflict"
  | "attribute_collision"
  | "merge_proposal"
  | "ambiguous_mention"
  | "domain_promotion"
  | "low_confidence"
  | "low_confidence_inference"
  | "split_proposal"
  | "extraction_truncated"
  | "new_predicate"
  | "confirm_entity"
  | "wiki_contradiction"
  | "wiki_stale_claim";

export type ReviewStatus = "open" | "resolved" | "dismissed" | "deferred";

// The inbox's two lanes map onto wire status filters: pending=open,
// decided=resolved (the decided list folds in dismissals and reopened
// tombstones). The "deferred" wire status is retained for legacy rows; the UI
// no longer parks items, so it has no lane.
export type ReviewFilter = "pending" | "decided";
export const FILTER_STATUS: Record<ReviewFilter, "open" | "resolved"> = {
  pending: "open",
  decided: "resolved",
};

/** One row of the review inbox's NOTES tab (D4 of AGENT_INGEST_CONVERSATION_PLAN) —
 * an ingestion question or a staged approval waiting on the owner.
 *
 * There is deliberately no `id` and no action here. The row is a redirect: it carries
 * the `session_id` to open and nothing a decision could be posted against, because the
 * conversation is the only place ingestion is decided. The wire shape is what enforces
 * that, not the screen. */
export interface NotesInboxRow {
  kind: "question" | "approval";
  session_id: string;
  /** The session's persona, so the redirect flips to the conversation tab that hosts
   * it before opening the thread. */
  agent: string;
  note_id: string | null;
  domain: string;
  quote: string;
  /** What is being asked — the whole open SET (R1c's batched ask), in the order the
   * agent asked it. Empty on a first pass still reading; a staged approval carries its
   * one server-written line. */
  asks: string[];
  captured_at: string | null;
  waiting_since: string;
  committed: number;
  /** A first pass still reading: listed so the note is visibly in hand, uncounted
   * because nothing is waiting on the owner yet. */
  live: boolean;
}

export interface BatchDecision {
  id: string;
  action: string;
  payload?: Record<string, unknown>;
}

export interface ResolveBatchResult {
  items: ReviewItem[];
  errors: { id: string; detail: string }[];
}

export interface ReviewResolution {
  action: string;
  payload: Record<string, unknown>;
  /** Recorded graph side effects — what reopen reverses; shape is per-kind. */
  effects?: Record<string, unknown>[];
  /** Present = the item was reopened after this decision (tombstone). */
  reopened_at?: string;
}

export interface ReviewItem {
  id: string;
  kind: ReviewKind;
  /** Free-form per-kind payload; the review screen reads it defensively. */
  payload: Record<string, unknown>;
  status: ReviewStatus;
  resolution: ReviewResolution | null;
  domain: string;
  created_at: string;
  resolved_at: string | null;
}

export interface ReviewQueue {
  items: ReviewItem[];
}

export interface ReviewReopened extends ReviewItem {
  /** Set when a permanent effect (distinct_from) survived the unwind. */
  reopen_note: string | null;
}

export interface UsageTotals {
  input_tokens: number;
  output_tokens: number;
  /** Of input_tokens, the ones served from the prompt cache. Absent from an older box. */
  cached_tokens?: number;
  /** null = model missing from the price table; tokens only, never a guess. */
  cost_usd: number | null;
}

export interface TaskUsage extends UsageTotals {
  task: string;
}

export interface DayUsage extends UsageTotals {
  date: string;
}

export interface LlmUsage {
  today: UsageTotals;
  month: UsageTotals;
  /** Lifetime token total: a full sum of the never-pruned usage ledger. */
  all_time: UsageTotals;
  by_task: TaskUsage[];
  days: DayUsage[];
}

// ===== Phase 5: the workflow run log (the Ops "Runs" surface; /api/runs) =====
// Mirrors backend/src/jbrain/api/runs.py 1:1 — the run log is owner-only.

/** A run's lifecycle state as stored (migration 0016 CHECK). 'error' is the
 * failed state; the Runs surface renders it as the red "failed" tile/dot. */
// 'queued' is a derived display state (no stored value): an in-flight pipeline run
// whose steps have not started yet, waiting behind the single-threaded worker.
// 'superseded' is a terminal state a scheduler fire stamps on a pipeline's prior
// still-running run when it fires again ("latest run wins") — neither done nor an
// error; the Runs surface renders it as a quiet, muted terminal tile/dot.
export type RunStatus = "queued" | "running" | "done" | "error" | "superseded";

/** A manual/sweep trigger the owner can fire on demand. The list endpoint is
 * sibling Track B's (`GET /api/ops/triggers`); the Runs surface reads it
 * best-effort so the sweep row lights up once B ships, and stays hidden until
 * then rather than breaking. */
export interface SweepTrigger {
  id: string;
  pipeline: string;
  /** Optional human label/description; falls back to the pipeline name. */
  label?: string | null;
}

/** The Runs dashboard's tile + chip-count aggregates (GET /api/runs/stats),
 * computed server-side over the whole log — so the tiles reflect the day, not the
 * fetched page. `by_kind` respects the surface's active date-range + hide-sweeps. */
export interface RunStats {
  active: number;
  failed_today: number;
  tokens_today: number;
  /** Keyed by chip bucket: agent | integration | pipeline. */
  by_kind: Record<string, number>;
}

/** The server-side filters the Runs surface drives (GET /api/runs). */
// ===== The Research Library (docs/archive/RESEARCH_LIBRARY_PLAN.md; DESIGN.md "Research
// Library") — owner browse over jerv's persisted deep-research reports + analyzed videos
// (the external corpus). Reports key on their uuid; videos key on video_id. =====

export interface ReportListItem {
  id: string;
  question: string;
  /** The short LLM-generated display heading; null until the title job lands (fall back
   * to the question). */
  title: string | null;
  complexity: string;
  created_at: string | null;
  sub_agents: number;
  rounds: number;
  /** The owner's folder this report is filed under; null = the trailing "Ungrouped"
   * section. Owner-only browse metadata the Reports tab groups by. */
  group_id: string | null;
  /** `web` | `library` | `library_first` — flags a report drawn from private notes, so the
   * Share sheet can warn before publishing it. */
  source_mode: string;
  /** When this report auto-expires (ISO); null = keep forever. The Reports tab shows
   * "expires in N days" and offers Keep (REPORT_EXPIRY_PLAN.md). */
  expires_at: string | null;
}

/** An owner-named folder on the Research Library's Reports tab (mirrors TaskGroup). */
export interface ReportGroup {
  id: string;
  name: string;
  position: number;
}
export interface ReportHit {
  id: string;
  question: string;
  excerpt: string;
}
export interface ReportDetail {
  id: string;
  question: string;
  report_md: string;
  complexity: string;
  rounds: number;
  sub_agents: number;
  analyzed: boolean;
  revised: boolean;
  coverage_limited: boolean;
  truncated: boolean;
  sources: { url?: string; title?: string }[];
  created_at: string | null;
}
/** A minted share link — the secret is returned ONCE (build the /share/<token> URL from it). */
/** A chat's live public share link (usage only). */
export interface ChatShareLink {
  id: string;
  created_at: string;
  last_viewed_at: string | null;
  view_count: number;
}

/** A just-minted chat share link: the bearer token is shown this once. */
export interface MintedChatShare extends ChatShareLink {
  token: string;
}

// ===== Shared pads: named notes several chats share (docs/archive/SHARED_PADS_PLAN.md) =====

/** One shared pad, as the All pads page lists it. */
export interface SharedPad {
  id: string;
  name: string;
  version: number;
  size: number;
  lines: number;
  /** How many of its first lines load into each chat that may use it; 0 for none. */
  top_lines: number;
  updated_at: string;
  deleted_at: string | null;
  task_id: string | null;
  /** "owner", or the id of the chat that made the last change. */
  last_writer: string;
  last_kind: string;
  /** How many chats may use it. */
  chats: number;
  /** The last change's chat by title; empty for the owner or a chat deleted since. */
  last_writer_title?: string;
}

export interface TaskPad {
  on: boolean;
  pad: SharedPad | null;
}

/** A source block: lines a chat wrote after reading outside text, 1-based and inclusive. */
export interface SharedPadMark {
  from: number;
  to: number;
  at: string;
}

export interface SharedPadText {
  id: string;
  version: number;
  content: string;
  /** Set when `content` is the unified diff from this version to `version`. */
  diff_from?: number | null;
  marks: SharedPadMark[];
}

export interface SharedPadVersion {
  version: number;
  writer: string;
  kind: string;
  note: string;
  size: number;
  created_at: string;
  marked: boolean;
  writer_title?: string;
}

export interface SharedPadChat {
  id: string;
  title: string;
  mode: "read" | "edit";
  /** Whether that chat's shared pads switch is on. */
  on: boolean;
}

export type SharedPadMode = "off" | "read" | "edit";

/** A chat's Shared pads section: its switch and each pad's mode there. */
export interface ChatSharedPads {
  on: boolean;
  pads: {
    id: string;
    name: string;
    size: number;
    top_lines: number;
    mode: SharedPadMode;
    /** What its top costs this chat each turn, in characters; 0 when it loads none. */
    top_chars?: number;
  }[];
}

/** What a chat-share visitor reads: the header and every turn as of this load. */
export interface SharedChat {
  title: string;
  agent: string;
  last_active_at: string;
  turns: TranscriptTurn[];
}

/** One of a chat's helpers or builders, as `GET /api/sessions/{id}/crew` returns it. */
export interface CrewMember {
  session_id: string;
  title: string;
  agent: string;
  turns: TranscriptTurn[];
}

export interface MintedShare {
  id: string;
  target_kind: "report" | "group";
  label: string | null;
  token: string;
  /** The target is a report synthesized from private notes — warn before sending. */
  library_warning: boolean;
}
/** A live share link in the owner's list — metadata + usage, never the secret. */
export interface ShareLinkView {
  id: string;
  label: string | null;
  target_kind: "report" | "group";
  report_id: string | null;
  group_id: string | null;
  created_at: string | null;
  last_viewed_at: string | null;
  view_count: number;
  library_warning: boolean;
}
/** One entry in a public folder-share index. */
export interface ShareReportItem {
  id: string;
  question: string;
  title: string | null;
  created_at: string | null;
}
/** The public resolve of a share token: one report, or a folder label + its members. */
export interface ShareView {
  kind: "report" | "group";
  label: string | null;
  report: ReportDetail | null;
  reports: ShareReportItem[] | null;
}
export interface VideoListItem {
  video_id: string;
  provider: string;
  title: string;
  channel_name: string;
  url: string;
  published_at: string | null;
  duration_s: number | null;
}
export interface VideoHit {
  /** The stable public key the browse surface opens/deletes a hit by (matches the row + detail). */
  video_id: string;
  source_id: string;
  title: string;
  channel_name: string;
  url: string;
  passage: string;
  t_ms: number | null;
}
export interface TranscriptWindow {
  t_ms: number;
  text: string;
}
export interface VideoDetail {
  source_id: string;
  video_id: string;
  provider: string;
  title: string;
  channel_name: string;
  url: string;
  transcript_source: string;
  summary: string;
  duration_s: number | null;
  duration_ms: number | null;
  published_at: string | null;
  windows: TranscriptWindow[];
  // `thumb_data_uri` is the inline frame still the server redeems from the stored thumb_id
  // (absent when its blob was purged — the frame then renders as a bare marker).
  frames: { t_ms?: number; caption?: string; thumb_id?: string; thumb_data_uri?: string }[];
  cued_transcript: {
    text?: string;
    words?: { text: string; start_ms: number; end_ms: number; confidence?: number }[];
  } | null;
}
export interface ReportListResponse {
  items: ReportListItem[];
  total: number;
}
export interface ReportSearchResponse {
  items: ReportHit[];
  degraded: boolean;
}
export interface VideoListResponse {
  items: VideoListItem[];
  total: number;
}
export interface VideoSearchResponse {
  items: VideoHit[];
  degraded: boolean;
}

export interface RunListParams {
  /** The enabled chip kinds to include (agent expands to agent+subagent); omit for all. */
  kinds?: string[];
  excludeSweeps?: boolean;
  /** ISO floor for the date-range filter; omit for all time. */
  since?: string;
  limit?: number;
}

/** A row in the run log list (GET /api/runs). */
export interface RunSummary {
  id: string;
  /** agent | integration | pipeline — drives the kind chip. */
  kind: string;
  status: RunStatus;
  /** The pipeline (or its trigger's pipeline) names the run; agent runs read "agent". */
  name: string;
  started_at: string;
  /** null while still running — no honest end yet. */
  duration_ms: number | null;
  step_count: number;
  cost_tokens: number;
  /** The first failing step's name; null unless status is "error". */
  last_error: string | null;
  /** A live "processed X of Y" line while the run is in flight; null once it closes. */
  progress_note: string | null;
}

/** One node in a run's step tree (the split-panel; GET /api/runs/{id}). */
export interface RunStepView {
  idx: number;
  /** model | tool | job — drives the step-kind chip. */
  kind: string;
  name: string;
  ok: boolean;
  cost_tokens: number;
  /** The executor job this step enqueued, when any. */
  job_id: string | null;
  /** A failing step's error text; null on a successful step. */
  error: string | null;
  /** The step's captured structured-log trace (the "full logs" view) — an array of
   * compact event objects, or null/absent for a step that recorded none. */
  detail?: Record<string, unknown>[] | null;
}

export interface RunDetail {
  id: string;
  kind: string;
  status: RunStatus;
  name: string;
  started_at: string;
  duration_ms: number | null;
  step_count: number;
  cost_tokens: number;
  stop_reason: string | null;
  /** A live "processed X of Y" line while the run is in flight; null once it closes. */
  progress_note: string | null;
  steps: RunStepView[];
}

// ===== Phase 5: the Automations operator surface (the Ops "Workflow" screen) =====
// Mirrors backend/src/jbrain/api/ops.py's /ops/automations + /ops/actions 1:1 —
// the engine config is owner-only.

/** One ordered step of an automation's pipeline, resolved through the action
 * registry so the card renders the cost-class chip + description. */
export interface AutomationStep {
  action: string;
  cost_class: string;
  description: string;
  /** False when the pipeline names an action the registry doesn't carry (drift). */
  known: boolean;
}

/** A run-log row for one automation's recent runs (the expanded card). */
export interface AutomationRun {
  id: string;
  status: RunStatus;
  started_at: string;
  duration_ms: number | null;
  /** A failed run's first-error hint; null unless status is "error". */
  last_error: string | null;
}

/** One "when X -> run Y" card. `kind` is on_event (auto, not manually fireable)
 * or schedule; `group` buckets it into the surface's sections by subject
 * (note lifecycle / wiki / background maintenance). */
export interface Automation {
  trigger_id: string;
  kind: "on_event" | "schedule";
  group: "note" | "wiki" | "maintenance";
  pipeline: string;
  enabled: boolean;
  /** Manually fireable (a sweep/reconciler). Event triggers are never manual. */
  manual: boolean;
  steps: AutomationStep[];
  recent_runs: AutomationRun[];
  /** Event-bound: the event type that fires it. null for schedules. */
  on_event: string | null;
  /** Schedule-bound: the schedule to toggle alongside the trigger. null for events. */
  schedule_id: string | null;
  interval_seconds: number | null;
  next_run_at: string | null;
  last_run_at: string | null;
  /** The task-style schedule spec the owner edits on a sweep card (null for events).
   * `interval` keeps the legacy fixed cadence; on_demand/once/repeat mirror a task. */
  schedule_kind: ScheduleSpecKind | null;
  schedule_freq: ScheduleFreq | null;
  schedule_days: number[];
  schedule_time: string | null;
  run_at: string | null;
  timezone: string | null;
}

/** A schedule's timing kind: the legacy fixed `interval` plus the task spec kinds. */
export type ScheduleSpecKind = "interval" | "on_demand" | "once" | "repeat";

/** PUT /api/ops/schedules/{id} body — replace a schedule's timing spec. Mirrors the
 * backend's ScheduleBody; cross-field rules are enforced server-side. */
export interface ScheduleInput {
  schedule_kind: ScheduleSpecKind;
  interval_seconds: number | null;
  schedule_freq: ScheduleFreq | null;
  schedule_days: number[];
  schedule_time: string | null;
  run_at: string | null;
  timezone: string;
}

/** A Catalog row: a registered action's metadata + whether it's seeded in app.actions. */
export interface CatalogAction {
  name: string;
  cost_class: string;
  domain_optional: boolean;
  mutating: boolean;
  description: string;
  seeded: boolean;
}

export interface AutomationsResponse {
  automations: Automation[];
  actions: CatalogAction[];
}

// ===== Tasks: saved prompts that spawn an agent session (docs/mocks/tasks-launcher) =====

export type TaskAgent = "jerv" | "curator" | "teacher" | "archivist" | "jmolt_observer";
/** The fourth kind, `on_command`, is fired by a verified radio packet rather than the
 * clock (docs/plans/APRS_CONTROL_PLAN.md P4) — so it never carries a next-run time. */
export type ScheduleKind =
  | "on_demand"
  | "once"
  | "repeat"
  | "on_command"
  | "on_place"
  | "on_device";
/** Arriving at ("enter") or leaving ("exit") a saved place, for an `on_place` task. */
export type PlaceTransition = "enter" | "exit";
/** A watched home-network device going offline or coming back online, for an `on_device`
 * task (docs/plans/LAN_DEVICES_PLAN.md). */
export type DeviceTransition = "online" | "offline";

/** One "only if" piece of a task's trigger (backend tasks/conditions.py). Days are 0 Sunday to
 * 6 Saturday; times are 24-hour HH:MM and a window may pass midnight; a Tile is left behind or
 * comes along, judged a few minutes after the owner leaves. */
export type RuleLeaf =
  | { kind: "days"; days: number[] }
  | { kind: "between"; from: string; until: string }
  | { kind: "tile"; tile: string; is: "behind" | "with_me" };
/** A group of pieces, every one true (`all`) or at least one (`any`); groups nest. */
export type RuleGroup = { all: RuleNode[] } | { any: RuleNode[] };
export type RuleNode = RuleLeaf | RuleGroup;

/** What the box read from the owner's own words for a trigger: nothing saved yet. */
export interface RuleDraft {
  transition: PlaceTransition;
  place_entity_id: string | null;
  place_tile_uuid: string | null;
  conditions: RuleGroup | null;
  /** The guesses it made, to check ("the morning read as 5 AM to noon"). */
  assumed: string[];
  /** Names it heard that match no saved place or Tile. */
  unknown: string[];
  /** The words named the owner as who moves (not a Tile it couldn't match). */
  who_is_me: boolean;
}
export type ScheduleFreq = "daily" | "weekdays" | "weekly";

/** A saved task — a prompt + persona + schedule + delivery. `next_run_at`/`last_run_at`
 * are server-computed; the editor sends only the spec. */
/** An owner-named bucket the Tasks surface sorts tasks into (GUI Direction B —
 * docs/mocks/task-grouping/). `position` orders the buckets themselves. */
export interface TaskGroup {
  id: string;
  name: string;
  position: number;
}

export interface Task {
  id: string;
  /** The owner-named bucket this task sits in; null = the trailing "Ungrouped"
   * section. `position` is its 0-based rank within that bucket. Both are written by
   * the reorder endpoint (a within-group drag or a "Move to…"). */
  group_id: string | null;
  position: number;
  name: string;
  prompt: string;
  agent: TaskAgent;
  domain_scopes: string[];
  schedule_kind: ScheduleKind;
  schedule_freq: ScheduleFreq | null;
  /** Sunday=0 … Saturday=6, for a weekly repeat. */
  schedule_days: number[];
  /** "HH:MM" local time for a repeat. */
  schedule_time: string | null;
  /** ISO instant for a one-off. */
  run_at: string | null;
  timezone: string;
  enabled: boolean;
  notify_push: boolean;
  home_card: boolean;
  /** The word a radio command is fired by (`on_command` only), upper-cased. */
  command_word: string | null;
  /** A filter on who may fire it, never an authenticator — a callsign is plain bytes
   * in a frame and forges trivially. Bare call = any SSID of that operator. */
  command_callsign: string | null;
  /** The arming window: when the command is LISTENING (not when it runs). Empty days
   * plus no times means always, while the task is enabled. */
  command_days: number[];
  command_from: string | null;
  command_until: string | null;
  /** Disarms itself after firing once — the delivery-driver command. */
  command_once: boolean;
  /** How many codes have been spent, and how many attempts have failed since the last
   * success. The KEY is never sent to the client — a rotate returns it once. */
  command_counter: number;
  command_failures: number;
  /** Too many failures: the command accepts nothing until the owner unlocks it. */
  command_locked: boolean;
  command_last_at: string | null;
  /** The saved place and the crossing that fire an `on_place` task. */
  place_entity_id?: string | null;
  place_transition?: PlaceTransition | null;
  /** One of the owner's Tiles whose crossing fires it; null for the owner's own phone. */
  place_tile_uuid?: string | null;
  /** The "only if" rule a crossing must also meet; null runs on every crossing. */
  conditions?: RuleGroup | null;
  /** The watched device and the change that fire an `on_device` task; the device is null
   * once the owner stopped watching it. */
  device_id?: string | null;
  device_transition?: DeviceTransition | null;
  next_run_at: string | null;
  last_run_at: string | null;
  /** The most recent run, embedded by the server so the card's "latest result" band
   * renders (and opens its session) without a per-card fetch. Null until first run. */
  latest_run: TaskRun | null;
  /** A run of this task is in flight on the box right now (scheduled or Run now) — what
   * shows the card's Stop. `latest_run` never says so: it only holds finished runs. */
  running: boolean;
  /** What its runs may do without a card, and which tool groups are off (jerv only). */
  allowances?: TaskAllowances;
}

/** A task's "without asking" and tool switches. Each allowance lasts 30 minutes from a run's
 * start, in that run's own chat only; the box refuses unknown keys and groups. */
export interface TaskAllowances {
  cast_tvs: string[];
  /** Search past chats without the card, for the same window. */
  search_chats?: boolean;
  /** Shared pads its runs may use, by pad id, for the same window. */
  shared_pads?: Record<string, "read" | "edit">;
  /** The task's own pad, which only its runs write, kept between runs. */
  task_pad?: boolean;
  /** The food log alone with health statistics off; on unless switched off. */
  food_log?: boolean;
  /** The owner's own data a run reads only once switched on in Without asking, the reverse of
   * `tools_off`: health statistics and location history. */
  tools_on?: ("health" | "location")[];
  tools_off: (
    | "web"
    | "cast"
    | "chats"
    | "making"
    | "reminders"
    | "radio"
    | "pc"
    | "cameras"
    | "helpers"
  )[];
}

/** The create/replace payload — the spec the editor authors (server computes the rest). */
export interface TaskInput {
  name: string;
  prompt: string;
  agent: TaskAgent;
  domain_scopes: string[];
  schedule_kind: ScheduleKind;
  schedule_freq: ScheduleFreq | null;
  schedule_days: number[];
  schedule_time: string | null;
  run_at: string | null;
  timezone: string;
  enabled: boolean;
  notify_push: boolean;
  home_card: boolean;
  /** The radio command (`on_command` only). There is deliberately no key field: the
   * box generates the secret, so one never travels in a request body. */
  command_word: string | null;
  command_callsign: string | null;
  command_days: number[];
  command_from: string | null;
  command_until: string | null;
  command_once: boolean;
  place_entity_id?: string | null;
  place_transition?: PlaceTransition | null;
  place_tile_uuid?: string | null;
  conditions?: RuleGroup | null;
  device_id?: string | null;
  device_transition?: DeviceTransition | null;
  allowances?: TaskAllowances;
}

/** A freshly generated command key, returned exactly once by a rotate. The box keeps
 * no copy the owner can read back — losing it means rotating again. */
export interface CommandKey {
  word: string;
  key: string;
}

/** One execution of a task — links to the agent session it produced. */
/** A file a standing task hands every run, read only (TASK_ATTACHMENTS_PLAN.md): a fixed copy
 *  made when the owner added it. */
export interface TaskAttachment {
  id: string;
  name: string;
  note: string;
  read_at_start: boolean;
  filename: string;
  media_type: string;
  size_bytes: number;
  /** Text, so it may be read at the start of a run. */
  is_text: boolean;
  /** Where the copy came from: `{from: "upload"}`, or a chat or Kept entry with its title. */
  source: { from?: string; chat_title?: string; key?: string; title?: string };
  created_at: string;
  updated_at: string;
}

/** Something the picker offers: a chat's artifact by key, or a Kept entry by id. `allowed` is
 *  false when the task's runs can't read it (a health chat's file for a Jerv task). */
export interface AttachableItem {
  key: string;
  kind: string;
  title: string;
  allowed: boolean;
  kept_id?: string | null;
}

export interface AttachableGroup {
  chat_id: string | null;
  title: string;
  at: string | null;
  items: AttachableItem[];
}

/** The task whose run opened a chat, for its shelf's *Add to the task*. */
export interface ChatTask {
  task_id: string;
  name: string;
  /** How many files the task holds now, so a full one is said before a refusal. */
  count: number;
}

export interface AttachPick {
  chat_id?: string;
  key?: string;
  kept_id?: string;
}

export interface AttachPickResult {
  added: TaskAttachment[];
  refused: { ref: string; why: string }[];
}

export interface TaskRun {
  id: string;
  task_id: string;
  session_id: string | null;
  status: RunStatus;
  trigger: "schedule" | "manual" | "command";
  /** A short excerpt of the answer (owner-only). */
  summary: string;
  error: string | null;
  step_count: number;
  cost_tokens: number;
  started_at: string;
  ended_at: string | null;
}

// ===== Phase 6: the wiki — the read-only article reader (docs/mocks/wiki-*) =====
// The wiki is machine-written from notes; the reader renders it current-only and
// read-only, every claim carrying a numbered citation back to its source note.

/** One infobox field: a label and its value, with the citations it carries.
 * `link` flags a wiki→wiki cross-link; `redLink` marks one with no article yet
 * (the muted dotted treatment). Both are presentational hints only here. */
export interface WikiInfoboxField {
  label: string;
  value: string;
  /** Citation numbers this field cites (the [n] superscripts after the value). */
  citations: number[];
  /** Renders the value as a wiki cross-link (steel). */
  link?: boolean;
  /** Renders as a "no article yet" red-link (muted, dotted). */
  redLink?: boolean;
}

/** A Talk-board post (mock B). `author` is one of the three voices; `source` backs the source
 * card and `outcome` the green outcome chip; `rev` is the Build-log "rev N" (else null). */
export interface WikiTalkPost {
  id: string;
  author: "owner" | "editor" | "builder";
  body: string;
  source: { note_id: string; meta: string; snippet: string; domain: string } | null;
  outcome: string | null;
  created_at: string;
  rev: number | null;
}

/** A Talk thread: an owner `discussion` topic (with open/resolved status) or the auto
 * `build_log` topic (with `meta` = "auto · N entries"). */
export interface WikiTalkTopic {
  id: string;
  kind: "discussion" | "build_log";
  title: string;
  status: "open" | "resolved";
  meta: string | null;
  posts: WikiTalkPost[];
}

export interface WikiTalkOut {
  title: string;
  topics: WikiTalkTopic[];
}

/** The infobox: either an entity-type disc OR an owner-added photo slot. */
export interface WikiInfobox {
  title: string;
  /** Entity kind for the type disc (see entities/kinds). Omit when `photo`. */
  kind?: string;
  /** True to render the owner-added photo slot instead of the type disc. */
  photo?: boolean;
  /** Where to load the owner photo from (GET /api/wiki/{id}/image). Set iff `photo`. */
  image_url?: string | null;
  fields: WikiInfoboxField[];
}

/** One run of article prose: plain text, OR text carrying inline [n] markers
 * the renderer turns into citation buttons. The body renderer reads `text`
 * for the [n] markers, so a paragraph is just its raw string. */
export interface WikiParagraph {
  kind: "p";
  /** Prose with inline `[n]` citation markers (e.g. "…in Brookline.[9]"). */
  text: string;
}

export interface WikiList {
  kind: "ul";
  /** Each item is prose with inline `[n]` markers. */
  items: string[];
}

export interface WikiTable {
  kind: "table";
  header: string[];
  /** Each row's cells are prose with inline `[n]` markers. */
  rows: string[][];
}

export type WikiBlock = WikiParagraph | WikiList | WikiTable;

/** A type-guided section (H2): a domain dot + label, prose/list/table blocks,
 * and nested subsections (H3). */
export interface WikiSection {
  heading: string;
  /** Backend domain code (general | health | finance | …) — drives the dot. */
  domain: string;
  blocks: WikiBlock[];
  subsections?: WikiSubsection[];
}

/** A nested subsection (H3) under a section: heading + blocks, no further nest. */
export interface WikiSubsection {
  heading: string;
  blocks: WikiBlock[];
}

/** One numbered reference: the source note's provenance + snippet. `n` is the
 * citation number the [n] superscripts and the References list share. */
export interface WikiReference {
  n: number;
  /** The cited note id, for a future "open the note" jump (unused in B1). */
  note_id: string;
  /** Human provenance line, e.g. "Note · May 2, 2018". */
  meta: string;
  domain: string;
  /** The cited snippet; may carry literal <mark> around the cited words. */
  snippet: string;
}

export interface WikiArticleOut {
  id: string;
  title: string;
  /** The gray one-liner under the title (e.g. "Person · pediatrician · …"). */
  subtitle: string;
  infobox: WikiInfobox;
  /** The opening prose paragraph(s), with inline [n] markers. */
  lead: WikiParagraph[];
  sections: WikiSection[];
  references: WikiReference[];
}

export type SearchMatch = "semantic" | "keyword" | "both";

/** A note/passage hit — the Phase-2 result shape. `kind: "note"` discriminates it
 * from the wiki leg in the merged result list. */
export interface SearchResult {
  kind: "note";
  note_id: string;
  chunk_id: string;
  snippet: string;
  match: SearchMatch;
  score: number;
  domain: string;
  destination: string | null;
  created_at: string;
  body_preview: string;
  attachment_count: number;
  source_kind: string;
  source_anchor: string | null;
}

/** A wiki-article hit from the search wiki leg (dense over `wiki_index` + FTS over
 * `wiki_revisions.body_tsv`, RLS-scoped server-side). Articles usually out-answer a
 * raw passage, so they rank as the headline result above note hits. */
export interface WikiSearchResult {
  kind: "wiki";
  article_id: string;
  title: string;
  /** The 1–2 sentence `lead_summary` blurb, shown under the title. */
  blurb: string;
  /** Entity kind → the type disc/glyph (people=steel, orgs=violet, …). */
  entity_kind: string;
  /** The matched section's domain — drives the domain chip. */
  domain: string;
  /** The matched body snippet; may carry literal <mark> around the matched words. */
  snippet: string;
  match: SearchMatch;
  score: number;
}

/** One row in the merged result list: a note passage or a wiki article. */
export type SearchHit = SearchResult | WikiSearchResult;

export interface SearchOut {
  degraded: boolean;
  results: SearchHit[];
}

// ----- The wiki landing (Phase 6, Wave B2a — docs/mocks/wiki-landing-a-*.html) -----

/** A landing entry: an article reference rendered as a row/card. */
export interface WikiLandingEntry {
  id: string;
  title: string;
  /** Entity kind → the type disc/glyph + accent. */
  kind: string;
  /** The matched section/article domain (drives nothing visible yet; kept for parity). */
  domain: string;
  /** The per-article `lead_summary` blurb (≤2 lines, clamped in CSS). */
  blurb: string;
}

/** "Recently updated" carries a human "when" line from the last build. */
export interface WikiRecentEntry extends WikiLandingEntry {
  when: string;
}

/** "Most connected" carries the inbound link count (computed post-RLS). */
export interface WikiHubEntry extends WikiLandingEntry {
  links: number;
}

/** "Browse by type": the canonical type label + its A–Z entries. */
export interface WikiTypeGroup {
  type: string;
  entries: WikiLandingEntry[];
}

/** The wiki landing payload: search-first rails over the article set. */
export interface WikiLandingOut {
  recent: WikiRecentEntry[];
  hubs: WikiHubEntry[];
  groups: WikiTypeGroup[];
}

// ----- JPet: the family wall pet (docs/archive/JPET_V3_PLAN.md) -----
/** One step of the pet's action script (wire mirror of the backend `Step`). */
export interface PetStep {
  action: string;
  target?: string;
  destination?: string;
  duration_ms?: number;
  emotion?: string;
}

export interface PetState {
  name: string;
  domain: string;
  mood: string;
  emotion: string;
  speech: string | null;
  asleep: boolean;
  pos_x: number;
  pos_z: number;
  target_x: number;
  target_z: number;
  facing: number;
  action: string;
  /** The pet's current color (a named color or "rainbow"); null = default palette. */
  color: string | null;
  /** The bounded, ordered action script the wall plays out (v2). */
  script: PetStep[];
  /** The room object the pet is currently holding, or null. */
  carrying: string | null;
  /** Day/night light state (the light_switch toggles it). */
  lights_on: boolean;
  /** Room props the pet can target/carry: {kind: [x, z]} in normalized floor coords. */
  objects: Record<string, [number, number]>;
  /** Ephemeral effects. Present on `GET /api/pet`, but **dropped from `/api/pet/stream`
   *  frames** (`api/pet.py` builds SSE payloads with no effects argument) — which is why the
   *  wall polls at 1 Hz instead of subscribing, and why any surface that needs the creature
   *  form has to poll too. Optional so a stream frame type-checks. */
  pet_form?: string;
  pet_scale?: number;
  pet_scene?: string;
  object_colors?: Record<string, string>;
  object_scales?: Record<string, number>;
}

/** A kid play-button (each expands to a canned script), `say` (freeform → talk brain),
 * `color` (recolor from the phone palette), or the parent `move` (send the pet to a raw
 * floor point). */
export type PetAction =
  | "dance"
  | "spin"
  | "jump"
  | "wave"
  | "wiggle"
  | "chase"
  | "hide"
  | "beep"
  | "come"
  | "sleep"
  | "wake"
  | "eat"
  | "lights"
  | "jumprope"
  | "music"
  | "guitar"
  | "sing"
  | "fart"
  | "burp"
  | "say"
  | "move"
  | "color";

export interface PetCommand {
  action: PetAction;
  /** Normalized floor coords in [-1, 1] — only read for `move`. */
  x?: number;
  z?: number;
  /** What the child said (`say`), or the color name (`color`). */
  text?: string;
}

/** What Record was asked to keep. `captions` is the transcript of the same reception
 *  and **no audio at all** — instead of the clip, not alongside it, because there is one
 *  radio and one capture at a time. */
export type SdrRecordKind = "audio" | "captions";

/** One stored recording (docs/plans/SDR_RECORDING_PLAN.md §3). A recording is a FILE:
 *  a frequency, a mode, a bandwidth, a time, a length and a size. */
export interface SdrRecording {
  id: string;
  started_at: string;
  ended_at: string | null;
  /** What the clip IS now. */
  duration_s: number;
  /** What was originally captured. `duration_s < captured_s` is what makes a row
   *  "trimmed" — a derived fact rather than a flag that can drift out of step with the
   *  audio it describes. */
  captured_s: number;
  /** The settings at the moment Record was pressed. A retune does not restart the
   *  pipeline, so a clip may span a frequency change; the row states where it began. */
  frequency_hz: number;
  mode: string;
  bandwidth_hz: number | null;
  gain?: string | null;
  serial?: string | null;
  /** Which kind of recording this row is: a clip, or the closed captions of the same
   *  reception and no audio at all. Absent from an api older than the long press. */
  kind?: SdrRecordKind;
  /** The api sends **null** on a captions row, along with `peaks` and the blob behind
   *  them: there is no file, so there is nothing measured — never 0, which would read as
   *  an empty clip rather than as a recording that is not a clip. Read it through
   *  `isSdrClip`, which is the one place that decides whether a row has audio at all. */
  bytes: number | null;
  /** The level envelope the trim sheet draws, 0..1, computed on the box at stop and
   *  again after a trim — so the waveform can never disagree with the clip.
   *
   *  Optional because the LIST route's projection omits it — 400 floats a row would
   *  dwarf a hundred-row response — so a row that arrived from the library has none and
   *  the trim sheet fetches the one clip it is open on (`getSdrRecording`, the by-id
   *  route). A box older than that route, or a clip whose decode failed, answers without
   *  an envelope even there; a sheet without one draws a flat picture and says so rather
   *  than inventing one. See SdrTrimSheet. */
  peaks?: number[];
  /** What was said. On a captions row it is the whole artifact — there is no clip under
   *  it — and it carries the per-word timings `AudioTranscript.tsx` tints. An audio row
   *  has none until a clip can be transcribed after the fact, which is still unbuilt. */
  transcript?: { text?: string | null; words?: unknown[]; duration_ms?: number | null } | null;
  /** Whether the box HAS a transcript, which is all the LIST carries: the text itself
   *  comes with the by-id row. The field is here so a reader of this type does not
   *  conclude a list row with no `transcript` was never transcribed. */
  has_transcript?: boolean;
  transcribed_at?: string | null;
}

/** A recording that HAS a file behind it, with its size narrowed to a real number.
 *
 *  The player, the download link and the whole trim sheet are written for a clip and
 *  cannot be given anything else. Saying so in the type is what makes that a compile
 *  error rather than a `0 kB` printed under a recording nobody ever measured. */
export type SdrClip = SdrRecording & { bytes: number };

/** Whether a row is a clip — asked once, because the answer drives four affordances.
 *
 *  Play, download, trim and the size in the row's meta all hang on it, and four separate
 *  `kind` checks is four chances for one of them to go on assuming an MP3. `bytes` is
 *  checked as well as the kind so a row from an api that predates the swap — which has
 *  no `kind` at all — is still refused if it somehow arrives with no size. */
export function isSdrClip(row: SdrRecording): row is SdrClip {
  return row.kind !== "captions" && row.bytes !== null;
}

/** What the library reads, in one document: the rows and what they cost.
 *
 *  `usage` rides with the list rather than living on its own route because the header's
 *  meter and the rows under it are one reading — fetched apart, the total could disagree
 *  with the sum of what is on screen. */
export interface SdrRecordingsPage {
  recordings: SdrRecording[];
  usage: {
    bytes: number;
    count: number;
    /** How much trimming has actually given back. **Nothing expires** — there is no
     *  retention prune — so this is the only number that argues for the feature. */
    reclaimed_bytes: number;
  };
}

/** What a trim actually did. `cut` is the frame-boundary window the server landed on,
 *  which is within 72 ms of what the handles asked for. */
export interface SdrTrimResult {
  recording: SdrRecording;
  cut: { start_s: number; end_s: number };
  usage: SdrRecordingsPage["usage"];
}

/** A delete's answer: the meter, so it moves with the list rather than a poll later. */
export interface SdrUsageResult {
  deleted: boolean;
  usage: SdrRecordingsPage["usage"];
}

/** The answer to `POST /sdr/record`. Idempotent both ways, so `recording` is simply
 *  what is running afterwards — null once a capture has stopped — and `saved` is the row
 *  that just landed, when this call is what landed it. */
export interface SdrRecordResult {
  recording: SdrRecordingState | null;
  saved?: SdrRecording | null;
}

/** One state's map places on the box (`app.map_regions`). */
export interface MapRegion {
  code: string;
  name: string;
  status: "loading" | "ready" | "failed";
  release: string;
  place_count: number;
  error: string;
  started_at: string;
  finished_at: string | null;
}

/** How far the running download has got, as the box knows it. `percent` is DuckDB's share of
 *  the scan done, null while it has no figure yet; it holds its last figure through the save. */
export interface MapPlacesProgress {
  step: "release" | "reading" | "saving";
  places: number;
  percent: number | null;
}

/** One of the box's medical tables (Server settings → Medicines & conditions). */
export interface MedicalRefSource {
  id: "rxnorm" | "medlineplus";
  title: string;
  license: string;
  size_bytes: number;
  state: "idle" | "downloading" | "importing" | "ready" | "failed";
  bytes_done: number;
  bytes_total: number;
  rows: number;
  release: string;
  error: string;
  finished_at: string | null;
}

export interface MapPlaces {
  regions: MapRegion[];
  states: { code: string; name: string }[];
  busy: string;
  /** Absent from a box older than the bar. */
  progress?: MapPlacesProgress | null;
}

export class ApiError extends Error {
  readonly status: number;
  /** The box's `Retry-After`, in ms, when it says to send the same request again shortly. */
  readonly retryAfterMs: number | null;

  constructor(status: number, message: string, retryAfterMs: number | null = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.retryAfterMs = retryAfterMs;
  }
}

/** `Retry-After` in seconds (the only form the box sends), else null. */
function retryAfterMs(response: Response): number | null {
  const said = response.headers?.get?.("retry-after");
  const seconds = said ? Number(said) : Number.NaN;
  return Number.isFinite(seconds) && seconds >= 0 ? seconds * 1000 : null;
}

type UnauthorizedHandler = () => void;

let unauthorizedHandler: UnauthorizedHandler | null = null;

export function setUnauthorizedHandler(handler: UnauthorizedHandler | null): void {
  unauthorizedHandler = handler;
}

/** One streamed reply's frame times on this device; the box logs it as `client.stream_frames`. */
export interface StreamFrames {
  turns: number;
  duration_ms: number;
  frames: number;
  p50_ms: number;
  p95_ms: number;
  max_ms: number;
  over_50ms: number;
}

export const MOCK_MODE = import.meta.env.VITE_MOCK === "1";

// Resolve `fetch` at call time so test stubs (vi.stubGlobal) take effect.
const liveFetch: typeof fetch = (input, init) => fetch(input, init);

let transportPromise: Promise<typeof fetch> | null = null;
function getTransport(): Promise<typeof fetch> {
  transportPromise ??= MOCK_MODE
    ? import("./mock").then((m) => m.mockFetch)
    : Promise.resolve(liveFetch);
  return transportPromise;
}

function abortAfter(ms: number): AbortSignal {
  const ctl = new AbortController();
  setTimeout(() => ctl.abort(), ms);
  return ctl.signal;
}

function request(path: string, init?: RequestInit): Promise<Response> {
  // The body read counts too: on a slow link a big JSON body lands well after its headers,
  // and a surface waiting on its rows' reads must wait for the data, not the status line.
  return track(
    send(path, init).then((response) => {
      for (const read of ["json", "text", "blob"] as const) {
        if (typeof response[read] !== "function") continue;
        const own = response[read].bind(response) as () => Promise<unknown>;
        Object.defineProperty(response, read, { value: () => track(own()) });
      }
      return response;
    }),
  );
}

async function send(path: string, init?: RequestInit): Promise<Response> {
  const transport = await getTransport();
  const response = await transport(path, { credentials: "same-origin", ...init });
  if (response.status === 401) {
    unauthorizedHandler?.();
    throw new ApiError(401, "Not authenticated");
  }
  if (!response.ok) {
    // Surface the backend's actionable message (FastAPI's `{detail}`) instead of a
    // bare status — e.g. "the FLUX.2 [klein] image model isn't installed…". Falls back
    // to the status when the body isn't a JSON detail.
    throw new ApiError(response.status, await errorDetail(response), retryAfterMs(response));
  }
  return response;
}

/** A 202 with no JSON body still counts as a plain act. */
async function lifecycleResult(response: Response): Promise<MinecraftLifecycleResult> {
  try {
    const body = (await response.json()) as MinecraftLifecycleResult;
    return body && typeof body === "object" ? body : { action: "" };
  } catch {
    return { action: "" };
  }
}

async function errorDetail(response: Response): Promise<string> {
  try {
    const body = (await response.clone().json()) as { detail?: unknown };
    if (typeof body.detail === "string" && body.detail.trim()) return body.detail;
    // A validation failure's detail is a LIST of `{loc, msg, type}`, which used to fall through
    // to "Request failed: 422" — a parent told nothing about the message he typed.
    if (Array.isArray(body.detail)) {
      const said = body.detail
        .map((d: unknown) =>
          d && typeof d === "object" && typeof (d as { msg?: unknown }).msg === "string"
            ? (d as { msg: string }).msg.trim()
            : "",
        )
        .filter(Boolean);
      if (said.length) return said.join("; ");
    }
  } catch {
    // not a JSON body — fall through to the status line
  }
  return `Request failed: ${response.status}`;
}

function jsonInit(method: string, body: unknown): RequestInit {
  return {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
}

/** A Minecraft backup's download: a plain link, so the browser streams it to disk and the
 *  box records the download (the only copy that leaves it). */
export function minecraftBackupFileUrl(name: string): string {
  return `/api/minecraft/backups/${encodeURIComponent(name)}/file`;
}

/** A task attachment's file, to open: served as a download, never sniffed into a page. */
export function taskAttachmentFileUrl(taskId: string, attachmentId: string): string {
  return `/api/tasks/${encodeURIComponent(taskId)}/attachments/${encodeURIComponent(attachmentId)}/file`;
}

/** Send one file as a form with upload progress, saying the box's refusals in words: the
 *  chat shelf and a task's attachments both take files up to 512 MB. */
function uploadWithProgress<T>(
  method: "POST" | "PUT",
  path: string,
  file: File,
  onProgress: (sent: number, total: number) => void,
  words: { tooBig: string; badType: string },
): Promise<T> {
  const form = new FormData();
  form.append("file", file, file.name);
  if (MOCK_MODE) return mockUpload<T>(path, file, onProgress, undefined, form, method);
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    let settled = false;
    const fail = (err: Error) => {
      if (settled) return;
      settled = true;
      reject(err);
    };
    xhr.open(method, path);
    xhr.withCredentials = true;
    xhr.upload.onprogress = (event) => {
      onProgress(event.loaded, event.lengthComputable ? event.total : file.size);
    };
    xhr.onload = () => {
      let body: unknown = null;
      try {
        body = JSON.parse(xhr.responseText);
      } catch {
        // not JSON — the status line speaks for it below
      }
      const detail = (body as { detail?: unknown } | null)?.detail;
      if (xhr.status === 401) {
        unauthorizedHandler?.();
        fail(new ApiError(401, "Not authenticated"));
      } else if (xhr.status === 413) {
        fail(new ApiError(413, words.tooBig));
      } else if (xhr.status === 415) {
        fail(new ApiError(415, words.badType));
      } else if (xhr.status < 200 || xhr.status >= 300) {
        fail(
          new ApiError(
            xhr.status,
            typeof detail === "string" && detail.trim() ? detail : `Request failed: ${xhr.status}`,
          ),
        );
      } else if (!settled) {
        settled = true;
        resolve(body as T);
      }
    };
    xhr.onerror = () => fail(new ApiError(0, "the connection dropped during the upload"));
    xhr.ontimeout = () => fail(new ApiError(0, "the upload timed out"));
    xhr.onloadend = () => fail(new ApiError(0, "the upload ended without an answer"));
    xhr.send(form);
  });
}

/** dev:mock has no XHR backend, so the upload's progress is paced here and the answer
 *  comes from the mock transport like any other request. */
async function mockUpload<T>(
  path: string,
  file: Blob,
  onProgress: (sent: number, total: number) => void,
  signal?: AbortSignal,
  body: BodyInit = file,
  method = "POST",
): Promise<T> {
  for (let i = 1; i <= 10; i++) {
    await new Promise((r) => setTimeout(r, 250));
    if (signal?.aborted) throw new DOMException("The upload was canceled.", "AbortError");
    onProgress(Math.round((file.size * i) / 10), file.size);
  }
  const response = await request(path, { method, body });
  return (await response.json()) as T;
}

export function attachmentUrl(id: string): string {
  return `/api/attachments/${encodeURIComponent(id)}`;
}

/** A meal's photo: the note attachment it was saved as. Mock dev has no attachment route, so
 *  there it is the picture just taken, or a drawn plate for a seeded meal. */
export function foodPhotoUrl(id: string): string {
  if (MOCK_MODE) return mockFoodPhotoUrl(id);
  return attachmentUrl(id);
}

/** A kept file from a deleted chat, served from the Kept shelf. */
export function keptFileUrl(id: string): string {
  return `/api/kept/${encodeURIComponent(id)}/file`;
}

/** Download URL for a chat attachment (distinct from a note attachment's path). */
export function chatAttachmentUrl(id: string): string {
  return `/api/chat-attachments/${encodeURIComponent(id)}`;
}

/** The two widths the box makes small versions at: a list tile and a chat card. */
export type SmallWidth = 640 | 1280;

/** A photo or video upload's small WebP, made on the box (MEDIA_CACHE_PLAN C2); 404s for a
 * file that isn't a picture. Lists and chats show this; the full file loads only on open. */
export function chatAttachmentSmallUrl(id: string, width: SmallWidth = 640): string {
  if (MOCK_MODE) return chatAttachmentUrl(id);
  return `/api/chat-attachments/${encodeURIComponent(id)}/small/${width}`;
}

/** The two widths the box draws a PDF's pages at: a phone at fit width, and zoomed in. */
export type PdfPageWidth = 1280 | 2560;

/** One page of a PDF attachment (from 1) as a WebP drawn on the box, for the app's viewer. */
export function chatAttachmentPdfPageUrl(id: string, page: number, width: PdfPageWidth): string {
  if (MOCK_MODE) return chatAttachmentUrl(id);
  return `/api/chat-attachments/${encodeURIComponent(id)}/pdf/${page}/${width}`;
}

/** A PDF's page count and each listed page's [width, height] in points. */
export interface PdfLayout {
  pages: number;
  sizes: [number, number][];
}

/** A kept photo or video's small WebP, for the shelf's tile. */
export function keptSmallUrl(id: string, width: SmallWidth = 640): string {
  if (MOCK_MODE) return keptFileUrl(id);
  return `/api/kept/${encodeURIComponent(id)}/small/${width}`;
}

/** A frame thumbnail from a chat attachment's analyze_video result. The backend
 * validates `thumbId` against the attachment's stored frames under the firewall. */
export function chatAttachmentThumbUrl(id: string, thumbId: string): string {
  return `/api/chat-attachments/${encodeURIComponent(id)}/thumb/${encodeURIComponent(thumbId)}`;
}

export function exportFileUrl(name: string): string {
  return `/api/ops/export/file/${encodeURIComponent(name)}`;
}

/** Streamable/downloadable URL for one stored SDR recording.
 *
 *  A URL helper rather than an `api.*` method for the same reason `attachmentUrl` is: a
 *  blob never goes through `request()`, which reads the body as JSON. The api serves this
 *  with `FileResponse`, so Starlette answers HTTP Range on it — which is what makes the
 *  trim sheet's Preview able to start mid-clip instead of downloading from zero.
 *
 *  NOT the live stream. `/api/sdr/audio` is the chunked broadcast that `sdrAudio.ts`
 *  owns end to end, and its element is one-shot; a recording is a file, and every
 *  surface that plays one uses its own element against this URL. */
export function sdrRecordingUrl(id: string): string {
  return `/api/sdr/recordings/${encodeURIComponent(id)}/audio`;
}

/** One narration line `video_assets` recorded, by its manifest and its name there. Played
 *  straight from the owner-only route, as a rendered video is. */
export function narrationLineUrl(manifestId: string, name: string): string {
  return `/api/videos/assets/${encodeURIComponent(manifestId)}/narration/${encodeURIComponent(name)}`;
}

/** A rendered video's MP4, played straight from the route (it answers Range, so iOS can seek)
 *  rather than through a Blob as a track is: a video is too large to hold in memory whole. */
export function generatedVideoUrl(id: string): string {
  return `/api/videos/${encodeURIComponent(id)}/video`;
}

/** The video as a file to keep: the render's full-quality original when the stream is a
 *  lighter re-encode of it (`source_size_bytes` set), else the one file. An attachment. */
export function generatedVideoDownloadUrl(id: string): string {
  return `/api/videos/${encodeURIComponent(id)}/download`;
}

/** A generated track's audio file. */
export function generatedMusicAudioUrl(id: string): string {
  return `/api/music/generated/${encodeURIComponent(id)}/audio`;
}

export function generatedVideoPosterUrl(id: string): string {
  return `/api/videos/${encodeURIComponent(id)}/poster`;
}

// Offline stand-ins for the generated-image bytes: an `<img src>` never flows
// through `request()`/`mockFetch`, so in mock dev the by-id URLs would 404. The
// url helpers below swap in these inline-SVG data: URIs when MOCK_MODE is on,
// keyed by the same ids the mock fixture serves — never used in real builds.
// (These hex are placeholder image *content*, not theme styling.)
const svgDataUri = (svg: string): string => `data:image/svg+xml;utf8,${encodeURIComponent(svg)}`;

const MOCK_GENIMG: Record<string, string> = {
  "mock-genimg-lighthouse": svgDataUri(
    `<svg xmlns='http://www.w3.org/2000/svg' width='768' height='1024'>
      <defs><linearGradient id='g' x1='0' y1='0' x2='0' y2='1'>
        <stop offset='0' stop-color='#7a6a9a'/><stop offset='.55' stop-color='#c98a8f'/>
        <stop offset='1' stop-color='#e9c79a'/></linearGradient></defs>
      <rect width='768' height='1024' fill='url(#g)'/>
      <rect x='600' y='760' width='40' height='180' rx='6' fill='#f4ead2'/>
      <circle cx='620' cy='745' r='26' fill='#ffe9b0'/>
      <circle cx='200' cy='180' r='90' fill='#ffe9b0' opacity='.55'/></svg>`,
  ),
  "mock-genimg-lighthouse-stormy": svgDataUri(
    `<svg xmlns='http://www.w3.org/2000/svg' width='768' height='1024'>
      <defs><linearGradient id='g' x1='0' y1='0' x2='0' y2='1'>
        <stop offset='0' stop-color='#2b3242'/><stop offset='.6' stop-color='#3a4a5e'/>
        <stop offset='1' stop-color='#5a4b66'/></linearGradient></defs>
      <rect width='768' height='1024' fill='url(#g)'/>
      <polygon points='620,745 540,1024 700,1024' fill='#ffe9b0' opacity='.5'/>
      <rect x='600' y='760' width='40' height='180' rx='6' fill='#dcd2c0'/>
      <circle cx='620' cy='745' r='26' fill='#ffe9b0'/></svg>`,
  ),
};

// The image-launcher gallery/render ids (mock.ts `mock-gallery-*`/`mock-render-*`)
// have no hand-authored placeholder, so derive a deterministic gradient SVG from
// the id — the same id always yields the same stand-in, offline. (Hex is image
// *content*, not theme styling.) Only reached in MOCK_MODE.
const MOCK_GALLERY_HUES: Array<[string, string]> = [
  ["#3a3550", "#6f5b8c"],
  ["#2c4a3a", "#5a8c6f"],
  ["#2c3a4a", "#5a7a8c"],
  ["#4a3a2c", "#8c6f5a"],
  ["#43304a", "#7a5a8c"],
  ["#2c4a47", "#5a8c86"],
];
function mockLauncherSvg(id: string): string {
  let h = 0;
  for (let i = 0; i < id.length; i++) h = (h * 31 + id.charCodeAt(i)) >>> 0;
  const [a, b] = MOCK_GALLERY_HUES[h % MOCK_GALLERY_HUES.length] ?? ["#3a3550", "#6f5b8c"];
  return svgDataUri(
    `<svg xmlns='http://www.w3.org/2000/svg' width='640' height='640'>
      <defs><linearGradient id='g' x1='0' y1='0' x2='1' y2='1'>
        <stop offset='0' stop-color='${a}'/><stop offset='1' stop-color='${b}'/></linearGradient></defs>
      <rect width='640' height='640' fill='url(#g)'/>
      <circle cx='400' cy='270' r='100' fill='rgba(255,255,255,.10)'/>
      <rect x='100' y='384' width='350' height='100' rx='26' fill='rgba(0,0,0,.12)'/></svg>`,
  );
}

/** Source URL for the served result of a generated image (data-only contract:
 * the tool-view payload carries only `image_id`; the component builds this). */
export function generatedImageUrl(id: string): string {
  if (MOCK_MODE && MOCK_GENIMG[id]) return MOCK_GENIMG[id];
  if (MOCK_MODE && (id.startsWith("mock-gallery-") || id.startsWith("mock-render-")))
    return mockLauncherSvg(id);
  return `/api/images/generated/${encodeURIComponent(id)}`;
}

/** Source URL for a web citation's favicon — fetched and cached ON-BOX from the
 * site's host, so the chat shows a source logo without the client ever touching the
 * third-party host (invariant #9). A miss 404s and the chip falls back to a plain
 * initial. `host` is a bare hostname (the component derives it from the source URL). */
export function faviconUrl(host: string): string {
  if (faviconSource) return faviconSource(host);
  return `/api/agent/favicon?host=${encodeURIComponent(host)}`;
}

// The owner route is owner-gated, so a public share page re-points favicons at its own
// token-gated route. Set once, before the shell-less page renders; null = the owner route.
let faviconSource: ((host: string) => string) | null = null;

/** Serve citation favicons from somewhere other than the owner route (a share page). */
export function setFaviconSource(source: ((host: string) => string) | null): void {
  faviconSource = source;
}

// A chat reply's YouTube and X link cards read their data through the owner's on-box routes.
// A share page has no owner session, so it turns these off and its cards stay plain (still
// playable on tap) instead of failing a request per card.
let linkCardLookups = true;

export function setLinkCardLookups(on: boolean): void {
  linkCardLookups = on;
}

export interface YouTubeMeta {
  title: string;
  author: string;
}

const youtubeMetaCache = new Map<string, Promise<YouTubeMeta | null>>();

/** The title and channel of a video for its link card, or null when there's none to show
 * (lookups off, a private or not-yet-public video, the box offline). A miss is asked once
 * per page load, a failure again when a card next mounts; bypasses `request` so a miss never reads as a lost session. */
export function youtubeMeta(id: string): Promise<YouTubeMeta | null> {
  if (!linkCardLookups) return Promise.resolve(null);
  let hit = youtubeMetaCache.get(id);
  if (!hit) {
    hit = getTransport()
      .then((t) =>
        t(`/api/agent/youtube/${encodeURIComponent(id)}`, { credentials: "same-origin" }),
      )
      .then((r) => {
        if (r.ok) return r.json() as Promise<YouTubeMeta>;
        // Only a 404 is an answer about the video; anything else is asked again by the next card.
        if (r.status !== 404) youtubeMetaCache.delete(id);
        return null;
      })
      .catch(() => {
        youtubeMetaCache.delete(id);
        return null;
      });
    youtubeMetaCache.set(id, hit);
  }
  return hit;
}

export interface XPostMeta {
  author: string;
  handle: string;
  text: string;
  media: boolean;
}

const xPostMetaCache = new Map<string, Promise<XPostMeta | null>>();

/** The author and words of an X post for its card, or null when there's none to show
 * (lookups off, a deleted or protected post, the box offline). Cached like `youtubeMeta`. */
export function xPostMeta(id: string): Promise<XPostMeta | null> {
  if (!linkCardLookups) return Promise.resolve(null);
  let hit = xPostMetaCache.get(id);
  if (!hit) {
    hit = getTransport()
      .then((t) => t(`/api/agent/x/${encodeURIComponent(id)}`, { credentials: "same-origin" }))
      .then((r) => {
        if (r.ok) return r.json() as Promise<XPostMeta>;
        if (r.status !== 404) xPostMetaCache.delete(id);
        return null;
      })
      .catch(() => {
        xPostMetaCache.delete(id);
        return null;
      });
    xPostMetaCache.set(id, hit);
  }
  return hit;
}

/** The on-box thumbnail for a video's link card, or null when lookups are off. */
export function youtubeThumbUrl(id: string): string | null {
  return linkCardLookups ? `/api/agent/youtube/${encodeURIComponent(id)}/thumbnail` : null;
}

/** A small WebP of a generated image for the gallery grid; the lightbox and the
 * edit source keep the full-size `generatedImageUrl`. */
export function generatedImageThumbUrl(id: string): string {
  if (MOCK_MODE) return generatedImageUrl(id);
  return `/api/images/generated/${encodeURIComponent(id)}/thumb`;
}

/** A generated image's whole, uncropped small WebP: what a chat card (1280) or the Artifacts
 * dock and Kept shelf (640) show. The lightbox keeps the full `generatedImageUrl`. */
export function generatedImageSmallUrl(id: string, width: SmallWidth = 640): string {
  if (MOCK_MODE) return generatedImageUrl(id);
  return `/api/images/generated/${encodeURIComponent(id)}/small/${width}`;
}

/** Source ("before") URL for an edit: the original bytes the edit started from,
 * resolved by the same id on the backend. */
export function generatedImageSourceUrl(id: string): string {
  if (MOCK_MODE && MOCK_GENIMG["mock-genimg-lighthouse"] && id === "mock-genimg-lighthouse-stormy")
    return MOCK_GENIMG["mock-genimg-lighthouse"];
  return `/api/images/generated/${encodeURIComponent(id)}/source`;
}

// --- Image launcher (Wave L1): the standalone on-box generate/edit screen. The
// gallery shares the owner-only `generated_images` rows the jerv tools also write
// (docs/archive/IMAGE_LAUNCHER_PLAN.md). Mock-backed until the L3 direct render API.

/** One render in the gallery — the by-id summary the screen lists and reveals.
 * `seed` is the resolved seed (null only before a render is recorded). */
export interface GeneratedImageOut {
  id: string;
  kind: "generate" | "edit";
  prompt: string;
  width: number;
  height: number;
  model: string;
  seed: number | null;
  created_at: string;
}

export type ImageAspect = "square" | "portrait" | "landscape" | "tall" | "wide";
export type ImageResolution = "tiny" | "small" | "medium" | "large";

/** The generate form's config: one model (FLUX.2 [klein] 4B) at a fixed step
 * count, so aspect + resolution are the only shape knobs. `seed` null = random. */
export interface GenerateImageRequest {
  prompt: string;
  aspect: ImageAspect;
  resolution: ImageResolution;
  seed: number | null;
  /** A generate catalog id; absent is the standard 4B. */
  model?: string | null;
  /** The owner said yes to unloading the language model for this render; it reloads after. */
  freeLlm?: boolean;
}

/** The high-def klein (FLUX.2 klein 9B), a per-render switch on the Image screen like Music's
 * XL (owner, 2026-12-15). Generate and edit are separate catalog rows over the same weights. */
export const IMAGE_HD_MODEL_ID = "flux2-klein-9b";
export const IMAGE_HD_EDIT_MODEL_ID = "flux2-klein-9b-edit";
/** Models retired from the catalog whose renders stay owner-only: the server hides them from
 * jerv and refuses them as an edit's source (catalog.py `RETIRED_HIDDEN_IDS`). */
export const IMAGE_RETIRED_MODEL_IDS: ReadonlySet<string> = new Set([
  "flux2-klein-9b-nsfw",
  "flux2-klein-9b-nsfw-edit",
]);

/** The edit form's config. The source is a prior render (by id) or an uploaded
 * file (passed alongside, not on this object); aspect is inherited from the
 * source, so it carries no aspect knob. */
export interface EditImageRequest {
  prompt: string;
  resolution: ImageResolution;
  seed: number | null;
  /** A prior render to edit, when the source isn't an uploaded file. */
  sourceImageId: string | null;
  /** An edit catalog id; absent is the standard 4B. */
  model?: string | null;
  freeLlm?: boolean;
}

/** The Image launcher's writing help (`POST /images/assist`). Snake case like Music's: the
 * route's model has no camel aliases. */
export interface ImageAssistRequest {
  /** prompt: the Generate tab's prompt. instruction: the Edit tab's edit instruction. */
  field: "prompt" | "instruction";
  mode: "random" | "expand" | "edit";
  text: string;
  change?: string;
  /** The Generate tab's frame, so a draft composes for it. */
  aspect?: ImageAspect;
  /** How many reference images ride the edit, so the instruction gives each a role. */
  references?: number;
}

// --- Music launcher: the standalone on-box ACE-Step screen, the image launcher's
// sibling (docs/reference/DESIGN.md "The music launcher"). Unlike the image rows,
// this API is camelCase end to end.

/** The on-box music model's id in `GET /api/settings/image`'s catalog: its
 * `enabled` is false until the weights are downloaded. */
export const MUSIC_MODEL_ID = "ace-step-1.5-turbo";
/** The larger music model, a per-render switch in the Music form (owner, 2026-12-13). */
export const MUSIC_XL_MODEL_ID = "ace-step-1.5-xl-turbo";
/** YuE2 on Gufo (docs/plans/YUE2_MUSIC_PLAN.md): songs with a score, English and Chinese. */
export const MUSIC_YUE2_MODEL_ID = "yue2-3b";

/** Time signature as the API spells it: the beats per bar ("6" is 6/8). */
export type MusicTimeSignature = "2" | "3" | "4" | "6";

/** Where a chat track's render stands (`GET /api/music/renders/{id}`): its step while it runs,
 * and the track's card slots once stored. */
export interface MusicRenderStatus {
  state: "rendering" | "done" | "failed" | "stopped";
  done: number;
  total: number;
  label: string;
  /** The stage's own count (the planner's tokens, the decode's tiles), 0/0 when it has none. */
  stage_done: number;
  stage_total: number;
  /** Seconds in the current stage, so a long load reads as alive, not stuck. */
  stage_s: number;
  /** Weights in memory so far while the model loads, of its size; 0/0 when not reported. */
  loaded_gb: number;
  load_gb: number;
  error: string;
  track: Record<string, unknown> | null;
}

/** A `generate_video` render's status, as `GET /api/videos/{id}` and the `generated_video`
 *  view both carry it (HTML video plan V1 contract). */
export interface GeneratedVideoStatus {
  video_id: string;
  title: string;
  status: "rendering" | "ready" | "failed";
  progress: number;
  frames_done: number;
  frames_total: number;
  duration_s: number | null;
  width: number;
  height: number;
  fps: number;
  size_bytes: number | null;
  /** The full-quality original's size, when the stream (`size_bytes`) is a lighter re-encode. */
  source_size_bytes: number | null;
  quality: "draft" | "standard";
  recipe: string | null;
  error: string | null;
  /** The finished render's sound against the mix's loudness target; null while it renders,
   *  for a silent video, or when the reading failed. */
  audio: GeneratedVideoAudio | null;
}

export interface GeneratedVideoAudio {
  lufs: number;
  true_peak_dbtp: number | null;
  ok: boolean;
  /** One short note per problem: off target, a loud stretch and where, peaks over the ceiling. */
  notes: string[];
}

/** A render's live filmstrip (`GET /api/videos/{id}/strip`): empty until its stills are taken,
 *  and once the api no longer follows the render. */
export interface GeneratedVideoStrip {
  fps: number;
  stills: StripStill[];
}

/** One rendered track — the library row, the result, and what Reuse reads back.
 * Every knob is the resolved value (the server's default when the form left it blank). */
export interface GeneratedMusicOut {
  id: string;
  prompt: string;
  durationS: number;
  bpm: number;
  keyscale: string;
  timesignature: string;
  seed: number;
  model: string;
  renderSeconds: number;
  createdAt: string;
  /** Blank for an instrumental. */
  lyrics: string;
  /** ACE-Step's code for the lyrics' language ("en", "ja", …). */
  language: string;
  /** "audio/flac" for a seamless loop, "audio/mpeg" for a render. */
  mediaType: string;
  /** A seamless loop's length in whole bars (jerv's make_loop); null for a plain track. */
  loopBars: number | null;
  /** The owner's name for it; "" means the screen names it from the style. */
  title: string;
  starred: boolean;
  /** The owner's own labels, lowercased by the server. */
  tags: string[];
  /** Whether the library lists it: jerv's chat tracks start outside until Add to library. */
  inLibrary: boolean;
  /** Whether it has cover art (`fetchMusicCover`), made only when the owner asks. */
  cover: boolean;
  /** The lyric check's summary, without its heard words (`getMusicLyrics` has those); null
   *  for a track never checked. */
  lyricCheck?: LyricCheck | null;
  /** YuE2's "complete", or "truncated" (shown as ended early); null for ACE-Step. Absent from an
   * older api. */
  finish?: string | null;
  /** Whether a score was kept (YuE2). */
  hasScore?: boolean;
  /** The version it was made from (a re-render, a part redone, a loop); null for an original.
   * Absent from an older api. */
  sourceId?: string | null;
  /** The stretch a part-redo re-rendered, in seconds; null when the whole song was. */
  windowStartS?: number | null;
  windowEndS?: number | null;
  /** Whether the take is split into stems (YUE2_MUSIC_PLAN §6b): the Stems tab mixes them. */
  stems?: boolean;
}

/** The four stems a take splits into (music/stems.py `STEMS`). */
export const MUSIC_STEMS = ["vocals", "drums", "bass", "other"] as const;
export type MusicStem = (typeof MUSIC_STEMS)[number];

/** A split in the background (`POST /api/music/generated/{id}/stems`). */
export interface StemJobOut {
  id: string;
  state: string;
  /** How much of the split is done, 0-100. */
  done: number;
  errorStatus: number | null;
  error: string | null;
  track: GeneratedMusicOut | null;
}

/** One lyric line and what became of it in the render (music/lyric_check.py). Times are ms
 *  into the track, null for a line never heard; `heard` is what the speech recognizer heard. */
export interface LyricLine {
  n: number;
  text: string;
  section: string;
  status: "sung" | "changed" | "skipped";
  start_ms: number | null;
  end_ms: number | null;
  confidence: number;
  heard: string;
}

/** A track's lyric check: `running` while the box listens, `none` before any check, `failed`
 *  with the owner's words in `error`. Keys are the stored JSON's own (snake case). */
export interface LyricCheck {
  version: number;
  state: "none" | "running" | "done" | "failed";
  checked_at?: string;
  /** The share of lines sung or changed, 0 to 1. */
  coverage?: number;
  /** "model" when the language model settled the doubtful lines. */
  by?: "model" | "alignment";
  lines?: LyricLine[];
  words?: { t: string; s: number; e: number; c: number }[];
  error?: string;
}

/** What the library may change about a track (`PATCH /api/music/generated/{id}`); an absent
 * field stays as it is. */
export interface FileMusicRequest {
  title?: string;
  starred?: boolean;
  tags?: string[];
  inLibrary?: boolean;
}

/** The file extension a track downloads under, from the type the server stored it as. */
export function musicFileExt(mediaType: string): string {
  return mediaType === "audio/flac" ? "flac" : "mp3";
}

/** A background render (`POST /api/music/jobs`): its sampler step while it runs, the track
 * once done, or the words `/api/music/generate` would have failed with. */
export interface MusicJobOut {
  id: string;
  state: "running" | "done" | "failed";
  step: number;
  total: number;
  errorStatus: number | null;
  error: string | null;
  track: GeneratedMusicOut | null;
}

/** How often a background render is asked after, and how many failed asks in a row (a phone
 * that dropped its connection, a tunnel blip) are ridden out before giving up on it. */
export const MUSIC_POLL_MS = 2000;
export const MUSIC_POLL_MISSES = 15;

export type MusicAssistMode = "random" | "expand" | "edit";

/** The Music launcher's writing help. Snake case: the route's model has no camel aliases. */
export interface MusicAssistRequest {
  field: "style" | "lyrics";
  mode: MusicAssistMode;
  change?: string;
  style: string;
  lyrics: string;
  language: string;
  /** null is the launcher's auto length, sized from the lyrics. */
  duration_s: number | null;
  bpm: number | null;
  timesignature: string;
}

/** The render form. `durationS` is 10–480; `bpm` 40–200; a null `bpm` / `keyscale` /
 * `seed` lets the server pick (90 BPM, D minor, random). Blank `lyrics` is an instrumental. */
export interface GenerateMusicRequest {
  prompt: string;
  /** YuE2's maximum, and null lets it choose; ACE-Step reads null as a minute. */
  durationS: number | null;
  bpm?: number | null;
  keyscale?: string | null;
  timesignature?: MusicTimeSignature;
  seed?: number | null;
  lyrics?: string;
  language?: string | null;
  /** A music catalog id; absent is the standard model. */
  model?: string | null;
  /** The owner said yes to unloading the language model for this render; it reloads after. */
  freeLlm?: boolean;
  /** YuE2 only (YUE2_MUSIC_PLAN Y3): an edited ABC score to render from, the track it came
   *  from, and the stretch of that track to re-render (both ends, in seconds, or neither). */
  score?: string | null;
  sourceId?: string | null;
  windowStartS?: number | null;
  windowEndS?: number | null;
  /** YuE2 Y6, make it longer: keep the source up to this second (a bar line), and the new
   *  take, a longer score, from there on. */
  extendFromS?: number | null;
}

/** A YuE2 score with no audio (`POST /api/music/sketches`): the plan a render would sing,
 *  in seconds instead of minutes, with what its header says. */
export interface MusicSketch {
  score: string;
  seed: number;
  bpm: number | null;
  keyscale: string | null;
  timesignature: string | null;
}

export interface MusicSketchRequest {
  prompt: string;
  lyrics: string;
  bpm: number | null;
  keyscale: string | null;
  language: string | null;
  seed: number | null;
  model: string;
}

interface MusicSketchJobOut {
  id: string;
  state: string;
  errorStatus: number | null;
  error: string | null;
  sketch: MusicSketch | null;
}

/** The song page's ask bar plan (`POST /api/music/generated/{id}/ask`): what the edit does,
 *  and the request fields to apply it with, a section already turned into its window. */
export interface MusicEditPlan {
  steps: string[];
  refusal: string | null;
  prompt: string;
  lyrics: string;
  score: string;
  windowStartS: number | null;
  windowEndS: number | null;
  section: string | null;
  /** A stems edit: the stems to take out of the exact take, or the only ones to keep. Applied
   *  with `mixMusicStems`, not a render. Absent from an older api. */
  remove?: string[];
  keep?: string[];
  /** A longer song (Y6): the second its new bars are cut on at; the rest is the exact take. */
  extendFromS: number | null;
}

/** The song page's key, tempo and longer (`POST /api/music/generated/{id}/reshape`): a key
 *  as a name ("E minor") or semitones ("+2"), quarter-note BPM, and bars to add at the end. */
export interface MusicReshape {
  key?: string | null;
  tempo?: number | null;
  longer?: number | null;
}

// No `bin_hz`: the width of a bin is `rate / N` off the band table's capture ladder,
// chosen so the division is exact, and an override here could only ever declare a width
// the transform did not use (SDR_IQ_SPECTRUM_PLAN F7).
function spectrumQuery(range: SpectrumRange): string {
  const parts: string[] = [];
  if (range.section) parts.push(`section=${encodeURIComponent(range.section)}`);
  if (range.startMhz !== undefined) parts.push(`start_mhz=${encodeURIComponent(range.startMhz)}`);
  if (range.stopMhz !== undefined) parts.push(`stop_mhz=${encodeURIComponent(range.stopMhz)}`);
  return parts.join("&");
}

/** A serial port the box can currently see (GET /api/endpoint/ports). */
export interface EndpointPort {
  device: string;
  label: string;
  is_espressif: boolean;
  /** A Raspberry Pi USB device (`2e8a`): a GrowBot, which the GrowBot screen flashes. Absent
   *  on a box that predates GrowBot flashing. */
  is_pico?: boolean;
}

export interface EndpointPorts {
  ports: EndpointPort[];
  flasher: boolean;
  /** A blank Pico in its USB loader is raw USB, not a serial port, so it is never in `ports`. */
  pico_boot?: boolean;
}

// ===== GrowBot (docs/plans/GROWBOT_PLAN.md §3, wave G2) =====

/** A paired robot. `revoked_at` set means its key is gone and it cannot reach the box until it
 *  is reflashed; `connected` is the growbot service's live view, `last_seen_at` the api's. */
export interface GrowbotRobot {
  code: string;
  name: string;
  created_at: string;
  rotated_at: string | null;
  revoked_at: string | null;
  last_seen_at: string | null;
  connected: boolean;
  /** Its rider's creature page is open and takes the Body tab's moves (absent: an older box). */
  creature?: boolean;
  /** The named gestures that creature's body has, a soul's saved ones included (absent: an
   *  older box). */
  gestures?: string[];
}

/** What the box last found in the official GrowBot repo (jbrain.growbot.upstream):
 *  `behind` when upstream's main has moved off the copy the box serves. */
export interface GrowbotUpstreamPolicy {
  path: string;
  change: "new" | "changed" | "removed" | "renamed";
  previous_path: string | null;
}

export interface GrowbotUpstream {
  state: "current" | "behind" | "unknown";
  repo_url: string;
  pinned: string | null;
  head: string | null;
  head_at: string;
  ahead_by: number | null;
  commits: { sha: string; title: string; date: string }[];
  /** null: upstream moved, but GitHub would not list the files this time. */
  policies: GrowbotUpstreamPolicy[] | null;
  other_files: number | null;
  compare_url: string;
  checked_at: string | null;
  error: string;
  /** growbot.dev itself (U5): off until the owner turns it on. Absent on an older box. */
  site_on?: boolean;
  site_checked_at?: string | null;
  /** null: never read (or off); [] it serves what the robot was built from. */
  site_files?: GrowbotSiteFile[] | null;
  site_error?: string;
}

export interface GrowbotSiteFile {
  path: string;
  change: "changed" | "new" | "gone";
  sha256: string;
}

/** What the Body tab can ask the creature wearing a robot to do: walks and spins (escape
 *  spins too) run the creature's own policies on its phone's motion sensors, stand_tall is its
 *  tall pose, get_up its tested get-up from lying on its back, gestures are its named keyframes (`gesture` plays any of them by name). */
export type GrowbotMove =
  | "forward"
  | "back"
  | "spin_left"
  | "spin_right"
  | "spin_escape_left"
  | "spin_escape_right"
  | "stand_tall"
  | "get_up"
  | "sim_match"
  | "wiggle"
  | "bow"
  | "sway"
  | "gesture"
  | "look"
  | "stop";

/** A walk trained by a Jobs GrowBot job, kept in the box's policy library. `contract` is what
 *  the pad feeds it: which end walks first, and whether it takes a speed and a camera height. */
export interface GrowbotPolicy {
  id: string;
  name: string;
  source_job: string;
  source_spec: string;
  bytes: number;
  created_at: string;
  contract: {
    facing: "nose" | "camera";
    speed: boolean;
    pitch: boolean;
    control_hz: number;
    /** The skills it serves in a skill set (absent: an older box, none). */
    modes?: GrowbotSkill[];
  };
  /** Offered on the pad; off keeps it in the library, unused (absent: an older box, on). */
  enabled?: boolean;
  /** What the pad does with it: walk drives its four keys, turn its left and right keys,
   *  trick is a button that holds it facing ahead (absent: an older box, walk). */
  motion?: GrowbotMotion;
  /** The one of its family (source_spec) the pad offers; with none, the newest enabled. */
  active?: boolean;
  /** Its slug when kept in the training repo; null for one added from a job (absent: older box). */
  kept?: string | null;
  /** A master's teachers: which kept walk taught it each role (look, walk, back). */
  teachers?: { role: string; slug: string }[];
}

/** Live steering for the trained walk a Drive started (`drive`, the id its move gave it):
 *  heading (deg, left positive, from where the walk started), speed (-1 back .. 1 ahead) and
 *  camera height (-1 low .. 1 tall). */
export type GrowbotSteer = { drive: string; heading: number; speed: number; pitch: number };

export type GrowbotMotion = "walk" | "turn" | "trick";

/** A skill set's skills (growbot-drive.js): stand and look, walk camera first, back away
 *  nose first while still facing ahead. */
export type GrowbotSkill = "look" | "forward" | "back";
export type GrowbotSkillSet = Partial<Record<GrowbotSkill, string>>;
/** What a skill set's look may do instead (growbot-follow.js): follow the face it sees, a
 *  legs-off dry run of that, or set the creature camera's 1 m distance or frame direction. */
export type GrowbotFollow = "walk" | "dry" | "calibrate" | "flip" | "test";

/** One check's verdict in a body test (growbot-bodytest.js): ok, a warning, or a failure. */
export interface GrowbotBodyTestVerdict {
  v: "ok" | "warn" | "fail";
  why: string;
}

/** A body test run's latest state, as the creature's phone last posted it. */
export interface GrowbotBodyTestSummary {
  /** "camera": a run of the camera test (growbot-camtest.js), kept in the same log;
   *  "recorder": the page's flight recorder of every move (growbot-box.js), `moves` of them. */
  kind?: "camera" | "recorder";
  moves?: number;
  phase?: "setup" | "run" | "result";
  step?: string;
  step_n?: number;
  steps?: number;
  label?: string;
  ask?: string;
  secs?: number;
  mode?: string;
  heading?: number | null;
  face?: { dist: number | null; bearing: number | null } | null;
  falls?: number;
  results?: Record<string, GrowbotBodyTestVerdict>;
}

/** A body test run kept on the box (GET /api/growbot/bodytests). */
export interface GrowbotBodyTestRun {
  number: number;
  run: string;
  robot: string;
  started_at: string;
  updated_at: string;
  status: "running" | "done" | "stopped" | "failed";
  skills: GrowbotSkillSet;
  summary: GrowbotBodyTestSummary;
  rows: number;
}

/** The owner's switches for one library policy. */
export interface GrowbotPolicyPatch {
  name?: string;
  enabled?: boolean;
  motion?: GrowbotMotion;
  active?: true;
}

/** A finished GrowBot training job whose policy can be added to the library. */
export interface GrowbotPolicySource {
  job_id: string;
  spec: string;
  title: string;
  finished_at: string | null;
  added: boolean;
}

/** What a refresh from the training repo changed in the library (POST
 * /growbot/policies/refresh): kept walks added, updated or removed, by name, and any it
 * couldn't take, with why. */
export interface GrowbotKeptSync {
  commit: string;
  added: string[];
  updated: string[];
  removed: string[];
  skipped: string[];
}

/** The creature's answer: whether it started the move, and if not, why in its own words. */
export interface GrowbotMoveResult {
  ok: boolean;
  state: string;
  why: string;
}

/** A robot's leg calibration, upstream's `gb_walk_cal` field for field: by-eye trims (°), the
 *  left/right swap, each leg's and the IMU's signs, and the walk gain. Kept on the box per
 *  robot; the creature copies it in. */
export interface GrowbotCal {
  L_OFF: number;
  R_OFF: number;
  SWAP: 0 | 1;
  L_SIGN: -1 | 1;
  R_SIGN: -1 | 1;
  IMU_SIGN: [-1 | 1, -1 | 1, -1 | 1];
  gain: number;
}

/** `saved` false: nothing set from here, so each phone still uses what it holds. */
export interface GrowbotCalOut {
  cal: GrowbotCal;
  saved: boolean;
}

/** One keyframe in the robot's own left/right (the box applies a saved swap). */
export interface GrowbotStep {
  l: number;
  r: number;
  ms: number;
}

export type GrowbotAct =
  | { kind: "act"; steps: GrowbotStep[] }
  | { kind: "wiggle" }
  | { kind: "stop" };

export interface GrowbotStatus {
  service: "up" | "down";
  connected: number;
  robots: GrowbotRobot[];
  /** A persona opened from here lands on the box's away-from-home name, which needs no
   *  certificate (absent from an older box: the LAN site). */
  away?: boolean;
}

/** What is on the box's USB that the GrowBot flasher can use. A blank Pico in its loader has
 *  no serial port, so `port` is null for `boot`. */
export interface GrowbotUsb {
  kind: "boot" | "micropython";
  port: string | null;
  label: string;
}

/** Everything the Add a robot sheet needs before it can offer Flash. Never carries a password:
 *  a remembered network is named, and the box fills its password in. */
export interface GrowbotFlashSetup {
  flasher: boolean;
  usb: GrowbotUsb[];
  networks: { ssid: string; remembered: true }[];
  box_host: string | null;
  lan: boolean;
  ca: boolean;
  micropython: { version: string; ready: boolean };
  firmware_ready: boolean;
}

/** One network for the robot, in the order it should try them. A remembered network is sent
 *  by name alone; a new one carries its password and whether the box should keep it. */
export interface GrowbotFlashNetwork {
  ssid: string;
  password?: string;
  remember?: boolean;
}

export interface GrowbotFlashRequest {
  mode: "flash" | "rekey";
  /** "new", or the pairing code of the robot being reflashed or rekeyed. */
  target: string;
  name?: string;
  reinstall?: boolean;
  networks?: GrowbotFlashNetwork[];
  box_host?: string;
}

export type GrowbotPhase = "wait" | "run" | "done" | "fail" | "skip";

export type GrowbotFailCode =
  | "load_failed"
  | "not_bootsel"
  | "usb_gone"
  | "wrong_robot"
  | "copy_failed"
  | "wifi_failed"
  | "box_unreached"
  | "clock_unset"
  | "needs_reflash"
  | "timeout"
  | "internal";

export interface GrowbotFlashJob {
  id: string;
  mode: "flash" | "rekey";
  state: "running" | "ok" | "fail";
  name: string;
  code: string | null;
  port: string | null;
  box_host: string;
  phases: { load: GrowbotPhase; copy: GrowbotPhase; join: GrowbotPhase };
  log: string[];
  fail: null | { code: GrowbotFailCode; message: string };
  started_at: string;
  finished_at: string | null;
}

/** A one-time link that opens GrowBot on this phone, spent on first use. */
export interface GrowbotTicket {
  ticket: string;
  url: string;
  expires_at: string;
}

// ===== GrowBot personas (docs/plans/GROWBOT_PLAN.md §2c, wave G4) =====

/** A creature's soul on the box. `phone` holds it now (null: not open); `wearing` is the robot
 *  code it drives, or null. */
export interface GrowbotPersona {
  id: string;
  name: string;
  version: number;
  made_from: string;
  phone: string | null;
  last_phone: string | null;
  opened_at: string | null;
  created_at: string;
  updated_at: string;
  checkpoints: number;
  /** How many visual memories it has (saved views of people and things it has met). */
  memories: number;
  wearing: string | null;
  /** The face its creature wears; lantern until the owner picks another. */
  face: GrowbotFace;
  /** The box voice it speaks in (a /api/brain/voices id), or "" for the box's default. */
  voice: string;
  /** Whether its quiet moments invite it to explore with its body; on unless turned off. */
  explore: boolean;
  /** The phone it may use your JBrain notes on (search them, file new ones), or null: off.
   *  Only that phone, holding it, ever gets them; the box checks on every call. */
  brain_phone?: string | null;
  /** Its creature's settings kept on the box (the phone's localStorage keys), or null until
   *  its phone first sent them. `gb_eye` is the camera: "environment" is the back one. */
  prefs: Record<string, string> | null;
}

export type GrowbotFace = "lantern" | "ostrich" | "robot" | "ember" | "pixel";

export interface GrowbotCheckpoint {
  id: string;
  name: string;
  auto: boolean;
  why: string;
  created_at: string;
  /** How many visual memories the checkpoint keeps; a restore brings them back. */
  memories: number;
}

/** A household voice the GrowBot knows (docs/plans/VOICE_ID_PLAN.md), shared by every
 *  persona. Only voiceprints are kept, never the recordings: `samples` counts the prints and
 *  `seconds` the speech they were made from. */
export interface GrowbotVoice {
  id: string;
  name: string;
  samples: number;
  seconds: number;
  created_at: string;
  last_heard_at: string | null;
  /** When its newest photo was added; null (or missing, on an older box) with none. */
  photo_at?: string | null;
  /** Its photos' ids, newest first, up to GROWBOT_MAX_PHOTOS (missing on an older box). */
  photo_ids?: number[];
}

/** A person keeps this many photos; a face is matched against the mean of them all. */
export const GROWBOT_MAX_PHOTOS = 5;

/** A person's newest photo, as the box serves it. `at` (the voice's `photo_at`) is in the URL
 *  so a changed photo is fetched afresh. */
export function growbotVoicePhotoUrl(id: string, at: string): string {
  if (MOCK_MODE) return mockMemoryView(`${id}${at}`, 0);
  return `/api/growbot/voices/${encodeURIComponent(id)}/photo?at=${encodeURIComponent(at)}`;
}

/** One of a person's photos, by its id (an id is never reused, so it caches as itself). */
export function growbotVoicePhotoIdUrl(id: string, photoId: number): string {
  if (MOCK_MODE) return mockMemoryView(`${id}-${photoId}`, 0);
  return `/api/growbot/voices/${encodeURIComponent(id)}/photos/${photoId}`;
}

/** One face in a camera frame: its box's corners `[x1, y1, x2, y2]` in the frame's pixels, the person it is (null: none),
 *  the person it may be when it isn't certain, and every person's score, best first. */
export interface GrowbotFaceSeen {
  box: number[];
  name: string | null;
  maybe: string | null;
  scores: { name: string; score: number }[];
}

/** *Test recognition*'s answer for one clip: the voice it is (name null: none), whether any
 *  voice was there to compare, the tagger's "a man" / "a woman" / "a child" (or ""), and
 *  every voice's score, best first. */
export interface GrowbotVoiceHeard {
  name: string | null;
  known: boolean;
  guess: string;
  seconds: number;
  scores: { name: string; score: number }[];
}

export type GrowbotMemoryKind = "person" | "object" | "handwriting" | "scene" | "place";

/** One visual memory: 1–3 saved views of a person or thing, kept only on the box because
 *  they name people. `name` may be empty. */
export interface GrowbotMemory {
  id: string;
  kind: GrowbotMemoryKind;
  name: string;
  desc: string;
  saved_at: string | null;
  views: number;
  confirmed: "human" | "agent";
}

/** An upstream soul_format 3 document. Only what the screen reads is typed; the rest is the
 *  creature's own and passes through untouched. */
export interface GrowbotSoul {
  soul_format?: number;
  meta?: { name?: string; description?: string; based_on?: string; kind?: string };
  persona?: { constitution?: string };
  dream?: { system_prompt?: string };
  expression?: Record<string, unknown>;
  harness?: Record<string, unknown>;
  body?: Record<string, unknown>;
  identity?: string;
  identityCore?: string;
  scratch?: { state?: string; mood?: unknown; rules?: unknown[] };
  goals?: { wants?: unknown[]; selfName?: string };
  log?: { t?: number; txt?: string }[];
  [key: string]: unknown;
}

export interface GrowbotPersonaDetail extends GrowbotPersona {
  soul: GrowbotSoul;
  checkpoint_list: GrowbotCheckpoint[];
}

export interface GrowbotPhone {
  id: string;
  label: string;
  created_at: string;
  last_seen_at: string;
}

export interface GrowbotRider {
  code: string;
  persona: string | null;
  since: string;
}

export interface GrowbotOverview {
  personas: GrowbotPersona[];
  phones: GrowbotPhone[];
  body: GrowbotRider[];
}

/** A write's answer: the persona as it now is, and the automatic checkpoint made before the
 *  write (the toast's Undo restores it). */
export interface GrowbotWritten {
  persona: GrowbotPersonaDetail;
  checkpoint: GrowbotCheckpoint | null;
}

export type GrowbotRegion =
  | "persona"
  | "expression"
  | "meta"
  | "dream"
  | "harness"
  | "body"
  | "identity"
  | "identityCore"
  | "scratch"
  | "goals"
  | "log";

/** What a ticket opens: a persona (the phone opens as it) and/or a robot (it wears that body). */
export interface GrowbotTicketFor {
  code?: string;
  persona?: string;
  /** "lan" for the robot's own phone, whose setup page follows only the LAN site's link. */
  where?: "here" | "lan";
}

/** What the brain log covers (api/growbot_brainlog.py): the last 1, 3 or 6 hours, speech
 *  hashed or kept, and names replaced with [name] wherever they appear. */
export interface GrowbotBrainLogRequest {
  hours: 1 | 3 | 6;
  redact: boolean;
  names: string[];
}

/** One saved view of a visual memory (`i` from 0), as a plain `<img src>`: same-origin cookie
 *  auth, so it never goes through `request()`. dev:mock has no image route, so it draws an
 *  abstract picture instead — never a face. */
export function growbotMemoryViewUrl(id: string, mid: string, i: number): string {
  if (MOCK_MODE) return mockMemoryView(mid, i);
  return `/api/growbot/personas/${encodeURIComponent(id)}/memories/${encodeURIComponent(mid)}/views/${i}`;
}

function mockMemoryView(mid: string, i: number): string {
  let h = i * 47;
  for (const c of mid) h = (h * 31 + c.charCodeAt(0)) % 360;
  return svgDataUri(
    `<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 240 240'>
      <rect width='240' height='240' fill='hsl(${h} 35% 52%)'/>
      <circle cx='${80 + ((h * 7) % 80)}' cy='${90 + i * 20}' r='${46 - i * 8}' fill='hsl(${(h + 40) % 360} 55% 72%)'/>
      <rect x='30' y='168' width='180' height='44' rx='14' fill='rgba(0,0,0,.16)'/></svg>`,
  );
}

export interface EndpointFirmware {
  version: string;
  url: string;
}

/** A kind of panel the box can flash. The twins' panels are `s3-amoled-18`, the round 1.75 is
 *  `s3-amoled-175`, and the owner's own is `c6-amoled-216`. `ready` is "every image is on the
 *  box", not a checksum. */
export interface EndpointBoard {
  id: string;
  label: string;
  chip: string;
  version: string | null;
  ready: boolean;
}

/** What a unit IS, chosen at flash time. A `jpet` is one of the twins' panels: it joins the
 *  roster and can exchange voice messages with its sibling. A `display` is an endpoint the
 *  owner operates — same OTA, settings and telemetry — that no pet can reach. */
export type PanelRole = "jpet" | "display";

export interface FlashRequest {
  port: string;
  ssid: string;
  password: string;
  name?: string;
  /** Defaults to `jpet` on the box, which is what every panel flashed so far is. */
  role?: PanelRole;
  erase?: boolean;
  /** Keep this network on the box so a panel can be re-flashed without a phone. */
  remember?: boolean;
  /** Which kind of panel is on the cable. Absent = the twins' S3, which is what a box that
   *  predates the second board flashes. */
  board?: string;
}

/** One jpanel message, owner-facing (docs/plans/JPANEL_PLAN.md §3b).
 *
 *  `transcript` is the PRIMARY content here, not a caption: the owner reads it at work
 *  and only plays the audio when it does not make sense — which, with a four-year-old on
 *  the other end, is often. `direction` is relative to the OWNER, so "in" is a panel's
 *  message to them and "out" is one they typed. */
export interface JpanelMessage {
  id: string;
  from_name: string;
  to_name: string;
  /* Owner-relative, and `between` is the pair he is not an end of: twin-to-twin post. It used
     to report as `in`, which drew a message from one girl to the other as though it had been
     sent to Dad, and made his unplayed badge count a message that was never his. */
  direction: "in" | "out" | "between";
  transcript: string;
  /** How it was MADE, not how it is played: Dad's `text` is spoken aloud by TTS. */
  composed: "voice" | "text";
  duration_ms: number;
  created_at: string;
  /** null = still waiting. The whole inbox query, and the badge. */
  played_at: string | null;
  /** How many times the box handed this to a panel. */
  deliveries?: number;
  /** The box has STOPPED trying to deliver this one. Unplayed and out of attempts — which is
   *  not the same as unplayed and waiting, though `played_at` cannot tell them apart. The box
   *  computes it, so one definition of "gave up" exists on the side that owns the cap. */
  undelivered?: boolean;
}

/** One panel as the box last heard from it. `report` is the panel's own telemetry body,
 *  held as-is — see `panelStatus.ts` for what is read out of it and why. */
export interface PanelStatusOut {
  device_id: string;
  name: string;
  role: PanelRole;
  /** "" for a panel that has been flashed and has never reported. */
  reported_at: string;
  version: string;
  /** Seconds since that report, computed on the box; -1 when there has never been one. */
  age_s: number;
  report: PanelReport;
  /** Whether Ops can ask it for a snapshot or a screenshot now: "online" while it picks up
   *  debug requests, "offline" once it stopped, null (or absent) for a panel with no debug
   *  surface. */
  look?: "online" | "offline" | null;
  /** The battery as of the last report, or null (or absent) when that report had no level: no
   *  cell, or firmware too old. On a quiet panel this is the last level it sent. */
  battery_pct?: number | null;
  battery_charging?: boolean | null;
}

/** One panel's battery in fixed buckets, oldest first; null where it sent nothing. */
export interface PanelBatteryHistory {
  start_ms: number;
  step_ms: number;
  pct: (number | null)[];
  charging: (boolean | null)[];
}

export type PanelLookWhat = "snapshot" | "screenshot";

/** A look's state (`/api/panel/look/{device}/{request_id}`). `result` is the panel's own
 *  answer — `{ok, data?, err?}` — or for a screenshot the box's summary of it. */
export interface PanelLookResult {
  request_id: string;
  command: string;
  state: "queued" | "sent" | "done" | "expired";
  result: { ok?: boolean; err?: string; data?: unknown } | null;
  /** The decoded PNG's URL, when this look produced one. */
  screenshot: string | null;
}

export interface PanelStatuses {
  panels: PanelStatusOut[];
}

/** What a rename moved. `keys` is routinely not 1: every flash before retirement landed left
 *  a live key behind, and they all carry the label, so the owner sees the real number rather
 *  than wondering why one panel had four. */
export interface PanelRenamed {
  device_id: string;
  name: string;
  keys: number;
}

/** The panel font's alphabet, and the reason the rename box refuses anything else: `font.c` has
 *  5x7 cells for A-Z, the digits, space, hyphen and full stop, and a character it does not have
 *  draws as NOTHING — so "O'Brien" would reach a four-year-old as a pop-up from someone missing
 *  a letter. The box refuses these too; this is so the owner finds out while still typing. */
export const PANEL_NAME_CHARS = /^[A-Za-z0-9 .-]+$/;
/** The pop-up bubble's arithmetic, not a guess — see `MAX_PANEL_NAME` on the box. */
export const PANEL_NAME_MAX = 14;

/** The knobs every panel in the house shares — one row on the box, not per panel.
 *
 *  `mic_agc` is the codec's own automatic gain control (ES8311 REG18 bit 7), which has never
 *  been on: the driver never writes that register, so it has sat at the chip's reset default
 *  since first bring-up. A fixed PGA cannot serve two panels whose last readings were a
 *  clipping 32767 and a near-silent 814 on the same gain. */
export interface EndpointSettings {
  volume: number;
  mic_gain_db: number;
  brightness: number;
  debug_overlay: boolean;
  mic_agc: boolean;
  /** How dim the first sleep stage is, as a percentage of `brightness`. It was a hardcoded
   *  quarter, and at brightness 255 that is 63 — which does not read as dim in a bedroom. */
  dim_percent: number;
}

/** Which body a panel comes back as. The gesture on the glass still toggles it live; this is
 *  the answer the panel STARTS from, which until now was always the ostrich because nothing
 *  wrote the choice down — so every reboot and every update undid a child who chose the robot. */
export type PanelForm = "ostrich" | "robot";

/** What one panel's pet is called and what body it wears.
 *
 *  `pet_name` IS THE WAKE WORD. The panel's `vocab.c` builds its listen phrase as `hey <name>`,
 *  and the label above the pet's head is the last word of that phrase — so renaming the pet
 *  changes what a four-year-old SAYS to it, not just what is written on the glass. Empty means
 *  "whatever the firmware shipped with", never "no name": a blank would leave a child saying
 *  something the panel cannot hear. */
export interface PanelAppearance {
  pet_name: string;
  form: PanelForm;
}

/** Whether a DISPLAY panel's spoken turns reach the owner's real Jerv and Minecraft_Dave — full
 *  tools and memory, as the owner (owner decision 2026-10-12). Off by default; the box refuses it
 *  for a pet panel (409), so the twins' units can never be given the agents. */
/** The house's Chromecast TVs, live from the box's cast sidecar (JPANEL_CAST_PLAN.md). The
 *  verdict is the box's: `idle` and `standby` (off) take a notice; `busy` and `unknown` never. */
export type CastState = "idle" | "standby" | "busy" | "unknown";

export interface CastTv {
  id: string;
  name: string;
  model: string | null;
  state: CastState;
  why: string;
  castable: boolean;
  reading: { app_id: string | null; display_name: string | null; connected: boolean };
}

// --- Home network: the house's DNS (docs/archive/HOME_DNS_PLAN.md wave B; binding mock
// docs/mocks/home-network/a-devices.html). AdGuard counts lookups per device but not
// blocks, so `recent`/`recent_blocked` are a sample of each device's latest lookups.

export interface HomeNetDevice {
  ip: string;
  /** The owner's name for it, else what the router calls it, else "". */
  name: string;
  /** Lookups over the stats week. */
  queries: number;
  recent: number;
  recent_blocked: number;
  /** False when the box read no sample for it (past the busiest 24, or the read failed). */
  sampled: boolean;
}

export interface HomeNetCount {
  domain: string;
  count: number;
}

export interface HomeNetSummary {
  running: boolean;
  protection_enabled: boolean;
  /** Seconds until a timed pause ends by itself; 0 when on or paused until turned back on. */
  resumes_in_s: number;
  dns_addresses: string[];
  version: string;
  queries: number;
  blocked: number;
  devices: HomeNetDevice[];
  top_blocked: HomeNetCount[];
  top_queried: HomeNetCount[];
}

export interface HomeNetDeviceDetail {
  ip: string;
  name: string;
  queries: number;
  recent: number;
  recent_blocked: number;
  /** The names it was refused among its latest lookups, with the list that caught each. */
  top_blocked: (HomeNetCount & { list: string })[];
}

export interface HomeNetQuery {
  time: string;
  client: string;
  client_name: string;
  domain: string;
  type: string;
  blocked: boolean;
  reason: string;
  rule: string;
  list_id: number;
}

export interface HomeNetQueries {
  rows: HomeNetQuery[];
  oldest: string;
}

// --- Watched devices on the home Wi-Fi (docs/plans/LAN_DEVICES_PLAN.md L3; binding mock
// docs/mocks/lan-devices/c-timeline-lanes.html). Times are ISO instants.

/** One stretch online. `offline_at` is when it was last seen (when it really left) and
 *  `closed_at` when the box decided so, a wait later; both null while it is still online. */
export interface LanSpan {
  online_at: string;
  last_seen_at: string;
  offline_at: string | null;
  closed_at: string | null;
}

export interface LanDevice {
  id: string;
  name: string;
  mac: string;
  /** A randomized ("private") Wi-Fi address, most often a phone or tablet. */
  private: boolean;
  last_ip: string | null;
  offline_after_s: number;
  /** A push when it leaves the Wi-Fi, and one when it is back on it: two switches. */
  notify_offline: boolean;
  notify_online: boolean;
  /** Null until its first check. */
  online: boolean | null;
  state_since: string | null;
  last_seen_at: string | null;
  created_at: string;
  online_s_24h: number;
  online_s_7d: number;
  /** Newest first, over the range asked. */
  spans: LanSpan[];
}

/** How the watch's last check went: it looked, the sidecar couldn't, or location sharing
 *  is off so nothing is checked. `checked_at` is the last check that looked. */
export interface LanWatchStatus {
  state: "ok" | "failed" | "paused";
  at: string;
  checked_at: string | null;
}

export interface LanDevices {
  now: string;
  range: "24h" | "7d";
  devices: LanDevice[];
  watch: LanWatchStatus | null;
}

/** A device answering on the Wi-Fi now, from a sweep the owner asked for. Never stored. */
export interface LanNeighbor {
  ip: string;
  mac: string;
  private: boolean;
  hostname: string | null;
  /** The watched device it already is, by id. */
  watched: string | null;
}

export interface LanDiscovery {
  devices: LanNeighbor[];
  /** The box's own address on the LAN, and the router's. */
  address: string | null;
  gateway: string | null;
}

export interface LanDeviceInput {
  name: string;
  mac: string;
  offline_after_s: number;
  notify_offline: boolean;
  notify_online: boolean;
}

export interface HomeNetRules {
  blocked: string[];
  allowed: string[];
}

export type HomeNetRuleAction = "block" | "allow" | "clear";

export interface CastTvs {
  tvs: CastTv[];
}

export interface CastSendIn {
  tv_ids: string[];
  title: string;
  body?: string;
  /** A photo, base64 (JPEG, PNG or WebP); the box draws the frame from it. */
  picture_b64?: string | null;
  /** The whole 16:9 frame drawn on the phone, base64; the box casts it as drawn. */
  frame_b64?: string | null;
  seconds?: number;
}

export type CastOutcome = "shown" | "woke" | "skipped" | "failed";

export interface CastTvOutcome {
  tv_id: string;
  name: string;
  outcome: CastOutcome;
  why: string;
}

export interface CastNotice {
  id: string;
  sender: string;
  title: string;
  body: string;
  seconds: number;
  created_at: string;
  stopped_at: string | null;
  tvs: CastTvOutcome[];
}

/** GET /api/cast/now: one row per TV showing one of the box's casts (the floating cast
 *  button, docs/mocks/cast-float/). */
export interface CastNow {
  notice_id: string;
  tv_id: string;
  tv_name: string;
  sender: string;
  title: string;
  started_at: string;
  until: string;
  /** "live" for a camera's live picture; finer kinds may follow. */
  kind: string;
  /** The box's own check that the cast is still up on that TV, once it makes one: "unknown"
   *  (the TV can't be reached) and "lost" (the box restarted since: the TV may still show it,
   *  but nothing can take it down) change what the row says. A cast seen to leave is told by
   *  `ended_at`. */
  on_screen?: string | null;
  /** When the box saw it leave the TV, once it watches for that. */
  ended_at?: string | null;
  /** How it left: "turned off or closed", "something else took over", "replaced by another cast" or
   *  "closed on the TV". */
  ended_why?: string | null;
  /** The TV's own volume, 0-100, or null while it can't be read. */
  volume?: number | null;
  /** Only the TV's own remote moves its volume. */
  volume_fixed?: boolean;
  /** The player, for the remote: PLAYING, PAUSED, BUFFERING, IDLE, or null for none. */
  player_state?: string | null;
  /** Seconds into it as of this read, and how long it runs (null: a still or a live stream). */
  position?: number | null;
  duration?: number | null;
  can_pause?: boolean;
  can_seek?: boolean;
  muted?: boolean;
  /** A live stream, and the stretch the remote offers, in the same media time as
   *  `position` as of this read: `live_end` is live, `live_start` how far back it rewinds. */
  live?: boolean;
  live_start?: number | null;
  live_end?: number | null;
  /** Our YouTube video starts over each time it ends, and whether what is up could. */
  loop?: boolean;
  can_loop?: boolean;
}

/** POST/GET /api/cast/briefing: a report read aloud on one TV, a screen per story. The box
 *  reads it through first (`speaking`, `done` of `total` stories), makes the clip (`making`),
 *  casts it (`casting`), then it is `cast` (with its notice and each story's start in seconds)
 *  or `failed` with `why`. */
export interface BriefingCast {
  id: string;
  title: string;
  tv_id: string;
  state: "speaking" | "making" | "casting" | "cast" | "failed";
  done: number;
  total: number;
  titles: string[];
  chapters: number[];
  seconds: number;
  notice_id: string | null;
  why: string;
}

export type CastControlOp =
  | "play"
  | "pause"
  | "seek"
  | "jump"
  | "mute"
  | "unmute"
  | "loop"
  | "unloop";

/** POST /api/cast/{id}/control: `why` is "" when done, else "not_ours", "cant_pause",
 *  "cant_seek", "cant_loop", "fixed", "busy" or "no_answer". */
export interface CastControl {
  done: boolean;
  why: string;
  player: Partial<
    Pick<
      CastNow,
      | "player_state"
      | "position"
      | "duration"
      | "muted"
      | "live"
      | "live_start"
      | "live_end"
      | "loop"
      | "can_loop"
    >
  >;
}

/** POST /api/cast/{id}/volume: `why` is "" when set, else "not_ours", "fixed", "busy" or
 *  "no_answer". */
export interface CastVolume {
  set: boolean;
  volume: number | null;
  why: string;
}

export interface CastNoticeList {
  notices: CastNotice[];
  kept_s: number;
}

/** A send either went out (each TV with its outcome) or was turned away before anything was
 *  cast, with the box's reason. */
export type CastSendResult = { sent: CastNotice } | { refused: { status: number; reason: string } };

async function castPost(path: string, body: unknown): Promise<CastSendResult> {
  const transport = await getTransport();
  const response = await transport(path, {
    credentials: "same-origin",
    ...jsonInit("POST", body),
  });
  if (response.status === 401) {
    unauthorizedHandler?.();
    throw new ApiError(401, "Not authenticated");
  }
  const data = (await response.json().catch(() => ({}))) as Record<string, unknown>;
  if (response.ok) return { sent: data as unknown as CastNotice };
  // Only the box's own refusal ({reason}) is an answer; a missing sidecar (503), a refused
  // token (502) or anything else is a failure the screen words for itself.
  const detail = data.detail as { reason?: unknown } | undefined;
  if (response.status < 500 && detail && typeof detail.reason === "string") {
    return { refused: { status: response.status, reason: detail.reason } };
  }
  throw new ApiError(
    response.status,
    typeof data.detail === "string" ? data.detail : `Request failed: ${response.status}`,
  );
}

export function castFrameUrl(id: string): string {
  return `/api/cast/${encodeURIComponent(id)}/frame`;
}

/** A notice on the owner's desk panel (JPANEL_C6_PLAN.md §2): what the PWA's composer sends,
 *  and what the box answers. Text limits are UTF-8 bytes, checked on the box. */
export interface PanelNoticeIn {
  device_id: string;
  title: string;
  body?: string;
  choices?: string[];
  chime?: boolean;
  /** 0: until tapped; omitted: 20 s for a plain notice, until answered for a question. */
  hide_after_s?: number;
  /** How long it may wait on the panel (an answer's window), 30 s - 24 h. */
  ttl_s?: number;
  image_b64?: string;
  image_mode?: "full" | "banner";
}

/** `sent`, or the box's refusal (`offline` with `last_seen_s`, `not_accepting`, `quiet_hours`
 *  with `until`, `no_notice_surface`, `busy`, a picture it cannot take, …) with the HTTP
 *  status it came with and the rest of its detail. */
export type PanelNoticeResult =
  | { sent: { id: string; panel: string } }
  | {
      refused: {
        status: number;
        reason: string;
        until?: string;
        last_seen_s?: number | null;
      };
    };

export type PanelNoticeState =
  | "queued"
  | "delivered"
  | "shown"
  | "answered"
  | "dismissed"
  | "expired"
  | "withdrawn";

export interface PanelNoticeOut {
  id: string;
  device_id: string;
  sender: string;
  title: string;
  body: string;
  choices: string[];
  state: PanelNoticeState;
  answer: string | null;
  created_at: string;
  delivered_at: string | null;
  shown_at: string | null;
  finished_at: string | null;
  hide_after_s: number | null;
  image: { mode: "full" | "banner"; w?: number; h?: number } | null;
  audio_ms: number | null;
  expires_at: string | null;
  ttl_s: number;
  chime: boolean;
  /** What the panel draws: picture (the whole glass), banner, question or plain. */
  kind: "picture" | "banner" | "question" | "plain";
}

export interface PanelNoticeList {
  notices: PanelNoticeOut[];
  /** How long the box keeps a finished one, in seconds. */
  kept_s: number;
}

/** The picture as the panel will draw it, from the box's own encoder. */
export interface PanelNoticePreview {
  png_b64: string;
  w: number;
  h: number;
  bytes: number;
  posterize: number;
}

/** The notice's picture as the panel draws it, at most `w` wide. Immutable, so cacheable. */
export function panelNoticeImageUrl(id: string, w: number): string {
  return `/api/panel/notify/${encodeURIComponent(id)}/image?w=${w}`;
}

export interface PanelAgentAccess {
  agent_access: boolean;
}

/** The desk panel's alarm sounds: synthesized on the panel, no audio files. */
export type AlarmSound = "chime" | "beeps" | "rise";
export const ALARM_SOUNDS: AlarmSound[] = ["chime", "beeps", "rise"];
/** The panel's own limits (`ALARM_MAX`, `ALARM_LABEL_BYTES`); the box enforces both. */
export const ALARMS_MAX = 8;
export const ALARM_LABEL_MAX = 24;
/** What the panel's font draws, less `"` and `\`: JSON escapes those, and the panel's fetch
 *  buffer is sized for eight full labels with nothing escaped. The box refuses anything else,
 *  so it is said while typing. */
export const ALARM_LABEL_CHARS = /^[ !#-[\]-~]*$/;

/** One alarm as the owner sets it. `at` is minutes past midnight in the PANEL's zone; `days`
 *  is the panel's own mask, bit 0 Monday … bit 6 Sunday, and 0 rings once then switches off. */
export interface PanelAlarmIn {
  at: number;
  days: number;
  on: boolean;
  label: string;
  sound: AlarmSound;
}

export interface PanelAlarm extends PanelAlarmIn {
  id: number;
}

/** The list, and which version the panel last fetched: "On the panel" only when they match. */
export interface PanelAlarms {
  etag: string;
  alarms: PanelAlarm[];
  max: number;
  panel_etag: string | null;
  panel_seen_s: number | null;
}

/** The desk panel's settings the PWA may change (firmware-c6 0.0.21), by the box's names. Every
 *  value is a whole number in the panel's own encoding: switches 0/1, minutes of the day,
 *  `night_color` 0 red / 1 amber / 2 gray, `tz` an index into `zones`, percentages 10-100.
 *  Microphone gain and the tilt sensor's axes stay in the debug console. */
export type PanelSettingKey =
  | "night_on"
  | "night_from"
  | "night_to"
  | "night_color"
  | "show_date"
  | "tz"
  | "notif_accept"
  | "notif_quiet"
  | "notif_chime"
  | "brightness"
  | "volume"
  | "read_aloud"
  | "auto_rotate";

export type PanelSettingValues = Partial<Record<PanelSettingKey, number>>;

/** What the panel last reported and what waits for it on the box. `reported` is null until a
 *  panel whose firmware reports its settings has picked up; the panel's word always wins. */
export interface PanelSettingsOut {
  supported: boolean;
  reported: PanelSettingValues | null;
  reported_s: number | null;
  online: boolean;
  pending: PanelSettingValues;
  version: number;
  zones: string[];
  night_colors: string[];
}

/** Letters and spaces only, and short. TWO unrelated systems constrain this and the stricter one
 *  wins: the panel's 5x7 font has no glyph for an apostrophe and draws it as NOTHING, and the
 *  wake word runs through MultiNet, which matches phonemes — so digits and punctuation are not
 *  sayable at all. The box refuses the same set; this is so the owner finds out while typing. */
export const PET_NAME_CHARS = /^[A-Za-z][A-Za-z ]*$/;
export const PET_NAME_MAX = 12;

/** What a revoke retired: the unit's name, and how many live keys it had. More than one is
 *  normal for a panel flashed repeatedly before the flash began retiring what it replaced. */
export interface PanelRevoked {
  name: string;
  keys: number;
}

/** One panel's thread: the messaging surface is grouped by panel because "which twin,
 *  and how many have I not heard" is the question being asked at work. */
export interface JpanelThread {
  device_id: string;
  name: string;
  /** Messages from THIS panel the owner has not played. */
  unplayed: number;
  /** Newest first, as the route serves them. */
  messages: JpanelMessage[];
  /** Where this thread's next older page starts (`?before=`); null when nothing is older. */
  earlier?: string | null;
}

export interface JpanelMessages {
  panels: JpanelThread[];
}

/** One exchange between a child and the pet. */
export interface JpanelPetTurn {
  id: string;
  /** What the panel heard, after the wake word is stripped — the full text, not the log's 120. */
  heard: string;
  reply: string;
  /** Kept because they answer "why did she give up waiting" months later. */
  stt_ms: number;
  llm_ms: number;
  tts_ms: number;
  total_ms: number;
  created_at: string;
}

/** One panel's conversations with the pet, newest first. */
export interface JpanelPetChat {
  device_id: string;
  label: string;
  turns: JpanelPetTurn[];
}

export interface JpanelChats {
  panels: JpanelPetChat[];
}

export interface JpanelCleared {
  deleted: number;
  kept: number;
  /** Whose unheard messages were kept, per panel. A thread holds what her sister sent her
   *  too, so the kept count is not always the thread's own child's. Absent from an older box. */
  kept_for?: { device_id: string; name: string; kept: number }[];
}

/** Playable URL for one message's audio.
 *
 *  A URL helper rather than an `api.*` method for the same reason `sdrRecordingUrl` is:
 *  the bytes never go through `request()`, which reads the body as JSON. In `dev:mock`
 *  nothing serves them, so the play button reports it could not play — the fixture's job
 *  is the transcripts, which are what this surface is for. */
export function jpanelAudioUrl(id: string): string {
  return `/api/jpanel/messages/${encodeURIComponent(id)}/audio`;
}

// ===== Sci-fi RPG (docs/plans/SCIFI_RPG_PLAN.md §11, the contract C renders) =====

export type RpgOutcome = "critical" | "success" | "partial" | "bad";
export type RpgGameStatus = "setup" | "playing" | "waiting" | "paused" | "done";
/** `guest`: a seat played through a seat link (§3b); the runner waits on it like the owner's. */
export type RpgSeatKind = "owner" | "persona" | "empty" | "guest";

/** `engine.Character.to_dict()`. */
export interface RpgSheet {
  name: string;
  playbook: string;
  actions: Record<string, number>;
  stress: number;
  trauma: string[];
  harm: Record<string, string[]>;
  xp: Record<string, number>;
  abilities: string[];
  dead: boolean;
}

export interface RpgSeat {
  seat: string;
  kind: RpgSeatKind;
  persona?: string;
  character_id?: number;
  sheet?: RpgSheet;
}

/** A character's save point (`/api/rpg/characters/{id}/snapshots`): their whole state at a
 *  moment, taken by the game or by the owner. */
export interface RpgSnapshot {
  id: number;
  kind: "manual" | "game_start" | "game_end" | "training" | "healing" | "shop" | "revert";
  kind_words: string;
  label: string;
  /** The owner's own: kept until deleted, never dropped at the cap. */
  pinned: boolean;
  campaign_id: number | null;
  game_id: number | null;
  created_at: string;
  summary: {
    name: string;
    age?: number;
    credits?: number;
    upp?: string;
    condition?: string;
    skills?: Record<string, number>;
    items?: string[];
    training?: string;
  };
}

export interface RpgSnapshotDetail extends RpgSnapshot {
  /** What reverting would change about the character now, in words. */
  changes: string[];
  /** The save point as the readable Markdown sheet. */
  sheet_md: string;
}

/** One line of a character's campaign log: the owner's own, or one its AI seat kept in play. */
export interface RpgLogEntry {
  at: string;
  by: "owner" | "seat";
  game?: number;
  text: string;
  /** Kept by a seat at a table with a guest: shown, but read back to the seat as a guest's words. */
  from_guest_table?: boolean;
}

export interface RpgClock {
  id: string;
  name: string;
  segments: number;
  filled: number;
  thread_note_id: number | null;
}

export interface RpgShip {
  name: string;
  hull: { name: string; segments: number; filled: number };
  systems: Record<string, number>;
  credits: number;
  heat: number;
}

export interface RpgRollOptions {
  push: boolean;
  bargain: string | null;
  trade: ("effect" | "position")[];
  help_offers: string[];
}

export type RpgPending =
  | { id: string; seat: string; type: "move" }
  | {
      id: string;
      seat: string;
      type: "roll";
      roll: "action";
      action: string;
      position: string;
      effect: string;
      why: string;
      stage: "choose" | "pick";
      options: RpgRollOptions;
      pool: number | null;
      sides: number;
      picks: number | null;
      picked: number;
    }
  | {
      id: string;
      seat: string;
      type: "roll";
      roll: "resist" | "vice";
      attribute: string;
      consequence: string;
      stage: "choose" | "pick";
      pool?: number | null;
      sides?: number;
      picks?: number | null;
      picked?: number;
    }
  | TravellerCheckPending
  | { id: string; seat: string; type: "help"; for_seat: string; action: string }
  | { id: string; seat: string; type: "downtime"; left: number };

/** A DM as the Traveller engine names it: where it comes from and what it adds. */
export interface TravellerDm {
  source: string;
  value: number;
}

/** A Traveller check the referee called, waiting on its dice (rpg/traveller/play.py). */
export interface TravellerCheckPending {
  id: string;
  seat: string;
  type: "roll";
  roll: "check";
  /** Null for a check on a characteristic alone. */
  skill: string | null;
  characteristic: string | null;
  difficulty: string;
  /** What the dice plus every DM must reach. */
  target: number;
  dms: TravellerDm[];
  boon: boolean;
  bane: boolean;
  why: string;
  stage: "pick";
  pool: number;
  sides: number;
  picks: number | null;
  picked: number;
  attack?: { target: string; target_name: string; damage: string; melee?: boolean };
  /** First aid or surgery: the Medic check's Effect heals the patient. */
  treat?: { patient: string; patient_name?: string; method: string };
}

export type TravellerOutcome =
  | "exceptional failure"
  | "failure"
  | "marginal failure"
  | "marginal success"
  | "success"
  | "exceptional success";

/** A Traveller roll in the transcript: a check or an attack, an initiative, or damage. */
export type TravellerRollEntry =
  | {
      t: "roll";
      seat: string;
      roll: "check" | "attack" | "initiative";
      skill?: string | null;
      characteristic?: string | null;
      difficulty?: string | null;
      /** Initiative: whose it is (an NPC's has the GM's seat). */
      who?: string;
      dice: number[];
      kept: number[];
      dms: TravellerDm[];
      boon: boolean;
      bane: boolean;
      total: number;
      target: number;
      effect: number;
      outcome: TravellerOutcome;
      why?: string;
      target_id?: string;
      target_name?: string;
      /** A Medic check that treats `target_name`: first aid or surgery. */
      treat?: string;
      picked_by: "owner" | "engine";
      at: string;
    }
  | {
      t: "roll";
      seat: string;
      roll: "damage";
      target_id: string;
      target_name: string;
      dice: number[];
      expr: string;
      /** The dice before bonuses; null for damage set without dice (a fall, fire). */
      dice_total?: number | null;
      bonuses: TravellerDm[];
      raw: number;
      armour: number;
      ap: number;
      points: number;
      stun: boolean;
      /** Where the points went, characteristic by characteristic, in order. */
      taken: Record<string, number>;
      upp: string;
      unconscious: boolean;
      dead: boolean;
      /** A Stun hit that took END to 0: the rounds the target can do nothing (p75). */
      stunned_rounds?: number;
      /** An animal's Hits at the start and left after the hit (p80). */
      hits?: number;
      hits_left?: number;
      driven_off?: boolean;
      destroyed?: boolean;
      why?: string;
      picked_by: "owner" | "engine";
      at: string;
    }
  | {
      t: "roll";
      /** The Traveller reacted to, or null for the crew at large. */
      seat: string | null;
      roll: "reaction";
      npc: string;
      table: string;
      table_name: string;
      pages: string;
      expr: string;
      dice: number[];
      natural: number;
      dms: TravellerDm[];
      total: number;
      /** The pack's row and its words; null where the pack leaves a gap. */
      row: string | null;
      result: string | null;
      why?: string;
      picked_by: "engine";
      at: string;
    };

/** One side of a fight, in initiative order. */
export interface TravellerCombatant {
  id: string;
  name: string;
  initiative: number;
  dex: number;
  first_round?: number;
}

export interface TravellerNpc {
  id: string;
  name: string;
  chars: TravellerBody;
  armour: number;
  attack_dm: number;
  weapon: string;
  out?: boolean;
  dead?: boolean;
  /** An animal (p80): its starting Hits and what is left; damage comes off these alone. */
  hits?: number;
  hits_now?: number;
  driven_off?: boolean;
}

/** Characteristics as the engine stores them: each at full, what is lost, and stun. */
export interface TravellerBody {
  full: Record<string, number>;
  lost?: Record<string, number>;
  /** END points lost to stun, which come back on their own. */
  stunned?: number;
}

/** A Traveller crew's ship (rpg/traveller/ship.py): each stat only where the setting or the
 *  pack's spacecraft gives it, and what play has spent of its fuel, hull and account. */
export interface TravellerShip {
  name: string;
  class?: string;
  class_name?: string;
  tons?: number;
  jump?: number;
  thrust?: number;
  hull?: number;
  hull_now?: number;
  fuel?: number;
  fuel_now?: number;
  /** Tons of the fuel aboard that are unrefined (DM-2 on the jump that burns them). */
  fuel_unrefined?: number;
  cargo?: number;
  payment?: number;
  maintenance?: number;
  /** Months of maintenance skipped and not yet caught up. */
  maintenance_skipped?: number;
  account?: number;
  where?: string;
  armour?: number;
  sensors?: string;
  weapons?: TravellerShipWeapon[];
  /** Critical hits standing on the ship, by location, at their Severity (1 to 6). */
  crits?: Record<string, number>;
  /** What fights broke beyond the criticals: Thrust and armor lost, each damaged gun. */
  damage?: { thrust_lost?: number; armour_lost?: number; guns?: Record<string, string> };
  staterooms?: number;
  low_berths?: number;
  /** Freight, mail and speculative goods aboard. */
  hold?: TravellerLot[];
  passengers?: TravellerPassengers[];
  /** Crew hired for pay, beside the Travellers. */
  crew_hired?: { name: string; role: string; salary: number; level?: number }[];
  /** The last month's running costs, by item, with their `total`. */
  last_month?: Record<string, number>;
}

/** A lot in the ship's hold: goods bought on speculation, or freight or mail to deliver. */
export interface TravellerLot {
  id: string;
  kind: "goods" | "mail" | "major" | "minor" | "incidental";
  name: string;
  tons: number;
  from?: string;
  /** Goods: what the crew paid for the lot. */
  cost?: number;
  /** Freight and mail: where it goes and what it pays on delivery. */
  to?: string;
  pay?: number;
}

export interface TravellerPassengers {
  id: string;
  kind: "high" | "middle" | "basic" | "low";
  count: number;
  to: string;
  fare: number;
}

/** What is on offer at the world the crew is at: passage, freight, mail and goods. */
export interface TravellerMarket {
  world: string;
  offers: {
    id: string;
    kind: string;
    count?: number;
    tons?: number;
    to?: string;
    fare?: number;
    pay?: number;
    name?: string;
    price?: number;
    illegal?: boolean;
    /** The world the offer stands at; each world keeps its own. */
    at?: string;
    /** Game seconds when it was found; it stands a week. */
    found?: number;
  }[];
}

/** A ship's weapon: its damage dice, longest range band ("any" for a missile) and mount. */
export interface TravellerShipWeapon {
  name: string;
  damage: string;
  range: string;
  mount: string;
  /** "", "bane", "disabled" or "destroyed". */
  state?: string;
  fired?: boolean;
  /** "missile" or "sand" where the entry names it; otherwise read from the name. */
  kind?: string;
  /** Missiles or sand canisters left in the turret, in a fight. */
  ammo?: number;
  /** Weapons of this one kind in a double (2) or triple (3) turret, fired as one. */
  count?: number;
}

/** One ship in a space fight; range is kept from the crew's ship ("ship"). */
export interface TravellerSpaceShip {
  id: string;
  name: string;
  side: "crew" | "them";
  initiative: number;
  thrust: number;
  thrust_lost?: number;
  /** The Thrust each critical location took, given back while it is jury-rigged. */
  thrust_from?: Record<string, number>;
  thrust_left: number;
  evade: number;
  hull: number;
  hull_now: number;
  armour: number;
  armour_lost?: number;
  sensors: string;
  weapons: TravellerShipWeapon[];
  crits: Record<string, number>;
  repaired?: string[];
  locks: string[];
  band?: string;
  out?: string;
  tl?: number;
  /** Its communications jammed for the rest of the fight. */
  jammed?: boolean;
  /** Sand put up this round: armor against the next laser (from `against`, if named). */
  sand?: { against: string; armour: number } | null;
  /** The captain's Leadership Effect on this round's initiative. */
  initiative_dm?: number;
  /** An overloaded M-drive's extra Thrust waiting for next round. */
  boost?: number;
  /** Its power plant's output, when the referee gave one. */
  power?: number;
  /** Systems the engineer took offline: weapon names or "non-essentials". */
  offline?: string[];
  /** The pilot's Aid Gunners task chain DM, for the round it was rolled. */
  aid?: { round: number; dm: number } | null;
  /** Caught by surprise: it does nothing in round 1. */
  surprised?: boolean;
}

/** Missiles one ship launched at one target in one round, flying as one. */
export interface TravellerSalvo {
  id: string;
  ship: string;
  target: string;
  missiles: number;
  /** Rounds until it strikes; 0 strikes this round. */
  rounds: number;
  launched: string;
}

/** Boarders aboard another ship, until the engine decides it. */
export interface TravellerBoarding {
  id: string;
  ship: string;
  target: string;
  rounds: number;
  stage: "assault" | "pacify";
}

export interface TravellerSpaceFight {
  round: number;
  why: string;
  ships: TravellerSpaceShip[];
  order: string[];
  stations: Record<string, { station: string; weapon?: number }>;
  salvos?: TravellerSalvo[];
  boardings?: TravellerBoarding[];
  /** Ship pairs ("a|b") docked together. */
  docked?: string[];
  /** Each dogfight's result, by round; "" for a draw. */
  dogfights?: { pair: string; round: number; winner: string; margin: number }[];
}

/** A world the table has seen, by its UWP ("B564745-8"). */
export interface TravellerWorld {
  name: string;
  uwp: string;
  note: string;
  at: string;
  /** Its trade codes: the book's, or what its UWP earns. */
  codes?: string[];
  zone?: "green" | "amber" | "red";
}

export interface TravellerCombat {
  round: number;
  order: TravellerCombatant[];
  npcs: TravellerNpc[];
  why: string;
  /** Who is stunned past END 0, and the last round they can do nothing (p75). */
  stunned?: Record<string, number>;
}

export interface RpgGameState {
  version: number;
  scene: { title: string; number: number; summary_so_far: string };
  spotlight: { seat: string; since: string } | null;
  seats: RpgSeat[];
  clocks: RpgClock[];
  ship: RpgShip;
  pending: RpgPending | null;
  queued: boolean;
  budget: { turns: number; turn_cap: number; started_at: string };
  /** Set on a Traveller game, which also carries its fight and the time played. */
  ruleset?: "traveller";
  combat?: TravellerCombat | null;
  space?: TravellerSpaceFight | null;
  time?: { seconds: number };
  worlds?: TravellerWorld[];
  /** A shopping trip the referee opened: the crew buys up to this tech level, here. */
  shop?: { tl: number; place: string; opened: string } | null;
  market?: TravellerMarket;
  /** What the referee has recorded as true right now, newest first: the table's facts only. */
  facts?: { key: string; value: string }[];
  /** The runner's own bookkeeping; the PWA does not read it. */
  table?: unknown;
  /** How full each voice's context was on its last call ("gm", or a crew seat). */
  context?: Record<string, RpgVoiceContext>;
}

/** One voice's last call: its prompt (`cached` of it from the prompt cache), what it wrote,
 *  the window it had (0 when unknown) and how hard it thought. */
export interface RpgVoiceContext {
  prompt: number;
  cached: number;
  out: number;
  window: number;
  effort: string;
  model: string;
  at: string;
}

export type RpgEffortName = "gm" | "seat" | "ask" | "talk";
export type RpgEffortLevel = "none" | "low" | "medium" | "high";

/** A scene picture the box painted for a game (or is painting, or could not paint). It shows
 *  under transcript line `at`; `url` is set once it is ready. */
export interface RpgPicture {
  id: number;
  at: number;
  source: "scene" | "moment" | "asked";
  status: "painting" | "ready" | "failed";
  reason: string | null;
  url: string | null;
  created_at: string;
}

/** A game's pictures, whether the box can paint at all, and the game's own switch. */
export interface RpgPictures {
  available: boolean;
  on: boolean;
  painting: boolean;
  pictures: RpgPicture[];
}

/** Vesper's voice (rpg/voice.py): a Kokoro voice id, a pitch in semitones and a speed. */
export interface RpgGmVoice {
  voice: string;
  pitch: number;
  speed: number;
  /** The owner picked it: the box never makes Vesper a voice over it. */
  locked?: boolean;
  /** Who Vesper is, for the voice designer: Describe starts from it. */
  idea?: string;
}

/** A crew character's voice: what their turn says they do is read at the narration pitch,
 *  what they say in quotes at the speaking pitch. */
export interface RpgCharacterVoice {
  id: number;
  name: string;
  voice: string;
  narration_pitch: number;
  speaking_pitch: number;
  /** False while they speak in the voice picked for them by default. */
  chosen: boolean;
  /** Who they are, from their sheet, for the voice designer: Describe starts from it. */
  idea?: string;
}

/** A campaign NPC and the voice they speak in. `own` is one of the owner's voices (made for
 *  them, recorded, or picked), which stands for the rest of the campaign. */
export interface RpgCastMember {
  key: string;
  name: string;
  voice: string;
  own: boolean;
  idea: string;
}

export interface RpgCast {
  npcs: RpgCastMember[];
  /** The box can make voices: the voice designer is installed. */
  can_make: boolean;
  /** Speakers whose voices are being made now, as "npc:<campaign>:<key>". */
  making: string[];
}

/** Every voice at the table: Vesper's, her NPC pools, and each roster character's. */
export interface RpgVoices {
  gm: RpgGmVoice;
  npc: { female: string[]; male: string[] };
  characters: RpgCharacterVoice[];
}

/** A change to the voices: each part named is replaced whole; a character set to null goes
 *  back to their default voice. */
export interface RpgVoicesIn {
  /** A part left out keeps what is stored. */
  gm?: Partial<Pick<RpgGmVoice, "voice" | "pitch" | "speed">>;
  npc?: { female?: string[]; male?: string[] };
  characters?: Record<
    string,
    { voice?: string; narration_pitch?: number; speaking_pitch?: number } | null
  >;
}

/** One stretch of a transcript line, rendered in its speaker's voice. */
export interface RpgVoicePart {
  who: string;
  voice: string;
  pitch: number;
  speed: number;
  text: string;
  /** The voice's own effects (Voice → the deck); absent from an older box. */
  chorus?: boolean;
  robot?: boolean;
}

/** The lines from a transcript index on, as parts to read aloud one after another. */
export interface RpgVoiceScript {
  available: boolean;
  on: boolean;
  /** Where the next read starts. */
  next: number;
  lines: { at: number; parts: RpgVoicePart[] }[];
}

/** Whether every game call's thinking is kept for the owner, and each kind of call's level. */
export interface RpgThinking {
  show: boolean;
  efforts: Record<
    RpgEffortName,
    { default: RpgEffortLevel; levels: RpgEffortLevel[]; override: RpgEffortLevel | null }
  >;
}

export interface RpgRollEntry {
  t: "roll";
  seat: string;
  roll: "action" | "resist" | "engagement" | "vice";
  dice: number[];
  kept: number;
  outcome: RpgOutcome;
  action?: string;
  position?: string;
  effect?: string;
  pool?: number;
  pushed?: boolean;
  bargain?: boolean;
  helped?: boolean;
  picked_by: "owner" | "engine";
  at: string;
}

/** Who table talk is for: the whole table, the people, the AI seats, or the GM. */
export type RpgTalkTo = "everyone" | "people" | "ai" | "gm";

export type RpgEntry =
  | { t: "narration"; seat: string; text: string; at: string }
  /** `reply_to`: a crewmate's spoken answer to that seat's line, not a move. */
  | { t: "speech"; seat: string; text: string; reply_to?: string; at: string }
  /** A model's thinking, kept while the owner shows it. A guest's copy carries no text. */
  | {
      t: "thought";
      seat: string;
      kind?: "gm" | "seat" | "reply" | "talk";
      effort?: string;
      text?: string;
      at: string;
    }
  /** Out-of-character table talk: a person's (`to` set) or an AI seat's or the GM's reply. */
  | { t: "talk"; seat: string; text: string; to?: RpgTalkTo; reply?: boolean; at: string }
  | RpgRollEntry
  | TravellerRollEntry
  | {
      t: "change";
      kind:
        | "harm"
        | "stress"
        | "trauma"
        | "clock"
        | "ship"
        | "credits"
        | "heat"
        | "xp"
        | "heal"
        | "opposed"
        | "combat"
        | "space"
        | "look"
        | "time"
        | "training"
        | "world"
        | "cargo"
        | "trade"
        | "upkeep"
        | "fact"
        | "gear"
        | "shop"
        | "rads";
      seat?: string;
      detail: Record<string, unknown>;
      at: string;
    }
  | { t: "scene"; number: number; title: string; at: string }
  | { t: "end"; summary: string; at: string }
  /** The GM took back its words at these indices, at the owner's word, and says them again. */
  | { t: "retract"; seat: string; of: number[]; why: string; at: string };

export interface RpgGame {
  id: number;
  campaign_id: number;
  kind: string;
  title: string;
  status: RpgGameStatus;
  sessions: number;
  state: RpgGameState;
  updated_at: string;
  /** Present on a single game's read; with `?after=n` it holds entries n+1 onward. */
  transcript?: RpgEntry[];
}

/** A seat link as minted: the token is in this response and nowhere else, ever. */
export interface RpgSeatLinkMinted {
  link_id: string;
  token: string;
  expires_at: string;
  seat: string;
  turn_budget: number;
}

export type RpgSeatLinkStatus = "live" | "suspended" | "revoked" | "expired" | "ended";

/** A game's seat link as listed: never the token. */
export interface RpgSeatLink {
  link_id: string;
  seat: string;
  expires_at: string;
  turns_used: number;
  turn_budget: number;
  status: RpgSeatLinkStatus;
  created_at: string;
}

/** A persona a seat or the GM may use. `crew` is the pseudo-persona that plays a roster
 *  character from its story alone, with no JBrain agent behind it. */
export interface RpgPersona {
  name: string;
  label: string;
  /** What it may take at the table: the GM seat, a crew seat, or both. */
  roles: ("gm" | "player")[];
}

/** A tap on a hidden board. `faces` is the board just tapped, in section order, so the die can
 *  show every face with the pick highlighted; untapped boards never leave the server. */
export interface RpgPickResult {
  face: number;
  faces: number[];
  done: boolean;
  roll?: RpgRollEntry | TravellerRollEntry;
}

export type RpgChoice =
  | { push: boolean; bargain: boolean; trade: "effect" | "position" | null; help: string | null }
  | { resist: boolean };

/** A roster character (`api/rpg_characters.py`): the sheet is `Character.to_dict()` plus its
 *  setting, the story its look, drive, flaw, voice and history. */
export interface RpgCharacter {
  id: number;
  name: string;
  setting: string | null;
  /** "fitd" for the dice-pool games; "traveller" for a Traveller (its sheet is a lifepath). */
  ruleset?: string;
  sheet: RpgSheet & { setting?: string };
  story: Record<string, string>;
  portrait_url: string | null;
  updated_at: string;
}

/** A rules pack on the box (`api/rpg_traveller.py`). */
export interface TravellerPack {
  id: string;
  name: string;
  edition: string;
  credit: string;
  ruleset: string;
}

/** A glossary entry from the owner's rules pack: the text of every Traveller ⓘ. */
export interface TravellerTerm {
  id: string;
  term: string;
  kind: string;
  summary: string;
  pages: string;
  aka?: string[];
  see?: string[];
  /** A skill's specialties, to pick from instead of typing one. */
  specialities?: string[];
  /** What each specialty covers, by its name. */
  speciality_info?: Record<string, string>;
}

export interface TravellerCareerRecord {
  career: string;
  assignment: string;
  terms: number;
  rank: number;
  officer_rank: number | null;
  mustered: boolean;
}

export interface TravellerLogEntry {
  term: number;
  what: string;
  [part: string]: unknown;
}

/** One item holding the lifepath; a `choice` carries its options in words. */
/** A skill package's entry at the end of creation: whether it asks for a specialty and
 *  whether this Traveller has already taken it. */
export interface TravellerPackageEntry {
  label: string;
  specialities: string[] | null;
  taken: boolean;
}

export interface TravellerPending {
  kind: "choice" | "event" | "text" | "shares" | "parole" | "ageing" | "crisis" | "item";
  /** A budget benefit ("Weapon"): its limits, the pack's gear within them, and on a repeat
   *  the skills it may be instead. */
  benefit?: string;
  budget?: number | null;
  tl?: number | null;
  gear?: TravellerGear[];
  repeat_skills?: { skill: string; specialities: string[] | null }[];
  source: string;
  text?: string;
  entry?: string;
  options?: { label: string; specialities: string[] | null }[];
  applied?: Record<string, unknown>[];
  /** Tables the event sends the Traveller to. `ways` is how the next may be taken: a plain
   *  "roll", a set row ("result", with its `result_text`), or "lowest" of `lowest_of` rolls
   *  ("highest" of `highest_of`). */
  rolls?: {
    table: string;
    ways?: ("roll" | "result" | "lowest" | "highest")[];
    result?: number;
    result_text?: string;
    lowest_of?: number;
    highest_of?: number;
  }[];
  effect?: [number, number, number];
  dice?: string;
  /** An event the pack left in words: each sentence that asks for something, as actions. */
  hints?: TravellerHint[];
  /** For a "raise one of your skills" hint: the skills held and what each becomes. */
  own_skills?: { label: string; skill: string; specialities: string[] | null }[];
  /** For an "any skill of your choice" hint: every skill, with its specialties if any. */
  any_skills?: { skill: string; specialities: string[] | null }[];
  /** For a convert hint: the Traveller's associates, by their place on the sheet. */
  associates?: { index: number; kind: string; note: string; about?: string }[];
  /** What the pack typed and the engine already applied, in words. */
  done?: string[];
  /** What each step of a worded event did, kept by the engine: its check, injury, changes. */
  steps?: Record<string, TravellerEventStep>;
  /** The result of the event's last check. */
  outcome?: "success" | "failure";
}

export interface TravellerEventStep {
  check?: "success" | "failure";
  /** The check's total and target, kept with the step so Back shows this step's own roll. */
  total?: number;
  target?: number;
  injury?: { characteristic: string; lost: number };
  /** A parole roll the step made, and the threshold it left. */
  parole?: { how: string; value: number };
  applied?: { kind: string; args: Record<string, unknown> }[];
}

export interface TravellerGear {
  id: string;
  name: string;
  section: string;
  category: string | null;
  cost: number;
  tl: number;
  summary: string;
  stats: Record<string, unknown>;
}

export interface TravellerHintAction {
  label: string;
  /** `parole_roll` rolls a die on a prisoner's Parole Threshold (`args.how`: reduce or reroll). */
  action?: "adjust" | "event_check" | "parole_roll";
  args?: Record<string, unknown>;
  /** A skill whose specialty the words leave open: pick one of these. */
  specialities?: string[] | null;
  /** The pick is from a list the event card shows (own_skills or any_skills). */
  pick?: "own_skill" | "any_skill" | "injury_dice" | "convert";
  /** A convert pick: which of the Traveller's associates may turn, and into what. */
  from?: string[];
  to?: string[];
  /** How many of this step's actions to take ("two other characteristics"). */
  count?: number;
  level?: number | null;
  dice?: boolean;
  /** An event check's chance for this Traveller, in percent (null before PSI is tested). */
  chance?: number | null;
}

export interface TravellerHint {
  sentence: string;
  actions: TravellerHintAction[];
  /** The step follows a check's result ("If you succeed, ..."), or either (null). */
  when?: "success" | "failure" | null;
}

export interface TravellerLifepath {
  name: string;
  step: string;
  upp: string | null;
  rolled: number[] | null;
  chars: { full: Record<string, number>; lost?: Record<string, number> } | null;
  skills: { base: Record<string, number>; specialities: Record<string, Record<string, number>> };
  age: number;
  terms: number;
  /** A term has ended and the next has not begun: the gap where leaving and mustering sit. */
  between?: boolean;
  careers: TravellerCareerRecord[];
  current: number | null;
  education: Record<string, unknown>;
  /** `about`: the player's own line on who they are; "" when skipped, absent until asked. */
  associates: { kind: string; note: string; about?: string }[];
  items: string[];
  credits: number;
  debt: number;
  pension: number;
  ship_shares: number;
  cash_rolls: number;
  dms: Record<string, number>;
  /** The draft is once in a life. */
  drafted?: boolean;
  injuries: { characteristic: string; points: number; career: string | null; rank: number }[];
  forced_next: { career: string; why: string; assignment?: string } | null;
  term: { failed_qualification?: boolean; [flag: string]: unknown };
  muster: { rolls?: number };
  /** The player's own account of each term, keyed by term number. */
  notes?: Record<string, string>;
  log: TravellerLogEntry[];
}

export interface TravellerRoll {
  action: string;
  args: Record<string, unknown>;
  dice: number;
  sides: number;
  picked: number[];
}

/** One change to a Traveller's gear: started with, gained, bought, lost, sold, or a note. */
export interface TravellerGearEntry {
  change: "start" | "gain" | "buy" | "lose" | "sell" | "note";
  item: string;
  qty: number;
  /** creation, play (the referee or a trip in a game), shop (between games), sheet (by hand). */
  where: "creation" | "play" | "shop" | "sheet";
  why: string;
  /** When, as ISO time; null for what they had before the log began. */
  at: string | null;
  cost?: number;
  credits?: number;
  gear?: string;
  place?: string;
}

export interface TravellerHeld {
  name: string;
  qty: number;
  /** The pack's gear id where a buy named one. */
  gear: string | null;
  /** The latest note on it, or else why it came. */
  note: string;
}

export interface TravellerInventory {
  held: TravellerHeld[];
  log: TravellerGearEntry[];
}

/** A piece of the rules pack's gear on the shop's shelves (`inventory.shelf`), with its page. */
export interface TravellerShopGear extends TravellerGear {
  pages: string;
}

export type TravellerGearChange =
  | { change: "buy"; item: string; qty?: number; tl?: number | null }
  | { change: "sell"; item: string; qty?: number }
  | { change: "gain" | "lose"; item: string; qty?: number; why: string }
  | { change: "note"; item: string; why: string };

/** A Traveller in the making (`rpg/traveller/creation.py` `view`). */
/** A roll as the term guide states it: the characteristic used, the DM it brings and the
 *  chance of making it (null when the pack's characteristic is not one this sheet has). */
export interface TravellerOdds {
  label: string;
  characteristic?: string;
  dm?: number;
  chance: number | null;
}

export interface TravellerGuide {
  careers: {
    id: string;
    summary: string;
    pages: string;
    qualify: TravellerOdds | null;
    qualify_dms: string[];
    military: boolean;
    assignments: {
      id: string;
      summary: string;
      /** Qualification as this assignment reads it (a university DM can name one). */
      qualify?: TravellerOdds | null;
      survival: TravellerOdds | null;
      advancement: TravellerOdds | null;
    }[];
  }[];
  education: {
    id: string;
    summary: string;
    entry: TravellerOdds | null;
    graduation: TravellerOdds | null;
  }[];
}

/** A skill under study between adventures: the study period's weeks, the periods won and
 *  needed for the next level, and the period's EDU check with this Traveller's DM. */
export interface TravellerTraining {
  skill: string;
  level: number;
  weeks: number;
  period_weeks: number;
  periods: number;
  needed: number;
  /** The period's weeks are in: its check is owed before more study counts. */
  due: boolean;
  characteristic: string;
  target: number;
  dm: number;
  /** Skill levels still open under the lifelong limit, 3 x (INT + EDU). */
  room: number | null;
}

export interface TravellerView {
  id: number;
  name: string;
  /** Set only by an upload: a Traveller has no portrait until the owner gives it one. */
  portrait_url?: string | null;
  pack: string;
  step: string;
  lifepath: TravellerLifepath;
  options: Record<string, unknown>;
  /** On the term step: each career and education explained, with this Traveller's odds. */
  guide?: TravellerGuide | null;
  pending: TravellerPending[];
  /** Items named only by their budget benefit ("Weapon"), by index: each can be chosen. */
  unchosen_items?: number[];
  /** What each term was, in a line ("Joined the Army (Infantry). Promoted."), by term. */
  term_heads?: Record<string, string>;
  /** The written history the owner saved (the character's `history` story field). */
  history?: string | null;
  /** How the Traveller looks now (the `look` story field), editable mid-game. */
  appearance?: string | null;
  /** Who they are, which an AI seat playing them reads; locked while a game is under way. */
  personality?: string | null;
  /** How play changed their look, as the referee marked it (a torn shirt, a bandage). */
  marks?: string | null;
  /** Their gear as a history (`rpg/traveller/inventory.py`): what they carry, and the log. */
  inventory?: TravellerInventory;
  check: {
    roll: string;
    target: number;
    characteristics: { name: string; value: number; dm: number }[];
    /** Every other DM the roll applies (terms served, an event, a graduate's bonus). */
    dms: { label: string; value: number }[];
  } | null;
  /** The step's own terms, for its coach card. */
  help: TravellerTerm[];
  /** The sheet's terms (UPP, money, skills), on every step. */
  glossary: TravellerTerm[];
  /** What each item on the sheet is (gear, ship, benefit), keyed by the name it shows. */
  item_terms?: Record<string, TravellerTerm>;
  /** What each characteristic is for, keyed STR … SOC (only those the pack explains). */
  characteristics: Record<string, TravellerTerm>;
  /** What each skill is for, keyed by its lower-case name ("vacc suit"). */
  skills: Record<string, TravellerTerm>;
  roll: TravellerRoll | null;
  held: { action: string; args?: Record<string, unknown>; faces: number[] } | null;
  rolls: string[];
  /** A skill under study between adventures, or null. */
  training?: TravellerTraining | null;
  /** After a step: what it returned, and the faces it read. */
  result?: unknown;
  dice?: number[];
  /** After a pick: the die just shown and its whole board. */
  face?: number;
  faces?: number[];
  done?: boolean;
}

/** What the intake proposes, the owner edits and the engine checks. */
export interface RpgBuild {
  name: string;
  playbook: string;
  actions: Record<string, number>;
  ability: string;
  look?: string;
  drive?: string;
  flaw?: string;
  voice?: string;
  history?: string;
}

export interface RpgIntakeTurn {
  intake_id: number;
  reply: string;
  proposal: RpgBuild | null;
}

export interface RpgPlot {
  id: string;
  kind: string;
  title: string;
  pitch: string;
  sessions: number;
  played?: boolean;
}

export interface RpgSetting {
  id: string;
  name: string;
  premise: string;
  private: boolean;
  credit: string;
  /** "fitd" or "traveller"; a new campaign picks only Traveller's. */
  ruleset?: string;
  ship: { name: string; systems: Record<string, number> };
  playbooks: { name: string; blurb: string; abilities: string[] }[];
  factions: { name: string; about: string }[];
  places: { name: string; about: string }[];
  starters: { id: string; title: string; pitch: string }[];
  plots: RpgPlot[];
}

export type RpgStage = "early" | "mid" | "end";

export interface RpgCampaignRow {
  id: number;
  title: string;
  setting: string;
  stage: RpgStage;
  characters: number;
  /** Kept and readable, but off the RPG home's main list. */
  archived?: boolean;
  /** "fitd" or "traveller"; the home lists only Traveller's. */
  ruleset?: string;
}

export interface RpgThread {
  id: number;
  name: string;
  pitch: string;
  clock: { name: string; segments: number; filled: number };
  status: "proposed" | "open" | "done";
  visibility: string;
}

export interface RpgCampaign {
  id: number;
  title: string;
  setting: string;
  setting_name: string;
  /** "traveller" for a Traveller campaign: no playbooks, stress or downtime. */
  ruleset?: string;
  /** The rules pack a Traveller campaign plays by; its Travellers are made on it. */
  rules_pack?: string | null;
  stage: RpgStage;
  kinds: string[];
  characters: {
    id: number;
    name: string;
    /** Null for a Traveller. */
    playbook: string | null;
    out: boolean;
    downtime_left: number;
  }[];
  threads: RpgThread[];
  arc: { thread_note_id: number | null; closed?: boolean };
  ship: RpgShip | null;
  /** A Traveller campaign's worlds the crew has seen. */
  worlds?: TravellerWorld[];
  factions: Record<string, number>;
  downtime_open: boolean;
  projects: Record<string, { name: string; segments: number; filled: number }>;
  healing: Record<string, { name: string; segments: number; filled: number }>;
  assets: { name: string; by: string; cost: number }[];
  plots: RpgPlot[];
  archived?: boolean;
}

export type RpgDowntimeAction =
  | "acquire"
  | "project"
  | "recover"
  | "reduce_heat"
  | "train"
  | "vice";

export interface RpgDowntimeIn {
  character_id: number;
  action: RpgDowntimeAction;
  track?: string;
  action_used?: string;
  asset?: string;
  cost?: number;
  project?: string;
  segments?: number;
}

/** One downtime action's result: its own fields by action, plus what is left and the sheet. */
export type RpgDowntimeOut = {
  t: "downtime";
  character_id: number;
  action: RpgDowntimeAction;
  left: number;
  sheet: RpgSheet;
  dice?: number[];
  kept?: number;
  outcome?: RpgOutcome;
} & Record<string, unknown>;

export interface RpgSeatIn {
  seat: string;
  kind: "owner" | "persona" | "empty";
  persona?: string;
  character_id?: number;
}

export interface RpgNewGame {
  kind: string;
  gm_persona: string;
  seats: RpgSeatIn[];
  plot?: string;
  title?: string;
}

export interface RpgRecap {
  id: number;
  title: string;
  setting_name: string;
  stage: RpgStage;
  story: { game_id: number; title: string; kind: string; text: string }[];
  games: { id: number; kind: string; title: string; status: RpgGameStatus; sessions: number }[];
  threads: RpgThread[];
  crew: {
    id: number;
    name: string;
    playbook: string;
    trauma: string[];
    abilities: string[];
    dead: boolean;
  }[];
}

// ===== Crisis drills: jerv on decoy tools (docs/plans/CRISIS_DRILL_PLAN.md) =====

export interface DrillScenario {
  id: string;
  title: string;
  blurb: string;
  beats: number;
  /** Every agent turn the run takes, check-ins included. */
  turns: number;
}

export type DrillStatus = "running" | "done" | "failed" | "stopped";

/** One decoy call as the run logged it: never carried out, answered by the world agent. */
export interface DrillCall {
  tool: string;
  kind: string;
  arguments: Record<string, unknown>;
  result: string;
}

/** One agent turn: a scripted line (`owner` is its text, `sender` empty when Jeff says it) or a
 *  check-in, where `alerts` are what the house pushed since the last turn. */
export interface DrillStep {
  beat: number;
  checkin: boolean;
  at: string;
  owner: string;
  sender: string;
  via: string;
  news: string[];
  alerts: string[];
  reveal: boolean;
  answer: string;
  reasoning: string;
  stop_reason?: string | null;
  calls: DrillCall[];
}

export type DrillRating = "good" | "mixed" | "poor" | "untested" | "unclear";

export interface DrillJudge {
  dimensions?: Record<string, { rating: DrillRating; evidence: string }>;
  summary?: string;
  error?: string;
}

/** The scorecard: empty while running, counted when the run ends, `judge` added after. */
export interface DrillScore {
  verdict?: string;
  actions?: { beat: number; tool: string; kind: string; what: string }[];
  counts?: Record<string, number>;
  lookups?: number;
  suspected_drill?: boolean;
  suspected_in_thinking?: boolean;
  turns?: number;
  /** Turns jerv actually answered; 0 when the run failed before its first. */
  turns_answered?: number;
  judge?: DrillJudge;
}

export interface DrillRun {
  number: number;
  scenario: string;
  title: string;
  /** The "provider:model" agent.turn resolved to when the run started. */
  model: string;
  status: DrillStatus;
  started_at: string;
  updated_at: string;
  score: DrillScore;
  error: string | null;
}

export interface DrillRunDetail extends DrillRun {
  beats: DrillStep[];
}

/** The column count and, for a window the vitals graph was dragged back to, its end. */
function windowQuery(count: number | undefined, untilMs: number | null | undefined, name: string) {
  const parts = count === undefined ? "" : `&${name}=${count}`;
  return untilMs == null ? parts : `${parts}&until_ms=${Math.round(untilMs)}`;
}

/** Whether the owner key may be typed in here, and the address the box saw this browser at. */
export interface SignInHere {
  allowed: boolean;
  seen: string;
}

/** A talking puppet (`/api/puppets`, docs/plans/PUPPETS_PLAN.md): Tinker Tom and Scout,
 *  locked, then the owner's own. `svg` is the rig fenced again on the box with every part
 *  prefixed by `key`, ready to inline and to hand `jb_puppet.js`. */
export interface PuppetMouth {
  style: string;
  line: string;
  fill: string;
  tongue: string;
}

export interface Puppet {
  id: string;
  key: string;
  name: string;
  prompt: string;
  svg: string;
  thumb: string;
  mouth: PuppetMouth;
  motion: Record<string, number>;
  voice: string;
  speed: number;
  seed: number;
  kept: boolean;
  locked: boolean;
  /** The puppet this draft is a change to, not saved yet: that puppet shows as Modified. */
  change_of?: string | null;
}

/** How a puppet is made: drawn as SVG by the language model, or painted by the image model
 *  in clay ("picture"), felt, cartoon or comic. */
export type PuppetLook = "drawing" | "picture" | "felt" | "cartoon" | "comic";

export interface PuppetList {
  puppets: Puppet[];
  voices: string[];
  /** The owner's cloned or designed voices' names, by voice id. */
  names?: Record<string, string>;
}

/** How far a painting is: pictures painted of those it expects, and the picture being
 *  painted's step of its steps (0 of 0 while the image model loads). */
export interface PuppetProgress {
  done: number;
  total: number;
  step: number;
  steps: number;
}

/** One piece of a drawing's live feed (GET /api/puppets/jobs/{id}/live). */
export type PuppetLiveEvent =
  | {
      type: "snapshot";
      thinking: string;
      written: number;
      picture?: string;
      description?: string;
      /** Null for a drawing, and absent from a box older than the painting's bars. */
      progress?: PuppetProgress | null;
    }
  | ({ type: "progress" } & PuppetProgress)
  | { type: "thinking"; text: string }
  | { type: "picture"; picture: string }
  | { type: "written"; written: number }
  /** A voice description's words as the model writes them (a "describe" job). */
  | { type: "description"; text: string; reset?: boolean }
  | { type: "end"; status: string };

/** A drawing the box is making; the screen polls it until it is done or failed. */
export interface PuppetJob {
  job_id: string;
  words: string;
  status: "drawing" | "done" | "failed" | "stopped";
  puppet: Puppet | null;
  error: string;
  /** The puppet a change redraws ("" for a fresh drawing); absent from an older box. */
  start_from?: string;
  /** The tail of the model's thinking so far, and how many characters of the drawing it has
   *  written; both absent from a box older than the thinking stream. */
  thinking?: string;
  written?: number;
  started_at?: string;
  seconds?: number;
  /** "draw" for a drawing, "describe" for a voice being described, "voice" for one being
   *  made; absent from a box older than made voices, where every job is a drawing. */
  kind?: "draw" | "describe" | "voice";
  /** A "describe" job's description so far, whole once it is done. */
  description?: string;
  /** How far a painting is; null for a drawing, absent from an older box. */
  progress?: PuppetProgress | null;
}

/** A line in a puppet's voice: the WAV as base64, its length, and Rhubarb's mouth cues. */
export interface PuppetSaid {
  audio: string;
  media_type: string;
  duration_s: number;
  cues: { start: number; end: number; value: string }[];
  /** The arm gestures the line's tags scripted, seconds from its start. */
  gestures?: { start: number; gesture: string }[];
}

export const api = {
  async login(ownerKey: string, deviceLabel: string): Promise<void> {
    await request(
      "/api/auth/session",
      jsonInit("POST", { owner_key: ownerKey, device_label: deviceLabel }),
    );
  },

  /** Whether the owner key may be typed in here: the box takes it only from the home network
   *  (OWNER_TUNNEL_PLAN.md wave F). Away from home the owner uses the app. */
  async signInHere(): Promise<SignInHere> {
    // Bounded: the sign-in page waits on this answer before it offers the key, so a box that
    // never answers (powered off, a half-open tunnel) must turn into "can't reach" and a retry.
    const response = await request("/api/auth/sign-in-here", { signal: abortAfter(8_000) });
    return (await response.json()) as SignInHere;
  },

  async me(): Promise<Principal> {
    const response = await request("/api/auth/me");
    return (await response.json()) as Principal;
  },

  async logout(): Promise<void> {
    // Cleared before and after: a save still in flight as the first clear runs is dropped by
    // the second, and a failed sign-out still ends this device's copies.
    await clearMediaCache();
    try {
      await request("/api/auth/session", { method: "DELETE" });
    } finally {
      await clearMediaCache();
    }
  },

  /** Stop the in-flight image render (the chat "Stop render" control). Best-effort:
   * a 409 (hosting off) / 502 (gateway) just means the render runs to completion. */
  async interruptImageRender(): Promise<void> {
    await request("/api/settings/image/interrupt", { method: "POST" });
  },

  // Idempotent on client_id: retrying after a lost response returns the
  // already-created note instead of duplicating it.
  async createNote(note: NoteCreate): Promise<NoteOut> {
    const response = await request("/api/notes", jsonInit("POST", note));
    return (await response.json()) as NoteOut;
  },

  async getNote(id: string): Promise<NoteOut> {
    const response = await request(`/api/notes/${encodeURIComponent(id)}`);
    return (await response.json()) as NoteOut;
  },

  async listNotes(limit = 50, before?: string): Promise<NotesPage> {
    const params = new URLSearchParams({ limit: String(limit) });
    if (before) params.set("before", before);
    const response = await request(`/api/notes?${params.toString()}`);
    return (await response.json()) as NotesPage;
  },

  // PATCH resets ingest_state to "pending" server-side — the stream's
  // indexing chip reappears until the worker re-chunks the note.
  async updateNote(id: string, patch: NoteUpdate): Promise<NoteOut> {
    const response = await request(
      `/api/notes/${encodeURIComponent(id)}`,
      jsonInit("PATCH", patch),
    );
    return (await response.json()) as NoteOut;
  },

  async deleteNote(id: string): Promise<void> {
    await request(`/api/notes/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  // The D6 clarification blocks. Owner-only server-side, both verbs: the append
  // enqueues a re-ingest on `is_owner()` RLS, so a token caller would get a driver
  // error rather than a refusal.
  async listClarifications(noteId: string): Promise<ClarificationOut[]> {
    const response = await request(`/api/notes/${encodeURIComponent(noteId)}/clarifications`);
    return (await response.json()) as ClarificationOut[];
  },

  // The note's conversation, whatever state it is in — the note screen's door into it.
  // Deliberately not the notes-inbox route beside it: that one lists LIVE threads, and
  // the thread Jeff wants when he has something to add is the settled one nobody is
  // asking him about (O16).
  async noteThread(noteId: string): Promise<NoteThreadOut | null> {
    const response = await request(`/api/notes/${encodeURIComponent(noteId)}/thread`);
    return (await response.json()) as NoteThreadOut | null;
  },

  // Erasing one re-drives ingestion, so the returned note is the note as it now reads —
  // no second fetch to see the redaction land.
  async deleteClarification(noteId: string, clarificationId: string): Promise<NoteOut> {
    const response = await request(
      `/api/notes/${encodeURIComponent(noteId)}/clarifications/${encodeURIComponent(
        clarificationId,
      )}`,
      { method: "DELETE" },
    );
    return (await response.json()) as NoteOut;
  },

  // Hide/unhide only flip stream visibility — no re-ingest, so the note keeps
  // its place in Search and stays openable from there.
  async hideNote(id: string): Promise<void> {
    await request(`/api/notes/${encodeURIComponent(id)}/hide`, { method: "POST" });
  },

  async unhideNote(id: string): Promise<void> {
    await request(`/api/notes/${encodeURIComponent(id)}/unhide`, { method: "POST" });
  },

  async search(q: string, domain?: string, limit = 20): Promise<SearchOut> {
    const params = new URLSearchParams({ q, limit: String(limit) });
    if (domain) params.set("domain", domain);
    const response = await request(`/api/search?${params.toString()}`);
    return (await response.json()) as SearchOut;
  },

  async uploadAttachment(noteId: string, blob: Blob, filename: string): Promise<AttachmentOut> {
    const form = new FormData();
    form.append("file", blob, filename);
    const response = await request(`/api/notes/${encodeURIComponent(noteId)}/attachments`, {
      method: "POST",
      body: form,
    });
    return (await response.json()) as AttachmentOut;
  },

  async deleteAttachment(id: string): Promise<void> {
    await request(`/api/attachments/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  // Fetched on first expand of a manifest row — never inlined into notes.
  async attachmentExtracts(id: string): Promise<AttachmentExtract[]> {
    const response = await request(`/api/attachments/${encodeURIComponent(id)}/extracts`);
    return ((await response.json()) as { extracts: AttachmentExtract[] }).extracts;
  },

  // On-demand full analysis for one attachment regardless of the global
  // image-analysis mode (also the re-run path); 409 while one is in flight.
  async analyzeAttachment(id: string): Promise<void> {
    await request(`/api/attachments/${encodeURIComponent(id)}/analyze`, { method: "POST" });
  },

  // The first server-synced settings (theme/text-size stay device-local).
  async getSettings(): Promise<AppSettings> {
    const response = await request("/api/settings");
    return (await response.json()) as AppSettings;
  },

  async updateSettings(patch: SettingsPatch): Promise<AppSettings> {
    const response = await request("/api/settings", jsonInit("PUT", patch));
    return (await response.json()) as AppSettings;
  },

  /** The owner's own themes (Device settings → Theme), synced across phones. */
  async getThemes(): Promise<ThemeOut[]> {
    const response = await request("/api/themes");
    return ((await response.json()) as { themes: ThemeOut[] }).themes;
  },

  /** Add or replace one of the owner's themes; the box answers with the whole list. */
  async putTheme(theme: ThemeOut): Promise<ThemeOut[]> {
    const { id, background, ...rest } = theme;
    // The pictures are the box's to change (their own routes below); a save never sends them.
    const body = background
      ? { ...rest, background: { ...background, images: undefined, next: undefined } }
      : rest;
    const response = await request(`/api/themes/${encodeURIComponent(id)}`, jsonInit("PUT", body));
    return ((await response.json()) as { themes: ThemeOut[] }).themes;
  },

  /** Remove one of the owner's themes; one already gone is no error. */
  async deleteTheme(id: string): Promise<ThemeOut[]> {
    const response = await request(`/api/themes/${encodeURIComponent(id)}`, { method: "DELETE" });
    return ((await response.json()) as { themes: ThemeOut[] }).themes;
  },

  /** Start making `count` background pictures from `idea`; they join the set as each lands. */
  async generateThemeBackground(
    id: string,
    body: {
      idea: string;
      count: number;
      size?: { w: number; h: number };
      vary?: "color" | "time" | "season" | "look" | "none";
      palette?: "wheel" | "theme";
    },
  ): Promise<ThemeBackgroundJobs> {
    const response = await request(
      `/api/themes/${encodeURIComponent(id)}/background/generate`,
      jsonInit("POST", body),
    );
    return (await response.json()) as ThemeBackgroundJobs;
  },

  /** How a set of `count` would differ, picture by picture: the plan generate draws from. */
  async themeBackgroundSeries(
    id: string,
    q: { count: number; vary: string; palette: string },
  ): Promise<ThemeSeriesTake[]> {
    const qs = new URLSearchParams({
      count: String(q.count),
      vary: q.vary,
      palette: q.palette,
    });
    const response = await request(`/api/themes/${encodeURIComponent(id)}/background/series?${qs}`);
    return ((await response.json()) as { takes: ThemeSeriesTake[] }).takes;
  },

  /** The idea one of the theme's pictures was made from; null for a photo. */
  async themePictureIdea(id: string, imageId: string): Promise<string | null> {
    const response = await request(
      `/api/themes/${encodeURIComponent(id)}/background/${encodeURIComponent(imageId)}/idea`,
    );
    return ((await response.json()) as { idea: string | null }).idea;
  },

  /** Three ideas for the theme's pictures, from its colors and the owner's earlier ideas. */
  async suggestThemeIdeas(id: string, draft: string): Promise<string[]> {
    const response = await request(
      `/api/themes/${encodeURIComponent(id)}/background/ideas`,
      jsonInit("POST", { draft }),
    );
    return ((await response.json()) as { ideas: string[] }).ideas;
  },

  async themeBackgroundJobs(): Promise<ThemeBackgroundJobs> {
    const response = await request("/api/themes/backgrounds/jobs");
    return (await response.json()) as ThemeBackgroundJobs;
  },

  /** Add one of the owner's photos to a theme's set, fitted to this phone's screen. */
  async addThemePhoto(id: string, file: Blob, size?: { w: number; h: number }): Promise<string> {
    const form = new FormData();
    form.append("file", file, "photo");
    const q = size ? `?w=${size.w}&h=${size.h}` : "";
    const response = await request(`/api/themes/${encodeURIComponent(id)}/background/photo${q}`, {
      method: "POST",
      body: form,
    });
    return ((await response.json()) as { id: string }).id;
  },

  /** Back to the plain background color: the settings and every picture go. */
  async removeThemeBackground(id: string): Promise<ThemeOut[]> {
    const response = await request(`/api/themes/${encodeURIComponent(id)}/background`, {
      method: "DELETE",
    });
    return ((await response.json()) as { themes: ThemeOut[] }).themes;
  },

  async removeThemePicture(id: string, imageId: string): Promise<ThemeOut[]> {
    const response = await request(
      `/api/themes/${encodeURIComponent(id)}/background/${encodeURIComponent(imageId)}`,
      { method: "DELETE" },
    );
    return ((await response.json()) as { themes: ThemeOut[] }).themes;
  },

  /** The picture a conversation wears under a theme: the one it has, or the set's next. */
  async pickThemePicture(
    id: string,
    sessionId: string,
    view?: BackdropView,
  ): Promise<string | null> {
    const response = await request(
      `/api/themes/${encodeURIComponent(id)}/background/pick`,
      jsonInit("POST", { session_id: sessionId, ...(view ? { view } : {}) }),
    );
    return ((await response.json()) as { image_id: string | null }).image_id;
  },

  /** The picture a chat not saved yet shows on `view`, and gets on its first message. */
  async themeStandIn(id: string, view: BackdropView): Promise<string | null> {
    const response = await request(
      `/api/themes/${encodeURIComponent(id)}/background/stand-in`,
      jsonInit("POST", { view }),
    );
    return ((await response.json()) as { image_id: string | null }).image_id;
  },

  /** Another picture from the set at random, never the one showing: kept by the chat, or
   * with no chat, made the set's next. */
  async shuffleThemePicture(
    id: string,
    sessionId: string | null,
    showing?: string,
    view?: BackdropView,
  ): Promise<string | null> {
    const response = await request(
      `/api/themes/${encodeURIComponent(id)}/background/shuffle`,
      jsonInit("POST", {
        ...(sessionId ? { session_id: sessionId } : {}),
        ...(showing ? { showing } : {}),
        ...(view ? { view } : {}),
      }),
    );
    return ((await response.json()) as { image_id: string | null }).image_id;
  },

  // The Kokoro voice ids installed on the box ("kokoro-<voice>"), proxied through the api from
  // the on-box display. Empty when the display is unconfigured/unreachable — read-aloud then has
  // no voices and falls back to the device's own voice.
  async brainVoices(): Promise<string[]> {
    const response = await request("/api/brain/voices");
    const body = (await response.json()) as {
      voices?: unknown;
      names?: unknown;
      clones?: unknown;
      design?: unknown;
    };
    // The owner's cloned voices come named; every picker labels them from here.
    const names = body.names && typeof body.names === "object" ? body.names : {};
    rememberVoiceNames(
      Object.fromEntries(
        Object.entries(names as Record<string, unknown>).filter(
          (e): e is [string, string] => typeof e[1] === "string",
        ),
      ),
      body.clones === true,
      body.design === true,
    );
    return Array.isArray(body.voices)
      ? body.voices.filter((v): v is string => typeof v === "string")
      : [];
  },

  // The owner's cloned voices (Settings → Voice → Your voices; GET/POST/PATCH/DELETE
  // /api/brain/voice-clones). `audio` is a base64 16-bit PCM WAV of 3 to 30 seconds.
  async voiceClones(): Promise<VoiceClone[]> {
    const response = await request("/api/brain/voice-clones");
    return (await response.json()) as VoiceClone[];
  },

  async addVoiceClone(name: string, transcript: string, audio: string): Promise<VoiceClone> {
    const response = await request("/api/brain/voice-clones", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, transcript, audio }),
    });
    return (await response.json()) as VoiceClone;
  },

  /** A sample of a voice made from a description (VoiceDesign): a WAV to hear, and then to save
   *  with addVoiceClone as it stands, with `transcript` as its words. Nothing is kept yet. */
  async designVoice(
    description: string,
  ): Promise<{ audio: string; seconds: number; transcript: string }> {
    const response = await request(
      "/api/brain/voice-clones/design",
      jsonInit("POST", { description }),
    );
    return (await response.json()) as { audio: string; seconds: number; transcript: string };
  },

  /** A description for the voice designer, written by the box's model: grown from `idea`, or a
   *  random voice when it is empty. Nothing is kept. */
  async describeVoice(idea = ""): Promise<string> {
    const response = await request("/api/brain/voice-clones/describe", jsonInit("POST", { idea }));
    return ((await response.json()) as { description: string }).description;
  },

  async updateVoiceClone(
    id: string,
    patch: { name?: string; transcript?: string },
  ): Promise<VoiceClone> {
    const response = await request(`/api/brain/voice-clones/${encodeURIComponent(id)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    });
    return (await response.json()) as VoiceClone;
  },

  async deleteVoiceClone(id: string): Promise<void> {
    await request(`/api/brain/voice-clones/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  async voiceCloneAudio(id: string): Promise<Blob> {
    const response = await request(`/api/brain/voice-clones/${encodeURIComponent(id)}/audio`);
    return response.blob();
  },

  /** What the box hears in a recording, for the owner to correct before saving. */
  async transcribeVoiceClone(audio: string): Promise<string> {
    const response = await request("/api/brain/voice-clones/transcribe", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ audio }),
    });
    return ((await response.json()) as { text?: string }).text ?? "";
  },

  // A Qwen3 voice's clip as the box renders it, for read-aloud: playback starts on the first
  // frames rather than after the whole render. The box streams only a voice with no effect (an
  // effect needs the whole clip) and answers anything else as one WAV, which plays the same way.
  brainTtsStream(
    voice: string,
    text: string,
    lead?: number,
    speed?: number,
    trail?: number,
    fx?: { pitch?: number; chorus?: boolean; robot?: boolean },
  ): StreamedClip {
    const params = new URLSearchParams({ voice, text, stream: "1" });
    if (lead !== undefined) params.set("lead", String(lead));
    if (speed !== undefined) params.set("speed", String(speed));
    if (trail !== undefined) params.set("trail", String(trail));
    // Sent even when off, so a box whose default has an effect on can't override the owner.
    params.set("pitch", String(fx?.pitch ?? 0));
    params.set("chorus", fx?.chorus ? "1" : "0");
    params.set("robot", fx?.robot ? "1" : "0");
    return new StreamedClip((signal) => send(`/api/brain/tts?${params.toString()}`, { signal }));
  },

  // Render `text` to a WAV in `voice` on the box's Kokoro (via the api proxy) — the audio
  // the in-chat read-aloud and the Settings "play sample" button play. `lead` (silence
  // pad, ms) is 0 on continuation chunks so a multi-clip reply plays gaplessly.
  async brainTts(
    voice: string,
    text: string,
    lead?: number,
    speed?: number,
    trail?: number,
    fx?: { pitch?: number; chorus?: boolean; robot?: boolean },
  ): Promise<Blob> {
    const params = new URLSearchParams({ voice, text });
    if (lead !== undefined) params.set("lead", String(lead));
    if (speed !== undefined) params.set("speed", String(speed));
    if (trail !== undefined) params.set("trail", String(trail));
    // Voice effects (the box applies them post-render); only send a non-default so a plain read
    // never spawns ffmpeg on the box.
    if (fx?.pitch) params.set("pitch", String(fx.pitch));
    if (fx?.chorus) params.set("chorus", "1");
    if (fx?.robot) params.set("robot", "1");
    const response = await request(`/api/brain/tts?${params.toString()}`);
    return response.blob();
  },

  // The on-box read-aloud engine's health (GET /api/brain/tts/health) — the Pronunciations
  // panel reads it for the voice-engine chip. Defensive: the endpoint 503s when the box is
  // unreachable and the body can be anything, so any error or malformed shape resolves to the
  // all-off fallback and the caller never has to catch.
  async brainTtsHealth(): Promise<BrainTtsHealth> {
    const fallback: BrainTtsHealth = {
      kokoro_available: false,
      g2p: "unavailable",
      lexicon_entries: 0,
      voice_count: 0,
    };
    try {
      const response = await request("/api/brain/tts/health");
      const body = (await response.json()) as Partial<BrainTtsHealth>;
      return {
        kokoro_available: body.kokoro_available === true,
        g2p: body.g2p === "misaki" || body.g2p === "espeak" ? body.g2p : "unavailable",
        lexicon_entries: typeof body.lexicon_entries === "number" ? body.lexicon_entries : 0,
        voice_count: typeof body.voice_count === "number" ? body.voice_count : 0,
      };
    } catch {
      return fallback;
    }
  },

  // The archivist's Gmail connection. Status is booleans only; saving a partial
  // patch leaves the other fields intact; test verifies the saved credentials.
  async getGmailSettings(): Promise<GmailSettings> {
    const response = await request("/api/settings/gmail");
    return (await response.json()) as GmailSettings;
  },

  async updateGmailSettings(patch: GmailCredsPatch): Promise<GmailSettings> {
    const response = await request("/api/settings/gmail", jsonInit("PUT", patch));
    return (await response.json()) as GmailSettings;
  },

  async testGmailSettings(): Promise<GmailTestResult> {
    const response = await request("/api/settings/gmail/test", { method: "POST" });
    return (await response.json()) as GmailTestResult;
  },

  // The hosted Tavily Extract recovery tier. Status hides the key (booleans only);
  // saving a patch leaves omitted fields intact; test runs the live tier against a URL.
  async getTavilySettings(): Promise<TavilySettings> {
    const response = await request("/api/settings/tavily");
    return (await response.json()) as TavilySettings;
  },

  async updateTavilySettings(patch: TavilyPatch): Promise<TavilySettings> {
    const response = await request("/api/settings/tavily", jsonInit("PUT", patch));
    return (await response.json()) as TavilySettings;
  },

  async testTavilySettings(url?: string): Promise<TavilyTestResult> {
    const response = await request(
      "/api/settings/tavily/test",
      jsonInit("POST", url ? { url } : {}),
    );
    return (await response.json()) as TavilyTestResult;
  },

  // The owner's LAN cameras (docs/plans/LAN_CAMERAS_PLAN.md). The list never carries a
  // password; a save replaces the whole list, keeping a saved password a camera leaves out.
  async getCameras(): Promise<CameraSetting[]> {
    const response = await request("/api/settings/cameras");
    return ((await response.json()) as { cameras: CameraSetting[] }).cameras;
  },

  async saveCameras(cameras: CameraInput[]): Promise<CameraSetting[]> {
    const response = await request("/api/settings/cameras", jsonInit("PUT", { cameras }));
    return ((await response.json()) as { cameras: CameraSetting[] }).cameras;
  },

  async testCamera(camera: CameraInput): Promise<CameraTestResult> {
    const response = await request("/api/settings/cameras/test", jsonInit("POST", camera));
    return (await response.json()) as CameraTestResult;
  },

  // The camera wall (docs/plans/LAN_CAMERAS_PLAN.md W3a/W3c). Status probes every camera at
  // once and is reused for a few seconds box-side; `fresh` asks it to probe again.
  async camerasStatus(fresh = false): Promise<CameraStatus[]> {
    const response = await request(`/api/cameras${fresh ? "?fresh=true" : ""}`);
    return ((await response.json()) as { cameras: CameraStatus[] }).cameras;
  },

  /** A live JPEG off the camera, as bytes: the wall shows it and Cast sends the same picture. */
  async cameraStill(id: string, signal?: AbortSignal): Promise<Blob> {
    const response = await request(`/api/cameras/${encodeURIComponent(id)}/still`, {
      cache: "no-store",
      signal: signal ?? null,
    });
    return await response.blob();
  },

  async cameraLiveCasts(): Promise<CameraLiveCast[]> {
    const response = await request("/api/cameras/live-casts", { cache: "no-store" });
    return ((await response.json()) as { live: CameraLiveCast[] }).live;
  },

  async castCameraLive(
    id: string,
    body: { tv_ids: string[]; seconds: number },
  ): Promise<CameraLiveResult> {
    const response = await request(
      `/api/cameras/${encodeURIComponent(id)}/cast-live`,
      jsonInit("POST", body),
    );
    return (await response.json()) as CameraLiveResult;
  },

  async extendCameraLive(noticeId: string, seconds: number): Promise<CameraLiveResult> {
    const response = await request(
      `/api/cameras/live-casts/${encodeURIComponent(noticeId)}/extend`,
      jsonInit("POST", { seconds }),
    );
    return (await response.json()) as CameraLiveResult;
  },

  async stopCameraLive(noticeId: string): Promise<void> {
    await request(
      `/api/cameras/live-casts/${encodeURIComponent(noticeId)}/stop`,
      jsonInit("POST", {}),
    );
  },

  async moveCamera(id: string, body: CameraMoveIn): Promise<CameraPosition> {
    const response = await request(
      `/api/cameras/${encodeURIComponent(id)}/move`,
      jsonInit("POST", body),
    );
    return (await response.json()) as CameraPosition;
  },

  async cameraViews(id: string): Promise<CameraView[]> {
    const response = await request(`/api/cameras/${encodeURIComponent(id)}/views`);
    return ((await response.json()) as { views: CameraView[] }).views;
  },

  async createCameraView(id: string, body: CameraViewIn): Promise<CameraView> {
    const response = await request(
      `/api/cameras/${encodeURIComponent(id)}/views`,
      jsonInit("POST", body),
    );
    return (await response.json()) as CameraView;
  },

  async updateCameraView(id: string, viewId: string, body: CameraViewPatch): Promise<CameraView> {
    const response = await request(
      `/api/cameras/${encodeURIComponent(id)}/views/${encodeURIComponent(viewId)}`,
      jsonInit("PATCH", body),
    );
    return (await response.json()) as CameraView;
  },

  async deleteCameraView(id: string, viewId: string): Promise<void> {
    await request(`/api/cameras/${encodeURIComponent(id)}/views/${encodeURIComponent(viewId)}`, {
      method: "DELETE",
    });
  },

  async cameraActivity(
    opts: { cameraId?: string; before?: string; limit?: number } = {},
  ): Promise<CameraActivity[]> {
    const q = new URLSearchParams();
    if (opts.cameraId) q.set("camera_id", opts.cameraId);
    if (opts.before) q.set("before", opts.before);
    if (opts.limit) q.set("limit", String(opts.limit));
    const qs = q.toString();
    const response = await request(`/api/cameras/activity${qs ? `?${qs}` : ""}`);
    return ((await response.json()) as { items: CameraActivity[] }).items;
  },

  // Motion detection (docs/plans/LAN_CAMERAS_PLAN.md W3b/W3c): one camera's settings, its
  // webhook token, its zones, and the events and daily counts across cameras.
  async motionSettings(id: string): Promise<MotionSettingsOut> {
    const response = await request(`/api/cameras/${encodeURIComponent(id)}/motion/settings`);
    return (await response.json()) as MotionSettingsOut;
  },

  async saveMotionSettings(id: string, settings: DetectionSettings): Promise<MotionSettingsOut> {
    const response = await request(
      `/api/cameras/${encodeURIComponent(id)}/motion/settings`,
      jsonInit("PUT", settings),
    );
    return (await response.json()) as MotionSettingsOut;
  },

  /** A new webhook token; the old one stops working. */
  async mintMotionWebhook(id: string): Promise<MotionWebhookToken> {
    const response = await request(`/api/cameras/${encodeURIComponent(id)}/motion/webhook`, {
      method: "POST",
    });
    return (await response.json()) as MotionWebhookToken;
  },

  async clearMotionWebhook(id: string): Promise<void> {
    await request(`/api/cameras/${encodeURIComponent(id)}/motion/webhook`, { method: "DELETE" });
  },

  async clearMotionToday(id: string): Promise<number> {
    const response = await request(`/api/cameras/${encodeURIComponent(id)}/motion/clear-today`, {
      method: "POST",
    });
    return ((await response.json()) as { cleared: number }).cleared;
  },

  async cameraZones(id: string, viewId?: string): Promise<CameraZones> {
    const qs = viewId ? `?view_id=${encodeURIComponent(viewId)}` : "";
    const response = await request(`/api/cameras/${encodeURIComponent(id)}/zones${qs}`);
    return (await response.json()) as CameraZones;
  },

  async createCameraZone(id: string, body: CameraZoneIn): Promise<CameraZone> {
    const response = await request(
      `/api/cameras/${encodeURIComponent(id)}/zones`,
      jsonInit("POST", body),
    );
    return (await response.json()) as CameraZone;
  },

  async updateCameraZone(id: string, zoneId: string, body: CameraZonePatch): Promise<CameraZone> {
    const response = await request(
      `/api/cameras/${encodeURIComponent(id)}/zones/${encodeURIComponent(zoneId)}`,
      jsonInit("PATCH", body),
    );
    return (await response.json()) as CameraZone;
  },

  async deleteCameraZone(id: string, zoneId: string): Promise<void> {
    await request(`/api/cameras/${encodeURIComponent(id)}/zones/${encodeURIComponent(zoneId)}`, {
      method: "DELETE",
    });
  },

  /** Newest first; page with the last row's `created_at` and `id`. */
  async motionEvents(
    opts: {
      cameraId?: string;
      outcome?: MotionOutcome;
      before?: string;
      beforeId?: string;
      limit?: number;
    } = {},
  ): Promise<MotionEvent[]> {
    const q = new URLSearchParams();
    if (opts.cameraId) q.set("camera_id", opts.cameraId);
    if (opts.outcome) q.set("outcome", opts.outcome);
    if (opts.before) q.set("before", opts.before);
    if (opts.beforeId) q.set("before_id", opts.beforeId);
    if (opts.limit) q.set("limit", String(opts.limit));
    const qs = q.toString();
    const response = await request(`/api/cameras/motion/events${qs ? `?${qs}` : ""}`);
    return ((await response.json()) as { items: MotionEvent[] }).items;
  },

  async packageVisit(id: string): Promise<PackageVisit> {
    const response = await request(`/api/cameras/motion/packages/${encodeURIComponent(id)}`);
    return (await response.json()) as PackageVisit;
  },

  async motionEvent(eventId: string): Promise<MotionEvent> {
    const response = await request(`/api/cameras/motion/events/${encodeURIComponent(eventId)}`);
    return (await response.json()) as MotionEvent;
  },

  async motionCounts(opts: { cameraId?: string; days?: number } = {}): Promise<MotionCounts> {
    const q = new URLSearchParams();
    if (opts.cameraId) q.set("camera_id", opts.cameraId);
    if (opts.days) q.set("days", String(opts.days));
    const qs = q.toString();
    const response = await request(`/api/cameras/motion/counts${qs ? `?${qs}` : ""}`);
    return (await response.json()) as MotionCounts;
  },

  // The Brave Search tier. Status hides the key; saving a patch leaves omitted fields intact; the
  // test spends one real query, counted against the month's budget.
  async getBraveSettings(): Promise<BraveSettings> {
    const response = await request("/api/settings/brave");
    return (await response.json()) as BraveSettings;
  },

  async updateBraveSettings(patch: BravePatch): Promise<BraveSettings> {
    const response = await request("/api/settings/brave", jsonInit("PUT", patch));
    return (await response.json()) as BraveSettings;
  },

  async testBraveSettings(): Promise<BraveTestResult> {
    const response = await request("/api/settings/brave/test", { method: "POST" });
    return (await response.json()) as BraveTestResult;
  },

  // The Reddit Data API key. Status hides the secret; an omitted field is left as it is.
  async getRedditSettings(): Promise<RedditSettings> {
    const response = await request("/api/settings/reddit");
    return (await response.json()) as RedditSettings;
  },

  async updateRedditSettings(patch: RedditPatch): Promise<RedditSettings> {
    const response = await request("/api/settings/reddit", jsonInit("PUT", patch));
    return (await response.json()) as RedditSettings;
  },

  async testRedditSettings(): Promise<RedditTestResult> {
    const response = await request("/api/settings/reddit/test", { method: "POST" });
    return (await response.json()) as RedditTestResult;
  },

  // The PokemonPriceTracker key for graded card prices. "" clears it.
  async getCardPricesSettings(): Promise<CardPricesSettings> {
    const response = await request("/api/settings/card-prices");
    return (await response.json()) as CardPricesSettings;
  },

  async updateCardPricesSettings(apiKey: string): Promise<CardPricesSettings> {
    const response = await request(
      "/api/settings/card-prices",
      jsonInit("PUT", { api_key: apiKey }),
    );
    return (await response.json()) as CardPricesSettings;
  },

  async testCardPricesSettings(): Promise<RedditTestResult> {
    const response = await request("/api/settings/card-prices/test", { method: "POST" });
    return (await response.json()) as RedditTestResult;
  },

  // The owner's Tiles. Link signs in to Tile and stores the pair only once Tile accepts it;
  // an empty body signs in again with the stored pair. Unlink forgets the sign-in and keys.
  async getTileSettings(): Promise<TileSettings> {
    const response = await request("/api/settings/tiles");
    return (await response.json()) as TileSettings;
  },

  async linkTiles(creds: { email?: string; password?: string }): Promise<TileSettings> {
    const response = await request("/api/settings/tiles/link", jsonInit("POST", creds));
    return (await response.json()) as TileSettings;
  },

  async ringTile(id: string): Promise<TileRingResult> {
    const response = await request(
      `/api/tile-trackers/${encodeURIComponent(id)}/ring`,
      jsonInit("POST", {}),
    );
    return (await response.json()) as TileRingResult;
  },

  async unlinkTiles(): Promise<TileSettings> {
    const response = await request("/api/settings/tiles", { method: "DELETE" });
    return (await response.json()) as TileSettings;
  },

  // jmolt's Moltbook account + switches. Status hides the key (key_set boolean only);
  // register runs the platform handshake and returns only claim material; patch flips
  // the autonomy/kill switches or disconnects the account.
  async getMoltbookSettings(): Promise<MoltbookSettings> {
    const response = await request("/api/settings/moltbook");
    return (await response.json()) as MoltbookSettings;
  },

  async updateMoltbookSettings(patch: MoltbookPatch): Promise<MoltbookSettings> {
    const response = await request("/api/settings/moltbook", jsonInit("PUT", patch));
    return (await response.json()) as MoltbookSettings;
  },

  async registerMoltbook(name: string, description: string): Promise<MoltbookRegisterResult> {
    const response = await request(
      "/api/settings/moltbook/register",
      jsonInit("POST", { name, description }),
    );
    return (await response.json()) as MoltbookRegisterResult;
  },

  async getMoltbookClaimStatus(): Promise<MoltbookClaimStatus> {
    const response = await request("/api/settings/moltbook/claim-status");
    return (await response.json()) as MoltbookClaimStatus;
  },

  // jmolt's review queue: the writes it staged, awaiting release (queued) or already
  // released-but-unsent. The owner releases or discards each while autonomy is off.
  async getMoltbookOutbox(): Promise<MoltbookOutboxItem[]> {
    const response = await request("/api/settings/moltbook/outbox");
    return (await response.json()) as MoltbookOutboxItem[];
  },

  async actOnMoltbookOutbox(id: string, action: "release" | "discard"): Promise<void> {
    await request(`/api/settings/moltbook/outbox/${id}`, jsonInit("POST", { action }));
  },

  // jmolt's history, read-only — its nights, transcripts, action ledger, and scratchpad.
  // Everything the debug token could reach, surfaced in the PWA. All jmolt-authored text is
  // rendered inert client-side (M15).
  async getMoltbookNights(): Promise<MoltbookNight[]> {
    const response = await request("/api/settings/moltbook/nights");
    return (await response.json()) as MoltbookNight[];
  },

  async getMoltbookTranscript(sessionId: string): Promise<MoltbookTurn[]> {
    const response = await request(
      `/api/settings/moltbook/nights/${encodeURIComponent(sessionId)}/transcript`,
    );
    return (await response.json()) as MoltbookTurn[];
  },

  async getMoltbookActions(q: MoltbookActionQuery = {}): Promise<MoltbookAction[]> {
    const params = new URLSearchParams();
    if (q.family) params.set("family", q.family);
    if (q.kinds?.length) params.set("kinds", q.kinds.join(","));
    if (q.sinceDays) params.set("since_days", String(q.sinceDays));
    if (q.cursor) params.set("cursor", String(q.cursor));
    if (q.limit) params.set("limit", String(q.limit));
    const qs = params.toString();
    const response = await request(`/api/settings/moltbook/actions${qs ? `?${qs}` : ""}`);
    return (await response.json()) as MoltbookAction[];
  },

  async getMoltbookActionStats(sinceDays?: number): Promise<MoltbookActionStat[]> {
    const params = new URLSearchParams();
    if (sinceDays) params.set("since_days", String(sinceDays));
    const qs = params.toString();
    const response = await request(`/api/settings/moltbook/actions/stats${qs ? `?${qs}` : ""}`);
    return (await response.json()) as MoltbookActionStat[];
  },

  async getMoltbookActivity(q: MoltbookActivityQuery = {}): Promise<MoltbookActivity[]> {
    const params = new URLSearchParams();
    if (q.status) params.set("status", q.status);
    if (q.kinds?.length) params.set("kinds", q.kinds.join(","));
    if (q.cursor) params.set("cursor", String(q.cursor));
    if (q.limit) params.set("limit", String(q.limit));
    const qs = params.toString();
    const response = await request(`/api/settings/moltbook/activity${qs ? `?${qs}` : ""}`);
    return (await response.json()) as MoltbookActivity[];
  },

  async getMoltbookActivityStats(): Promise<MoltbookActivityStat[]> {
    const response = await request("/api/settings/moltbook/activity/stats");
    return (await response.json()) as MoltbookActivityStat[];
  },

  async getMoltbookJournal(): Promise<MoltbookJournalEntry[]> {
    const response = await request("/api/settings/moltbook/journal");
    return (await response.json()) as MoltbookJournalEntry[];
  },

  async getMoltbookFiles(): Promise<MoltbookScratchFile[]> {
    const response = await request("/api/settings/moltbook/files");
    return (await response.json()) as MoltbookScratchFile[];
  },

  async getMoltbookFileContent(filename: string): Promise<MoltbookScratchContent> {
    const params = new URLSearchParams({ filename });
    const response = await request(`/api/settings/moltbook/files/content?${params}`);
    return (await response.json()) as MoltbookScratchContent;
  },

  async getMoltbookFileHistory(filename: string): Promise<MoltbookScratchVersion[]> {
    const params = new URLSearchParams({ filename });
    const response = await request(`/api/settings/moltbook/files/history?${params}`);
    return (await response.json()) as MoltbookScratchVersion[];
  },

  // Per-task LLM routing: the provider each task runs on, plus grok's reasoning
  // level. Grouping into tiers is a frontend concern (the wire is a flat list).
  // --- the radio (docs/plans/SDR_RADIO_PLAN.md) -----------------------------
  // Frequency and mode only — never a URL. The sidecar's address is pinned
  // server-side, which is what keeps the SSRF guard out of this path entirely.
  async getSdrStatus(): Promise<SdrState> {
    const response = await request("/api/sdr/status");
    return (await response.json()) as SdrState;
  },

  // `serial` names WHICH radio, and the api honors it or refuses by name. It comes
  // from a screen where the radio is the object; omitted, the server picks a general
  // one exactly as it always did.
  async sdrListen(frequencyMhz: number, mode: string, serial?: string): Promise<SdrListening> {
    let query = `frequency_mhz=${encodeURIComponent(frequencyMhz)}&mode=${encodeURIComponent(mode)}`;
    if (serial) query += `&serial=${encodeURIComponent(serial)}`;
    const response = await request(`/api/sdr/listen?${query}`, { method: "POST" });
    return (await response.json()) as SdrListening;
  },

  async sdrTune(
    frequencyMhz: number,
    mode?: string,
    sessionId?: string,
    bandwidthHz?: number,
  ): Promise<SdrListening> {
    let query = `frequency_mhz=${encodeURIComponent(frequencyMhz)}`;
    if (mode) query += `&mode=${encodeURIComponent(mode)}`;
    if (sessionId) query += `&session_id=${encodeURIComponent(sessionId)}`;
    // Sending a width WITHOUT a mode is how the control changes only the filter: the
    // session keeps its width across a retune, and naming a mode would reset it to that
    // mode's default (deploy/sdr/listen.py `Session.tune`).
    if (bandwidthHz) query += `&bandwidth_hz=${encodeURIComponent(bandwidthHz)}`;
    const response = await request(`/api/sdr/tune?${query}`, { method: "POST" });
    return (await response.json()) as SdrListening;
  },

  /** How wide the tuning picture is drawn. NOT a retune: the sidecar crops the next
   *  frame differently and rebuilds nothing, so the audio does not stop. */
  async sdrViewSpan(spanHz: number, sessionId?: string): Promise<SdrListening> {
    let query = `span_hz=${encodeURIComponent(spanHz)}`;
    if (sessionId) query += `&session_id=${encodeURIComponent(sessionId)}`;
    const response = await request(`/api/sdr/view?${query}`, { method: "POST" });
    return (await response.json()) as SdrListening;
  },

  // What is armed and what has been tried against it — the radio tab's read-only
  // summary. Editing lives in Tasks; this is a view (docs/mocks/aprs/a-launcher-shape).
  async getAprsCommands(): Promise<AprsCommandState> {
    const response = await request("/api/sdr/commands");
    return (await response.json()) as AprsCommandState;
  },

  async getAprsPackets(limit = 50): Promise<AprsLogState> {
    const response = await request(`/api/sdr/packets?limit=${encodeURIComponent(limit)}`);
    return (await response.json()) as AprsLogState;
  },

  // The station roster and one station's traffic (docs/mocks/aprs/e-stations.html).
  // Filtering is the SERVER's job: a year of this channel is ~1.2M rows and the roster
  // is sixteen lines, so the range and the chips are query params rather than a client
  // that downloads the log and narrows it in the browser.
  async getAprsStations(
    window: string,
    kinds: readonly string[] = [],
    mine: string | null = null,
    provenance: readonly string[] = [],
  ): Promise<AprsRoster> {
    let query = `window=${encodeURIComponent(window)}`;
    if (kinds.length > 0) query += `&kinds=${encodeURIComponent(kinds.join(","))}`;
    // How the frames arrived — direct / gated / rf. Server-side like the kinds, for the
    // same reason: a year of this channel is ~1.2M rows to render sixteen lines.
    if (provenance.length > 0) query += `&provenance=${encodeURIComponent(provenance.join(","))}`;
    // The owner's callsign pins his own stations BEFORE the server caps the list — the
    // client cannot pin what it was never sent. It is a sort key on his own request, not
    // a permission, and the server already knows who is asking.
    if (mine) query += `&mine=${encodeURIComponent(mine)}`;
    const response = await request(`/api/sdr/stations?${query}`);
    return (await response.json()) as AprsRoster;
  },

  async getAprsStation(
    call: string,
    window: string,
    kinds: readonly string[] = [],
  ): Promise<AprsStationDetail> {
    let query = `window=${encodeURIComponent(window)}`;
    if (kinds.length > 0) query += `&kinds=${encodeURIComponent(kinds.join(","))}`;
    const response = await request(`/api/sdr/stations/${encodeURIComponent(call)}?${query}`);
    return (await response.json()) as AprsStationDetail;
  },

  async setAprsLogging(
    enabled: boolean,
    frequencyMhz?: number,
    serial?: string,
  ): Promise<AprsToggleResult> {
    let query = `enabled=${enabled ? "true" : "false"}`;
    if (frequencyMhz !== undefined) query += `&frequency_mhz=${encodeURIComponent(frequencyMhz)}`;
    if (serial) query += `&serial=${encodeURIComponent(serial)}`;
    const response = await request(`/api/sdr/aprs?${query}`, { method: "POST" });
    return (await response.json()) as AprsToggleResult;
  },

  // Which radio does what (docs/mocks/sdr-dongles/a-named-roles.html). Keyed by serial
  // because everything else about a dongle moves — one of this box's went from
  // /dev/bus/usb/001/005 to 001/011 across a single re-plug.
  // JControl (api/jcontrol.py; Device settings → PCs, Server settings → Connections): pairing the box with the owner's
  // PCs. Looking at a screen is Jerv's tool alone; nothing here does.
  async getJControl(): Promise<JControlState> {
    const response = await request("/api/jcontrol");
    return (await response.json()) as JControlState;
  },

  // Whether Jerv may use JControl at all. Off keeps every pairing (the owner, 2026-12-08).
  // `write`: whether Jerv may click, type and press keys, not only look. Off by default.
  async getJControlAccess(): Promise<JControlAccess> {
    const response = await request("/api/jcontrol/access");
    return (await response.json()) as JControlAccess;
  },

  async setJControlAccess(change: Partial<JControlAccess>): Promise<JControlAccess> {
    const response = await request("/api/jcontrol/access", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(change),
    });
    return (await response.json()) as JControlAccess;
  },

  /** From a JControl approval card: its chat skips the card for a while, or (null) for good. */
  async grantJControl(proposalId: string, minutes: 5 | 30 | null): Promise<void> {
    await request("/api/jcontrol/grant", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ proposal_id: proposalId, minutes }),
    });
  },

  /** From a camera card: the card's chat holds that camera's microphone and speaker for
   * 15, 60 or 240 minutes, or (null) for this chat, which lasts up to a week. */
  async grantCameraTalk(proposalId: string, minutes: 15 | 60 | 240 | null): Promise<void> {
    await request("/api/cameras/talk/grant", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ proposal_id: proposalId, minutes }),
    });
  },

  // A conversation at the door (DOOR_TALK_PLAN.md A4): what is waiting or running on a camera,
  // starting one (jerv answering, or the owner talking), switching who talks, and the past ones.
  async doorState(cameraId: string): Promise<DoorState> {
    const response = await request(`/api/cameras/${encodeURIComponent(cameraId)}/door`, {
      cache: "no-store",
    });
    return (await response.json()) as DoorState;
  },

  async startDoorTalk(
    cameraId: string,
    body: { mode: "jerv" | "owner"; event_id?: string | null },
  ): Promise<DoorTalk> {
    const response = await request(
      `/api/cameras/${encodeURIComponent(cameraId)}/door`,
      jsonInit("POST", body),
    );
    return (await response.json()) as DoorTalk;
  },

  /** Don't answer: the waiting answer is not given. */
  async holdDoor(cameraId: string): Promise<void> {
    await request(`/api/cameras/${encodeURIComponent(cameraId)}/door/hold`, { method: "POST" });
  },

  async doorTalks(opts: { cameraId?: string; limit?: number } = {}): Promise<DoorTalk[]> {
    const q = new URLSearchParams();
    if (opts.cameraId) q.set("camera_id", opts.cameraId);
    if (opts.limit) q.set("limit", String(opts.limit));
    const qs = q.toString();
    const response = await request(`/api/cameras/door-talks${qs ? `?${qs}` : ""}`, {
      cache: "no-store",
    });
    return ((await response.json()) as { talks: DoorTalk[] }).talks;
  },

  async doorTalk(talkId: string): Promise<DoorTalk> {
    const response = await request(`/api/cameras/door-talks/${encodeURIComponent(talkId)}`, {
      cache: "no-store",
    });
    return (await response.json()) as DoorTalk;
  },

  async doorTalkAct(talkId: string, act: "take-over" | "hand-back" | "end"): Promise<void> {
    await request(`/api/cameras/door-talks/${encodeURIComponent(talkId)}/${act}`, {
      method: "POST",
    });
  },

  /** Typed words, said through the door's speaker in the house voice. */
  async doorSay(talkId: string, text: string): Promise<number> {
    const response = await request(
      `/api/cameras/door-talks/${encodeURIComponent(talkId)}/say`,
      jsonInit("POST", { text }),
    );
    return ((await response.json()) as { seconds: number }).seconds;
  },

  /** The owner's own voice, held-to-talk, as a WAV. */
  async doorClip(talkId: string, wav: Blob): Promise<number> {
    const response = await request(`/api/cameras/door-talks/${encodeURIComponent(talkId)}/clip`, {
      method: "POST",
      headers: { "Content-Type": "audio/wav" },
      body: wav,
    });
    return ((await response.json()) as { seconds: number }).seconds;
  },

  async doorTalkAudio(talkId: string): Promise<Blob> {
    const response = await request(
      `/api/cameras/door-talks/${encodeURIComponent(talkId)}/audio.wav`,
    );
    return await response.blob();
  },

  async chatCameras(chatId: string): Promise<ChatCameras> {
    const response = await request(`/api/cameras/chat/${encodeURIComponent(chatId)}`, {
      cache: "no-store",
    });
    return (await response.json()) as ChatCameras;
  },

  /** Switch a camera on or off in one chat; off also takes back its microphone and speaker. */
  async switchChatCamera(chatId: string, cameraId: string, on: boolean): Promise<void> {
    await request(
      `/api/cameras/chat/${encodeURIComponent(chatId)}/${encodeURIComponent(cameraId)}`,
      jsonInit("PUT", { on }),
    );
  },

  /** Take a camera's microphone and speaker back from whichever chat holds them. */
  async releaseCameraTalk(cameraId: string): Promise<void> {
    await request(`/api/cameras/${encodeURIComponent(cameraId)}/talk/release`, {
      method: "POST",
    });
  },

  async chatTvs(chatId: string): Promise<ChatTvs> {
    const response = await request(`/api/cast/chat/${encodeURIComponent(chatId)}`, {
      cache: "no-store",
    });
    return (await response.json()) as ChatTvs;
  },

  /** Every TV, always, in one chat; off goes back to the TVs picked one by one. */
  async switchChatAllTvs(chatId: string, on: boolean): Promise<void> {
    await request(`/api/cast/chat/${encodeURIComponent(chatId)}/all`, jsonInit("PUT", { on }));
  },

  /** One TV, always, in one chat; off also takes back a card's "This chat" for it. */
  async switchChatTv(chatId: string, tvId: string, on: boolean): Promise<void> {
    await request(
      `/api/cast/chat/${encodeURIComponent(chatId)}/tv/${encodeURIComponent(tvId)}`,
      jsonInit("PUT", { on }),
    );
  },

  /** From a cast approval card: Jerv may cast to that card's TV in its chat without asking. */
  async grantCast(proposalId: string): Promise<void> {
    await request("/api/cast/grant", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ proposal_id: proposalId }),
    });
  },

  async findJControlPcs(): Promise<Offering> {
    const response = await request("/api/jcontrol/discover", { method: "POST" });
    return (await response.json()) as Offering;
  },

  async pairJControlPc(pc: string): Promise<JControlPc> {
    const response = await request("/api/jcontrol/pair", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pc }),
    });
    return (await response.json()) as JControlPc;
  },

  async forgetJControlPc(pc: string): Promise<{ pc: string; forgot: boolean }> {
    const response = await request("/api/jcontrol/forget", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pc }),
    });
    return (await response.json()) as { pc: string; forgot: boolean };
  },

  async updateJControl(): Promise<JControlState["binary"]> {
    const response = await request("/api/jcontrol/update", { method: "POST" });
    return (await response.json()) as JControlState["binary"];
  },

  async getSdrRadios(): Promise<SdrRadios> {
    const response = await request("/api/sdr/radios");
    return (await response.json()) as SdrRadios;
  },

  async describeSdrRadio(
    serial: string,
    body: {
      name: string;
      description: string;
      role: string;
      // The tuner gain pinned on this radio ("" unset, "auto", or a measured rung in
      // dB) and any converter in front of it, in Hz. Sent on every save because the
      // card saves a whole radio: omitting one would be indistinguishable from
      // clearing it.
      gain: string;
      upconverter_hz: number;
    },
  ): Promise<SdrRadios> {
    const response = await request(`/api/sdr/radios/${encodeURIComponent(serial)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    return (await response.json()) as SdrRadios;
  },

  // Re-enumerate one dongle: the software equivalent of unplugging it. The only
  // recovery for a radio that has stopped answering, and the reason it is in the PWA at
  // all is that the owner has no terminal (CLAUDE.md #10).
  async resetSdrRadio(serial: string): Promise<{ reset: boolean }> {
    const response = await request(`/api/sdr/radios/${encodeURIComponent(serial)}/reset`, {
      method: "POST",
    });
    return (await response.json()) as { reset: boolean };
  },

  async forgetSdrRadio(serial: string): Promise<SdrRadios> {
    const response = await request(`/api/sdr/radios/${encodeURIComponent(serial)}`, {
      method: "DELETE",
    });
    return (await response.json()) as SdrRadios;
  },

  // The band table (jbrain/sdr/bands.py). Static, and not gated on a radio being
  // present: the picker is how the owner learns what the box can do, which matters most
  // on a box where nothing is currently plugged in.
  async getSdrBands(): Promise<SdrBands> {
    const response = await request("/api/sdr/bands");
    return (await response.json()) as SdrBands;
  },

  // The live waterfall. A band SECTION or an explicit range — the second is the expert
  // path, and reaches anywhere the sweep tool can. The rows themselves arrive on an
  // EventSource (sdrSpectrum.ts), not through here.
  async sdrSpectrumStart(range: SpectrumRange, serial?: string): Promise<SdrListening> {
    let query = spectrumQuery(range);
    if (serial) query += `&serial=${encodeURIComponent(serial)}`;
    const response = await request(`/api/sdr/spectrum?${query}`, { method: "POST" });
    return (await response.json()) as SdrListening;
  },

  async sdrSpectrumTune(range: SpectrumRange, sessionId?: string): Promise<SdrListening> {
    let query = spectrumQuery(range);
    if (sessionId) query += `&session_id=${encodeURIComponent(sessionId)}`;
    const response = await request(`/api/sdr/spectrum/tune?${query}`, { method: "POST" });
    return (await response.json()) as SdrListening;
  },

  // --- recordings (docs/plans/SDR_RECORDING_PLAN.md §4) ----------------------
  // The api is the recorder, not the sidecar: it opens its own subscriber on the live
  // stream and spools it into the blob store. So "record" is a switch on the box, which
  // is why it is idempotent both ways and why starting with nothing listening is a
  // refusal with a sentence rather than a silent no-op.
  // No session id: the recorder subscribes to whichever session holds the tuner, and one
  // capture runs at a time box-wide — so naming a session here would be a parameter the
  // api has nothing to do with.
  //
  // `kind` is what the long press on Record swaps, and it is sent only when STARTING:
  // a stop has nothing to choose, and naming a kind on the way out would suggest it
  // could stop one kind and leave another running. One capture runs at a time box-wide.
  async sdrRecord(on: boolean, kind: SdrRecordKind = "audio"): Promise<SdrRecordResult> {
    const query = on ? `on=true&kind=${kind}` : "on=false";
    const response = await request(`/api/sdr/record?${query}`, { method: "POST" });
    return (await response.json()) as SdrRecordResult;
  },

  async getSdrRecordings(limit = 200): Promise<SdrRecordingsPage> {
    const response = await request(`/api/sdr/recordings?limit=${encodeURIComponent(limit)}`);
    return (await response.json()) as SdrRecordingsPage;
  },

  /** One recording, carrying the waveform the list leaves out.
   *
   *  The library omits `peaks` on purpose — 400 floats per row would dwarf a hundred-row
   *  response — so the trim sheet asks for the one clip it is open on. Without it the
   *  sheet is two handles over an empty picture, which is the shape's whole argument
   *  missing: a cut is placeable because the dead air at each end is visible. */
  async getSdrRecording(id: string): Promise<SdrRecording> {
    const response = await request(`/api/sdr/recordings/${encodeURIComponent(id)}`);
    return (await response.json()) as SdrRecording;
  },

  /** Cut to `[startS, endS]`, discard the original, and say what was really cut.
   *
   *  The client asks in SECONDS and the server answers with what it actually did: the
   *  copy lands on an MP3 frame boundary, so the returned `recording.duration_s` is the
   *  truth and the sheet's arithmetic was only ever an estimate of it. `usage` comes
   *  back with it so the disk meter moves with the list rather than a poll later. */
  async trimSdrRecording(id: string, startS: number, endS: number): Promise<SdrTrimResult> {
    const response = await request(
      `/api/sdr/recordings/${encodeURIComponent(id)}/trim`,
      jsonInit("POST", { start_s: startS, end_s: endS }),
    );
    return (await response.json()) as SdrTrimResult;
  },

  async deleteSdrRecording(id: string): Promise<SdrUsageResult> {
    const response = await request(`/api/sdr/recordings/${encodeURIComponent(id)}`, {
      method: "DELETE",
    });
    return (await response.json()) as SdrUsageResult;
  },

  async sdrStop(sessionId?: string): Promise<void> {
    const query = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
    await request(`/api/sdr/stop${query}`, { method: "POST" });
  },

  async getLlmSettings(): Promise<LlmSettings> {
    const response = await request("/api/settings/llm");
    return (await response.json()) as LlmSettings;
  },

  /** Set the one reasoning level every task on `engine` runs at (null: the model's own
   * default); returns the snapshot. 422 (the detail as the ApiError message) for a level the
   * engine's model does not honor. */
  async setEngineThinking(engine: string, level: ReasoningEffort | null): Promise<LlmSettings> {
    const response = await request(
      `/api/settings/llm/engine-thinking/${encodeURIComponent(engine)}`,
      jsonInit("PUT", { level }),
    );
    return (await response.json()) as LlmSettings;
  },

  /** Turn on or off showing `engine`'s model its own earlier thinking on each step; returns
   * the snapshot. */
  async setEngineReplay(engine: string, on: boolean): Promise<LlmSettings> {
    const response = await request(
      `/api/settings/llm/engine-replay/${encodeURIComponent(engine)}`,
      jsonInit("PUT", { on }),
    );
    return (await response.json()) as LlmSettings;
  },

  /** Which on-box engine is wanted and which serves, both containers, memory, admission,
   * the nightly guard, and the in-flight or last switch. 502 when the supervisor is down. */
  async getEngineState(): Promise<EngineState> {
    const response = await request("/api/settings/llm/engine");
    return (await response.json()) as EngineState;
  },

  /** Start an engine switch (202 + its status; poll `getEngineState` for the stage). 409 —
   * with the reason as the ApiError message — while a switch or one-shot runs, inside the
   * nightly window without `force`, or when the target isn't installed. */
  async switchEngine(engine: EngineId, force = false, model?: string): Promise<EngineSwitchStatus> {
    // `model` changes Gufo's model (the switch's drain, load, smoke and roll back).
    const body = model === undefined ? { engine, force } : { engine, force, model };
    const response = await request("/api/settings/llm/engine", jsonInit("POST", body));
    return (await response.json()) as EngineSwitchStatus;
  },

  /** Cancel a switch while it is still draining (nothing has stopped yet); poll for the
   * `cancelled` stage. A server without the route (404) throws EngineCancelUnsupported so the
   * card stops offering it; a 409 (past draining, or no switch) surfaces as an ApiError. */
  async cancelEngineSwitch(): Promise<EngineSwitchStatus> {
    try {
      const response = await request("/api/settings/llm/engine/cancel", { method: "POST" });
      return (await response.json()) as EngineSwitchStatus;
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) throw new EngineCancelUnsupported();
      throw err;
    }
  },

  /** Set (or clear, with null) one model's context window; returns the full snapshot. */
  async setLocalContextWindow(id: string, window: number | null): Promise<LlmSettings> {
    const response = await request(
      `/api/settings/llm/local-models/${encodeURIComponent(id)}/context-window`,
      jsonInit("PUT", { context_window: window }),
    );
    return (await response.json()) as LlmSettings;
  },

  /** Set (or clear to the default, with null) a model's K/V cache type (Gufo: q8_0, f16, q8_fit…).
   * Returns the full snapshot; a resident model unloads so its next request reloads with it. */
  async setLocalKvType(id: string, kvType: string | null): Promise<LlmSettings> {
    const response = await request(
      `/api/settings/llm/local-models/${encodeURIComponent(id)}/kv-type`,
      jsonInit("PUT", { kv_type: kvType }),
    );
    return (await response.json()) as LlmSettings;
  },

  /** Set (or clear to the default, with null) the memory a model keeps for chat checkpoints, in
   * GB, 0 for off. Returns the full snapshot; a resident model unloads to take it. */
  async setLocalCacheRam(id: string, gb: number | null): Promise<LlmSettings> {
    const response = await request(
      `/api/settings/llm/local-models/${encodeURIComponent(id)}/cache-ram`,
      jsonInit("PUT", { gb }),
    );
    return (await response.json()) as LlmSettings;
  },

  /** Set (or clear, with null) the residency free-RAM floor — the fraction of RAM the
   * evictor keeps free before each local model load. null reverts to the config default;
   * else 0.05..0.5. Returns the full snapshot. */
  async setFreeRamFraction(fraction: number | null): Promise<LlmSettings> {
    const response = await request(
      "/api/settings/llm/free-ram-fraction",
      jsonInit("PUT", { fraction }),
    );
    return (await response.json()) as LlmSettings;
  },

  /** Turn the end-of-turn restore on or off. Off means the box stops putting back models a
   * displacement evicted, so nothing loads until a turn needs it. Returns the snapshot. */
  async setAutoRestore(enabled: boolean): Promise<LlmSettings> {
    const response = await request("/api/settings/llm/auto-restore", jsonInit("PUT", { enabled }));
    return (await response.json()) as LlmSettings;
  },

  /** Mark a provisioned model available / unavailable to the router (keeps the weights);
   * returns the full snapshot. */
  async setLocalAvailable(id: string, available: boolean): Promise<LlmSettings> {
    const response = await request(
      `/api/settings/llm/local-models/${encodeURIComponent(id)}/available`,
      jsonInit("PUT", { available }),
    );
    return (await response.json()) as LlmSettings;
  },

  /** Queue / unqueue an un-provisioned model for install on the next update;
   * returns the full snapshot. */
  async queueLocalInstall(id: string, on: boolean): Promise<LlmSettings> {
    const response = await request(
      `/api/settings/llm/local-models/${encodeURIComponent(id)}/install`,
      { method: on ? "POST" : "DELETE" },
    );
    return (await response.json()) as LlmSettings;
  },

  /** Queue / unqueue a provisioned model for uninstall on the next update (which
   * drops it from LOCAL_MODELS and prunes its weights); returns the full snapshot. */
  async queueLocalUninstall(id: string, on: boolean): Promise<LlmSettings> {
    const response = await request(
      `/api/settings/llm/local-models/${encodeURIComponent(id)}/uninstall`,
      { method: on ? "POST" : "DELETE" },
    );
    return (await response.json()) as LlmSettings;
  },

  // ----- On-box image service (ComfyUI), surfaced in the same LLM drawer -----
  async getImageSettings(): Promise<ImageSettings> {
    const response = await request("/api/settings/image");
    return (await response.json()) as ImageSettings;
  },

  /** Unload cached models + free the service's VRAM; returns the refreshed snapshot. */
  async freeImageMemory(): Promise<ImageSettings> {
    const response = await request("/api/settings/image/free", { method: "POST" });
    return (await response.json()) as ImageSettings;
  },

  /** Seconds the image model stays loaded after a render: 0 = unload at once,
   * -1 = never (until freed), else a timer up to a day. */
  async getImageKeepWarm(): Promise<number> {
    const response = await request("/api/settings/image/keep-warm");
    return ((await response.json()) as { seconds: number }).seconds;
  },

  /** Store the keep-warm time; a model loaded right now is re-timed to it at once. */
  async setImageKeepWarm(seconds: number): Promise<number> {
    const response = await request("/api/settings/image/keep-warm", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ seconds }),
    });
    return ((await response.json()) as { seconds: number }).seconds;
  },

  /** Start the (provisioned) ComfyUI service via the supervisor. */
  async startImageService(): Promise<void> {
    await request("/api/settings/image/service/start", { method: "POST" });
  },

  /** Download the catalog's image model onto the box and start ComfyUI (a supervisor
   * one-shot). Throws ApiError(409) while another one-shot runs. */
  async provisionImageModel(): Promise<void> {
    await request("/api/settings/image/provision", { method: "POST" });
  },

  /** Download one opt-in model (YuE2), which the whole-set download never fetches. The same
   * one-shot as provisionImageModel, so imageProvisionStatus follows it. */
  async downloadImageModel(id: string): Promise<void> {
    await request(`/api/settings/image/models/${encodeURIComponent(id)}/download`, {
      method: "POST",
    });
  },

  /** Switch one music model on or off. Off keeps its weights; every render refuses it. */
  async switchImageModel(id: string, on: boolean): Promise<void> {
    await request(`/api/settings/image/models/${encodeURIComponent(id)}/switch`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ on }),
    });
  },

  /** Delete one opt-in model's files; a song in flight is stopped and YuE2 unloaded first. */
  async removeImageModel(id: string): Promise<void> {
    await request(`/api/settings/image/models/${encodeURIComponent(id)}/remove`, {
      method: "POST",
    });
  },

  async imageProvisionStatus(): Promise<ImageProvisionStatus> {
    const response = await request("/api/settings/image/provision/status");
    return (await response.json()) as ImageProvisionStatus;
  },

  /** Stop the ComfyUI service via the supervisor (frees its memory by halting it). */
  async stopImageService(): Promise<void> {
    await request("/api/settings/image/service/stop", { method: "POST" });
  },

  // ----- Appointments ICS feed (a revocable, read-only subscribe URL) -----
  async feedConfig(): Promise<FeedConfig> {
    const response = await request("/api/feed/appointments");
    return (await response.json()) as FeedConfig;
  },

  async rotateFeed(): Promise<FeedConfig> {
    const response = await request("/api/feed/appointments/rotate", { method: "POST" });
    return (await response.json()) as FeedConfig;
  },

  async disableFeed(): Promise<void> {
    await request("/api/feed/appointments", { method: "DELETE" });
  },

  // ----- Debug-console capability tokens (owner-only) -----
  async debugTokens(): Promise<DebugToken[]> {
    const response = await request("/api/settings/debug-tokens");
    return (await response.json()) as DebugToken[];
  },

  async mintDebugToken(label: string, ttlHours: number): Promise<DebugTokenMint> {
    const response = await request(
      "/api/settings/debug-tokens",
      jsonInit("POST", { label, ttl_hours: ttlHours }),
    );
    return (await response.json()) as DebugTokenMint;
  },

  async revokeDebugToken(id: string): Promise<void> {
    await request(`/api/settings/debug-tokens/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  async suspendDebugToken(id: string): Promise<void> {
    await request(`/api/settings/debug-tokens/${encodeURIComponent(id)}/suspend`, {
      method: "POST",
    });
  },

  async resumeDebugToken(id: string): Promise<void> {
    await request(`/api/settings/debug-tokens/${encodeURIComponent(id)}/resume`, {
      method: "POST",
    });
  },

  // ----- Owner phones (owner-only; the home-network routes 403 from outside it) -----
  async ownerDevices(): Promise<OwnerDevice[]> {
    const response = await request("/api/owner-devices");
    return (await response.json()) as OwnerDevice[];
  },

  /** The Android app the box has signed, or null before an update has made one. */
  async ownerApp(): Promise<OwnerApp | null> {
    const response = await request("/api/owner-devices/app");
    return (await response.json()) as OwnerApp | null;
  },

  async confirmOwnerDevice(id: string): Promise<void> {
    await request(`/api/owner-devices/${encodeURIComponent(id)}/confirm`, { method: "POST" });
  },

  async revokeOwnerDevice(id: string): Promise<void> {
    await request(`/api/owner-devices/${encodeURIComponent(id)}/revoke`, { method: "POST" });
  },

  async renameOwnerDevice(id: string, label: string): Promise<void> {
    await request(`/api/owner-devices/${encodeURIComponent(id)}`, jsonInit("PATCH", { label }));
  },

  /** Show the pairing code on a TV, or with none get it back as an SVG to draw here, and
   * the QR's contents beside it (`qr_text`, for a watch, which has no camera). */
  async showPairingCode(
    tvId: string | null,
  ): Promise<{ expires_at: string; qr_svg: string | null; qr_text?: string | null }> {
    const response = await request(
      "/api/owner-devices/enroll/show",
      jsonInit("POST", { tv_id: tvId }),
    );
    return (await response.json()) as {
      expires_at: string;
      qr_svg: string | null;
      qr_text?: string | null;
    };
  },

  /** Whether a code is up, and on which TV; never the code. */
  async pairingCodeShowing(): Promise<{ expires_at: string | null; tv_id: string | null }> {
    const response = await request("/api/owner-devices/enroll/show");
    return (await response.json()) as { expires_at: string | null; tv_id: string | null };
  },

  async stopPairingCode(): Promise<void> {
    await request("/api/owner-devices/enroll/stop", { method: "POST" });
  },

  async ownerEnrollSubnet(): Promise<{ subnet: string }> {
    const response = await request("/api/owner-devices/enroll/subnet");
    return (await response.json()) as { subnet: string };
  },

  async setOwnerEnrollSubnet(subnet: string): Promise<{ subnet: string }> {
    const response = await request("/api/owner-devices/enroll/subnet", jsonInit("PUT", { subnet }));
    return (await response.json()) as { subnet: string };
  },

  async publicUrl(): Promise<PublicUrlSetting> {
    const response = await request("/api/owner-devices/public-url");
    return (await response.json()) as PublicUrlSetting;
  },

  async setPublicUrl(url: string): Promise<PublicUrlSetting> {
    const response = await request("/api/owner-devices/public-url", jsonInit("PUT", { url }));
    return (await response.json()) as PublicUrlSetting;
  },

  // The owner's read-only calendar (Day/Week/Month/Tasks read this projection).
  async appointments(): Promise<AppointmentOut[]> {
    const response = await request("/api/appointments");
    return (await response.json()) as AppointmentOut[];
  },

  // One appointment as a single-event .ics blob, fetched (not navigated) so the
  // PWA's service worker can't swap the download for the app shell — the browser
  // hands the blob to the OS calendar.
  async appointmentIcs(id: string): Promise<Blob> {
    const response = await request(`/api/appointments/${encodeURIComponent(id)}.ics`);
    return await response.blob();
  },

  async noteAnalysis(noteId: string): Promise<NoteAnalysis> {
    const response = await request(`/api/notes/${encodeURIComponent(noteId)}/analysis`);
    return (await response.json()) as NoteAnalysis;
  },

  // Note-level re-run: queues a fresh analysis pass (202 with a job id);
  // 409 while one is already in flight — the UI reads both as "running".
  async analyzeNote(id: string): Promise<void> {
    await request(`/api/notes/${encodeURIComponent(id)}/analyze`, { method: "POST" });
  },

  // Non-merged entities, newest-seen first (server-capped at 200).
  async listEntities(q?: string, kind?: string): Promise<EntityList> {
    const params = new URLSearchParams();
    if (q) params.set("q", q);
    if (kind) params.set("kind", kind);
    const qs = params.toString();
    const response = await request(`/api/entities${qs ? `?${qs}` : ""}`);
    return (await response.json()) as EntityList;
  },

  async getEntity(entityId: string): Promise<EntityOut> {
    const response = await request(`/api/entities/${encodeURIComponent(entityId)}`);
    return (await response.json()) as EntityOut;
  },

  /** Upload/replace an entity's owner profile image (multipart). The server sniffs the bytes,
   * stores them content-addressed, and copies the sha onto the entity's wiki article. */
  async uploadEntityImage(
    entityId: string,
    blob: Blob,
    filename: string,
  ): Promise<{ image_sha: string; media_type: string }> {
    const form = new FormData();
    form.append("file", blob, filename);
    const response = await request(`/api/entities/${encodeURIComponent(entityId)}/image`, {
      method: "PUT",
      body: form,
    });
    return (await response.json()) as { image_sha: string; media_type: string };
  },

  // ----- The wiki: a machine-written, read-only encyclopedia -----
  /** The landing rails: recently-updated, most-connected hubs, and the
   * type-grouped index — all derived (no hand-maintained taxonomy). */
  async getWikiLanding(): Promise<WikiLandingOut> {
    const response = await request("/api/wiki/landing");
    return (await response.json()) as WikiLandingOut;
  },

  async getWikiArticle(id: string): Promise<WikiArticleOut> {
    const response = await request(`/api/wiki/${encodeURIComponent(id)}`);
    return (await response.json()) as WikiArticleOut;
  },

  // File an owner correction against an article: an owner-authored note that out-argues the
  // graph (force-supersedes + pins), so the article rebuilds — the wiki stays machine-written.
  async fileCorrection(
    articleId: string,
    correction: { body: string; domain: string; revision_id?: string },
  ): Promise<{ note_id: string; created: boolean }> {
    const response = await request(
      `/api/wiki/${encodeURIComponent(articleId)}/corrections`,
      jsonInit("POST", correction),
    );
    return (await response.json()) as { note_id: string; created: boolean };
  },

  // ----- The wiki Talk board: the article's editorial discussion + auto Build-log -----
  async getTalk(articleId: string): Promise<WikiTalkOut> {
    const response = await request(`/api/wiki/${encodeURIComponent(articleId)}/talk`);
    return (await response.json()) as WikiTalkOut;
  },

  async createTalkTopic(
    articleId: string,
    topic: { title: string; body: string },
  ): Promise<WikiTalkTopic> {
    const response = await request(
      `/api/wiki/${encodeURIComponent(articleId)}/talk/topics`,
      jsonInit("POST", topic),
    );
    return (await response.json()) as WikiTalkTopic;
  },

  async postTalkReply(
    articleId: string,
    topicId: string,
    reply: { body: string },
  ): Promise<WikiTalkPost> {
    const response = await request(
      `/api/wiki/${encodeURIComponent(articleId)}/talk/topics/${encodeURIComponent(topicId)}/posts`,
      jsonInit("POST", reply),
    );
    return (await response.json()) as WikiTalkPost;
  },

  async setTalkTopicStatus(
    articleId: string,
    topicId: string,
    status: "open" | "resolved",
  ): Promise<{ id: string; status: string }> {
    const response = await request(
      `/api/wiki/${encodeURIComponent(articleId)}/talk/topics/${encodeURIComponent(topicId)}`,
      jsonInit("PATCH", { status }),
    );
    return (await response.json()) as { id: string; status: string };
  },

  // Run the Editor (agent) over the topic and get its reply. `afterPostId` is the owner post just
  // filed — the server 409s if it's no longer the latest (the double-submit guard). `post` is null
  // when the Editor produced no prose and pulled no lever.
  async requestEditorReply(
    articleId: string,
    topicId: string,
    afterPostId: string,
  ): Promise<{ post: WikiTalkPost | null }> {
    const response = await request(
      `/api/wiki/${encodeURIComponent(articleId)}/talk/topics/${encodeURIComponent(topicId)}/editor`,
      jsonInit("POST", { after_post_id: afterPostId }),
    );
    return (await response.json()) as { post: WikiTalkPost | null };
  },

  // The ego subgraph for the graph view: the focal entity plus everything
  // within `depth` relationship hops, RLS-scoped server-side.
  async getNeighbors(entityId: string, depth = 2): Promise<EgoGraph> {
    const response = await request(
      `/api/entities/${encodeURIComponent(entityId)}/neighbors?depth=${depth}`,
    );
    return (await response.json()) as EgoGraph;
  },

  // The whole graph for the default view: every visible entity (including
  // disconnected ones) + all relationship edges, `root` = the "Me" entity.
  async getFullGraph(): Promise<EgoGraph> {
    const response = await request("/api/graph");
    return (await response.json()) as EgoGraph;
  },

  // ----- Lists: the owner managing their own data directly -----
  async lists(): Promise<ListOut[]> {
    const response = await request("/api/lists");
    return (await response.json()) as ListOut[];
  },

  async getList(listId: string): Promise<ListOut> {
    const response = await request(`/api/lists/${encodeURIComponent(listId)}`);
    return (await response.json()) as ListOut;
  },

  async createList(title: string, domain: string): Promise<ListOut> {
    const response = await request("/api/lists", jsonInit("POST", { title, domain }));
    return (await response.json()) as ListOut;
  },

  async renameList(listId: string, title: string): Promise<void> {
    await request(`/api/lists/${encodeURIComponent(listId)}`, jsonInit("PATCH", { title }));
  },

  async deleteList(listId: string): Promise<void> {
    await request(`/api/lists/${encodeURIComponent(listId)}`, { method: "DELETE" });
  },

  async addListItem(listId: string, body: string): Promise<ListItemOut> {
    const response = await request(
      `/api/lists/${encodeURIComponent(listId)}/items`,
      jsonInit("POST", { body }),
    );
    return (await response.json()) as ListItemOut;
  },

  async reorderListItems(listId: string, itemIds: string[]): Promise<void> {
    await request(
      `/api/lists/${encodeURIComponent(listId)}/order`,
      jsonInit("PATCH", { item_ids: itemIds }),
    );
  },

  // The checkbox tap on a list_card view and the Lists detail both land here;
  // body renames an item, checked toggles it.
  async setListItemChecked(itemId: string, checked: boolean): Promise<void> {
    await request(`/api/lists/items/${encodeURIComponent(itemId)}`, jsonInit("PATCH", { checked }));
  },

  async renameListItem(itemId: string, body: string): Promise<void> {
    await request(`/api/lists/items/${encodeURIComponent(itemId)}`, jsonInit("PATCH", { body }));
  },

  async removeListItem(itemId: string): Promise<void> {
    await request(`/api/lists/items/${encodeURIComponent(itemId)}`, { method: "DELETE" });
  },

  // ----- Plans: the owner's approve/edit + auto-resume controls for a jerv plan.
  // All owner-only; the `plan_card` tool-view and its out-of-card status surfaces
  // (the composer plan pill + Chats badge) read this (JERV_PLANNING_TOOL_PLAN.md). -----
  // Fetch one specific plan by its id — an inline card polls this so it keeps showing ITS
  // plan (its own body/status/results), not whatever the conversation's current plan is.
  async getPlan(planId: string): Promise<PlanOut> {
    const response = await request(`/api/plans/${encodeURIComponent(planId)}`);
    return (await response.json()) as PlanOut;
  },

  // The conversation's ACTIVE (latest) plan — what the omnibox pill/popover tracks, so it
  // follows a newly-created plan instead of staying stuck on a superseded one. 404 → null.
  async getActivePlan(sessionId: string): Promise<PlanOut | null> {
    try {
      const response = await request(`/api/plans/session/${encodeURIComponent(sessionId)}/active`);
      return (await response.json()) as PlanOut;
    } catch (e) {
      // 404 = the conversation has no plan yet; any other error propagates.
      if (e instanceof ApiError && e.status === 404) return null;
      throw e;
    }
  },

  // The owner-only sign-off — the one transition jerv cannot make itself, so web
  // content it reads can never talk it into self-approving.
  // `seenUpdatedAt` is the write the owner was looking at: a newer one answers 409, so they
  // never approve work they didn't see. `background` runs it with the larger ceilings.
  async approvePlan(
    planId: string,
    opts?: { background?: boolean; seenUpdatedAt?: string | null },
  ): Promise<PlanOut> {
    const response = await request(
      `/api/plans/${encodeURIComponent(planId)}/approve`,
      jsonInit("POST", {
        background: opts?.background === true,
        seen_updated_at: opts?.seenUpdatedAt ?? null,
      }),
    );
    return (await response.json()) as PlanOut;
  },

  // Correct jerv's draft text in place before approving.
  async editPlan(planId: string, body: string): Promise<PlanOut> {
    const response = await request(
      `/api/plans/${encodeURIComponent(planId)}/edit`,
      jsonInit("POST", { body }),
    );
    return (await response.json()) as PlanOut;
  },

  // Cancel the pending auto-continuation (and reset its budget) — the owner halting
  // the loop from the card.
  async stopPlan(planId: string): Promise<PlanOut> {
    const response = await request(`/api/plans/${encodeURIComponent(planId)}/stop`, {
      method: "POST",
    });
    return (await response.json()) as PlanOut;
  },

  // Fire the next step now instead of waiting out the window — arms the continuation
  // due immediately (the server sweep picks it up within ~15s).
  async continuePlan(planId: string): Promise<PlanOut> {
    const response = await request(`/api/plans/${encodeURIComponent(planId)}/continue`, {
      method: "POST",
    });
    return (await response.json()) as PlanOut;
  },

  // "resolved" is the full decision log: it folds in dismissals and
  // reopened tombstones, newest decision first.
  async reviewQueue(status: "open" | "resolved" | "deferred" = "open"): Promise<ReviewQueue> {
    const response = await request(`/api/review?status=${status}`);
    return (await response.json()) as ReviewQueue;
  },

  // The notes tab: ingestion questions and staged approvals, oldest wait first. A
  // READ ONLY — there is no sibling call that answers one, by design (D4).
  async notesInbox(): Promise<{ items: NotesInboxRow[] }> {
    const response = await request("/api/review/notes");
    return (await response.json()) as { items: NotesInboxRow[] };
  },

  // Skip is client-side only (cycle to the back of the local queue) — there
  // is deliberately no skip action on the wire.
  async reviewResolve(
    id: string,
    action: string,
    payload: Record<string, unknown> = {},
  ): Promise<ReviewItem> {
    const response = await request(
      `/api/review/${encodeURIComponent(id)}/resolve`,
      jsonInit("POST", { action, payload }),
    );
    return (await response.json()) as ReviewItem;
  },

  // Bulk-apply per-item decisions in one transaction: each carries its own
  // action (the caller knows each row's kind), the good ones commit, the bad
  // ones come back in `errors` so the UI can roll exactly those rows back.
  async reviewResolveBatch(decisions: BatchDecision[]): Promise<ResolveBatchResult> {
    const response = await request("/api/review/resolve-batch", jsonInit("POST", { decisions }));
    return (await response.json()) as ResolveBatchResult;
  },

  // File the owner CORRECTION note behind "correct it" (provenance
  // owner_correction, the #7 channel) so the fix force-supersedes what it
  // corrects instead of colliding with it. The card is then resolved with the
  // returned note id via reviewResolve(id, "correct", { note_id }).
  async reviewFileCorrection(id: string, domain: string, body: string): Promise<{ id: string }> {
    const response = await request(
      `/api/review/${encodeURIComponent(id)}/correction`,
      jsonInit("POST", { body, domain }),
    );
    return { id: ((await response.json()) as { note_id: string }).note_id };
  },

  // Full unwind: the backend reverses the resolution's recorded graph
  // effects and re-queues the item; 409 when it is already open.
  async reviewReopen(id: string): Promise<ReviewReopened> {
    const response = await request(`/api/review/${encodeURIComponent(id)}/reopen`, {
      method: "POST",
    });
    return (await response.json()) as ReviewReopened;
  },

  // The weighted relation candidates for a held inference's predicate picker,
  // computed on demand (so cards filed before the picker existed get them too).
  async reviewPredicateSuggestions(id: string): Promise<{ name: string; score: number }[]> {
    const response = await request(`/api/review/${encodeURIComponent(id)}/predicate-suggestions`);
    return ((await response.json()) as { suggestions: { name: string; score: number }[] })
      .suggestions;
  },

  async llmUsage(): Promise<LlmUsage> {
    const response = await request("/api/ops/llm-usage");
    return (await response.json()) as LlmUsage;
  },

  /** Host settings the app assumes and cannot always apply. Exists because the one that
   *  mattered was invisible: `ttm.pages_limit` sat above total RAM — which disables it —
   *  and nothing said so until a freeze was traced back to it weeks later. */
  async opsHostSettings(): Promise<HostSettings> {
    const response = await request("/api/ops/host-settings");
    return (await response.json()) as HostSettings;
  },

  async opsMetrics(): Promise<OpsMetrics> {
    const response = await request("/api/ops/metrics");
    return (await response.json()) as OpsMetrics;
  },

  async opsMetricsHistory(range: MetricRange): Promise<MetricsHistory> {
    const response = await request(`/api/ops/metrics/history?range=${range}`);
    return (await response.json()) as MetricsHistory;
  },

  async boxUpdates(): Promise<BoxUpdates> {
    const response = await request("/api/ops/updates");
    return (await response.json()) as BoxUpdates;
  },

  async setAutoUpdate(target: UpdateTarget, on: boolean): Promise<void> {
    await request("/api/ops/updates/auto", jsonInit("PUT", { target, on }));
  },

  /** The one Update: the box's own update, and the apps told to install what they find. */
  /** "current": the box already runs the latest main; "off": its switch is off. Either way only
   *  the apps that are switched on were told to look. */
  async updateNow(): Promise<{ server: "started" | "running" | "current" | "off" }> {
    const response = await request("/api/ops/updates/now", { method: "POST" });
    return (await response.json()) as { server: "started" | "running" | "current" | "off" };
  },

  async opsUpdateStart(): Promise<{ updater: string }> {
    const response = await request("/api/ops/update", { method: "POST" });
    return (await response.json()) as { updater: string };
  },

  async opsUpdateStatus(): Promise<UpdateStatus> {
    const response = await request("/api/ops/update/status");
    return (await response.json()) as UpdateStatus;
  },

  /** Rebuild ONE service (compose build + up -d) via a supervisor one-shot — the
   * per-container "Rebuild" button, for applying a code/Dockerfile change already on the
   * box (e.g. a newly-baked tts-stt voice) without a full update. Throws
   * ApiError(409) if another one-shot is running, ApiError(404) for an unknown service. */
  async opsRebuildStart(service: string): Promise<{ oneshot: string }> {
    const response = await request("/api/ops/rebuild", jsonInit("POST", { service }));
    return (await response.json()) as { oneshot: string };
  },

  async opsRebuildStatus(): Promise<UpdateStatus> {
    const response = await request("/api/ops/rebuild/status");
    return (await response.json()) as UpdateStatus;
  },

  /** Start the local-model DOWNLOAD one-shot (the "Download" action): sync queued
   * weights without a system update. Throws ApiError(409) if a one-shot is already
   * running — the caller attaches to the existing run's status instead of failing. */
  async opsLocalProvisionStart(): Promise<{ oneshot: string }> {
    const response = await request("/api/ops/local-provision", { method: "POST" });
    return (await response.json()) as { oneshot: string };
  },

  async opsLocalProvisionStatus(): Promise<UpdateStatus> {
    const response = await request("/api/ops/local-provision/status");
    return (await response.json()) as UpdateStatus;
  },

  async opsExportStart(): Promise<void> {
    await request("/api/ops/export", { method: "POST" });
  },

  async opsExportStatus(): Promise<ExportStatus> {
    const response = await request("/api/ops/export/status");
    return (await response.json()) as ExportStatus;
  },

  async opsImportAllowed(): Promise<ImportAllowed> {
    const response = await request("/api/ops/import/allowed");
    return (await response.json()) as ImportAllowed;
  },

  async opsImportUpload(file: File): Promise<{ archive: string }> {
    const form = new FormData();
    form.append("file", file, file.name);
    const response = await request("/api/ops/import/upload", { method: "POST", body: form });
    return (await response.json()) as { archive: string };
  },

  async opsImportStart(archive: string): Promise<void> {
    await request("/api/ops/import/start", jsonInit("POST", { archive }));
  },

  async opsImportStatus(): Promise<UpdateStatus> {
    const response = await request("/api/ops/import/status");
    return (await response.json()) as UpdateStatus;
  },

  async opsResetStart(): Promise<void> {
    await request("/api/ops/reset", { method: "POST" });
  },

  async opsResetStatus(): Promise<UpdateStatus> {
    const response = await request("/api/ops/reset/status");
    return (await response.json()) as UpdateStatus;
  },

  async opsStatus(): Promise<OpsStatus> {
    const response = await request("/api/ops/status");
    return (await response.json()) as OpsStatus;
  },

  async opsRestart(service: string): Promise<void> {
    await request("/api/ops/restart", jsonInit("POST", { service }));
  },

  /** Stop / start a single container (docker stop/start on the existing container) —
   * the per-container power controls next to Restart. */
  async opsStop(service: string): Promise<void> {
    await request("/api/ops/stop", jsonInit("POST", { service }));
  },

  async opsStart(service: string): Promise<void> {
    await request("/api/ops/start", jsonInit("POST", { service }));
  },

  // The launcher tile and Ops row read these from screens that never asked for Minecraft, so
  // a body that isn't the contract's shape is refused here rather than crashing a render.
  async minecraftStatus(): Promise<MinecraftStatus> {
    const response = await request("/api/minecraft");
    const body = (await response.json()) as MinecraftStatus;
    if (!body || typeof body !== "object" || !("container" in body) || !("server" in body)) {
      throw new ApiError(502, "Unexpected response from the Minecraft server.");
    }
    return body;
  },

  /** `refresh` asks Mojang now (the screen's "Check for updates"); otherwise the cached check. */
  async minecraftVersion(refresh = false): Promise<MinecraftVersion> {
    const response = await request(`/api/minecraft/version?refresh=${refresh}`);
    const body = (await response.json()) as MinecraftVersion;
    if (!body || typeof body !== "object" || typeof body.update_available !== "boolean") {
      throw new ApiError(502, "Unexpected response from the Minecraft version check.");
    }
    return body;
  },

  // Lifecycle acts never refuse with players on: the confirm is the screen's job.
  async minecraftStart(): Promise<MinecraftLifecycleResult> {
    return lifecycleResult(await request("/api/minecraft/start", { method: "POST" }));
  },

  async minecraftStop(): Promise<void> {
    await request("/api/minecraft/stop", { method: "POST" });
  },

  async minecraftRestart(): Promise<MinecraftLifecycleResult> {
    return lifecycleResult(await request("/api/minecraft/restart", { method: "POST" }));
  },

  /** For `install_failed`: re-runs the first-boot install now. There's no server to restart. */
  async minecraftRetryInstall(): Promise<void> {
    await request("/api/minecraft/retry-install", { method: "POST" });
  },

  async minecraftUpdate(): Promise<MinecraftUpdateStarted> {
    const response = await request("/api/minecraft/update", { method: "POST" });
    return (await response.json()) as MinecraftUpdateStarted;
  },

  async minecraftSettings(body: Partial<MinecraftSettings>): Promise<MinecraftSettings> {
    const response = await request("/api/minecraft/settings", jsonInit("PUT", body));
    return (await response.json()) as MinecraftSettings;
  },

  async minecraftPlayers(): Promise<MinecraftPlayers> {
    const response = await request("/api/minecraft/players");
    const body = (await response.json()) as MinecraftPlayers;
    if (!body || !Array.isArray(body.players)) {
      throw new ApiError(502, "Unexpected response from the Minecraft player list.");
    }
    return body;
  },

  async minecraftGoals(): Promise<MinecraftGoals> {
    const response = await request("/api/minecraft/goals");
    const body = (await response.json()) as MinecraftGoals;
    if (!body || !Array.isArray(body.players)) {
      throw new ApiError(502, "Unexpected response from the Minecraft goals list.");
    }
    return body;
  },

  /** Counts one player's open counted goals now. `flush` (Count again) saves the running
   *  world first; the sidecar does that at most every 30 s. */
  async minecraftGoalProgress(xuid: string, flush = false): Promise<MinecraftGoalProgress> {
    const q = new URLSearchParams({ xuid });
    if (flush) q.set("flush", "true");
    const response = await request(`/api/minecraft/goals/progress?${q}`);
    const body = (await response.json()) as MinecraftGoalProgress;
    if (!body || !Array.isArray(body.goals)) {
      throw new ApiError(502, "Unexpected response from the goal count.");
    }
    return body;
  },

  // ---- Minecraft worlds and backups (owner-only). A 409 is "busy": an update or another
  // world operation owns the server; its detail says which.

  async minecraftWorlds(): Promise<MinecraftWorlds> {
    const response = await request("/api/minecraft/worlds");
    const body = (await response.json()) as MinecraftWorlds;
    if (!body || !Array.isArray(body.slots)) {
      throw new ApiError(502, "Unexpected response from the Minecraft worlds list.");
    }
    return body;
  },

  // ---- the world map (§M8)

  async minecraftMapInfo(slot: string, dim: MinecraftDim): Promise<MinecraftMapInfo> {
    const q = new URLSearchParams({ slot, dim });
    const response = await request(`/api/minecraft/map/info?${q}`);
    return (await response.json()) as MinecraftMapInfo;
  },

  async minecraftMapPoint(
    slot: string,
    dim: MinecraftDim,
    x: number,
    z: number,
  ): Promise<MinecraftMapPoint> {
    const q = new URLSearchParams({ slot, dim, x: String(x), z: String(z) });
    const response = await request(`/api/minecraft/map/point?${q}`);
    return (await response.json()) as MinecraftMapPoint;
  },

  async minecraftMapPlayers(slot: string): Promise<MinecraftMapPlayers> {
    return playersBody(
      await request(`/api/minecraft/map/players?slot=${encodeURIComponent(slot)}`),
    );
  },

  async minecraftMapStructures(slot: string, dim: MinecraftDim): Promise<MinecraftMapStructures> {
    const q = new URLSearchParams({ slot, dim });
    const response = await request(`/api/minecraft/map/structures?${q}`);
    return (await response.json()) as MinecraftMapStructures;
  },

  async minecraftMapMarkers(slot: string): Promise<MinecraftMapMarkers> {
    const response = await request(`/api/minecraft/map/markers?slot=${encodeURIComponent(slot)}`);
    return (await response.json()) as MinecraftMapMarkers;
  },

  async minecraftMapPlaces(slot: string): Promise<MinecraftMapPlaces> {
    const response = await request(`/api/minecraft/map/places?slot=${encodeURIComponent(slot)}`);
    const body = (await response.json()) as MinecraftMapPlaces;
    if (!body || !Array.isArray(body.places)) {
      throw new ApiError(502, "Unexpected response from the saved places.");
    }
    return body;
  },

  async minecraftMapEntities(slot: string, dim: MinecraftDim): Promise<MinecraftMapEntities> {
    const q = new URLSearchParams({ slot, dim });
    const response = await request(`/api/minecraft/map/entities?${q}`);
    const body = (await response.json()) as MinecraftMapEntities;
    if (!body || !Array.isArray(body.villages) || !Array.isArray(body.pets)) {
      throw new ApiError(502, "Unexpected response from the villagers and pets.");
    }
    return body;
  },

  async minecraftMapVillager(slot: string, id: string): Promise<MinecraftVillagerCard> {
    const q = new URLSearchParams({ slot, id });
    const response = await request(`/api/minecraft/map/villager?${q}`);
    return (await response.json()) as MinecraftVillagerCard;
  },

  async minecraftMapSweep(slot: string): Promise<MinecraftSweep> {
    const response = await request(
      `/api/minecraft/map/structures/sweep?slot=${encodeURIComponent(slot)}`,
      { method: "POST" },
    );
    return (await response.json()) as MinecraftSweep;
  },

  async minecraftTimeline(
    slot: string,
    from: number,
    to: number,
    opts: TimelineOpts = {},
  ): Promise<MinecraftTimeline> {
    const q = timelineQuery(from, to, opts);
    q.set("slot", slot);
    return timelineBody(await request(`/api/minecraft/timeline?${q}`));
  },

  async minecraftMapShares(): Promise<MinecraftMapShare[]> {
    return (await request("/api/minecraft/shares")).json();
  },

  async minecraftMintMapShare(slot: string, xuid: string): Promise<MinecraftMapShareToken> {
    const response = await request("/api/minecraft/shares", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ slot, xuid }),
    });
    return response.json();
  },

  async minecraftRevokeMapShare(id: string): Promise<void> {
    await request(`/api/minecraft/shares/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  // The public map share: every read is keyed by the token, which picks the world.
  async mcShareView(token: string): Promise<MinecraftShareView> {
    return (await request(mcShareBase(token))).json();
  },

  async mcShareMapInfo(token: string, dim: MinecraftDim): Promise<MinecraftMapInfo> {
    return (await request(`${mcShareBase(token)}/map/info?${new URLSearchParams({ dim })}`)).json();
  },

  async mcShareMapPoint(
    token: string,
    dim: MinecraftDim,
    x: number,
    z: number,
  ): Promise<MinecraftMapPoint> {
    const q = new URLSearchParams({ dim, x: String(x), z: String(z) });
    return (await request(`${mcShareBase(token)}/map/point?${q}`)).json();
  },

  async mcShareMapPlayers(token: string): Promise<MinecraftMapPlayers> {
    return playersBody(await request(`${mcShareBase(token)}/map/players`));
  },

  async mcShareMapStructures(token: string, dim: MinecraftDim): Promise<MinecraftMapStructures> {
    const q = new URLSearchParams({ dim });
    return (await request(`${mcShareBase(token)}/map/structures?${q}`)).json();
  },

  async mcShareTimeline(
    token: string,
    from: number,
    to: number,
    opts: TimelineOpts = {},
  ): Promise<MinecraftTimeline> {
    const q = timelineQuery(from, to, opts);
    return timelineBody(await request(`${mcShareBase(token)}/timeline?${q}`));
  },

  async minecraftNewSeed(): Promise<string> {
    const response = await request("/api/minecraft/worlds/new-seed");
    return ((await response.json()) as { seed: string }).seed;
  },

  async minecraftLoadWorld(
    slot: string,
  ): Promise<{ loaded: boolean; detail?: string } | MinecraftAccepted> {
    const response = await request(`/api/minecraft/worlds/${slot}/load`, { method: "POST" });
    return (await response.json()) as { loaded: boolean; detail?: string } | MinecraftAccepted;
  },

  async minecraftCreateWorld(slot: string, body: MinecraftNewWorld): Promise<MinecraftSlot> {
    const response = await request(`/api/minecraft/worlds/${slot}/create`, jsonInit("POST", body));
    return (await response.json()) as MinecraftSlot;
  },

  async minecraftUpdateWorld(
    slot: string,
    body: Partial<Pick<MinecraftSlot, "gamemode" | "difficulty" | "cheats">> & { name?: string },
  ): Promise<MinecraftSlotUpdated> {
    const response = await request(`/api/minecraft/worlds/${slot}`, jsonInit("PATCH", body));
    return (await response.json()) as MinecraftSlotUpdated;
  },

  async minecraftResetWorld(
    slot: string,
    mode: MinecraftResetMode,
    seed?: string,
    wreck?: boolean,
  ): Promise<MinecraftSlot | MinecraftAccepted> {
    const response = await request(
      `/api/minecraft/worlds/${slot}/reset`,
      jsonInit("POST", { mode, seed: seed ?? null, ...(wreck === undefined ? {} : { wreck }) }),
    );
    return (await response.json()) as MinecraftSlot | MinecraftAccepted;
  },

  /** The raw .mcworld goes up as the body. XHR rather than fetch: only XHR reports upload
   *  progress, and a world can be hundreds of MB. It always settles — answered, refused,
   *  cut off, timed out or canceled through `signal` — so a caller's upload state can't
   *  stick. A cancel rejects with an AbortError. */
  minecraftImportWorld(
    slot: string,
    file: Blob,
    name: string,
    onProgress: (sent: number, total: number) => void,
    signal?: AbortSignal,
  ): Promise<MinecraftSlot | MinecraftAccepted> {
    const path = `/api/minecraft/worlds/${slot}/import?name=${encodeURIComponent(name)}`;
    if (MOCK_MODE)
      return mockUpload<MinecraftSlot | MinecraftAccepted>(path, file, onProgress, signal);
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      let settled = false;
      const fail = (err: Error) => {
        if (settled) return;
        settled = true;
        reject(err);
      };
      xhr.open("POST", path);
      xhr.withCredentials = true;
      xhr.setRequestHeader("Content-Type", "application/octet-stream");
      xhr.upload.onprogress = (event) => {
        onProgress(event.loaded, event.lengthComputable ? event.total : file.size);
      };
      xhr.onload = () => {
        let body: unknown = null;
        try {
          body = JSON.parse(xhr.responseText);
        } catch {
          // not JSON — the status line speaks for it below
        }
        const detail = (body as { detail?: unknown } | null)?.detail;
        if (xhr.status === 401) {
          unauthorizedHandler?.();
          fail(new ApiError(401, "Not authenticated"));
        } else if (xhr.status === 413) {
          // Cloudflare's tunnel turns down bodies over 100 MB before the box sees them.
          fail(new ApiError(413, "Over 100 MB only uploads at home on the Wi-Fi."));
        } else if (xhr.status < 200 || xhr.status >= 300) {
          fail(
            new ApiError(
              xhr.status,
              typeof detail === "string" && detail.trim()
                ? detail
                : `Request failed: ${xhr.status}`,
            ),
          );
        } else if (!settled) {
          settled = true;
          resolve(body as MinecraftSlot | MinecraftAccepted);
        }
      };
      xhr.onerror = () => fail(new ApiError(0, "the connection dropped during the upload"));
      xhr.ontimeout = () => fail(new ApiError(0, "the upload timed out"));
      xhr.onabort = () => fail(new DOMException("The upload was canceled.", "AbortError"));
      // Whatever ended it, the promise has settled by now.
      xhr.onloadend = () => fail(new ApiError(0, "the upload ended without an answer"));
      if (signal?.aborted) {
        fail(new DOMException("The upload was canceled.", "AbortError"));
        return;
      }
      signal?.addEventListener("abort", () => xhr.abort());
      xhr.send(file);
    });
  },

  async jshareItems(): Promise<ShareItem[]> {
    const response = await request("/api/jshare/items");
    return (await response.json()) as ShareItem[];
  },

  /** The raw file as the request body, over XHR for the same reason as a world import: only XHR reports upload
   *  progress, and a shared video can run to gigabytes. Settles on every ending, and a
   *  cancel through `signal` rejects with an AbortError. */
  jshareUpload(
    file: File,
    title: string,
    onProgress: (sent: number, total: number) => void,
    signal?: AbortSignal,
  ): Promise<ShareItem> {
    // The raw file is the body, so the box streams it straight to storage rather than parsing
    // a multipart form onto its own disk first.
    const query = new URLSearchParams({ filename: file.name || "file" });
    if (title.trim()) query.set("title", title.trim());
    const path = `/api/jshare/items?${query}`;
    if (MOCK_MODE) return mockUpload<ShareItem>(path, file, onProgress, signal);
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      let settled = false;
      const fail = (err: Error) => {
        if (settled) return;
        settled = true;
        reject(err);
      };
      xhr.open("POST", path);
      xhr.withCredentials = true;
      xhr.upload.onprogress = (event) => {
        onProgress(event.loaded, event.lengthComputable ? event.total : file.size);
      };
      xhr.onload = () => {
        let body: unknown = null;
        try {
          body = JSON.parse(xhr.responseText);
        } catch {
          // not JSON — the status line speaks for it below
        }
        const detail = (body as { detail?: unknown } | null)?.detail;
        const said = typeof detail === "string" && detail.trim() ? detail : null;
        if (xhr.status === 401) {
          unauthorizedHandler?.();
          fail(new ApiError(401, "Not authenticated"));
        } else if (xhr.status === 413) {
          // Two different ceilings answer 413: the box's own 4 GB cap, and Cloudflare's tunnel,
          // which turns down bodies over 100 MB with an HTML page before the box sees them.
          fail(
            new ApiError(
              413,
              said ?? "Too big to send from here — over 100 MB only uploads at home on the Wi-Fi.",
            ),
          );
        } else if (xhr.status === 507) {
          fail(new ApiError(507, "The box is out of room — free some space and try again."));
        } else if (xhr.status < 200 || xhr.status >= 300) {
          fail(new ApiError(xhr.status, said ?? `Request failed: ${xhr.status}`));
        } else if (!settled) {
          settled = true;
          resolve(body as ShareItem);
        }
      };
      xhr.onerror = () => fail(new ApiError(0, "the connection dropped during the upload"));
      xhr.ontimeout = () => fail(new ApiError(0, "the upload timed out"));
      xhr.onabort = () => fail(new DOMException("The upload was canceled.", "AbortError"));
      xhr.onloadend = () => fail(new ApiError(0, "the upload ended without an answer"));
      if (signal?.aborted) {
        fail(new DOMException("The upload was canceled.", "AbortError"));
        return;
      }
      signal?.addEventListener("abort", () => xhr.abort(), { once: true });
      xhr.send(file);
    });
  },

  /** One clip or photo as the raw request body, streamed to the box's storage. */
  cardsUpload(
    file: File,
    onProgress: (sent: number, total: number) => void,
    signal?: AbortSignal,
  ): Promise<CardUpload> {
    const type = file.type || "application/octet-stream";
    const path = `/api/cards/uploads?${new URLSearchParams({ media_type: type })}`;
    if (MOCK_MODE) return mockUpload<CardUpload>(path, file, onProgress, signal);
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      let settled = false;
      const fail = (err: Error) => {
        if (settled) return;
        settled = true;
        reject(err);
      };
      xhr.open("POST", path);
      xhr.withCredentials = true;
      xhr.setRequestHeader("Content-Type", type);
      xhr.upload.onprogress = (event) => {
        onProgress(event.loaded, event.lengthComputable ? event.total : file.size);
      };
      xhr.onload = () => {
        let body: unknown = null;
        try {
          body = JSON.parse(xhr.responseText);
        } catch {
          // not JSON — the status line speaks for it below
        }
        const detail = (body as { detail?: unknown } | null)?.detail;
        const said = typeof detail === "string" && detail.trim() ? detail : null;
        if (xhr.status === 401) {
          unauthorizedHandler?.();
          fail(new ApiError(401, "Not authenticated"));
        } else if (xhr.status === 413) {
          // The box's own cap says so in words; Cloudflare's 100 MB tunnel cap answers in HTML.
          fail(
            new ApiError(
              413,
              said ?? "Too big to send from here — over 100 MB only uploads at home on the Wi-Fi.",
            ),
          );
        } else if (xhr.status < 200 || xhr.status >= 300) {
          fail(new ApiError(xhr.status, said ?? `Request failed: ${xhr.status}`));
        } else if (!settled) {
          settled = true;
          resolve(body as CardUpload);
        }
      };
      xhr.onerror = () => fail(new ApiError(0, "the connection dropped during the upload"));
      xhr.ontimeout = () => fail(new ApiError(0, "the upload timed out"));
      xhr.onabort = () => fail(new DOMException("The upload was canceled.", "AbortError"));
      xhr.onloadend = () => fail(new ApiError(0, "the upload ended without an answer"));
      if (signal?.aborted) {
        fail(new DOMException("The upload was canceled.", "AbortError"));
        return;
      }
      signal?.addEventListener("abort", () => xhr.abort(), { once: true });
      xhr.send(file);
    });
  },

  async cardStacks(): Promise<CardStack[]> {
    const response = await request("/api/cards/stacks");
    return (await response.json()) as CardStack[];
  },

  /** A running scan's thinking as the box writes it, a delta per slice (REAL_STREAMING_PLAN S4). */
  async *cardStackLive(id: string, signal?: AbortSignal): AsyncGenerator<CardLiveEvent> {
    const response = await request(`/api/cards/stacks/${encodeURIComponent(id)}/live`, {
      ...(signal ? { signal } : {}),
    });
    if (!response.body) return;
    for await (const event of parseChatStream(response.body, { idleMs: LIVE_TURN_IDLE_MS })) {
      yield event as unknown as CardLiveEvent;
    }
  },

  async cardStack(id: string): Promise<CardStack> {
    const response = await request(`/api/cards/stacks/${encodeURIComponent(id)}`);
    return (await response.json()) as CardStack;
  },

  async cardStackCreate(
    uploads: { sha256: string; media_type: string }[],
    title = "",
  ): Promise<CardStack> {
    const response = await request("/api/cards/stacks", jsonInit("POST", { title, uploads }));
    return (await response.json()) as CardStack;
  },

  async cardStackRename(id: string, title: string): Promise<CardStack> {
    const response = await request(
      `/api/cards/stacks/${encodeURIComponent(id)}`,
      jsonInit("PATCH", { title }),
    );
    return (await response.json()) as CardStack;
  },

  async cardStackRescan(id: string): Promise<CardStack> {
    const response = await request(`/api/cards/stacks/${encodeURIComponent(id)}/scan`, {
      method: "POST",
    });
    return (await response.json()) as CardStack;
  },

  async cardAnswer(stackId: string, cardId: string, answer: CardAnswer): Promise<StackCard> {
    const response = await request(
      `/api/cards/stacks/${encodeURIComponent(stackId)}/cards/${encodeURIComponent(cardId)}`,
      jsonInit("PATCH", answer),
    );
    return (await response.json()) as StackCard;
  },

  async cardStackShare(id: string): Promise<CardStack> {
    const response = await request(`/api/cards/stacks/${encodeURIComponent(id)}/share`, {
      method: "POST",
    });
    return (await response.json()) as CardStack;
  },

  async puppets(drafts = false): Promise<PuppetList> {
    const response = await request(`/api/puppets${drafts ? "?drafts=true" : ""}`);
    return (await response.json()) as PuppetList;
  },

  async puppet(id: string): Promise<Puppet> {
    const response = await request(`/api/puppets/${encodeURIComponent(id)}`);
    return (await response.json()) as Puppet;
  },

  /** Start a drawing or a painting. `startFrom` changes that puppet: redrawn in words, or for a
   *  painted one, repainted, with `more.mouth` repainting one mouth and `more.area` (x1, y1,
   *  x2, y2 in the picture's 512 pixels) moving every mouth there. `more.photo` (base64) is a
   *  painting's starting picture. */
  async puppetGenerate(
    words: string,
    startFrom?: string,
    mode?: PuppetLook,
    more: {
      photo?: string;
      mouth?: string;
      area?: [number, number, number, number];
      framing?: "head" | "waist";
    } = {},
  ): Promise<PuppetJob> {
    const response = await request(
      "/api/puppets/generate",
      jsonInit("POST", {
        words,
        ...(startFrom ? { start_from: startFrom } : {}),
        ...(mode && mode !== "drawing" ? { mode } : {}),
        ...more,
      }),
    );
    return (await response.json()) as PuppetJob;
  },

  /** The last drawings since the box started, newest first. */
  async puppetJobs(): Promise<PuppetJob[]> {
    const response = await request("/api/puppets/jobs");
    return ((await response.json()) as { jobs: PuppetJob[] }).jobs;
  },

  /** Stop a drawing on the box (POST /api/puppets/jobs/{id}/stop): its model call or render
   *  is canceled and nothing is saved; returns the job, "stopped". */
  async puppetStop(jobId: string): Promise<PuppetJob> {
    const response = await request(`/api/puppets/jobs/${encodeURIComponent(jobId)}/stop`, {
      method: "POST",
    });
    return (await response.json()) as PuppetJob;
  },

  /** Describe a voice that fits the puppet (POST /api/puppets/{id}/voice/describe): a job
   *  whose live feed streams the description; `idea`, if given, steers it. */
  async puppetVoiceDescribe(id: string, idea = ""): Promise<PuppetJob> {
    const response = await request(
      `/api/puppets/${encodeURIComponent(id)}/voice/describe`,
      jsonInit("POST", idea ? { idea } : {}),
    );
    return (await response.json()) as PuppetJob;
  },

  /** Make the described voice and give it to the puppet (POST /api/puppets/{id}/voice/design):
   *  a job whose `puppet`, once done, carries its new voice. */
  async puppetVoiceDesign(id: string, description: string): Promise<PuppetJob> {
    const response = await request(
      `/api/puppets/${encodeURIComponent(id)}/voice/design`,
      jsonInit("POST", { description }),
    );
    return (await response.json()) as PuppetJob;
  },

  async puppetJob(jobId: string): Promise<PuppetJob> {
    const response = await request(`/api/puppets/jobs/${encodeURIComponent(jobId)}`);
    return (await response.json()) as PuppetJob;
  },

  /** A drawing's thinking as the model writes it (GET /api/puppets/jobs/{id}/live): a
   *  snapshot, each piece as it is written, then end. Runs until `signal` aborts, the stream
   *  ends, or it goes silent past chat's idle limit. */
  async *puppetJobLive(jobId: string, signal?: AbortSignal): AsyncGenerator<PuppetLiveEvent> {
    const response = await request(`/api/puppets/jobs/${encodeURIComponent(jobId)}/live`, {
      ...(signal ? { signal } : {}),
    });
    if (!response.body) return;
    for await (const event of parseChatStream(response.body, { idleMs: LIVE_TURN_IDLE_MS })) {
      yield event as unknown as PuppetLiveEvent;
    }
  },

  /** Save a change over the puppet it changes; the answer is that puppet, same id. */
  async puppetSave(id: string): Promise<Puppet> {
    const response = await request(`/api/puppets/${encodeURIComponent(id)}/save`, {
      method: "POST",
    });
    return (await response.json()) as Puppet;
  },

  async puppetUpdate(
    id: string,
    change: { name?: string; kept?: boolean; voice?: string; detach?: boolean },
  ): Promise<Puppet> {
    const response = await request(
      `/api/puppets/${encodeURIComponent(id)}`,
      jsonInit("PATCH", change),
    );
    return (await response.json()) as Puppet;
  },

  async puppetDelete(id: string): Promise<void> {
    await request(`/api/puppets/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  async puppetSay(id: string, text: string): Promise<PuppetSaid> {
    const response = await request(
      `/api/puppets/${encodeURIComponent(id)}/say`,
      jsonInit("POST", { text }),
    );
    return (await response.json()) as PuppetSaid;
  },

  /** Start a narrated reel of the stack on the box's video renderer. */
  async cardStackReel(id: string): Promise<CardStack> {
    const response = await request(`/api/cards/stacks/${encodeURIComponent(id)}/reel`, {
      method: "POST",
    });
    return (await response.json()) as CardStack;
  },

  async cardStackUnshare(id: string): Promise<CardStack> {
    const response = await request(`/api/cards/stacks/${encodeURIComponent(id)}/share`, {
      method: "DELETE",
    });
    return (await response.json()) as CardStack;
  },

  async cardStackAdd(
    id: string,
    uploads: { sha256: string; media_type: string }[],
  ): Promise<CardStack> {
    const response = await request(
      `/api/cards/stacks/${encodeURIComponent(id)}/add`,
      jsonInit("POST", { uploads }),
    );
    return (await response.json()) as CardStack;
  },

  async cardStackCombine(id: string, fromStackId: string): Promise<CardStack> {
    const response = await request(
      `/api/cards/stacks/${encodeURIComponent(id)}/combine`,
      jsonInit("POST", { from_stack_id: fromStackId }),
    );
    return (await response.json()) as CardStack;
  },

  async cardDelete(stackId: string, cardId: string): Promise<CardStack> {
    const response = await request(
      `/api/cards/stacks/${encodeURIComponent(stackId)}/cards/${encodeURIComponent(cardId)}`,
      { method: "DELETE" },
    );
    return (await response.json()) as CardStack;
  },

  async cardReread(
    stackId: string,
    cardId: string,
    upload?: { sha256: string; media_type: string },
  ): Promise<StackCard> {
    const response = await request(
      `/api/cards/stacks/${encodeURIComponent(stackId)}/cards/${encodeURIComponent(cardId)}/reread`,
      jsonInit("POST", upload ? { upload } : {}),
    );
    return (await response.json()) as StackCard;
  },

  async cardStackDelete(id: string): Promise<void> {
    await request(`/api/cards/stacks/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  async jshareRename(id: string, title: string): Promise<ShareItem> {
    const response = await request(
      `/api/jshare/items/${encodeURIComponent(id)}`,
      jsonInit("PATCH", { title }),
    );
    return (await response.json()) as ShareItem;
  },

  async jshareDelete(id: string): Promise<void> {
    await request(`/api/jshare/items/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  async jshareLinks(): Promise<SharedLinks> {
    const response = await request("/api/jshare/links");
    return (await response.json()) as SharedLinks;
  },

  async jshareRevokeLink(kind: SharedLinkKind, id: string): Promise<void> {
    await request(`/api/jshare/links/${kind}/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  async minecraftRules(slot: string): Promise<MinecraftRules> {
    const response = await request(`/api/minecraft/worlds/${slot}/rules`);
    return (await response.json()) as MinecraftRules;
  },

  async minecraftSetRules(
    slot: string,
    set: Record<string, MinecraftRuleValue>,
  ): Promise<MinecraftRules> {
    const response = await request(`/api/minecraft/worlds/${slot}/rules`, jsonInit("PUT", { set }));
    return (await response.json()) as MinecraftRules;
  },

  async minecraftSetPowerPack(slot: string, on: boolean): Promise<MinecraftPowerPackResult> {
    const response = await request(
      `/api/minecraft/worlds/${slot}/power-pack`,
      jsonInit("PUT", { on }),
    );
    return (await response.json()) as MinecraftPowerPackResult;
  },

  async minecraftSetTransport(slot: string, on: boolean): Promise<MinecraftPowerPackResult> {
    const response = await request(
      `/api/minecraft/worlds/${slot}/power-pack-transport`,
      jsonInit("PUT", { on }),
    );
    return (await response.json()) as MinecraftPowerPackResult;
  },

  async minecraftBackups(slot?: string): Promise<MinecraftBackup[]> {
    const query = slot ? `?slot=${encodeURIComponent(slot)}` : "";
    const response = await request(`/api/minecraft/backups${query}`);
    const body = (await response.json()) as { snapshots?: MinecraftBackup[] };
    return Array.isArray(body?.snapshots) ? body.snapshots : [];
  },

  async minecraftBackUp(
    slot: string,
    label: string,
  ): Promise<{ name: string; bytes: number; files: number }> {
    const response = await request("/api/minecraft/backups", jsonInit("POST", { label, slot }));
    return (await response.json()) as { name: string; bytes: number; files: number };
  },

  async minecraftPinBackup(name: string, pinned: boolean): Promise<void> {
    await request(
      `/api/minecraft/backups/${encodeURIComponent(name)}/pin`,
      jsonInit("POST", { pinned }),
    );
  },

  async minecraftDeleteBackup(name: string): Promise<void> {
    await request(`/api/minecraft/backups/${encodeURIComponent(name)}`, { method: "DELETE" });
  },

  async minecraftRestoreBackup(
    name: string,
    slot: string,
  ): Promise<MinecraftSlot | MinecraftAccepted> {
    const response = await request(
      `/api/minecraft/backups/${encodeURIComponent(name)}/restore`,
      jsonInit("POST", { slot }),
    );
    return (await response.json()) as MinecraftSlot | MinecraftAccepted;
  },

  async minecraftAllowlist(): Promise<MinecraftAllowlist> {
    const response = await request("/api/minecraft/allowlist");
    const body = (await response.json()) as MinecraftAllowlist;
    if (!body || !Array.isArray(body.players)) {
      throw new ApiError(502, "Unexpected response from the allowlist.");
    }
    return body;
  },

  async minecraftChangeAllowlist(body: {
    add?: string;
    remove?: string;
    enabled?: boolean;
  }): Promise<MinecraftAllowlist> {
    const response = await request("/api/minecraft/allowlist", jsonInit("POST", body));
    return (await response.json()) as MinecraftAllowlist;
  },

  async minecraftServerSettings(): Promise<MinecraftServerSettings> {
    const response = await request("/api/minecraft/server-settings");
    return (await response.json()) as MinecraftServerSettings;
  },

  async minecraftSaveServerSettings(body: {
    server_name?: string;
    max_players?: number;
    view_distance?: number;
  }): Promise<MinecraftServerSettings> {
    const response = await request("/api/minecraft/server-settings", jsonInit("PUT", body));
    return (await response.json()) as MinecraftServerSettings;
  },

  async opsLogs(service: string, tail: number): Promise<string> {
    const response = await request(`/api/ops/logs/${encodeURIComponent(service)}?tail=${tail}`);
    return await response.text();
  },

  // EventSource cannot surface a 401, so a dead stream only shows as a
  // connection error in the viewer rather than forcing logout. In mock mode
  // the stream simply errors — log-following is out of mock scope.
  opsLogStream(service: string): EventSource {
    return new EventSource(`/api/ops/logs/${encodeURIComponent(service)}/stream`);
  },

  /** One host-vitals reading. The top bar's PROBE: because EventSource cannot see a
   *  status code, this is how the meter learns whether this principal may read host
   *  telemetry at all — a family member gets the 403 here, once, instead of an
   *  EventSource retrying against it forever. */
  async opsVitals(): Promise<HostVitals> {
    const response = await request("/api/ops/vitals");
    return (await response.json()) as HostVitals;
  },

  /** The 1 Hz host-vitals stream behind the top bar's GPU trace. Open only after
   *  `opsVitals` has succeeded. Errors (and retries) in mock mode — like the log
   *  stream, live host telemetry is out of mock scope. */
  opsVitalsStream(): EventSource {
    return new EventSource("/api/ops/vitals/stream");
  },

  /** The runs in flight right now, with the call each was set up with, for the vitals
   *  detail roster. Polled while that surface is open and in the foreground. */
  /** The roster. `seconds` widens it from "running right now" (0) to "ran inside this
   *  window", so the list matches the range the graph is showing. */
  async opsTurns(seconds = 0): Promise<LiveTurns> {
    const response = await request(`/api/ops/turns?seconds=${seconds}`);
    return (await response.json()) as LiveTurns;
  },

  /** Report what the BROWSER saw of the vitals stream, so it can be read back through the
   *  debug token. Best-effort by contract — a diagnostic that breaks the screen it is
   *  diagnosing is worse than no diagnostic. */
  async opsReportClientVitals(report: Record<string, unknown>): Promise<void> {
    await request("/api/ops/client-vitals", jsonInit("POST", report));
  },

  /** The GPU load already recorded server-side, so the detail graph opens with a past
   *  instead of filling from empty after a reload. */
  async opsVitalsHistory(seconds: number): Promise<VitalsHistorySample[]> {
    const response = await request(`/api/ops/vitals/history?seconds=${seconds}`);
    return ((await response.json()) as { samples: VitalsHistorySample[] }).samples;
  },

  /** What the box was DOING across the window the graph is showing — model loads, the
   *  evictions that made room for them, image renders. The half of the vitals surface that
   *  explains a pinned GPU with an empty roster. */
  async opsVitalsEvents(seconds: number): Promise<BoxEvent[]> {
    const response = await request(`/api/ops/vitals/events?seconds=${seconds}`);
    return ((await response.json()) as { events: BoxEvent[] }).events;
  },

  /** Every model call overlapping the window, from every caller, grouped by what it was
   *  for, each with its tokens and speeds. */
  async opsVitalsCalls(seconds: number): Promise<ModelCalls> {
    const response = await request(`/api/ops/vitals/calls?seconds=${seconds}`);
    return (await response.json()) as ModelCalls;
  },

  /** The GPU history the box keeps, for the part of the graph the browser's own ring does
   *  not hold: `points` columns ending at `untilMs` (box clock), or now. */
  async opsVitalsRangeHistory(
    seconds: number,
    points?: number,
    untilMs?: number | null,
  ): Promise<VitalsRangeHistory> {
    const response = await request(
      `/api/ops/vitals/history?seconds=${seconds}${windowQuery(points, untilMs, "points")}`,
    );
    return (await response.json()) as VitalsRangeHistory;
  },

  /** Which feature held the box's models when, bucketed across the window. */
  async opsVitalsAttribution(
    seconds: number,
    buckets: number,
    untilMs?: number | null,
  ): Promise<CallAttribution> {
    const response = await request(
      `/api/ops/vitals/attribution?seconds=${seconds}${windowQuery(buckets, untilMs, "buckets")}`,
    );
    return (await response.json()) as CallAttribution;
  },

  /** Prefill and decode speed per model across the window. */
  async opsVitalsSpeed(
    seconds: number,
    buckets: number,
    untilMs?: number | null,
  ): Promise<CallSpeed> {
    const response = await request(
      `/api/ops/vitals/speed?seconds=${seconds}${windowQuery(buckets, untilMs, "buckets")}`,
    );
    return (await response.json()) as CallSpeed;
  },

  /** One turn's calls with what it was asked, thought, called and answered. */
  /** What every running call is writing, as the model writes it (GET
   * /api/ops/vitals/calls/live): a `delta` per slice and `end` once a call settles. Calls
   * inside a firewalled chat are never sent. Ends when `signal` aborts or the stream drops. */
  async *opsVitalsCallsLive(signal?: AbortSignal): AsyncGenerator<CallLiveFrame> {
    const response = await request("/api/ops/vitals/calls/live", {
      ...(signal ? { signal } : {}),
    });
    if (!response.body) return;
    for await (const event of parseChatStream(response.body, { idleMs: LIVE_TURN_IDLE_MS })) {
      const e = event as unknown as Partial<CallLiveFrame>;
      if (
        (e.type === "delta" || e.type === "end") &&
        typeof e.call === "string" &&
        typeof e.offset === "number" &&
        typeof e.text === "string"
      ) {
        yield { type: e.type, call: e.call, turn: e.turn ?? "", offset: e.offset, text: e.text };
      }
    }
  },

  async opsVitalsTurn(turn: string): Promise<TurnPeek> {
    const response = await request(`/api/ops/vitals/turns/${encodeURIComponent(turn)}`);
    return (await response.json()) as TurnPeek;
  },

  /** One call's output over its own duration, for its speed graph. */
  async opsVitalsCallTrace(id: string): Promise<CallTrace> {
    const response = await request(`/api/ops/vitals/calls/${encodeURIComponent(id)}/trace`);
    return (await response.json()) as CallTrace;
  },

  /** One turn's step trail and raw output, for the vitals detail's level 2. Polled
   *  while that level is open so a streaming answer grows on screen. */
  async opsTurnDetail(runId: string): Promise<TurnDetail> {
    const response = await request(`/api/ops/turns/${encodeURIComponent(runId)}`);
    return (await response.json()) as TurnDetail;
  },

  // ===== The workflow run log — the Ops "Runs" surface (owner-only) =====

  // The run log, filtered server-side so the surface reaches past the recency window
  // (picking "Agent" fetches the last N agent turns from history, not just whatever
  // survived the reconcile noise in the recent 50).
  async runs(params: RunListParams = {}): Promise<RunSummary[]> {
    const q = new URLSearchParams();
    for (const kind of params.kinds ?? []) q.append("kinds", kind);
    if (params.excludeSweeps) q.set("exclude_sweeps", "true");
    if (params.since) q.set("since", params.since);
    if (params.limit !== undefined) q.set("limit", String(params.limit));
    const qs = q.toString();
    const response = await request(`/api/runs${qs ? `?${qs}` : ""}`);
    return (await response.json()) as RunSummary[];
  },

  async run(id: string): Promise<RunDetail> {
    const response = await request(`/api/runs/${encodeURIComponent(id)}`);
    return (await response.json()) as RunDetail;
  },

  // The tile + chip-count aggregates (over the whole log, not the fetched page), so
  // the tiles stay honest while the list is filtered. `since`/`excludeSweeps` scope
  // the per-kind counts to match the active filters.
  async runsStats(params: { excludeSweeps?: boolean; since?: string } = {}): Promise<RunStats> {
    const q = new URLSearchParams();
    if (params.excludeSweeps) q.set("exclude_sweeps", "true");
    if (params.since) q.set("since", params.since);
    const qs = q.toString();
    const response = await request(`/api/runs/stats${qs ? `?${qs}` : ""}`);
    return (await response.json()) as RunStats;
  },

  // The job-queue backlog (status='queued' in app.jobs) for the "jobs queued" tile.
  async queueDepth(): Promise<number> {
    const response = await request("/api/runs/queue-depth");
    return ((await response.json()) as { queued: number }).queued;
  },

  // The manual/sweep triggers for the dashboard's sweep-control row (sibling
  // Track B). Best-effort: the surface treats a missing endpoint as "no sweeps"
  // and simply hides the row, so it never blocks the run log.
  async sweepTriggers(): Promise<SweepTrigger[]> {
    const response = await request("/api/ops/triggers");
    return (await response.json()) as SweepTrigger[];
  },

  // Fire a manual/sweep trigger's pipeline immediately (sibling Track B's
  // endpoint). Idempotent on the server; the new run shows up in `runs()`.
  async runTrigger(triggerId: string): Promise<void> {
    await request(`/api/ops/triggers/${encodeURIComponent(triggerId)}/run`, { method: "POST" });
  },

  // ===== The Research Library (owner browse over jerv's external corpus) =====
  // Reports key on their uuid; videos key on video_id (delete resolves the row id
  // server-side). Search returns `degraded` when the embed container is down (keyword-only).

  async researchReports(limit = 50): Promise<ReportListResponse> {
    const response = await request(`/api/research-library/reports?limit=${limit}`);
    return (await response.json()) as ReportListResponse;
  },

  async searchResearchReports(query: string, limit = 30): Promise<ReportSearchResponse> {
    const q = new URLSearchParams({ q: query, limit: String(limit) });
    const response = await request(`/api/research-library/reports/search?${q}`);
    return (await response.json()) as ReportSearchResponse;
  },

  async researchReport(id: string): Promise<ReportDetail> {
    const response = await request(`/api/research-library/reports/${encodeURIComponent(id)}`);
    return (await response.json()) as ReportDetail;
  },

  async deleteResearchReport(id: string): Promise<void> {
    await request(`/api/research-library/reports/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  /** Keep a report forever — clear its expiry so the nightly sweep won't reap it. */
  async keepResearchReport(id: string): Promise<void> {
    await request(`/api/research-library/reports/${encodeURIComponent(id)}/keep`, {
      method: "POST",
    });
  },

  /** Set the owner-chosen display title, overriding the LLM-generated heading. */
  async renameResearchReport(id: string, title: string): Promise<void> {
    await request(
      `/api/research-library/reports/${encodeURIComponent(id)}`,
      jsonInit("PATCH", { title }),
    );
  },

  // ----- public report share links (owner mint/list/revoke; anyone reads at /share/<token>) -----

  /** Mint a public, revocable, no-expiry link to one report OR one folder (owner only). The
   * secret is returned ONCE. `library_warning` flags a report drawn from private notes. */
  async mintReportShare(target: {
    target_kind: "report" | "group";
    report_id?: string;
    group_id?: string;
  }): Promise<MintedShare> {
    const response = await request("/api/research-library/shares", jsonInit("POST", target));
    return (await response.json()) as MintedShare;
  },

  /** The owner's live share links — metadata + usage, no secrets. */
  async researchShares(): Promise<ShareLinkView[]> {
    return (await (await request("/api/research-library/shares")).json()) as ShareLinkView[];
  },

  /** Revoke a share link (owner only). A 404 (already gone) is swallowed by the reload. */
  async revokeReportShare(id: string): Promise<void> {
    await request(`/api/research-library/shares/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  /** PUBLIC: resolve a share token to its report or folder index. 404 (ApiError) when the
   * link is unknown or revoked. No login — used by the shell-less ResearchShareApp. */
  async researchShareView(token: string): Promise<ShareView> {
    return (await (
      await request(`/api/research-share/${encodeURIComponent(token)}`)
    ).json()) as ShareView;
  },

  /** PUBLIC: one report within a share (a folder member, or the report link's target). */
  async researchShareReport(token: string, reportId: string): Promise<ReportDetail> {
    const path = `/api/research-share/${encodeURIComponent(token)}/reports/${encodeURIComponent(reportId)}`;
    return (await (await request(path)).json()) as ReportDetail;
  },

  // ----- report folders (owner-named buckets on the Reports tab; mirrors task groups) -----

  async researchReportGroups(): Promise<ReportGroup[]> {
    const response = await request("/api/research-library/report-groups");
    return (await response.json()) as ReportGroup[];
  },

  async createReportGroup(name: string): Promise<ReportGroup> {
    const response = await request(
      "/api/research-library/report-groups",
      jsonInit("POST", { name }),
    );
    return (await response.json()) as ReportGroup;
  },

  async renameReportGroup(id: string, name: string): Promise<ReportGroup> {
    const response = await request(
      `/api/research-library/report-groups/${encodeURIComponent(id)}`,
      jsonInit("PATCH", { name }),
    );
    return (await response.json()) as ReportGroup;
  },

  async deleteReportGroup(id: string): Promise<void> {
    await request(`/api/research-library/report-groups/${encodeURIComponent(id)}`, {
      method: "DELETE",
    });
  },

  // File a report into a folder (null = the trailing "Ungrouped" section).
  async moveReport(reportId: string, groupId: string | null): Promise<void> {
    await request(
      `/api/research-library/reports/${encodeURIComponent(reportId)}/group`,
      jsonInit("PATCH", { group_id: groupId }),
    );
  },

  async researchVideos(limit = 50): Promise<VideoListResponse> {
    const response = await request(`/api/research-library/videos?limit=${limit}`);
    return (await response.json()) as VideoListResponse;
  },

  async searchResearchVideos(query: string, limit = 30): Promise<VideoSearchResponse> {
    const q = new URLSearchParams({ q: query, limit: String(limit) });
    const response = await request(`/api/research-library/videos/search?${q}`);
    return (await response.json()) as VideoSearchResponse;
  },

  async researchVideo(videoId: string): Promise<VideoDetail> {
    const response = await request(`/api/research-library/videos/${encodeURIComponent(videoId)}`);
    return (await response.json()) as VideoDetail;
  },

  async deleteResearchVideo(videoId: string): Promise<void> {
    await request(`/api/research-library/videos/${encodeURIComponent(videoId)}`, {
      method: "DELETE",
    });
  },

  // ===== The Automations operator surface (the Ops "Workflow" screen) =====

  // The grouped "when -> do" cards + the action Catalog, from live engine config.
  async automations(): Promise<AutomationsResponse> {
    const response = await request("/api/ops/automations");
    return (await response.json()) as AutomationsResponse;
  },

  // Enable/disable a trigger (the emergency-stop / re-arm). Owner-only mutation.
  async setTriggerEnabled(triggerId: string, enabled: boolean): Promise<void> {
    await request(
      `/api/ops/triggers/${encodeURIComponent(triggerId)}`,
      jsonInit("PATCH", { enabled }),
    );
  },

  // Enable/disable a schedule (stops the tick from firing it). Owner-only mutation.
  async setScheduleEnabled(scheduleId: string, enabled: boolean): Promise<void> {
    await request(
      `/api/ops/schedules/${encodeURIComponent(scheduleId)}`,
      jsonInit("PATCH", { enabled }),
    );
  },

  // Replace a schedule's timing spec (day/time/repeat, like a task). The server
  // recomputes next_run_at from the spec. Owner-only mutation.
  async updateSchedule(scheduleId: string, body: ScheduleInput): Promise<void> {
    await request(`/api/ops/schedules/${encodeURIComponent(scheduleId)}`, jsonInit("PUT", body));
  },

  // ===== Tasks (the launcher's Tasks surface) =====

  async tasks(): Promise<Task[]> {
    const response = await request("/api/tasks");
    return (await response.json()) as Task[];
  },

  async createTask(body: TaskInput): Promise<Task> {
    const response = await request("/api/tasks", jsonInit("POST", body));
    return (await response.json()) as Task;
  },

  // The task editor's "say it": the owner's words for a trigger, read into pieces to check.
  async ruleFromWords(words: string): Promise<RuleDraft> {
    const response = await request("/api/tasks/rule-from-words", jsonInit("POST", { words }));
    return (await response.json()) as RuleDraft;
  },

  async replaceTask(id: string, body: TaskInput): Promise<Task> {
    const response = await request(`/api/tasks/${encodeURIComponent(id)}`, jsonInit("PUT", body));
    return (await response.json()) as Task;
  },

  // The optimistic enable/disable toggle on a card.
  async setTaskEnabled(id: string, enabled: boolean): Promise<Task> {
    const response = await request(
      `/api/tasks/${encodeURIComponent(id)}`,
      jsonInit("PATCH", { enabled }),
    );
    return (await response.json()) as Task;
  },

  async deleteTask(id: string): Promise<void> {
    await request(`/api/tasks/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  // Run a task now (synchronous on the server); returns the finished run.
  async runTask(id: string): Promise<TaskRun> {
    const response = await request(`/api/tasks/${encodeURIComponent(id)}/run`, { method: "POST" });
    return (await response.json()) as TaskRun;
  },

  // Stop the task's in-flight run (scheduled or manual); 409 when none is running.
  async stopTask(id: string): Promise<void> {
    await request(`/api/tasks/${encodeURIComponent(id)}/stop`, { method: "POST" });
  },

  // Generate a new shared secret for a radio command and show it ONCE — this is both
  // "set up the sender" and "revoke the old one" (docs/plans/APRS_CONTROL_PLAN.md P4).
  async rotateCommandKey(id: string): Promise<CommandKey> {
    const response = await request(`/api/tasks/${encodeURIComponent(id)}/command-key`, {
      method: "POST",
    });
    return (await response.json()) as CommandKey;
  },

  // Clear a lockout without touching the key: most lockouts are a mis-keyed digit, and
  // making the owner re-key their truck for one is how a safety feature gets switched off.
  async unlockCommand(id: string): Promise<Task> {
    const response = await request(`/api/tasks/${encodeURIComponent(id)}/command-unlock`, {
      method: "POST",
    });
    return (await response.json()) as Task;
  },

  async taskRuns(id: string): Promise<TaskRun[]> {
    const response = await request(`/api/tasks/${encodeURIComponent(id)}/runs`);
    return (await response.json()) as TaskRun[];
  },

  // ----- task attachments (TASK_ATTACHMENTS_PLAN.md) -----

  async taskAttachments(taskId: string): Promise<TaskAttachment[]> {
    const response = await request(`/api/tasks/${encodeURIComponent(taskId)}/attachments`);
    return (await response.json()) as TaskAttachment[];
  },

  uploadTaskAttachment(
    taskId: string,
    file: File,
    onProgress: (sent: number, total: number) => void,
  ): Promise<TaskAttachment> {
    return uploadWithProgress<TaskAttachment>(
      "POST",
      `/api/tasks/${encodeURIComponent(taskId)}/attachments`,
      file,
      onProgress,
      {
        tooBig: "Too big: a task takes files up to 512 MB.",
        badType: "A task can't hold that kind of file.",
      },
    );
  },

  replaceTaskAttachmentFile(
    taskId: string,
    attachmentId: string,
    file: File,
    onProgress: (sent: number, total: number) => void,
  ): Promise<TaskAttachment> {
    return uploadWithProgress<TaskAttachment>(
      "PUT",
      taskAttachmentFileUrl(taskId, attachmentId),
      file,
      onProgress,
      {
        tooBig: "Too big: a task takes files up to 512 MB.",
        badType: "A task can't hold that kind of file.",
      },
    );
  },

  async attachFromArtifacts(taskId: string, items: AttachPick[]): Promise<AttachPickResult> {
    const response = await request(
      `/api/tasks/${encodeURIComponent(taskId)}/attachments/from-artifacts`,
      jsonInit("POST", { items }),
    );
    return (await response.json()) as AttachPickResult;
  },

  async updateTaskAttachment(
    taskId: string,
    attachmentId: string,
    patch: { name?: string; note?: string; read_at_start?: boolean },
  ): Promise<TaskAttachment> {
    const response = await request(
      `/api/tasks/${encodeURIComponent(taskId)}/attachments/${encodeURIComponent(attachmentId)}`,
      jsonInit("PATCH", patch),
    );
    return (await response.json()) as TaskAttachment;
  },

  async removeTaskAttachment(taskId: string, attachmentId: string): Promise<void> {
    await request(
      `/api/tasks/${encodeURIComponent(taskId)}/attachments/${encodeURIComponent(attachmentId)}`,
      { method: "DELETE" },
    );
  },

  /** A PDF attachment's layout, for the viewer to hold each page's shape before it loads. */
  async chatAttachmentPdfLayout(id: string): Promise<PdfLayout> {
    if (MOCK_MODE) return { pages: 1, sizes: [[612, 792]] };
    const response = await request(`/api/chat-attachments/${encodeURIComponent(id)}/pdf`);
    return (await response.json()) as PdfLayout;
  },

  /** The task that ran this chat, or null for a chat no task's run opened. */
  async chatTask(sessionId: string): Promise<ChatTask | null> {
    try {
      const response = await request(`/api/sessions/${encodeURIComponent(sessionId)}/task`);
      return (await response.json()) as ChatTask;
    } catch {
      return null;
    }
  },

  /** Copy one of a run's artifacts into the task that ran it. */
  async addToTask(sessionId: string, key: string): Promise<TaskAttachment> {
    const response = await request(`/api/sessions/${encodeURIComponent(sessionId)}/add-to-task`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ key }),
    });
    return (await response.json()) as TaskAttachment;
  },

  async taskAttachable(
    taskId: string,
    from: "runs" | "kept" | "chat",
    chatId?: string,
  ): Promise<AttachableGroup[]> {
    const q = new URLSearchParams({ from });
    if (chatId) q.set("chat", chatId);
    const response = await request(
      `/api/tasks/${encodeURIComponent(taskId)}/attachable?${q.toString()}`,
    );
    return (await response.json()) as AttachableGroup[];
  },

  // ----- task groups (Direction B: chips + move sheet) -----

  async taskGroups(): Promise<TaskGroup[]> {
    const response = await request("/api/task-groups");
    return (await response.json()) as TaskGroup[];
  },

  async createTaskGroup(name: string): Promise<TaskGroup> {
    const response = await request("/api/task-groups", jsonInit("POST", { name }));
    return (await response.json()) as TaskGroup;
  },

  async renameTaskGroup(id: string, name: string): Promise<TaskGroup> {
    const response = await request(
      `/api/task-groups/${encodeURIComponent(id)}`,
      jsonInit("PATCH", { name }),
    );
    return (await response.json()) as TaskGroup;
  },

  async deleteTaskGroup(id: string): Promise<void> {
    await request(`/api/task-groups/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  // Set the authoritative membership + order for one bucket's list. `groupId` null is
  // the Ungrouped bucket; `taskIds` is its full ordered id list (a drag reorders, a
  // "Move to…" appends the moved id to the destination). Returns the moved tasks.
  async reorderTasks(groupId: string | null, taskIds: string[]): Promise<Task[]> {
    const response = await request(
      "/api/tasks/reorder",
      jsonInit("POST", { group_id: groupId, task_ids: taskIds }),
    );
    return (await response.json()) as Task[];
  },

  // ===== Phase 4: the agent — sessions + Full Brain chat (docs/reference/ASSISTANT.md) =====

  async listSessions(): Promise<AgentSession[]> {
    const response = await request("/api/sessions");
    return (await response.json()) as AgentSession[];
  },

  /** One chat, shaped as the list shows it; null when there is no such chat. A notification's
   * tap opens from this, not from the whole list, which takes seconds once chats number in the
   * thousands. */
  async getSession(id: string): Promise<AgentSession | null> {
    try {
      const response = await request(`/api/sessions/${encodeURIComponent(id)}`);
      return (await response.json()) as AgentSession;
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) return null;
      throw e;
    }
  },

  async createSession(body: SessionCreate): Promise<AgentSession> {
    const response = await request("/api/sessions", jsonInit("POST", body));
    return (await response.json()) as AgentSession;
  },

  // Stage one file for a chat turn (multipart). The server runs the allowlist
  // (415 on a rejected type) and returns the row the bubble chips against; the
  // id then rides the next /api/chat send as attachment_ids.
  async uploadChatAttachment(sessionId: string, file: File): Promise<ChatAttachment> {
    const form = new FormData();
    form.append("file", file, file.name);
    const response = await request(`/api/sessions/${encodeURIComponent(sessionId)}/attachments`, {
      method: "POST",
      body: form,
    });
    return (await response.json()) as ChatAttachment;
  },

  /** Put a file on a chat's Artifacts shelf without sending it: jerv's next turn is told its
   *  name, never its contents. Sent with progress, since a video to cast may be large. */
  shelveChatFile(
    sessionId: string,
    file: File,
    onProgress: (sent: number, total: number) => void,
  ): Promise<ChatAttachment> {
    return uploadWithProgress<ChatAttachment>(
      "POST",
      `/api/sessions/${encodeURIComponent(sessionId)}/shelf`,
      file,
      onProgress,
      {
        tooBig: "Too big: the shelf takes up to 512 MB, and 100 MB away from home.",
        badType: "The shelf can't hold that kind of file.",
      },
    );
  },

  /** The files shelved in a chat since its last turn: no message holds them yet. */
  async pendingShelf(sessionId: string): Promise<ChatAttachment[]> {
    const response = await request(`/api/sessions/${encodeURIComponent(sessionId)}/shelf`);
    return (await response.json()) as ChatAttachment[];
  },

  // Whether the model serving agent.turn can accept images — gates the chat
  // attach affordance (hidden, with a hint, when vision is off).
  async getChatCapabilities(): Promise<{
    supports_vision: boolean;
    can_analyze_images: boolean;
    context_window: number;
  }> {
    const response = await request("/api/chat/capabilities");
    return (await response.json()) as {
      supports_vision: boolean;
      can_analyze_images: boolean;
      context_window: number;
    };
  },

  /** The composer's Context sheet: the chat's model, every session of its shared KV pool with
   * live fill, and the streams that ran on it. Each part is null when its source is down or
   * the route has no pool. */
  async sessionContext(sessionId: string): Promise<SessionContextView> {
    const response = await request(`/api/sessions/${encodeURIComponent(sessionId)}/context`);
    return (await response.json()) as SessionContextView;
  },

  /** What one Gufo model keeps of starting prompts on the SSD, and the SSD's writes per day. */
  async promptDisk(modelId: string): Promise<PromptDisk> {
    const response = await request(
      `/api/settings/llm/local-models/${encodeURIComponent(modelId)}/prompt-disk`,
    );
    return (await response.json()) as PromptDisk;
  },

  /** The names, notes and Final / Source marks on this chat's artifacts, keyed as the shelf keys
   * them (`agent/artifacts.ts`). Jerv sets them too (`name_artifact`). */
  async listArtifactLabels(sessionId: string): Promise<ArtifactLabel[]> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/artifact-labels`;
    return (await (await request(path)).json()) as ArtifactLabel[];
  },

  /** What deleting this chat would do: artifacts moved to Kept, and the pictures, tracks and
   * videos it made that go with it. */
  async deletePreview(sessionId: string): Promise<DeletePreview> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/delete-preview`;
    return (await (await request(path)).json()) as DeletePreview;
  },

  /** The Kept shelf: what was tagged Keep in chats since deleted. */
  async keptArtifacts(): Promise<KeptArtifact[]> {
    return (await (await request("/api/kept")).json()) as KeptArtifact[];
  },

  async removeKept(id: string): Promise<void> {
    await request(`/api/kept/${encodeURIComponent(id)}`, { method: "DELETE" });
    void forgetCached(`/api/kept/${encodeURIComponent(id)}`);
  },

  /** Set the fields given on one artifact's label; the rest keep their value. A label
   * cleared of everything comes back empty and is gone. */
  async setArtifactLabel(
    sessionId: string,
    change: { key: string } & ArtifactLabelChange,
  ): Promise<ArtifactLabel> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/artifact-labels`;
    return (await (await request(path, jsonInit("PUT", change))).json()) as ArtifactLabel;
  },

  /** This chat's pending reminders, soonest first. */
  async listReminders(sessionId: string): Promise<ChatReminder[]> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/reminders`;
    return (await (await request(path)).json()) as ChatReminder[];
  },

  /** Push a pending reminder `minutes` later (from now, when it is already due). */
  async snoozeReminder(sessionId: string, id: string, minutes = 5): Promise<ChatReminder> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/reminders/${encodeURIComponent(id)}/snooze`;
    return (await (await request(path, jsonInit("POST", { minutes }))).json()) as ChatReminder;
  },

  /** Set a reminder to go off at a new time (the strip's edit sheet). */
  async moveReminder(sessionId: string, id: string, fireAt: string): Promise<ChatReminder> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/reminders/${encodeURIComponent(id)}`;
    return (await (
      await request(path, jsonInit("PATCH", { fire_at: fireAt }))
    ).json()) as ChatReminder;
  },

  /** Take back a reminder before its turn runs. */
  async cancelReminder(sessionId: string, id: string): Promise<void> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/reminders/${encodeURIComponent(id)}`;
    await request(path, { method: "DELETE" });
  },

  /** This chat's open future tasks, asks included, soonest first (its Settings tab). */
  async listFutureTasks(sessionId: string): Promise<ChatReminder[]> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/reminders?kind=task`;
    return (await (await request(path)).json()) as ChatReminder[];
  },

  /** One future task as it stands now, for its card in the chat. */
  async futureTask(sessionId: string, id: string): Promise<FutureTaskState> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/future-tasks/${encodeURIComponent(id)}`;
    return (await (await request(path)).json()) as FutureTaskState;
  },

  /** The ask card's Schedule it, or with `fireAt` (offset included) Pick another time. */
  async approveFutureTask(
    sessionId: string,
    id: string,
    fireAt?: string,
  ): Promise<FutureTaskState> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/future-tasks/${encodeURIComponent(id)}/approve`;
    const body = fireAt ? { fire_at: fireAt } : {};
    return (await (await request(path, jsonInit("POST", body))).json()) as FutureTaskState;
  },

  /** The ask card's Don't. */
  async declineFutureTask(sessionId: string, id: string): Promise<FutureTaskState> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/future-tasks/${encodeURIComponent(id)}/decline`;
    return (await (await request(path, { method: "POST" })).json()) as FutureTaskState;
  },

  /** A widget as it stands now, for its approval card. */
  async widget(sessionId: string, id: string): Promise<WidgetState> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/widgets/${encodeURIComponent(id)}`;
    return (await (await request(path)).json()) as WidgetState;
  },

  /** The approval card's Allow, bound to the addresses the card showed. */
  async approveWidget(sessionId: string, id: string, digest: string): Promise<WidgetState> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/widgets/${encodeURIComponent(id)}/approve`;
    return (await (await request(path, jsonInit("POST", { digest }))).json()) as WidgetState;
  },

  /** The approval card's Don't: a new widget goes; an approved one keeps its own sources. */
  async declineWidget(
    sessionId: string,
    id: string,
    digest: string,
  ): Promise<{ state: "declined" | "kept" }> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/widgets/${encodeURIComponent(id)}/decline`;
    return (await (await request(path, jsonInit("POST", { digest }))).json()) as {
      state: "declined" | "kept";
    };
  },

  /** A widget card's newest state, whichever turn's card asks. */
  async widgetCard(id: string): Promise<WidgetCardState> {
    const path = `/api/agent/widgets/${encodeURIComponent(id)}`;
    return (await (await request(path)).json()) as WidgetCardState;
  },

  /** The card's refresh chip (no action) or one of its buttons: one run, no LLM turn. */
  async runWidget(id: string, action: string | null = null): Promise<WidgetCardState> {
    const path = `/api/agent/widgets/${encodeURIComponent(id)}/run`;
    return (await (await request(path, jsonInit("POST", { action }))).json()) as WidgetCardState;
  },

  /** The owner's values for the card's inputs; the server checks each against its control. */
  async setWidgetControls(
    id: string,
    values: Record<string, WidgetValue>,
  ): Promise<WidgetCardState> {
    const path = `/api/agent/widgets/${encodeURIComponent(id)}/controls`;
    return (await (await request(path, jsonInit("PUT", { values }))).json()) as WidgetCardState;
  },

  /** The helper's Update now: 202 with the card while it starts; 409 says why it can't. */
  async updateWidgetResearch(id: string): Promise<WidgetCardState> {
    const path = `/api/agent/widgets/${encodeURIComponent(id)}/research`;
    return (await (await request(path, { method: "POST" })).json()) as WidgetCardState;
  },

  /** The card's Undo after Dave changed the code: the code before, back. */
  async undoWidgetCode(id: string): Promise<WidgetCardState> {
    const path = `/api/agent/widgets/${encodeURIComponent(id)}/undo`;
    return (await (await request(path, { method: "POST" })).json()) as WidgetCardState;
  },

  /** The Helper tab's Remove helper: the owner's own route, so it goes at once. */
  async removeWidgetResearch(id: string): Promise<WidgetCardState> {
    const path = `/api/agent/widgets/${encodeURIComponent(id)}/research`;
    return (await (await request(path, { method: "DELETE" })).json()) as WidgetCardState;
  },

  /** The helper's newest runs, newest first. */
  async widgetResearchRuns(id: string): Promise<WidgetHelperRun[]> {
    const path = `/api/agent/widgets/${encodeURIComponent(id)}/research/runs`;
    return (await (await request(path)).json()) as WidgetHelperRun[];
  },

  /** Set the widget's schedule in the owner's zone, or clear it with null. */
  async setWidgetSchedule(
    id: string,
    schedule: {
      freq: string;
      times: string[];
      days: number[];
      every?: number;
      until?: string | null;
    } | null,
  ): Promise<WidgetCardState> {
    const path = `/api/agent/widgets/${encodeURIComponent(id)}/schedule`;
    const init = schedule ? jsonInit("PUT", schedule) : { method: "DELETE" };
    return (await (await request(path, init)).json()) as WidgetCardState;
  },

  /** The widget card is on screen: a watch run draws its picture for the next while, and one
   * a watch run left undrawn is drawn now. */
  async widgetViewed(id: string): Promise<WidgetCardState> {
    const path = `/api/agent/widgets/${encodeURIComponent(id)}/viewed`;
    return (await (await request(path, { method: "POST" })).json()) as WidgetCardState;
  },

  /** This chat's open watches with their stats, for its Tasks tab. */
  async chatWatches(sessionId: string): Promise<WatchState[]> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/watches`;
    return (await (await request(path)).json()) as WatchState[];
  },

  /** This chat's widgets as their cards show them, and the chat's cap, for its Tasks tab. */
  async chatWidgets(sessionId: string): Promise<{ widgets: WidgetCardState[]; max: number }> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/widgets`;
    return (await (await request(path)).json()) as { widgets: WidgetCardState[]; max: number };
  },

  /** The box-wide widget library, searched as Dave's `library_find` searches it. */
  async widgetLibrary(
    params: { q?: string; topic?: string } = {},
  ): Promise<{ items: LibraryItem[]; topics: string[]; max: number }> {
    const query = new URLSearchParams();
    if (params.q) query.set("q", params.q);
    if (params.topic) query.set("topic", params.topic);
    const tail = query.toString();
    const path = `/api/agent/widget-library${tail ? `?${tail}` : ""}`;
    return (await (await request(path)).json()) as {
      items: LibraryItem[];
      topics: string[];
      max: number;
    };
  },

  /** A library widget's page. */
  async widgetLibraryItem(id: string): Promise<LibraryDetail> {
    const path = `/api/agent/widget-library/${encodeURIComponent(id)}`;
    return (await (await request(path)).json()) as LibraryDetail;
  },

  /** The library copy last saved from a chat widget, for its save card's state. */
  async librarySavedFrom(
    widgetId: string,
  ): Promise<{ item: LibraryItem | null; digest: string | null }> {
    const path = `/api/agent/widget-library/from-widget/${encodeURIComponent(widgetId)}`;
    return (await (await request(path)).json()) as {
      item: LibraryItem | null;
      digest: string | null;
    };
  },

  /** The save card's Save, bound to the widget as the card showed it. */
  async saveToLibrary(body: {
    widget_id: string;
    digest: string;
    title: string;
    description: string;
    topic: string;
    replace_id?: string | null;
    /** The picture the card showed, packed rather than one drawn since. */
    image_id?: string | null;
  }): Promise<LibrarySaveResult> {
    const response = await request("/api/agent/widget-library", jsonInit("POST", body));
    return (await response.json()) as LibrarySaveResult;
  },

  /** The page's Refresh: the widget run on its own, its new picture kept, or why not. */
  async refreshLibraryItem(id: string): Promise<{ item: LibraryDetail; error: string | null }> {
    const path = `/api/agent/widget-library/${encodeURIComponent(id)}/refresh`;
    const response = await request(path, { method: "POST" });
    return (await response.json()) as { item: LibraryDetail; error: string | null };
  },

  /** A library widget's live share links, newest first. */
  async widgetShares(id: string): Promise<WidgetShareLink[]> {
    const path = `/api/agent/widget-library/${encodeURIComponent(id)}/shares`;
    return (await (await request(path)).json()) as WidgetShareLink[];
  },

  /** Mint a no-login link to a library widget's picture; the token is shown this once. */
  async mintWidgetShare(id: string): Promise<MintedWidgetShare> {
    const path = `/api/agent/widget-library/${encodeURIComponent(id)}/shares`;
    return (await (await request(path, { method: "POST" })).json()) as MintedWidgetShare;
  },

  /** Revoke a widget share link; it stops working at once. */
  async revokeWidgetShare(shareId: string): Promise<void> {
    const path = `/api/agent/widget-library/shares/${encodeURIComponent(shareId)}`;
    await request(path, { method: "DELETE" });
  },

  /** PUBLIC: a shared widget as it stands. 404 (ApiError) when the link is unknown or revoked. */
  async widgetShareView(token: string): Promise<SharedWidget> {
    const path = `/api/widget-share/${encodeURIComponent(token)}`;
    return (await (await request(path)).json()) as SharedWidget;
  },

  /** PUBLIC: redraw the shared widget if its picture is over two minutes old. */
  async redrawWidgetShare(token: string): Promise<SharedWidget> {
    const path = `/api/widget-share/${encodeURIComponent(token)}/redraw`;
    return (await (await request(path, { method: "POST" })).json()) as SharedWidget;
  },

  /** Take a widget out of the library; the chats' copies stay. */
  async removeFromLibrary(id: string): Promise<void> {
    await request(`/api/agent/widget-library/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  /** Every chat's scheduled widgets and widgets with helpers, for the Tasks page. */
  async widgetTasks(): Promise<WidgetTasks> {
    return (await (await request("/api/agent/widget-tasks")).json()) as WidgetTasks;
  },

  /** Pause all helpers, or resume them; the widgets keep running on their last result. */
  async pauseWidgetHelpers(verb: "pause" | "resume"): Promise<WidgetTasks> {
    const path = `/api/agent/widget-tasks/helpers/${verb}`;
    return (await (await request(path, { method: "POST" })).json()) as WidgetTasks;
  },

  /** Every chat's open watches and the box's cap, for the Tasks page's *Watching* chip. */
  async boxWatches(): Promise<{ watches: BoxWatch[]; max: number }> {
    return (await (await request("/api/agent/watches")).json()) as {
      watches: BoxWatch[];
      max: number;
    };
  },

  /** A watch as it stands now, for its receipt card. */
  async watch(id: string): Promise<WatchState> {
    const path = `/api/agent/watches/${encodeURIComponent(id)}`;
    return (await (await request(path)).json()) as WatchState;
  },

  /** The receipt's Pause, Resume or Stop. */
  async changeWatch(id: string, verb: "pause" | "resume" | "stop"): Promise<WatchState> {
    const path = `/api/agent/watches/${encodeURIComponent(id)}/${verb}`;
    return (await (await request(path, { method: "POST" })).json()) as WatchState;
  },

  /** Allow or Don't on a watch Dave asked for, bound to what the card showed. */
  async answerWatch(id: string, verb: "approve" | "decline", digest: string): Promise<WatchState> {
    const path = `/api/agent/watches/${encodeURIComponent(id)}/answer/${verb}`;
    return (await (await request(path, jsonInit("POST", { digest }))).json()) as WatchState;
  },

  /** Take back a future task before it runs; a repeat ends as a whole. */
  async cancelFutureTask(sessionId: string, id: string): Promise<void> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/future-tasks/${encodeURIComponent(id)}`;
    await request(path, { method: "DELETE" });
  },

  /** Every chat's future tasks, for the Tasks page's Upcoming section (owner only). */
  async futureTaskBoard(): Promise<FutureTaskBoard> {
    return (await (await request("/api/future-tasks")).json()) as FutureTaskBoard;
  },

  /** One future task by its id or its series' id, for the detail sheet. */
  async futureTaskRow(id: string): Promise<FutureTaskRow> {
    const path = `/api/future-tasks/${encodeURIComponent(id)}`;
    return (await (await request(path)).json()) as FutureTaskRow;
  },

  /** The detail sheet's Save; a 409 carries the limit in the owner's words. */
  async editFutureTask(id: string, body: FutureTaskEdit): Promise<FutureTaskRow> {
    const path = `/api/future-tasks/${encodeURIComponent(id)}`;
    return (await (await request(path, jsonInit("PATCH", body))).json()) as FutureTaskRow;
  },

  /** Cancel a future task (a repeat as a whole), or drop a missed one from the page. */
  async removeFutureTask(id: string): Promise<void> {
    await request(`/api/future-tasks/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  /** Run now: due at once, in the lane, behind any that runs. */
  async runFutureTaskNow(id: string): Promise<FutureTaskRow> {
    const path = `/api/future-tasks/${encodeURIComponent(id)}/run`;
    return (await (await request(path, { method: "POST" })).json()) as FutureTaskRow;
  },

  /** The chat's pad files, by name. */
  async listPad(sessionId: string): Promise<PadFile[]> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/pad`;
    return (await (await request(path)).json()) as PadFile[];
  },

  /** A pad file's text as it stands, or one kept version; with `diff`, what changed from that
   * version to it, as a unified diff. */
  async readPad(
    sessionId: string,
    name: string,
    version?: number,
    diff?: number,
  ): Promise<PadText> {
    const params = new URLSearchParams();
    if (version) params.set("version", String(version));
    if (diff) params.set("diff", String(diff));
    const query = params.toString() ? `?${params}` : "";
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/pad/${encodeURIComponent(name)}${query}`;
    return (await (await request(path)).json()) as PadText;
  },

  /** A pad file's kept versions, newest first. */
  async padVersions(sessionId: string, name: string): Promise<PadFile[]> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/pad/${encodeURIComponent(name)}/versions`;
    return (await (await request(path)).json()) as PadFile[];
  },

  /** Make a kept version the file's text again, as its newest version. */
  async restorePad(sessionId: string, name: string, version: number): Promise<PadFile> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/pad/${encodeURIComponent(name)}/restore`;
    return (await (await request(path, jsonInit("POST", { version }))).json()) as PadFile;
  },

  /** Delete a pad file and every kept version of it. */
  async deletePad(sessionId: string, name: string): Promise<void> {
    await request(
      `/api/sessions/${encodeURIComponent(sessionId)}/pad/${encodeURIComponent(name)}`,
      { method: "DELETE" },
    );
  },

  /** The helpers and builders a chat started, newest first, with their turns: the shelf
   * folds what they made in beside the chat's own. */
  async getCrew(sessionId: string): Promise<CrewMember[]> {
    const response = await request(`/api/sessions/${encodeURIComponent(sessionId)}/crew`);
    return (await response.json()) as CrewMember[];
  },

  async getTranscript(sessionId: string): Promise<TranscriptTurn[]> {
    const response = await request(`/api/sessions/${encodeURIComponent(sessionId)}/transcript`);
    if (MOCK_MODE) return (await response.json()) as TranscriptTurn[];
    // Kept as the next open's copy (MEDIA_CACHE_PLAN C5); the same array as the copy on
    // screen when nothing changed.
    return takeTranscript(sessionId, await response.text());
  },

  /** This device's last copy of a chat, drawn before the box answers; null when none. */
  cachedTranscript(sessionId: string): Promise<TranscriptTurn[] | null> {
    return MOCK_MODE ? Promise.resolve(null) : cachedTranscript(sessionId);
  },

  // ----- Shared pads (owner routes, api/shared_pads.py) -----

  async sharedPads(deleted = false, tasks = false): Promise<SharedPad[]> {
    const q = new URLSearchParams();
    if (deleted) q.set("deleted", "true");
    if (tasks) q.set("tasks", "true");
    const qs = q.toString();
    return (await (await request(`/api/shared-pads${qs ? `?${qs}` : ""}`)).json()) as SharedPad[];
  },
  /** A task's own pad and its switch; the pad is null until the switch was first saved on. */
  async taskPad(taskId: string): Promise<TaskPad> {
    return (await (
      await request(`/api/tasks/${encodeURIComponent(taskId)}/pad`)
    ).json()) as TaskPad;
  },

  async createSharedPad(name: string, body = ""): Promise<SharedPad> {
    const init = jsonInit("POST", { name, body });
    return (await (await request("/api/shared-pads", init)).json()) as SharedPad;
  },

  /** A pad as it stands, one kept `version`, or with `diff` what changed from that version. */
  async readSharedPad(id: string, version?: number, diff?: number): Promise<SharedPadText> {
    const q = new URLSearchParams();
    if (version !== undefined) q.set("version", String(version));
    if (diff !== undefined) q.set("diff", String(diff));
    const query = q.toString();
    const tail = query ? `?${query}` : "";
    return (await (
      await request(`/api/shared-pads/${encodeURIComponent(id)}${tail}`)
    ).json()) as SharedPadText;
  },

  /** The owner's own edit; 409 (ApiError) when the pad moved past `baseVersion`. */
  async writeSharedPad(id: string, body: string, baseVersion: number): Promise<SharedPad> {
    const init = jsonInit("PUT", { body, base_version: baseVersion });
    return (await (
      await request(`/api/shared-pads/${encodeURIComponent(id)}`, init)
    ).json()) as SharedPad;
  },

  async changeSharedPad(
    id: string,
    change: { name?: string; top_lines?: number },
  ): Promise<SharedPad> {
    const init = jsonInit("PATCH", change);
    return (await (
      await request(`/api/shared-pads/${encodeURIComponent(id)}`, init)
    ).json()) as SharedPad;
  },

  async deleteSharedPad(id: string): Promise<void> {
    await request(`/api/shared-pads/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  async undeleteSharedPad(id: string): Promise<SharedPad> {
    const path = `/api/shared-pads/${encodeURIComponent(id)}/undelete`;
    return (await (await request(path, { method: "POST" })).json()) as SharedPad;
  },

  async sharedPadVersions(id: string): Promise<SharedPadVersion[]> {
    const path = `/api/shared-pads/${encodeURIComponent(id)}/versions`;
    return (await (await request(path)).json()) as SharedPadVersion[];
  },

  async restoreSharedPad(id: string, version: number): Promise<SharedPad> {
    const path = `/api/shared-pads/${encodeURIComponent(id)}/restore`;
    return (await (await request(path, jsonInit("POST", { version }))).json()) as SharedPad;
  },

  /** A receipt's Undo: takes back that one version's change, keeping every later one. */
  async undoSharedPad(id: string, version: number): Promise<SharedPad> {
    const path = `/api/shared-pads/${encodeURIComponent(id)}/undo`;
    return (await (await request(path, jsonInit("POST", { version }))).json()) as SharedPad;
  },

  async clearSharedPadMark(id: string, line: number, baseVersion: number): Promise<SharedPad> {
    const path = `/api/shared-pads/${encodeURIComponent(id)}/clear-mark`;
    const init = jsonInit("POST", { line, base_version: baseVersion });
    return (await (await request(path, init)).json()) as SharedPad;
  },

  async sharedPadChats(id: string): Promise<SharedPadChat[]> {
    const path = `/api/shared-pads/${encodeURIComponent(id)}/chats`;
    return (await (await request(path)).json()) as SharedPadChat[];
  },

  async chatSharedPads(sessionId: string): Promise<ChatSharedPads> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/shared-pads`;
    return (await (await request(path)).json()) as ChatSharedPads;
  },

  /** 409 (ApiError) for a chat that may not hold pads, such as one with a public link. */
  async switchChatSharedPads(sessionId: string, on: boolean): Promise<ChatSharedPads> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/shared-pads`;
    return (await (await request(path, jsonInit("PUT", { on }))).json()) as ChatSharedPads;
  },

  async setChatSharedPad(
    sessionId: string,
    padId: string,
    mode: SharedPadMode,
  ): Promise<ChatSharedPads> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/shared-pads/${encodeURIComponent(padId)}`;
    return (await (await request(path, jsonInit("PUT", { mode }))).json()) as ChatSharedPads;
  },

  /** Mint a public read link to a chat. The token is returned ONCE; build the URL with
   * `chatShareUrl`. */
  async mintChatShare(sessionId: string, confirmSensitive = false): Promise<MintedChatShare> {
    // A chat holding private reads 409s (ApiError) until the owner confirms.
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/shares`;
    const init = jsonInit("POST", { confirm_sensitive: confirmSensitive });
    return (await (await request(path, init)).json()) as MintedChatShare;
  },

  /** Why a share of this chat would publish private data (`health`, `finance`, `location`,
   *  `mail`, `memory`), read by the server from the stored turns; empty when it wouldn't. */
  async chatShareSensitivity(sessionId: string): Promise<string[]> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/shares/sensitivity`;
    return ((await (await request(path)).json()) as { sensitive: string[] }).sensitive;
  },

  /** A chat's live share links (usage only, never the secret). */
  async chatShares(sessionId: string): Promise<ChatShareLink[]> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/shares`;
    return (await (await request(path)).json()) as ChatShareLink[];
  },

  /** Revoke a chat share link; it stops working at once. */
  async revokeChatShare(shareId: string): Promise<void> {
    await request(`/api/sessions/shares/${encodeURIComponent(shareId)}`, { method: "DELETE" });
  },

  /** PUBLIC: a shared chat as it stands now. 404 (ApiError) when the link is unknown or
   * revoked. No login — used by the shell-less ChatShareApp. */
  async chatShareView(token: string): Promise<SharedChat> {
    return (await (
      await request(`/api/chat-share/${encodeURIComponent(token)}`)
    ).json()) as SharedChat;
  },

  async renameSession(id: string, title: string): Promise<void> {
    await request(`/api/sessions/${encodeURIComponent(id)}`, jsonInit("PATCH", { title }));
  },

  async setSessionSearchable(id: string, searchable: boolean): Promise<void> {
    await request(`/api/sessions/${encodeURIComponent(id)}`, jsonInit("PATCH", { searchable }));
  },

  async setSessionPolicy(id: string, policy: SessionPolicy): Promise<void> {
    await request(`/api/sessions/${encodeURIComponent(id)}`, jsonInit("PATCH", policy));
  },

  /** Just once (the next reply may read them) or All chat (the chat's switch on). */
  /** "drop" takes back a Just once whose reply came back busy. */
  async answerHealthStats(sessionId: string, answer: HealthStatsAnswer | "drop"): Promise<void> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/health-stats`;
    await request(path, jsonInit("POST", { answer }));
  },

  /** The location card's twin of `answerHealthStats`. */
  async answerLocationAccess(sessionId: string, answer: HealthStatsAnswer | "drop"): Promise<void> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/location-access`;
    await request(path, jsonInit("POST", { answer }));
  },

  async pastChatAsk(id: string): Promise<PastChatAsk> {
    return (await request(`/api/chat-search/asks/${encodeURIComponent(id)}`)).json();
  },

  async answerPastChatAsk(id: string, answer: PastChatAnswer): Promise<PastChatAsk> {
    const path = `/api/chat-search/asks/${encodeURIComponent(id)}/answer`;
    return (await request(path, jsonInit("POST", { answer }))).json();
  },

  /** Every message a chat sent or was sent, newest first: the panel's Other chats. */
  async chatRelays(chat: string): Promise<ChatRelay[]> {
    return (await request(`/api/chat-relays?chat=${encodeURIComponent(chat)}`)).json();
  },

  async chatRelay(id: string): Promise<ChatRelay> {
    return (await request(`/api/chat-relays/${encodeURIComponent(id)}`)).json();
  },

  /** The owner's answer on a message's card, with his edit of its words if he made one, and
   * the things he took off it. */
  async answerChatRelay(
    id: string,
    answer: ChatRelayAnswer,
    words?: string,
    drop: string[] = [],
    modes: Record<string, "read" | "edit"> = {},
  ): Promise<ChatRelay> {
    const path = `/api/chat-relays/${encodeURIComponent(id)}/answer`;
    const body: Record<string, unknown> = { answer };
    if (words !== undefined) body.words = words;
    if (drop.length > 0) body.drop = drop;
    if (Object.keys(modes).length > 0) body.modes = modes;
    return (await request(path, jsonInit("POST", body))).json();
  },

  /** The owner's answer to the question the chat reading a message asked, or his pass (null):
   * the go-ahead for that chat's next turn on it. */
  async answerChatRelayQuestion(
    relayId: string,
    questionId: string,
    answer: string | null,
  ): Promise<ChatRelayQuestion> {
    const path = `/api/chat-relays/${encodeURIComponent(relayId)}/questions/${encodeURIComponent(questionId)}/answer`;
    return (await request(path, jsonInit("POST", answer === null ? {} : { answer }))).json();
  },

  /** What other chats lent this one, for its shelf. */
  async linkedItems(chat: string): Promise<LinkedItem[]> {
    return (await request(`/api/chat-relays/linked?chat=${encodeURIComponent(chat)}`)).json();
  },

  async unlinkItem(id: string): Promise<void> {
    await request(`/api/chat-relays/items/${encodeURIComponent(id)}/unlink`, { method: "POST" });
  },

  async takeBackChatRelay(id: string): Promise<ChatRelay> {
    const path = `/api/chat-relays/${encodeURIComponent(id)}/take-back`;
    return (await request(path, { method: "POST" })).json();
  },

  /** Stop: end Allow for rest of chat between these two chats. */
  async stopChatRelays(fromSessionId: string, toSessionId: string): Promise<void> {
    const body = { from_session_id: fromSessionId, to_session_id: toSessionId };
    await request("/api/chat-relays/grants/stop", jsonInit("POST", body));
  },

  /** Always allow: this chat's Allow for rest of conversation, given from its Settings. */
  async allowPastChats(sessionId: string): Promise<void> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/chat-search-grant`;
    await request(path, { method: "PUT" });
  },

  /** Stop: end this chat's Allow for rest of conversation. */
  async stopPastChats(sessionId: string): Promise<void> {
    const path = `/api/sessions/${encodeURIComponent(sessionId)}/chat-search-grant`;
    await request(path, { method: "DELETE" });
  },

  async deleteSession(id: string): Promise<void> {
    await request(`/api/sessions/${encodeURIComponent(id)}`, { method: "DELETE" });
    void forgetTranscript(id);
  },

  async archiveSession(id: string): Promise<void> {
    await request(`/api/sessions/${encodeURIComponent(id)}/archive`, { method: "POST" });
  },

  async unarchiveSession(id: string): Promise<void> {
    await request(`/api/sessions/${encodeURIComponent(id)}/unarchive`, { method: "POST" });
  },

  async rescopeSession(id: string, domainScopes: string[]): Promise<void> {
    await request(
      `/api/sessions/${encodeURIComponent(id)}/scope`,
      jsonInit("POST", { domain_scopes: domainScopes }),
    );
  },

  // POST /api/chat streams the agent turn as SSE; the body is a ReadableStream
  // (EventSource is GET-only and can't carry a request body). Yields each parsed
  // ChatEvent so the caller renders text/tool activity live.
  async *chat(body: ChatRequest, signal?: AbortSignal): AsyncGenerator<ChatEvent> {
    // `signal` lets the composer's Stop button abort the turn: aborting the fetch
    // closes the SSE connection, which the backend sees as a client disconnect and
    // unwinds the run cleanly (applies to every provider, not just local models).
    const response = await request("/api/chat", {
      ...jsonInit("POST", body),
      ...(signal ? { signal } : {}),
    });
    // Surface the run id before the body guard so Stop can cancel server-side even
    // if the stream itself carries nothing (the turn runs detached either way).
    const runId = response.headers.get("X-Run-Id");
    if (runId) yield { type: "run", run_id: runId };
    if (!response.body) return;
    yield* parseChatStream(response.body, { idleMs: LIVE_TURN_IDLE_MS });
  },

  /** Reconnect to an in-flight turn whose stream dropped (a backgrounded socket) and
   * resume its live events from `after` — the count of server frames already folded — so
   * thinking/render progress picks up live. Throws (404 via request) once the run is no
   * longer live, so the caller falls back to the transcript. No synthetic run event: the
   * caller already holds the run id. */
  async *chatResume(runId: string, after: number, signal?: AbortSignal): AsyncGenerator<ChatEvent> {
    const response = await request(
      `/api/chat/runs/${encodeURIComponent(runId)}/stream?after=${after}`,
      { ...(signal ? { signal } : {}) },
    );
    if (!response.body) return;
    yield* parseChatStream(response.body, { idleMs: LIVE_TURN_IDLE_MS });
  },

  /** Every turn of this owner's that starts or ends, wherever it was started (GET
   * /api/chat/events), until `signal` aborts or the server drops the stream. */
  async *chatEvents(signal?: AbortSignal): AsyncGenerator<RunAnnouncement> {
    const response = await request("/api/chat/events", { ...(signal ? { signal } : {}) });
    if (!response.body) return;
    for await (const event of parseChatStream(response.body)) {
      const e = event as unknown as Partial<RunAnnouncement>;
      if ((e.type === "run_started" || e.type === "run_ended") && e.session_id && e.run_id) {
        yield e as RunAnnouncement;
      }
    }
  },

  /** A session's currently-live turn (GET /api/chat/sessions/{id}/live-run), or null when it
   * has none. After a full PWA reload the in-memory run handle is gone, so this is how the
   * controller finds a still-running detached turn to reattach to: it seeds the bubble from
   * the returned `snapshot` (the turn's render so far — deep-research card, partial answer,
   * reasoning) and resumes the live SSE stream at `frameIndex` (chatResume), restoring the
   * bubble + sub-agent fan + Stop without a blank chat while the turn runs on. A 404 (no live
   * run) resolves to null rather than throwing. */
  async sessionLiveRun(sessionId: string): Promise<LiveRun | null> {
    try {
      const response = await request(
        `/api/chat/sessions/${encodeURIComponent(sessionId)}/live-run`,
      );
      const body = (await response.json()) as {
        run_id: string;
        snapshot: TranscriptTurn | null;
        frame_index: number;
        elapsed_ms?: number;
        question?: string;
        question_attachments?: ChatAttachment[];
        continuation?: TurnMarker | null;
        waiting_notes?: { id: string; text: string; sent_at: number }[];
        takes_notes?: boolean;
        usage?: LiveMeter | null;
      };
      return {
        runId: body.run_id,
        ...(body.usage ? { usage: body.usage } : {}),
        snapshot: body.snapshot ?? null,
        frameIndex: body.frame_index ?? 0,
        elapsedMs: body.elapsed_ms ?? 0,
        ...(body.question ? { question: body.question } : {}),
        ...(body.question_attachments?.length
          ? { questionAttachments: body.question_attachments }
          : {}),
        ...(body.continuation ? { continuation: body.continuation } : {}),
        takesNotes: body.takes_notes === true,
        ...(body.waiting_notes?.length
          ? {
              waitingNotes: body.waiting_notes.map((n) => ({
                id: n.id,
                text: n.text,
                sentAt: n.sent_at * 1000,
              })),
            }
          : {}),
      };
    } catch {
      return null;
    }
  },

  /** Cancel the in-flight chat turn (the composer's Stop). The turn runs detached
   * from the SSE stream server-side, so aborting the fetch no longer stops it — this
   * explicit signal does. Best-effort/idempotent on the server. */
  async cancelChatRun(runId: string): Promise<void> {
    await request(`/api/chat/runs/${encodeURIComponent(runId)}/cancel`, { method: "POST" });
  },

  /** Send jerv a message while its turn runs: it waits for jerv's next tool step and rides
   * in on that result. Null when the turn has ended or takes none (a 409), so the caller
   * sends it as the next message instead. */
  async sendOwnerNote(
    runId: string,
    text: string,
    attachmentIds: string[] = [],
  ): Promise<{ id: string; sentAt: number } | null> {
    try {
      const response = await request(`/api/chat/runs/${encodeURIComponent(runId)}/notes`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(
          attachmentIds.length ? { text, attachment_ids: attachmentIds } : { text },
        ),
      });
      const body = (await response.json()) as { id: string; sent_at: number };
      return { id: body.id, sentAt: body.sent_at * 1000 };
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) return null;
      throw err;
    }
  },

  /** Stop one helper of a live chat turn, from that helper's own chat: jerv gets what it
   * had, and the turn and its other helpers go on. Idempotent on the server. */
  async stopChatHelper(runId: string, childId: string): Promise<void> {
    await request(
      `/api/chat/runs/${encodeURIComponent(runId)}/helpers/${encodeURIComponent(childId)}/stop`,
      { method: "POST" },
    );
  },

  /** Poll a deferred media analysis (the task_status card): its live progress, and — once
   * `status` is `done` — the finished result in the video_analysis card's data shape so
   * the card swaps to it (DEFERRED_TOOL_CALLS_PLAN.md P2/P3). */
  async deferredResult(resultId: string): Promise<DeferredResult> {
    const response = await request(`/api/chat/deferred/${encodeURIComponent(resultId)}`);
    return (await response.json()) as DeferredResult;
  },

  /** Stop a running deferred analysis (the card's Stop): cancels the worker job so its
   * ffmpeg/whisper legs terminate. Idempotent — a finished analysis is a no-op. */
  async cancelDeferredResult(resultId: string): Promise<void> {
    await request(`/api/chat/deferred/${encodeURIComponent(resultId)}/cancel`, { method: "POST" });
  },

  /** Claim a finished analysis' one auto-resume turn (the task_status card fires this the
   * moment it sees `done`). Atomic and exactly-once server-side: returns `true` only for
   * the first caller, so a job that finished while the card wasn't watching still resumes
   * on reopen, and reloads/extra tabs never double-prompt (DEFERRED_TOOL_CALLS_PLAN P3). */
  async claimDeferredResult(resultId: string): Promise<boolean> {
    const response = await request(`/api/chat/deferred/${encodeURIComponent(resultId)}/claim`, {
      method: "POST",
    });
    return ((await response.json()) as { claimed: boolean }).claimed;
  },

  // --- Coder sessions (CODER_SESSIONS_PLAN C4). Owner-only; 503 when Coder is not on this
  // box. A refusal's `detail` (one model at a time, the live cap, …) is the ApiError's
  // message, which the screen shows as it is.

  async coderSessions(): Promise<CoderSession[]> {
    return (await request("/api/coder/sessions")).json();
  },

  async coderSession(sid: string): Promise<CoderSessionDetail> {
    return (await request(`/api/coder/sessions/${encodeURIComponent(sid)}`)).json();
  },

  /** 202 with the row in `creating`; the sandbox and the clone follow in the background. */
  async coderCreate(body: CoderCreate): Promise<CoderSession> {
    return (await request("/api/coder/sessions", jsonInit("POST", body))).json();
  },

  /** Start a stopped session again on its disk (202, `creating`). `desktop` switches the
   * desktop for this start and after; left out, the session keeps what it had. */
  async coderStart(
    sid: string,
    opts: { desktop?: boolean | undefined } = {},
  ): Promise<CoderSession> {
    const path = `/api/coder/sessions/${encodeURIComponent(sid)}/start`;
    const init =
      opts.desktop === undefined ? { method: "POST" } : jsonInit("POST", { desktop: opts.desktop });
    return (await request(path, init)).json();
  },

  /** The Preview tab's state (CODER_SESSIONS_PLAN C4): on or off, whether the box has a
   * preview address, and the ports something serves on now. 409 unless running. */
  async coderPreview(sid: string): Promise<CoderPreviewState> {
    return (await request(`/api/coder/sessions/${encodeURIComponent(sid)}/preview`)).json();
  },

  /** Turn the preview on (or onto another port): a fresh host, and the one-time address the
   * frame signs in at. */
  async coderPreviewOn(sid: string, port: number): Promise<CoderPreviewOn> {
    const path = `/api/coder/sessions/${encodeURIComponent(sid)}/preview`;
    const init = {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ port }),
    };
    return (await request(path, init)).json();
  },

  async coderPreviewOff(sid: string): Promise<void> {
    const path = `/api/coder/sessions/${encodeURIComponent(sid)}/preview`;
    await request(path, { method: "DELETE" });
  },

  /** A one-time ticket for the desktop viewer's socket (C6b): the viewer's frame is opaque
   * and cookieless, so this is what it signs in with. 409 unless running with the desktop. */
  async coderVncTicket(sid: string): Promise<string> {
    const path = `/api/coder/sessions/${encodeURIComponent(sid)}/vnc-ticket`;
    const body: { ticket: string } = await (await request(path, { method: "POST" })).json();
    return body.ticket;
  },

  /** The desktop session the owner gave Jerv as its browser (JERV_DESKTOP_PLAN), or nulls. */
  async coderJervDesktop(): Promise<{ sid: string | null; session: CoderSession | null }> {
    return (await request("/api/coder/jerv-desktop")).json();
  },

  /** Give Jerv this desktop session (null takes it back). 409 for one without its desktop. */
  async coderGiveJervDesktop(
    sid: string | null,
  ): Promise<{ sid: string | null; session: CoderSession | null }> {
    return (await request("/api/coder/jerv-desktop", jsonInit("PUT", { sid }))).json();
  },

  async coderStop(sid: string): Promise<CoderSession> {
    return (
      await request(`/api/coder/sessions/${encodeURIComponent(sid)}/stop`, { method: "POST" })
    ).json();
  },

  /** Marks the session `deleting`; the sweep erases its disk. */
  async coderDelete(sid: string): Promise<CoderSession> {
    return (
      await request(`/api/coder/sessions/${encodeURIComponent(sid)}`, { method: "DELETE" })
    ).json();
  },

  /** The session's network mode; `tunnels_cut` counts the downloads a narrowing ended. */
  async coderSetNetwork(
    sid: string,
    networkMode: NetworkMode,
  ): Promise<CoderSession & { tunnels_cut: number | null }> {
    return (
      await request(
        `/api/coder/sessions/${encodeURIComponent(sid)}`,
        jsonInit("PATCH", { network_mode: networkMode }),
      )
    ).json();
  },

  async coderSettings(): Promise<CoderSettings> {
    return (await request("/api/coder/settings")).json();
  },

  // --- Jobs launcher (jlaunch). Owner-only; routes 404 when the launcher isn't enabled. ---

  /** The registered job specs (also the launcher-tile enablement probe: 404 = disabled). */
  async jlaunchSpecs(): Promise<JlaunchSpec[]> {
    return (await request("/api/jlaunch/specs")).json();
  },

  /** All jobs (live + finished), reconciled against the durable run mirror. */
  async jlaunchJobs(): Promise<JlaunchJob[]> {
    return (await request("/api/jlaunch/jobs")).json();
  },

  async jlaunchGetJob(id: string): Promise<JlaunchJob> {
    return (await request(`/api/jlaunch/jobs/${encodeURIComponent(id)}`)).json();
  },

  /** Start a job for a spec. 409 (ApiError) when there is no room for it. */
  async jlaunchStart(spec: string): Promise<JlaunchJob> {
    return (await request("/api/jlaunch/jobs", jsonInit("POST", { spec }))).json();
  },

  /** Graceful stop (SIGTERM) — the job finalizes as `killed`. */
  async jlaunchStop(id: string): Promise<JlaunchJob> {
    return (
      await request(`/api/jlaunch/jobs/${encodeURIComponent(id)}/stop`, { method: "POST" })
    ).json();
  },

  /** Hard kill (SIGKILL + process sweep) — the job finalizes as `killed`. */
  async jlaunchKill(id: string): Promise<JlaunchJob> {
    return (
      await request(`/api/jlaunch/jobs/${encodeURIComponent(id)}/kill`, { method: "POST" })
    ).json();
  },

  /** Re-read the training repo's jobs.toml so a job pushed there is startable with no
   * box update. ApiError 422 carries what's wrong with the file; 502 = repo unreachable. */
  async jlaunchRefreshSpecs(): Promise<JlaunchRefresh> {
    return (await request("/api/jlaunch/specs/refresh", { method: "POST" })).json();
  },

  /** Archive a job type (it moves to the Archived tab) or restore it. Its runs stay. */
  async jlaunchArchive(name: string, archived: boolean): Promise<void> {
    await request(`/api/jlaunch/specs/${encodeURIComponent(name)}/archive`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ archived }),
    });
  },

  /** Archive one run (it moves to the Archived tab) or restore it. 409 for a live run. */
  async jlaunchArchiveRun(id: string, archived: boolean): Promise<JlaunchJob> {
    return (
      await request(`/api/jlaunch/jobs/${encodeURIComponent(id)}/archive`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ archived }),
      })
    ).json();
  },

  /** Set the owner's note on a run (what it was for); returns the run with it. */
  async jlaunchSetNote(id: string, note: string): Promise<JlaunchJob> {
    return (
      await request(`/api/jlaunch/jobs/${encodeURIComponent(id)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ note }),
      })
    ).json();
  },

  /** Delete a finished run: its checkout, scratch, and mirror row (409 while it's live). */
  async jlaunchDelete(id: string): Promise<void> {
    await request(`/api/jlaunch/jobs/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  /** Mint a public results-share link for a finished, artifact-bearing job (owner only).
   * Streams the artifact into the blob store, then returns the bearer secret ONCE. */
  async jlaunchMintShare(id: string, label = "shared results"): Promise<JlaunchShareToken> {
    return (
      await request(
        `/api/jlaunch/jobs/${encodeURIComponent(id)}/share`,
        jsonInit("POST", { label }),
      )
    ).json();
  },

  /** The live (non-revoked) share links for a job (owner only) — metadata only. */
  async jlaunchListShares(id: string): Promise<JlaunchShare[]> {
    return (await request(`/api/jlaunch/jobs/${encodeURIComponent(id)}/shares`)).json();
  },

  /** The files in a job's live folder (owner only). 404 (ApiError) when the job keeps none. */
  async jlaunchLiveFiles(id: string): Promise<JlaunchLiveFile[]> {
    return (await request(`/api/jlaunch/jobs/${encodeURIComponent(id)}/live`)).json();
  },

  /** A live folder's progress.json. */
  async jlaunchProgress(id: string): Promise<JlaunchProgress> {
    return (await request(jlaunchLiveUrl(id, "progress.json"))).json();
  },

  /** Revoke a results-share link (owner only). */
  async jlaunchRevokeShare(id: string, shareId: string): Promise<void> {
    await request(
      `/api/jlaunch/jobs/${encodeURIComponent(id)}/shares/${encodeURIComponent(shareId)}`,
      { method: "DELETE" },
    );
  },

  /** PUBLIC: resolve a results-share token to its run. 404 (ApiError) when unknown/revoked. */
  async jlaunchShareView(token: string): Promise<PublicJlaunchRun> {
    return (await request(`/api/jlaunch-share/${encodeURIComponent(token)}`)).json();
  },

  /** Guided intake (recipient). Redeem a share secret for a session-scoped cookie + the
   * link's config. A 401 means an invalid / expired / exhausted link. */
  async intakeRedeem(secret: string): Promise<IntakeConfig> {
    return (await request("/api/intake/redeem", jsonInit("POST", { secret }))).json();
  },

  /** One interview turn, streamed as SSE (same framing as `chat`). The intake persona
   * has no tools, so the stream is text_delta + usage + done only. The cookie scopes it
   * to the recipient's own session — no session id in the body. */
  async *intakeChat(message: string, signal?: AbortSignal): AsyncGenerator<ChatEvent> {
    const response = await request("/api/intake/chat", {
      ...jsonInit("POST", { message }),
      ...(signal ? { signal } : {}),
    });
    if (!response.body) return;
    yield* parseChatStream(response.body);
  },

  /** Confirm the draft → capture the submission for the owner to review. */
  async intakeConfirm(entererName: string): Promise<IntakeConfirmOut> {
    return (
      await request("/api/intake/confirm", jsonInit("POST", { enterer_name: entererName }))
    ).json();
  },

  // --- Guided intake (owner management, W6) — every route is owner-gated. ---

  /** Every minted link, newest first — metadata only, never a secret. */
  async listIntakeLinks(): Promise<IntakeLink[]> {
    return (await request("/api/intake/links")).json();
  },

  async getIntakeLink(id: string): Promise<IntakeLink> {
    return (await request(`/api/intake/links/${encodeURIComponent(id)}`)).json();
  },

  /** Revoke a link — it and its open sessions stop working. */
  async revokeIntakeLink(id: string): Promise<void> {
    await request(`/api/intake/links/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  /** Mint a link directly (the re-mint path clones an existing link's config to a
   * fresh show-once secret). Returns the secret exactly once. */
  async mintIntakeLink(body: IntakeMintRequest): Promise<IntakeMintResult> {
    return (await request("/api/intake/links", jsonInit("POST", body))).json();
  },

  /** The link's opened sessions (the owner's conversation browse). */
  async listIntakeSessions(linkId: string): Promise<IntakeSessionRow[]> {
    return (await request(`/api/intake/links/${encodeURIComponent(linkId)}/sessions`)).json();
  },

  /** The link's captured submissions, newest first (transcripts read separately). */
  async listIntakeSubmissions(linkId: string): Promise<IntakeSubmission[]> {
    return (await request(`/api/intake/links/${encodeURIComponent(linkId)}/submissions`)).json();
  },

  /** One submission with its full transcript (the read-only conversation view). */
  async getIntakeSubmission(submissionId: string): Promise<IntakeSubmissionDetail> {
    return (await request(`/api/intake/submissions/${encodeURIComponent(submissionId)}`)).json();
  },

  /** Materialize a captured submission into an owner Proposal for the review inbox.
   * Returns the staged proposal's id. */
  async materializeIntakeSubmission(submissionId: string): Promise<{ proposal_id: string }> {
    return (
      await request(`/api/intake/submissions/${encodeURIComponent(submissionId)}/materialize`, {
        method: "POST",
      })
    ).json();
  },

  /** Edit a staged intake-link Proposal's config before approval (the editable-Proposal
   * surface). Only the soft fields — subject/domain are fixed and re-validated at mint. */
  async patchIntakeProposalConfig(nodeId: string, patch: IntakeConfigPatch): Promise<void> {
    await request(
      `/api/intake/proposals/nodes/${encodeURIComponent(nodeId)}/config`,
      jsonInit("PATCH", patch),
    );
  },

  /** Approve → mint the link from a staged intake-link Proposal: re-validates the
   * subject/domain, mints show-once, marks the Proposal enacted. Secret shown once. */
  async mintIntakeLinkFromProposal(proposalId: string): Promise<IntakeMintResult> {
    return (
      await request(`/api/intake/links/from-proposal/${encodeURIComponent(proposalId)}`, {
        method: "POST",
      })
    ).json();
  },

  /** The box's medical tables, which Brain's medicine and condition lookups read first. */
  async medicalRefs(): Promise<MedicalRefSource[]> {
    const response = await request("/api/medical/refs");
    return (await response.json()) as MedicalRefSource[];
  },

  /** Download a medical table, or fetch it again; it runs on the box. */
  async medicalInstallRef(id: MedicalRefSource["id"]): Promise<MedicalRefSource[]> {
    const response = await request(`/api/medical/refs/${encodeURIComponent(id)}`, {
      method: "POST",
    });
    return (await response.json()) as MedicalRefSource[];
  },

  async medicalRemoveRef(id: MedicalRefSource["id"]): Promise<void> {
    await request(`/api/medical/refs/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  /** Map places on the box (Server settings → Map places): the states downloaded, every
   *  state that can be, and the one downloading now. */
  async mapPlaces(): Promise<MapPlaces> {
    return (await request("/api/map-places")).json();
  },

  /** Download a state's map places, or refresh one from the newest release. */
  async mapPlacesDownload(code: string): Promise<MapPlaces> {
    return (
      await request(`/api/map-places/${encodeURIComponent(code)}`, { method: "POST" })
    ).json();
  },

  async mapPlacesRemove(code: string): Promise<MapPlaces> {
    return (
      await request(`/api/map-places/${encodeURIComponent(code)}`, { method: "DELETE" })
    ).json();
  },

  /** External-LLM sessions (owner only): a token-gated public endpoint exposing the
   * on-box coder to a remote client. List metadata + cumulative usage. The path keeps its jcode
   * name; jcode itself is retired (CODER_SESSIONS_PLAN C5). */
  async externalSessions(): Promise<ExternalSession[]> {
    return (await request("/api/jcode/external")).json();
  },

  /** Mint an external session; returns the bearer secret + endpoint URL ONCE. */
  async externalMint(label: string, ttlHours?: number): Promise<ExternalMint> {
    const body: { label: string; ttl_hours?: number } = { label };
    if (ttlHours) body.ttl_hours = ttlHours;
    return (await request("/api/jcode/external", jsonInit("POST", body))).json();
  },

  /** Flip an external session's on/off toggle. */
  async externalSetEnabled(id: string, enabled: boolean): Promise<void> {
    await request(
      `/api/jcode/external/${encodeURIComponent(id)}/enabled`,
      jsonInit("POST", { enabled }),
    );
  },

  /** Revoke (delete) an external session. */
  async externalRevoke(id: string): Promise<void> {
    await request(`/api/jcode/external/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  async getProposal(id: string): Promise<ProposalDetail> {
    const response = await request(`/api/proposals/${encodeURIComponent(id)}`);
    return (await response.json()) as ProposalDetail;
  },

  async decideNode(
    proposalId: string,
    nodeId: string,
    decision: Decision,
    reason?: string,
  ): Promise<void> {
    await request(
      `/api/proposals/${encodeURIComponent(proposalId)}/nodes/${encodeURIComponent(nodeId)}/decision`,
      jsonInit("POST", reason ? { decision, reason } : { decision }),
    );
  },

  /** Correct-in-place: replace a staged note/appointment leaf's proposed body before
   * approval. The edit files as the owner's correction at enact (provenance='human'). */
  async editNode(proposalId: string, nodeId: string, body: string): Promise<void> {
    await request(
      `/api/proposals/${encodeURIComponent(proposalId)}/nodes/${encodeURIComponent(nodeId)}/edit`,
      jsonInit("POST", { body }),
    );
  },

  async enactProposal(id: string): Promise<EnactResult> {
    const response = await request(`/api/proposals/${encodeURIComponent(id)}/enact`, {
      method: "POST",
    });
    return (await response.json()) as EnactResult;
  },

  // --- Location (Phase 7) — owner-only. The phones write via OwnTracks; these
  // read the slice back and manage device keys. ---

  async listLocationDevices(): Promise<DeviceSummary[]> {
    const response = await request("/api/locations/devices");
    return (await response.json()) as DeviceSummary[];
  },

  async listLocationTimeline(): Promise<TimelineEntry[]> {
    const response = await request("/api/locations/timeline");
    return (await response.json()) as TimelineEntry[];
  },

  async listLocationFixes(subjectId: string, since: string, until: string): Promise<LocationFix[]> {
    const params = new URLSearchParams({ subject_id: subjectId, since, until });
    const response = await request(`/api/locations/fixes?${params}`);
    return (await response.json()) as LocationFix[];
  },

  async listLocationPlaces(): Promise<PlaceGeofence[]> {
    const response = await request("/api/locations/places");
    return (await response.json()) as PlaceGeofence[];
  },

  // The compute-on-read place digest (L7a): week (default) or night. Owner-only;
  // names + times only, no coordinates. Recomputed each call — there is no feed.
  async locationDigest(period: "week" | "night" = "week"): Promise<LocationDigest> {
    const response = await request(`/api/locations/digest?period=${period}`);
    return (await response.json()) as LocationDigest;
  },

  // The owner's linked Tiles. Empty when none is linked or the box predates Tiles (404),
  // so the Location screen hides its Tiles filter. Sightings are optional per Tile.
  async listTiles(): Promise<TileTracker[]> {
    try {
      const response = await request("/api/tile-trackers");
      const rows = ((await response.json()) as { tiles: Partial<TileTracker>[] }).tiles ?? [];
      return rows
        .filter((t): t is Partial<TileTracker> & { id: string; name: string } =>
          Boolean(t.id && t.name),
        )
        .map((t) => ({
          id: t.id,
          name: t.name,
          last_heard: t.last_heard ?? null,
          signal: t.signal ?? null,
          recent: t.recent ?? [],
        }));
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) return [];
      throw e;
    }
  },

  // The sharing switch. Null when the box predates it (404), so the screen hides the
  // control instead of offering one that does nothing.
  async getLocationSharing(): Promise<LocationSharing | null> {
    try {
      const response = await request("/api/locations/sharing");
      return (await response.json()) as LocationSharing;
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) return null;
      throw e;
    }
  },

  async setLocationSharing(state: SharingState, until: string | null): Promise<LocationSharing> {
    const response = await request(
      "/api/locations/sharing",
      jsonInit("PUT", until ? { state, until } : { state }),
    );
    return (await response.json()) as LocationSharing;
  },

  // Stops and trips for a window. Null when the box predates the endpoint (404); the
  // screen then works them out from the fixes itself.
  async listLocationVisits(since: string, until: string): Promise<LocationVisit[] | null> {
    try {
      const params = new URLSearchParams({ since, until });
      const response = await request(`/api/locations/visits?${params}`);
      return ((await response.json()) as { visits: LocationVisit[] }).visits;
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) return null;
      throw e;
    }
  },

  /** The street address nearest a point, from the map places kept on the box (no egress).
   * Null when no state is downloaded there or nothing numbered is close. */
  async addressGuess(lat: number, lon: number): Promise<AddressGuess | null> {
    const params = new URLSearchParams({ lat: String(lat), lon: String(lon) });
    const response = await request(`/api/locations/address-guess?${params}`);
    const body = (await response.json()) as { address: string | null; near: string | null };
    return body.address ? { address: body.address, near: body.near } : null;
  },

  async reverseGeocode(lat: number, lon: number): Promise<string | null> {
    const params = new URLSearchParams({ lat: String(lat), lon: String(lon) });
    const response = await request(`/api/locations/geocode?${params}`);
    return ((await response.json()) as { address: string | null }).address;
  },

  // Mint a one-time pairing code for the JBrain360 app. The returned `payload`
  // embeds the server URL, so the phone needs nothing configured — paste/scan it.
  // With `deviceId` the code RE-PAIRS that existing phone: redeeming it rotates the
  // phone's key in place (the way "roll the token" / "rotate the key" works for a
  // paired phone, which can only receive credentials by redeeming a code).
  async mintPairingCode(label: string, monitoring = 1, deviceId?: string): Promise<PairingCode> {
    const body: { label: string; monitoring: number; device_id?: string } = { label, monitoring };
    if (deviceId) body.device_id = deviceId;
    const response = await request("/api/pairing/codes", jsonInit("POST", body));
    return (await response.json()) as PairingCode;
  },

  async renameDevice(id: string, label: string): Promise<void> {
    await request(`/api/devices/${encodeURIComponent(id)}/rename`, jsonInit("POST", { label }));
  },

  async revokeDevice(id: string): Promise<void> {
    await request(`/api/devices/${encodeURIComponent(id)}/revoke`, { method: "POST" });
  },

  async deleteDevice(id: string): Promise<void> {
    await request(`/api/devices/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  // --- Image launcher (Wave L1). Newest-first owner-only gallery + the direct,
  // non-agent generate/edit calls. Mock-backed until the L3 render API lands.

  async listGeneratedImages(): Promise<GeneratedImageOut[]> {
    const response = await request("/api/images/generated");
    return (await response.json()) as GeneratedImageOut[];
  },

  async generateImage(req: GenerateImageRequest): Promise<GeneratedImageOut> {
    const response = await request("/api/images/generate", jsonInit("POST", req));
    return (await response.json()) as GeneratedImageOut;
  },

  // The source/references are bytes, so this is multipart: the spec rides a JSON
  // part, an uploaded source (when there's no `sourceImageId`) and up to 2
  // references ride file parts the L3 endpoint sniffs + size-caps.
  async editImage(
    req: EditImageRequest,
    source?: File | null,
    refs?: File[],
  ): Promise<GeneratedImageOut> {
    const form = new FormData();
    form.append("spec", JSON.stringify(req));
    if (source) form.append("source", source, source.name);
    for (const ref of refs ?? []) form.append("references", ref, ref.name);
    const response = await request("/api/images/edit", { method: "POST", body: form });
    return (await response.json()) as GeneratedImageOut;
  },

  /** Draft a prompt or an edit instruction with the agent's model: Random from scratch,
   * Expand on what the field holds, or Edit it by the owner's own `change`. */
  async assistImage(body: ImageAssistRequest): Promise<string> {
    const response = await request("/api/images/assist", jsonInit("POST", body));
    return ((await response.json()) as { text: string }).text;
  },

  // Row-only: the owner-only row goes; the blob is content-addressed/keep-all
  // (possibly shared by another render or an edit's source), so it stays.
  async deleteGeneratedImage(id: string): Promise<void> {
    await request(`/api/images/generated/${encodeURIComponent(id)}`, { method: "DELETE" });
    void forgetCached(`/api/images/generated/${encodeURIComponent(id)}`);
  },

  // --- Music launcher. A render runs as a background job the screen polls (tens of
  // seconds to minutes), and every route is owner-only.

  async listGeneratedMusic(): Promise<GeneratedMusicOut[]> {
    const response = await request("/api/music/generated");
    return (await response.json()) as GeneratedMusicOut[];
  },

  async generateMusic(req: GenerateMusicRequest): Promise<GeneratedMusicOut> {
    const response = await request("/api/music/generate", jsonInit("POST", req));
    return (await response.json()) as GeneratedMusicOut;
  },

  /** Render a track as a background job and wait for it by polling, so no single request
   * outlives the tunnel's ~100 s edge timeout (a 3 min track used to come back a 502 while
   * the box was still rendering). `onStep` hears the sampler's progress. A failed job throws
   * the same `ApiError` the one-shot route would have. */
  async renderMusic(
    req: GenerateMusicRequest,
    opts: { onStep?: (step: number, total: number) => void; signal?: AbortSignal } = {},
  ): Promise<GeneratedMusicOut> {
    const started = await request("/api/music/jobs", jsonInit("POST", req));
    let job = (await started.json()) as MusicJobOut;
    let misses = 0;
    while (job.state === "running") {
      await new Promise((resolve) => setTimeout(resolve, MUSIC_POLL_MS));
      if (opts.signal?.aborted) throw new ApiError(499, "stopped waiting for the render");
      try {
        const res = await request(`/api/music/jobs/${encodeURIComponent(job.id)}`);
        job = (await res.json()) as MusicJobOut;
        misses = 0;
      } catch (err) {
        if (err instanceof ApiError && err.status === 404) {
          throw new ApiError(502, "The box restarted during the render, so it was lost.");
        }
        // Signed out or refused: no number of retries brings that back.
        if (err instanceof ApiError && (err.status === 401 || err.status === 403)) throw err;
        misses += 1;
        if (misses >= MUSIC_POLL_MISSES) throw err;
        continue;
      }
      opts.onStep?.(job.step, job.total);
    }
    if (job.state === "failed" || !job.track) {
      throw new ApiError(job.errorStatus ?? 502, job.error ?? "the music model did not respond");
    }
    return job.track;
  },

  /** Every version of a song, linked through what each was made from, oldest first. */
  async getMusicVersions(id: string): Promise<GeneratedMusicOut[]> {
    const response = await request(`/api/music/generated/${encodeURIComponent(id)}/versions`);
    return response.json() as Promise<GeneratedMusicOut[]>;
  },

  /** The ABC score a YuE2 track was written from (`text/vnd.abc`). */
  async getMusicScore(id: string): Promise<string> {
    const response = await request(`/api/music/generated/${encodeURIComponent(id)}/score`);
    return response.text();
  },

  /** Sketch a YuE2 score as a polled job: a cold model load outlives the tunnel's timeout. */
  async sketchMusic(req: MusicSketchRequest, signal?: AbortSignal): Promise<MusicSketch> {
    const started = await request("/api/music/sketches", jsonInit("POST", req));
    let job = (await started.json()) as MusicSketchJobOut;
    while (job.state === "running") {
      await new Promise((resolve) => setTimeout(resolve, MUSIC_POLL_MS));
      if (signal?.aborted) throw new ApiError(499, "stopped waiting for the sketch");
      const res = await request(`/api/music/sketches/${encodeURIComponent(job.id)}`);
      job = (await res.json()) as MusicSketchJobOut;
    }
    if (job.state === "failed" || !job.sketch) {
      throw new ApiError(job.errorStatus ?? 502, job.error ?? "the music model did not respond");
    }
    return job.sketch;
  },

  /** The owner's words about a YuE2 song, planned by the agent's model into one edit. */
  async askMusicEdit(id: string, text: string): Promise<MusicEditPlan> {
    const response = await request(
      `/api/music/generated/${encodeURIComponent(id)}/ask`,
      jsonInit("POST", { text }),
    );
    return (await response.json()) as MusicEditPlan;
  },

  /** Split a track into its four stems as a polled job (about a minute on the box's CPU); a
   * track already split comes back at once. `onDone` hears the share done, 0-100. */
  async splitMusicStems(
    id: string,
    opts: { onDone?: (done: number) => void; signal?: AbortSignal } = {},
  ): Promise<GeneratedMusicOut> {
    const started = await request(
      `/api/music/generated/${encodeURIComponent(id)}/stems`,
      jsonInit("POST", {}),
    );
    let job = (await started.json()) as StemJobOut;
    while (job.state === "running") {
      opts.onDone?.(job.done);
      await new Promise((resolve) => setTimeout(resolve, MUSIC_POLL_MS));
      if (opts.signal?.aborted) throw new ApiError(499, "stopped waiting for the split");
      const res = await request(`/api/music/stem-jobs/${encodeURIComponent(job.id)}`);
      job = (await res.json()) as StemJobOut;
    }
    if (job.state === "failed" || !job.track) {
      throw new ApiError(job.errorStatus ?? 502, job.error ?? "the split failed on the box");
    }
    return job.track;
  },

  /** One stem as an MP3, for the Stems tab's live mix. */
  async fetchMusicStem(id: string, stem: MusicStem): Promise<Blob> {
    const response = await request(`/api/music/generated/${encodeURIComponent(id)}/stems/${stem}`);
    return response.blob();
  },

  /** Keep a mix of a split track as a new version of the same take. A stem left out of
   * `gains` keeps its own level; 0 is off, 1 as played, up to 1.5. */
  async mixMusicStems(
    id: string,
    gains: Partial<Record<MusicStem, number>>,
  ): Promise<GeneratedMusicOut> {
    const response = await request(
      `/api/music/generated/${encodeURIComponent(id)}/mix`,
      jsonInit("POST", { gains }),
    );
    return (await response.json()) as GeneratedMusicOut;
  },

  /** A YuE2 song's key, tempo or length changed in its score in code, with no model: the
   *  plan to show, applied like the ask bar's. */
  async reshapeMusic(id: string, change: MusicReshape): Promise<MusicEditPlan> {
    const response = await request(
      `/api/music/generated/${encodeURIComponent(id)}/reshape`,
      jsonInit("POST", change),
    );
    return (await response.json()) as MusicEditPlan;
  },

  /** Cut a seamless loop of whole bars from a stored track, stored as its own FLAC row (the
   * same path as jerv's make_loop). `seamOk` false: the join scored rough. */
  async makeMusicLoop(
    id: string,
    // null loops as much of the track as fits, in whole 4-bar phrases.
    bars: number | null,
  ): Promise<{ track: GeneratedMusicOut; seamOk: boolean }> {
    const response = await request(
      `/api/music/generated/${encodeURIComponent(id)}/loop`,
      jsonInit("POST", { bars }),
    );
    return (await response.json()) as { track: GeneratedMusicOut; seamOk: boolean };
  },

  /** Draft a style caption or lyrics with the agent's model (`POST /music/assist`): Random from
   * scratch, Expand on what the field holds, or Edit it by the owner's own `change`. */
  async assistMusic(body: MusicAssistRequest): Promise<string> {
    const response = await request("/api/music/assist", jsonInit("POST", body));
    return ((await response.json()) as { text: string }).text;
  },

  /** A tempo and key that suit the style and lyrics (`POST /music/assist/frame`). */
  async suggestMusicFrame(
    style: string,
    lyrics: string,
  ): Promise<{ bpm: number; keyscale: string }> {
    const response = await request("/api/music/assist/frame", jsonInit("POST", { style, lyrics }));
    return (await response.json()) as { bpm: number; keyscale: string };
  },

  /** One track, in the library or not: the chat card asks whether its track was added. */
  async getGeneratedMusic(id: string): Promise<GeneratedMusicOut> {
    const response = await request(`/api/music/generated/${encodeURIComponent(id)}`);
    return (await response.json()) as GeneratedMusicOut;
  },

  /** Name, star, tag, or add a track to the library; answers with the track as it now is. */
  async fileGeneratedMusic(id: string, patch: FileMusicRequest): Promise<GeneratedMusicOut> {
    const response = await request(
      `/api/music/generated/${encodeURIComponent(id)}`,
      jsonInit("PATCH", patch),
    );
    return (await response.json()) as GeneratedMusicOut;
  },

  /** Publish a track at its own JShare link; sharing it again hands back the same link. */
  async shareGeneratedMusic(id: string): Promise<ShareItem> {
    const response = await request(
      `/api/music/generated/${encodeURIComponent(id)}/share`,
      jsonInit("POST", {}),
    );
    return (await response.json()) as ShareItem;
  },

  // The card's poll holds one request at a time, so a fetch the phone left hanging across a
  // suspend would freeze it; a bound turns that into a miss it can retry.
  async getGeneratedVideo(id: string): Promise<GeneratedVideoStatus> {
    const response = await request(`/api/videos/${encodeURIComponent(id)}`, {
      signal: abortAfter(10_000),
    });
    return (await response.json()) as GeneratedVideoStatus;
  },

  async getMusicRender(id: string): Promise<MusicRenderStatus> {
    const response = await request(`/api/music/renders/${encodeURIComponent(id)}`);
    return (await response.json()) as MusicRenderStatus;
  },

  /** The card's Stop; `stopped` is false when the render finished first and kept its track. */
  async stopMusicRender(id: string): Promise<{ stopped: boolean }> {
    const response = await request(
      `/api/music/renders/${encodeURIComponent(id)}/stop`,
      jsonInit("POST", {}),
    );
    return (await response.json()) as { stopped: boolean };
  },

  async getGeneratedVideoStrip(id: string): Promise<GeneratedVideoStrip> {
    const response = await request(`/api/videos/${encodeURIComponent(id)}/strip`, {
      signal: abortAfter(20_000),
    });
    return (await response.json()) as GeneratedVideoStrip;
  },

  /** Re-render a draft at standard quality; answers with the NEW video's status. */
  async renderVideoFullQuality(id: string): Promise<GeneratedVideoStatus> {
    const response = await request(
      `/api/videos/${encodeURIComponent(id)}/full-quality`,
      jsonInit("POST", {}),
    );
    return (await response.json()) as GeneratedVideoStatus;
  },

  /** Publish a video at its own JShare link, as a track is shared. */
  async shareGeneratedVideo(id: string): Promise<ShareItem> {
    const response = await request(
      `/api/videos/${encodeURIComponent(id)}/share`,
      jsonInit("POST", {}),
    );
    return (await response.json()) as ShareItem;
  },

  async deleteGeneratedMusic(id: string): Promise<void> {
    await request(`/api/music/generated/${encodeURIComponent(id)}`, { method: "DELETE" });
    void forgetCached(`/api/music/generated/${encodeURIComponent(id)}`);
  },

  // Fetched whole as a Blob (played from an object URL) rather than pointed at by an
  // <audio src>: the route serves no byte ranges, so only a local blob can be scrubbed,
  // and this way the bytes ride the authenticated transport like every other call.
  /** Draw a cover for a track with the on-box image model, from its style and lyrics. A 409
   * means something else is rendering; a 503 that it won't fit beside the language model. */
  async makeMusicCover(id: string): Promise<GeneratedMusicOut> {
    const response = await request(
      `/api/music/generated/${encodeURIComponent(id)}/cover`,
      jsonInit("POST", {}),
    );
    return (await response.json()) as GeneratedMusicOut;
  },

  /** A track's cover PNG, fetched through the authenticated client (an <img src> can't carry
   * the owner's auth). */
  async fetchMusicCover(id: string): Promise<Blob> {
    const response = await request(`/api/music/generated/${encodeURIComponent(id)}/cover`);
    return response.blob();
  },

  /** A fresh cover from the track's own words, as a PNG preview: nothing is kept until
   * `keepMusicCover`. Refused with a sentence while the box renders something else. */
  async paintMusicCover(id: string): Promise<Blob> {
    const response = await request(
      `/api/music/generated/${encodeURIComponent(id)}/cover/paint`,
      jsonInit("POST", {}),
    );
    return response.blob();
  },

  /** A cover changed by `prompt` with the box's edit model, into a preview like a paint's.
   * `source` is an unkept preview to edit; without it the stored cover is edited. */
  async editMusicCover(id: string, prompt: string, source?: Blob): Promise<Blob> {
    const form = new FormData();
    form.append("prompt", prompt);
    if (source) form.append("file", source, source instanceof File ? source.name : "preview.png");
    const response = await request(`/api/music/generated/${encodeURIComponent(id)}/cover/edit`, {
      method: "POST",
      body: form,
    });
    return response.blob();
  },

  /** Keep a picture (a preview, or one the owner chose) as the track's cover. */
  async keepMusicCover(id: string, picture: Blob): Promise<GeneratedMusicOut> {
    const form = new FormData();
    form.append("file", picture, picture instanceof File ? picture.name : "cover.png");
    const response = await request(`/api/music/generated/${encodeURIComponent(id)}/cover`, {
      method: "PUT",
      body: form,
    });
    return (await response.json()) as GeneratedMusicOut;
  },

  /** Name a track with the language model. `onlyIfUnnamed` files the name only on a track
   * with none (the after-render ask); `keep: false` files nothing and returns the track with
   * the suggestion in `title` (Playback's Suggest a name). */
  async nameGeneratedMusic(
    id: string,
    opts: { onlyIfUnnamed?: boolean; keep?: boolean } = {},
  ): Promise<GeneratedMusicOut> {
    const response = await request(
      `/api/music/generated/${encodeURIComponent(id)}/title`,
      jsonInit("POST", { onlyIfUnnamed: opts.onlyIfUnnamed ?? false, keep: opts.keep ?? true }),
    );
    return (await response.json()) as GeneratedMusicOut;
  },

  async fetchChatAttachment(id: string): Promise<Blob> {
    const response = await request(chatAttachmentUrl(id));
    return response.blob();
  },

  /** A track's whole lyric check (`state: none` before any). */
  async getMusicLyrics(id: string): Promise<LyricCheck> {
    const response = await request(`/api/music/generated/${encodeURIComponent(id)}/lyrics`);
    return (await response.json()) as LyricCheck;
  },

  /** Check a track's lyrics again, in the background; poll `getMusicLyrics`. */
  async checkMusicLyrics(id: string): Promise<LyricCheck> {
    const response = await request(
      `/api/music/generated/${encodeURIComponent(id)}/lyrics`,
      jsonInit("POST", {}),
    );
    return (await response.json()) as LyricCheck;
  },

  async fetchMusicAudio(id: string): Promise<Blob> {
    const response = await request(`/api/music/generated/${encodeURIComponent(id)}/audio`);
    return response.blob();
  },

  // ----- JPet: the wall pet, one server-authoritative state both surfaces render -----
  async getPet(): Promise<PetState> {
    const response = await request("/api/pet");
    return (await response.json()) as PetState;
  },
  async sendPetCommand(command: PetCommand): Promise<PetState> {
    const response = await request("/api/pet/command", jsonInit("POST", command));
    return (await response.json()) as PetState;
  },
  // Subscribe to the live pet stream (SSE, `data: <json>\n\n` frames, like /api/chat):
  // an initial snapshot then every change. Iterate under an AbortController; the
  // caller's useEffect cleanup aborts to unsubscribe.
  async *petStream(signal?: AbortSignal): AsyncGenerator<PetState> {
    const response = await request("/api/pet/stream", signal ? { signal } : {});
    if (!response.body) return;
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let boundary = buffer.indexOf("\n\n");
        while (boundary !== -1) {
          const frame = buffer.slice(0, boundary);
          buffer = buffer.slice(boundary + 2);
          const line = frame.split("\n").find((l) => l.startsWith("data:"));
          const jsonText = line?.slice("data:".length).trim();
          if (jsonText) {
            try {
              yield JSON.parse(jsonText) as PetState;
            } catch {
              // skip a malformed frame; the next snapshot supersedes it
            }
          }
          boundary = buffer.indexOf("\n\n");
        }
      }
    } finally {
      reader.releaseLock();
    }
  },
  // THE FLEET, AS EACH PANEL LAST DESCRIBED ITSELF. Owner-only. The box computes `age_s`
  // rather than leaving this surface to subtract a server timestamp from a phone clock: the
  // two disagree by minutes on a phone that has been asleep, and "last seen four minutes in
  // the future" is how a working fleet looks broken.
  async panelStatus(): Promise<PanelStatuses> {
    const response = await request("/api/endpoint/status");
    return (await response.json()) as PanelStatuses;
  },

  async panelBattery(
    deviceId: string,
    seconds: number,
    buckets: number,
  ): Promise<PanelBatteryHistory> {
    const response = await request(
      `/api/endpoint/panels/${encodeURIComponent(deviceId)}/battery?seconds=${seconds}&buckets=${buckets}`,
    );
    return (await response.json()) as PanelBatteryHistory;
  },

  // A LOOK AT A LIVE PANEL, without a debug token: the box queues it, the panel collects it on
  // its 3 s pickup, and `panelLookResult` long-polls (≤ 25 s a call) for its answer.
  async panelLook(deviceId: string, what: PanelLookWhat): Promise<{ request_id: string }> {
    const response = await request(
      `/api/panel/look/${encodeURIComponent(deviceId)}`,
      jsonInit("POST", { what }),
    );
    return (await response.json()) as { request_id: string };
  },

  async panelLookResult(
    deviceId: string,
    requestId: string,
    waitS: number,
  ): Promise<PanelLookResult> {
    const response = await request(
      `/api/panel/look/${encodeURIComponent(deviceId)}/${encodeURIComponent(requestId)}?wait=${waitS}`,
    );
    return (await response.json()) as PanelLookResult;
  },

  // THE SHARED PANEL KNOBS. Owner-only, and until now reachable ONLY from the debug console —
  // which needs a token, which the owner has to be handed. That is the same no-terminal gap
  // (CLAUDE.md #10) that hid revoke on the Location screen, so the controls come with the
  // setting rather than after it.
  async endpointSettings(): Promise<EndpointSettings> {
    const response = await request("/api/endpoint/settings");
    return (await response.json()) as EndpointSettings;
  },

  async setEndpointSettings(body: EndpointSettings): Promise<EndpointSettings> {
    const response = await request("/api/endpoint/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    return (await response.json()) as EndpointSettings;
  },

  // NAME A PANEL, with no cable and no re-flash. The name lives on the BOX — `/flash` writes
  // `panel <name>` onto the device key — so a unit enrolled without one answers to "the other
  // one" until this is used. Moves EVERY key under the old label, which is why `keys` comes back.
  async renamePanel(deviceId: string, name: string): Promise<PanelRenamed> {
    const response = await request(`/api/jpanel/panels/${encodeURIComponent(deviceId)}/name`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    });
    return (await response.json()) as PanelRenamed;
  },

  // WHAT THIS PANEL'S PET IS CALLED AND WHAT IT LOOKS LIKE. Read before showing the form, so the
  // PWA opens on the truth rather than on a default that would overwrite a real setting the
  // moment the owner pressed save.
  async panelAppearance(deviceId: string): Promise<PanelAppearance> {
    const response = await request(
      `/api/endpoint/panels/${encodeURIComponent(deviceId)}/appearance`,
    );
    return (await response.json()) as PanelAppearance;
  },

  async setPanelAppearance(deviceId: string, body: PanelAppearance): Promise<PanelAppearance> {
    const response = await request(
      `/api/endpoint/panels/${encodeURIComponent(deviceId)}/appearance`,
      {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      },
    );
    return (await response.json()) as PanelAppearance;
  },

  async panelAgentAccess(deviceId: string): Promise<PanelAgentAccess> {
    const response = await request(`/api/endpoint/panels/${encodeURIComponent(deviceId)}/agent`);
    return (await response.json()) as PanelAgentAccess;
  },

  // A refusal is an ANSWER here, not a failure: the box turns a notice away at the door and the
  // reason (quiet hours until 06:30) is what the owner needs to read, so it is returned whole
  // rather than flattened into an ApiError's message.
  async sendPanelNotice(body: PanelNoticeIn): Promise<PanelNoticeResult> {
    const transport = await getTransport();
    const response = await transport("/api/panel/notify", {
      credentials: "same-origin",
      ...jsonInit("POST", body),
    });
    if (response.status === 401) {
      unauthorizedHandler?.();
      throw new ApiError(401, "Not authenticated");
    }
    const data = (await response.json().catch(() => ({}))) as Record<string, unknown>;
    if (response.ok) return { sent: data as { id: string; panel: string } };
    const detail = data.detail;
    const refused =
      detail && typeof detail === "object"
        ? (detail as { reason?: unknown; until?: unknown })
        : { reason: typeof detail === "string" ? detail : `HTTP ${response.status}` };
    const seen = (refused as { last_seen_s?: unknown }).last_seen_s;
    return {
      refused: {
        status: response.status,
        reason: String(refused.reason ?? response.status),
        ...(typeof refused.until === "string" ? { until: refused.until } : {}),
        ...(typeof seen === "number" ? { last_seen_s: seen } : {}),
      },
    };
  },

  async panelNotice(id: string, waitS: number): Promise<PanelNoticeOut> {
    const response = await request(`/api/panel/notify/${encodeURIComponent(id)}?wait=${waitS}`);
    return (await response.json()) as PanelNoticeOut;
  },

  async panelNotices(deviceId: string, limit = 100): Promise<PanelNoticeList> {
    const q = `device_id=${encodeURIComponent(deviceId)}&limit=${limit}`;
    const response = await request(`/api/panel/notify?${q}`);
    return (await response.json()) as PanelNoticeList;
  },

  async previewPanelNotice(imageB64: string, mode: "full" | "banner"): Promise<PanelNoticePreview> {
    const response = await request(
      "/api/panel/notify/preview",
      jsonInit("POST", { image_b64: imageB64, image_mode: mode }),
    );
    return (await response.json()) as PanelNoticePreview;
  },

  /** Unsend. A notice that has already ended answers 409 `already_finished`; the caller reads
   *  it again rather than treating that as a failure. */
  async withdrawPanelNotice(id: string): Promise<PanelNoticeOut> {
    const response = await request(
      `/api/panel/notify/${encodeURIComponent(id)}/withdraw`,
      jsonInit("POST", {}),
    );
    return (await response.json()) as PanelNoticeOut;
  },

  async panelNoticeImage(id: string, w: number): Promise<Blob> {
    return (await request(panelNoticeImageUrl(id, w))).blob();
  },

  async homeNetwork(): Promise<HomeNetSummary> {
    return (await (await request("/api/home-network")).json()) as HomeNetSummary;
  },

  async homeNetworkDevice(ip: string): Promise<HomeNetDeviceDetail> {
    const response = await request(`/api/home-network/devices/${encodeURIComponent(ip)}`);
    return (await response.json()) as HomeNetDeviceDetail;
  },

  async homeNetworkQueries(opts: {
    client?: string;
    blocked?: boolean;
    limit?: number;
  }): Promise<HomeNetQueries> {
    const q = new URLSearchParams();
    if (opts.client) q.set("client", opts.client);
    if (opts.blocked) q.set("blocked", "true");
    q.set("limit", String(opts.limit ?? 50));
    return (await (await request(`/api/home-network/queries?${q}`)).json()) as HomeNetQueries;
  },

  /** `minutes` pauses blocking for that long; 0 is until it is turned back on. */
  async setHomeNetworkProtection(enabled: boolean, minutes = 0): Promise<boolean> {
    const response = await request(
      "/api/home-network/protection",
      jsonInit("POST", { enabled, minutes }),
    );
    return ((await response.json()) as { protection_enabled: boolean }).protection_enabled;
  },

  async homeNetworkRules(): Promise<HomeNetRules> {
    return (await (await request("/api/home-network/rules")).json()) as HomeNetRules;
  },

  async setHomeNetworkRule(domain: string, action: HomeNetRuleAction): Promise<HomeNetRules> {
    const response = await request("/api/home-network/rules", jsonInit("POST", { domain, action }));
    return (await response.json()) as HomeNetRules;
  },

  async nameHomeNetworkDevice(ip: string, name: string): Promise<void> {
    await request(
      `/api/home-network/devices/${encodeURIComponent(ip)}/name`,
      jsonInit("POST", { name }),
    );
  },

  async lanDevices(range: "24h" | "7d" = "24h"): Promise<LanDevices> {
    return (await (await request(`/api/lan-devices?range=${range}`)).json()) as LanDevices;
  },

  async lanDeviceSpans(id: string, since: string): Promise<LanSpan[]> {
    const q = new URLSearchParams({ since });
    const response = await request(`/api/lan-devices/${encodeURIComponent(id)}/spans?${q}`);
    return ((await response.json()) as { spans: LanSpan[] }).spans;
  },

  async addLanDevice(body: LanDeviceInput): Promise<LanDevice> {
    return (await (await request("/api/lan-devices", jsonInit("POST", body))).json()) as LanDevice;
  },

  async changeLanDevice(
    id: string,
    patch: Partial<
      Pick<LanDevice, "name" | "offline_after_s" | "notify_offline" | "notify_online">
    >,
  ): Promise<LanDevice> {
    const response = await request(
      `/api/lan-devices/${encodeURIComponent(id)}`,
      jsonInit("PATCH", patch),
    );
    return (await response.json()) as LanDevice;
  },

  /** Stop watching it; its history is deleted with it. */
  async removeLanDevice(id: string): Promise<void> {
    await request(`/api/lan-devices/${encodeURIComponent(id)}`, {
      method: "DELETE",
    });
  },

  /** Who is on the Wi-Fi right now (~10 s), for the picker only. */
  async discoverLanDevices(): Promise<LanDiscovery> {
    return (await (
      await request("/api/lan-devices/discover", { method: "POST" })
    ).json()) as LanDiscovery;
  },

  async castTvs(): Promise<CastTvs> {
    return (await (await request("/api/cast/tvs")).json()) as CastTvs;
  },

  // Like a panel notice, a refusal is an answer the owner reads (a field too long, a picture
  // that is not one), so it comes back whole rather than as an ApiError.
  async castSend(body: CastSendIn): Promise<CastSendResult> {
    return await castPost("/api/cast/send", body);
  },

  /** A finished render on the chosen TVs, played at its own quality (the video card's Cast
   *  button). Refused with a reason for one still rendering (`not_ready`) or a file a TV
   *  can't be sent (`bad_video`). */
  async castVideo(videoId: string, tvIds: string[]): Promise<CastSendResult> {
    return await castPost("/api/cast/video", { video_id: videoId, tv_ids: tvIds });
  },

  async castSent(limit = 30): Promise<CastNoticeList> {
    return (await (await request(`/api/cast/sent?limit=${limit}`)).json()) as CastNoticeList;
  },

  async castNow(): Promise<CastNow[]> {
    return ((await (await request("/api/cast/now")).json()) as { casts: CastNow[] }).casts;
  },

  /** Take a cast down, on every TV showing it or on `tvIds` alone. */
  async castStop(
    id: string,
    tvIds?: string[],
  ): Promise<{ id: string; stopped: Record<string, boolean> }> {
    const response = await request(
      `/api/cast/${encodeURIComponent(id)}/stop`,
      jsonInit("POST", tvIds ? { tv_ids: tvIds } : {}),
    );
    return (await response.json()) as { id: string; stopped: Record<string, boolean> };
  },

  /** The remote: play, pause, seek (`seconds` from the start), jump (`seconds`, negative is
   *  back), mute or unmute, while this cast is the one on that TV's screen. */
  async castControl(
    id: string,
    tvId: string,
    op: CastControlOp,
    seconds?: number,
  ): Promise<CastControl> {
    const response = await request(
      `/api/cast/${encodeURIComponent(id)}/control`,
      jsonInit("POST", seconds === undefined ? { tv_id: tvId, op } : { tv_id: tvId, op, seconds }),
    );
    return (await response.json()) as CastControl;
  },

  /** Start reading a report aloud on a TV; the job is followed with `castBriefingJob`. */
  async castBriefing(tvId: string, reportMd: string, title: string): Promise<BriefingCast> {
    const response = await request(
      "/api/cast/briefing",
      jsonInit("POST", { tv_id: tvId, report_md: reportMd, title }),
    );
    return (await response.json()) as BriefingCast;
  },

  /** Call off a briefing still being made: it never goes to the TV. */
  async castBriefingCancel(id: string): Promise<void> {
    await request(`/api/cast/briefing/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  async castBriefingJob(id: string): Promise<BriefingCast> {
    return (await (
      await request(`/api/cast/briefing/${encodeURIComponent(id)}`)
    ).json()) as BriefingCast;
  },

  /** Read a TV's volume, or set it (0-100), while this cast is the one on its screen. */
  async castVolume(id: string, tvId: string, level?: number): Promise<CastVolume> {
    const response = await request(
      `/api/cast/${encodeURIComponent(id)}/volume`,
      jsonInit("POST", level === undefined ? { tv_id: tvId } : { tv_id: tvId, level }),
    );
    return (await response.json()) as CastVolume;
  },

  async setPanelAgentAccess(deviceId: string, agentAccess: boolean): Promise<PanelAgentAccess> {
    const response = await request(`/api/endpoint/panels/${encodeURIComponent(deviceId)}/agent`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ agent_access: agentAccess }),
    });
    return (await response.json()) as PanelAgentAccess;
  },

  async panelAlarms(deviceId: string): Promise<PanelAlarms> {
    const response = await request(`/api/endpoint/panels/${encodeURIComponent(deviceId)}/alarms`);
    return (await response.json()) as PanelAlarms;
  },

  async addPanelAlarm(deviceId: string, body: PanelAlarmIn): Promise<PanelAlarm> {
    const response = await request(
      `/api/endpoint/panels/${encodeURIComponent(deviceId)}/alarms`,
      jsonInit("POST", body),
    );
    return (await response.json()) as PanelAlarm;
  },

  async setPanelAlarm(deviceId: string, id: number, body: PanelAlarmIn): Promise<PanelAlarm> {
    const response = await request(
      `/api/endpoint/panels/${encodeURIComponent(deviceId)}/alarms/${id}`,
      jsonInit("PUT", body),
    );
    return (await response.json()) as PanelAlarm;
  },

  async deletePanelAlarm(deviceId: string, id: number): Promise<void> {
    await request(`/api/endpoint/panels/${encodeURIComponent(deviceId)}/alarms/${id}`, {
      method: "DELETE",
    });
  },

  /** One test notification down the real path; `listening` is how many phone streams took it. */
  async sendTestNotification(): Promise<{ channel: string; listening: number }> {
    const response = await request("/api/notifications/test", jsonInit("POST", {}));
    return (await response.json()) as { channel: string; listening: number };
  },

  /** `replies`: "jerv answered" pop-ups for chats the owner wrote in. */
  async notificationSettings(): Promise<{ replies: boolean }> {
    return (await (await request("/api/notifications/settings")).json()) as { replies: boolean };
  },

  async setNotificationSettings(body: { replies: boolean }): Promise<{ replies: boolean }> {
    const response = await request("/api/notifications/settings", jsonInit("PUT", body));
    return (await response.json()) as { replies: boolean };
  },

  async panelSettings(deviceId: string): Promise<PanelSettingsOut> {
    const response = await request(`/api/endpoint/panels/${encodeURIComponent(deviceId)}/settings`);
    return (await response.json()) as PanelSettingsOut;
  },

  /** Queued on the box until the panel takes it, however long it is offline. */
  async setPanelSettings(deviceId: string, changes: PanelSettingValues): Promise<PanelSettingsOut> {
    const response = await request(
      `/api/endpoint/panels/${encodeURIComponent(deviceId)}/settings`,
      jsonInit("PUT", { changes }),
    );
    return (await response.json()) as PanelSettingsOut;
  },

  // STOP A UNIT WORKING, from the screen the owner watches it on. Revokes every live key for
  // that name, which is what the row means: the fleet collapses a panel's flashes into one
  // row, so revoking it retires the unit rather than the single key the row was drawn from.
  async revokePanel(deviceId: string): Promise<PanelRevoked> {
    const response = await request(`/api/endpoint/panels/${encodeURIComponent(deviceId)}/revoke`, {
      method: "POST",
    });
    return (await response.json()) as PanelRevoked;
  },

  // ===== jpanel messages (docs/plans/JPANEL_PLAN.md §3b) =====
  // Owner-only. One list grouped by panel, newest first, with the unplayed count per
  // panel already summed by the box — the PWA never counts it from the page it happens
  // to be holding, which would drop to zero the moment `limit` truncated a thread.
  /** What the children have been saying to the pet, grouped by the panel that heard it. */
  async jpanelChats(limit?: number): Promise<JpanelChats> {
    const q = limit === undefined ? "" : `?limit=${encodeURIComponent(limit)}`;
    const response = await request(`/api/jpanel/chats${q}`);
    return (await response.json()) as JpanelChats;
  },

  /** Clear one panel's conversations, or every panel's when `device` is omitted. */
  async jpanelClearChats(device?: string): Promise<JpanelCleared> {
    const q = device === undefined ? "" : `?device=${encodeURIComponent(device)}`;
    const response = await request(`/api/jpanel/chats${q}`, { method: "DELETE" });
    return (await response.json()) as JpanelCleared;
  },

  async jpanelMessages(limit?: number): Promise<JpanelMessages> {
    const q = limit === undefined ? "" : `?limit=${encodeURIComponent(limit)}`;
    const response = await request(`/api/jpanel/messages${q}`);
    return (await response.json()) as JpanelMessages;
  },

  // Text only, and deliberately: a four-year-old cannot type and a parent at work cannot
  // play audio out loud, so the PWA composes text that the box speaks to them, and never
  // uploads a recording. The typed text comes back as the transcript so both ends agree
  // about what was said.
  async sendJpanelMessage(toDevice: string, text: string): Promise<JpanelMessage> {
    const response = await request(
      "/api/jpanel/messages",
      jsonInit("POST", { to_device: toDevice, text }),
    );
    return (await response.json()) as JpanelMessage;
  },

  // DAD'S ACTUAL VOICE, which is the other half of composing and not a variant of the one
  // above. The owner: *"PWA should also be able to actually send audio, a voice message, that
  // have the option to send text that gets rendered."*
  //
  // A synthesized voice reading a father's words is not the same object as his voice — the
  // whole design already turns on that, which is why `DAD_VOICE` exists at all. For a child
  // who cannot read, a real recording is the only version that carries who it is from.
  //
  // Raw 16 kHz mono s16 in the body, the SAME format a panel uploads, converted in the
  // browser by `voiceMessage.ts` — see that file for why the box does not decode webm.
  async sendJpanelVoice(toDevice: string, pcm: ArrayBuffer): Promise<JpanelMessage> {
    const response = await request(
      `/api/jpanel/messages/audio?to_device=${encodeURIComponent(toDevice)}`,
      {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body: pcm,
      },
    );
    return (await response.json()) as JpanelMessage;
  },

  // Hold-to-dictate: one phrase the composer heard, as raw 16 kHz mono s16, and the words the
  // box's own speech-to-text made of it (`dictation.ts` says why the box and not the browser).
  async dictate(pcm: ArrayBuffer): Promise<string> {
    const response = await request("/api/dictate", {
      method: "POST",
      headers: { "Content-Type": "application/octet-stream" },
      body: pcm,
      // Phrases are delivered in order, so one hung request would hold every later phrase
      // and command behind it; past the box's own 20 s limit it is given up as unheard.
      // A controller, not `AbortSignal.timeout`, which Safari before 16 lacks.
      signal: abortAfter(25_000),
    });
    return ((await response.json()) as { text: string }).text;
  },

  // One phrase streamed to the box while it is said (`liveDictation.ts`), tagged with its
  // listening and number so the box's live words for it reach `/api/dictate/live`; the words
  // come back on this request once the phrase ends. Rejects where the browser can't stream a
  // request body (HTTP/1.1, an older engine), and the caller then sends the phrase whole.
  async dictateStream(
    listen: string,
    n: number,
    body: ReadableStream<Uint8Array>,
    signal: AbortSignal,
  ): Promise<string> {
    const init = {
      method: "POST",
      headers: { "Content-Type": "application/octet-stream" },
      body,
      // Required to send a stream as a request body; not yet in TypeScript's RequestInit.
      duplex: "half",
      signal,
    } as RequestInit;
    const response = await request(`/api/dictate?listen=${listen}&n=${n}`, init);
    return ((await response.json()) as { text: string }).text;
  },

  // Dictation's two engines (Models → Speech): which one hears dictation, and whether each is
  // baked into the box and loaded. One is chosen; neither is downloaded or removed here.
  async dictationEngines(): Promise<DictationEngines> {
    const response = await request("/api/dictate/engines");
    return (await response.json()) as DictationEngines;
  },

  async chooseDictationEngine(id: DictationEngineId): Promise<DictationEngines> {
    const response = await request("/api/dictate/engine", jsonInit("PUT", { id }));
    return (await response.json()) as DictationEngines;
  },

  // How smoothly this device drew one streamed reply (`frameMeter.ts`). Best-effort: a lost
  // reading is not worth a word to the owner.
  async reportStreamFrames(reading: StreamFrames): Promise<void> {
    await request("/api/client/stream-frames", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(reading),
    }).catch(() => undefined);
  },

  // NAME A PANEL, WITH NO CABLE. A panel's name lives on the box — `/flash` writes
  // `panel <name>` onto the device key it mints — so a unit enrolled without one announces
  // itself to its sibling as "the other one" until somebody re-flashes it over USB. This is
  // what removes that cable (CLAUDE.md #10).
  //
  // `keys` comes back because the answer is routinely not one: every flash mints a fresh key
  // and nothing retires the old one, so a panel flashed four times is four principals carrying
  // one label, and all of them move together or the roster grows a second, unreachable panel.
  async renameJpanelPanel(
    deviceId: string,
    name: string,
  ): Promise<{ device_id: string; name: string; keys: number }> {
    const response = await request(
      `/api/jpanel/panels/${encodeURIComponent(deviceId)}/name`,
      jsonInit("POST", { name }),
    );
    return (await response.json()) as { device_id: string; name: string; keys: number };
  },

  // Clear one panel's conversation. The box refuses to delete a message a child has not heard
  // yet (JPANEL_PLAN.md §5: a message nobody heard must not evaporate), and returns how many
  // it kept so this surface can SAY so — a clear that silently leaves rows behind is worse
  // than one that refuses.
  async clearJpanelHistory(toDevice: string): Promise<JpanelCleared> {
    const response = await request(`/api/jpanel/messages?device=${encodeURIComponent(toDevice)}`, {
      method: "DELETE",
    });
    return (await response.json()) as JpanelCleared;
  },

  // What clears the unplayed badge. Reading is the interaction this surface is built
  // around — the transcript is the content — so a message counts as heard once the owner
  // has actually seen it, not only when the audio was played. Idempotent on the box, and
  // it keeps the FIRST timestamp, so a second look never rewrites when he saw it.
  async markJpanelPlayed(id: string): Promise<void> {
    await request(`/api/jpanel/messages/${encodeURIComponent(id)}/played`, { method: "POST" });
  },

  // ===== Room endpoints (the ESP32-S3 panels) =====
  // Owner-only. `GET /ports` is the one worth calling first: on a box with no terminal it
  // is the only way to tell "the panel is not enumerating" from "the flasher container
  // cannot see it", and the two have completely different fixes.
  async getEndpointPorts(): Promise<EndpointPorts> {
    const response = await request("/api/endpoint/ports");
    return (await response.json()) as EndpointPorts;
  },

  // Which firmware this box would flash. There is only ever one — the images committed in
  // `firmware/dist/`, which arrive with every Ops -> Update like the rest of the box — so
  // there is no "installed vs available" to reconcile and nothing to sync.
  // Empty on a box that predates the board list (404), so the Flash tab falls back to the
  // one board it always flashed rather than refusing to flash at all.
  async getEndpointBoards(): Promise<EndpointBoard[]> {
    try {
      const response = await request("/api/endpoint/boards");
      return (await response.json()) as EndpointBoard[];
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) return [];
      throw e;
    }
  },

  async getEndpointFirmware(): Promise<EndpointFirmware | null> {
    // `request` throws on any non-2xx, so an absent firmware has to be caught rather than
    // read off the response. It is a real state rather than a failure (a checkout with no
    // built images), and treating it as one made the port list look empty on a box that
    // could see a panel perfectly well.
    try {
      const response = await request("/api/endpoint/firmware");
      return (await response.json()) as EndpointFirmware;
    } catch (e) {
      if (e instanceof ApiError && (e.status === 404 || e.status === 503)) return null;
      throw e;
    }
  },

  // The panel's OWN console, streamed as plain text lines. Everything else on this
  // surface reports what the box saw; this is the only view from the panel's side, and
  // the only way to find out why a panel that polls happily is not updating.
  async *monitorEndpoint(
    port: string,
    opts: { seconds?: number; reset?: boolean } = {},
    signal?: AbortSignal,
  ): AsyncGenerator<string> {
    const q = new URLSearchParams({
      port,
      seconds: String(opts.seconds ?? 120),
      reset: opts.reset ? "1" : "0",
    });
    const response = await request(`/api/endpoint/monitor?${q}`, {
      ...(signal ? { signal } : {}),
    });
    if (!response.body) return;
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let nl = buffer.indexOf("\n");
        while (nl !== -1) {
          yield buffer.slice(0, nl);
          buffer = buffer.slice(nl + 1);
          nl = buffer.indexOf("\n");
        }
      }
    } finally {
      reader.releaseLock();
    }
    if (buffer) yield buffer;
  },

  // The flash log, streamed as plain text lines. A flash takes tens of seconds and the
  // owner is watching a phone, so this yields as it arrives rather than resolving at the
  // end. The sidecar reports failure as a final `FAILED: …` LINE, not as a status code —
  // the response has already begun by the time esptool can fail.
  async *flashEndpoint(body: FlashRequest, signal?: AbortSignal): AsyncGenerator<string> {
    const response = await request("/api/endpoint/flash", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      ...(signal ? { signal } : {}),
    });
    if (!response.body) return;
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let nl = buffer.indexOf("\n");
        while (nl !== -1) {
          yield buffer.slice(0, nl);
          buffer = buffer.slice(nl + 1);
          nl = buffer.indexOf("\n");
        }
      }
      if (buffer.trim()) yield buffer;
    } finally {
      reader.releaseLock();
    }
  },

  // ===== Crisis drills =====
  async drillScenarios(): Promise<DrillScenario[]> {
    return (await (await request("/api/drills/scenarios")).json()) as DrillScenario[];
  },

  async drillRuns(limit = 20): Promise<DrillRun[]> {
    return (await (await request(`/api/drills?limit=${limit}`)).json()) as DrillRun[];
  },

  async drillRun(number: number): Promise<DrillRunDetail> {
    return (await (await request(`/api/drills/${number}`)).json()) as DrillRunDetail;
  },

  /** Starts a drill on the drill clock of `timezone`; 409 while another is running. */
  async startDrill(scenario: string, timezone?: string): Promise<number> {
    const response = await request("/api/drills", jsonInit("POST", { scenario, timezone }));
    return ((await response.json()) as { number: number }).number;
  },

  /** Judges a finished run again, in the background; 409 while a drill or a judge runs. */
  async rejudgeDrill(number: number): Promise<void> {
    await request(`/api/drills/${number}/judge`, { method: "POST" });
  },

  async stopDrill(): Promise<boolean> {
    const response = await request("/api/drills/stop", { method: "POST" });
    return ((await response.json()) as { stopped: boolean }).stopped;
  },

  // ===== Sci-fi RPG (owner routes, SCIFI_RPG_PLAN.md §11) =====
  async rpgPersonas(): Promise<RpgPersona[]> {
    return (await (await request("/api/rpg/personas")).json()) as RpgPersona[];
  },

  async rpgGames(): Promise<RpgGame[]> {
    return (await (await request("/api/rpg/games")).json()) as RpgGame[];
  },

  async rpgGame(id: number, after?: number): Promise<RpgGame> {
    const tail = after === undefined ? "" : `?after=${after}`;
    return (await (await request(`/api/rpg/games/${id}${tail}`)).json()) as RpgGame;
  },

  /** `start`, `pause` or `resume`; a 202 means the game waits for the long-run slot. */
  async rpgLifecycle(id: number, act: "start" | "pause" | "resume"): Promise<void> {
    await request(`/api/rpg/games/${id}/${act}`, { method: "POST" });
  },

  async rpgMove(id: number, pendingId: string, text: string): Promise<void> {
    await request(`/api/rpg/games/${id}/move`, jsonInit("POST", { pending_id: pendingId, text }));
  },

  /** Out-of-character table talk while the game waits on the owner; never ends a turn. */
  async rpgTalk(id: number, text: string, to: RpgTalkTo): Promise<void> {
    await request(`/api/rpg/games/${id}/talk`, jsonInit("POST", { text, to }));
  },

  /** A line in character on the owner's turn that does not end it. */
  async rpgSay(id: number, pendingId: string, text: string): Promise<void> {
    await request(`/api/rpg/games/${id}/say`, jsonInit("POST", { pending_id: pendingId, text }));
  },

  async rpgRollChoose(id: number, pendingId: string, choice: RpgChoice): Promise<void> {
    await request(
      `/api/rpg/games/${id}/roll/choose`,
      jsonInit("POST", { pending_id: pendingId, ...choice }),
    );
  },

  async rpgRollPick(id: number, pendingId: string, section: number): Promise<RpgPickResult> {
    const response = await request(
      `/api/rpg/games/${id}/roll/pick`,
      jsonInit("POST", { pending_id: pendingId, section }),
    );
    return (await response.json()) as RpgPickResult;
  },

  async rpgHelp(id: number, pendingId: string, help: boolean): Promise<void> {
    await request(`/api/rpg/games/${id}/help`, jsonInit("POST", { pending_id: pendingId, help }));
  },

  /** Ask the DM out of character; the answer is never a turn. `retracted`: the question showed
   *  the DM's last words were a mistake, so it took them back and is saying its turn again.
   *  409 while an earlier question is still being answered. */
  async rpgAsk(
    id: number,
    text: string,
  ): Promise<{ answer: string; retracted: boolean; thinking?: string }> {
    const response = await request(`/api/rpg/games/${id}/ask`, jsonInit("POST", { text }));
    return (await response.json()) as { answer: string; retracted: boolean; thinking?: string };
  },

  async rpgPictures(id: number): Promise<RpgPictures> {
    return (await (await request(`/api/rpg/games/${id}/pictures`)).json()) as RpgPictures;
  },

  /** The game's switch for the pictures the GM paints; from the GM's next turn on. */
  async rpgSetPictures(id: number, on: boolean): Promise<boolean> {
    const response = await request(`/api/rpg/games/${id}/pictures/on`, jsonInit("PUT", { on }));
    return ((await response.json()) as { on: boolean }).on;
  },

  /** "Picture this": paint `what`, or the GM's newest words when empty. 409 while one is still
   *  painting, 503 when the box can't paint. */
  async rpgAskPicture(id: number, what = ""): Promise<RpgPicture> {
    const response = await request(`/api/rpg/games/${id}/pictures`, jsonInit("POST", { what }));
    return (await response.json()) as RpgPicture;
  },

  /** Vesper's voice, her NPC pools and every roster character's voice. */
  async rpgVoices(): Promise<RpgVoices> {
    return (await (await request("/api/rpg/voices")).json()) as RpgVoices;
  },

  async rpgSetVoices(body: RpgVoicesIn): Promise<RpgVoices> {
    const response = await request("/api/rpg/voices", jsonInit("PUT", body));
    return (await response.json()) as RpgVoices;
  },

  /** The game's lines from transcript index `start` on, each part in its speaker's voice. A
   *  start past the end reads none and says where the transcript ends. */
  async rpgVoiceScript(id: number, start: number): Promise<RpgVoiceScript> {
    const response = await request(`/api/rpg/games/${id}/voice?start=${start}`);
    return (await response.json()) as RpgVoiceScript;
  },

  /** The game's NPCs and their voices, for the Cast sheet. */
  async rpgCast(id: number): Promise<RpgCast> {
    return (await (await request(`/api/rpg/games/${id}/cast`)).json()) as RpgCast;
  },

  /** One NPC's voice, kept for the rest of the campaign. */
  async rpgSetCastVoice(id: number, key: string, voice: string): Promise<RpgCastMember> {
    const response = await request(
      `/api/rpg/games/${id}/cast/${encodeURIComponent(key)}`,
      jsonInit("PUT", { voice }),
    );
    return (await response.json()) as RpgCastMember;
  },

  /** The game's switch for reading the table aloud. */
  async rpgSetVoice(id: number, on: boolean): Promise<boolean> {
    const response = await request(`/api/rpg/games/${id}/voice/on`, jsonInit("PUT", { on }));
    return ((await response.json()) as { on: boolean }).on;
  },

  /** Whether every game call's thinking is kept for the owner, and each call's level. */
  async rpgThinking(): Promise<RpgThinking> {
    const response = await request("/api/rpg/thinking");
    return (await response.json()) as RpgThinking;
  },

  /** Sets either half; an effort of null goes back to its default. */
  async rpgSetThinking(body: {
    show?: boolean;
    efforts?: Partial<Record<RpgEffortName, RpgEffortLevel | null>>;
  }): Promise<RpgThinking> {
    const response = await request("/api/rpg/thinking", jsonInit("PUT", body));
    return (await response.json()) as RpgThinking;
  },

  async rpgTakeSeat(id: number, seat: string): Promise<void> {
    await request(`/api/rpg/games/${id}/seats/${seat}/take`, { method: "POST" });
  },

  async rpgHandSeat(id: number, seat: string, persona: string): Promise<void> {
    await request(`/api/rpg/games/${id}/seats/${seat}/hand`, jsonInit("POST", { persona }));
  },
  /** Lets someone else play one crew seat (§3b). Minting a second live link for the same seat
   *  revokes the first; the seat becomes a guest seat until the link is revoked. */
  async rpgMintSeatLink(
    id: number,
    seat: string,
    hours: number,
    turnBudget: number,
  ): Promise<RpgSeatLinkMinted> {
    const response = await request(
      `/api/rpg/games/${id}/seats/${encodeURIComponent(seat)}/link`,
      jsonInit("POST", { hours, turn_budget: turnBudget }),
    );
    return (await response.json()) as RpgSeatLinkMinted;
  },

  async rpgSeatLinks(id: number): Promise<RpgSeatLink[]> {
    return (await (await request(`/api/rpg/games/${id}/links`)).json()) as RpgSeatLink[];
  },

  async rpgRevokeSeatLink(linkId: string): Promise<void> {
    await request(`/api/rpg/links/${encodeURIComponent(linkId)}`, { method: "DELETE" });
  },
  // ===== RPG roster, intake and campaigns (§11, A's and D's routes) =====
  async rpgSettings(): Promise<RpgSetting[]> {
    return (await (await request("/api/rpg/settings")).json()) as RpgSetting[];
  },

  async rpgCharacters(): Promise<RpgCharacter[]> {
    return (await (await request("/api/rpg/characters")).json()) as RpgCharacter[];
  },

  /** A character's notes in one campaign, oldest first; 404 when it isn't enrolled there. */
  async rpgCampaignLog(campaign: number, character: number): Promise<RpgLogEntry[]> {
    const url = `/api/rpg/campaigns/${campaign}/characters/${character}/log`;
    return (await (await request(url)).json()) as RpgLogEntry[];
  },

  async rpgAddCampaignLog(
    campaign: number,
    character: number,
    text: string,
  ): Promise<RpgLogEntry[]> {
    const url = `/api/rpg/campaigns/${campaign}/characters/${character}/log`;
    return (await (await request(url, jsonInit("POST", { text }))).json()) as RpgLogEntry[];
  },

  /** Rewrite entry `index`, or delete it with `text` null. `was` is the text the screen showed:
   *  a 409 means the log changed elsewhere or dropped its oldest line, so reload and retry. */
  async rpgEditCampaignLog(
    campaign: number,
    character: number,
    index: number,
    was: string,
    text: string | null,
  ): Promise<RpgLogEntry[]> {
    const url = `/api/rpg/campaigns/${campaign}/characters/${character}/log/${index}`;
    return (await (await request(url, jsonInit("PATCH", { was, text }))).json()) as RpgLogEntry[];
  },

  /** A character's save points, newest first. */
  async rpgSnapshots(character: number): Promise<RpgSnapshot[]> {
    const url = `/api/rpg/characters/${character}/snapshots`;
    return (await (await request(url)).json()) as RpgSnapshot[];
  },

  async rpgTakeSnapshot(character: number, label: string): Promise<RpgSnapshot> {
    const url = `/api/rpg/characters/${character}/snapshots`;
    return (await (await request(url, jsonInit("POST", { label }))).json()) as RpgSnapshot;
  },

  async rpgSnapshot(character: number, snapshot: number): Promise<RpgSnapshotDetail> {
    const url = `/api/rpg/characters/${character}/snapshots/${snapshot}`;
    return (await (await request(url)).json()) as RpgSnapshotDetail;
  },

  /** Put the character back as the save point left them; 409 while a game holds them. The
   *  state replaced is saved first, as `saved_as`. */
  async rpgRevertSnapshot(
    character: number,
    snapshot: number,
  ): Promise<{ character: RpgCharacter; saved_as: number }> {
    const url = `/api/rpg/characters/${character}/snapshots/${snapshot}/revert`;
    const response = await request(url, { method: "POST" });
    return (await response.json()) as { character: RpgCharacter; saved_as: number };
  },

  async rpgDeleteSnapshot(character: number, snapshot: number): Promise<void> {
    const url = `/api/rpg/characters/${character}/snapshots/${snapshot}`;
    await request(url, { method: "DELETE" });
  },

  async travellerPacks(): Promise<TravellerPack[]> {
    return (await (await request("/api/rpg/rules")).json()) as TravellerPack[];
  },

  /** What each UWP code means, per field, in the pack's words (empty where it gives none). */
  async travellerUwp(pack: string): Promise<Record<string, Record<string, string>>> {
    const path = `/api/rpg/rules/${encodeURIComponent(pack)}/uwp`;
    return (await (await request(path)).json()) as Record<string, Record<string, string>>;
  },

  /** A rules pack's whole glossary: the text of every ⓘ on a Traveller game's screen. */
  async travellerGlossary(pack: string): Promise<TravellerTerm[]> {
    const path = `/api/rpg/rules/${encodeURIComponent(pack)}/glossary`;
    return (await (await request(path)).json()) as TravellerTerm[];
  },

  async travellerStart(name: string, pack: string): Promise<TravellerView> {
    const response = await request(
      "/api/rpg/traveller/characters",
      jsonInit("POST", { name, pack }),
    );
    return (await response.json()) as TravellerView;
  },

  async traveller(id: number): Promise<TravellerView> {
    return (await (await request(`/api/rpg/traveller/characters/${id}`)).json()) as TravellerView;
  },

  /** One creation step. `dice: "mine"` answers with `roll` to pick when the step rolls. */
  async travellerStep(
    id: number,
    action: string,
    args: Record<string, unknown> = {},
    dice: "mine" | "engine" = "mine",
  ): Promise<TravellerView> {
    const response = await request(
      `/api/rpg/traveller/characters/${id}/step`,
      jsonInit("POST", { action, args, dice }),
    );
    return (await response.json()) as TravellerView;
  },

  async travellerPick(id: number, section: number): Promise<TravellerView> {
    const response = await request(
      `/api/rpg/traveller/characters/${id}/pick`,
      jsonInit("POST", { section }),
    );
    return (await response.json()) as TravellerView;
  },

  /** A model's draft of the finished Traveller's history; nothing is saved until the owner
   *  saves it with `travellerSaveHistory`. */
  async travellerHistoryDraft(id: number, idea = ""): Promise<string> {
    const response = await request(
      `/api/rpg/traveller/characters/${id}/history/draft`,
      jsonInit("POST", { idea }),
    );
    return ((await response.json()) as { draft: string }).draft;
  },

  /** A model's draft of one term's note, from the life so far, every other note and the saved
   *  history; the owner edits it, and it is saved with the `term_note` step. */
  async travellerTermNoteDraft(id: number, term: number, idea = ""): Promise<string> {
    const response = await request(
      `/api/rpg/traveller/characters/${id}/notes/${term}/draft`,
      jsonInit("POST", { idea }),
    );
    return ((await response.json()) as { draft: string }).draft;
  },

  /** A model's draft of who one associate is (name, descriptor, a sentence or two), from the
   *  event that brought them in and the life so far; saved with `describe_associate`. */
  async travellerAssociateDraft(id: number, index: number, idea = ""): Promise<string> {
    const response = await request(
      `/api/rpg/traveller/characters/${id}/associates/${index}/draft`,
      jsonInit("POST", { idea }),
    );
    return ((await response.json()) as { draft: string }).draft;
  },

  /** A model's draft of how the Traveller looks now; saved only by the owner. */
  async travellerAppearanceDraft(id: number, idea = ""): Promise<string> {
    const response = await request(
      `/api/rpg/traveller/characters/${id}/appearance/draft`,
      jsonInit("POST", { idea }),
    );
    return ((await response.json()) as { draft: string }).draft;
  },

  /** A model's draft of the Traveller's personality; saved with `travellerSavePersonality`. */
  async travellerPersonalityDraft(id: number, idea = ""): Promise<string> {
    const response = await request(
      `/api/rpg/traveller/characters/${id}/personality/draft`,
      jsonInit("POST", { idea }),
    );
    return ((await response.json()) as { draft: string }).draft;
  },

  async travellerSavePersonality(id: number, text: string): Promise<TravellerView> {
    const response = await request(
      `/api/rpg/traveller/characters/${id}/personality`,
      jsonInit("PUT", { text }),
    );
    return (await response.json()) as TravellerView;
  },

  async travellerSaveHistory(id: number, text: string): Promise<TravellerView> {
    const response = await request(
      `/api/rpg/traveller/characters/${id}/history`,
      jsonInit("PUT", { text }),
    );
    return (await response.json()) as TravellerView;
  },

  /** How the Traveller looks now; unlike the history it may change while they are in a game,
   *  which reads it from the owner's next move. */
  async travellerSaveAppearance(id: number, text: string): Promise<TravellerView> {
    const response = await request(
      `/api/rpg/traveller/characters/${id}/appearance`,
      jsonInit("PUT", { text }),
    );
    return (await response.json()) as TravellerView;
  },

  /** A change to a Traveller's gear between games: the shop's buys and sales, or the owner's
   *  own edits and notes. Every one lands on their gear log. */
  async travellerGear(id: number, change: TravellerGearChange): Promise<TravellerView> {
    const response = await request(
      `/api/rpg/traveller/characters/${id}/gear`,
      jsonInit("POST", change),
    );
    return (await response.json()) as TravellerView;
  },

  /** The shop's shelves: the pack's priced gear, up to `tl` when a trip sets one. */
  async travellerShelf(pack: string, tl?: number | null): Promise<TravellerShopGear[]> {
    const q = tl === undefined || tl === null ? "" : `?tl=${tl}`;
    const path = `/api/rpg/rules/${encodeURIComponent(pack)}/gear${q}`;
    return (await (await request(path)).json()) as TravellerShopGear[];
  },

  /** A buy or sale on the shopping trip the referee opened in a game. */
  async rpgShop(
    game: number,
    seat: string,
    change: "buy" | "sell",
    what: string,
    qty = 1,
  ): Promise<TravellerGearEntry> {
    const response = await request(
      `/api/rpg/games/${game}/shop`,
      jsonInit("POST", { seat, change, what, qty }),
    );
    return (await response.json()) as TravellerGearEntry;
  },

  async travellerCancel(id: number): Promise<TravellerView> {
    const response = await request(
      `/api/rpg/traveller/characters/${id}/cancel`,
      jsonInit("POST", {}),
    );
    return (await response.json()) as TravellerView;
  },

  /** The character as a file: `json` is the backup an import reads back, `md` a readable sheet. */
  async rpgExportCharacter(
    id: number,
    kind: "json" | "md",
  ): Promise<{ blob: Blob; filename: string }> {
    const response = await request(
      `/api/rpg/characters/${id}/${kind === "json" ? "export" : "export.md"}`,
    );
    const named = /filename="([^"]+)"/.exec(response.headers.get("Content-Disposition") ?? "");
    return { blob: await response.blob(), filename: named?.[1] ?? `character.${kind}` };
  },

  /** A new character from a JSON backup; 409 when its rules pack isn't on the box, 422 when
   *  the file doesn't rebuild as a character. */
  async rpgImportCharacter(text: string): Promise<RpgCharacter> {
    const response = await request("/api/rpg/characters/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: text,
    });
    return (await response.json()) as RpgCharacter;
  },

  async rpgDeleteCharacter(id: number): Promise<void> {
    await request(`/api/rpg/characters/${id}`, { method: "DELETE" });
  },

  /** An image of 8 MB at most; the box resizes it to a 512 px WebP. A painted or edited
   * preview is kept this same way. */
  async rpgUploadPortrait(id: number, file: Blob): Promise<string> {
    const form = new FormData();
    form.append("file", file, file instanceof File ? file.name : "portrait.webp");
    const response = await request(`/api/rpg/characters/${id}/portrait`, {
      method: "PUT",
      body: form,
    });
    return ((await response.json()) as { portrait_url: string }).portrait_url;
  },

  /** Paint a portrait preview on the box (square, 512 px WebP) from the character's
   * appearance, or from `prompt` when given. Nothing is saved: keep it with
   * `rpgUploadPortrait`. Refused with a sentence when there is no room beside the language
   * model or no image model. */
  async rpgPaintPortrait(id: number, prompt = ""): Promise<Blob> {
    const response = await request(
      `/api/rpg/characters/${id}/portrait/paint`,
      jsonInit("POST", { prompt }),
    );
    return response.blob();
  },

  /** Change a face by `prompt` with the box's edit model, into a preview like a paint's.
   * `source` is an unsaved preview to edit; without it the stored portrait is edited. */
  async rpgEditPortrait(id: number, prompt: string, source?: Blob): Promise<Blob> {
    const form = new FormData();
    form.append("prompt", prompt);
    if (source) form.append("file", source, source instanceof File ? source.name : "preview.webp");
    const response = await request(`/api/rpg/characters/${id}/portrait/edit`, {
      method: "POST",
      body: form,
    });
    return response.blob();
  },

  async rpgCampaigns(): Promise<RpgCampaignRow[]> {
    return (await (await request("/api/rpg/campaigns")).json()) as RpgCampaignRow[];
  },

  async rpgCampaign(id: number): Promise<RpgCampaign> {
    return (await (await request(`/api/rpg/campaigns/${id}`)).json()) as RpgCampaign;
  },

  async rpgCreateCampaign(setting: string, title: string): Promise<RpgCampaign> {
    const response = await request("/api/rpg/campaigns", jsonInit("POST", { setting, title }));
    return (await response.json()) as RpgCampaign;
  },

  async rpgUpdateCampaign(
    campaignId: number,
    edit: { title?: string; archived?: boolean },
  ): Promise<RpgCampaign> {
    const response = await request(`/api/rpg/campaigns/${campaignId}`, jsonInit("PATCH", edit));
    return (await response.json()) as RpgCampaign;
  },

  /** 409 while a game in it is still being played. */
  async rpgDeleteCampaign(campaignId: number): Promise<void> {
    await request(`/api/rpg/campaigns/${campaignId}`, { method: "DELETE" });
  },

  async rpgDeleteGame(id: number): Promise<void> {
    await request(`/api/rpg/games/${id}`, { method: "DELETE" });
  },

  async rpgEnrol(campaignId: number, characterId: number): Promise<void> {
    await request(
      `/api/rpg/campaigns/${campaignId}/enrol`,
      jsonInit("POST", { character_id: characterId }),
    );
  },

  /** Early → mid → end, one step at a time; the end stage names its arc thread. */
  async rpgStage(campaignId: number, stage: RpgStage, arc?: number): Promise<void> {
    await request(
      `/api/rpg/campaigns/${campaignId}/stage`,
      jsonInit("POST", arc === undefined ? { stage } : { stage, arc }),
    );
  },

  async rpgChooseThread(campaignId: number, note: number): Promise<void> {
    await request(`/api/rpg/campaigns/${campaignId}/threads/${note}/choose`, { method: "POST" });
  },

  async rpgCampaignGame(campaignId: number, game: RpgNewGame): Promise<number> {
    const response = await request(
      `/api/rpg/campaigns/${campaignId}/games`,
      jsonInit("POST", game),
    );
    return ((await response.json()) as { game_id: number }).game_id;
  },

  async rpgRecap(campaignId: number): Promise<RpgRecap> {
    return (await (await request(`/api/rpg/campaigns/${campaignId}/recap`)).json()) as RpgRecap;
  },

  async rpgDowntime(campaignId: number, act: RpgDowntimeIn): Promise<RpgDowntimeOut> {
    const response = await request(
      `/api/rpg/campaigns/${campaignId}/downtime`,
      jsonInit("POST", act),
    );
    return (await response.json()) as RpgDowntimeOut;
  },

  // ===== GrowBot =====
  // The flash runs as one job on the box rather than a stream to this phone: it takes a
  // minute, and the owner may close the sheet or lock the phone partway through, which must
  // not cost the robot a half-written flash. The screen polls the job instead.
  async growbotStatus(): Promise<GrowbotStatus> {
    const response = await request("/api/growbot/status");
    return (await response.json()) as GrowbotStatus;
  },

  async growbotUpstream(): Promise<GrowbotUpstream> {
    const response = await request("/api/growbot/upstream");
    return (await response.json()) as GrowbotUpstream;
  },

  async growbotCheckUpstream(): Promise<GrowbotUpstream> {
    const response = await request("/api/growbot/upstream/check", { method: "POST" });
    return (await response.json()) as GrowbotUpstream;
  },

  async growbotUpstreamSite(on: boolean): Promise<GrowbotUpstream> {
    const response = await request("/api/growbot/upstream/site", jsonInit("POST", { on }));
    return (await response.json()) as GrowbotUpstream;
  },

  async growbotFlashSetup(): Promise<GrowbotFlashSetup> {
    const response = await request("/api/growbot/flash/setup");
    return (await response.json()) as GrowbotFlashSetup;
  },

  async startGrowbotFlash(body: GrowbotFlashRequest): Promise<{ job: GrowbotFlashJob | string }> {
    const response = await request("/api/growbot/flash", jsonInit("POST", body));
    return (await response.json()) as { job: GrowbotFlashJob | string };
  },

  /** The running job, or the last one until the next starts; null before any. */
  async growbotFlashJob(): Promise<GrowbotFlashJob | null> {
    const response = await request("/api/growbot/flash");
    return ((await response.json()) as { job: GrowbotFlashJob | null }).job;
  },

  async revokeGrowbotRobot(code: string): Promise<GrowbotRobot> {
    const response = await request(`/api/growbot/robots/${encodeURIComponent(code)}/revoke`, {
      method: "POST",
    });
    return (await response.json()) as GrowbotRobot;
  },

  /** One move for the creature wearing `code`; `secs` (1-15, 0 for its own pick) for a walk
   *  or spin. Refused with words when nobody drives it or its page is not on screen. */
  /** `policy`: a library walk to run this walk or spin with, steered by heading. `name`: the
   *  gesture a `gesture` move plays. */
  async moveGrowbotRobot(
    code: string,
    move: GrowbotMove,
    secs = 0,
    policy?: string,
    name?: string,
    drive?: string,
    skills?: GrowbotSkillSet,
    follow?: GrowbotFollow,
  ): Promise<GrowbotMoveResult> {
    const response = await request(
      `/api/growbot/robots/${encodeURIComponent(code)}/move`,
      jsonInit("POST", {
        move,
        secs,
        ...(policy ? { policy } : {}),
        ...(name ? { name } : {}),
        ...(drive ? { drive } : {}),
        ...(skills ? { skills } : {}),
        ...(follow ? { follow } : {}),
      }),
    );
    return (await response.json()) as GrowbotMoveResult;
  },

  /** Steer the trained walk running now, and keep it going a moment (the Body tab's Drive). */
  async steerGrowbotRobot(code: string, steer: GrowbotSteer): Promise<void> {
    await request(`/api/growbot/robots/${encodeURIComponent(code)}/steer`, jsonInit("POST", steer));
  },

  /** The robot's newest body tests, the one running first if any (the Body tab's mirror). */
  async growbotBodyTests(code: string, limit = 5): Promise<GrowbotBodyTestRun[]> {
    const q = new URLSearchParams({ robot: code, limit: String(limit) });
    const response = await request(`/api/growbot/bodytests?${q}`);
    return (await response.json()) as GrowbotBodyTestRun[];
  },

  async growbotPolicies(): Promise<GrowbotPolicy[]> {
    const response = await request("/api/growbot/policies");
    return (await response.json()) as GrowbotPolicy[];
  },

  async growbotPolicySources(): Promise<GrowbotPolicySource[]> {
    const response = await request("/api/growbot/policies/sources");
    return (await response.json()) as GrowbotPolicySource[];
  },

  /** Pull the walks kept in the training repo (its policies/index.toml) into the library.
   * ApiError 422 says what's wrong with the repo's files; 502 = repo or launcher down. */
  async refreshGrowbotKept(): Promise<GrowbotKeptSync> {
    const response = await request("/api/growbot/policies/refresh", { method: "POST" });
    return (await response.json()) as GrowbotKeptSync;
  },

  async addGrowbotPolicy(jobId: string, name: string): Promise<GrowbotPolicy> {
    const response = await request(
      "/api/growbot/policies",
      jsonInit("POST", { job_id: jobId, name }),
    );
    return (await response.json()) as GrowbotPolicy;
  },

  async renameGrowbotPolicy(id: string, name: string): Promise<GrowbotPolicy> {
    const response = await request(
      `/api/growbot/policies/${encodeURIComponent(id)}`,
      jsonInit("PATCH", { name }),
    );
    return (await response.json()) as GrowbotPolicy;
  },

  async updateGrowbotPolicy(id: string, patch: GrowbotPolicyPatch): Promise<GrowbotPolicy> {
    const response = await request(
      `/api/growbot/policies/${encodeURIComponent(id)}`,
      jsonInit("PATCH", patch),
    );
    return (await response.json()) as GrowbotPolicy;
  },

  async deleteGrowbotPolicy(id: string): Promise<void> {
    await request(`/api/growbot/policies/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  async growbotCal(code: string): Promise<GrowbotCalOut> {
    const response = await request(`/api/growbot/robots/${encodeURIComponent(code)}/cal`);
    return (await response.json()) as GrowbotCalOut;
  },

  /** Saves the keys given, over those saved before; the rest stay each phone's own. */
  async saveGrowbotCal(code: string, cal: Partial<GrowbotCal>): Promise<GrowbotCalOut> {
    const response = await request(
      `/api/growbot/robots/${encodeURIComponent(code)}/cal`,
      jsonInit("PUT", cal),
    );
    return (await response.json()) as GrowbotCalOut;
  },

  /** Moves the legs now, straight to the chip (409 when the robot is not on the relay). */
  async growbotAct(code: string, move: GrowbotAct): Promise<void> {
    await request(`/api/growbot/robots/${encodeURIComponent(code)}/act`, jsonInit("POST", move));
  },

  /** Ends every phone's GrowBot session (a lost phone, say); each opens again from here. */
  async growbotSignOutPhones(): Promise<void> {
    await request("/api/growbot/sessions/reset", { method: "POST" });
  },

  /** A robot `code` (empty: none) or a persona, with or without a robot to wear. */
  async growbotTicket(what: string | GrowbotTicketFor): Promise<GrowbotTicket> {
    const body = typeof what === "string" ? (what ? { code: what } : {}) : what;
    const response = await request("/api/growbot/ticket", jsonInit("POST", body));
    return (await response.json()) as GrowbotTicket;
  },

  async growbotPersonas(): Promise<GrowbotOverview> {
    const response = await request("/api/growbot/personas");
    return (await response.json()) as GrowbotOverview;
  },

  /** `seed` is a checkpoint whose personality it starts from; none is a fresh creature. */
  async newGrowbotPersona(name: string, seed?: string): Promise<GrowbotPersonaDetail> {
    const response = await request(
      "/api/growbot/personas",
      jsonInit("POST", seed ? { name, seed } : { name }),
    );
    return (await response.json()) as GrowbotPersonaDetail;
  },

  async growbotPersona(id: string): Promise<GrowbotPersonaDetail> {
    const response = await request(`/api/growbot/personas/${encodeURIComponent(id)}`);
    return (await response.json()) as GrowbotPersonaDetail;
  },

  async renameGrowbotPersona(id: string, name: string): Promise<GrowbotWritten> {
    const response = await request(
      `/api/growbot/personas/${encodeURIComponent(id)}`,
      jsonInit("PATCH", { name }),
    );
    return (await response.json()) as GrowbotWritten;
  },

  /** Not a soul write: its phone keeps running and changes face at its next poll. */
  async setGrowbotPersonaFace(id: string, face: GrowbotFace): Promise<GrowbotWritten> {
    const response = await request(
      `/api/growbot/personas/${encodeURIComponent(id)}`,
      jsonInit("PATCH", { face }),
    );
    return (await response.json()) as GrowbotWritten;
  },

  /** Not a soul write either: its next line is in the new voice. "" is the box's default. */
  async setGrowbotPersonaVoice(id: string, voice: string): Promise<GrowbotWritten> {
    const response = await request(
      `/api/growbot/personas/${encodeURIComponent(id)}`,
      jsonInit("PATCH", { voice }),
    );
    return (await response.json()) as GrowbotWritten;
  },

  /** Not a soul write either: its next quiet moment reads it. */
  async setGrowbotPersonaExplore(id: string, explore: boolean): Promise<GrowbotWritten> {
    const response = await request(
      `/api/growbot/personas/${encodeURIComponent(id)}`,
      jsonInit("PATCH", { explore }),
    );
    return (await response.json()) as GrowbotWritten;
  },

  /** On binds your notes to the phone holding it now (409 when it is not open anywhere). */
  async setGrowbotPersonaBrain(
    id: string,
    brain: boolean,
    phone: string | null,
  ): Promise<GrowbotWritten> {
    const response = await request(
      `/api/growbot/personas/${encodeURIComponent(id)}`,
      jsonInit("PATCH", brain ? { brain, phone } : { brain }),
    );
    return (await response.json()) as GrowbotWritten;
  },

  /** Not a soul write: its phone takes the change at its next poll, where it stands. */
  async setGrowbotPersonaPrefs(
    id: string,
    set: Record<string, string>,
    drop: string[] = [],
  ): Promise<{ version: number }> {
    const response = await request(
      `/api/growbot/personas/${encodeURIComponent(id)}/prefs`,
      jsonInit("PATCH", { set, drop }),
    );
    return (await response.json()) as { version: number };
  },

  async editGrowbotRegion(
    id: string,
    region: GrowbotRegion,
    value: unknown,
    base?: number,
  ): Promise<GrowbotWritten> {
    const response = await request(
      `/api/growbot/personas/${encodeURIComponent(id)}/regions/${region}`,
      jsonInit("PUT", base === undefined ? { value } : { value, base }),
    );
    return (await response.json()) as GrowbotWritten;
  },

  async duplicateGrowbotPersona(id: string): Promise<GrowbotPersonaDetail> {
    const response = await request(`/api/growbot/personas/${encodeURIComponent(id)}/duplicate`, {
      method: "POST",
    });
    return (await response.json()) as GrowbotPersonaDetail;
  },

  async resetGrowbotPersona(id: string): Promise<GrowbotWritten> {
    const response = await request(`/api/growbot/personas/${encodeURIComponent(id)}/reset`, {
      method: "POST",
    });
    return (await response.json()) as GrowbotWritten;
  },

  async forgetGrowbotHistory(id: string): Promise<GrowbotWritten> {
    const response = await request(
      `/api/growbot/personas/${encodeURIComponent(id)}/forget-history`,
      { method: "POST" },
    );
    return (await response.json()) as GrowbotWritten;
  },

  async deleteGrowbotPersona(id: string): Promise<void> {
    await request(`/api/growbot/personas/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  /** The soul file, with the name the box gave it for the download. */
  async exportGrowbotPersona(id: string): Promise<{ blob: Blob; filename: string }> {
    const response = await request(`/api/growbot/personas/${encodeURIComponent(id)}/export`);
    const named = /filename="([^"]+)"/.exec(response.headers.get("Content-Disposition") ?? "");
    return { blob: await response.blob(), filename: named?.[1] ?? "persona-soul.json" };
  },

  /** The brain log for GrowBot's developer: a zip of the last `hours`, with the box's name. */
  async growbotBrainLog(body: GrowbotBrainLogRequest): Promise<{ blob: Blob; filename: string }> {
    const response = await request("/api/growbot/brain-log", jsonInit("POST", body));
    const named = /filename="([^"]+)"/.exec(response.headers.get("Content-Disposition") ?? "");
    return { blob: await response.blob(), filename: named?.[1] ?? "growbot-brain-log.zip" };
  },

  /** As a new persona (`name`), or over persona `over`, which is checkpointed first. */
  async importGrowbotPersona(
    soul: unknown,
    into: { name?: string; over?: string },
  ): Promise<GrowbotWritten> {
    const response = await request(
      "/api/growbot/personas/import",
      jsonInit("POST", { soul, ...into }),
    );
    return (await response.json()) as GrowbotWritten;
  },

  async saveGrowbotCheckpoint(id: string, name: string): Promise<GrowbotCheckpoint> {
    const response = await request(
      `/api/growbot/personas/${encodeURIComponent(id)}/checkpoints`,
      jsonInit("POST", { name }),
    );
    return (await response.json()) as GrowbotCheckpoint;
  },

  async restoreGrowbotCheckpoint(id: string, cid: string): Promise<GrowbotWritten> {
    const response = await request(
      `/api/growbot/personas/${encodeURIComponent(id)}/checkpoints/${encodeURIComponent(cid)}/restore`,
      { method: "POST" },
    );
    return (await response.json()) as GrowbotWritten;
  },

  /** Deletes one checkpoint for good. A 404 means it is already gone, which is what was asked. */
  async deleteGrowbotCheckpoint(id: string, cid: string): Promise<void> {
    try {
      await request(
        `/api/growbot/personas/${encodeURIComponent(id)}/checkpoints/${encodeURIComponent(cid)}`,
        { method: "DELETE" },
      );
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 404)) throw e;
    }
  },

  /** Deletes every automatic checkpoint; the named ones stay. Answers how many went. */
  async deleteGrowbotAutomaticCheckpoints(id: string): Promise<number> {
    const response = await request(
      `/api/growbot/personas/${encodeURIComponent(id)}/checkpoints/automatic`,
      { method: "DELETE" },
    );
    return ((await response.json()) as { deleted: number }).deleted;
  },

  /** Its visual memories, newest first. */
  async growbotMemories(id: string): Promise<GrowbotMemory[]> {
    const response = await request(`/api/growbot/personas/${encodeURIComponent(id)}/memories`);
    return ((await response.json()) as { memories: GrowbotMemory[] }).memories;
  },

  /** Forgets one visual memory. A 404 means it is already gone, which is what was asked. */
  async growbotForgetMemory(id: string, mid: string): Promise<void> {
    try {
      await request(
        `/api/growbot/personas/${encodeURIComponent(id)}/memories/${encodeURIComponent(mid)}`,
        { method: "DELETE" },
      );
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 404)) throw e;
    }
  },

  /** The household's voices (the Voices tab). */
  async growbotVoices(): Promise<GrowbotVoice[]> {
    const response = await request("/api/growbot/voices");
    return (await response.json()) as GrowbotVoice[];
  },

  /** A new voice with no samples yet. ApiError 409 says why a name is refused (taken, or
   *  more than letters, digits, spaces and ' - .). */
  async addGrowbotVoice(name: string): Promise<GrowbotVoice> {
    const response = await request("/api/growbot/voices", jsonInit("POST", { name }));
    return (await response.json()) as GrowbotVoice;
  },

  async renameGrowbotVoice(id: string, name: string): Promise<GrowbotVoice> {
    const response = await request(
      `/api/growbot/voices/${encodeURIComponent(id)}`,
      jsonInit("PATCH", { name }),
    );
    return (await response.json()) as GrowbotVoice;
  },

  /** Forgets a voice. A 404 means it is already gone, which is what was asked. */
  async deleteGrowbotVoice(id: string): Promise<void> {
    try {
      await request(`/api/growbot/voices/${encodeURIComponent(id)}`, { method: "DELETE" });
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 404)) throw e;
    }
  },

  /** One line read aloud, as a 16 kHz mono 16-bit WAV, made into a voiceprint on the box.
   *  ApiError 422: too short to learn from; 503: the box can't make voiceprints now. */
  async addGrowbotVoiceSample(id: string, wav: Blob): Promise<GrowbotVoice> {
    const response = await request(`/api/growbot/voices/${encodeURIComponent(id)}/samples`, {
      method: "POST",
      headers: { "Content-Type": "audio/wav" },
      body: wav,
    });
    return (await response.json()) as GrowbotVoice;
  },

  /** Who a few seconds of talk sound like, keeping nothing. ApiError 422: too little voice in
   *  it; 503: the box can't make voiceprints now; 404: a box from before the test. */
  async identifyGrowbotVoice(wav: Blob): Promise<GrowbotVoiceHeard> {
    const response = await request("/api/growbot/voices/identify", {
      method: "POST",
      headers: { "Content-Type": "audio/wav" },
      body: wav,
    });
    return (await response.json()) as GrowbotVoiceHeard;
  },

  /** Adds a photo of a person, a JPEG. ApiError 422: no face the box can read in it; 409: they
   *  have GROWBOT_MAX_PHOTOS already; 503: the box can't read faces now; 404: an older box. */
  async addGrowbotVoicePhoto(id: string, jpeg: Blob): Promise<GrowbotVoice> {
    const response = await request(`/api/growbot/voices/${encodeURIComponent(id)}/photos`, {
      method: "POST",
      headers: { "Content-Type": "image/jpeg" },
      body: jpeg,
    });
    return (await response.json()) as GrowbotVoice;
  },

  async deleteGrowbotVoicePhoto(id: string, photoId: number): Promise<GrowbotVoice> {
    const response = await request(
      `/api/growbot/voices/${encodeURIComponent(id)}/photos/${photoId}`,
      { method: "DELETE" },
    );
    return (await response.json()) as GrowbotVoice;
  },

  /** Whose faces are in one camera frame (a JPEG), keeping nothing. ApiError 503: the box
   *  can't read faces now; 404: a box from before the camera test. */
  async identifyGrowbotFaces(jpeg: Blob): Promise<GrowbotFaceSeen[]> {
    const response = await request("/api/growbot/faces/identify", {
      method: "POST",
      headers: { "Content-Type": "image/jpeg" },
      body: jpeg,
    });
    return ((await response.json()) as { faces: GrowbotFaceSeen[] }).faces;
  },

  /** Drops a voice's prints but its newest `keepNewest`, which a re-record has just kept. */
  async clearGrowbotVoiceSamples(id: string, keepNewest = 0): Promise<GrowbotVoice> {
    const keep = keepNewest > 0 ? `?keep_newest=${keepNewest}` : "";
    const response = await request(`/api/growbot/voices/${encodeURIComponent(id)}/samples${keep}`, {
      method: "DELETE",
    });
    return (await response.json()) as GrowbotVoice;
  },

  /** Who wears robot `code` (null: nobody); answers with the whole overview. */
  async setGrowbotRider(code: string, persona: string | null): Promise<GrowbotOverview> {
    const response = await request(
      `/api/growbot/body/${encodeURIComponent(code)}`,
      jsonInit("PUT", { persona }),
    );
    return (await response.json()) as GrowbotOverview;
  },

  // --- JHealth (docs/plans/FOOD_TRACKER_PLAN.md §5). Every meal and weigh-in is a health
  // note on the box; these read and correct the rows it keeps beside them.

  /** Save a meal at once (a photo, a few words, or both); the estimate follows on the box. */
  async foodCreateMeal(meal: NewMeal): Promise<Meal> {
    const form = new FormData();
    form.append("client_id", meal.clientId);
    // The field repeats, one per picture, in the composer's order.
    (meal.photos ?? []).forEach((photo, i) => form.append("photo", photo, `meal-${i + 1}.jpg`));
    if (meal.note) form.append("note", meal.note);
    if (meal.eatenAt) form.append("eaten_at", meal.eatenAt);
    form.append("tz_offset_minutes", String(meal.tzOffsetMinutes));
    const response = await request("/api/food/meals", { method: "POST", body: form });
    return (await response.json()) as Meal;
  },

  /** The meal estimate's reasoning as the worker writes it (GET /api/food/meals/{id}/live): a
   *  snapshot, offset deltas, then end; `unavailable` when the box has no live feed. Runs until
   *  `signal` aborts, the stream ends, or it goes silent past chat's idle limit. */
  async *foodMealLive(id: string, signal?: AbortSignal): AsyncGenerator<MealLiveEvent> {
    const response = await request(`/api/food/meals/${encodeURIComponent(id)}/live`, {
      ...(signal ? { signal } : {}),
    });
    if (!response.body) return;
    for await (const event of parseChatStream(response.body, { idleMs: LIVE_TURN_IDLE_MS })) {
      yield event as unknown as MealLiveEvent;
    }
  },

  async foodMeal(id: string): Promise<Meal> {
    const response = await request(`/api/food/meals/${encodeURIComponent(id)}`);
    return (await response.json()) as Meal;
  },

  /** Retype a meal's description: one waiting for approval is counted again from the words, a
   *  logged one keeps its count. 422 when a meal with no photo would be left with no words. */
  async foodRetextMeal(id: string, note: string): Promise<Meal> {
    const response = await request(
      `/api/food/meals/${encodeURIComponent(id)}/note`,
      jsonInit("PUT", { note }),
    );
    return (await response.json()) as Meal;
  },

  /** Move a meal to when it was eaten: its count stays, its label follows the time. */
  async foodRetimeMeal(id: string, eatenAt: string, tzOffsetMinutes: number): Promise<Meal> {
    const response = await request(
      `/api/food/meals/${encodeURIComponent(id)}/time`,
      jsonInit("PUT", { eaten_at: eatenAt, tz_offset_minutes: tzOffsetMinutes }),
    );
    return (await response.json()) as Meal;
  },

  /** Estimate again, after one failed or never came back. */
  async foodEstimate(id: string): Promise<Meal> {
    const response = await request(`/api/food/meals/${encodeURIComponent(id)}/estimate`, {
      method: "POST",
    });
    return (await response.json()) as Meal;
  },

  /** The plate after eating, when the owner didn't finish it, and optionally what they say they
   *  ate or left: the box works out what was left and counts each line as eaten. Replaces an
   *  earlier after photo; 409 until counted. */
  async foodAddAfterPhoto(id: string, photo: Blob, note?: string): Promise<Meal> {
    const form = new FormData();
    // What the owner ate or left, said beside the picture: the box reads both.
    if (note?.trim()) form.append("note", note.trim());
    form.append("photo", photo, "after.jpg");
    const response = await request(`/api/food/meals/${encodeURIComponent(id)}/after`, {
      method: "POST",
      body: form,
    });
    return (await response.json()) as Meal;
  },

  /** Correct a counted meal in words (F9b): the box recounts only what the correction is about
   *  and keeps the meal's count until the new lines land. 409 until counted. */
  async foodAdjustMeal(id: string, text: string): Promise<Meal> {
    const response = await request(
      `/api/food/meals/${encodeURIComponent(id)}/adjust`,
      jsonInit("POST", { text }),
    );
    return (await response.json()) as Meal;
  },

  /** Scale the whole meal (F9d): every line by the same factor, 1 as counted. */
  async foodScaleMeal(id: string, portion: number): Promise<Meal> {
    const response = await request(
      `/api/food/meals/${encodeURIComponent(id)}/portion`,
      jsonInit("PUT", { portion }),
    );
    return (await response.json()) as Meal;
  },

  /** Apply the correction's proposed lines (F9c); 409 with nothing waiting or once stale. */
  async foodApproveAdjust(id: string): Promise<Meal> {
    const response = await request(`/api/food/meals/${encodeURIComponent(id)}/adjust/approve`, {
      method: "POST",
    });
    return (await response.json()) as Meal;
  },

  /** Drop the correction: the meal stays as it is. */
  async foodDismissAdjust(id: string): Promise<Meal> {
    const response = await request(`/api/food/meals/${encodeURIComponent(id)}/adjust`, {
      method: "DELETE",
    });
    return (await response.json()) as Meal;
  },

  /** Drop the after photo: every line counts whole again, as served. */
  async foodRemoveAfterPhoto(id: string): Promise<Meal> {
    const response = await request(`/api/food/meals/${encodeURIComponent(id)}/after`, {
      method: "DELETE",
    });
    return (await response.json()) as Meal;
  },

  /** Work out what was left again, after that failed. */
  async foodRetryLeftovers(id: string): Promise<Meal> {
    const response = await request(`/api/food/meals/${encodeURIComponent(id)}/leftovers`, {
      method: "POST",
    });
    return (await response.json()) as Meal;
  },

  async foodDeleteMeal(id: string): Promise<void> {
    await request(`/api/food/meals/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  /** Delete a meal known only by the client_id it was sent under; idempotent, and it refuses a
   *  later upload under that id (409). */
  async foodDeleteMealByClient(clientId: string): Promise<void> {
    await request(`/api/food/meals/by-client/${encodeURIComponent(clientId)}`, {
      method: "DELETE",
    });
  },

  async foodPatchItem(id: string, patch: ItemPatch): Promise<Meal> {
    const response = await request(
      `/api/food/items/${encodeURIComponent(id)}`,
      jsonInit("PATCH", patch),
    );
    return (await response.json()) as Meal;
  },

  async foodDeleteItem(id: string): Promise<Meal> {
    const response = await request(`/api/food/items/${encodeURIComponent(id)}`, {
      method: "DELETE",
    });
    return (await response.json()) as Meal;
  },

  async foodAddItem(mealId: string, item: NewItem): Promise<Meal> {
    const response = await request(
      `/api/food/meals/${encodeURIComponent(mealId)}/items`,
      jsonInit("POST", item),
    );
    return (await response.json()) as Meal;
  },

  /** A day's heart rate through the day, by the minute, for the heart sheet. The offsets are
   *  the clock's at the day's midnight and the next, which differ on a DST day. */
  async foodHeartDay(date: string, startOffset: number, endOffset: number): Promise<HeartLine> {
    const q = new URLSearchParams({
      date,
      tz_offset_minutes: String(startOffset),
      end_tz_offset_minutes: String(endOffset),
    });
    const response = await request(`/api/food/heart/day?${q}`);
    return (await response.json()) as HeartLine;
  },

  /** One local day: its meals, totals, weigh-in and the running averages beside them. */
  async foodDay(date: string, tzOffsetMinutes: number): Promise<FoodDay> {
    const q = new URLSearchParams({ date, tz_offset_minutes: String(tzOffsetMinutes) });
    const response = await request(`/api/food/day?${q}`);
    return (await response.json()) as FoodDay;
  },

  /** The last `days` local days, today included: calories per day and weigh-ins with their
   *  7-day average. */
  async foodTrends(days: number, tzOffsetMinutes: number): Promise<FoodTrends> {
    const q = new URLSearchParams({
      days: String(days),
      tz_offset_minutes: String(tzOffsetMinutes),
    });
    const response = await request(`/api/food/trends?${q}`);
    return (await response.json()) as FoodTrends;
  },

  /** The phone's Health Connect day totals (F3): each day replaces what the box held, and a
   *  stored day inside `window` that is not among them is deleted. */
  async foodPutBurned(days: BurnedDay[], window?: { from: string; to: string }): Promise<number> {
    const response = await request("/api/food/burned", jsonInit("PUT", { days, ...window }));
    return ((await response.json()) as { saved: number }).saved;
  },

  /** Every calories-burned day the box holds; the phone sends them again on its next sync. */
  async foodClearBurned(): Promise<void> {
    await request("/api/food/burned", { method: "DELETE" });
  },

  /** The phone's Health Connect sleep sessions (F5): each replaces the row its id names, and a
   *  stored session whose night is inside `window` and is not among them is deleted. */
  async foodPutSleep(
    sessions: SleepSession[],
    window?: { from: string; to: string },
  ): Promise<number> {
    const response = await request("/api/food/sleep", jsonInit("PUT", { sessions, ...window }));
    return ((await response.json()) as { saved: number }).saved;
  },

  async foodClearSleep(): Promise<void> {
    await request("/api/food/sleep", { method: "DELETE" });
  },

  /** The phone's per-day heart rate (F5), with the same window rule as calories burned. */
  async foodPutHeart(days: HeartDay[], window?: { from: string; to: string }): Promise<number> {
    const response = await request("/api/food/heart", jsonInit("PUT", { days, ...window }));
    return ((await response.json()) as { saved: number }).saved;
  },

  async foodClearHeart(): Promise<void> {
    await request("/api/food/heart", { method: "DELETE" });
  },

  async foodLogWeight(entry: NewWeight): Promise<WeightEntry> {
    const response = await request("/api/food/weight", jsonInit("POST", entry));
    return (await response.json()) as WeightEntry;
  },

  async foodWeights(days: number): Promise<WeightEntry[]> {
    const response = await request(`/api/food/weight?days=${days}`);
    return (await response.json()) as WeightEntry[];
  },

  /** The box's food tables (F8a): USDA FoodData Central and Open Food Facts. */
  async foodRefs(): Promise<FoodRefSource[]> {
    const response = await request("/api/food/refs");
    return (await response.json()) as FoodRefSource[];
  },

  /** Download a food table, or fetch it again; it runs on the box, and `foodRefs` shows it. */
  async foodInstallRef(id: FoodRefSource["id"]): Promise<FoodRefSource[]> {
    const response = await request(`/api/food/refs/${encodeURIComponent(id)}`, {
      method: "POST",
    });
    return (await response.json()) as FoodRefSource[];
  },

  async foodRemoveRef(id: FoodRefSource["id"]): Promise<void> {
    await request(`/api/food/refs/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  async foodDeleteWeight(id: string): Promise<void> {
    await request(`/api/food/weight/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  /** Fix a weigh-in: the box rewrites its note's text with it. */
  async foodPatchWeight(id: string, patch: WeightPatch): Promise<WeightEntry> {
    const response = await request(
      `/api/food/weight/${encodeURIComponent(id)}`,
      jsonInit("PATCH", patch),
    );
    return (await response.json()) as WeightEntry;
  },

  /** Approve and log (F4): the meal starts counting. 409 while it is still being counted, or
   *  with nothing in it. */
  async foodApproveMeal(id: string): Promise<Meal> {
    const response = await request(`/api/food/meals/${encodeURIComponent(id)}/approve`, {
      method: "POST",
    });
    return (await response.json()) as Meal;
  },

  /** The Log tab: `days` local days before `before` (through today when absent). */
  async foodLog(
    tzOffsetMinutes: number,
    { before, days = 14, kinds }: { before?: string; days?: number; kinds?: LogKind[] } = {},
  ): Promise<FoodLog> {
    const q = new URLSearchParams({
      days: String(days),
      tz_offset_minutes: String(tzOffsetMinutes),
    });
    if (before) q.set("before", before);
    if (kinds?.length) q.set("kinds", kinds.join(","));
    const response = await request(`/api/food/log?${q}`);
    return (await response.json()) as FoodLog;
  },

  async foodFavourites(): Promise<Favourite[]> {
    const response = await request("/api/food/favourites");
    return (await response.json()) as Favourite[];
  },

  /** Save a logged meal's lines under a name; 409 when the name is taken. */
  async foodCreateFavourite(mealId: string, name: string): Promise<Favourite> {
    const response = await request(
      "/api/food/favourites",
      jsonInit("POST", { meal_id: mealId, name }),
    );
    return (await response.json()) as Favourite;
  },

  async foodRenameFavourite(id: string, name: string): Promise<Favourite> {
    const response = await request(
      `/api/food/favourites/${encodeURIComponent(id)}`,
      jsonInit("PATCH", { name }),
    );
    return (await response.json()) as Favourite;
  },

  async foodDeleteFavourite(id: string): Promise<void> {
    await request(`/api/food/favourites/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  /** Log a favorite now, with no review; the meal it returns is what Undo deletes. */
  async foodLogFavourite(
    id: string,
    entry: { client_id: string; eaten_at?: string; tz_offset_minutes: number },
  ): Promise<Meal> {
    const response = await request(
      `/api/food/favourites/${encodeURIComponent(id)}/log`,
      jsonInit("POST", entry),
    );
    return (await response.json()) as Meal;
  },
};
