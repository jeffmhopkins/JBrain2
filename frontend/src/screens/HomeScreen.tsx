import { useCallback, useEffect, useRef, useState } from "react";
import { FullBrainSurface, latestPlanWrite } from "../agent/FullBrainSurface";
import { HealthStatsContext, useHealthStats } from "../agent/HealthStats";
import { LocationAccessContext, useLocationAccess } from "../agent/LocationAccess";
import { NoteConversation } from "../agent/NoteConversation";
import { PastChatsContext, usePastChats } from "../agent/PastChats";
import { PlanSheet } from "../agent/PlanSheet";
import { answeredCount } from "../agent/asked";
import { useReadUntilWritten } from "../agent/liveRead";
import { shelveFiles } from "../agent/shelf";
import { loadForChat } from "../agent/status";
import type { AgentSession, AppointmentRef } from "../agent/types";
import {
  type ChatPanelTab,
  type ConvMode,
  type FullBrainDeps,
  MAX_LIVE_TURNS,
  modeForAgent,
  useFullBrain,
} from "../agent/useFullBrain";
import { useNoteSession } from "../agent/useNoteSession";
import { sealedLength, useReadAloud } from "../agent/useReadAloud";
import { usePlanState } from "../agent/views/registry";
import type { NoteThreadOut } from "../api/client";
import { useChatBackdrop } from "../chatBackdrop";
import { ChatBackdropLayer, useBackgroundLongPress } from "../components/ChatBackdropLayer";
import { Omnibox } from "../components/Omnibox";
import { SdrRadiosSheet } from "../components/SdrRadiosSheet";
import { Stream } from "../components/Stream";
import { TopBar } from "../components/TopBar";
import { useRegisterHomeBack } from "../homeBack";
import { useModelLoad } from "../hostVitals";
import { useNativeViewing } from "../nativeOpen";
import type { Mode, SegState } from "../notes/modes";
import type { NoteActions } from "../notes/useNoteActions";
import { useNoteThreads } from "../notes/useNoteThreads";
import type { NotesController, StreamItem } from "../notes/useNotes";
import { anyHeld, useSdrSession } from "../sdrSession";

const TOAST_MS = 4000;
// The notes list's picture is kept like a chat's, under a key no chat id can take (they are
// UUIDs), so it holds still between visits and on every phone.
const NOTES_BACKDROP = "notes-list";
// Which page of the chat's panel a long press on each main-row tab opens.
const LONG_PRESS_TAB: Partial<Record<Mode, ChatPanelTab>> = {
  entry: "artifacts",
  research: "settings",
  fullbrain: "subagents",
};

/** A handoff into a conversation surface: the prose that seeds the composer, the
 * appointment it's about (the calendar path; the agent resolves the id, the owner sees
 * the pill), and which surface to land on — Full Brain/Curator (the calendar default) or
 * Research/jerv (the Research Library's "Open in jerv conversation"). */
/** A chat to open, by id and persona; `session` is that chat as already read, when it was
 * (a notification's tap), so it shows without waiting on the whole list. */
export interface OpenSessionAsk {
  id: string;
  agent: string;
  session?: AgentSession | null;
}

export interface ComposeHandoff {
  text: string;
  appt?: AppointmentRef;
  /** The conversation tab to open into; defaults to Full Brain (the calendar handoff). */
  mode?: "research" | "fullbrain";
}

interface HomeScreenProps {
  /** Home is the screen showing, not hidden under a sub-screen or the launcher. */
  onScreen?: boolean;
  notes: NotesController;
  actions: NoteActions;
  /** Open a note's own SCREEN (body, files, and what the graph holds from it). The stream
   * row no longer uses it — a tap there loads the note's conversation into this view — so
   * it is left for the one row that has no conversation to load: an outbox note that has
   * not synced and so has no server id yet. */
  onOpenNote: (item: StreamItem) => void;
  /** Open a Full Brain source note by id (from a Worked-block card). */
  onOpenNoteById?: (noteId: string) => void;
  /** Open an entity page by id (from a Full Brain response chip). */
  onOpenEntity?: (entityId: string) => void;
  onOpenSearch: () => void;
  onOpenLauncher: () => void;
  /** Leave for the Radio screen (it opens on the APRS log) — the radio sheet's way
   *  out to the log, which lives on the screen that polls it. */
  onOpenRadio: () => void;
  /** Opens the box-vitals detail surface from the top bar's chart. */
  onOpenVitals: () => void;
  /** A handoff (e.g. the calendar's reschedule) that flips to Full Brain and
   * seeds the composer, attaching the appointment pill; cleared via
   * onComposeConsumed. */
  compose?: ComposeHandoff | null;
  onComposeConsumed?: () => void;
  /** A Tasks run → open its session: flips to the matching conversation tab
   * (Research for jerv/teacher/archivist, Full Brain for curator) and opens it.
   * Cleared via onOpenSessionConsumed. */
  openSession?: OpenSessionAsk | null;
  onOpenSessionConsumed?: () => void;
  /** Open a note's CONVERSATION on the Entry surface (the review inbox's notes row, and
   * the note screen's own door back into its thread). Cleared via onOpenNoteThreadConsumed.
   */
  openNoteThread?: string | null;
  onOpenNoteThreadConsumed?: () => void;
  /** Injected in tests; defaults to the live API client. */
  fbDeps?: FullBrainDeps;
  /** Injected in tests; defaults to `GET /notes/{id}/thread` — the one hop from the note
   * the owner tapped to the conversation it opens. */
  lookupThread?: ((noteId: string) => Promise<NoteThreadOut | null>) | undefined;
}

