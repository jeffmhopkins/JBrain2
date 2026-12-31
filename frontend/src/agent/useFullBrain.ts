// The Full Brain controller: one hook that owns the whole surface's state so the
// home screen can render the transcript and panels in the page body while the
// omnibox — the universal composer — drives `send`. Lifting it here is what lets
// the composer live apart from the conversation it feeds.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, type ReasoningEffort, api } from "../api/client";
import { freshCoords } from "../location";
import { markChatOpened } from "../tasks/viewed";
import { isForeground } from "../visibility";
import { type AskedQuestion, answerList, openAsk, openQuestions, ownerTurnText } from "./asked";
import { type CardAnswer, type CardAnswerKind, storedCardAnswer } from "./cardAnswers";
import { findHelper, helperBrief, helperTranscript } from "./helperChat";
import {
  type ComposerRef,
  addRef,
  midTurnText,
  refsIn,
  shownRefs,
  wordedLead,
} from "./messageRefs";
import { shelfHistorySuffix, takeKnownShelf } from "./shelf";
import {
  type TranscriptMessage,
  addWaitingNote,
  applyEvent,
  carryUnreadNotes,
  endStream,
  streamingAssistant,
  takeUnreadNotes,
  unsent,
  userMessage,
} from "./transcript";
import { forgetTranscript } from "./transcriptCache";
import type {
  AgentSession,
  ChatAttachment,
  ChatEvent,
  ChatRequest,
  CoderMode,
  LiveMeter,
  LiveRun,
  MessageRef,
  RunAnnouncement,
  SessionCreate,
  SessionPolicy,
  TranscriptTurn,
} from "./types";
import { STEP_VIEWS } from "./views/registry";

/** How long after a settled turn the PWA looks again for a chat title still being written. */
const LATE_TITLE_MS = 6000;

export type Panel = "none" | "sessions" | "artifacts";

/** The tabs of a chat's left-swipe panel (`ChatPanel`), which the "artifacts" panel shows. */
export type ChatPanelTab = "artifacts" | "settings" | "subagents" | "tasks";

/** A per-conversation agent-model pick (the chat panel's Settings tab): the local
 * catalog `id` the turn runs on plus its `label` for the composer indicator. The
 * reasoning level is a SEPARATE per-conversation override (`effortOverride`), not a
 * field here — so it can be set on the default route (Automatic) with no model change,
 * and the backend gates it on whichever model the turn actually resolves to. */
export interface ModelPick {
  id: string;
  label: string;
}

// A shared empty transcript so the active chat's `messages` keeps a stable reference
// when its buffer is absent (no needless re-renders of the conversation).
const EMPTY_MESSAGES: TranscriptMessage[] = [];
// Likewise for a thread with no draft: a stable empty map keeps the question block's
// props steady between renders.
const EMPTY_ANSWERS: Record<string, string> = {};

/** What a live turn is doing, for the session picker's activity glyph: an image tool
 * mid-flight reads as a render; everything else (reasoning, other tools, answering)
 * reads as thinking. */
export type TurnKind = "thinking" | "rendering";
export interface ActiveTurn {
  sessionId: string;
  kind: TurnKind;
}
/** How many chats may stream at once — the server's own cap (`_MAX_CONCURRENT_TURNS` in
 * api/agent.py), mirrored so a fifth send is refused here instead of drawing a 429 the
 * recovery loop would sit on. */
export const MAX_LIVE_TURNS = 4;
const NO_FILES: File[] = [];
const NO_REFS: ComposerRef[] = [];
/** How the box's 409 for an edited message that is no longer the chat's last one begins
 * (`api/agent.py` STALE_EDIT_DETAIL). */
const STALE_EDIT = "your last message changed";
/** One chat's in-flight turn: Stop aborts the stream and cancels the detached run by id
 * (null until the stream's synthetic `run` event, or the reattach lookup, names it). */
interface LiveTurn {
  controller: AbortController;
  runId: string | null;
  /** The owner pressed Stop: a mid-turn message still on its way goes back to the box. */
  stopped?: boolean;
  /** A reattached turn that takes no mid-turn messages (a reminder's turn). */
  noNotes?: boolean;
  /** A reattached turn's meter from the snapshot: its later steps shade the base the turn
   * opened on (not the first resumed step's prompt), and a smaller research child after the
   * attach doesn't lower the research slot's peak. */
  meter?: LiveMeter;
}
const IMAGE_TOOLS = new Set(["generate_image", "edit_image"]);
function turnKind(buffer: TranscriptMessage[] | undefined): TurnKind {
  const last = buffer?.[buffer.length - 1];
  if (!last || last.role !== "assistant") return "thinking";
  const running = last.tools.find((t) => t.ok === undefined);
  return running && IMAGE_TOOLS.has(running.name) ? "rendering" : "thinking";
}

/** Live context-window fill for the open chat, from the stream's `usage` events.
 * `used` is the latest step's prompt + output (the fullest the context has been);
 * `base` is the turn's FIRST model call — the carried-forward floor (system + text
 * history + the new message, before any tool scaffolding piles on). Their gap is the
 * turn's transient tool I/O, which the meter shades separately so the intra-turn spike
 * reads apart from what actually survives into the next turn. Both over the model's
 * total `window`; null until the first usage event of a session. */
export interface ContextUsage {
  used: number;
  base: number;
  window: number;
  /** Each engine slot the chat engaged (the chat's own, the scheduled slot a plan step ran
   * in, the research slot its sub-agents shared) → its latest fill against that slot's cap.
   * The meter lists them when tapped. */
  slots?: Record<string, SlotFill>;
  /** The slot the figure came from, when the event named one. */
  slot?: string;
}

export interface SlotFill {
  used: number;
  window: number;
}

/** The composer meter's figure: the chat's own prompt. A plan step runs on the scheduled slot
 * with a short brief instead of the chat, so its usage (or a headline a step stored before the
 * server stopped writing one) read 70k on a chat whose own slot held 226k. When the chat's own
 * slot fill is known, a figure from any other slot, or the stored headline, gives way to it.
 * Every chat turn files that slot, so it is never older than the headline.
 *
 * What a step writes and reads is recorded with it and replayed on the chat's next turn, so
 * `grown`, every plan step's growth past its own first prompt since the chat's last turn of its
 * own (`stepGrowth`), is added on top of the chat's fill: the meter moves while a step streams
 * (it sat still for the whole of a three-minute step) instead of jumping when the next turn
 * reads it. The growth is this app session's view only: the server files none, so a reload
 * shows the chat's own fill until its next turn. */
export function chatHeadline(
  live: ContextUsage | null,
  own: SlotFill | undefined,
  restored: ContextUsage | null,
  grown = 0,
): ContextUsage | null {
  if (!own) return live ?? restored;
  if (live && (!live.slot || live.slot === "interactive")) return live;
  return { used: own.used + grown, base: own.used, window: own.window, slot: "interactive" };
}

/** Per chat: the chat's own fill the growth was counted over, and each plan-step run's most. */
export interface StepGrowth {
  own: number | undefined;
  runs: Record<string, number>;
}

/** The growth the chat's plan steps have added, summed over the runs seen. Each run keeps the
 * most it was seen to add, so a reattach partway through a step (whose first usage after the
 * resume is a later, larger prompt) never takes back what was already counted. Once the chat's
 * own fill has moved from the one it was counted over (its own turn ran where this app did not
 * see it, on another device or before a reopen), that fill holds the steps' work: none is added. */
export function stepGrowth(g: StepGrowth | undefined, own: number | undefined): number {
  if (!g || g.own !== own) return 0;
  return Object.values(g.runs).reduce((a, n) => a + n, 0);
}

/** Thrown when a chat-attachment upload fails mid-send: the turn is aborted
 * before anything lands in the transcript, so the composer can keep the typed
 * text and staged files for a retry (rather than losing them). */
export class AttachmentUploadError extends Error {
  constructor() {
    super("chat attachment upload failed");
    this.name = "AttachmentUploadError";
  }
}

/** The three conversation tabs and the agents each owns. Full Brain is the Curator
 * (your knowledge base, full domain access); Research is Jerv (web), Teacher (study
 * tutor), or the Archivist (Gmail organizer) — none read your notes; **Entry** hosts
 * the note conversations the ingest engine opens, one per note. A null mode means no
 * conversation is on screen (Entry showing its notes list, or a capture sub-mode), so
 * the controller does no network work.
 *
 * ⟲ `note_ingest` moved off Full Brain on 2026-09-14, when the owner settled where a
 * note conversation lives: *"I want you to keep the one omnibox just like jerv. The
 * difference is the default view of entry would be notes. And when you select a note,
 * it basically loads a conversation the same as if I had swiped left inside of jerv and
 * picked a different conversation."* A note thread is an Entry conversation; listing it
 * on Full Brain as well would put the same chat behind two tabs and make the Chats panel
 * a second picker for a surface whose picker is the notes list. */
export type ConvMode = "research" | "fullbrain" | "entry" | "coder";
/** Which agents' sessions a tab LISTS. `note_ingest` is here and not in
 * NEW_AGENT_OPTIONS: an ingested note opens its own thread (backend
 * `analysis/converse.py`, AGENT_INGEST_CONVERSATION_PLAN.md W2) and a person never
 * starts one by hand. */
const MODE_AGENTS: Record<ConvMode, readonly string[]> = {
  // `jerv_light` is the watch's: its day's Watch chat is listed to read back, never started here.
  research: [
    "jerv",
    "teacher",
    "archivist",
    "jmolt_observer",
    "minecraft_dave",
    "traveller_rules",
    "jerv_light",
  ],
  fullbrain: ["curator"],
  entry: ["note_ingest"],
  // A Coder session's chat (CODER_SESSIONS_PLAN C4). Its picker is the Coder screen's
  // session list, and the session is made by `POST /api/coder/sessions`, never here.
  coder: ["coder"],
};
/** Tabs that open ONE conversation by id and never pick one themselves. Entry's picker
 * is the notes list: the owner taps a note, the surface resolves that note's session and
 * opens it. So the mode-resolve effect must not land on "the newest note conversation",
 * auto-create anything, or fall back to the Chats picker — an Entry with no note tapped
 * is not a conversation at all, it is the list. */
const TARGETED_ONLY: Record<ConvMode, boolean> = {
  research: false,
  fullbrain: false,
  entry: true,
  coder: true,
};
/** The tab that HOSTS a persona. A handoff (a Tasks run, a notes-tab redirect) has a
 * session id and its agent, and must flip to the right tab before opening it — an
 * unknown persona lands in Research, where every non-owner-data agent lives. Derived
 * from MODE_AGENTS so a persona cannot be listed on one tab and opened on another. Never
 * `coder`: a Coder chat lives on the Coder screen, not behind a home tab. */
export function modeForAgent(agent: string): Exclude<ConvMode, "coder"> {
  if (MODE_AGENTS.entry.includes(agent)) return "entry";
  return MODE_AGENTS.fullbrain.includes(agent) ? "fullbrain" : "research";
}

/** The personas that read the owner's notes — the backend's `reads_knowledge_base`. A
 * notes-grounding verdict ("not in your notes") is a claim about THESE agents' answers only;
 * on any other surface there are no notes for a claim to be missing from. An absent agent
 * is curator, the server's default. */
const NOTES_AGENTS: ReadonlySet<string> = new Set(["curator", "note_ingest"]);
export function readsNotes(agent: string | undefined): boolean {
  return NOTES_AGENTS.has(agent ?? "curator");
}

/** Which agents the new-chat picker OFFERS, per tab — a subset of MODE_AGENTS.
 * `note_ingest` is deliberately absent: the engine opens a note conversation with a
 * captured note as turn 0, and a hand-started one would be the persona W3 hands the
 * graph writes to, running under owner-picked scopes with no note behind it. The
 * backend refuses it as well (`agents.ENGINE_ONLY_PERSONAS`), so offering it here
 * would only be a button that 422s. */
const NEW_AGENT_OPTIONS: Record<ConvMode, readonly string[]> = {
  research: ["jerv", "teacher", "archivist", "jmolt_observer", "minecraft_dave", "traveller_rules"],
  fullbrain: ["curator"],
  // Entry's conversations are the ingest engine's; there is nothing to start here.
  entry: [],
  coder: [],
};
/** The agent a re-click / empty-state start spins up for each tab. Entry has none —
 * `startFresh` and the auto-create both refuse it (TARGETED_ONLY). */
const NEW_AGENT: Record<ConvMode, string> = {
  research: "jerv",
  fullbrain: "curator",
  entry: "",
  coder: "",
};
/** The owner holds every scope, so a fresh Curator reads the whole brain; Jerv
 * (and Teacher) read no owner data, so they start with an empty firewall scope. */
const ALL_DOMAINS = ["general", "health", "finance", "location"];
const newSessionBody = (mode: ConvMode): SessionCreate =>
  mode === "fullbrain"
    ? { domain_scopes: ALL_DOMAINS, agent: "curator" }
    : { domain_scopes: [], agent: "jerv" };

/** The latest non-archived session whose agent belongs to the mode — what a tab
 * reopens when you switch into it (active or ended, newest by last activity).
 *
 * Keyed on the STARTABLE agents, not everything the tab lists: a note conversation
 * is opened by the ingest engine, so on a busy capture day it is always the newest
 * Full Brain session, and landing there would mean tapping Full Brain to talk to the
 * Curator and getting last night's grocery note instead. Note threads are reached
 * from the chat list (and, in W3, the notes tab) — never by hijacking the tab. */
function latestForMode(sessions: AgentSession[], mode: ConvMode): AgentSession | null {
  const agents = NEW_AGENT_OPTIONS[mode];
  return (
    sessions
      .filter((s) => agents.includes(s.agent) && s.status !== "archived")
      .sort((a, b) => Date.parse(b.last_active_at) - Date.parse(a.last_active_at))[0] ?? null
  );
}

// Recovery poll cadence after a dropped stream: the turn keeps running detached
// server-side, so we reconnect to its live stream (and, failing that, re-check the
// transcript) until the finished exchange lands. The ceiling must OUTLAST the longest
// a turn can run server-side — the backend hard turn cap (_MAX_TURN_WALL_CLOCK_S, 3600s)
// — plus a margin, so the client never gives up on a still-running turn (which stranded
// it as "Something went wrong" AND dropped the Stop button while the detached turn — and
// its sub-agent fan — kept pegging the GPU with no way left to cancel it). While recovery
// runs, the bubble stays streaming and `runId` stays set, so Stop remains live throughout.
const RECONCILE_INTERVAL_MS = 3000;
const RECONCILE_TIMEOUT_MS = 3_720_000;

// How often a foregrounded chat whose plan is actively working polls for a plan-continuation
// turn that started server-side, so it can reattach and stream the step live. A continuation
// begins ~60s after the owner's turn settled, and a foreground client never re-observes the
// session's `last_run_status`, so the once-per-mount reload reattach can't catch it.
const PLAN_LIVE_POLL_MS = 4000;

// How long a dropped run-announcement stream (GET /api/chat/events) waits before it reconnects.
// The session list and the open chat are refreshed on every reconnect, so a turn that started
// or ended while it was down still shows.
const RUN_EVENTS_RETRY_MS = 5000;

export interface FullBrainDeps {
  listSessions: () => Promise<AgentSession[]>;
  createSession: (body: SessionCreate) => Promise<AgentSession>;
  chat: (body: ChatRequest, signal?: AbortSignal) => AsyncGenerator<ChatEvent>;
  chatResume: (runId: string, after: number, signal?: AbortSignal) => AsyncGenerator<ChatEvent>;
  /** A session's live turn (run id + a snapshot of its render so far + the frame offset the
   * snapshot reaches), or null when it has none — how a reloaded PWA finds a still-running
   * detached turn to reattach to and seeds its bubble before resuming the live stream. */
  sessionLiveRun: (sessionId: string) => Promise<LiveRun | null>;
  cancelChatRun: (runId: string) => Promise<void>;
  stopChatHelper: (runId: string, childId: string) => Promise<void>;
  /** Send jerv a message mid-turn (`POST /chat/runs/{id}/notes`); null when the turn has
   * ended. Optional: a view without it queues the message for after the turn instead. */
  sendOwnerNote?: (
    runId: string,
    text: string,
    attachmentIds?: string[],
  ) => Promise<{ id: string; sentAt: number } | null>;
  /** Every turn of the owner's that starts or ends, wherever it was started — how an open chat
   * attaches to a run it did not start (the desk panel's spoken turn). Optional: a view
   * without it keeps the poll and visibility refresh alone. */
  chatEvents?: (signal?: AbortSignal) => AsyncGenerator<RunAnnouncement>;
  getTranscript: (sessionId: string) => Promise<TranscriptTurn[]>;
  /** This device's last copy of a chat, drawn before the box answers. Optional: a view
   * without it waits for the box. */
  cachedTranscript?: (sessionId: string) => Promise<TranscriptTurn[] | null>;
  renameSession: (id: string, title: string) => Promise<void>;
  deleteSession: (id: string) => Promise<void>;
  archiveSession: (id: string) => Promise<void>;
  unarchiveSession: (id: string) => Promise<void>;
  rescopeSession: (id: string, domainScopes: string[]) => Promise<void>;
  /** Optional: a view without it shows no switch. */
  setSessionSearchable?: (id: string, searchable: boolean) => Promise<void>;
  /** Optional: a view without it shows no retention or Never choice. */
  setSessionPolicy?: (id: string, policy: SessionPolicy) => Promise<void>;
  uploadChatAttachment: (sessionId: string, file: File) => Promise<ChatAttachment>;
  getChatCapabilities: () => Promise<{
    supports_vision: boolean;
    can_analyze_images: boolean;
    context_window: number;
  }>;
}

/** How long a send waits for the box's transcript while the chat shows its saved copy. */
const COPY_WAIT_MS = 3000;

const LIVE: FullBrainDeps = {
  listSessions: api.listSessions,
  createSession: api.createSession,
  chat: api.chat,
  chatResume: api.chatResume,
  sessionLiveRun: api.sessionLiveRun,
  cancelChatRun: api.cancelChatRun,
  stopChatHelper: api.stopChatHelper,
  sendOwnerNote: api.sendOwnerNote,
  chatEvents: api.chatEvents,
  getTranscript: api.getTranscript,
  cachedTranscript: api.cachedTranscript,
  renameSession: api.renameSession,
  deleteSession: api.deleteSession,
  archiveSession: api.archiveSession,
  unarchiveSession: api.unarchiveSession,
  rescopeSession: api.rescopeSession,
  setSessionSearchable: api.setSessionSearchable,
  setSessionPolicy: api.setSessionPolicy,
  uploadChatAttachment: api.uploadChatAttachment,
  getChatCapabilities: api.getChatCapabilities,
};

/** What the desk panel put in front of the owner's spoken words before firmware-c6 0.0.14's box
 * change (backend `panel_agent.LEGACY_VOICE_PREFIX`, kept equal by a backend test). Those rows
 * stored it as his message; a turn now says it is spoken out of band and stores only his words,
 * so the old rows are stripped as they are shown rather than rewritten. */
export const LEGACY_VOICE_PREFIX =
  "(By voice from my desk panel: answer in a sentence or two, plain words.) ";

/** A user turn's text as the owner said it: an old desk-panel row loses the prefix above. */
export function ownerWords(text: string): string {
  return text.startsWith(LEGACY_VOICE_PREFIX) ? text.slice(LEGACY_VOICE_PREFIX.length) : text;
}

// The mid-turn messages a stored turn's steps carry, in the order jerv read them.
function ownerNotes(t: TranscriptTurn): Pick<TranscriptMessage, "notes"> {
  const notes = t.tools.flatMap((tool) =>
    (tool.owner_notes ?? []).map((n) => ({
      id: n.id,
      text: n.text,
      sentAt: n.sent_at * 1000,
      readAt: n.read_at * 1000,
      ...(tool.id ? { readOn: tool.id } : {}),
      ...(n.relay ? { relay: n.relay } : {}),
      ...(n.files?.length ? { files: n.files } : {}),
    })),
  );
  return notes.length ? { notes } : {};
}

/** Map a persisted turn back into a transcript message — assistant turns rebuild
 * their tool steps, note sources, and any staged-proposal / resolved-entity chips
 * so the bubble (and its inline entity links) replay in full. */
function cardAnswerOf(t: TranscriptTurn): { cardAnswer?: CardAnswerKind } {
  if (t.role !== "user") return {};
  const kind = storedCardAnswer(t.meta, t.content);
  return kind ? { cardAnswer: kind } : {};
}

export function fromTurn(t: TranscriptTurn): TranscriptMessage {
  return {
    role: t.role,
    text: t.role === "user" ? ownerWords(t.content) : t.content,
    tools: t.tools.map((tool) => ({
      id: tool.id,
      name: tool.name,
      ...(tool.ok === null ? {} : { ok: tool.ok }),
      ...(tool.args ? { args: tool.args } : {}),
      ...(tool.summary ? { summary: tool.summary } : {}),
      // A running tool's progress so far, carried by a live turn's snapshot so a writer's
      // deltas after the resume offset add onto what streamed before it.
      ...(tool.progress ? { progress: tool.progress } : {}),
      // `?? []`: a persisted step is normally seeded with `sources: []`, but a server-authored
      // step (e.g. a deepest-run progress tick) may omit it — tolerate that rather than throw,
      // since `t.tools.map` is eager and one bad step would blank the entire transcript on load.
      sources: (tool.sources ?? []).map((s) => ({
        noteId: s.note_id,
        domain: s.domain,
        text: s.snippet,
      })),
      ...(tool.web_sources?.length ? { webSources: tool.web_sources } : {}),
      ...(tool.proposal ? { proposal: tool.proposal } : {}),
      ...(tool.entities?.length ? { entities: tool.entities } : {}),
      ...(tool.facts?.length ? { facts: tool.facts } : {}),
      ...(tool.truncated ? { truncated: true } : {}),
      ...(tool.result_brief ? { result: tool.result_brief } : {}),
      // A step view replays onto its own step; the bubble's list below skips the same set,
      // so a reopened turn puts the code listing back exactly where it was live. A Coder
      // diff goes to the step's diff list, the shape the live reducer builds.
      // (`diffs` since every diff was stored; a turn stored before keeps its last in `view`.)
      ...(tool.diffs?.length
        ? { diffs: tool.diffs }
        : tool.view?.view === "diff"
          ? { diffs: [tool.view] }
          : tool.view && STEP_VIEWS.has(tool.view.view)
            ? { view: tool.view }
            : {}),
      ...(tool.fan?.children?.length
        ? {
            fan: {
              treeSpent: 0,
              treeBudget: 0,
              children: tool.fan.children.map((c) => {
                // A running child on a settled step was cut with it; on a step still in
                // flight (a live turn's snapshot, on reattach) it is still working.
                const cut = c.status === "running" && tool.ok !== null;
                const running = c.status === "running" && !cut;
                return {
                  childId: c.child_id,
                  persona: c.persona ?? "subagent",
                  label: c.label ?? "subagent",
                  depth: c.depth ?? 1,
                  status: cut ? ("failed" as const) : c.status,
                  phase: running ? "working" : c.status === "done" ? "done" : "stopped",
                  ...(c.step ? { step: c.step } : {}),
                  ...(c.trace?.length ? { liveTrace: c.trace } : {}),
                  ...(c.summary ? { summary: c.summary } : {}),
                  ...(running && c.answer ? { liveText: c.answer } : {}),
                };
              }),
            },
          }
        : {}),
      ...(tool.text_offset !== undefined ? { textOffset: tool.text_offset } : {}),
      ...(tool.reasoning_offset !== undefined ? { reasoningOffset: tool.reasoning_offset } : {}),
    })),
    // Rebuild the rich tool-result views (e.g. a list_card) so they replay too.
    views: t.tools.flatMap((tool) =>
      tool.view && !STEP_VIEWS.has(tool.view.view) ? [{ ...tool.view, tool_call_id: tool.id }] : [],
    ),
    streaming: false,
    reasoning: t.reasoning ?? "",
    thinking: false,
    // The owner's attached files (user turns only) replay as bubble chips.
    ...(t.attachments?.length ? { attachments: t.attachments } : {}),
    ...(typeof t.elapsed_ms === "number" ? { elapsedMs: t.elapsed_ms } : {}),
    ...(t.plan?.length ? { plan: t.plan } : {}),
    // Every stop replays, so a reopened turn that failed still says so (`stopNote`); dropping
    // all but a loop's made a failed turn read as a finished one on reopen.
    ...(t.stop_reason ? { stopReason: t.stop_reason } : {}),
    ...(t.continuation ? { continuation: t.continuation } : {}),
    ...(typeof t.seq === "number" && t.seq > 0 ? { seq: t.seq } : {}),
    ...(t.at ? { at: t.at } : {}),
    ...(t.meta?.refs?.length ? { refs: t.meta.refs } : {}),
    ...(t.meta?.edited ? { edited: true } : {}),
    ...cardAnswerOf(t),
    ...ownerNotes(t),
  };
}

// The model only ever receives prior turns as text, so an assistant turn that
// generated images appends a compact, machine-readable reference — each image's id
// (for edit_image's source_image_id) and seed (to reproduce or tweak) — so a later
// "edit that" or "use the same seed" turn can act on a picture it can't otherwise see.
export function historyContent(m: TranscriptMessage): string {
  if (m.role === "user") {
    // An attached image's id must persist in history so a later "is the person female?" /
    // "make it night" turn can pass it to analyze_image or edit_image instead of guessing
    // an id ("latest").
    // CACHE CONTRACT: the server mirrors this exact suffix format when it renders an
    // image-attach turn (backend attachment_content.decorated_history_text), so the
    // follow-up turn's KV prefix matches byte-for-byte and the image is never re-encoded.
    // Change the format there in the same PR, or every follow-up turn silently re-pays
    // the full vision encode (~35 s on the box). Videos are decorated too, under the same
    // marker: a short clip jerv watched inline is anchored at its turn exactly like an image.
    // A shelved file was never in the conversation; the server leaves it out too.
    const imgs = (m.attachments ?? []).filter(
      (a) => !a.shelved && (a.media_type.startsWith("image/") || a.media_type.startsWith("video/")),
    );
    const shelf = shelfHistorySuffix(m.attachments ?? []);
    if (imgs.length === 0) return m.text + shelf;
    const refs = imgs.map((a) => `source_attachment_id=${a.id} (${a.filename})`).join("; ");
    return `${m.text}\n\n[Images the owner attached this turn — ${refs}]${shelf}`;
  }
  if (m.role !== "assistant") return m.text;
  const refs = m.views
    .filter((v) => v.view === "generated_image")
    .map((v) => {
      const d = v.data;
      const id = typeof d.image_id === "string" ? d.image_id : "";
      if (!id) return "";
      const seed = typeof d.seed === "number" ? ` seed=${d.seed}` : "";
      const prompt = typeof d.prompt === "string" && d.prompt ? ` (${d.prompt})` : "";
      return `source_image_id=${id}${seed}${prompt}`;
    })
    .filter(Boolean);
  return refs.length
    ? `${m.text}\n\n[Images you generated this turn — ${refs.join("; ")}]`
    : m.text;
}

interface TrailStep {
  parent: string;
  child: string;
  linked: boolean;
}