interface Toast {
  message: string;
  /** Single action max (docs/reference/DESIGN.md "Toasts"); here it's the hide undo. */
  action?: { label: string; run: () => void };
}

// The plan drafts whose pop-up already opened on its own, newest last, so a reload or a
// return to the chat never pops the same draft again.
const SEEN_DRAFTS_KEY = "jbrain.planDraftsSeen";
const SEEN_DRAFTS_MAX = 50;

function seenDrafts(): string[] {
  try {
    const raw = JSON.parse(localStorage.getItem(SEEN_DRAFTS_KEY) ?? "[]");
    return Array.isArray(raw) ? raw.filter((k): k is string => typeof k === "string") : [];
  } catch {
    return [];
  }
}

function seenDraft(key: string): boolean {
  return seenDrafts().includes(key);
}

function markDraftSeen(key: string): void {
  try {
    const next = [...seenDrafts().filter((k) => k !== key), key].slice(-SEEN_DRAFTS_MAX);
    localStorage.setItem(SEEN_DRAFTS_KEY, JSON.stringify(next));
  } catch {
    // Storage full or blocked: the pop-up may open again on a reload, nothing worse.
  }
}

/** Whether the open chat offers play: its own switch, a helper's parent's, a note's always. */
export function chatReadsAloud(
  noteOpen: boolean,
  active: AgentSession | null,
  sessions: readonly AgentSession[],
): boolean {
  if (noteOpen || active === null) return true;
  const own = active.parent_session_id
    ? sessions.find((s) => s.id === active.parent_session_id)
    : active;
  return own?.read_aloud !== false;
}