export interface FullBrain {
  active: AgentSession | null;
  /** The sessions shown for the current tab — filtered to that mode's agents
   * (Research lists Jerv + Teacher; Full Brain lists Curator). */
  sessions: AgentSession[];
  /** The agents a new chat may use in this mode — drives the panel's picker
   * (Research offers Jerv + Teacher; Full Brain only Curator). */
  agentOptions: readonly string[];
  /** Refetch the session list + re-sync the open session by id — fired after an
   * in-card plan action (approve/edit/stop/continue) so the out-of-card plan_status
   * surfaces (composer pill + Chats badge) update without waiting for the next turn. */
  reloadSessions: () => void;
  panel: Panel;
  setPanel: (p: Panel) => void;
  /** The chat panel's open tab. Artifacts for any chat it was not set on, so opening another
   * chat's panel starts on its shelf. */
  chatTab: ChatPanelTab;
  setChatTab: (tab: ChatPanelTab) => void;
  /** Open the chat panel on one of its tabs (the omnibox's long press on a mode tab). */
  openChatTab: (tab: ChatPanelTab) => void;
  /** Open the chat panel on its Settings tab, where the model and reasoning picks live. */
  openChatSettings: () => void;
  /** Open the chat panel on its Tasks tab, where its watches and future tasks are listed (a
   * future task's card points there for its list). */
  openChatTasks: () => void;
  openProposal: string | null;
  setOpenProposal: (id: string | null) => void;
  messages: TranscriptMessage[];
  /** The OPEN chat has a turn streaming. Other chats may be streaming too — each chat
   * holds at most one turn, but several chats run side by side (up to MAX_LIVE_TURNS). */
  busy: boolean;
  /** Every chat with a turn streaming right now (and what each is doing) — drives the
   * session picker's per-row activity glyph so an in-flight thinking/render is visible
   * from any chat. Empty when idle. */
  activeTurns: ActiveTurn[];
  /** A turn can be sent only once a session (read scope) is chosen, this chat has no
   * stream in flight, and fewer than MAX_LIVE_TURNS chats are streaming. */
  canSend: boolean;
  /** Live context-window fill for the open chat, or null before the first usage
   * event — drives the composer's context-usage meter. */
  usage: ContextUsage | null;
  /** Abort the open chat's in-flight turn (the composer's Stop button), leaving every
   * other chat's turn running. A no-op when the open chat is idle; the
   * partial answer streamed so far stays on screen, settled as "Stopped". */
  stop: () => void;
  /** The open chat is a helper still working beside its parent's turn: it can't take a
   * message, and `stop` ends that helper alone. */
  helperRunning: boolean;
  /** The open chat's turn can take a message while it runs (`sendMidTurn`). */
  canMessageMidTurn: boolean;
  /** Send jerv a message while the open chat's turn runs: it rides in on jerv's next tool
   * step, with any `files` (uploaded first). False when it could not go (the turn just ended,
   * an upload failed), so the composer keeps it and queues it. */
  sendMidTurn: (text: string, files?: File[]) => Promise<boolean>;
  /** The open chat's composer references (the message menu's Quote, and Edit on an older
   * message of the owner's): they ride the next send, then clear. */
  composerRefs: ComposerRef[];
  addComposerRef: (ref: ComposerRef) => void;
  dropComposerRef: (index: number) => void;
  /** Edit and rerun the owner's latest message: that exchange comes off the chat and `text`
   * is answered in its place. False when it could not start (a turn is running). */
  editLast: (text: string) => Promise<boolean>;
  /** While jerv answers: a change to the owner's latest message, sent as a mid-reply message
   * that names the words it replaces. */
  correctLast: (oldText: string, text: string) => Promise<boolean>;
  /** Put words in the open chat's composer (an older message's Edit), above what is typed. */
  fillComposer: (text: string) => void;
  /** A transcript row's identity, for its React key and its read-aloud key. An edit reruns in
   * place, so the rows after it are new turns at old positions; the key changes with it. */
  turnKey: (index: number) => string;
  /** `appointmentId` rides a calendar handoff so the agent resolves that exact
   * appointment; the user bubble still shows only `text`. `files` are uploaded
   * first (in order) and ride the turn as attachments. */
  send: (
    text: string,
    opts?: {
      appointmentId?: string;
      files?: File[];
      proposalOutcome?: boolean;
      deferredOutcome?: boolean;
      /** A widget card's Ask Dave message, by the widget's id: Dave's words, confirmed by the
       * owner, so the turn starts as having read outside text (WIDGETS_PLAN.md §5b). */
      widgetAsk?: string;
      /** The past-chats ask whose reply this starts; it carries no words of the owner's. */
      chatSearchAsk?: string;
      /** An approval card's tap: the box writes the turn's words, and no bubble is drawn. */
      cardAnswer?: CardAnswer;
      coderMode?: CoderMode;
      /** Sent mid-turn but read too late: it starts this turn instead (the bubble says so). */
      lateNote?: boolean;
      /** Files already uploaded to this chat (a late mid-turn note's), riding with `files`. */
      uploaded?: ChatAttachment[];
      /** Edit and rerun: the owner's latest message as shown, which this send replaces. */
      editOf?: string;
    },
  ) => Promise<boolean>;
  /** A note thread's OPEN question set — the questions its last turn ended on (§3b I6),
   * empty everywhere else. Drives the live question block and the composer's carry strip;
   * derived from the transcript, so it is right on a reopened thread too. */
  openQuestions: AskedQuestion[];
  /** The half-answered block: question id -> the answer picked or typed, not yet sent.
   * Local state by design — nothing here has posted anything. */
  answers: Record<string, string>;
  /** Record one answer of the open set. It changes THIS map and nothing else: no request,
   * no enqueue, no conversation-state flip (§3b I6). */
  setAnswer: (questionId: string, answer: string) => void;
  /** The typed half of a block send that reached the server not at all, for the composer
   * to take back (the same seam a calendar handoff uses). "" whenever there is none, or
   * when the chat it belongs to is not the open one. */
  restoredText: string;
  /** The files of a mid-turn message that came back to the box with `restoredText`. */
  restoredFiles: File[];
  /** Why the server refused the open chat's last send outright (the POST itself answered
   * an error, so no turn ever ran): a Coder chat's "the session is not running", "a turn is
   * already running". Null otherwise; cleared by the next send. */
  refusal: string | null;
  /** The composer took it. */
  consumeRestoredText: () => void;
  /** The active conversation's per-conversation agent-model pick (its panel's
   * Settings tab), or null when the turn runs on the resolved default. Turn-local:
   * kept per session in memory, rides every send of that chat, and clears on reload. */
  modelOverride: ModelPick | null;
  /** Set (or clear, with null) the active chat's agent-model pick. A no-op when no
   * chat is open — there's no conversation to scope it to yet. */
  setModelOverride: (pick: ModelPick | null) => void;
  /** The active conversation's per-conversation reasoning-effort pick, or null when the
   * turn runs at the resolved route's own effort. Independent of the model pick, so it
   * can be set on the default route. Turn-local: rides every send, clears on reload. */
  effortOverride: ReasoningEffort | null;
  /** Set (or clear, with null) the active chat's reasoning-effort pick. A no-op when no
   * chat is open. */
  setEffortOverride: (effort: ReasoningEffort | null) => void;
  /** The owner pressed Compact now on the open chat: its next turn trims the history to the
   * keep level before it runs. Cleared once that turn is sent. */
  compactRequested: boolean;
  /** Ask (or stop asking) for the open chat to compact on its next turn. */
  setCompactRequested: (on: boolean) => void;
  /** Whether the agent's model can accept images — gates the chat attach
   * affordance. Defaults to false until the capability check answers (the safe
   * default: never offer an attach the model would reject; the paperclip simply
   * appears once vision is confirmed). */
  supportsVision: boolean;
  /** Whether jerv can analyze an attached image by id (the analyze_image tool is
   * wired — it delegates the look to a vision model). When true an attached image is
   * useful even on a text-only agent model, so the composer keeps offering attach in
   * research mode. Replaced canEditImages when the agent-side edit tools moved to the
   * Images launcher — the dead flag's hardcoded False silently hid the paperclip. */
  canAnalyzeImages: boolean;
  create: (body: SessionCreate) => Promise<AgentSession>;
  /** Re-clicking the active tab: start a new chat with that mode's default agent.
   * Reuses the open chat if it's already an empty one of that same agent, so a
   * repeated tap doesn't pile up blank sessions. */
  startFresh: () => void;
  open: (session: AgentSession) => void;
  /** Open a session by id (a Tasks run → its session). Records the request, fetches
   * the list if needed, and opens it once loaded — suppressing the mode's auto-open
   * of the latest chat in the meantime so the targeted session isn't clobbered. */
  /** Open a chat by id. `known` is that chat as already read (a notification's tap reads just
   * the one), so it opens at once rather than after the whole list loads. */
  requestOpen: (id: string, known?: AgentSession | null) => void;
  /** Open a helper's (or any spawned child's) own chat from inside this one, remembering
   * this chat so back returns to it. */
  openChild: (id: string) => void;
  /** Open another chat from inside this one (a link jerv wrote, a row of the chat panel): a
   * chat of its own, not a child, but back returns here just the same. */
  openLinked: (id: string) => void;
  /** The chat a child chat was opened from, while one is open. */
  parentChat: string | null;
  /** The chat back returns to: a child chat's parent, or the chat a linked one was opened from. */
  backChat: string | null;
  /** Return to `backChat`. False when there is none. */
  backToParent: () => boolean;
  /** Re-read the active chat's stored transcript now — for a surface that learns from
   * somewhere else that a turn it could not watch has landed. */
  reloadTranscript: () => void;
  /** Close the open conversation and show none (Entry's back to the notes list). */
  close: () => void;
  rename: (id: string, title: string) => void;
  remove: (id: string) => void;
  archive: (id: string) => void;
  unarchive: (id: string) => void;
  rescope: (id: string, domainScopes: string[]) => void;
  /** Let later chats search this one, or bar it. */
  setSearchable: (id: string, searchable: boolean) => void;
  /** Set a chat's retention or its Never for past-chat search; null when this view can't. */
  setPolicy: ((id: string, policy: SessionPolicy) => void) | null;
}

/** Drive a conversation surface. `mode` is which tab is on screen (or null when
 * the surface is off screen, which gates the network so nothing loads); it also
 * selects the agent group the tab reads and creates under. `autoStart` (the home
 * screen, not the tests) opens that group's most recent non-archived chat on
 * entry — or starts a fresh one if there is none. `deps` is injected in tests. */
export function useFullBrain(
  mode: ConvMode | null,
  deps: FullBrainDeps = LIVE,
  autoStart = false,
  /** A Coder chat's Plan/Build pick, carried by every send that names none (an ask card's
   * answer too): the runner sets the agent's mode only on a turn that carries one. */
  coderMode?: CoderMode,
): FullBrain {
  const { listSessions, createSession, chat, chatResume, cancelChatRun, stopChatHelper } = deps;
  const { sendOwnerNote } = deps;
  const { sessionLiveRun, chatEvents } = deps;
  const { getTranscript, cachedTranscript } = deps;
  const { renameSession, deleteSession, archiveSession, unarchiveSession } = deps;
  const { setSessionSearchable, setSessionPolicy } = deps;
  const { rescopeSession, uploadChatAttachment, getChatCapabilities } = deps;
  const enabled = mode !== null;
  const [sessions, setSessions] = useState<AgentSession[]>([]);
  // Read at a turn's settle, which runs in a closure from an older render.
  const sessionsRef = useRef(sessions);
  sessionsRef.current = sessions;
  // Pending late-title re-reads, cleared on unmount so none fires into a gone hook.
  const lateTitleTimers = useRef(new Set<ReturnType<typeof setTimeout>>());
  useEffect(() => {
    const timers = lateTitleTimers.current;
    return () => {
      for (const t of timers) clearTimeout(t);
      timers.clear();
    };
  }, []);
  const [loaded, setLoaded] = useState(false);
  const [active, setActive] = useState<AgentSession | null>(null);
  // A pending targeted open (requestOpen) — while set, the mode effect won't auto-
  // open the latest chat, so the requested session isn't clobbered before it loads.
  const pendingOpenRef = useRef<string | null>(null);
  const [panel, setPanel] = useState<Panel>("none");
  // Held with the chat it was set on, so the tab never carries over to another chat's panel.
  const [chatTabOf, setChatTabOf] = useState<{ id: string | null; tab: ChatPanelTab }>({
    id: null,
    tab: "artifacts",
  });
  const [openProposal, setOpenProposal] = useState<string | null>(null);
  // Live transcript keyed by session id, so an in-flight turn streams into ITS
  // session's buffer even while another chat is on screen — switching away and back
  // can't lose the running render. The visible `messages` is just this map's entry
  // for the active chat.
  const [messagesBySession, setMessagesBySession] = useState<Record<string, TranscriptMessage[]>>(
    {},
  );
  // The chats with a turn streaming right now (reactive twin of turnsRef's keys), so the
  // composer knows whether the OPEN chat is busy and the picker can glyph each live row.
  const [liveTurnIds, setLiveTurnIds] = useState<readonly string[]>([]);
  // Live context-window fill from the stream's `usage` events, per chat: two turns
  // streaming side by side each meter their own context. A chat's entry is dropped when
  // it is reopened idle, so its persisted fill shows instead of a stale live figure.
  const [usageBySession, setUsageBySession] = useState<Record<string, ContextUsage>>({});
  // Per chat, each plan-step run's growth past its first prompt (`chatHeadline`). Cleared by
  // the chat's own next turn, whose real prompt includes it; kept across chat switches, since
  // the stored fill a reopened chat meters from does not.
  const [stepGrowthBySession, setStepGrowthBySession] = useState<Record<string, StepGrowth>>({});
  // Each chat's per-slot fill seen live, laid over that session's stored map; keyed by
  // session for the same reason as usage, and dropped with it when the chat reopens idle.
  const [liveSlotsBySession, setLiveSlotsBySession] = useState<
    Record<string, Record<string, SlotFill>>
  >({});
  // The agent.turn model's total window, learned from the capabilities probe (and
  // refreshed by each live usage event). It lets the meter render a near-empty bar in
  // a fresh chat — the window is known before the first turn even though the fill isn't.
  const [windowHint, setWindowHint] = useState<number | null>(null);
  // Every in-flight turn, by the chat it streams into. The transcript-reload effects leave
  // a live chat's buffer alone (its turn isn't in the stored transcript yet), and a chat
  // switch preserves it — so returning to the chat still shows the running turn. Keyed by
  // session because the server allows one turn per chat (409) but several chats at once.
  const turnsRef = useRef<Map<string, LiveTurn>>(new Map());
  // Sessions we've already tried to reattach to this mount, so a re-render (or a stale
  // `last_run_status` the reattach couldn't confirm) doesn't re-fire the lookup in a loop.
  const reattachedRef = useRef<Set<string>>(new Set());
  // The agent model's vision capability, false until the check answers — the safe
  // default keeps the chat attach affordance hidden rather than offering one the
  // model would 415. It only ever flips true, so the paperclip appears once
  // vision is confirmed and never flashes a broken state on first paint.
  const [supportsVision, setSupportsVision] = useState(false);
  const [canAnalyzeImages, setCanAnalyzeImages] = useState(false);
  // Per-conversation agent-model picks (the chat panel's Settings tab), keyed by
  // session id: the chosen local model rides every send of that chat and is dropped
  // for the rest. In-memory only — "this conversation only" for this app session; a
  // reload reverts to the resolved default.
  const [modelOverrides, setModelOverrides] = useState<Record<string, ModelPick>>({});
  // Per-conversation reasoning-effort picks, keyed by session id and kept apart from the
  // model pick above: the level rides every send of that chat whether or not a model is
  // also picked (so the owner can dial reasoning on the default route), and the backend
  // applies it only when the turn's resolved model is reasoning-capable. In-memory only,
  // same "this conversation, this app session" scope as the model pick.
  const [effortOverrides, setEffortOverrides] = useState<Record<string, ReasoningEffort>>({});
  // Chats whose next turn compacts first (Compact now in the Context sheet), by session id.
  // In-memory like the picks above: a reload before the next message drops the request.
  const [compactRequests, setCompactRequests] = useState<Record<string, true>>({});
  // A note thread's half-answered question block, per session: question id -> the answer
  // the owner has picked or typed but not yet sent (§3b I6). Turn-local like the two
  // picks above — the block is INERT, so this draft is the only thing a tap changes, and
  // the send that carries it is the one event in the whole interaction.
  const [answerDrafts, setAnswerDrafts] = useState<Record<string, Record<string, string>>>({});
  // Per chat, so a quote picked in one chat never rides a send in another.
  const [refsBySession, setRefsBySession] = useState<Record<string, ComposerRef[]>>({});
  // How many edits each chat has rerun, the generation `turnKey` carries.
  const [editEpochs, setEditEpochs] = useState<Record<string, number>>({});
  // The open chat's id — the key the transcript loads against.
  const activeId = active?.id ?? null;
  // A proposal sheet belongs to the chat its chip is in: switching chats (a Tasks handoff,
  // a new chat, a mode switch) closes it rather than leaving it over another conversation.
  // biome-ignore lint/correctness/useExhaustiveDependencies: keyed on the chat id only.
  useEffect(() => {
    setOpenProposal(null);
  }, [activeId]);
  // A future task's result is seen once its chat opens here: the Tasks tile badge stops
  // counting it (tasks/viewed.ts).
  useEffect(() => {
    if (activeId !== null) markChatOpened(activeId);
  }, [activeId]);
  // The visible transcript: the active chat's buffer (empty until loaded). A stable
  // empty array keeps the reference steady across renders when there's nothing to show.
  // Chats opened from inside a chat, oldest first; `linked` marks one that is no child of it.
  // `expectTrailRef` is the chat a trail move is opening, so any other open (the picker, a new chat) drops the trail.
  const [chatTrail, setChatTrail] = useState<readonly TrailStep[]>([]);
  const expectTrailRef = useRef<string | null>(null);
  useEffect(() => {
    if (activeId === null || activeId === expectTrailRef.current) return;
    expectTrailRef.current = null;
    setChatTrail((t) => (t.length ? [] : t));
  }, [activeId]);
  // Only while the trail's child is the chat open: any other view keeps no back step.
  const trailTop = chatTrail.at(-1);
  const backChat = trailTop && trailTop.child === activeId ? trailTop.parent : null;
  const parentChat = trailTop?.linked ? null : backChat;
  const busy = activeId !== null && liveTurnIds.includes(activeId);
  // A helper still WORKING draws its chat from the parent's fan child (live, see
  // helperChat.ts): nothing of it is stored until it settles. Once it settles, its own
  // stored transcript is read and shown, so it carries the brief and all it stored.
  const fanChild =
    activeId !== null && parentChat !== null
      ? findHelper(messagesBySession[parentChat], activeId)
      : null;
  const liveHelper = fanChild?.status === "running" && !busy ? fanChild : null;
  const helperRunning = liveHelper !== null;
  const helperMessages = useMemo(
    () =>
      liveHelper && parentChat !== null && activeId !== null
        ? helperTranscript(liveHelper, helperBrief(messagesBySession[parentChat], activeId))
        : null,
    [liveHelper, parentChat, activeId, messagesBySession],
  );
  const stored = activeId !== null ? messagesBySession[activeId] : undefined;
  // A settled helper whose turn isn't readable yet (it is written just after it reports
  // done) or was never stored (a parent stopped mid-run) keeps its fan child's view.
  const settledHelper = useMemo(
    () =>
      fanChild && !helperRunning && !stored?.length && parentChat !== null && activeId !== null
        ? helperTranscript(fanChild, helperBrief(messagesBySession[parentChat], activeId))
        : null,
    [fanChild, helperRunning, stored, parentChat, activeId, messagesBySession],
  );
  const messages = helperMessages ?? settledHelper ?? stored ?? EMPTY_MESSAGES;
  const usage = (activeId !== null ? usageBySession[activeId] : undefined) ?? null;
  // Each live turn's session + what it's doing, recomputed as its buffer streams (so the
  // glyph flips thinking → rendering when an image tool starts).
  const activeTurns: ActiveTurn[] = liveTurnIds.map((sessionId) => ({
    sessionId,
    kind: turnKind(messagesBySession[sessionId]),
  }));
  // Claim a chat for a turn — before any await, so a second tap can't start a twin — and
  // release it when the turn settles. Release only the claim it made: a later turn in the
  // same chat (after this one settled) owns its own entry.
  const claimTurn = (sessionId: string, turn: LiveTurn): void => {
    turnsRef.current.set(sessionId, turn);
    setLiveTurnIds((prev) => (prev.includes(sessionId) ? prev : [...prev, sessionId]));
  };
  const releaseTurn = (sessionId: string, turn: LiveTurn): void => {
    if (turnsRef.current.get(sessionId) !== turn) return;
    turnsRef.current.delete(sessionId);
    setLiveTurnIds((prev) => prev.filter((id) => id !== sessionId));
  };
  // Update one session's buffer, leaving the others untouched — the streaming reducer
  // and the transcript load both go through here so a turn only ever edits its own chat.
  const setSessionMessages = useCallback(
    (sessionId: string, updater: (ms: TranscriptMessage[]) => TranscriptMessage[]) => {
      setMessagesBySession((prev) => ({ ...prev, [sessionId]: updater(prev[sessionId] ?? []) }));
    },
    [],
  );
  // Read in the resolve effect without making it a dependency (which would re-fire
  // it on every open/turn and re-pick the session).
  const activeRef = useRef(active);
  activeRef.current = active;
  // The same trick for a RUNNING turn: its recovery loop closes over the buffer as it was
  // when the send started, and what it has to know at the end is what the buffer holds now
  // (did any of this turn actually arrive?).
  const messagesRef = useRef(messagesBySession);
  messagesRef.current = messagesBySession;
  // A send that reached nothing, handed back: the typed half goes to the composer the way
  // a calendar handoff does, while `answerDrafts` takes the tapped half. Session-scoped, so
  // a turn that gave up while the owner was reading another chat cannot seed that chat's
  // box with words meant for this one.
  const [handedBack, setHandedBack] = useState<{
    session: string;
    text: string;
    files: File[];
  } | null>(null);
  // The files each mid-turn note of this device carried, kept so a note that comes back to
  // the box (a Stop beat jerv to it) brings its files back too, not only its words.
  const noteFiles = useRef(new Map<string, File[]>());
  const [refused, setRefused] = useState<{ session: string; text: string } | null>(null);
  // Stable: the omnibox's seeding effect keys on this identity (`HomeScreen`).
  const consumeRestoredText = useCallback(() => setHandedBack(null), []);
  // Words handed back to the box join any already waiting there for the same chat.
  const handBackText = useCallback((session: string, text: string, files: File[] = []) => {
    setHandedBack((cur) =>
      cur && cur.session === session
        ? {
            session,
            text: [cur.text, text].filter((t) => t !== "").join("\n\n"),
            files: [...cur.files, ...files],
          }
        : { session, text, files },
    );
  }, []);
  // Guards a single auto-create per mode entry against a fast double-fire.
  const creatingFor = useRef<ConvMode | null>(null);

  // Only this mode's agents belong on the tab; the picker offers the subset a person
  // may START (MODE_AGENTS also lists the engine-opened note conversation).
  const agentOptions = mode ? NEW_AGENT_OPTIONS[mode] : ["curator", "teacher", "jerv"];
  // A spawned sub-agent child carries its PERSONA as its agent ("research"/"review"/
  // "summarize"), not the tab's spawner agent, so a plain mode filter would drop every
  // child and the SessionsPanel rail would never see them. Keep a child whenever its
  // parent is a mode-visible top-level chat (so it nests under that chat) — and only
  // then, so a research-mode child never leaks as an orphan row into the fullbrain tab.
  const topLevelIds = new Set(
    mode
      ? sessions
          .filter((s) => !s.parent_session_id && MODE_AGENTS[mode].includes(s.agent))
          .map((s) => s.id)
      : [],
  );
  const visibleSessions = mode
    ? sessions.filter((s) =>
        s.parent_session_id
          ? topLevelIds.has(s.parent_session_id)
          : MODE_AGENTS[mode].includes(s.agent),
      )
    : sessions;

  // Probe the agent model's vision capability once the surface comes on screen —
  // it gates the chat attach affordance. A failed check leaves it false (attach
  // stays hidden), the safe default.
  useEffect(() => {
    if (!enabled) return;
    let stale = false;
    getChatCapabilities()
      .then((c) => {
        if (stale) return;
        setSupportsVision(c.supports_vision);
        setCanAnalyzeImages(c.can_analyze_images);
        setWindowHint(c.context_window);
      })
      .catch(() => {});
    return () => {
      stale = true;
    };
  }, [enabled, getChatCapabilities]);

  // Load the chat list once the surface comes on screen (the whole list, across
  // agents; the resolve effect narrows it to the mode).
  useEffect(() => {
    if (!enabled) return;
    let stale = false;
    listSessions()
      .then((all) => {
        if (stale) return;
        setSessions(all);
        setLoaded(true);
      })
      .catch(() => {
        if (!stale) setLoaded(true);
      });
    return () => {
      stale = true;
    };
  }, [enabled, listSessions]);

  // Resolve which chat the tab lands on whenever the mode changes (or the list
  // first loads). Open the group's most recent non-archived chat; with autoStart
  // and none to open, start a fresh one; without it, fall back to the picker.
  // biome-ignore lint/correctness/useExhaustiveDependencies: keyed on mode/loaded; reads the freshest sessions/active via state + ref.
  useEffect(() => {
    if (!enabled || !mode || !loaded) return;
    // A targeted open is pending — let the fulfill effect open it; don't auto-open
    // (or auto-create) this mode's latest chat over the top of it.
    if (pendingOpenRef.current !== null) return;
    // Entry opens one note conversation by id or none at all — never the newest note
    // thread, never a fresh one, and never the Chats picker over the notes list.
    if (TARGETED_ONLY[mode]) return;
    const latest = latestForMode(sessions, mode);
    if (latest) {
      if (latest.id !== activeRef.current?.id) open(latest);
      return;
    }
    if (autoStart) {
      if (creatingFor.current !== mode) {
        creatingFor.current = mode;
        void create(newSessionBody(mode))
          // A tap's chat asked for meanwhile wins over the tab's fresh one.
          .then((made) => {
            if (pendingOpenRef.current === null) open(made);
          })
          .catch(() => {})
          .finally(() => {
            if (creatingFor.current === mode) creatingFor.current = null;
          });
      }
      return;
    }
    // No chat and no auto-start — surface the picker rather than chat against none.
    setActive(null);
    setPanel("sessions");
  }, [enabled, mode, loaded, autoStart]);

  // Fulfill a pending targeted open (requestOpen) once its session is in the list.
  useEffect(() => {
    const want = pendingOpenRef.current;
    if (!enabled || want === null) return;
    const found = sessions.find((s) => s.id === want);
    if (found) {
      pendingOpenRef.current = null;
      open(found);
    }
  }, [enabled, sessions]);

  // Refetch the session list and re-sync the open session by id (the id is unchanged, so
  // the transcript effect doesn't re-fire). Reloads overlap, and an older answer landing
  // last would put a just-set title back: apply one only if nothing newer has been
  // applied (a local rename counts).
  const sessionsReloadSeq = useRef(0);
  const sessionsAppliedSeq = useRef(0);
  const reloadSessions = useCallback(() => {
    const seq = ++sessionsReloadSeq.current;
    listSessions()
      .then((all) => {
        if (seq <= sessionsAppliedSeq.current) return;
        sessionsAppliedSeq.current = seq;
        setSessions(all);
        setActive((cur) => (cur ? (all.find((s) => s.id === cur.id) ?? cur) : cur));
      })
      .catch(() => {});
  }, [listSessions]);

  // Reads of the active chat's stored transcript overlap (open, a settled helper's re-reads):
  // only the newest one applies, so an early empty answer can't land over a later full one.
  const transcriptReadSeq = useRef(0);
  // A chat drawn from this device's saved copy, and the open's read of the box that replaces
  // it: a send in that window waits for the box (bounded), so it never builds its history or
  // its recovery baseline on a copy that may be turns behind.
  const copyShown = useRef<Set<string>>(new Set());
  const openReads = useRef<Map<string, Promise<TranscriptMessage[] | null>>>(new Map());
  // Replay the active session's stored transcript on open/switch (keyed on id, so
  // a live turn's own setMessages never triggers a reload). A failure just leaves
  // the conversation empty.
  useEffect(() => {
    if (!enabled || activeId === null) return;
    // A turn is streaming live into this chat's buffer — its in-flight render isn't in
    // the stored transcript yet, so reloading would wipe it. Leave the live buffer be;
    // returning to the chat keeps showing the running turn.
    if (turnsRef.current.has(activeId)) return;
    let stale = false;
    // An idle chat meters from its persisted fill until its next turn reports usage
    // (token counts aren't part of the stored transcript), not from a figure left over
    // from a turn earlier in this app session.
    setUsageBySession((prev) => {
      if (!(activeId in prev)) return prev;
      const { [activeId]: _old, ...rest } = prev;
      return rest;
    });
    setLiveSlotsBySession((prev) => {
      if (!(activeId in prev)) return prev;
      const { [activeId]: _old, ...rest } = prev;
      return rest;
    });
    const seq = ++transcriptReadSeq.current;
    // A long chat opens at once from this device's last copy; the box's answer replaces it.
    let fresh = false;
    let copy: TranscriptTurn[] | null = null;
    const id = activeId;
    cachedTranscript?.(id)
      .then((turns) => {
        if (!turns || fresh || stale || seq !== transcriptReadSeq.current) return;
        if (turnsRef.current.has(id)) return;
        setSessionMessages(id, (ms) => {
          if (ms.length) return ms;
          copy = turns;
          copyShown.current.add(id);
          return turns.map(fromTurn);
        });
      })
      .catch(() => {});
    const read = getTranscript(id).then(
      (turns) => {
        fresh = true;
        const mapped = turns.map(fromTurn);
        // A newer open of this chat owns the screen and its flag: this answer is only theirs
        // to wait on, never to clear.
        if (stale || seq !== transcriptReadSeq.current) return mapped;
        // Unchanged since the copy on screen (the client hands back the very same array):
        // a long chat is not rebuilt and drawn a second time.
        // A send that started meanwhile (a late mid-turn message) owns the buffer now.
        if (turns !== copy && !turnsRef.current.has(id))
          setSessionMessages(id, (ms) => carryUnreadNotes(mapped, ms));
        copyShown.current.delete(id);
        return mapped;
      },
      (err: unknown) => {
        fresh = true;
        // Gone or not ours any more (deleted on another device): the copy goes too.
        if (err instanceof ApiError && (err.status === 404 || err.status === 403)) {
          void forgetTranscript(id);
          if (!stale && seq === transcriptReadSeq.current && copyShown.current.has(id)) {
            copyShown.current.delete(id);
            setSessionMessages(id, () => []);
          }
        }
        return null;
      },
    );
    openReads.current.set(id, read);
    void read.then(() => {
      if (openReads.current.get(id) === read) openReads.current.delete(id);
    });
    return () => {
      stale = true;
    };
  }, [enabled, activeId, getTranscript, cachedTranscript, setSessionMessages]);

  /** Re-read the active chat's stored transcript NOW.
   *
   * The id-keyed effect above fires on open and on switch, and a note conversation does
   * neither while it is being written: its session is opened once, the unattended pass
   * runs in the WORKER with nothing streaming to this client, and the transcript is
   * written in one go when the turn ends. So the owner sat on an open, empty thread
   * watching the GPU work and saw nothing appear — "until I backed out of the
   * conversation and went into it", which changed `activeId` and re-fired the effect.
   *
   * The same guard as both effects above: a turn streaming live into this chat's buffer
   * is not in the stored transcript yet, so reloading would wipe it. */
  const reloadTranscript = useCallback(() => {
    if (!enabled || activeId === null) return;
    if (turnsRef.current.has(activeId)) return;
    const seq = ++transcriptReadSeq.current;
    getTranscript(activeId)
      .then((turns) => {
        if (seq === transcriptReadSeq.current && !turnsRef.current.has(activeId)) {
          copyShown.current.delete(activeId);
          setSessionMessages(activeId, (ms) => carryUnreadNotes(turns.map(fromTurn), ms));
        }
      })
      .catch(() => {});
  }, [enabled, activeId, getTranscript, setSessionMessages]);

  // The helper on screen just settled: its turn is stored now (it was empty when opened),
  // so read it in place of the live view.
  const helperWasRunning = useRef(false);
  useEffect(() => {
    const settled = helperWasRunning.current && !helperRunning;
    helperWasRunning.current = helperRunning;
    if (!settled) return;
    reloadTranscript();
    // Its turn is written just after it reports done, so read once more a moment later.
    const again = setTimeout(reloadTranscript, 2000);
    return () => clearTimeout(again);
  }, [helperRunning, reloadTranscript]);

  // Reconcile the active chat on RESUME from the background. A PWA that was backgrounded
  // mid-plan doesn't remount and its `activeId` doesn't change, so the id-keyed reload above
  // never re-fires — plan-continuation turns that landed while hidden stay missing and a stale
  // "still researching…" streaming bubble lingers (with a runaway elapsed timer), until the
  // owner switches chats and back. That was the observed "reopen shows an old turn; re-nav
  // fixes it" bug. On becoming visible again, reload the active chat's settled transcript —
  // unless a turn is streaming live into it (turnsRef), whose in-flight render the stored
  // transcript doesn't hold yet. A genuinely-live continuation is re-found by the plan poll.
  useEffect(() => {
    if (!enabled || activeId === null) return;
    const onVisible = (): void => {
      if (document.visibilityState !== "visible") return;
      if (turnsRef.current.has(activeId)) return;
      getTranscript(activeId)
        .then((turns) => {
          copyShown.current.delete(activeId);
          setSessionMessages(activeId, () => turns.map(fromTurn));
        })
        .catch(() => {});
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, [enabled, activeId, getTranscript, setSessionMessages]);

  // Reattach to the active chat's still-running detached turn after a full reload. The
  // session reports `last_run_status === "running"` but this hook lost the in-memory run
  // handle, so without this the live deep-research/fan component never shows and the rail
  // reads "done". One attempt per session per mount — a null lookup means the status was
  // stale (a crashed/reaped run), so it isn't retried; `reattach` claims the chat in
  // turnsRef, so a live send takes precedence. `reattach` is hoisted (function decl), read fresh here.
  useEffect(() => {
    if (!enabled || activeId === null) return;
    if (active?.last_run_status !== "running") return;
    if (turnsRef.current.has(activeId)) return;
    if (reattachedRef.current.has(activeId)) return;
    reattachedRef.current.add(activeId);
    void reattach(activeId);
  }, [enabled, activeId, active?.last_run_status]);

  // A turn started anywhere else — the desk panel's spoken turn, a plan step, another device —
  // announces itself (GET /api/chat/events). The open chat attaches to one in its session the
  // way a reload does (`reattach`: the owner's words, then the live steps and reply), unless
  // a turn is already streaming into that chat (its own send is announced too); every
  // announcement refreshes the session list, so a new "Desk panel" chat appears without a
  // pull. The handler is re-read each render so it sees the current chat; the stream itself
  // stays open across chat switches and reconnects after a drop.
  const onRunAnnounced = useRef<(ev: RunAnnouncement) => void>(() => {});
  onRunAnnounced.current = (ev: RunAnnouncement): void => {
    reloadSessions();
    if (ev.session_id !== activeId || turnsRef.current.has(ev.session_id)) return;
    if (ev.type === "run_started") void reattach(ev.session_id);
    else reloadTranscript();
  };
  const onRunEventsReconnected = useRef<() => void>(() => {});
  onRunEventsReconnected.current = (): void => {
    reloadSessions();
    reloadTranscript();
  };
  useEffect(() => {
    if (!enabled || !chatEvents) return;
    const controller = new AbortController();
    let stopped = false;
    let retry: number | undefined;
    const run = async (first: boolean): Promise<void> => {
      if (!first) onRunEventsReconnected.current();
      try {
        for await (const ev of chatEvents(controller.signal)) onRunAnnounced.current(ev);
      } catch {
        // Dropped or refused: the poll and the visibility refresh still hold until it is back.
      }
      if (!stopped) retry = window.setTimeout(() => void run(false), RUN_EVENTS_RETRY_MS);
    };
    void run(true);
    return () => {
      stopped = true;
      window.clearTimeout(retry);
      controller.abort();
    };
  }, [enabled, chatEvents]);

  // Discover and stream a plan CONTINUATION turn that fires server-side while this chat is
  // open. The reload reattach above catches an already-running turn once per mount; a
  // continuation instead starts ~60s AFTER the owner's turn settled, and a foreground client
  // never re-observes `last_run_status`, so it would otherwise run invisibly (only appearing
  // on the next reload). While the active plan is working, poll its live-run and reattach on
  // a hit — `reattach` self-guards on `turnsRef`, so it never stacks on an in-flight
  // turn, and each step is a fresh run_id the next poll picks up. Paused while the tab is
  // hidden; stops once the plan leaves the working states.
  useEffect(() => {
    if (!enabled || activeId === null) return;
    const status = active?.plan_status;
    if (status !== "approved" && status !== "in_work") return;
    let stopped = false;
    const tick = (): void => {
      if (stopped || document.visibilityState === "hidden") return;
      if (turnsRef.current.has(activeId)) return;
      void reattach(activeId);
    };
    const id = window.setInterval(tick, PLAN_LIVE_POLL_MS);
    return () => {
      stopped = true;
      window.clearInterval(id);
    };
  }, [enabled, activeId, active?.plan_status]);

  function clearAnswers(sessionId: string): void {
    setAnswerDrafts((prev) => {
      if (!(sessionId in prev)) return prev;
      const { [sessionId]: _spent, ...rest } = prev;
      return rest;
    });
  }

  // What the owner sent mid-turn from this device that jerv never read (the turn was already
  // answering) is sent as the next message the moment the turn settles, so none of it is
  // lost; after a Stop it goes back to the box instead.
  // biome-ignore lint/correctness/useExhaustiveDependencies: a settle or a new note is the trigger
  useEffect(() => {
    if (busy || activeId === null) return;
    const last = messages[messages.length - 1];
    if (!last || last.role !== "assistant" || last.streaming) return;
    // A note jerv read needs its files no more: only an unread one can come back to the box.
    for (const n of last.notes ?? []) if (n.readAt !== undefined) noteFiles.current.delete(n.id);
    const [, unread] = takeUnreadNotes(messages, { local: true });
    if (unread.length === 0) return;
    const session = activeId;
    const text = unread
      .map((n) => n.text)
      .filter((t) => t !== "")
      .join("\n\n");
    // Already on the box, so they ride the next message by id rather than as a new upload.
    const uploaded = unread.flatMap((n) => n.files ?? []);
    setSessionMessages(session, (ms) => takeUnreadNotes(ms, { local: true })[0]);
    const files = unread.flatMap((n) => noteFiles.current.get(n.id) ?? []);
    for (const n of unread) noteFiles.current.delete(n.id);
    const handBack = () => handBackText(session, text, files);
    if (last.stopReason === "stopped" || last.stopReason === "cancelled") {
      handBack();
      return;
    }
    // Refused (a queued send took the chat first, or the box is at its cap): the words go
    // back to the box rather than nowhere.
    void send(text, { lateNote: true, uploaded }).then(
      (started) => started || handBack(),
      handBack,
    );
  }, [busy, activeId, messages]);

  async function send(
    textRaw: string,
    opts?: {
      appointmentId?: string;
      files?: File[];
      proposalOutcome?: boolean;
      deferredOutcome?: boolean;
      widgetAsk?: string;
      chatSearchAsk?: string;
      cardAnswer?: CardAnswer;
      coderMode?: CoderMode;
      lateNote?: boolean;
      uploaded?: ChatAttachment[];
      editOf?: string;
      editRefs?: MessageRef[];
    },
  ): Promise<boolean> {
    setRefused(null);
    // The chat is still showing this device's saved copy: wait (a few seconds at most) for
    // the box's answer, and take the history from it rather than from the copy.
    let current = messages;
    if (activeId !== null && copyShown.current.has(activeId)) {
      const id = activeId;
      // The open's read failed (offline, a 5xx): ask again now, or the chat would refuse every
      // send until something else happened to re-read it.
      const pending =
        openReads.current.get(id) ??
        getTranscript(id).then(
          (turns) => {
            const mapped = turns.map(fromTurn);
            copyShown.current.delete(id);
            setSessionMessages(id, (ms) => carryUnreadNotes(mapped, ms));
            return mapped;
          },
          () => null,
        );
      const fresh = await Promise.race([
        pending,
        new Promise<null>((resolve) => setTimeout(() => resolve(null), COPY_WAIT_MS)),
      ]);
      // Still not here: sending on a copy that may be turns behind would hand the model a
      // stale history and the turn's recovery a wrong baseline. The words stay in the box.
      if (!fresh) {
        setRefused({
          session: activeId,
          text: "This chat hasn't loaded from the box yet. Send again in a moment.",
        });
        return false;
      }
      current = fresh;
    }
    // An edit answers in place of the latest exchange: the history, the baseline and the
    // optimistic bubbles all start from the chat as it stood before that message.
    const editOf = opts?.editOf;
    const editAt = editOf !== undefined ? current.findLastIndex((m) => m.role === "user") : -1;
    if (editOf !== undefined) {
      if (editAt < 0) return false;
      current = current.slice(0, editAt);
    }
    const text = textRaw.trim();
    const files = opts?.files ?? [];
    const uploaded = opts?.uploaded ?? [];
    // The question block's answers ride THIS send (§3b I7): one send is one turn carrying
    // every answer plus whatever free text is in the box. Narrowed to the set that is
    // actually open, so a draft left over from a set the thread has moved past cannot
    // post an id `_pair` would only drop.
    const ask = openAsk(current);
    // ANSWERABLE ones only ride the send: a deploy-window step names its questions
    // positionally, and `_pair` drops those ids in silence.
    const asked = ask.answerable ? ask.questions : [];
    const draft = active ? (answerDrafts[active.id] ?? {}) : {};
    // The reply to a past-chats ask is not the owner writing: his half-filled block stays his.
    const chatSearchAsk = opts?.chatSearchAsk;
    const cardAnswer = opts?.cardAnswer;
    const answers = chatSearchAsk || cardAnswer ? [] : answerList(asked, draft);
    // The composer's references ride the owner's own sends only, never a server-made one.
    const ownSend =
      !opts?.deferredOutcome && !opts?.proposalOutcome && !chatSearchAsk && !cardAnswer;
    // An edit leaves the composer's references for the composer's own next message: what the
    // edited message itself quoted rides its rerun from the box's record (`editRefs` shows it).
    // A late note's references are already in its words (`midTurnText`): the composer's own
    // wait for the composer's next message.
    const menuRefs =
      ownSend && !opts?.lateNote && active && opts?.editOf === undefined
        ? (refsBySession[active.id] ?? [])
        : [];
    const bubbleRefs = opts?.editOf !== undefined ? (opts.editRefs ?? []) : shownRefs(menuRefs);
    // Returns whether the turn actually STARTED — a caller (the inline-approval card)
    // relies on this to know its outcome message was really delivered, not dropped by
    // the one-turn-per-chat guard or the concurrent-turn cap.
    if (
      !text &&
      files.length === 0 &&
      uploaded.length === 0 &&
      answers.length === 0 &&
      !chatSearchAsk
    )
      return false;
    // No scope yet — surface the picker rather than chatting against nothing.
    if (!active) {
      setPanel("sessions");
      return false;
    }
    if (turnsRef.current.has(active.id) || turnsRef.current.size >= MAX_LIVE_TURNS) return false;
    const turnSessionId = active.id;
    // Claimed before the uploads await, so a double tap can't start a twin turn here.
    const turn: LiveTurn = { controller: new AbortController(), runId: null };
    claimTurn(turnSessionId, turn);
    // Upload any staged files first (in order), so their ids ride the turn and the
    // chips render immediately on the user bubble. An upload failure aborts the
    // send WITHOUT touching the transcript — the omnibox keeps the typed text and
    // staged files so the owner can retry; nothing half-sent lands in the chat.
    let attachments: ChatAttachment[] = [...uploaded];
    if (files.length > 0) {
      try {
        attachments = [...uploaded];
        for (const file of files) {
          attachments.push(await uploadChatAttachment(active.id, file));
        }
      } catch {
        releaseTurn(turnSessionId, turn);
        throw new AttachmentUploadError();
      }
      // Stop tapped while the files uploaded: nothing reached /chat, so the send is
      // handed back whole (false keeps the composer's text) rather than shown as Stopped.
      if (turn.controller.signal.aborted) {
        releaseTurn(turnSessionId, turn);
        return false;
      }
    }
    const attachmentIds = attachments.map((a) => a.id);
    // The server binds what was shelved since the last turn to this one; the bubble shows it
    // as an "added" line at once, from what the shelf already knows (no wait on the box). One
    // that landed unseen shows on the next reload.
    const shelved =
      opts?.deferredOutcome || chatSearchAsk || cardAnswer ? [] : takeKnownShelf(active.id);
    const history = current.map((m) => ({ role: m.role, content: historyContent(m) }));
    // Snapshot before the optimistic append so a dropped-stream recovery knows how
    // many turns predate this exchange (the recovery loop waits for the transcript to grow).
    const baseline = current.length;
    // What the owner's bubble SAYS. An answers-only send arrives with `message` blank, and
    // the server renders the Q/A pairs into the turn's own text so the words survive a
    // failed clarification append (`clarify.owner_turn_text`); mirroring that here is what
    // keeps the optimistic bubble identical to the one a reload replays.
    //
    // Also over a send with NO structured answers, whenever a block is open above it: the
    // server sanitizes that turn's typed half too (a quoted `Q:`/`A:` cannot be allowed to
    // forge a pair — R3f's second review, finding 3b), so a bubble rendered from the raw
    // text would differ from the one a reload replays. The condition is the client's
    // mirror of the server's `reply is not None`: a thread with an open ask above the
    // composer is a thread the reply path files against.
    //
    // ⟲ **Mirrored off `ask.questions`, NOT off the answerable set** (R3f's fifth review,
    // finding 2). It read `asked.length`, and `asked` is empty on a READ-ONLY thread —
    // which the plan says every live waiting thread is in on day one. So on exactly the
    // path read-only was built for, the server sanitized (`record_owner_reply` claims a
    // `waiting_on_owner` thread whatever the PWA could name) and the client did not: the
    // owner quoted a question back in words, the bubble showed his `Q:`/`A:` standing and
    // the reload showed it cut, with the note holding a third thing. Whether the PWA can
    // NAME the questions has nothing to do with whether the server files the reply.
    const shownText =
      answers.length > 0 || ask.questions.length > 0 ? ownerTurnText(text, asked, draft) : text;
    // A deferred-outcome or approval-outcome turn is driven by server-authored text, not
    // owner input — so it appends NO user bubble (the answer stands on its own after the
    // analysis card or the approval's receipt). Rendering it as an owner bubble is the "guest
    // blurb" ("Enacted nothing … 0 approvals" in the owner's voice, 2026-12-23); the server
    // likewise persists these turns answer-only. Every other send shows the owner's message.
    // The send instant anchors the turn's total ("Thought for …" once it settles).
    const sentAt = Date.now();
    setSessionMessages(turnSessionId, (ms) =>
      opts?.deferredOutcome || opts?.proposalOutcome || chatSearchAsk
        ? [...ms, streamingAssistant(sentAt)]
        : [
            ...(editOf !== undefined ? ms.slice(0, editAt) : ms),
            {
              ...userMessage(shownText, [
                ...attachments,
                ...shelved.map((a) => ({ ...a, shelved: true })),
              ]),
              at: new Date(sentAt).toISOString(),
              ...(opts?.lateNote ? { lateNote: true } : {}),
              ...(bubbleRefs.length ? { refs: bubbleRefs } : {}),
              ...(editOf !== undefined ? { edited: true } : {}),
              ...(cardAnswer ? { cardAnswer: cardAnswer.kind } : {}),
            },
            streamingAssistant(sentAt),
          ],
    );
    if (menuRefs.length) {
      setRefsBySession(({ [turnSessionId]: _sent, ...rest }) => rest);
    }
    if (editOf !== undefined) {
      setEditEpochs((prev) => ({ ...prev, [turnSessionId]: (prev[turnSessionId] ?? 0) + 1 }));
    }
    // Reuse the note-capture warm fix (only when capture is on and fresh) so the
    // location tool can answer from the phone's current spot.
    const coords = freshCoords();
    const pick = modelOverrides[turnSessionId];
    const effort = effortOverrides[turnSessionId];
    // The server compacts nothing on the reply to an ask, so the request waits for a message.
    const compact = !chatSearchAsk && compactRequests[turnSessionId] === true;
    if (compact) {
      setCompactRequests(({ [turnSessionId]: _sent, ...rest }) => rest);
    }
    const turnMode = opts?.coderMode ?? coderMode;
    const body: ChatRequest = {
      session_id: turnSessionId,
      message: text,
      history,
      ...(opts?.appointmentId ? { appointment_id: opts.appointmentId } : {}),
      ...(coords ? { latitude: coords.latitude, longitude: coords.longitude } : {}),
      ...(attachmentIds.length ? { attachment_ids: attachmentIds } : {}),
      // Structured, never joined prose: a question id pairs each answer with the question
      // the ledger says is open, and a mispaired answer is a wrong sentence in the owner's
      // own note. An empty list is omitted and the turn behaves exactly as it always has.
      ...(answers.length ? { answers } : {}),
      // The owner's per-conversation picks ride every turn of this chat: the model and
      // the reasoning level independently, so either can be set without the other (the
      // backend drops a reasoning level a non-reasoning resolved model can't use).
      ...(pick ? { model: pick.id } : {}),
      ...(effort ? { reasoning_effort: effort } : {}),
      ...(compact ? { compact: true } : {}),
      // A Proposal enact outcome the owner produced inline — framed server-side as a
      // data report so the assistant follows up (not owner prose).
      ...(opts?.proposalOutcome ? { proposal_outcome: true } : {}),
      // A deferred tool call's finished result auto-resuming into the chat — framed
      // server-side as a data report so jerv acknowledges it (DEFERRED_TOOL_CALLS_PLAN P3).
      ...(opts?.deferredOutcome ? { deferred_outcome: true } : {}),
      // Ask Dave: shown word for word before it posts, yet still Dave's words, so the server
      // seeds the turn's outside reads and what it saves or schedules only asks.
      ...(opts?.widgetAsk ? { widget_ask: true, widget_id: opts.widgetAsk } : {}),
      ...(chatSearchAsk ? { chat_search_ask: chatSearchAsk } : {}),
      // A card's tap: the box writes the words from these and marks the turn (no bubble).
      ...(cardAnswer
        ? {
            card_answer: cardAnswer.kind,
            ...(cardAnswer.name ? { card_name: cardAnswer.name } : {}),
          }
        : {}),
      // A Coder chat's Plan/Build toggle: the OpenCode agent this turn runs as.
      ...(turnMode ? { coder_mode: turnMode } : {}),
      ...(menuRefs.length ? { refs: refsIn(menuRefs) } : {}),
      ...(editOf !== undefined ? { edit_of: editOf } : {}),
    };
    // Uploads succeeded and the turn is under way — `send` resolves HERE so the composer
    // clears the typed text and staged files immediately, rather than staying populated
    // for the whole turn (and, on a dropped connection, the multi-minute recovery). The
    // stream and any reconnect recovery run in the background; this chat stays busy until
    // they finish, so a second turn can't start in it and clobber this one's optimistic
    // bubbles (other chats are free to send meanwhile).
    //
    // The block is spent the moment its answers are on a turn: it freezes behind the new
    // user bubble (it is no longer the last message), and the draft it held is gone so a
    // second send cannot re-post the same answers against a set that is now closed.
    //
    // Spent, but not thrown away. A turn that reaches the server not at all left the block
    // frozen-and-answered with the draft gone (R3f's review, finding 7), so the owner
    // re-tapped three candidates against a block claiming he had already answered. The
    // snapshot rides the turn and comes back if it settles having reached NOTHING.
    //
    // ⟲ **What this comment used to say about recovering, and did not check** (R3f's
    // fourth review, finding 5 — the same paragraph the third review had already deleted
    // from DESIGN.md and the plan, left here word for word): that the restore is 62
    // minutes away, the send disabled throughout, and the owner with "no way to send his
    // answers again for an hour". Driven, it is not: while `busy` the composer's send IS
    // the Stop button (`Omnibox`, wired to this surface's `stop`), and one tap ends the
    // wait inside a `RECONCILE_INTERVAL_MS` sleep — ~3 s — rather than at
    // `RECONCILE_TIMEOUT_MS`, which is the ceiling on being patient, not the cost of
    // recovering.
    //
    // ⟲ **What Stop then DOES is decided by the run id, not by where the loop was**
    // (R3f's fifth review, finding 4). It used to be a race: a tap landing in the sleep
    // took `recover()`'s give-up branch and handed everything back, a tap landing inside
    // `resumeLive` returned through its own abort branch and handed back nothing — and
    // which one you got said nothing about whether the server had the turn. Both branches
    // now ride one predicate (`turn.runId === null`, see `recover`): no run id means
    // `/chat` never answered, so the answers reached no note and the whole send comes
    // back; a run id means `record_owner_reply` already filed them and the turn stays put,
    // Stopped, with the block frozen over a set the server has closed.
    const spent = answers.length > 0 ? draft : undefined;
    if (answers.length > 0) clearAnswers(turnSessionId);
    void runTurn(body, turn, turnSessionId, baseline, undefined, 0, spent);
    return true;
  }

  // Stream one turn to settlement in the background: fold its events into the live
  // bubble, and on a dropped connection recover the finished exchange from the
  // transcript rather than flashing an error. Owns the turn's claim on its chat, so it
  // must always reach its `finally` (hence the broad catch around the stream).
  async function runTurn(
    body: ChatRequest,
    turn: LiveTurn,
    turnSessionId: string,
    baseline: number,
    // Reattach mode (a full PWA reload): the turn already runs DETACHED server-side, so
    // there's no fresh POST — ride its live stream (chatResume), falling back to the
    // transcript exactly like a dropped-connection recovery. Set to the live run id.
    resumeRunId?: string,
    // Reattach mode: the absolute frame offset the seeded snapshot already covers, so the
    // resumed stream picks up AFTER it — no replaying (or missing) a frame. 0 for a fresh POST.
    resumeAfter = 0,
    // The question-block draft this turn spent, to hand back if the turn reaches nothing.
    spentAnswers?: Readonly<Record<string, string>>,
  ): Promise<void> {
    // How many SERVER frames we've folded — the offset a reconnect resumes from. Seeded from
    // the reattach snapshot's frame offset (0 for a fresh POST). The synthetic `run` event is
    // client-made (from the X-Run-Id header), so it doesn't count.
    let framesSeen = resumeAfter;
    // The turn's first usage event is its carried-forward floor (history + system +
    // new message, no tools yet); later steps in the same turn only stack transient
    // tool I/O on top. Captured once so the meter can shade base vs. transient.
    let turnBase: number | null = turn.meter?.base ?? null;
    // Whether the server's title for this chat arrived on the stream (`session_titled`).
    let titled = false;
    // The fullest research child this turn: children share one slot, so the slot's figure
    // is the one that came closest to its cap (the server files the same peak).
    let researchPeak = turn.meter?.slots.research?.used ?? -1;
    const { controller } = turn;
    let refusedAsk = false;
    let refusedEdit = false;
    // Fold one server event into the turn's own chat buffer (not whatever chat is on
    // screen — the owner may be viewing another session while this one streams). Usage
    // rides the whole conversation, so it's tracked apart from the transcript reducer.
    const fold = (event: ChatEvent): void => {
      if (event.type === "usage") {
        if (turnBase === null) turnBase = event.input_tokens;
        const fill: ContextUsage = {
          used: event.input_tokens + event.output_tokens,
          base: turnBase,
          window: event.context_window,
          ...(event.slot ? { slot: event.slot } : {}),
        };
        setUsageBySession((prev) => ({ ...prev, [turnSessionId]: fill }));
        const run = turn.runId;
        if (event.slot === "interactive") {
          setStepGrowthBySession((prev) => {
            if (!(turnSessionId in prev)) return prev;
            const { [turnSessionId]: _spent, ...rest } = prev;
            return rest;
          });
        } else if (event.slot && run) {
          const grown = Math.max(fill.used - fill.base, 0);
          const own = sessionsRef.current.find((x) => x.id === turnSessionId)?.context_slots
            ?.interactive?.used;
          setStepGrowthBySession((prev) => {
            const was = prev[turnSessionId];
            const runs = was && was.own === own ? was.runs : {};
            if (was && was.own === own && grown <= (runs[run] ?? 0)) return prev;
            return { ...prev, [turnSessionId]: { own, runs: { ...runs, [run]: grown } } };
          });
        }
        // Keep the seed window current with what the model actually ran against, so a
        // later fresh chat meters against the live figure rather than the probe's.
        setWindowHint(event.context_window);
        const slot = event.slot;
        if (slot) {
          const fill: SlotFill = {
            used: event.input_tokens + event.output_tokens,
            window: event.context_window,
          };
          setLiveSlotsBySession((prev) => ({
            ...prev,
            [turnSessionId]: { ...prev[turnSessionId], [slot]: fill },
          }));
        }
      } else {
        if (event.type === "subagent_usage" && event.used >= researchPeak) {
          researchPeak = event.used;
          const fill: SlotFill = { used: event.used, window: event.context_window };
          setLiveSlotsBySession((prev) => ({
            ...prev,
            [turnSessionId]: { ...prev[turnSessionId], research: fill },
          }));
        }
        setSessionMessages(turnSessionId, (ms) => applyEvent(ms, event));
        // A child was just minted server-side (children persist eagerly) — refresh the
        // sessions list so the manager's rail shows the sub-agent nested under this chat
        // WHILE it runs, not only after the turn settles.
        // A Coder child is an OpenCode session in the sandbox, never in the list.
        if (event.type === "subagent_spawned" && mode !== "coder") reloadSessions();
        // The top bar reads the session list, which otherwise refreshes only at settle —
        // minutes into a research turn. Re-read it so the server's new title shows now.
        if (event.type === "session_titled") {
          titled = true;
          reloadSessions();
        }
      }
    };
    // Reconnect to the still-running turn and resume folding its live events from where
    // the dropped stream left off. Returns true when it settled live (saw `done`) or was
    // Stopped; false to fall back to the transcript (the run already finished → 404, or
    // the reconnect dropped again before completing).
    const resumeLive = async (): Promise<boolean> => {
      const runId = turn.runId;
      if (!runId) return false;
      let settled = false;
      try {
        for await (const event of chatResume(runId, framesSeen, controller.signal)) {
          framesSeen += 1;
          fold(event);
          if (event.type === "done") settled = true;
        }
      } catch {
        if (controller.signal.aborted) {
          // A Stop landing HERE keeps the turn and hands nothing back, and that is not a
          // second policy: `resumeLive` runs only with a run id, and a run id is proof the
          // answers are already on the note (see `recover`'s give-up branch, which reaches
          // the same conclusion through the same predicate).
          setSessionMessages(turnSessionId, (ms) => endStream(ms, "stopped"));
          return true;
        }
        return false;
      }
      return settled;
    };
    // The detached-turn recovery loop: ride the live stream to settlement whenever the
    // socket is up, else recover the finished exchange from the transcript once it lands.
    // Keep retrying until it settles live, the turn persists, or the recovery window closes
    // — and NEVER implicitly cancel. A force-cancel on a flaky network used to orphan a long
    // sub-agent fan: it killed the healthy parent turn (persisting a blank spawn step with no
    // result and no synthesis view) while the child ran on to completion. Only the composer's
    // explicit Stop cancels a turn. Shared by the dropped-connection catch AND the reattach
    // path (same "the turn runs on, catch up to it" job).
    const recover = async (): Promise<void> => {
      const deadline = Date.now() + RECONCILE_TIMEOUT_MS;
      let recovered = false;
      while (!recovered && Date.now() < deadline && !controller.signal.aborted) {
        if (await resumeLive()) return;
        // The reconnect failed — the run finished and left the live registry, or the socket
        // dropped again on a still-live run. If the finished turn has persisted, show it;
        // otherwise wait and reconnect again (the detached turn keeps going).
        if (isForeground()) {
          try {
            const turns = await getTranscript(turnSessionId);
            // An edit's own exchange, not the old one it is still waiting to replace.
            const landed =
              body.edit_of === undefined ||
              turns.findLast((t) => t.role === "user")?.content.trim() === body.message.trim();
            if (turns.length > baseline && landed) {
              copyShown.current.delete(turnSessionId);
              setSessionMessages(turnSessionId, (ms) => carryUnreadNotes(turns.map(fromTurn), ms));
              recovered = true;
            }
          } catch {}
        }
        if (!recovered) await new Promise((r) => setTimeout(r, RECONCILE_INTERVAL_MS));
      }
      if (!recovered) {
        // The one outcome that means the turn reached nothing: no live run to ride and no
        // persisted exchange for the whole recovery window (or a Stop, which ends that
        // window early). Give the answers back, under anything typed into the block since,
        // so a retry does not start from blank — and put the THREAD back where the server
        // still has it.
        //
        // ⟲ **Dropping the optimistic exchange is R3f's fourth review, finding 6.** The
        // third review wrote that the frozen block "reports an outcome it does not itself
        // produce, and 'the POST reached nothing' is a state it cannot currently see" —
        // which named a defect as open work. It CAN see it: this is that state, and the
        // block is frozen for exactly one reason (the ask is no longer the last message,
        // `asked.openQuestions`). So the user turn that never left the device goes with
        // the answers, and the block re-arms live, holding them, with the server still
        // `waiting_on_owner` on the same set — instead of reading "2 answered" about a
        // send that reached nothing until a transcript reload replaced it.
        //
        // Only when NOTHING of the turn arrived, and only for a send the BLOCK made: a
        // stream that delivered text or a tool step before it dropped is a turn the server
        // has, whatever the recovery window then failed to reload, and un-sending that
        // would be the same misreport the other way up. Every other failed send keeps the
        // errored bubble it has always had — the owner's words stay on screen.
        //
        // ⟲ **A RUN ID is the proof, and the buffer is only the corroboration** (R3f's
        // fifth review, finding 1). `unsent` asks whether the optimistic bubble took a
        // token, a step, a view or a line of reasoning — which a POST that succeeded and
        // then lost its socket before the first frame has NOT, so the fourth round's fix
        // un-sent turns the server had already committed. `X-Run-Id` is minted by
        // `runlog.start`, and `record_owner_reply` runs BEFORE it (`api/agent.py`): it
        // claims the wait, flips the thread to `running` and appends the answers to the
        // note. So a run id means the answers ARE on the note and that question set is
        // CLOSED — re-arming the block over it would have the owner answer again into
        // `record_owner_reply`'s `state != "waiting_on_owner"` branch, which returns
        // `None` and files nothing, while `stop()` has left the thread `running` with no
        // turn and `useNoteThreads` (`!row.live`) has dropped its chip from the stream.
        // This is the same invariant `resumeLive`'s abort branch rides — `resumeLive`
        // only runs with a run id — so the two Stop paths now agree instead of racing:
        // the draft comes back exactly when no run id was ever minted, whichever branch
        // the tap lands in (§3b I6).
        const neverLeft =
          spentAnswers !== undefined &&
          turn.runId === null &&
          unsent(messagesRef.current[turnSessionId]);
        // Compact now rode a turn that never reached the server: ask again on the next one,
        // by the same proof (no run id) the answers above come back by.
        if (body.compact && turn.runId === null) {
          setCompactRequests((prev) => ({ ...prev, [turnSessionId]: true }));
        }
        setSessionMessages(turnSessionId, (ms) =>
          neverLeft
            ? ms.slice(0, -2)
            : endStream(ms, controller.signal.aborted ? "stopped" : "error"),
        );
        // Gated on the same predicate as the un-send, and not on `spentAnswers` alone:
        // handing the draft back over a turn the server HAS is the data-loss half of the
        // same misreport — the second send is discarded in silence by the closed-set
        // branch above, and the block then reports answers no note received.
        if (neverLeft) {
          setAnswerDrafts((prev) => ({
            ...prev,
            [turnSessionId]: { ...spentAnswers, ...(prev[turnSessionId] ?? {}) },
          }));
        }
        // The typed half of a MIXED send goes back with the tapped half — the bubble that
        // held it is gone, so without this the aside beside the answers is the one thing
        // the hand-back loses.
        if (neverLeft && body.message.trim() !== "") {
          setHandedBack({ session: turnSessionId, text: body.message, files: [] });
        }
      }
    };
    try {
      if (resumeRunId) {
        // No fresh POST — the turn is already live and detached. Ride it from the start.
        turn.runId = resumeRunId;
        await recover();
      } else {
        for await (const event of chat(body, controller.signal)) {
          if (event.type === "run") {
            turn.runId = event.run_id;
            continue;
          }
          framesSeen += 1;
          fold(event);
        }
        setSessionMessages(turnSessionId, (ms) =>
          ms[ms.length - 1]?.streaming ? endStream(ms, "end_turn") : ms,
        );
      }
    } catch (err) {
      if (controller.signal.aborted) {
        setSessionMessages(turnSessionId, (ms) => endStream(ms, "stopped"));
      } else if (
        mode === "coder" &&
        err instanceof ApiError &&
        !resumeRunId &&
        turn.runId === null
      ) {
        // A Coder POST answered with an error started no run (the session is stopped, a
        // turn is still reattaching), so riding the recovery loop would hold the composer
        // busy for an hour over nothing. Settle now and say why. jerv keeps its recovery:
        // its 409 means a live turn the loop reattaches to.
        setSessionMessages(turnSessionId, (ms) => endStream(ms, "refused"));
        setRefused({ session: turnSessionId, text: err.message });
      } else if (
        body.edit_of !== undefined &&
        err instanceof ApiError &&
        // Not "a turn is already running", which the recovery below reattaches to.
        (err.status === 422 || (err.status === 409 && err.message.startsWith(STALE_EDIT))) &&
        turn.runId === null
      ) {
        // The edited message is no longer the chat's last (another device moved on): nothing
        // came off it, so show the chat as the box has it and say why.
        setSessionMessages(turnSessionId, (ms) => endStream(ms, "refused"));
        setRefused({ session: turnSessionId, text: err.message });
        refusedEdit = true;
      } else if (body.chat_search_ask && !resumeRunId && turn.runId === null) {
        // The reply to a past-chats ask that may never have started: an approval that can't be
        // used, or a lost response. Waiting on it would hold the composer over nothing, so take
        // its bubble back (the sheet reads the ask again and offers Continue) and look once for
        // a turn that did start.
        setSessionMessages(turnSessionId, (ms) => (ms.at(-1)?.streaming ? ms.slice(0, -1) : ms));
        refusedAsk = true;
      } else {
        // The live stream dropped (the PWA backgrounded, a flaky socket, an idle-proxy cut).
        // The turn runs DETACHED server-side, so reconnect and ride it to settlement.
        await recover();
      }
    } finally {
      // The turn settled — release its chat (only now, not before the recovery loop, so a
      // Stop during the multi-minute recovery still cancels the detached turn by id) so
      // reopening it reloads the stored transcript (which carries the finished render)
      // instead of the live buffer, and drop the picker's activity glyph for it.
      releaseTurn(turnSessionId, turn);
      // Refresh the session so the panel/top bar pick up server-side changes the
      // turn caused: an auto-generated title (first turn) and the card metadata
      // (turn count, preview, staged count).
      reloadSessions();
      // The title is written beside the turn and can land after a short turn's stream has
      // closed; look once more a moment later, while the chat still shows no name.
      // The desk panel's placeholder counts as no name too (`session.is_unnamed`); one spare
      // re-read for an owner who chose those words costs nothing.
      const known = sessionsRef.current.find((s) => s.id === turnSessionId);
      const unnamed = known && (!known.title.trim() || known.title === "Desk panel");
      if (!titled && unnamed) {
        const timer = setTimeout(() => {
          lateTitleTimers.current.delete(timer);
          reloadSessions();
        }, LATE_TITLE_MS);
        lateTitleTimers.current.add(timer);
      }
    }
    // Once the turn has let go of the chat, or the reload would read past it.
    if (refusedEdit && activeRef.current?.id === turnSessionId) reloadTranscript();
    if (refusedAsk) {
      await reattach(turnSessionId).catch(() => {});
      // Nothing running: the reply may already be over, and stored.
      if (activeRef.current?.id === turnSessionId) reloadTranscript();
    }
  }

  // Reattach to a session's still-running turn after a FULL PWA reload. All the live-turn
  // state (the run id, the streaming buffer, the "a turn is active" flag) lives in this
  // hook's memory, so a reload loses it: the stored transcript has no in-flight turn (it
  // persists only at settle), so nothing renders, and the sub-agent rail reads "done"
  // because it has no live turn to key off. The server keeps the turn running detached and
  // knows its run id AND a snapshot of its render so far, so we look it up, seed the live
  // bubble FROM the snapshot, and resume the stream at the snapshot's frame offset — the
  // deep-research card, the partial answer, the sub-agent fan, and Stop all come back
  // immediately, even on a long fan whose early frames have evicted from the live buffer.
  async function reattach(turnSessionId: string): Promise<void> {
    const live = await sessionLiveRun(turnSessionId);
    // No live run — the session's `last_run_status` was stale (a crashed/reaped run the
    // server no longer holds). Leave the stored transcript as-is.
    if (!live) return;
    // A real send started in this chat while we were fetching the id — don't stomp its
    // live turn. A reattach never counts against the cap: the turn already runs server-side.
    if (turnsRef.current.has(turnSessionId)) return;
    const { runId, snapshot, frameIndex, elapsedMs, question, continuation, waitingNotes } = live;
    const { takesNotes, usage: meter, questionAttachments } = live;
    // The owner's words lead the in-flight turn: the stored transcript has them only once it
    // ends, and a turn started elsewhere (the desk panel) has no local bubble for them.
    const asked = question ? [userMessage(question, questionAttachments)] : [];
    const turn: LiveTurn = {
      controller: new AbortController(),
      runId,
      ...(takesNotes ? {} : { noNotes: true }),
      ...(meter ? { meter } : {}),
    };
    claimTurn(turnSessionId, turn);
    // The stream resumes past the usage frames already sent, so the meter starts from the
    // snapshot's figure, not 0 until the next step ends (minutes, on a slow fetch).
    if (meter) {
      const { slots, ...fill } = meter;
      setUsageBySession((prev) => ({ ...prev, [turnSessionId]: fill }));
      setLiveSlotsBySession((prev) => ({
        ...prev,
        [turnSessionId]: { ...prev[turnSessionId], ...slots },
      }));
      // A plan step's meter is the chat's own fill plus the step's growth (`chatHeadline`),
      // which only a folded frame wrote: seeded too, or it reads the bare fill until then.
      if (meter.slot && meter.slot !== "interactive") {
        const grown = Math.max(meter.used - meter.base, 0);
        const own = sessionsRef.current.find((x) => x.id === turnSessionId)?.context_slots
          ?.interactive?.used;
        setStepGrowthBySession((prev) => {
          const was = prev[turnSessionId];
          const runs = was && was.own === own ? was.runs : {};
          if (was && was.own === own && grown <= (runs[runId] ?? 0)) return prev;
          return { ...prev, [turnSessionId]: { own, runs: { ...runs, [runId]: grown } } };
        });
      }
    }
    // The streaming bubble the reattached stream folds into — seeded from the snapshot (the
    // render accumulated so far) so the card/answer show at once, not a blank bubble waiting
    // on frames the buffer may have evicted. `streaming` stays true so the resumed stream
    // keeps appending; `thinking` shows the disclosure only while reasoning leads the answer.
    // Back-date the start by how long the server says the turn has run, so the settled
    // "Thought for …" is the whole turn, not just the stretch since this reload.
    const startedAt = Date.now() - elapsedMs;
    const seed = (): TranscriptMessage => {
      const step = continuation ? { continuation } : {};
      const base = snapshot ? fromTurn(snapshot) : streamingAssistant(startedAt);
      // What the owner sent that jerv has not read yet still shows as waiting.
      const notes = [...(base.notes ?? []), ...(waitingNotes ?? [])];
      return {
        ...base,
        streaming: true,
        thinking: base.text === "" && base.reasoning.length > 0,
        startedAt,
        ...step,
        ...(notes.length ? { notes } : {}),
      };
    };
    // Load the settled transcript first (the in-flight turn isn't in it yet). `baseline` is
    // the settled turn count so the recovery loop's transcript fallback knows when the live
    // turn has landed.
    let baseline = 0;
    try {
      const turns = await getTranscript(turnSessionId);
      baseline = turns.length;
      copyShown.current.delete(turnSessionId);
      setSessionMessages(turnSessionId, () => [...turns.map(fromTurn), ...asked, seed()]);
    } catch {
      setSessionMessages(turnSessionId, (ms) => [...ms, ...asked, seed()]);
    }
    void runTurn(
      { session_id: turnSessionId, message: "", history: [] },
      turn,
      turnSessionId,
      baseline,
      runId,
      frameIndex,
    );
  }

  // The composer's Stop. The turn runs detached server-side, so cancel it by run id;
  // aborting the fetch only closes our stream (the `send` catch then settles the
  // partial bubble "stopped"). The chat is released in the turn's finally. Only the OPEN
  // chat's turn stops — any other chat streaming meanwhile runs on.
  function stop(): void {
    if (helperRunning && parentChat !== null && activeId !== null) {
      // In a working helper's chat, Stop ends that helper alone: jerv gets what it had and
      // the turn, with its other helpers, goes on.
      const parent = turnsRef.current.get(parentChat);
      if (parent?.runId) void stopChatHelper(parent.runId, activeId).catch(() => {});
      return;
    }
    const turn = activeId !== null ? turnsRef.current.get(activeId) : undefined;
    if (!turn || activeId === null) return;
    if (turn.runId) void cancelChatRun(turn.runId).catch(() => {});
    turn.controller.abort();
    // What jerv never read goes back to the box once the turn settles (the settle effect),
    // and one still on its way does too (`sendMidTurn`): a Stop is not a send.
    turn.stopped = true;
  }

  async function sendMidTurn(
    textRaw: string,
    files: File[] = [],
    // A correction made in place (`correctLast`) names its own message, and leaves whatever the
    // composer holds for the owner's next send.
    ownRefs?: ComposerRef[],
  ): Promise<boolean> {
    const sessionId = activeId;
    const composed = sessionId !== null ? (refsBySession[sessionId] ?? []) : [];
    const midRefs = ownRefs ?? composed;
    const text = midTurnText(textRaw.trim(), midRefs);
    const turn = sessionId !== null ? turnsRef.current.get(sessionId) : undefined;
    if ((!text && files.length === 0) || sessionId === null || !turn?.runId || !sendOwnerNote)
      return false;
    // The files go up first, as a send's do, so the note can name them; a failed upload keeps
    // the whole message in the box (false), queued for when the turn ends.
    const uploaded: ChatAttachment[] = [];
    try {
      for (const file of files) uploaded.push(await uploadChatAttachment(sessionId, file));
    } catch {
      return false;
    }
    let sent: { id: string; sentAt: number } | null = null;
    try {
      sent = await sendOwnerNote(
        turn.runId,
        text,
        uploaded.map((a) => a.id),
      );
    } catch {
      sent = null;
    }
    const handBack = () => handBackText(sessionId, text, files);
    if (turn.stopped) {
      // Stop landed while it was on its way: it goes back to the box, like every unread word.
      handBack();
      return true;
    }
    // Refused (the turn just ended, or took its last message): the box keeps it, files and
    // all, and sends it the moment the turn settles.
    if (sent === null) return false;
    if (turnsRef.current.get(sessionId) !== turn) {
      // The turn settled before the answer came back, and another may have started: this
      // note was never read, so it goes on as its own message, its references in its words.
      if (!ownRefs && composed.length) setRefsBySession(({ [sessionId]: _sent, ...rest }) => rest);
      void send(text, { lateNote: true, uploaded }).then(
        (started) => started || handBack(),
        handBack,
      );
      return true;
    }
    if (files.length) noteFiles.current.set(sent.id, files);
    if (!ownRefs && composed.length) setRefsBySession(({ [sessionId]: _sent, ...rest }) => rest);
    const note = {
      id: sent.id,
      text,
      sentAt: sent.sentAt,
      local: true,
      ...(uploaded.length ? { files: uploaded } : {}),
    };
    setSessionMessages(sessionId, (ms) => addWaitingNote(ms, note));
    return true;
  }

  async function editLast(textRaw: string): Promise<boolean> {
    const last = messages.findLast((m) => m.role === "user");
    if (!last || busy) return false;
    // The old message's files go with the new wording: the rewind hands them back unbound. A
    // late note's worded references stay on it, since the box holds them only as words.
    return send(wordedLead(last.text) + textRaw.trim(), {
      editOf: last.text,
      ...(last.refs?.length ? { editRefs: last.refs } : {}),
      ...(last.attachments?.length ? { uploaded: last.attachments.filter((a) => !a.shelved) } : {}),
    });
  }

  async function create(body: SessionCreate): Promise<AgentSession> {
    const created = await createSession(body);
    setSessions((prev) => [created, ...prev]);
    return created;
  }

  // Re-clicking the active tab. Reuse the open chat when it's already an empty one
  // of the mode's default agent (so a repeated tap doesn't pile up blanks); else
  // spin up a fresh chat — Curator with full domain access, or a new Jerv.
  function startFresh(): void {
    if (!mode || TARGETED_ONLY[mode]) return;
    const empty = active && messages.length === 0 && (active.turn_count ?? 0) === 0;
    if (empty && active.agent === NEW_AGENT[mode]) {
      setPanel("none");
      return;
    }
    void create(newSessionBody(mode))
      .then(open)
      .catch(() => {});
  }

  /** Close whatever is open without opening anything else — Entry's back out of a note
   * conversation to the notes list. Drops any pending targeted open too, so a slow
   * lookup cannot re-open the note the owner has just left. */
  function close(): void {
    pendingOpenRef.current = null;
    setActive(null);
    setPanel("none");
  }

  function open(session: AgentSession): void {
    // Opening another chat drops a targeted open still waiting on the list: the owner moved on,
    // and the list landing must not take them back.
    if (pendingOpenRef.current !== null && pendingOpenRef.current !== session.id) {
      pendingOpenRef.current = null;
    }
    const switching = session.id !== active?.id;
    setActive(session);
    setPanel("none");
    // Re-opening the current chat must NOT disturb its buffer (its id is unchanged, so
    // the id-keyed effect wouldn't re-fire to repopulate it). On an actual switch, drop
    // the other chats' cached buffers (the effect reloads the opened one) but PRESERVE
    // every chat with a live turn, so returning to one still shows its running render.
    if (!switching) return;
    setMessagesBySession((prev) => {
      const kept: Record<string, TranscriptMessage[]> = {};
      for (const id of turnsRef.current.keys()) {
        const buf = prev[id];
        if (buf) kept[id] = buf;
      }
      return kept;
    });
  }

  function requestOpen(id: string, known?: AgentSession | null): void {
    pendingOpenRef.current = id;
    // Asking for a DIFFERENT chat blanks the open one at once: while the requested
    // session loads, the surface must not go on showing the conversation the owner just
    // navigated away from — on Entry that is the previous note's thread under the new
    // note's name, which reads as the wrong note's answers.
    if (activeRef.current !== null && activeRef.current.id !== id) setActive(null);
    const found = sessions.find((s) => s.id === id);
    if (found) {
      pendingOpenRef.current = null;
      open(found);
      return;
    }
    // Shown now, and still pending: the fulfill effect swaps in the list's copy once it lands,
    // and meanwhile the mode's own auto-open can't put the newest chat over it.
    if (known?.id === id) open(known);
    // Not in the loaded list (or the surface was off screen) — fetch so the fulfill
    // effect can open it. Best-effort: a failed fetch just leaves the request pending.
    listSessions()
      .then((all) => {
        setSessions(all);
        setLoaded(true);
      })
      .catch(() => {});
  }

  function openFromHere(id: string, linked: boolean): void {
    const from = activeRef.current?.id;
    if (from !== undefined && from !== id) {
      expectTrailRef.current = id;
      setChatTrail((t) => [...t, { parent: from, child: id, linked }]);
    }
    requestOpen(id);
  }

  function backToParent(): boolean {
    const parent = backChat;
    if (parent === null) return false;
    expectTrailRef.current = parent;
    setChatTrail((t) => t.slice(0, -1));
    requestOpen(parent);
    return true;
  }

  async function rename(id: string, title: string): Promise<void> {
    await renameSession(id, title);
    sessionsAppliedSeq.current = ++sessionsReloadSeq.current;
    setSessions((prev) => prev.map((s) => (s.id === id ? { ...s, title } : s)));
    if (active?.id === id) setActive({ ...active, title });
  }

  async function remove(id: string): Promise<void> {
    await deleteSession(id);
    setSessions((prev) => prev.filter((s) => s.id !== id));
    // Drop the deleted chat's buffer; if it was the open one, clear the active chat too.
    setMessagesBySession((prev) => {
      const { [id]: _gone, ...rest } = prev;
      return rest;
    });
    // A turn still streaming into the deleted chat is ended, not left running into nothing
    // while holding one of the concurrent-turn slots; its finally releases the claim.
    const turn = turnsRef.current.get(id);
    if (turn) {
      if (turn.runId) void cancelChatRun(turn.runId).catch(() => {});
      turn.controller.abort();
    }
    if (active?.id === id) setActive(null);
  }

  async function archive(id: string): Promise<void> {
    await archiveSession(id);
    setSessions((prev) => prev.map((s) => (s.id === id ? { ...s, status: "archived" } : s)));
    // The chat panel's Settings reads the open chat, so it must see its own archive too.
    setActive((cur) => (cur?.id === id ? { ...cur, status: "archived" } : cur));
  }

  async function unarchive(id: string): Promise<void> {
    await unarchiveSession(id);
    setSessions((prev) => prev.map((s) => (s.id === id ? { ...s, status: "active" } : s)));
    setActive((cur) => (cur?.id === id ? { ...cur, status: "active" } : cur));
  }

  async function rescope(id: string, domainScopes: string[]): Promise<void> {
    await rescopeSession(id, domainScopes);
    setSessions((prev) =>
      prev.map((s) => (s.id === id ? { ...s, domain_scopes: domainScopes } : s)),
    );
    if (active?.id === id) setActive({ ...active, domain_scopes: domainScopes });
    // Whether later chats may search it can change with the scope.
    reloadSessions();
  }

  // Shown at once and put back if the server refuses, so a switch never reads what isn't stored.
  async function setSearchable(id: string, searchable: boolean): Promise<void> {
    if (!setSessionSearchable) return;
    const apply = (on: boolean) => {
      const set = (s: AgentSession) => (s.id === id ? { ...s, searchable: on } : s);
      setSessions((prev) => prev.map(set));
      setActive((cur) => (cur ? set(cur) : cur));
    };
    apply(searchable);
    try {
      await setSessionSearchable(id, searchable);
      // A list asked for before this and still on its way would put the old value back.
      reloadSessions();
    } catch {
      apply(!searchable);
    }
  }

  // As the switch: shown at once, put back if the server refuses. A Never also ends any
  // Allow for the rest of the chat, as the server does in the same write.
  async function setPolicy(id: string, policy: SessionPolicy): Promise<void> {
    if (!setSessionPolicy) return;
    const before =
      sessionsRef.current.find((s) => s.id === id) ?? (active?.id === id ? active : null);
    const apply = (s: AgentSession): AgentSession => {
      if (s.id !== id) return s;
      const next = { ...s, ...policy };
      if ("retention_days" in policy || "retention_action" in policy) {
        // Any change restarts the clock, and Forever forgets a Delete, as the server does.
        const days =
          "retention_days" in policy ? (policy.retention_days ?? null) : (s.retention_days ?? null);
        next.retention_due_at = days
          ? new Date(Date.now() + days * 86_400_000).toISOString()
          : null;
        if (days === null && !policy.retention_action) next.retention_action = "archive";
      }
      if (policy.past_chats_never === true) {
        next.can_search_chats = false;
        next.past_chats_allowed = false;
      } else if (policy.past_chats_never === false) {
        next.can_search_chats = s.could_search_chats ?? false;
      }
      return next;
    };
    setSessions((prev) => prev.map(apply));
    setActive((cur) => (cur ? apply(cur) : cur));
    try {
      await setSessionPolicy(id, policy);
    } catch {
      // Put back only what this tap changed, so an overlapping tap's change stands.
      if (before) {
        const keys = [
          ...Object.keys(policy),
          "retention_action",
          "retention_due_at",
          "can_search_chats",
          "past_chats_allowed",
        ] as (keyof AgentSession)[];
        const back = (s: AgentSession): AgentSession => {
          if (s.id !== id) return s;
          const next: Record<string, unknown> = { ...s };
          for (const k of keys) next[k] = before[k];
          return next as unknown as AgentSession;
        };
        setSessions((prev) => prev.map(back));
        setActive((cur) => (cur ? back(cur) : cur));
      }
    }
    reloadSessions();
  }

  // The meter's source, in priority order:
  //   1. a live turn's usage (the freshest truth);
  //   2. an EMPTY chat → a near-empty bar from the known window, so the composer shows
  //      the context capacity from the start;
  //   3. a reopened chat WITH history → its last turn's persisted fill (context_tokens
  //      over context_window), so the meter restores immediately instead of waiting for
  //      the next turn. The transcript doesn't carry token counts, so this stored pair
  //      is the only way to know a past chat's fill; absent it (a pre-feature chat), the
  //      meter stays hidden rather than show a wrong figure.
  const restored: ContextUsage | null =
    active?.context_tokens != null && active?.context_window != null
      ? { used: active.context_tokens, base: active.context_tokens, window: active.context_window }
      : null;
  // Shown for an empty chat AND while a turn is in flight (`busy`) — once you hit send,
  // the optimistic bubbles make `messages` non-empty, but the first usage event hasn't
  // landed yet, so without the `busy` arm the bar would blink out from send until the
  // agent's first reply. The seed holds the capacity bar steady across that gap; the
  // real fill takes over the moment usage arrives.
  const freshSeed: ContextUsage | null =
    windowHint !== null && (messages.length === 0 || busy)
      ? { used: 0, base: 0, window: windowHint }
      : null;
  // `restored` (a populated chat's persisted fill) is preferred over the empty seed so
  // it doesn't depend on the transcript finishing its async load; only a session with
  // no stored fill falls through to the near-empty fresh-chat bar.
  const slots: Record<string, SlotFill> = {
    ...(active?.context_slots ?? {}),
    ...(activeId !== null ? liveSlotsBySession[activeId] : undefined),
  };
  const grown =
    activeId !== null
      ? stepGrowth(stepGrowthBySession[activeId], active?.context_slots?.interactive?.used)
      : 0;
  const headline = chatHeadline(usage, slots.interactive, restored, grown) ?? freshSeed;
  const displayUsage: ContextUsage | null = headline ? { ...headline, slots } : null;

  const chatTab = chatTabOf.id === activeId ? chatTabOf.tab : "artifacts";
  const setChatTab = useCallback((tab: ChatPanelTab) => {
    setChatTabOf({ id: activeRef.current?.id ?? null, tab });
  }, []);
  const openChatTab = useCallback(
    (tab: ChatPanelTab) => {
      setChatTab(tab);
      setPanel("artifacts");
    },
    [setChatTab],
  );
  const openChatSettings = useCallback(() => openChatTab("settings"), [openChatTab]);
  const openChatTasks = useCallback(() => openChatTab("tasks"), [openChatTab]);

  // The active chat's model pick (or null for the default route); scoped to the open
  // session so switching chats shows each one's own pick.
  const modelOverride = activeId !== null ? (modelOverrides[activeId] ?? null) : null;
  const setModelOverride = useCallback((pick: ModelPick | null) => {
    const id = activeRef.current?.id;
    if (!id) return; // no open chat to scope the pick to
    setModelOverrides((prev) => {
      if (pick === null) {
        if (!(id in prev)) return prev;
        const { [id]: _cleared, ...rest } = prev;
        return rest;
      }
      return { ...prev, [id]: pick };
    });
  }, []);

  // The active chat's reasoning-effort pick (or null for the route's own effort); scoped
  // to the open session like the model pick, and set independently of it.
  const effortOverride = activeId !== null ? (effortOverrides[activeId] ?? null) : null;
  const setEffortOverride = useCallback((effort: ReasoningEffort | null) => {
    const id = activeRef.current?.id;
    if (!id) return; // no open chat to scope the pick to
    setEffortOverrides((prev) => {
      if (effort === null) {
        if (!(id in prev)) return prev;
        const { [id]: _cleared, ...rest } = prev;
        return rest;
      }
      return { ...prev, [id]: effort };
    });
  }, []);

  const compactRequested = activeId !== null && compactRequests[activeId] === true;
  const setCompactRequested = useCallback((on: boolean) => {
    const id = activeRef.current?.id;
    if (!id) return;
    setCompactRequests((prev) => {
      if (on) return { ...prev, [id]: true };
      const { [id]: _cleared, ...rest } = prev;
      return rest;
    });
  }, []);

  // The thread's open question set, derived from the transcript rather than stored: the
  // questions ARE the `ask_owner` step's recorded args, so a reopened thread needs no
  // extra wire and no answer state that lives only in a component (§3b I9).
  const openSet: AskedQuestion[] = openQuestions(messages);
  const answers = activeId !== null ? (answerDrafts[activeId] ?? EMPTY_ANSWERS) : EMPTY_ANSWERS;
  const setAnswer = useCallback((questionId: string, answer: string) => {
    const id = activeRef.current?.id;
    if (!id) return; // no open thread to scope the draft to
    setAnswerDrafts((prev) => ({ ...prev, [id]: { ...(prev[id] ?? {}), [questionId]: answer } }));
  }, []);

  return {
    active,
    sessions: visibleSessions,
    agentOptions,
    reloadSessions,
    panel,
    setPanel,
    chatTab,
    setChatTab,
    openChatTab,
    openChatSettings,
    openChatTasks,
    openProposal,
    setOpenProposal,
    messages,
    busy,
    activeTurns,
    // A helper still working is not a chat to send into: its own loop owns the session.
    canSend: !busy && !helperRunning && active !== null && liveTurnIds.length < MAX_LIVE_TURNS,
    usage: displayUsage,
    stop,
    helperRunning,
    canMessageMidTurn:
      busy &&
      !helperRunning &&
      sendOwnerNote !== undefined &&
      mode !== "coder" &&
      activeId !== null &&
      (turnsRef.current.get(activeId)?.runId ?? null) !== null &&
      turnsRef.current.get(activeId)?.noNotes !== true,
    sendMidTurn,
    composerRefs: activeId !== null ? (refsBySession[activeId] ?? NO_REFS) : NO_REFS,
    addComposerRef: (ref) => {
      if (activeId === null) return;
      const id = activeId;
      setRefsBySession((prev) => ({ ...prev, [id]: addRef(prev[id] ?? [], ref) }));
    },
    dropComposerRef: (index) => {
      if (activeId === null) return;
      const id = activeId;
      setRefsBySession((prev) => ({
        ...prev,
        [id]: (prev[id] ?? []).filter((_, i) => i !== index),
      }));
    },
    editLast,
    correctLast: (oldText, text) =>
      sendMidTurn(text, [], [{ kind: "fix", role: "user", text: oldText }]),
    // A chat never edited keeps the bare position, the key every other reader of it uses.
    turnKey: (index) => {
      const epoch = activeId !== null ? (editEpochs[activeId] ?? 0) : 0;
      return epoch === 0 ? String(index) : `${epoch}:${index}`;
    },
    fillComposer: (text) => {
      if (activeId !== null) handBackText(activeId, text);
    },
    supportsVision,
    canAnalyzeImages,
    // Resolves true once the turn is under way (files uploaded, stream started),
    // false when an upload aborted the send — so the composer keeps its staged
    // files for a retry instead of clearing them.
    send: (text, opts) =>
      send(text, opts).then(
        (started) => started, // whether the turn actually started (false = dropped)
        (err) => {
          if (err instanceof AttachmentUploadError) return false;
          return true; // the stream runs in the background now; any failure settles there
        },
      ),
    openQuestions: openSet,
    answers,
    setAnswer,
    restoredText: handedBack !== null && handedBack.session === activeId ? handedBack.text : "",
    restoredFiles:
      handedBack !== null && handedBack.session === activeId ? handedBack.files : NO_FILES,
    refusal: refused !== null && refused.session === activeId ? refused.text : null,
    consumeRestoredText,
    modelOverride,
    setModelOverride,
    effortOverride,
    setEffortOverride,
    compactRequested,
    setCompactRequested,
    create,
    startFresh,
    open,
    requestOpen,
    openChild: (id) => openFromHere(id, false),
    openLinked: (id) => openFromHere(id, true),
    parentChat,
    backChat,
    backToParent,
    reloadTranscript,
    close,
    rename: (id, title) => void rename(id, title).catch(() => {}),
    remove: (id) => void remove(id).catch(() => {}),
    archive: (id) => void archive(id).catch(() => {}),
    unarchive: (id) => void unarchive(id).catch(() => {}),
    rescope: (id, scopes) => void rescope(id, scopes).catch(() => {}),
    setSearchable: (id, on) => void setSearchable(id, on),
    setPolicy: setSessionPolicy ? (id, policy) => void setPolicy(id, policy) : null,
  };
}