export function HomeScreen({
  onScreen = true,
  notes,
  actions,
  onOpenNote,
  onOpenSearch,
  onOpenLauncher,
  onOpenRadio,
  onOpenVitals,
  onOpenNoteById,
  onOpenEntity,
  compose,
  onComposeConsumed,
  openSession,
  onOpenSessionConsumed,
  openNoteThread,
  onOpenNoteThreadConsumed,
  fbDeps,
  lookupThread,
}: HomeScreenProps) {
  // The app lands on the Research (jerv) conversation surface, not note entry — the
  // omnibox opens ready to ask, and Entry is one tap left. autoStart (below) opens the
  // owner's latest jerv chat or spins up a fresh one.
  const [seg, setSeg] = useState<SegState>({ row: "main", mode: "research" });
  const [pendingDraft, setPendingDraft] = useState("");
  // The appointment a calendar handoff is about — shown as a composer pill and
  // sent with the next turn so the agent resolves it (not by title).
  const [pendingAppt, setPendingAppt] = useState<AppointmentRef | null>(null);
  const [toast, setToast] = useState<Toast | null>(null);
  const toastTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  // The plan popover (omnibox plan-pill tap): the in-work plan's live status, kept out of
  // the chat transcript so it doesn't crowd other tool views.
  const [planSheet, setPlanSheet] = useState(false);

  // A compose handoff (the calendar's reschedule/cancel/ask) flips to Full Brain
  // and hands the prompt to the omnibox; the owner reviews and sends it. The
  // surface auto-opens (or starts) a Curator chat to send into.
  useEffect(() => {
    if (compose) {
      // Land on the requested surface — Research (jerv) opens the owner's current jerv
      // chat, Full Brain (the default) opens the Curator — and seed its composer.
      setSeg({ row: "main", mode: compose.mode ?? "fullbrain" });
      setPendingDraft(compose.text);
      setPendingAppt(compose.appt ?? null);
      onComposeConsumed?.();
    }
  }, [compose, onComposeConsumed]);
  const clearAppt = useCallback(() => setPendingAppt(null), []);
  // ENTRY'S OPEN NOTE CONVERSATION. The notes list is Entry's session picker — the
  // structural twin of Full Brain's Sessions panel — and tapping a row loads that note's
  // conversation into this view, exactly as picking a chat out of that panel does (the
  // owner, 2026-09-14: *"the default view of entry would be notes. And when you select a
  // note, it basically loads a conversation the same as if I had swiped left inside of
  // jerv and picked a different conversation."*). Two ways in, one state: the note the
  // owner tapped (whose session is one lookup away) or a session handed straight in.
  const [entryNote, setEntryNote] = useState<string | null>(null);
  const [entrySession, setEntrySession] = useState<string | null>(null);
  const entryOpen = entryNote !== null || entrySession !== null;
  const thread = useNoteSession(entryNote, lookupThread);
  const entrySessionId = entrySession ?? thread.sessionId;

  // Research, Full Brain and — once a note is open — Entry are conversation surfaces,
  // integral to the home page: the transcript renders in the body while the omnibox below
  // acts as the composer. The controller only works while a conversation is on screen.
  // Research and Full Brain auto-open that tab's last chat (or start a fresh one); Entry
  // NEVER does — it opens the one conversation the tapped note has, or none.
  const convMode: ConvMode | null =
    seg.mode === "research" || seg.mode === "fullbrain" ? seg.mode : entryOpen ? "entry" : null;
  const noteOpen = convMode === "entry";
  // The lookup has answered, and this note has no conversation at all: nothing to reply
  // into, so the surface says so and offers the note instead.
  const noThread = entryNote !== null && thread.looked && thread.sessionId === null;
  const fb = useFullBrain(convMode, fbDeps, !noteOpen);

  // Hand the resolved session to the controller — the same targeted open the Tasks
  // handoff uses. The id is the trigger and the ONLY dependency: `requestOpen` is
  // recreated every render, so keying on it would re-fire (and re-list) each one.
  // biome-ignore lint/correctness/useExhaustiveDependencies: the id is the trigger, not a read.
  useEffect(() => {
    if (entrySessionId !== null) fb.requestOpen(entrySessionId);
  }, [entrySessionId]);

  // A pass that landed while he was WATCHING. The unattended read runs in the worker; its
  // words stream into the open conversation as it writes them (the turn is mirrored and
  // announced, so the controller attaches), and its transcript is written once at the end,
  // so the controller's own reload, which fires on open and on switch, would never show it:
  // he reported *"after the GPU calmed nothing happened, until I backed out of the
  // conversation and went into it"*.
  //
  // `thread.movedAt` is the signal, not `thread.state`: a re-reading moves the thread
  // settled → running → settled, so a read that lands either side of it reads `settled`
  // both times and a state-keyed reload would sleep through the very turn it is for.
  // Only a state change bumps `updated_at`, which is exactly the set of moments this
  // thread gains turns.
  // biome-ignore lint/correctness/useExhaustiveDependencies: the stamp is the trigger, not a read.
  useEffect(() => {
    if (!noteOpen || thread.sessionId === null) return;
    fb.reloadTranscript();
  }, [noteOpen, thread.sessionId, thread.movedAt]);

  // Open a note's conversation in Entry. `fb.close()` first: until the lookup answers
  // there is no session to ask for, and leaving the last one open would show the PREVIOUS
  // note's thread under this note's name for a whole round trip.
  const openNoteConversation = useCallback(
    (noteId: string) => {
      fb.close();
      setEntrySession(null);
      setEntryNote(noteId);
      // The ROW is preserved. Entry exists on both rows, so hardcoding `main` here
      // silently swapped the owner's other two tabs (Medical / Financial -> Research /
      // Brain) as a side effect of opening a note — and the back chevron never swapped
      // them back. DESIGN.md sanctions the morph, but only as something HE does by
      // tapping Entry again; a navigation action has no business spending it.
      setSeg((prev) => ({ row: prev.row, mode: "entry" }));
    },
    [fb.close],
  );
  // Back to the notes list — Entry's one way out of a conversation, from the top-left
  // arrow and from the platform back gesture alike. A NO-OP when no note is open, because
  // `fb.close()` would otherwise blank whatever chat the other two tabs have on screen:
  // the mode row calls this on every tap, and a Research re-click that REUSED its open
  // empty chat (`startFresh`) would come back to an emptied surface with nothing left to
  // re-open it.
  const closeNoteConversation = useCallback(() => {
    if (entryNote === null && entrySession === null) return;
    fb.close();
    setEntryNote(null);
    setEntrySession(null);
  }, [fb.close, entryNote, entrySession]);

  // The review inbox's notes row (and the note screen's own door back into its thread)
  // hands a note id in from outside.
  // biome-ignore lint/correctness/useExhaustiveDependencies: the id is the trigger, not a read.
  useEffect(() => {
    if (!openNoteThread) return;
    openNoteConversation(openNoteThread);
    onOpenNoteThreadConsumed?.();
  }, [openNoteThread, onOpenNoteThreadConsumed]);
  // The composer seam has two writers — a calendar handoff, and the typed half of a
  // note-thread send that reached the server not at all — and one consume. Stable, because
  // the omnibox seeds off this identity and would re-seed on every render otherwise.
  const consumeRestored = fb.consumeRestoredText;
  const consumeDraft = useCallback(() => {
    setPendingDraft("");
    consumeRestored();
  }, [consumeRestored]);

  // Let the app-level back gesture climb the conversation surface's own layers before it
  // reaches the bare chat: an open Proposal (the sheet its chip opens) sits atop any
  // panel, which sits atop the chat — so back closes the proposal, then the panel, then stops.
  const proposalOpen = fb.openProposal !== null;
  const panelOpen = fb.panel !== "none";
  // A helper's chat opened from its lane sits above the chat it came from, so back climbs
  // to that parent before anything beneath (owner 2026-12-19).
  // A chat opened from a link in another does the same (owner 2026-12-22).
  // Only while a conversation tab shows that chat itself (fb.backChat is set only
  // then): a capture or note screen keeps the chat state, so back must not switch it unseen.
  const childOpen = convMode !== null && fb.parentChat !== null;
  const canGoBack = convMode !== null && fb.backChat !== null;
  const homeDepth =
    (panelOpen ? 1 : 0) + (proposalOpen ? 1 : 0) + (canGoBack ? 1 : 0) + (entryOpen ? 1 : 0);
  useRegisterHomeBack(homeDepth, () => {
    if (proposalOpen) {
      fb.setOpenProposal(null);
      return true;
    }
    if (panelOpen) {
      fb.setPanel("none");
      return true;
    }
    if (canGoBack) return fb.backToParent();
    // Deepest of the home surface's own layers: an open note conversation climbs back
    // to the notes list, the same thing the top-left arrow does.
    if (entryOpen) {
      closeNoteConversation();
      return true;
    }
    return false;
  });

  // Local read-aloud: when the open chat's Read answers aloud is on (its Settings tab), each
  // settled answer in the transcript gets a three-state play control (beside its copy button)
  // that speaks that turn. A helper reads by the chat it works for; a note's conversation has
  // no Settings tab, so it always offers play. Flipping away from a conversation tab stops it.
  const readAloud = useReadAloud(chatReadsAloud(noteOpen, fb.active, fb.sessions));
  useEffect(() => {
    if (convMode === null) readAloud.stop();
  }, [convMode, readAloud.stop]);
  // Turn keys are positions within a chat, so speech started in one chat must not carry on
  // into another: the next chat's last turn can share the key and would be fed its text. A new
  // chat getting its id on the first send (null → id) is the same conversation, so it keeps on.
  const activeId = fb.active?.id ?? null;
  const spokenChat = useRef(activeId);
  useEffect(() => {
    const prev = spokenChat.current;
    spokenChat.current = activeId;
    if (prev !== null && prev !== activeId) readAloud.stop();
  }, [activeId, readAloud.stop]);

  // Auto-play: while armed, feed the newest assistant turn to the engine as it streams
  // so it starts speaking sentence-by-sentence without waiting for the whole answer,
  // then flushes on settle. `feed` ignores already-settled turns, so opening an old
  // chat (or arming auto-play after a turn finished) never re-speaks it. A turn the owner
  // tapped play on mid-stream is fed the same way while it plays, with auto-play off.
  // biome-ignore lint/correctness/useExhaustiveDependencies: `fb.turnKey` is recreated each render; the messages it keys are the trigger.
  useEffect(() => {
    if (convMode === null || !readAloud.available) return;
    const msgs = fb.messages;
    const last = msgs[msgs.length - 1];
    if (!last || last.role !== "assistant" || !last.text) return;
    const key = fb.turnKey(msgs.length - 1);
    if (!readAloud.autoPlay && readAloud.playing !== key) return;
    readAloud.feed(key, last.text, !last.streaming, sealedLength(last));
  }, [
    fb.messages,
    convMode,
    readAloud.available,
    readAloud.autoPlay,
    readAloud.playing,
    readAloud.feed,
  ]);

  // A Tasks run (or a staged `owner_prefs` approval, which sits in a note conversation
  // about no note) → open its session: flip to the conversation tab that hosts the
  // session's persona, then open it by id (the controller suppresses the tab's
  // auto-open of the latest chat until the requested one loads).
  // biome-ignore lint/correctness/useExhaustiveDependencies: fb methods are recreated each render; keying on them would re-fire the handoff.
  useEffect(() => {
    if (!openSession) return;
    const mode = modeForAgent(openSession.agent);
    // Entry exists on BOTH rows, so a handoff landing on it must keep the row the owner
    // chose — the same rule `openNoteConversation` follows, and the same silent tab swap
    // if it does not. Research and Full Brain live on `main` alone, so those still force
    // it: there is no sub-row seat for them to keep.
    setSeg((prev) => ({ row: mode === "entry" ? prev.row : "main", mode }));
    if (mode === "entry") {
      // Entry's controller is OFF until a note conversation is open, so `requestOpen`
      // alone would reach a disabled hook and the surface would stay on the notes list.
      // The session is the state here — this handoff carries no note id.
      setEntryNote(null);
      setEntrySession(openSession.id);
    } else {
      fb.requestOpen(openSession.id, openSession.session);
    }
    fb.setPanel("none");
    onOpenSessionConsumed?.();
  }, [openSession, onOpenSessionConsumed]);

  // Re-clicking the conversation tab you're already on starts a fresh chat (a new
  // Jerv in Research, a full-domain Curator in Full Brain); reuse handles empties.
  // Kept in a ref so the segment handler stays stable without going stale.
  const segRef = useRef(seg);
  segRef.current = seg;
  // The appointment pill belongs to a Full Brain turn; drop it if the owner
  // navigates to another mode so it can't leak into an unrelated send. (A mode
  // switch the handoff itself drives uses setSeg directly, keeping the pill.)
  const changeSeg = useCallback(
    (next: SegState) => {
      if (next.mode !== "fullbrain") setPendingAppt(null);
      const reclick =
        (next.mode === "research" || next.mode === "fullbrain") &&
        next.mode === segRef.current.mode;
      if (reclick) fb.startFresh();
      // The mode row is the app's primary navigation, and Entry's DEFAULT view is the
      // notes list — so any tap on it lands there rather than on whichever note was last
      // read. (Entry's own tap still morphs the sub-row; it just drops the note first.)
      closeNoteConversation();
      setSeg(next);
    },
    [fb.startFresh, closeNoteConversation],
  );

  function showToast(message: string, action?: Toast["action"]) {
    if (toastTimer.current) clearTimeout(toastTimer.current);
    setToast(action ? { message, action } : { message });
    toastTimer.current = setTimeout(() => setToast(null), TOAST_MS);
  }

  function dismissToast() {
    if (toastTimer.current) clearTimeout(toastTimer.current);
    setToast(null);
  }

  useEffect(
    () => () => {
      if (toastTimer.current) clearTimeout(toastTimer.current);
    },
    [],
  );

  // A conversation is on screen — Research, Full Brain, or Entry with a note open;
  // everything else is capture.
  const conversational = convMode !== null;
  // The chat counts as on screen only with nothing over its transcript (Sessions, a proposal).
  const chatShows = onScreen && conversational && fb.panel === "none" && fb.openProposal === null;
  useNativeViewing(chatShows ? (fb.active?.id ?? null) : null);
  // Which stream rows have a thread waiting on an answer. Only polled while the stream is
  // actually on screen — a conversation tab has no rows to chip.
  const threads = useNoteThreads(!conversational);
  // The box's in-flight model load, off the same 1 Hz stream the top bar's trace already
  // rides — no second poll, and no way for the chat line and the vitals surface to report
  // different models. Read here rather than in the surface so the conversation surface
  // keeps taking all its live state from this screen.
  const modelLoad = useModelLoad();
  // The chat's own prompt read for the meter, closed as soon as its turn writes.
  const ownRead = useReadUntilWritten(loadForChat(modelLoad, fb.active?.id), fb.messages);
  // The radio, if one is held. `listening` non-null is exactly the icon's condition,
  // so the composer and the tuner sheet read one fact rather than two.
  const sdr = useSdrSession();
  const [sdrSheet, setSdrSheet] = useState(false);

  // One live plan-state instance for the active conversation, driving BOTH the composer-foot
  // pill and its popover. Seeds from the session-list `plan_status` (so the pill reads right
  // at once) and reconciles the full body/countdown from GET /plans/{id}; it derives the
  // "complete" state (all steps checked) that the stored status can't, so the pill flips to
  // "plan complete" instead of stalling on "working to plan". `""` when there's no plan keeps
  // the hook inert. `reloadSessions` refreshes the out-of-pill session badges after an action.
  // A plan the turn just wrote counts before the session list catches up, and its write
  // stamp re-reads the plan, so the pop-up always shows the latest draft.
  const planWrite = conversational ? latestPlanWrite(fb.messages) : null;
  const planStatusSeed = fb.active?.plan_status || planWrite?.status || "";
  const planSessionId = conversational && fb.active && planStatusSeed ? fb.active.id : "";
  const planSt = usePlanState(
    planSessionId,
    planStatusSeed ? { status: planStatusSeed, stamp: planWrite?.stamp } : undefined,
    fb.reloadSessions,
  );
  // The pill shows the plan's LIVE derived state, a draft awaiting approval included: the
  // plan never shows inline in the chat (owner, 2026-12-15).
  const pillStatus = planSessionId ? planSt.state : null;
  // Close the plan popover when the conversation changes — it belongs to the session it opened on.
  // biome-ignore lint/correctness/useExhaustiveDependencies: reset only on session switch
  useEffect(() => {
    setPlanSheet(false);
  }, [planSessionId]);
  // A draft waiting for approval opens the pop-up by itself, once per write (remembered
  // across reloads): approval is where the work stops, so the owner is shown it rather than
  // left to find the pill. Only once the plan has loaded, so the pop-up never opens empty, and
  // never for a draft whose work is all closed already.
  const draftKey =
    planSessionId &&
    planSt.state === "not_approved" &&
    planSt.plan.updatedAt &&
    planSt.steps.length > 0 &&
    !planSt.allDone
      ? `${planSessionId}:${planSt.plan.updatedAt}`
      : "";
  useEffect(() => {
    if (!draftKey || seenDraft(draftKey)) return;
    markDraftSeen(draftKey);
    setPlanSheet(true);
  }, [draftKey]);
  // Approving the draft closes the pop-up: the owner has signed off, and the work it starts
  // shows in the chat, not in a sheet over it (owner, 2026-12-18). Keyed on the state leaving
  // `not_approved`, so it covers Approve, Approve in background and Save & approve alike.
  const wasDraft = useRef(false);
  useEffect(() => {
    const draft = planSt.state === "not_approved";
    if (wasDraft.current && !draft) setPlanSheet(false);
    wasDraft.current = draft;
  }, [planSt.state]);

  const pastChats = usePastChats(fb, conversational);
  const healthStats = useHealthStats(fb, conversational);
  const locationAccess = useLocationAccess(fb, conversational);
  // The theme's picture behind the open chat, the same one every time this chat opens. The
  // notes list wears one of its own, kept under a fixed key the way a chat's is.
  const backdrop = useChatBackdrop(
    conversational ? (fb.active?.id ?? null) : NOTES_BACKDROP,
    convMode ?? "notes",
  );
  const streamPress = useBackgroundLongPress(backdrop?.shuffle);

  // The Research tab reads "Teacher" while a Teacher chat is open — still the
  // research slot, just renamed; every other tab keeps the mode's own label.
  const segLabels =
    seg.mode === "research" && fb.active?.agent === "teacher" ? { research: "Teacher" } : undefined;

  // A long press on the open chat's name stars it, and another unstars it (owner, 2027-01-02).
  // A helper or a debug chat has no star of its own, and the watch's day chat has no rail star
  // to take one back off, so their names keep only the tap.
  const starChat = fb.active;
  const setPolicy = fb.setPolicy;
  const favoriteToggle =
    starChat &&
    setPolicy &&
    !starChat.parent_session_id &&
    starChat.origin !== "debug" &&
    starChat.agent !== "jerv_light"
      ? () => setPolicy(starChat.id, { favorite: starChat.favorite !== true })
      : undefined;
  // In a conversation tab the open chat's name owns the top bar (a tap reopens the
  // list), so the transcript starts right under it; other modes keep the wordmark.
  // The empty fallback names the tab, and a Teacher chat reads "Teacher".
  const convTitleFallback =
    seg.mode === "research" ? (fb.active?.agent === "teacher" ? "Teacher" : "Research") : "Brain";
  // Entry's open note conversation owns the bar differently from the other two: the title
  // is the note's own chat and the slot carries a BACK ARROW, because the way out of a
  // note is back to the list rather than sideways into a chat picker.
  const fbSession =
    conversational && !noteOpen
      ? {
          title: fb.active ? fb.active.title || convTitleFallback : convTitleFallback,
          onOpen: () => fb.setPanel("sessions"),
          favorite: fb.active?.favorite === true,
          onToggleFavorite: favoriteToggle,
        }
      : undefined;

  return (
    <>
      <TopBar
        floating
        syncStatus={notes.syncStatus}
        session={fbSession}
        {...(noteOpen
          ? {
              title: fb.active?.title || "Note",
              onBack: closeNoteConversation,
              // The note itself — its body, its files, and what the graph holds from it —
              // one tap from the conversation about it. The conversation is a record of
              // DECISIONS; that screen is the current head, and it carries the only
              // no-terminal re-run controls the box has (CLAUDE.md #10).
              ...(entryNote !== null && onOpenNoteById
                ? { note: { onOpen: () => onOpenNoteById(entryNote) } }
                : {}),
            }
          : {})}
        onOpenVitals={onOpenVitals}
        radio={anyHeld(sdr) ? { onOpen: () => setSdrSheet(true) } : undefined}
      />
      {noteOpen ? (
        // Entry, with a note selected: that note's conversation in the main view. The
        // SHIPPED transcript (`AgentTranscript`, one definition, three hosts) with the
        // proposal sheet behind its chip — and no Sessions panel, because the notes list
        // this opened from is Entry's picker.
        <NoteConversation
          fb={fb}
          noThread={noThread}
          analysing={thread.analysing}
          onOpenNote={onOpenNoteById}
          onOpenEntity={onOpenEntity}
          onProposalEnacted={() => void notes.refresh()}
          onOpenThisNote={
            entryNote !== null && onOpenNoteById ? () => onOpenNoteById(entryNote) : undefined
          }
          readAloud={
            readAloud.available
              ? {
                  playing: readAloud.playing,
                  autoPlay: readAloud.autoPlay,
                  onToggle: readAloud.toggle,
                  onToggleAuto: readAloud.toggleAutoPlay,
                  playSections: readAloud.playSections,
                  progress: readAloud.progress,
                }
              : undefined
          }
          modelLoad={modelLoad}
          // A note whose thread hasn't opened shows the set's next; a shuffle there would move
          // the next new chat's picture, not the note's, so it waits for the thread.
          backdrop={fb.active || !backdrop ? backdrop : { url: backdrop.url, dim: backdrop.dim }}
        />
      ) : conversational ? (
        // The open chat's past-chat search: its approval card sits in the transcript where jerv
        // asked, and the Settings tab holds its grant.
        <PastChatsContext.Provider value={pastChats.shown ? pastChats : null}>
          <HealthStatsContext.Provider value={healthStats}>
            <LocationAccessContext.Provider value={locationAccess}>
              <FullBrainSurface
                fb={fb}
                backdrop={backdrop}
                onAskChat={setPendingDraft}
                onOpenNote={onOpenNoteById}
                onOpenEntity={onOpenEntity}
                // Enacting a correction creates a note out of band; refresh the stream
                // now so it's already there when the owner flips back to entry mode.
                onProposalEnacted={() => void notes.refresh()}
                // Long-press a message for Copy, Quote, Edit and Read aloud. An edit answers again
                // only in a chat of the owner's own: a note's thread files his words to the note, and
                // a helper's chat belongs to its parent, so there an edit is a correction instead.
                messageMenu={{ rerun: !noteOpen && !childOpen }}
                // Read-aloud on: each settled answer gets a three-state play control by its
                // copy button (play / pause / auto-play) that speaks that turn locally.
                // Off/unavailable = no control.
                readAloud={
                  readAloud.available
                    ? {
                        playing: readAloud.playing,
                        autoPlay: readAloud.autoPlay,
                        onToggle: readAloud.toggle,
                        onToggleAuto: readAloud.toggleAutoPlay,
                        playSections: readAloud.playSections,
                        progress: readAloud.progress,
                      }
                    : undefined
                }
                // The between-steps countdown for the status line above the composer: shown only
                // while a continuation is actually armed (in_work + a due window), and Stop holds it.
                planWaiting={
                  planSt.countdownVisible
                    ? {
                        countdown: planSt.countdown,
                        onStop: planSt.stop,
                        onContinue: planSt.continueNow,
                      }
                    : undefined
                }
                // "Loading gpt-oss-120b… 43%" on the line above the composer while the weights
                // come in. Without it that minute reads as "Thinking it through", which is the
                // agent looking hung during the heaviest work the box does.
                modelLoad={modelLoad}
              />
            </LocationAccessContext.Provider>
          </HealthStatsContext.Provider>
        </PastChatsContext.Provider>
      ) : (
        <div className={`bg-shell${backdrop ? " has-bg" : ""}`} {...streamPress}>
          {backdrop && <ChatBackdropLayer backdrop={backdrop} />}
          <Stream
            items={notes.items}
            onOpenSearch={onOpenSearch}
            onOpenNote={(item) =>
              // The row and its ask chip both LOAD THAT NOTE'S CONVERSATION here, in the
              // main view — the list is the picker (the owner's ruling, 2026-09-14). An
              // outbox row that has not synced has no server id and so no conversation to
              // load; it opens its own screen, which is all there is of it yet.
              item.id === null ? onOpenNote(item) : openNoteConversation(item.id)
            }
            threads={threads}
            onEdit={(item) => {
              if (item.id !== null)
                actions.startEdit({
                  id: item.id,
                  body: item.body,
                  domain: item.domain,
                  createdAt: item.createdAt,
                  attachments: item.attachments,
                });
            }}
            onDelete={(id) => void actions.remove(id)}
            onHide={(item) => {
              const id = item.id;
              if (id === null) return;
              void notes.setHidden(id, true);
              showToast("note hidden", {
                label: "undo",
                run: () => {
                  dismissToast();
                  void notes.setHidden(id, false);
                },
              });
            }}
          />
        </div>
      )}
      <Omnibox
        floating
        seg={seg}
        onSegChange={changeSeg}
        onSend={(input) => void notes.send(input)}
        // ONE omnibox, in every mode. Entry with a note open sends INTO that note's
        // conversation instead of capturing a new note; the mode row above it is
        // untouched, because it is the app's primary navigation and the only way back to
        // capture.
        conversation={conversational}
        placeholder={
          noteOpen
            ? thread.analysing
              ? "Reading this note…"
              : noThread
                ? "No thread yet — open the note above"
                : "Reply about this note…"
            : undefined
        }
        onConversation={(body, files) => {
          // The omnibox is the conversation surface's composer: a send streams
          // into the transcript above (Research → Jerv/Teacher, Full Brain →
          // Curator, Entry → the open note's thread). The appointment pill only rides a
          // Full Brain handoff; staged files ride as chat attachments. The pill is
          // dropped once a send is under way, but the box keeps the files itself until
          // the send confirms.
          if (!conversational) return Promise.resolve(false);
          // A note the box has not read yet has no conversation to send into. Say so —
          // the words come back to the composer either way, and silence here would read
          // as the box swallowing the reply.
          if (noteOpen && !fb.active) {
            showToast("no conversation yet — the box reads a note once it has indexed it");
            return Promise.resolve(false);
          }
          // Other chats may stream alongside this one, up to the server's cap; past it the
          // send is refused, and a word on why beats the text silently coming back.
          if (!fb.busy && fb.activeTurns.length >= MAX_LIVE_TURNS) {
            showToast(`${MAX_LIVE_TURNS} chats are already answering — wait for one to finish`);
            return Promise.resolve(false);
          }
          const ok = fb.send(body, {
            ...(pendingAppt ? { appointmentId: pendingAppt.id } : {}),
            ...(files.length ? { files } : {}),
          });
          setPendingAppt(null);
          return ok;
        }}
        composerRefs={conversational ? fb.composerRefs : undefined}
        onDropRef={conversational ? fb.dropComposerRef : undefined}
        busy={conversational && fb.busy}
        // Conversation surfaces only: the Stop button aborts the live turn, and the
        // context meter shows how full the model's window is getting.
        onStop={conversational ? fb.stop : undefined}
        // While jerv works, typed words go to the running turn instead of waiting for it.
        onMidTurn={conversational && fb.canMessageMidTurn ? fb.sendMidTurn : undefined}
        // ...and the meter only once there is a window to fill: on Entry a note whose
        // thread has not opened would otherwise read "0/262k · 0%" about nothing.
        contextUsage={conversational && fb.active ? fb.usage : null}
        prefill={conversational && fb.active ? ownRead : null}
        contextSessionId={conversational ? (fb.active?.id ?? null) : null}
        // A file picked for a chat can go on its Artifacts shelf instead of into the turn: never
        // in a note's thread, whose files are the note's, nor in a helper's chat, which takes no
        // owner turn to hand them to.
        onShelve={
          conversational && !noteOpen && !childOpen && fb.active
            ? (
                (id) => (files: File[]) =>
                  shelveFiles(id, files)
              )(fb.active.id)
            : undefined
        }
        // The sheet reads the default route's levels, so a chat on a picked model gets no
        // compaction card: its levels, or the cloud path's own budget, would differ.
        compactRequested={fb.compactRequested}
        onCompactRequest={fb.modelOverride ? undefined : fb.setCompactRequested}
        onOpenLauncher={onOpenLauncher}
        labels={segLabels}
        // A horizontal swipe across the omnibox, in EVERY conversation mode. The two
        // directions mean one thing each, and the same thing everywhere: right reaches
        // the PICKER — which conversation am I in — and left reaches the DETAIL about
        // the one I am in. Nothing swipes an open panel back: it covers the whole screen,
        // this box included, so the back gesture and the panel's own chevron close it
        // (owner, 2026-12-23).
        //
        // ⟲ Entry was excluded, on the reasoning that its picker was "one back-tap away"
        // so the gesture had nothing to shuttle. The owner reversed it on 2026-09-15:
        // *"While in a note conversation, the omnibox top bar swipe right should bring
        // you back to the note list, and a swipe left should pull up the note specifics
        // the same as … the icon up top"*. The mapping he asked for is the one the other
        // modes already have — his picker IS the notes list, and the note's record is
        // what the detail side holds — so this is the gesture becoming consistent rather
        // than Entry growing one of its own.
        //
        // The two Entry targets are NAVIGATION, not panels: there is nothing to slide
        // half-open, so each fires its top-bar twin (the back chevron, the note icon)
        // and the bar stays the discoverable way to do both.
        onLateralSwipe={
          conversational
            ? (dx) => {
                if (noteOpen) {
                  // An open proposal sheet takes the back-swipe first — closing what is
                  // over the conversation before leaving the conversation is the same
                  // precedence the other modes have.
                  if (fb.openProposal !== null) {
                    if (dx > 0) fb.setOpenProposal(null);
                    return;
                  }
                  if (dx > 0) closeNoteConversation();
                  else if (entryNote !== null && onOpenNoteById) onOpenNoteById(entryNote);
                  return;
                }
                if (fb.openProposal !== null) {
                  if (dx > 0) fb.setOpenProposal(null);
                } else if (fb.panel === "none") fb.setPanel(dx > 0 ? "sessions" : "artifacts");
              }
            : undefined
        }
        // The typed half of a send that reached nothing comes back here, beside the
        // calendar handoff — the block takes its own half back at the same moment
        // (`useFullBrain.restoredText`). Both hand the composer words the owner still has
        // to send himself.
        //
        // ⟲ **JOINED, not `||`** (R3f's fifth review, finding 5). With two writers on one
        // seam and one consume, `a || b` masked `b` — and `consumeDraft` then cleared both,
        // so a restore that landed in the same render as a calendar handoff was dropped
        // without ever reaching the box. Restored words first: they are the older ones.
        draft={[conversational ? fb.restoredText : "", pendingDraft]
          .filter((t) => t !== "")
          .join("\n\n")}
        draftFiles={conversational ? fb.restoredFiles : undefined}
        onConsumeDraft={consumeDraft}
        apptRef={pendingAppt}
        onClearApptRef={clearAppt}
        // Capture modes always keep their attach (note attachments). A conversation
        // mode offers it when the agent's model is vision-capable — OR, in jerv's
        // research mode, when analyze_image is wired: jerv can then read an attached
        // image by id even without seeing it (the look is delegated to a vision
        // model). The curator (fullbrain) has no image tools, so there it still needs
        // vision; otherwise the paperclip is simply hidden.
        attachEnabled={
          !conversational || fb.supportsVision || (seg.mode === "research" && fb.canAnalyzeImages)
        }
        // The icon appears while the box holds ANY radio, for any job — it is the
        // lease, not the tuner. Reading `listening` instead hid a radio that was
        // decoding APRS or sweeping, which is exactly what the sheet behind the icon
        // now exists to show and control.
        // Long-press a main-row tab → the chat on screen opens its panel at that tab's page:
        // Entry its Artifacts, Research its Settings (model, reasoning), Brain its Sub agents
        // (owner, 2026-12-28). Whichever tab is lit, it is this chat's panel. Only offered on
        // a conversation surface: the capture screen has no chat to open, and a note's
        // conversation draws no chat panel, so a press there would open one nobody sees.
        onLongPressTab={
          conversational && !noteOpen
            ? (mode: Mode) => {
                const tab = LONG_PRESS_TAB[mode];
                if (tab) fb.openChatTab(tab);
              }
            : undefined
        }
        // The chip names the pick and, when chosen, how hard it thinks — either can
        // stand alone (a reasoning level on the default route shows with no model).
        modelLabel={
          conversational
            ? [fb.modelOverride?.label, fb.effortOverride].filter(Boolean).join(" · ") || null
            : null
        }
        // The plan pill shows the LIVE derived plan state (incl. "complete"); tapping it
        // opens the plan popover. A draft shows inline in the chat, so the pill is null then.
        planStatus={pillStatus}
        onPlanPillTap={pillStatus ? () => setPlanSheet(true) : undefined}
        // A note thread's open question block, counted for the carry strip. The strip is
        // the composer's half of §3b I7: the block fills state, the omnibox send is the
        // one submit, and one send is one turn carrying every answer plus any typed text.
        carry={
          conversational && fb.openQuestions.length > 0
            ? {
                answered: answeredCount(fb.openQuestions, fb.answers),
                total: fb.openQuestions.length,
              }
            : null
        }
      />
      {sdrSheet && (
        // Open on the radio the icon was reflecting; the sheet re-anchors itself if
        // that one is gone by the time it renders.
        <SdrRadiosSheet
          openOn={sdr.listening?.serial ?? null}
          onOpenAprs={() => {
            setSdrSheet(false);
            onOpenRadio();
          }}
          onClose={() => setSdrSheet(false)}
        />
      )}
      {planSheet && pillStatus && <PlanSheet st={planSt} onClose={() => setPlanSheet(false)} />}
      {toast && (
        <output className="toast">
          {toast.message}
          {toast.action && (
            <button type="button" className="toast-action" onClick={toast.action.run}>
              {toast.action.label}
            </button>
          )}
        </output>
      )}
    </>
  );
}
