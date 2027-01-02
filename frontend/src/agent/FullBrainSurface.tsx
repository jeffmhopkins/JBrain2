// The Full Brain surface, rendered inline in the home page body: the streamed
// transcript with the two lateral panels the mock specifies — Sessions slides in
// from the left, Proposals from the right (docs/mocks/assistant-lateral-swipe.html).
// The horizontal swipe that shuttles those panels lives on the omnibox (the
// composer the home screen provides), so a drag across the transcript never
// hijacks reading or text selection; the top-bar buttons open the panels by tap.
// The composer is the omnibox, not here — this surface only reads `fb` and
// renders. An answer that used tools carries an inline "Worked" disclosure (tap
// to expand in place); each step is itself a pulldown showing its arguments,
// result, and raw payload (docs/research/brain-tooluse-ux).

import {
  type CSSProperties,
  Fragment,
  type ReactNode,
  createContext,
  memo,
  useCallback,
  useContext,
  useEffect,
  useInsertionEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { type ModelLoad, api, faviconUrl } from "../api/client";
import type { Backdrop } from "../chatBackdrop";
import { TakeControlButton } from "../coder/JervDesktopSheet";
import { ChatBackdropLayer, useBackgroundLongPress } from "../components/ChatBackdropLayer";
import { FadeIn } from "../components/FadeIn";
import { ClockIcon, WatchIcon } from "../components/icons";
import { OverlayRootContext } from "../components/overlayRoot";
import {
  FootFollower,
  type Growth,
  LiveRunway,
  ShrinkCushion,
  shiftBySubpixel,
  useFootFollow,
  useStickToFoot,
} from "../footFollow";
import { useStreamFrameMeter } from "../frameMeter";
import { growthEasing, stepGrowth, useHeightGlide } from "../heightGlide";
import { DOMAIN_COLOR } from "../notes/modes";
import { safeHref } from "../safeHref";
import { TOOL_FADE_MS, useStreamFade } from "../streamFade";
import { AttachmentChip } from "./AttachmentChip";
import { EditBubble, QuestionBubble, RelayBubble, ReplyBubble } from "./ChatMessage";
import { ChatPanel } from "./ChatPanel";
import { CoderAskContext, type CoderAskState } from "./CoderAskCard";
import { CoderPlanCard } from "./CoderPlanCard";
import { ComputationPopover } from "./ComputationPopover";
import { DeepResearchProgress, DeepestRunCard } from "./DeepResearchProgress";
import { EntityWrites } from "./EntityWrites";
import {
  HelperLanes,
  HelperStartMarker,
  type LiveCrew,
  PinnedHelperMarkers,
  isCrewFan,
  lanesAnchor,
} from "./HelperLanes";
import { INLINE_KINDS, InlineProposal } from "./InlineProposal";
import {
  Backlinks,
  InlineEdit,
  type MenuOpen,
  MessageMenu,
  RefHooks,
  startSelecting,
  useMessageLongPress,
} from "./MessageMenu";
import { LateNoteLine, MidTurnNotes } from "./MidTurnNotes";
import { MUSIC_TOOL_NAMES, MusicComposeStatus } from "./MusicComposeStatus";
import { dropUnshownChats, useOpenChat } from "./PastChats";
import { ProposalTree } from "./ProposalTree";
import { QuestionBlock } from "./QuestionBlock";
import { ReminderStrip, clock, remindersSet } from "./ReminderStrip";
import type { ReportReadAloud } from "./ReportPlayer";
import { SessionsPanel } from "./SessionsPanel";
import { SubagentFan } from "./SubagentFan";
import { type WidgetAsk, WidgetAskContext, type WidgetFix, WidgetFixContext } from "./WidgetCard";
import { type Anchored, type AnswerRun, answerRuns } from "./answerRuns";
import {
  type AskedQuestion,
  type SentOutcome,
  answersFromReply,
  askStep,
  sentAnswers,
  sentOutcomes,
  typedAside,
} from "./asked";
import type { CardAnswer } from "./cardAnswers";
import {
  type LedgerRow,
  ledgerRows,
  ledgerWord,
  stepWriteState,
  turnWriteSummary,
} from "./entityWrites";
import { BrainGlyph } from "./glyphs";
import { helperAnswer, helperTimeline } from "./helperChat";
import { useReadUntilWritten } from "./liveRead";
import {
  type CalcTarget,
  type CiteTarget,
  Markdown,
  markSpots,
  stripModelCitations,
} from "./markdown";
import {
  type BackRef,
  type MessageLinks,
  type NoteTargets,
  ago,
  messageLinks,
  refsOf,
  steadyLinks,
} from "./messageRefs";
import { REREAD_MARK, REREAD_TURN, noteDomain, unframeNote } from "./noteFrame";
import { OpenChatContext, withoutChatLinks } from "./openChat";
import { openedPages, pageKey } from "./openedPages";
import { ShareModeContext } from "./shareMode";
import {
  type AgentStatus,
  agentStatus,
  compactingPrefill,
  loadForChat,
  modelLoadStatus,
  planWaitingStatus,
  stopNote,
} from "./status";
import { charCount } from "./status";
import { groupSteps, groupSummary, groupedResult, stepFailed } from "./stepGroups";
import { stepLedger } from "./stepLedger";
import { type ToolMarkGroup, toolMarks } from "./toolMarks";
import { type SourceRef, type ToolStep, toolStep } from "./toolSummary";
import {
  type DraftCall,
  type FootSection,
  type FootSignal,
  type ToolActivity,
  type TranscriptMessage,
  nextAutoSection,
  reconcileFoot,
  splitAtNotes,
} from "./transcript";
import type {
  EntityRef,
  FutureTaskRan,
  PlanContinuation,
  ProposalRef,
  ReminderChanged,
  ReminderWentOff,
  TurnMarker,
  ViewPayload,
  WatchWoke,
  WebSource,
} from "./types";
import { type FullBrain, MAX_LIVE_TURNS } from "./useFullBrain";
import { sealedLength } from "./useReadAloud";
import { PREVIEW_BLUR_FLOOR, STEP_VIEWS, ToolView, isShelfOnly } from "./views/registry";
import { useWatchJump } from "./watchJump";

// A tool call can finish in a blink; pin its label for at least this long so the
// "what it's doing" status is actually readable. A new tool inside the window
// swaps the label and re-arms the hold (see AgentStatusLine).
const TOOL_HOLD_MS = 1000;

// A running tool shows how long it's been going ("5m 23s") — a slow step (a
// sub-agent fan, a web fetch) reads as working, not frozen. Compact: seconds
// alone under a minute, m+s under an hour, h+m beyond.
function formatElapsed(ms: number): string {
  const total = Math.floor(ms / 1000);
  const s = total % 60;
  const m = Math.floor(total / 60) % 60;
  const h = Math.floor(total / 3600);
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m ${s}s`;
  return `${s}s`;
}

// A turn still streaming plays by following its stream from the written-so-far text.
function liveSeal(m: FullBrain["messages"][number]): number | undefined {
  return m.streaming ? sealedLength(m) : undefined;
}

// Read-aloud control state for one answer: whether it's speaking, whether
// auto-play is armed (the control's third state), and the tap / long-press handlers.
interface AudioControl {
  playing: boolean;
  autoPlay: boolean;
  onToggle: () => void;
  onToggleAuto: () => void;
}

// How long a press must hold before it counts as a long-press (arm/disarm auto-play).
const LONG_PRESS_MS = 500;

// The nearest conversation bubble an owned selection endpoint sits in (`.bubble`
// covers a `.me` user bubble and an `.ai` agent turn alike). A text node reports no
// `closest`, so climb to its parent element first.
// The open Thought / Worked body counts as its own scope, so Select all inside a trace
// stays in the trace and Select all on the reply leaves the trace out.
function closestBubble(node: Node | null): HTMLElement | null {
  const el = node instanceof Element ? node : (node?.parentElement ?? null);
  return (el?.closest(".fb-act-body, .bubble") as HTMLElement | null) ?? null;
}

/** Selects a clamp scope: a reply bubble up to (not into) its Thought / Worked foot, which
 * is always the bubble's tail; anything else whole. */
export function selectScope(sel: Selection, scope: HTMLElement): void {
  const foot = scope.classList.contains("bubble") ? scope.querySelector(".fb-act-foot") : null;
  if (!foot) {
    sel.selectAllChildren(scope);
    return;
  }
  const range = document.createRange();
  range.setStart(scope, 0);
  range.setEndBefore(foot);
  // A bubble that is nothing but its foot (the one after a closing picture) keeps it.
  if (range.toString().trim() === "") {
    sel.selectAllChildren(scope);
    return;
  }
  sel.removeAllRanges();
  sel.addRange(range);
}

/** What to do with a selection change inside the conversation: forget the origin
 * (`reset`), remember the bubble it's confined to (`keep`), or pen it back into a
 * bubble it has escaped (`clamp`). */
export type ClampDecision =
  | { kind: "reset" }
  | { kind: "keep"; bubble: HTMLElement }
  | { kind: "clamp"; bubble: HTMLElement };

// Decide how a selection change should be constrained so a selection stays penned
// inside the single bubble it began in. Mobile Chrome's long-press "Select all"
// expands a selection past its bubble to the whole transcript (there's no keystroke
// to intercept — it's the text toolbar), and a drag can run past a bubble edge; both
// land here as an escaped selection, which we snap back to the origin bubble. Pure,
// so the decision is unit-tested without a live Selection. `startBubble` is the last
// bubble a selection was confined to (the long-press word selection anchors there).
// `spansStart` says whether the live selection still covers that bubble.
export function resolveSelectionClamp(
  chatEl: Element,
  anchorNode: Node | null,
  focusNode: Node | null,
  collapsed: boolean,
  startBubble: HTMLElement | null,
  spansStart = false,
): ClampDecision {
  // No live selection — forget the origin so the next selection starts clean.
  if (collapsed || !anchorNode || !focusNode) return { kind: "reset" };
  const liveStart = startBubble && chatEl.contains(startBubble) ? startBubble : null;
  if (!chatEl.contains(anchorNode) && !chatEl.contains(focusNode)) {
    // "Select all" outside an editable field selects the whole document, so both ends
    // land in the page header and the composer, outside the chat, while the selection
    // runs straight through the bubble the long-press began in. That is the spill to
    // pen back (owner, 2026-12-24); the old early reset let it stand.
    if (liveStart && spansStart) return { kind: "clamp", bubble: liveStart };
    // A selection elsewhere on the page that never began in a bubble: leave it alone,
    // and drop any stale origin so we never steal it later.
    return { kind: "reset" };
  }
  const anchorBubble = closestBubble(anchorNode);
  const focusBubble = closestBubble(focusNode);
  // Already confined to one bubble: record it as the origin, nothing to correct.
  if (anchorBubble && anchorBubble === focusBubble) return { kind: "keep", bubble: anchorBubble };
  // Escaped its bubble. Pen it back into the bubble it began in; fall back to whichever
  // endpoint still resolves to one (a `startBubble` that's since left the DOM is stale).
  const target = liveStart ?? anchorBubble ?? focusBubble;
  return target ? { kind: "clamp", bubble: target } : { kind: "reset" };
}

interface TranscriptProps extends Props {
  /** What the column says when no session is open yet. On Entry that is a note whose first
   * pass has not started, which is a different sentence entirely — and a `ReactNode`, so
   * that surface can offer the one thing there IS to do with such a note: open it. */
  noSessionText?: ReactNode;
  /** What it says when a session is open but has no turns. Left out, it says nothing: a new
   * Research or Brain session opens on an empty column, the composer below already says what
   * to do (owner, 2026-12-29). */
  emptyText?: ReactNode;
}

interface Props {
  fb: FullBrain;
  /** The theme's picture behind this chat, under its background color (chatBackdrop.ts). */
  backdrop?: Backdrop | null | undefined;
  /** Seed the composer, for "Ask this chat" on a past-chat link. Absent, links only open. */
  onAskChat?: ((draft: string) => void) | undefined;
  /** Open a source note by id (from a Worked-block card). */
  onOpenNote?: ((noteId: string) => void) | undefined;
  /** Open an entity page by id (from a response entity chip). */
  onOpenEntity?: ((entityId: string) => void) | undefined;
  /** Fired after a Proposal enacts — the home stream refreshes so a note the
   * enactment created shows without waiting for the poll. */
  onProposalEnacted?: (() => void) | undefined;
  /** Read-aloud (piper) is enabled: each answer gets a three-state play control beside its
   * copy button, and the copy button drops its label to save room. It shows on a turn still
   * streaming too, so a long turn can be started or paused before it settles. `playing` is
   * the key of the turn speaking now (null = silent); `autoPlay` is the armed auto-play mode
   * (the control's third state). `onToggle` plays a turn by key (or pauses it if it's the
   * one playing), passing a streaming turn's `sealedLength` so it follows the stream;
   * `onToggleAuto` (long-press) flips auto-play. Absent = no play control (read-aloud
   * off / unavailable). */
  readAloud?:
    | {
        playing: string | null;
        autoPlay: boolean;
        onToggle: (key: string, markdown: string, live?: number) => void;
        onToggleAuto: () => void;
        playSections: ReportReadAloud["playSections"];
        progress: ReportReadAloud["progress"];
      }
    | undefined;
  /** The message menu (long-press a message: Copy, Quote, Edit, Read aloud), on the surfaces
   * whose composer shows its quotes. `rerun`: Edit on the owner's latest message answers it
   * again; off, every Edit is a correction sent as a new message. Absent: no menu. */
  messageMenu?: { rerun: boolean } | undefined;
  /** The active plan's between-steps countdown, when one is armed: while jerv's approved
   * plan is working and the next auto-step is pending (not mid-turn), the status line above
   * the composer shows this where a settled turn shows nothing — an interruptible countdown to
   * the next step (JERV_PLANNING_TOOL_PLAN.md). `countdown` is the live "m:ss" remaining;
   * `onStop` holds the continuation. Absent when no continuation is armed. */
  planWaiting?:
    | {
        countdown: string;
        onStop?: (() => void) | undefined;
        onContinue?: (() => void) | undefined;
      }
    | undefined;
  /** The model being read onto the box right now, off the shared vitals stream (null when
   * none is). It takes the status line over while it lasts, because for that minute it is
   * the true answer to "what is happening" — see `modelLoadStatus`. Passed in rather than
   * read here so this surface keeps taking its live state from the screen that owns it. */
  modelLoad?: ModelLoad | null | undefined;
}

// Boxes inside the chat that scroll and follow their own streaming text: their text is theirs.
const OWN_FOLLOW = ".fb-sa-sum, .fb-sa-trace, .fb-drp-report, .fb-thinking-trace";

// The answer streaming at the chat's end. The chat itself pins to its foot; the motion lives in
// the answer's runway (`LiveRunway`, footFollow.ts), which eases the card's height toward its
// text plus as much of a line as its newest line is written. The card then grows by the pixel
// and the wrap's new line takes back what the runway gave, so its bottom sits still at the
// chat's bottom. A fixed line of runway with the view easing through it sent the card's bottom
// up and down a line at every wrap (owner 2026-12-19: "kept jumping up and down one line at a
// time vs being fluidly at the bottom"), and a runway sized straight off the newest line moved
// the chat a step with every word (owner 2026-12-20: "it kind of jitters").
function liveAnswer(el: HTMLElement): HTMLElement | null {
  const live = [...el.querySelectorAll<HTMLElement>(".md[data-stream-live]")].filter(
    (md) => !md.closest(OWN_FOLLOW),
  );
  return live[live.length - 1] ?? null;
}

// The newest turn's last stretch of answer, live or settled: the line a settling turn keeps in
// place as what is above it changes.
function lastAnswer(el: HTMLElement): HTMLElement | null {
  const all = [...el.querySelectorAll<HTMLElement>(".bubble.ai .md")].filter(
    (md) => !md.closest(OWN_FOLLOW),
  );
  return all[all.length - 1] ?? null;
}

// A helper's own chat draws its live thinking whole in the chat, not in a box of its own, so it
// is eased the way the answer is, on a runway of its own: shared with the answer, the runway
// was dropped in one frame when the answer took over, and the chat jumped.
function liveTrace(el: HTMLElement): HTMLElement | null {
  const live = el.querySelectorAll<HTMLElement>(".fb-hw-trace[data-trace-live]");
  return live[live.length - 1] ?? null;
}

// How long after a wheel turn, a scrolling key or a finger lifting the chat's scroll is still
// the reader's: a key's smooth scroll and a fling run on past the input that started them.
const READER_SCROLL_MS = 400;
// How long after a turn settles a shrink of the chat is still its settling.
const SETTLE_SHRINK_MS = 1500;
const SCROLL_KEYS = new Set(["ArrowUp", "PageUp", "Home", " "]);

// While the chat follows its foot the browser's scroll anchoring is off: it kept some line in
// place as the turn above it changed, and moved the view by a quarter of the screen against the
// follow as a settling turn's lanes stood down. A reader scrolled up keeps it.
function markFollow(el: HTMLElement, on: boolean): void {
  if (el.hasAttribute("data-follow") !== on) el.toggleAttribute("data-follow", on);
}

function bothGrowth(a: Growth | null, b: Growth | null): Growth | null {
  if (!a || !b) return a ?? b;
  return { deficit: a.deficit + b.deficit, moving: a.moving || b.moving };
}

/** The transcript itself — the scrolling column of turns plus the live status line
 * beneath it. Split out of `FullBrainSurface` so the note screen's Thread tab renders
 * the SAME agent transcript the home conversation surface does (the violet Thought chip,
 * the steel Worked chip, the step rows, the question block) instead of a second ingest
 * rendering of the same turns. `FullBrainSurface` is now this plus the two lateral
 * panels; a host that has no panels (the note screen) mounts this alone.
 *
 * It must be rendered inside a `.fb-shell` — every transcript rule in `styles.css` is
 * scoped under it, deliberately, so that generic class names cannot collide with the
 * rest of the app. */
export function AgentTranscript({
  fb,
  onOpenNote,
  onOpenEntity,
  onProposalEnacted,
  onAskChat,
  readAloud,
  planWaiting,
  modelLoad,
  messageMenu,
  noSessionText = "Choose a session to start asking about your brain.",
  emptyText,
}: TranscriptProps): ReactNode {
  const chatRef = useRef<HTMLElement | null>(null);

  // Follow the stream only while the reader is already at the foot — scrolling
  // up to read back stops the view being yanked down by every new token, and
  // returning to the bottom re-arms the follow. A few px of slack absorbs
  // sub-pixel rounding and the programmatic snap below (which lands ~0 here).
  const stickRef = useRef(true);
  const lastTopRef = useRef(0);
  // Our own scroll is the baseline the next one is measured from, so a reader's move up reads
  // as one even when the browser coalesced the follow's own scroll event away.
  const follower = useRef<FootFollower | null>(null);
  const runway = useRef<LiveRunway | null>(null);
  runway.current ??= new LiveRunway();
  const traceRunway = useRef<LiveRunway | null>(null);
  traceRunway.current ??= new LiveRunway();
  // Whether the reader has a hand on the chat: a finger or a mouse button down on it, or a
  // wheel turn or a scrolling key a moment ago. A move up lets go only then. Read off the
  // scroll alone, a clamp (the box shrinking as the composer empties, the status room easing
  // shut) that landed in the same frame as a new turn's first row came out as a move up far
  // from the foot, and the reply ran on below the box (owner, 2026-12-25: "It didn't auto
  // scroll after I asked this").
  const readerHeld = useRef(false);
  const readerAt = useRef(Number.NEGATIVE_INFINITY);
  const cushion = useRef<ShrinkCushion | null>(null);
  // When the newest turn last streamed: a shrink while it does, or in the moment it settles
  // (the helpers' lanes stand down a few frames after the answer does), is the turn's own and
  // is eased; one later is the reader's doing or a different chat, and lands as it is.
  const liveAt = useRef(Number.NEGATIVE_INFINITY);
  const holdShrink = useCallback((el: HTMLElement) => {
    markFollow(el, stickRef.current);
    if (cushion.current?.box !== el) cushion.current = new ShrinkCushion(el, () => lastAnswer(el));
    if (!stickRef.current) {
      cushion.current.reset();
      return;
    }
    const now = performance.now();
    // A hand on the chat makes any move the reader's: the view is never put back under it.
    const reader = readerHeld.current || now - readerAt.current < READER_SCROLL_MS;
    const live = !reader && now - liveAt.current < SETTLE_SHRINK_MS;
    cushion.current.hold(follower.current?.box === el ? follower.current.wrote : null, live);
  }, []);
  // Overlays opened from a turn (a computation's popover, a sheet, a confirm) mount here,
  // beside the chat rather than inside it: the chat is shifted by part of a pixel while a reply
  // streams, and a transformed chat would place anything `position: fixed` inside it against
  // itself instead of the screen (components/overlayRoot.tsx).
  const [overlayRoot, setOverlayRoot] = useState<HTMLElement | null>(null);
  const openChat = useOpenChat(fb, onAskChat);
  const followFoot = useCallback(
    (el: HTMLElement, now = false) => {
      if (follower.current?.box !== el) {
        follower.current?.cancel();
        follower.current = new FootFollower(
          el,
          // Not handed over as live text: the answer's runway already holds the unwritten part
          // of its line, so the chat's target is its foot.
          () => null,
          (top) => {
            lastTopRef.current = top;
          },
          () => stickRef.current,
          (at) => {
            const md = liveAnswer(el);
            const trace = liveTrace(el);
            if (at !== null) {
              // Every box easing its growth takes its frame first, so the foot read next is
              // where they all stand this frame.
              stepGrowth(at);
              const room = cushion.current?.box === el ? cushion.current.step(at) : null;
              return bothGrowth(
                bothGrowth(
                  runway.current?.step(md, at) ?? null,
                  traceRunway.current?.step(trace, at) ?? null,
                ),
                bothGrowth(room, growthEasing() ? { deficit: 0, moving: true } : null),
              );
            }
            runway.current?.jump(md);
            traceRunway.current?.jump(trace);
            cushion.current?.reset();
            return null;
          },
          (px) => shiftBySubpixel(el, px),
          () => holdShrink(el),
        );
      }
      if (now) follower.current.snap();
      else follower.current.request();
    },
    [holdShrink],
  );
  const followedSession = useRef<string | undefined>(undefined);
  // This device's waiting mid-turn messages already seen, so only a new one re-pins the chat.
  const ownNotes = useRef<ReadonlySet<string>>(new Set());
  // How many questions the open chat held at the last commit, so only a new one re-pins it.
  const askedCount = useRef(0);
  const askedSession = useRef<string | undefined>(undefined);
  const ghostHeight = useRef(0);
  const readerStart = useCallback(() => {
    readerHeld.current = true;
    readerAt.current = performance.now();
  }, []);
  // Only a hold that began on the chat: the finger that taps Send lifts off just as the chat
  // clamps, and counting it read that clamp as the reader's again.
  const readerEnd = useCallback(() => {
    if (!readerHeld.current) return;
    readerHeld.current = false;
    readerAt.current = performance.now();
  }, []);
  const readerNudge = useCallback(() => {
    readerAt.current = performance.now();
  }, []);
  // On the window, not the chat: a touch ends on the node it started on, often streaming text
  // React has since replaced, whose events never reach the chat; and a key scrolls the box last
  // clicked while focus sits on the page's body.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target instanceof HTMLElement ? e.target : null;
      if (t?.isContentEditable || t?.closest("input, textarea, select")) return;
      // Space or Enter on a control outside the chat (Send) presses it; it scrolls nothing.
      if (t?.closest("button, a") && !chatRef.current?.contains(t)) return;
      // Enter on a focused message link jumps the chat to the message it names.
      const jump = e.key === "Enter" && t !== null && chatRef.current?.contains(t) === true;
      if (SCROLL_KEYS.has(e.key) || jump) readerAt.current = performance.now();
    };
    window.addEventListener("mouseup", readerEnd);
    window.addEventListener("touchend", readerEnd);
    window.addEventListener("touchcancel", readerEnd);
    // A right-click can open its menu with no mouseup to follow.
    window.addEventListener("contextmenu", readerEnd);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mouseup", readerEnd);
      window.removeEventListener("touchend", readerEnd);
      window.removeEventListener("touchcancel", readerEnd);
      window.removeEventListener("contextmenu", readerEnd);
      window.removeEventListener("keydown", onKey);
    };
  }, [readerEnd]);
  function onChatScroll(): void {
    const el = chatRef.current;
    if (!el) return;
    // Any move up by the reader lets go, even inside the slack: the follow re-pins every
    // frame while the reveal types, so a slow finger drag would otherwise never get clear of
    // the foot. Only the reader lets go, though (owner, 2026-12-15: a Coder reply ran on
    // below the fold): content that shrinks clamps scrollTop down, and content that grows
    // before the scroll event lands leaves the view short of the foot, with nobody moving it.
    const movedUp = el.scrollTop < lastTopRef.current - 1;
    lastTopRef.current = el.scrollTop;
    const fromFoot = el.scrollHeight - el.scrollTop - el.clientHeight;
    const reader = readerHeld.current || performance.now() - readerAt.current < READER_SCROLL_MS;
    if (movedUp && fromFoot > 1 && reader) {
      stickRef.current = false;
      // The room a settle left goes at once: easing on, it closed under the reader.
      cushion.current?.reset();
    } else if (fromFoot <= 64) stickRef.current = true;
    markFollow(el, stickRef.current);
  }

  // A fresh session snaps to its newest turn regardless of where the last one
  // was left — opening a conversation should not strand you mid-history.
  // biome-ignore lint/correctness/useExhaustiveDependencies: the id is a trigger, not a read.
  useEffect(() => {
    stickRef.current = true;
  }, [fb.active?.id]);

  // Keep the newest turn in view as text streams and tools land — each event
  // hands us a fresh `messages` array, so this re-runs through the whole stream.
  // Layout effect (not useEffect) so the snap reads the just-committed height and
  // fires before paint — during a fast turn the new text never flashes below the
  // fold waiting for a frame to catch up.
  // biome-ignore lint/correctness/useExhaustiveDependencies: re-run per transcript change; the effect reads the DOM.
  useLayoutEffect(() => {
    const el = chatRef.current;
    // The owner's own message sent while jerv works brings the chat down to it, wherever they
    // had it: it lands under the live turn, out of sight behind the box if the view was even a
    // little short of the foot (owner, 2026-12-23: "My comments that interrupt aren't bumping
    // up the chat anymore").
    const notes = fb.messages[fb.messages.length - 1]?.notes ?? [];
    const sent = notes.filter((n) => n.local && n.readAt === undefined).map((n) => n.id);
    if (sent.some((id) => !ownNotes.current.has(id))) stickRef.current = true;
    ownNotes.current = new Set(sent);
    // So does a new question: its answer is what the owner is waiting to read, wherever they
    // had the chat when they asked.
    const asked = fb.messages.filter((m) => m.role === "user").length;
    if (askedSession.current === fb.active?.id && asked > askedCount.current)
      stickRef.current = true;
    askedSession.current = fb.active?.id;
    askedCount.current = asked;
    // Sized here too, not only by the follow: the commit paints before the follow's next frame,
    // so the text this delta added comes out of the runway and the frame moves nothing, for a
    // reader scrolled up too: the follow's frames still ease it for them.
    if (el) {
      runway.current?.hold(liveAnswer(el), ghostHeight.current);
      traceRunway.current?.hold(liveTrace(el));
      // Kept for the commit that puts the answer's first words where the ghost lines were.
      ghostHeight.current =
        el.lastElementChild?.querySelector(".fb-ghost")?.getBoundingClientRect().height ?? 0;
    }
    if (fb.messages[fb.messages.length - 1]?.streaming === true) liveAt.current = performance.now();
    // A different chat is no shrink of this one's.
    if (el && followedSession.current !== fb.active?.id) cushion.current?.reset();
    else if (el) holdShrink(el);
    if (!el) return;
    // A reader scrolled up is not followed, but what grows under them still eases.
    if (!stickRef.current) {
      if (follower.current?.box === el) follower.current.request();
      else {
        // No follow owns this chat yet to ease it: what grew lands.
        runway.current?.jump(liveAnswer(el));
        traceRunway.current?.jump(liveTrace(el));
      }
      return;
    }
    // A chat just opened lands on its newest turn at once; a growing one is followed.
    const opened = followedSession.current !== fb.active?.id;
    followedSession.current = fb.active?.id;
    followFoot(el, opened);
  }, [fb.messages]);

  // The status line below the chat (AgentStatusLine) appears, swaps, and hides on
  // its own timers — a held tool label, the thinking→answering flip, a Stopped
  // that fades after a beat — none of which are `messages` changes. It
  // lives outside this scroll box, so each height change silently shrinks or grows
  // the viewport; without re-pinning, the newest turn slips behind it (the status
  // sits over the last bubble instead of nudging it up). Observe the box's size and
  // re-snap whenever the reader is already at the foot, so any out-of-band reflow
  // keeps the live turn in view. Re-armed per session: the scroll box only exists
  // while a chat is open, and a fresh open mounts a new element to observe.
  // Armed via CALLBACK REF, not an effect keyed on the session id: when the chat element
  // mounts in a later commit than the id change (a slow environment resolving its gates
  // across two renders — CI reproduced it), an id-keyed effect has already run against a
  // null ref and never re-fires, leaving the observer unarmed for the whole session. The
  // callback ref runs at the moment the element itself appears, which is the only event
  // this observer actually cares about.
  const chatResizeRo = useRef<ResizeObserver | null>(null);
  // The pinned helpers' bar measures against the chat, so it needs the element as state.
  const [chatEl, setChatEl] = useState<HTMLElement | null>(null);
  // A watch tapped elsewhere opens this chat at its receipt: the view stops following the foot
  // so the jump holds.
  const holdForJump = useCallback(() => {
    stickRef.current = false;
  }, []);
  useWatchJump(chatEl, fb.active?.id, fb.messages.length, holdForJump);
  // The content can also grow with no new `messages`: the paced reveal keeps typing out
  // text the stream already delivered, and a step or a code block opens or lays out late.
  // Watching only the box's own size missed all of it, so a long code block arriving
  // whole left the view behind while its reveal ran on (owner, 2026-12-13). Any change
  // inside the box re-snaps, once per frame, while the reader is at the foot.
  const chatMutations = useRef<MutationObserver | null>(null);
  const attachChat = useCallback(
    (el: HTMLElement | null) => {
      chatRef.current = el;
      setChatEl(el);
      chatResizeRo.current?.disconnect();
      chatResizeRo.current = null;
      chatMutations.current?.disconnect();
      chatMutations.current = null;
      // Each turn is observed too, not just the box: a Thought or Worked body opens by
      // transitioning its height, an image swaps its placeholder for the picture, and a
      // retried render re-lays its card. None of that is a DOM mutation past the first
      // frame, so the view stopped short of the trace's foot (owner, 2026-12-15).
      let ro: ResizeObserver | null = null;
      if (el && typeof ResizeObserver !== "undefined") {
        ro = new ResizeObserver(() => {
          holdShrink(el);
          if (stickRef.current) followFoot(el);
        });
        ro.observe(el);
        for (const child of el.children) ro.observe(child);
        chatResizeRo.current = ro;
      }
      if (el && typeof MutationObserver !== "undefined") {
        const mo = new MutationObserver((records) => {
          for (const r of records) {
            if (r.target !== el) continue;
            for (const n of r.addedNodes) if (n instanceof Element) ro?.observe(n);
            // An observer holds what it watches: a swapped-out turn would stay in memory.
            for (const n of r.removedNodes) if (n instanceof Element) ro?.unobserve(n);
          }
          holdShrink(el);
          if (stickRef.current) followFoot(el);
        });
        mo.observe(el, { childList: true, subtree: true, characterData: true });
        chatMutations.current = mo;
      }
    },
    [followFoot, holdShrink],
  );

  // Keep a text selection penned inside the single bubble it started in. On mobile
  // Chrome the long-press text toolbar's "Select all" expands the selection to the
  // whole transcript (all bubbles share this one scroll box); we snap it back to the
  // bubble it began in — the same for a user bubble or an agent turn. `selectionchange`
  // fires only on `document`, so listen there but act only when the selection touches
  // this chat. Re-armed per session: the box only exists while a chat is open, and a
  // fresh open mounts a new element to scope against.
  // biome-ignore lint/correctness/useExhaustiveDependencies: the id re-attaches the listener when the chat element remounts.
  useEffect(() => {
    const el = chatRef.current;
    if (!el || typeof document === "undefined") return;
    // The bubble the current selection is confined to, carried across changes so an
    // escaping "Select all" knows where it began. A re-entrancy guard ignores the
    // selectionchange our own clamp provokes.
    let startBubble: HTMLElement | null = null;
    let clamping = false;
    function onSelectionChange(): void {
      if (clamping) return;
      const sel = document.getSelection();
      if (!sel || !el) return;
      const decision = resolveSelectionClamp(
        el,
        sel.anchorNode,
        sel.focusNode,
        sel.isCollapsed,
        startBubble,
        startBubble ? sel.containsNode(startBubble, true) : false,
      );
      if (decision.kind === "reset") {
        startBubble = null;
        return;
      }
      startBubble = decision.bubble;
      if (decision.kind === "clamp") {
        clamping = true;
        try {
          selectScope(sel, decision.bubble);
        } finally {
          clamping = false;
        }
      }
    }
    document.addEventListener("selectionchange", onSelectionChange);
    return () => document.removeEventListener("selectionchange", onSelectionChange);
  }, [fb.active?.id]);

  // The status line's content: a live turn phase (thinking / a tool / answering) always
  // wins, so a streaming continuation step reads normally. Only once the turn has settled does
  // an armed plan continuation take the line over with its interruptible countdown; absent
  // that, a settled turn shows only a stop, an error or a wait; a clean finish shows nothing.
  const turnStatus = agentStatus(fb.messages, fb.active?.id);
  // The note this thread is about, by domain, for turn 0's rule (§3b I3). Read off the
  // session's own read scopes, which a note conversation sets from its note and nothing
  // else can widen (`analysis/converse.note_read_scopes`).
  const threadDomain = noteDomain(fb.active?.domain_scopes);
  const liveStatus =
    turnStatus &&
    (turnStatus.kind === "thinking" ||
      turnStatus.kind === "tool" ||
      turnStatus.kind === "answering")
      ? turnStatus
      : null;
  const idleStatus = planWaiting ? planWaitingStatus(planWaiting.countdown) : turnStatus;
  // A load outranks BOTH. While the weights are being read in, the turn is not thinking and
  // the plan's next step is not starting — nothing can move until the model is resident —
  // so the line that claims otherwise is simply wrong for that whole minute. It also shows
  // with no turn at all: a load the owner kicked off from Settings, or one the worker
  // started, is the reason the next thing they type will sit there, and saying so before
  // they type it is the point.
  // A read closes when the turn writes, not a frame later (`useReadUntilWritten`).
  const ownLoad = useReadUntilWritten(loadForChat(modelLoad, fb.active?.id), fb.messages);
  const loadStatus = ownLoad
    ? modelLoadStatus(
        ownLoad.model,
        ownLoad.percent,
        ownLoad.at_ms,
        ownLoad.kind,
        ownLoad.reading,
        compactingPrefill(fb.messages),
      )
    : null;

  const isHelperChat = Boolean(fb.active?.parent_session_id) || fb.parentChat != null;
  // The crews a streaming turn started, for the pin over the chat's top: only a live turn
  // draws their start marker.
  const liveCrews = useMemo<LiveCrew[]>(() => {
    const out: LiveCrew[] = [];
    for (const m of fb.messages)
      if (m.streaming)
        for (const t of m.tools) if (t.fan && isCrewFan(t)) out.push({ fan: t.fan, callId: t.id });
    return out;
  }, [fb.messages]);
  // The helper's own turn is its first: a turn the owner asks it after it settles is an
  // ordinary exchange, drawn as one.
  const helperTurn = isHelperChat ? fb.messages.findIndex((m) => m.role === "assistant") : -1;
  const actions = useRowActions({
    fb,
    onOpenNote,
    onOpenEntity,
    onProposalEnacted,
  });
  const rowReadAloud = useStableReadAloud(readAloud);
  const shareView = useContext(ShareModeContext);
  const { links, jumpTo, editing, popover } = useMessageMenu(
    fb,
    chatEl,
    messageMenu !== undefined && !shareView,
    messageMenu?.rerun === true,
    readAloud,
  );
  const streaming = fb.messages[fb.messages.length - 1]?.streaming === true;
  // Pages read anywhere in this chat: jerv has an earlier turn's fetch in its context, so a
  // later citation of the same page's search hit is not "not read" (save_report agrees).
  // Keyed by its contents, so a streaming delta (a new messages array, the same pages) hands
  // every settled turn the same set and redraws none of them.
  const openedKey = useMemo(
    () => [...openedPages(fb.messages.flatMap((m) => m.tools))].sort().join("\n"),
    [fb.messages],
  );
  const chatOpened = useMemo(() => new Set(openedKey ? openedKey.split("\n") : []), [openedKey]);
  useStreamFrameMeter(streaming, fb.messages.length, fb.active?.id);
  const skipOffScreen = useLaidOut(fb.active?.id, fb.messages.length) && streaming;

  return (
    <div className="fullbrain" ref={setOverlayRoot}>
      <OverlayRootContext.Provider value={overlayRoot}>
        <OpenChatContext.Provider value={openChat}>
          <WidgetAskContext.Provider value={actions.widgetAsk}>
            <WidgetFixContext.Provider value={actions.widgetFix}>
              {fb.active && <PinnedHelperMarkers chat={chatEl} crews={liveCrews} />}
              {fb.active ? (
                <main
                  // A helper's chat is read for its working, not its answer: its thinking trace runs
                  // the chat's full height rather than in the capped box a parent turn's foot keeps
                  // (owner, 2026-12-21).
                  className={`fb-chat${isHelperChat ? " fb-helper-chat" : ""}${skipOffScreen ? " fb-streaming" : ""}`}
                  aria-label="Conversation"
                  ref={attachChat}
                  onScroll={onChatScroll}
                  onTouchStart={readerStart}
                  onMouseDown={readerStart}
                  onWheel={readerNudge}
                >
                  <OpenedPagesContext.Provider value={chatOpened}>
                    {fb.messages.map((m, i) => {
                      // A card's tap starts a turn the owner never typed: the card shows the answer.
                      if (m.role === "user" && m.cardAnswer) return null;
                      const isLast = i === fb.messages.length - 1;
                      const next = fb.messages[i + 1];
                      return (
                        <TranscriptRow
                          // Append-only but for an edit's rerun, which `turnKey` marks with a new generation.
                          key={fb.turnKey(i)}
                          turnKey={fb.turnKey(i)}
                          index={i}
                          message={m}
                          isLast={isLast}
                          replyText={next?.role === "user" ? next.text : undefined}
                          // Only the last turn's questions are live, so only it re-renders as they fill.
                          answers={isLast ? fb.answers : NO_ANSWERS}
                          isHelperTurn={helperTurn === i}
                          isHelperBrief={isHelperChat && i === 0 && m.role === "user"}
                          busy={fb.busy}
                          chatBusy={fb.busy || fb.activeTurns.length >= MAX_LIVE_TURNS}
                          chatId={fb.active?.id}
                          noteDomainCode={threadDomain}
                          readAloud={rowReadAloud}
                          actions={actions}
                          refTargets={links.targets[i]}
                          noteTargets={links.notes[i]}
                          backs={links.backs[i]}
                          onJump={jumpTo}
                          editing={editing?.index === i ? editing.row : null}
                        />
                      );
                    })}
                  </OpenedPagesContext.Provider>
                  {fb.messages.length === 0 && emptyText && <p className="fb-empty">{emptyText}</p>}
                  {popover}
                  {/* A working helper's chat takes no message; this is its one control. */}
                  {fb.helperRunning && (
                    <button type="button" className="fb-helper-stop" onClick={fb.stop}>
                      Stop this helper
                    </button>
                  )}
                </main>
              ) : (
                <div className="fb-empty">{noSessionText}</div>
              )}
            </WidgetFixContext.Provider>
          </WidgetAskContext.Provider>
        </OpenChatContext.Provider>
      </OverlayRootContext.Provider>

      {/* The live status sits at the surface's bottom edge, just above the
          composer — replacing the old in-bubble "…". A live turn (thinking / a
          tool / answering) always wins; only when the turn has settled does an armed plan
          continuation take the line over as the interruptible next-step countdown. */}
      <AgentStatusLine
        status={loadStatus ?? liveStatus ?? idleStatus}
        onInterrupt={(loadStatus ?? liveStatus) ? undefined : planWaiting?.onStop}
        onContinueNow={(loadStatus ?? liveStatus) ? undefined : planWaiting?.onContinue}
      />
    </div>
  );
}

const NO_ANSWERS: Readonly<Record<string, string>> = {};

/** What a turn can call back into the chat with. */
interface RowActions {
  send: (text: string) => void;
  sendCard: (text: string, answer: CardAnswer) => void;
  setAnswer: FullBrain["setAnswer"];
  openNote: ((noteId: string) => void) | undefined;
  openEntity: ((entityId: string) => void) | undefined;
  openProposal: FullBrain["setOpenProposal"];
  proposalEnacted: (() => void) | undefined;
  proposalOutcome: (outcome: string) => Promise<boolean>;
  deferredComplete: (message: string) => void;
  planChanged: () => void;
  stop: () => void;
  openSession: FullBrain["openChild"];
  widgetAsk: WidgetAsk;
  widgetFix: WidgetFix;
}

/** One set of callbacks for as long as a chat is open, each reaching the newest `fb` of THAT
 * chat when it is called. `useFullBrain` hands back fresh closures on every streamed delta, and
 * a settled turn that took them as props would re-render with each one. Bound to the chat
 * because a card may call back long after its tap: an approval enacts first, and its outcome
 * belongs to the chat it was tapped in even if the owner has opened another by then. A host
 * that offers no note or entity to open keeps offering none, so the set is rebuilt on that. */
function useRowActions(now: {
  fb: FullBrain;
  onOpenNote: ((noteId: string) => void) | undefined;
  onOpenEntity: ((entityId: string) => void) | undefined;
  onProposalEnacted: (() => void) | undefined;
}): RowActions {
  const chatId = now.fb.active?.id;
  // biome-ignore lint/correctness/useExhaustiveDependencies: a new chat gets a new box, and the old one keeps the last `fb` its own chat had.
  const box = useMemo(() => ({ now }), [chatId]);
  // Before any child's layout effect or event can call through it.
  useInsertionEffect(() => {
    box.now = now;
  });
  const hasNote = now.onOpenNote !== undefined;
  const hasEntity = now.onOpenEntity !== undefined;
  const hasEnacted = now.onProposalEnacted !== undefined;
  return useMemo(
    () => ({
      send: (text) => void box.now.fb.send(text),
      sendCard: (text, answer) => void box.now.fb.send(text, { cardAnswer: answer }),
      setAnswer: (id, answer) => box.now.fb.setAnswer(id, answer),
      openNote: hasNote ? (id) => box.now.onOpenNote?.(id) : undefined,
      openEntity: hasEntity ? (id) => box.now.onOpenEntity?.(id) : undefined,
      openProposal: (id) => box.now.fb.setOpenProposal(id),
      proposalEnacted: hasEnacted ? () => box.now.onProposalEnacted?.() : undefined,
      proposalOutcome: (outcome) => box.now.fb.send(outcome, { proposalOutcome: true }),
      deferredComplete: (text) =>
        void sendWhenFree(
          () => box.now.fb.send(text, { deferredOutcome: true }),
          () => box.now.fb.busy,
        ),
      planChanged: () => box.now.fb.reloadSessions(),
      stop: () => box.now.fb.stop(),
      openSession: (id) => box.now.fb.openChild(id),
      widgetAsk: (text, widgetId) => box.now.fb.send(text, { widgetAsk: widgetId }),
      // The box writes the turn's words from the widget's own failure; this text never counts.
      widgetFix: (name) =>
        box.now.fb.send(`Fix the widget ${name}.`, { cardAnswer: { kind: "widget_fix", name } }),
    }),
    [box, hasNote, hasEntity, hasEnacted],
  );
}

// The background job is a claimed, one-shot resume: the card has already won it on the server
// by the time it calls back, so a send refused because the owner is mid-turn in this chat (the
// one-turn-per-chat guard) must wait its turn, not drop. Dropped, the analysis card filled in
// but jerv never spoke of it, which made keeping chatting during a job a trap.
const RESUME_RETRY_MS = 2000;
const RESUME_GIVE_UP_MS = 10 * 60_000;

// Waits on `busy` rather than probing with `send`: a refused send clears the composer's
// refusal banner, so a probe every 2 s would wipe one the owner's own turn just raised.
// A send that still fails once the chat is free is not a wait, so it is not retried.
export async function sendWhenFree(
  send: () => Promise<boolean>,
  busy: () => boolean,
  wait: (ms: number) => Promise<void> = (ms) => new Promise((r) => setTimeout(r, ms)),
): Promise<boolean> {
  for (let waited = 0; busy(); waited += RESUME_RETRY_MS) {
    if (waited >= RESUME_GIVE_UP_MS) return false;
    await wait(RESUME_RETRY_MS);
  }
  return send();
}

/** Whether every turn of the open chat has been laid out. A chat opened while it streams has to
 * be drawn whole once before its older turns may be skipped, or they stand at a guessed height
 * and the chat jumps. Asked again when the chat or its number of turns changes, never by a
 * delta: a running helper's messages are all rebuilt on each one, so their identity says
 * nothing here. */
function useLaidOut(chatId: string | undefined, turns: number): boolean {
  const key = chatId !== undefined && turns > 0 ? `${chatId}:${turns}` : undefined;
  const [laidOut, setLaidOut] = useState<string | undefined>(undefined);
  useEffect(() => {
    if (key === undefined) return;
    // The browser records a turn's height as it finishes a frame: the first callback runs
    // before that frame's layout, the second after it.
    let raf = requestAnimationFrame(() => {
      raf = requestAnimationFrame(() => setLaidOut(key));
    });
    return () => {
      cancelAnimationFrame(raf);
      // Leaving forgets it: the rows are about to take another chat's heights.
      setLaidOut(undefined);
    };
  }, [key]);
  return key !== undefined && laidOut === key;
}

/** The host rebuilds the read-aloud object on every render; its parts only change when what is
 * being spoken does. */
function useStableReadAloud(readAloud: Props["readAloud"]): Props["readAloud"] {
  const { playing, autoPlay, onToggle, onToggleAuto, playSections, progress } = readAloud ?? {};
  return useMemo(
    () =>
      onToggle && onToggleAuto && playSections
        ? {
            playing: playing ?? null,
            autoPlay: autoPlay ?? false,
            onToggle,
            onToggleAuto,
            playSections,
            progress: progress ?? null,
          }
        : undefined,
    [playing, autoPlay, onToggle, onToggleAuto, playSections, progress],
  );
}

/** One turn of the transcript. Memoized because a streamed delta hands the surface a new
 * `messages` array many times a second in which only the last turn differs: without it every
 * settled turn re-parsed its Markdown for each delta, so streaming slowed as a chat grew.
 * Every prop must therefore keep its identity while the turn it describes is unchanged. */
const TranscriptRow = memo(function TranscriptRow({
  index,
  message: m,
  isLast,
  replyText,
  answers,
  isHelperTurn,
  isHelperBrief,
  busy,
  chatBusy,
  chatId,
  noteDomainCode,
  readAloud,
  actions,
  refTargets,
  noteTargets,
  backs,
  onJump,
  editing,
  turnKey,
}: {
  /** The row's read-aloud key (`FullBrain.turnKey`). */
  turnKey: string;
  /** The position in the transcript, which doubles as the read-aloud turn key (append-only, so
   * it stays put for the turn's lifetime). */
  index: number;
  /** Where each message this one quotes sits in the chat (`messageLinks`). */
  refTargets?: readonly number[] | undefined;
  /** Where each of this turn's mid-turn notes' refs points, by note id. */
  noteTargets?: NoteTargets | undefined;
  /** The later messages that quote this one. */
  backs?: readonly BackRef[] | undefined;
  onJump: (index: number, note?: string) => void;
  /** The owner is editing this message in place: the editor stands where its bubble was. */
  editing?: EditingRow | null;
  message: TranscriptMessage;
  isLast: boolean;
  /** The owner's message right after this turn, which is what settles a question it asked. */
  replyText: string | undefined;
  answers: Readonly<Record<string, string>>;
  isHelperTurn: boolean;
  isHelperBrief: boolean;
  busy: boolean;
  chatBusy: boolean;
  chatId: string | undefined;
  noteDomainCode: string | null;
  readAloud: Props["readAloud"];
  actions: RowActions;
}): ReactNode {
  const askCard = useMemo(
    () => askState(m, isLast && !busy, replyText, actions.send, actions.sendCard),
    [m, isLast, busy, replyText, actions],
  );
  // jerv's turn drawn in pieces around the mid-turn messages it read, each where it read it;
  // the last piece is the turn as the rest of this code knows it.
  const refsHere = useMemo(() => ({ targets: refTargets, onJump }), [refTargets, onJump]);
  const parts = isHelperTurn ? [{ message: m, notes: m.notes ?? [] }] : splitAtNotes(m);
  if (editing) {
    const { refs, body } = refsOf(m);
    return (
      <>
        {refs.length ? <RefHooks refs={refs} targets={refTargets} onJump={onJump} /> : null}
        <InlineEdit
          initial={body}
          midTurn={editing.midTurn}
          onCancel={editing.onCancel}
          onSave={editing.onSave}
        />
      </>
    );
  }
  return (
    <MsgIndexContext.Provider value={index}>
      <MsgRefsContext.Provider value={refsHere}>
        <CoderAskContext.Provider value={askCard}>
          {m.continuation ? <TurnDivider marker={m.continuation} /> : null}
          {/* A helper's chat is its talk with jerv: the brief and jerv's words on jerv's side, its
          thinking, steps and questions on its own, then its answer as the turn's bubble
          (owner's pick A, docs/mocks/helper-chat/). */}
          {isHelperTurn && <HelperWork message={m} />}
          {parts.map((p, k) => {
            const last = k === parts.length - 1;
            const bubble =
              last && isHelperBrief ? (
                <HelperSaid from="jerv" verb="jerv's brief" text={m.text} />
              ) : last && isHelperTurn && m.streaming && m.text === "" ? null : (
                <Bubble
                  message={isHelperTurn ? helperAnswer(m) : p.message}
                  // Every piece numbers its citations across the whole turn.
                  whole={isHelperTurn ? undefined : m}
                  interrupted={!last}
                  // A turn that ended on `ask_owner` carries its question block. It is LIVE only
                  // while it is the last turn — a reply after it is what settles the set, live and
                  // on reopen alike (§3b I8/I9) — and a settled block reads its answers back out of
                  // that reply's own Q/A rendering, so nothing the owner answered lives only in a
                  // component.
                  ask={last ? ask(m, isLast, replyText, answers, actions.setAnswer) : undefined}
                  noteDomainCode={noteDomainCode}
                  onOpenNote={actions.openNote}
                  onOpenEntity={actions.openEntity}
                  onOpenProposal={actions.openProposal}
                  onProposalEnacted={actions.proposalEnacted}
                  onProposalOutcome={actions.proposalOutcome}
                  onDeferredComplete={actions.deferredComplete}
                  onPlanChanged={actions.planChanged}
                  chatBusy={chatBusy}
                  onStop={actions.stop}
                  // Every session a turn links to (a helper's lane, the roster card's rows) is a
                  // child of this chat, so it opens with this chat to return to.
                  onOpenSession={actions.openSession}
                  chatId={chatId}
                  // The whole turn is read, whichever piece carries the control.
                  audio={
                    readAloud && last
                      ? {
                          playing: readAloud.playing === turnKey,
                          autoPlay: readAloud.autoPlay,
                          onToggle: () => readAloud.onToggle(turnKey, m.text, liveSeal(m)),
                          onToggleAuto: readAloud.onToggleAuto,
                        }
                      : undefined
                  }
                  // The raw keyed capability (not the turn-bound `audio`) so a card inside the
                  // turn — the deep-research report — can play its own text under its own key.
                  readAloud={readAloud}
                />
              );
            return (
              // Keyed by piece: when a split appears mid-turn, what was the whole bubble stays
              // mounted as the first piece (its open disclosures, a playing card, the helpers'
              // lanes), and the piece after mounts new.
              // biome-ignore lint/suspicious/noArrayIndexKey: a turn's pieces only grow
              <Fragment key={k}>
                {bubble}
                {p.notes.length > 0 && (
                  <MidTurnNotes notes={p.notes} targets={noteTargets} onJump={onJump} />
                )}
              </Fragment>
            );
          })}
          {m.role === "user" && m.edited && !backs?.length ? (
            <span className="msg-edited">edited</span>
          ) : null}
          {backs?.length ? (
            <Backlinks
              links={backs}
              onJump={onJump}
              mine={m.role === "user"}
              edited={m.role === "user" && !!m.edited}
            />
          ) : null}
        </CoderAskContext.Provider>
      </MsgRefsContext.Provider>
    </MsgIndexContext.Provider>
  );
});

interface EditingRow {
  midTurn: boolean;
  onCancel: () => void;
  onSave: (text: string) => void;
}

/** The whole home conversation surface: the transcript plus the two lateral panels
 * (Sessions right, Artifacts left) the omnibox's swipe shuttles, and the sheet a
 * non-inline proposal's chip opens. */
export function FullBrainSurface({
  fb,
  onOpenNote,
  onOpenEntity,
  onProposalEnacted,
  onAskChat,
  readAloud,
  planWaiting,
  modelLoad,
  messageMenu,
  backdrop,
}: Props): ReactNode {
  const { panel, setPanel } = fb;
  // A dock covers the omnibox, so a composer left focused would keep the keyboard up
  // and take typing nobody can see.
  useEffect(() => {
    if (panel === "none") return;
    const el = document.activeElement;
    if (el instanceof HTMLElement && el.closest(".panel.dock") === null) el.blur();
  }, [panel]);
  const activeId = fb.active?.id ?? null;
  const [artifactsSeen, setArtifactsSeen] = useState<string | null | undefined>(undefined);
  if (panel === "artifacts" && artifactsSeen !== activeId) setArtifactsSeen(activeId);
  // The session's name lives in the top bar (HomeScreen owns it); the panels are
  // a swipe away on the omnibox — right for Sessions, left for Artifacts. Both open
  // full height, over the top bar and the omnibox, so only back closes them.
  const bgPress = useBackgroundLongPress(backdrop?.shuffle);
  const setPolicy = fb.setPolicy;
  const favorite = setPolicy
    ? (id: string, on: boolean) => setPolicy(id, { favorite: on })
    : undefined;
  return (
    <div className={`fb-shell${backdrop ? " has-bg" : ""}`} {...bgPress}>
      {backdrop && <ChatBackdropLayer backdrop={backdrop} />}
      {fb.active ? (
        <ReminderStrip
          key={fb.active.id}
          sessionId={fb.active.id}
          refreshKey={`${fb.messages.length}:${fb.busy ? 1 : 0}:${remindersSet(fb.messages)}`}
          onChanged={fb.reloadSessions}
        />
      ) : null}
      <AgentTranscript
        onAskChat={onAskChat}
        fb={fb}
        onOpenNote={onOpenNote}
        onOpenEntity={onOpenEntity}
        onProposalEnacted={onProposalEnacted}
        readAloud={readAloud}
        planWaiting={planWaiting}
        modelLoad={modelLoad}
        messageMenu={messageMenu}
      />

      <aside
        className={`panel left dock${panel === "sessions" ? " open" : ""}`}
        aria-hidden={panel !== "sessions"}
      >
        <SessionsPanel
          sessions={fb.sessions}
          agentOptions={fb.agentOptions}
          activeId={fb.active?.id ?? null}
          activeTurns={fb.activeTurns}
          onOpen={fb.open}
          onCreate={fb.create}
          onClose={() => setPanel("none")}
          onRename={fb.rename}
          onDelete={fb.remove}
          onArchive={fb.archive}
          onUnarchive={fb.unarchive}
          onRescope={fb.rescope}
          onFavorite={favorite}
          onSearchable={fb.setSearchable}
          onSharesChanged={fb.reloadSessions}
        />
      </aside>

      <aside
        className={`panel right dock${panel === "artifacts" ? " open" : ""}`}
        aria-hidden={panel !== "artifacts"}
      >
        {/* Mounted from the first open on, not before: a chat nobody looks at the shelf
            of fetches none of its thumbnails, while one the owner opened keeps a track
            playing as the panel slides away. Keyed on the chat so an item opened in one
            conversation never stays open over the next one's shelf. */}
        {artifactsSeen === activeId && (
          <ChatPanel
            key={fb.active?.id ?? "none"}
            fb={fb}
            onClose={() => setPanel("none")}
            shown={panel === "artifacts"}
          />
        )}
      </aside>

      <ProposalSheet fb={fb} onProposalEnacted={onProposalEnacted} />
    </div>
  );
}

/** The sheet a proposal's "Review proposal" chip opens: its full tree, over the chat.
 * Almost every kind is acted on in its inline card (`INLINE_KINDS`); this is for the
 * rest — an intake link's bespoke mint editor — now that the Proposals panel the chip
 * used to open is gone (owner, 2026-12-14). Split out beside `AgentTranscript` because
 * every host of the transcript draws the chip, so every host mounts this; it pins to the
 * nearest `.fb-shell`, which is the host's own. */
export function ProposalSheet({
  fb,
  onProposalEnacted,
}: {
  fb: FullBrain;
  onProposalEnacted?: (() => void) | undefined;
}): ReactNode {
  const open = fb.openProposal !== null;
  return (
    <aside className={`panel right proposal-sheet${open ? " open" : ""}`} aria-hidden={!open}>
      {fb.openProposal !== null && (
        <ProposalTree
          proposalId={fb.openProposal}
          onClose={() => fb.setOpenProposal(null)}
          onEnacted={() => onProposalEnacted?.()}
        />
      )}
    </aside>
  );
}

/** The divider above a turn the owner did not start: a plan step or a reminder going off. */
export function TurnDivider({ marker }: { marker: TurnMarker }): ReactNode {
  if ("talk_began" in marker) return <WatchTalkDivider began={marker.talk_began} />;
  if ("watch_woke" in marker) return <WatchWokeDivider marker={marker} />;
  if ("relay" in marker) return <RelayBubble marker={marker} />;
  if ("relay_reply" in marker) return <ReplyBubble marker={marker} />;
  if ("relay_question" in marker) return <QuestionBubble marker={marker} />;
  if ("relay_edit" in marker) return <EditBubble marker={marker} />;
  if ("future_task" in marker) return <FutureTaskDivider marker={marker} />;
  // Before "reminder": a hand change carries the reminder's words too.
  if ("reminder_change" in marker) return <ReminderChangedDivider marker={marker} />;
  return "reminder" in marker ? (
    <ReminderDivider marker={marker} />
  ) : (
    <PlanContinueDivider continuation={marker} />
  );
}

/** The hairline above the first thing said in each talk of a Watch chat, with when it began. */
export function WatchTalkDivider({ began }: { began: string }): ReactNode {
  return (
    <div className="fb-plan-continue fb-watch-talk">
      <span className="fb-plan-continue-lab">
        <span className="fb-plan-continue-mark" aria-hidden="true">
          <WatchIcon size={11} />
        </span>
        Talk on the watch · {clock(began, Date.now())}
      </span>
    </div>
  );
}

/** The hairline above the turn a widget watch's alert started (mock woken-turn.png): "Watch
 * woke Dave · N100DZ 4.1 nm from the pad", so the owner sees why Dave spoke unasked. */
export function WatchWokeDivider({ marker }: { marker: WatchWoke }): ReactNode {
  return (
    <div className="fb-plan-continue fb-watch-woke">
      <span className="fb-plan-continue-lab">
        Watch woke Dave · {marker.line || marker.watch_woke}
      </span>
    </div>
  );
}

/** The hairline above the turn a reminder started when it went off, so the owner sees when the
 * timer fired and why jerv spoke unasked (owner 2026-12-20). Amber, the reminder's color. */
export function ReminderDivider({ marker }: { marker: ReminderWentOff }): ReactNode {
  return (
    <div className="fb-plan-continue fb-reminder-off">
      <span className="fb-plan-continue-lab">
        <span className="fb-reminder-off-mark" aria-hidden="true">
          <ClockIcon size={11} />
        </span>
        Reminder went off · {clock(marker.fire_at, Date.now())}
        {marker.reminder ? <span className="fb-reminder-off-msg"> · {marker.reminder}</span> : null}
      </span>
    </div>
  );
}

/** The hairline above the turn that told jerv the owner moved or stopped a reminder by hand
 * (owner 2026-12-23: "a line to the chat (similar to plan task progression) that says it was
 * modified or deleted"). The reminder's amber, as *Reminder went off*. */
export function ReminderChangedDivider({ marker }: { marker: ReminderChanged }): ReactNode {
  const what =
    marker.reminder_change === "moved"
      ? `You moved a reminder · to ${clock(marker.fire_at, Date.now())}`
      : marker.left > 1
        ? `You stopped a repeating reminder · ${marker.left} left`
        : "You stopped a reminder";
  const more = (marker.changes ?? 1) - 1;
  return (
    <div className="fb-plan-continue fb-reminder-off fb-reminder-changed">
      <span className="fb-plan-continue-lab">
        <span className="fb-reminder-off-mark" aria-hidden="true">
          <ClockIcon size={11} />
        </span>
        {what}
        {marker.reminder ? <span className="fb-reminder-off-msg"> · {marker.reminder}</span> : null}
        {more > 0 ? <span className="fb-reminder-off-msg"> · and {more} more</span> : null}
      </span>
    </div>
  );
}

/** The hairline above the turn a future task started when it came due, the amber twin of
 * *Reminder went off* (FUTURE_TASKS_PLAN §8, mock F): amber rules and words, no glyph, so the
 * owner sees why jerv spoke unasked. */
export function FutureTaskDivider({ marker }: { marker: FutureTaskRan }): ReactNode {
  return (
    <div className="fb-plan-continue fb-reminder-off fb-future-task-ran">
      <span className="fb-plan-continue-lab">
        Future task ran · {clock(marker.fire_at, Date.now())}
        {marker.future_task ? (
          <span className="fb-reminder-off-msg"> · {marker.future_task}</span>
        ) : null}
      </span>
    </div>
  );
}

/** The hairline above a turn the approved plan started by itself after its pause between
 * steps. Without it a run of step answers stacked with no question between them, which read
 * as the agent replying to itself (owner 2026-12-17). Quiet on purpose: it marks the seam,
 * the bubble below carries the work. */
export function PlanContinueDivider({
  continuation,
}: {
  continuation: PlanContinuation;
}): ReactNode {
  const { step, of } = continuation;
  return (
    <div className="fb-plan-continue">
      <span className="fb-plan-continue-lab">
        <span className="fb-plan-continue-mark" aria-hidden="true">
          {"▶\uFE0E"}
        </span>
        Continuing plan · step {step} of {of}
      </span>
    </div>
  );
}

// The B-direction status line (docs/mocks/assistant-ai-status-*.html): a quiet
// pulsing dot and a label that shimmers steel while the agent is live, then
// settles; a Stopped auto-hides after a beat, errors stay put. A tool's
// label is held for TOOL_HOLD_MS so a fast call doesn't flash past unread.
export function AgentStatusLine({
  status,
  onInterrupt,
  onContinueNow,
}: {
  status: AgentStatus | null;
  /** Present only on the between-steps `waiting` status: the owner's override that stops the
   * armed plan continuation, surfaced as a Stop button right on the status line so the wait is
   * interruptible where it's shown (JERV_PLANNING_TOOL_PLAN.md). */
  onInterrupt?: (() => void) | undefined;
  /** Also on the `waiting` status: skip the rest of the window and fire the next step NOW, for
   * an owner actively watching who doesn't want to wait it out. */
  onContinueNow?: (() => void) | undefined;
}): ReactNode {
  // What's actually on screen. It tracks `status` except that a "tool" label is
  // pinned: when the tool finishes inside the window we keep showing it, falling
  // through to the live status only once the hold elapses. A new tool inside the
  // window swaps the label and re-arms the hold.
  const [shown, setShown] = useState<AgentStatus | null>(status);
  const holdUntil = useRef(0);
  const heldTool = useRef<string | null>(null);
  // Two elapsed timers run off the live status: the current phase (thinking / a
  // specific tool / answering) and the whole turn. Each keeps the key it was last
  // anchored on (`timedPhase` / `timedTurn`) and the wall-clock it started
  // (`phaseStartedAt` / `turnStartedAt`); both re-anchor in render the moment their key
  // changes (below). `now` ticks once a second to advance the displayed counts.
  const timedPhase = useRef<string | null>(null);
  const phaseStartedAt = useRef(0);
  const timedTurn = useRef<string | null>(null);
  const turnStartedAt = useRef(0);
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    const now = Date.now();
    if (status?.kind === "tool") {
      // Identify the tool by its rendered label; a different one re-arms the hold.
      const key = `${status.label}|${status.emphasis ?? ""}`;
      if (key !== heldTool.current) {
        heldTool.current = key;
        holdUntil.current = now + TOOL_HOLD_MS;
        setShown(status);
      }
      return;
    }
    // Not a tool: if the last tool is still inside its window, keep it up and
    // switch to the current status only once the window closes.
    if (heldTool.current !== null && now < holdUntil.current) {
      const t = setTimeout(() => {
        heldTool.current = null;
        setShown(status);
      }, holdUntil.current - now);
      return () => clearTimeout(t);
    }
    heldTool.current = null;
    setShown(status);
  }, [status]);

  const [doneHidden, setDoneHidden] = useState(false);
  // Reset on any kind change; a clean finish hides itself after a beat. Keying
  // on `kind` keeps the timer from re-arming when it fires (kind is unchanged).
  const kind = shown?.kind;
  useEffect(() => {
    setDoneHidden(false);
    if (kind !== "done") return;
    const t = setTimeout(() => setDoneHidden(true), 2600);
    return () => clearTimeout(t);
  }, [kind]);

  // Tick once a second while a live phase (thinking / a tool / answering) — or a model
  // load — is on screen so its elapsed count advances; idle otherwise (no timer while
  // settled).
  const ticking =
    shown?.kind === "thinking" ||
    shown?.kind === "tool" ||
    shown?.kind === "answering" ||
    shown?.kind === "loading";
  useEffect(() => {
    if (!ticking) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [ticking]);

  if (!shown || (shown.kind === "done" && doneHidden)) return null;
  // The between-steps plan countdown: a distinct, non-timed line (the countdown text is fed
  // in fresh each second by the surface's live plan state) with an inline Stop so the owner
  // can hold the auto-continuation from where it's announced.
  if (shown.kind === "waiting") {
    return (
      <output className="fb-status waiting">
        <span className="fb-status-mark" aria-hidden="true" />
        <span className="fb-status-lab">
          {shown.label}
          {shown.emphasis ? <span className="tool"> {shown.emphasis}</span> : null}
        </span>
        {onContinueNow ? (
          <button type="button" className="fb-status-go" onClick={onContinueNow}>
            Continue now
          </button>
        ) : null}
        {onInterrupt ? (
          <button type="button" className="fb-status-stop" onClick={onInterrupt}>
            Stop
          </button>
        ) : null}
      </output>
    );
  }
  // A model load: its own branch, because its clock is not the turn's. The timers below
  // anchor to a PHASE — and the phase this replaces may have been running for two minutes
  // when a mid-turn reload starts, which would open the line already counting. A load
  // carries the instant it began, from the box's own record, so the count is the load's.
  if (shown.kind === "loading") {
    const elapsed = formatElapsed(Math.max(0, now - (shown.sinceMs ?? now)));
    // Rounded, and only when there IS a figure: a gateway build that prints no parseable
    // progress leaves it null, and "0%" on a load that is halfway through reads as stuck.
    const pct = shown.percent == null ? null : Math.round(shown.percent * 100);
    return (
      <output className="fb-status live loading">
        <span className="fb-status-mark" aria-hidden="true" />
        <span className="fb-status-lab">
          {shown.label}
          {shown.emphasis ? <span className="tool"> {shown.emphasis}</span> : null}…
        </span>
        {/* aria-hidden for the same reason as the phase timer: a per-second announcement
            of a climbing percentage would make the live region unusable. The label beside
            it already says what is happening, and it is stable for the whole load. */}
        <span className="fb-status-time" aria-hidden="true">
          {pct === null ? elapsed : `${pct}% · ${elapsed}`}
        </span>
      </output>
    );
  }
  const live = shown.kind === "thinking" || shown.kind === "tool" || shown.kind === "answering";
  const cls = live ? "live" : shown.kind === "error" ? "err" : "done";
  // Anchor (or re-anchor) the turn timer whenever the turn changes — the moment a new
  // agent turn begins, its total restarts from zero. `turnKey` is steady across the
  // turn's phases so the total keeps climbing through them.
  const turnKey = shown.turnKey;
  if (turnKey !== undefined && turnKey !== timedTurn.current) {
    timedTurn.current = turnKey;
    // Read the clock fresh, not the (possibly stale) `now` state: after an idle gap the
    // ticker is stopped, so anchoring to `now` would make the fresh turn inherit the old
    // time and jump on the next tick. The elapsed below clamps to 0 until `now` catches up.
    turnStartedAt.current = Date.now();
  }
  // Anchor (or re-anchor) the phase timer to the live phase on screen — thinking, a
  // specific tool (keyed by its label so a new tool restarts it), or answering. The
  // turn is folded into the key so the same phase in a fresh turn still restarts.
  // Done in render so the very first frame already reads "0s"; an effect-set anchor
  // wouldn't force the extra re-render when the clock hasn't moved.
  const phaseKey = !live
    ? null
    : shown.kind === "tool"
      ? `${turnKey}|tool|${shown.label}|${shown.emphasis ?? ""}`
      : `${turnKey}|${shown.kind}`;
  if (phaseKey !== null && phaseKey !== timedPhase.current) {
    timedPhase.current = phaseKey;
    phaseStartedAt.current = Date.now();
  }
  // The turn's own start wins over the line's anchor: the anchor is only when this mount
  // first saw the turn, which is a fresh 0s every time the owner comes back to it.
  const turnAnchor = shown.turnStartedAt ?? turnStartedAt.current;
  const phaseElapsed = live ? Math.max(0, now - phaseStartedAt.current) : null;
  const turnElapsed = live && turnKey !== undefined ? Math.max(0, now - turnAnchor) : null;
  // The parenthesized phase time is only meaningful for a tool call — how long *this*
  // step has run against the turn total. Thinking (and answering) is the turn itself,
  // so it shows a single number: the total. Show the tool's own time next to the total
  // only once the turn has outrun the current phase — before that they'd read
  // identically. Sub-second slack absorbs the one-tick lag between the two anchors.
  const showTurn =
    shown.kind === "tool" &&
    turnElapsed !== null &&
    phaseElapsed !== null &&
    turnElapsed - phaseElapsed >= 1000;

  return (
    <output className={`fb-status ${cls}`}>
      <span className="fb-status-mark" aria-hidden="true" />
      <span className="fb-status-lab">
        {shown.label}
        {shown.emphasis ? <span className="tool"> {shown.emphasis}</span> : null}
        {live ? "…" : ""}
      </span>
      {phaseElapsed !== null ? (
        // aria-hidden: a per-second announcement would spam the status region.
        <span className="fb-status-time" aria-hidden="true">
          {shown.kind === "tool"
            ? showTurn && turnElapsed !== null
              ? `(${formatElapsed(phaseElapsed)}) ${formatElapsed(turnElapsed)}`
              : formatElapsed(phaseElapsed)
            : // Thinking / answering: just the running total (falls back to the phase
              // time when there's no turn identity, e.g. a hand-built status in tests).
              formatElapsed(turnElapsed ?? phaseElapsed)}
        </span>
      ) : null}
    </output>
  );
}

/** The turn's computations, positional with `[=n]`. Built from the STEPS, not from anything
 * the model wrote: a marker names a position and the popover's contents come from the
 * persisted call, so a marker can never assert a computation that did not happen
 * (SHOW_THE_WORKING_PLAN.md D3).
 *
 * Two numberings, told apart by the persisted view itself. A turn whose computations carry
 * `computation_index` was numbered by the backend, which handed the model each SUCCESSFUL
 * result's marker and gave a failed run none — so `[=n]` is the view stamped `n`. A turn
 * without it predates that (or ran where markers are not cited) and was numbered by the
 * model counting every `code_run` call, failed ones included; re-numbering it by success
 * now would shift every reopened marker after a failure onto the wrong working. */
function computations(message: TranscriptMessage): CalcTarget[] {
  const views = message.tools.flatMap((t) =>
    t.view && t.view.view === "code_run" ? [t.view] : [],
  );
  const indexed = views.filter((v) => typeof v.data.computation_index === "number");
  if (indexed.length === 0) return views.map((payload) => ({ payload }));
  const byIndex: CalcTarget[] = [];
  for (const payload of indexed)
    byIndex[(payload.data.computation_index as number) - 1] = { payload };
  // Dense by construction (the backend counts 1..N); a hole would be a bug, and `filter`
  // would silently shift every marker after it — so a hole stays a hole and resolves to
  // nothing, which renders no chip.
  return byIndex;
}

/** The question block a turn carries, or undefined. Pure, and the whole of the block's
 * lifecycle: it is LIVE only when it is the last message (see `openQuestions` for why
 * that, rather than a stop reason, is the test), and a frozen one reads its answers out
 * of the reply that settled it. */
function ask(
  message: TranscriptMessage,
  live: boolean,
  replyText: string | undefined,
  draft: Readonly<Record<string, string>>,
  onAnswer: (questionId: string, answer: string) => void,
):
  | {
      questions: readonly AskedQuestion[];
      live: boolean;
      readOnly: boolean;
      answers: Readonly<Record<string, string>>;
      sent: Readonly<Record<string, SentOutcome>> | null;
      onAnswer: (questionId: string, answer: string) => void;
    }
  | undefined {
  if (message.role !== "assistant" || message.streaming) return undefined;
  const { questions, answerable } = askStep(message);
  if (questions.length === 0) return undefined;
  return {
    questions,
    live,
    // A LIVE block whose step predates the id echo: shown, never tappable (§3b I9, R3f's
    // fourth review, finding 2). Only the live one — a frozen block offers nothing to tap
    // either way, and its rows read out of the reply turn's own text by question STRING,
    // which a deploy-window step carries exactly as the ledger does.
    readOnly: live && !answerable,
    answers: live ? draft : sentAnswers(questions, replyText ?? ""),
    // Not just the words — WHICH questions the reply actually answered. A frozen block
    // that assumes the set was answered tells the owner his open questions were settled,
    // and the agent's next turn re-asks them (R3f's second review, finding 1).
    sent: live ? null : sentOutcomes(questions, replyText ?? ""),
    onAnswer,
  };
}

const NO_LINKS: MessageLinks = { targets: [], backs: [], notes: [] };
const FLASH_MS = 1600;

/** The message menu's state for one chat: which message's menu is open, which message is being
 * edited in place, and the quote links between messages. */
function useMessageMenu(
  fb: FullBrain,
  chat: HTMLElement | null,
  on: boolean,
  rerun: boolean,
  readAloud: Props["readAloud"],
): {
  links: MessageLinks;
  jumpTo: (index: number, note?: string) => void;
  editing: { index: number; row: EditingRow } | null;
  popover: ReactNode;
} {
  const [menu, setMenu] = useState<MenuOpen | null>(null);
  const [editIndex, setEditIndex] = useState<number | null>(null);
  const chatId = fb.active?.id;
  // A menu or an editor belongs to the chat it opened in.
  // biome-ignore lint/correctness/useExhaustiveDependencies: the chat id is the trigger.
  useEffect(() => {
    setMenu(null);
    setEditIndex(null);
  }, [chatId]);
  const messagesRef = useRef(fb.messages);
  messagesRef.current = fb.messages;
  useMessageLongPress(
    on ? chat : null,
    useCallback((open: MenuOpen) => {
      const m = messagesRef.current[open.index];
      if (m && !m.streaming && m.text.trim() !== "") setMenu(open);
    }, []),
  );
  const prevLinks = useRef<MessageLinks | null>(null);
  const links = useMemo(() => {
    if (!on) return NO_LINKS;
    const next = steadyLinks(prevLinks.current, messageLinks(fb.messages));
    prevLinks.current = next;
    return next;
  }, [on, fb.messages]);
  const jumpTo = useCallback(
    (index: number, note?: string) => {
      const el =
        (note && chat?.querySelector<HTMLElement>(`[data-note="${CSS.escape(note)}"]`)) ||
        chat?.querySelector<HTMLElement>(`[data-msg="${index}"]`);
      if (!el) return;
      const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
      el.scrollIntoView({ block: "center", behavior: still ? "auto" : "smooth" });
      el.classList.add("msg-flash");
      setTimeout(() => el.classList.remove("msg-flash"), FLASH_MS);
    },
    [chat],
  );
  const close = useCallback(() => setMenu(null), []);
  const lastUser = fb.messages.findLastIndex((m) => m.role === "user");
  // The editor stays only while its message is still the latest of the owner's.
  const editing =
    editIndex !== null && editIndex === lastUser
      ? {
          index: editIndex,
          row: {
            midTurn: fb.busy,
            onCancel: () => setEditIndex(null),
            onSave: (text: string) => {
              const old = refsOf(fb.messages[editIndex] ?? { role: "user", text: "" }).body;
              setEditIndex(null);
              // Words that could not go (a turn started meanwhile, the chat not loaded yet) come
              // down to the composer rather than vanish with the editor.
              const sent = fb.busy ? fb.correctLast(old, text) : fb.editLast(text);
              void sent.then(
                (ok) => ok || fb.fillComposer(text),
                () => fb.fillComposer(text),
              );
            },
          },
        }
      : null;
  const m = menu ? fb.messages[menu.index] : undefined;
  let popover: ReactNode = null;
  if (menu && m && chat) {
    const i = menu.index;
    const mine = m.role === "user";
    const agent = fb.active?.agent ?? "";
    const name = mine
      ? "You"
      : agent === "curator"
        ? "Curator"
        : agent === "teacher"
          ? "Teacher"
          : "jerv";
    const when = ago(m.at);
    const inPlace = rerun && i === lastUser && (!fb.busy || fb.canMessageMidTurn);
    // A Coder chat's sandbox keeps its own conversation: nothing in it can be quoted or edited.
    const coder = agent === "coder";
    // What the owner wrote, without the worded refs a late note carries for the model. A ref
    // with no seq yet is found on the box by the stored words, so it keeps them.
    const words = refsOf(m).body;
    const refText = m.seq !== undefined ? words : m.text;
    popover = (
      <MessageMenu
        open={menu}
        chat={chat}
        mine={mine}
        who={when ? `${name} · ${when}` : name}
        text={words}
        canEdit={mine && !fb.helperRunning && !coder}
        canQuote={!coder}
        reading={readAloud ? readAloud.playing === fb.turnKey(i) : null}
        onRead={() => {
          readAloud?.onToggle(fb.turnKey(i), m.text, liveSeal(m));
          close();
        }}
        onQuote={() => {
          fb.addComposerRef({
            kind: "quote",
            role: m.role,
            text: refText,
            ...(m.seq !== undefined ? { seq: m.seq } : {}),
            ...(m.at !== undefined ? { at: m.at } : {}),
          });
          close();
          focusComposer();
        }}
        onEdit={() => {
          close();
          if (inPlace) {
            setEditIndex(i);
            return;
          }
          // An older message is corrected by a new one: its words come down to the composer to
          // fix, with a hook naming the message they correct.
          fb.addComposerRef({
            kind: "fix",
            role: "user",
            text: refText,
            ...(m.seq !== undefined ? { seq: m.seq } : {}),
            ...(m.at !== undefined ? { at: m.at } : {}),
          });
          fb.fillComposer(words);
          focusComposer();
        }}
        onSelect={() => {
          close();
          // After the box and its scrim are gone, or the press point finds them, not the word.
          const { bubble, ax, at } = menu;
          requestAnimationFrame(() => {
            const r = bubble.getBoundingClientRect();
            startSelecting(bubble, r.left + ax, r.top + at);
          });
        }}
        onClose={close}
      />
    );
  }
  return { links, jumpTo, editing, popover };
}

function focusComposer(): void {
  setTimeout(() => document.querySelector<HTMLTextAreaElement>(".composer-input")?.focus(), 40);
}

// The transcript row a bubble belongs to, set on its element so the chat's one long-press
// listener knows which message was held (`useMessageLongPress`).
const MsgIndexContext = createContext<number | undefined>(undefined);
// The pages any turn of the open chat read (`openedPages`), for the "not read in full" pill.
const OpenedPagesContext = createContext<ReadonlySet<string>>(new Set());
/** Where an owner message's quotes point: they draw inside the top of its own bubble, so the
 * quote reads as part of that message and not as a line hanging off the reply above it. */
const MsgRefsContext = createContext<{
  targets: readonly number[] | undefined;
  onJump: (index: number) => void;
} | null>(null);

function Bubble({
  message,
  onOpenNote,
  onOpenProposal,
  onProposalEnacted,
  onProposalOutcome,
  chatBusy,
  onOpenEntity,
  onStop,
  onOpenSession,
  chatId,
  onDeferredComplete,
  onPlanChanged,
  audio,
  readAloud,
  ask,
  noteDomainCode,
  whole,
  interrupted = false,
}: {
  message: TranscriptMessage;
  /** This piece of the turn ended where jerv read a mid-turn message (`splitAtNotes`), so a
   * bubble left with no prose of its own says so rather than standing blank. */
  interrupted?: boolean;
  /** The whole turn, when `message` is one piece of it (`splitAtNotes`): `[^n]` and `[=n]`
   * count across the turn, so a later piece's citations resolve against every step. */
  whole?: TranscriptMessage | undefined;
  onOpenNote?: ((noteId: string) => void) | undefined;
  onOpenProposal?: ((proposalId: string) => void) | undefined;
  /** Refresh the home stream after an inline enact wrote a note. */
  onProposalEnacted?: (() => void) | undefined;
  /** Send an inline enact's server-authored outcome back to the assistant; resolves
   * TRUE when the follow-up turn actually started, FALSE when it was dropped. */
  onProposalOutcome?: ((outcome: string) => Promise<boolean>) | undefined;
  /** A turn is streaming — the inline card disables Enact so its outcome isn't dropped. */
  chatBusy?: boolean | undefined;
  onOpenEntity?: ((entityId: string) => void) | undefined;
  /** Cascade-cancel the live turn (and its sub-agent fan) — the fan header Stop. */
  onStop?: (() => void) | undefined;
  /** Open a sub-agent child's own session by id (from the fan's row). */
  onOpenSession?: ((sessionId: string) => void) | undefined;
  /** This chat's id: its helpers' desk row reads the desk from its pad. */
  chatId?: string | undefined;
  /** A deferred tool call's task_status card finished — send the auto-resume turn. */
  onDeferredComplete?: ((resumeMessage: string) => void) | undefined;
  /** An in-card plan action fired — refresh the session list so the composer plan pill
   * and Chats badge (the out-of-card plan_status surfaces) update at once. */
  onPlanChanged?: (() => void) | undefined;
  /** Read-aloud control for this settled answer: `playing` = it's speaking now,
   * `autoPlay` = auto-play armed (third icon state); `onToggle` plays/pauses it,
   * `onToggleAuto` (long-press) flips auto-play. Absent = read-aloud off (no control,
   * labeled copy). */
  audio?: AudioControl | undefined;
  /** The raw read-aloud capability (keyed play/pause + story-by-story playback) for a card
   * that speaks its OWN text — the deep-research report's player — under a key distinct
   * from the turn's, so the two never collide. Absent = read-aloud off. */
  readAloud?: ReportReadAloud | undefined;
  /** This turn ended on an `ask_owner`: its question block, and how it is answered
   * (§3b I6). `live` means the set is still open — the controls fill LOCAL state and
   * nothing else; otherwise the owner already replied, `sent` says what that reply did to
   * each question, and `answers` carries the words it paired.
   * Absent on every turn that asked nothing, which is every turn outside a note thread. */
  ask?:
    | {
        questions: readonly AskedQuestion[];
        live: boolean;
        /** Shown, but with nothing to answer it WITH — a live block built from a step that
         * predates the id echo (`QuestionBlock`). */
        readOnly: boolean;
        answers: Readonly<Record<string, string>>;
        sent: Readonly<Record<string, SentOutcome>> | null;
        onAnswer: (questionId: string, answer: string) => void;
      }
    | undefined;
  /** The note's own domain, for the rule down turn 0's left edge. Null = no color. */
  noteDomainCode?: string | null | undefined;
}): ReactNode {
  const chatOpened = useContext(OpenedPagesContext);
  // The open computation popover, if any — one at a time per turn, because it is a glance
  // at one number rather than a panel you leave up.
  const [calc, setCalc] = useState<{ target: CalcTarget; anchor: () => Element | null } | null>(
    null,
  );
  // The inline tool mark last tapped: the Worked panel opens to its step(s). `nonce` makes a
  // second tap on the same mark land again (re-scroll, re-flash).
  const [markFocus, setMarkFocus] = useState<MarkFocus | null>(null);
  // The prose shows as it arrives; its new words fade in inside <Markdown> while it streams.
  const shownText = message.text;
  // Read before the early returns below, so a bubble that renders nothing while it streams
  // and something once it settles calls the same hooks on both renders.
  const shared = useContext(ShareModeContext);
  const msgIndex = useContext(MsgIndexContext);
  const quoted = useContext(MsgRefsContext);
  if (message.role === "user") {
    // A file shelved from the Artifacts tab rides this turn's row only so the shelf and jerv's
    // fold know when it arrived: it was never sent, so it is a quiet line above the bubble,
    // not a chip in it.
    // A task run's files came with the run, read only, so they read as brought from the task
    // in one strip (TASK_ATTACHMENTS_PLAN.md mock F), not as something the owner added.
    const shelvedFiles = (message.attachments ?? []).filter((a) => a.shelved && !a.from_task);
    const taskFiles = (message.attachments ?? []).filter((a) => a.shelved && a.from_task);
    const attachments = (message.attachments ?? []).filter((a) => !a.shelved);
    const shelvedLines =
      shelvedFiles.length > 0 || taskFiles.length > 0 ? (
        <div className="fb-shelved">
          {taskFiles.length > 0 && (
            <div className="fb-brought" aria-label="Brought from the task">
              <span className="fb-brought-head">Brought from the task</span>
              <span className="fb-brought-chips">
                {taskFiles.map((att) => (
                  <span key={att.id} className="fb-brought-chip">
                    {att.filename || "a file"}
                  </span>
                ))}
              </span>
            </div>
          )}
          {shelvedFiles.map((att) => (
            <p key={att.id} className="fb-shelved-line">
              You added <b>{att.filename || "a file"}</b> to Artifacts
            </p>
          ))}
        </div>
      ) : null;
    // Turn 0 of a note thread is the note itself, fenced as untrusted data for the model
    // (§3b I3). Rendered as the owner's own bubble it showed them ten lines of injection
    // guard attributed to them, above their own sentence. Strip the frame HERE and show
    // the note as what it is — frozen, labeled, ruled in its own domain's color — and
    // never by unfencing the message, which the model must keep seeing whole.
    // A RE-READING of the note, which is an event in the thread rather than something
    // the owner said. It used to persist the whole framed note again, so a corrected
    // note showed up twice in its own conversation — once as captured, once as re-read —
    // and the second copy said nothing his own reply had not.
    // AN ANSWERED QUESTION SET, which the turn text records as `Q: …\nA: …` pairs
    // (`clarify.owner_turn_text`) so the frozen block can read its answers back out
    // (`answersFromReply`). That is a STORAGE shape and it was rendered verbatim, so the
    // owner's own bubble re-printed the agent's question at him — directly under the
    // question card already showing it, with what he said buried inside the echo.
    //
    // The block above is the complete record of the pairs: it shows each question with
    // the answer he gave. So the pairs are ITS to render, and the bubble keeps only the
    // half the block has no row for — anything he typed BESIDE his answers. Rendering
    // the pairs here too is not a smaller version of the same bug, it is the same bug:
    // the first attempt at this printed each answer a second time, under the row that
    // already had it.
    // A late mid-turn note carries its correction as words (`midTurnText`): drawn as a hook,
    // where the chat can draw one.
    const hooked = quoted ? refsOf(message) : { refs: message.refs ?? [], body: message.text };
    const pairs = answersFromReply(message.text);
    const typed = pairs.length > 0 ? typedAside(message.text) : null;
    // A turn that was ONLY taps has nothing left for the bubble to say, and drops out
    // entirely — but only when it also carries no attachment. Returning early here would
    // skip the bubble below, and with it the `att-chips` a photo sent alongside his
    // answers rides in; losing his file to a rendering rule is not a tidier screen.
    if (typed === "" && attachments.length === 0 && !hooked.refs.length) return shelvedLines;
    // Matched WHOLE, never by prefix: this branch sees every user message in every
    // session, so `startsWith` turned any message of his that happened to open with the
    // marker into a channel event with the marker stripped — his words, wearing the
    // system's voice.
    if (message.text.trim() === REREAD_TURN) {
      return (
        <p className="fb-reread">
          <span>{message.text.trim().slice(REREAD_MARK.length).trim()}</span>
        </p>
      );
    }
    const framed = unframeNote(message.text);
    if (framed) {
      const color = noteDomainCode ? (DOMAIN_COLOR[noteDomainCode] ?? null) : null;
      return (
        <div
          className="fb-turn0"
          style={color ? ({ "--note-rule": color } as CSSProperties) : undefined}
        >
          <p className="fb-turn0-label">
            the note{framed.captured ? ` · captured ${framed.captured}` : ""}
          </p>
          <div className="fb-turn0-body">{framed.body}</div>
        </div>
      );
    }
    const bubble = (
      <div className="bubble me" data-msg={msgIndex}>
        {quoted && hooked.refs.length ? (
          <RefHooks refs={hooked.refs} targets={quoted.targets} onJump={quoted.onJump} inBubble />
        ) : null}
        {attachments.length > 0 && (
          <div className="att-chips">
            {attachments.map((att) => (
              <AttachmentChip key={att.id} att={att} />
            ))}
          </div>
        )}
        {/* `typed` is the aside from an answered set (the block renders the pairs); null
            means this turn carried no pairs at all, so the text is his whole message. */}
        {typed === null ? hooked.body : typed}
        {message.lateNote && <LateNoteLine />}
      </div>
    );
    return shelvedLines ? (
      <>
        {shelvedLines}
        {bubble}
      </>
    ) : (
      bubble
    );
  }
  // In-flight image generations with a live preview — they keep the bubble visible
  // (below) and render the sharpening preview + Stop ahead of any answer text.
  // Any in-flight image render shows the live surface — from the moment the tool is
  // called (a "preparing" placeholder during model load) through sampling and the
  // final decode, until its result lands.
  const livePreviews = message.tools.filter(
    (t) => IMAGE_TOOL_NAMES.has(t.name) && t.ok === undefined,
  );
  // In-flight non-image tools that stream a phase label (analyze_video): a live status
  // line shows the phase ("Extracting frames…", "Analyzing frame 12/30") until the
  // result lands and the tool's final view replaces it.
  // A music render shows its tracker from the call on, before any step arrives (the model
  // load and planner report none), but only while streaming: a stopped or reopened turn whose
  // call never settled keeps its last progress, and must not tick or offer Stop forever.
  const liveStatuses = message.tools.filter(
    (t) =>
      !IMAGE_TOOL_NAMES.has(t.name) &&
      t.ok === undefined &&
      (MUSIC_TOOL_NAMES.has(t.name) ? message.streaming : Boolean(t.progress?.label)),
  );
  // A live sub-agent fan attaches to its spawn_subagent call; the bubble must stay up
  // to host it (computed here so the streaming guard below can honor it too).
  const hasLiveFan = message.tools.some((t) => t.fan);
  // An earlier piece of a turn split at the owner's notes is settled, but its helpers run
  // as long as the turn does.
  const turn = whole ?? message;
  // The rich live accordion shows only WHILE the turn streams. On settle it gives way
  // to the persisted `subagent_synthesis` roster card (the same surface a reopen shows),
  // so live-finished and reloaded look identical — one consistent research surface.
  const liveFanActive = hasLiveFan && turn.streaming;
  // While the turn is still streaming, hold the whole bubble until the answer
  // text begins — tool calls alone shouldn't pop an empty Worked block ahead of
  // any prose. EXCEPT a reasoning model (show the live "Thinking…" disclosure), a
  // running image render (show its live preview), or a live sub-agent fan (its
  // accordion IS the surface — without this exception a non-reasoning model, which
  // streams neither answer nor reasoning during the spawn, would show nothing for the
  // whole fan run). The status line above the omnibox still carries "what it's doing".
  if (
    message.streaming &&
    !message.text &&
    !message.reasoning &&
    livePreviews.length === 0 &&
    liveStatuses.length === 0 &&
    !hasLiveFan &&
    // A loop stop is told on the turn even before any answer.
    !message.loops &&
    // The piece after an owner's note shows its steps at once: the turn's words are above
    // the note, so these steps are what jerv is doing about it.
    !(whole !== undefined && whole !== message && message.tools.length > 0)
  ) {
    return null;
  }
  // A settled turn with nothing to show (no text, tools, views, or reasoning)
  // renders nothing — the status line above the composer carries residual state.
  if (
    !message.text &&
    message.tools.length === 0 &&
    message.views.length === 0 &&
    !message.reasoning &&
    !message.loops &&
    message.stopReason !== "repetition" &&
    !stopNote(message.stopReason)
  ) {
    return null;
  }
  // `[^n]` in the answer maps to the n-th source the turn surfaced, flattened across
  // this turn's tools in order. A note source taps open its card; an entity taps open
  // the entity (a graph answer — read_entity/find_entity/relate — is citable too, not
  // just notes); a web source (jerv) renders as a favicon that opens the page (handled
  // in Markdown). Within a tool, notes precede web precede entities, so a note-only
  // turn keeps its original numbering.
  const opened = new Set([...chatOpened, ...openedPages(turn.tools)]);
  const citeTargets: CiteTarget[] = turn.tools.flatMap((t) => [
    ...(t.sources ?? []).map((s): CiteTarget => ({ kind: "note", noteId: s.noteId })),
    ...(t.webSources ?? []).map(
      (w): CiteTarget => ({
        kind: "web",
        url: w.url,
        title: w.title,
        // Only a row that says it was not read: one stored before the flag claims nothing.
        unopened: w.read === false && !opened.has(pageKey(w.url)),
      }),
    ),
    ...(t.entities ?? []).map((e): CiteTarget => ({ kind: "entity", entityId: e.entity_id })),
  ]);
  const calcTargets = computations(turn);
  // Where the model stopped to use a tool, the answer says so (inline-tool-marks.html). Only
  // offsets inside the text revealed so far: a mark never runs ahead of the paced prose.
  // One parse of the text for every tool's spot (`markSpots`), not one per tool.
  const spot = markSpots(shownText);
  const markGroups = toolMarks(message.tools, shownText.length, spot, message.streaming);
  const markNodes = (base: number, length: number) =>
    markGroups
      .filter((g) => g.offset > base && g.offset <= base + length)
      .map((g) => ({
        at: g.offset - base,
        node: (
          <ToolMark
            group={g}
            on={markFocus?.key === g.key}
            onTap={() =>
              setMarkFocus((cur) => ({ key: g.key, ids: g.ids, nonce: (cur?.nonce ?? 0) + 1 }))
            }
          />
        ),
      }));
  const onCite =
    onOpenNote || onOpenEntity
      ? (n: number) => {
          const target = citeTargets[n - 1];
          if (target?.kind === "note") onOpenNote?.(target.noteId);
          else if (target?.kind === "entity") onOpenEntity?.(target.entityId);
        }
      : undefined;
  // Entities the turn resolved, deduped. Those whose name appears in the answer
  // are linkified inline (Markdown). The rest aren't chipped under the prose —
  // they stay reachable as tappable links inside the Worked step that surfaced
  // them, so an oblique reference ("your wife") never spawns a loose pill.
  const entities = [
    ...new Map(turn.tools.flatMap((t) => t.entities ?? []).map((e) => [e.entity_id, e])).values(),
  ];

  // A proposal the turn staged — surfaced in the answer itself (not buried in the
  // Worked drop-down) so reviewing it is a single tap on the response. Inline-able kinds
  // render the interactive card (approve/decline/correct + one Enact that returns its
  // outcome to the assistant); the rest keep the navigational chip to the panel.
  //
  // EVERY proposal the turn staged, not the first: on the box a turn staged two address
  // corrections, the bubble drew one card ("1 of 1"), and the second sat unseen in
  // `staged` while the agent re-staged a duplicate of it.
  const staged = [
    ...new Map(
      message.tools.flatMap((t): [string, ProposalRef][] =>
        t.proposal ? [[t.proposal.proposal_id, t.proposal]] : [],
      ),
    ).values(),
  ];
  // A shared chat's reader can't open or enact the owner's proposals, so their cards stay off.
  const stagedAffordance =
    staged.length > 0 && !shared
      ? staged.map((p) =>
          INLINE_KINDS.has(p.kind) ? (
            <InlineProposal
              key={p.proposal_id}
              proposalId={p.proposal_id}
              onOutcome={(outcome) => onProposalOutcome?.(outcome) ?? Promise.resolve(false)}
              onEnacted={onProposalEnacted}
              chatBusy={chatBusy}
            />
          ) : (
            <ProposalChip key={p.proposal_id} proposal={p} onOpen={onOpenProposal} />
          ),
        )
      : null;

  // Carry each image tool's last live preview to its generated_image view (1:1, in
  // call order) so the view holds it as a placeholder until the full-res image loads —
  // no blank gap on settle. Live-only: a reopened transcript has no preview to carry.
  const imagePreviews = message.tools
    .filter((t) => IMAGE_TOOL_NAMES.has(t.name))
    .map((t) => t.preview);
  let nextImagePreview = 0;
  // The live `subagent_*` fan is the surface WHILE the turn streams; the persisted
  // `subagent_synthesis` view takes over on settle (and on reopen). Suppress the view
  // only while the live fan is actually showing, so the two never stack — then let the
  // view through once the fan stands down.
  const viewsToRender = dropUnshownChats(message.views)
    .filter((v) => !(liveFanActive && v.view === "subagent_synthesis"))
    // A step view renders in its own step, never here — see STEP_VIEWS.
    .filter((v) => !STEP_VIEWS.has(v.view))
    // A plan never shows in the chat: a draft opens the plan pop-up for approval and a working
    // plan lives behind the composer pill (owner, 2026-12-15: "the component that is inline
    // with the chat should probably just go away").
    .filter((v) => v.view !== "plan_card")
    .filter((v) => !isShelfOnly(v))
    .map((v) => {
      if (v.view !== "generated_image") return v;
      const preview = imagePreviews[nextImagePreview++];
      return preview ? { ...v, data: { ...v.data, placeholder_data_uri: preview } } : v;
    });

  // The live sub-agent fan blocks (one per spawn step), shown only while streaming —
  // computed once so BOTH the normal and the image-split render paths show them (an
  // image+research turn used to drop the fan when it took the image-split early return).
  // A Coder task call's fan stays after the turn and on reopen: its subagents are OpenCode
  // sessions in the sandbox, so no roster card or session of their own replaces it.
  // Over the whole turn: the lanes sit in the piece that started them, and a desk write
  // after the owner's note must still refresh their Desk.
  const deskMoved = turn.tools.filter((t) => DESK_TOOLS.has(t.name) && t.ok !== undefined).length;
  const fanBlocks = message.tools
    .filter((t) => t.fan && (liveFanActive || t.name.startsWith("coder.")))
    .map(
      (t) =>
        t.fan &&
        // Helpers running beside jerv (their spawn already returned) show as lanes, so
        // jerv's own stream stays the thing to read (JERV_HELPERS_PLAN H2).
        (isCrewFan(t) ? (
          <HelperLanes
            key={t.id}
            fan={t.fan}
            anchor={lanesAnchor(t.id)}
            running={turn.streaming}
            onStop={onStop}
            onOpen={onOpenSession}
            chatId={chatId}
            deskMoved={deskMoved}
          />
        ) : (
          <SubagentFan
            key={t.id}
            fan={t.fan}
            running={turn.streaming}
            onStop={onStop}
            // A Coder task call's children are OpenCode sessions inside the sandbox, not
            // jerv sessions: there is nothing here to open.
            onOpen={t.name.startsWith("coder.") ? undefined : onOpenSession}
          />
        )),
    );
  // A deep_research turn owns BOTH the phase checklist and the fan it spawns: nest the fan
  // inside the active stage's slot (DeepResearchProgress) instead of dropping it below the
  // bubble, so the roster reads as part of the stage that's spending the budget. Other spawn
  // turns (no deep-research-family tool) keep the fan as its own block under the answer.
  // `deep_produce` is the same engine/pipeline as `deep_research` (DEEP_PRODUCE_PLAN.md), so
  // it drives the identical streaming timeline. `news_briefing` sends the briefing engine's own
  // Gather/Read/Write phases, which the same timeline already draws.
  const isDeepResearchProgress = (name: string) =>
    name === "deep_research" || name === "deep_produce" || name === "news_briefing";
  const nestFanInDr =
    fanBlocks.length > 0 && liveStatuses.some((t) => isDeepResearchProgress(t.name));
  const standaloneFanBlocks = nestFanInDr ? null : fanBlocks;

  // The answer side: the prose cut where its tools ran, each tool's card (a live image
  // preview, a phase status, a finished view) set at its own call's point (`answerRuns`).
  const callIndex = new Map(message.tools.map((t, i) => [t.id, i]));
  const callOffset = (id: string | undefined) =>
    id === undefined ? undefined : message.tools[callIndex.get(id) ?? -1]?.textOffset;
  const callOrder = (id: string | undefined) => callIndex.get(id ?? "") ?? Number.POSITIVE_INFINITY;
  // Keyed by call, not list position: a view that joins mid-list (the synthesis roster once
  // the live fan stands down) must not remount the cards after it, an audio player mid-play.
  const viewKeys = new Map<string, number>();
  const viewKey = (v: ViewPayload, i: number) => {
    const base = v.tool_call_id ? `v-${v.tool_call_id}-${v.view}` : `v-${i}`;
    const n = viewKeys.get(base) ?? 0;
    viewKeys.set(base, n + 1);
    return n === 0 ? base : `${base}-${n}`;
  };
  const anchored: Anchored<AnswerItem>[] = [
    ...livePreviews.map((t) => ({
      at: t.textOffset,
      order: callOrder(t.id),
      item: { kind: "preview" as const, key: `p-${t.id}`, tool: t },
    })),
    ...liveStatuses.map((t) => ({
      at: t.textOffset,
      order: callOrder(t.id),
      item: { kind: "status" as const, key: `s-${t.id}`, tool: t },
    })),
    // While helpers run, where jerv started them holds a marker pointing to their lanes
    // below; on settle the roster view takes the same spot.
    ...(liveFanActive && !nestFanInDr ? message.tools.filter(isCrewFan) : []).map((t) => ({
      at: t.textOffset,
      order: callOrder(t.id),
      item: { kind: "crew" as const, key: `c-${t.id}`, tool: t },
    })),
    ...viewsToRender.map((v, i) => ({
      at: callOffset(v.tool_call_id),
      order: callOrder(v.tool_call_id),
      item: { kind: "view" as const, key: viewKey(v, i), payload: v },
    })),
  ];
  const runs = answerRuns(shownText, anchored, spot);
  // The answer is being written only while nothing has started after its last words: a call
  // being written or made, or reasoning, means the model has moved on, and the line of runway
  // the live text keeps under it read as a blank band over the foot until the next words.
  const answerGrowing =
    message.streaming &&
    !message.thinking &&
    !message.draftCall &&
    !message.tools.some((t) => t.textOffset === message.text.length);
  const calcMarkers = (shownText.match(/\[=\d+\]/g) ?? []).length;
  const renderRun = (r: AnswerRun<AnswerItem>, i: number) => {
    if (r.kind === "text") {
      return (
        <Markdown
          key={`t-${r.base}`}
          text={r.text}
          onCite={onCite}
          cites={citeTargets}
          entities={entities}
          onEntity={onOpenEntity}
          calcs={calcTargets}
          onCalc={(n, el) => {
            const target = calcTargets[n - 1];
            if (!target) return;
            // Re-found by its number inside its own bubble on every placement, so a re-render
            // that replaces the marker node does not strand the panel; the tapped node is the
            // fallback while it is still in the page.
            const bubble = el.closest(".bubble");
            setCalc({
              target,
              anchor: () =>
                bubble?.querySelector(`[data-calc="${n}"]`) ?? (el.isConnected ? el : null),
            });
          }}
          // Only while nothing has landed after it: text written later starts a run of its own
          // past the card, so prose above a card is done, and a live runway there was a blank
          // line over the card.
          streaming={message.streaming && i === runs.length - 1}
          growing={answerGrowing && i === runs.length - 1}
          calcMarkers={calcMarkers}
          marks={markNodes(r.base, r.text.length)}
        />
      );
    }
    const it = r.item;
    if (it.kind === "preview") return <GeneratingPreview key={it.key} tool={it.tool} />;
    if (it.kind === "crew")
      return it.tool.fan ? (
        <HelperStartMarker key={it.key} fan={it.tool.fan} callId={it.tool.id} />
      ) : null;
    if (it.kind === "status") {
      return isDeepResearchProgress(it.tool.name) ? (
        <DeepResearchProgress
          key={it.key}
          tool={it.tool}
          fan={nestFanInDr ? fanBlocks : undefined}
        />
      ) : MUSIC_TOOL_NAMES.has(it.tool.name) ? (
        <MusicComposeStatus key={it.key} tool={it.tool} />
      ) : (
        <LiveToolStatus key={it.key} tool={it.tool} />
      );
    }
    return (
      <ToolView
        key={it.key}
        payload={it.payload}
        onOpenSession={onOpenSession}
        onDeferredComplete={onDeferredComplete}
        onPlanChanged={onPlanChanged}
        readAloud={readAloud}
      />
    );
  };
  // A picture stands as its own chat message (a frameless media bubble), so a turn with
  // images reads preamble, image, more prose, image… rather than one bubble with pictures
  // in it. Everything else rides the prose bubble it falls in.
  const isMedia = (r: AnswerRun<AnswerItem>) =>
    r.kind === "item" &&
    (r.item.kind === "preview" ||
      (r.item.kind === "view" && r.item.payload.view === "generated_image"));
  const hasMedia = runs.some(isMedia);

  // A turn answered from the model's own knowledge with no retrieval carries a calm
  // neutral provenance chip.
  const generalKnowledge = message.generalKnowledge === true;
  // A round the router stopped for looping is a failure the owner is told about on the turn
  // itself (owner, 2026-12-15), whether the retry recovered it or the turn ended on it.
  const loopNote =
    (message.loops ?? 0) > 0 || message.stopReason === "repetition" ? (
      <LoopNote
        cutOff={message.loopCause === "cut_off"}
        gaveUp={message.stopReason === "repetition" || message.loopGaveUp === true}
        again={(message.loops ?? 0) > 1}
        retrying={message.streaming && message.stopReason === undefined}
      />
    ) : null;
  // Any other failure the turn ended on is told on the turn too, so a reopened turn that broke
  // off doesn't read as a finished one.
  const failed = message.streaming || loopNote ? null : stopNote(message.stopReason);
  const stopLine = failed ? <StopNote text={failed} /> : null;

  // A settled spawn turn whose fan was interrupted before it produced a roster (a Stop,
  // a dropped connection, a timeout: the spawn step persisted failed with no
  // subagent_synthesis view). Without a note the bubble is just a foot strip — no answer,
  // no roster — reading as blank. Show a calm "interrupted" line so the turn is coherent
  // on reopen; the sub-agents that were minted are reachable from the chats panel.
  const interruptedSpawn =
    !message.streaming &&
    message.tools.some((t) => t.name === "spawn_subagent" && t.ok === false) &&
    !message.views.some((v) => v.view === "subagent_synthesis");

  // The answer leads the bubble; the model's reasoning trace and tool steps share a
  // single disclosure line at the foot ("Thinking · Worked"), each expanding in place
  // (docs/archive/research/brain-tooluse-ux/A-disclosure-patterns.md). While thinking — before
  // any answer — the bubble is just that line with the trace open and auto-following.
  // An answer also gets copy and play pinned to the right of that line, so the foot strip
  // shows on every turn with words in it even with no reasoning or tools.
  // Copy and play show as soon as the answer has words, not only once it settles: the owner
  // copies or starts listening to a long turn while it is still being written (owner,
  // 2027-01-01). Copy takes what is written so far; play follows the stream from there.
  const hasAnswer = message.text.trim() !== "";
  // The tool call the model is writing now, shown as it grows (`tool_call_delta`) at the
  // end of the thinking trace: a long argument is minutes of decoding that otherwise showed as
  // nothing at all, and it is the model's working, not its reply.
  const draft = message.streaming ? message.draftCall : undefined;
  // A live turn with nothing above its foot yet (only reasoning or tool steps so far) holds
  // ghost lines where the answer will land, so the bubble never reads as a bare empty
  // frame — once a thinking phase ends the foot says "Thought for …" and, without this line,
  // the bubble showed only a rule over that chip until the first token.
  const answerPending =
    message.streaming && runs.length === 0 && !(message.plan && message.plan.length > 0);
  // A settled turn whose only output was a plan: the plan itself lives in the pop-up, never
  // inline, so the bubble said nothing above its foot. A quiet line names what the turn did
  // instead of leaving an empty frame (owner, 2026-12-18).
  // Only a `plan` call that saved one counts: `plan` with no tasks or template reads the plan
  // back, `update_task` ticks a task, and a plan step's own turn writes nothing new, yet each
  // returns the same `plan_card` view.
  const planWrites = new Set(
    message.tools
      .filter(
        (t) =>
          t.name === "plan" &&
          t.ok !== false &&
          (t.args === undefined || t.args.tasks != null || t.args.template != null),
      )
      .map((t) => t.id),
  );
  const wrotePlan =
    !message.streaming &&
    runs.length === 0 &&
    !(message.continuation && "step" in message.continuation) &&
    message.views.some((v) => v.view === "plan_card" && planWrites.has(v.tool_call_id ?? ""));
  // A turn that only kept things on the shelf would otherwise settle to an empty bubble.
  const savedQuietly = !message.streaming && runs.length === 0 && message.views.some(isShelfOnly);
  const activityLine =
    message.reasoning || draft || message.tools.length > 0 || hasAnswer ? (
      <ActivityLine
        reasoning={message.reasoning}
        draft={draft}
        thinking={message.thinking}
        streaming={message.streaming}
        answerLength={message.text.length}
        answerPending={answerPending}
        tools={message.tools}
        turnMs={message.streaming ? undefined : message.elapsedMs}
        copyText={hasAnswer ? stripModelCitations(message.text) : ""}
        audio={hasAnswer ? audio : undefined}
        onOpenNote={onOpenNote}
        onOpenEntity={onOpenEntity}
        focus={markFocus}
        onWorkShown={(shown) => {
          if (!shown) setMarkFocus((cur) => (cur ? { ...cur, key: "" } : cur));
        }}
      />
    ) : null;

  // A self-contained analysis card (video_analysis / task_status) is full-bleed and brings
  // its own frame, so — like an image turn — it stands as its own frameless media bubble,
  // flush in the conversation. The turn's "Thinking / Worked" foot is tucked INSIDE that
  // frame (`.fb-analysis-card` wraps the card + foot as one unit) so the whole analysis reads
  // as a SINGLE component, not a card with a separate disclosure box floating beneath it. The
  // turn's prose and any OTHER reply views/affordances still ride their own normal bubbles.
  const analysisViews = viewsToRender.filter((v) => ANALYSIS_VIEWS.has(v.view));
  if (analysisViews.length > 0 && !hasMedia) {
    const otherViews = viewsToRender.filter((v) => !ANALYSIS_VIEWS.has(v.view));
    const lastAnalysis = analysisViews.length - 1;
    const hasOtherReply =
      otherViews.length > 0 ||
      stagedAffordance !== null ||
      interruptedSpawn ||
      generalKnowledge ||
      loopNote !== null;
    return (
      <>
        {message.text.trim() !== "" && (
          <div className="bubble ai" data-msg={msgIndex}>
            <Markdown
              text={shownText}
              onCite={onCite}
              cites={citeTargets}
              entities={entities}
              onEntity={onOpenEntity}
              streaming={message.streaming}
              growing={answerGrowing}
              marks={markNodes(0, shownText.length)}
            />
          </div>
        )}
        {analysisViews.map((v, i) => (
          // biome-ignore lint/suspicious/noArrayIndexKey: views append in order
          <div className="bubble ai bubble-media" key={`av-${i}`}>
            <div className="fb-analysis-card">
              <ToolView
                payload={v}
                onOpenSession={onOpenSession}
                onDeferredComplete={onDeferredComplete}
                onPlanChanged={onPlanChanged}
              />
              {/* The "Thinking / Worked" foot lives inside the (last) card's frame — one
                  unified component instead of a separate box below it. */}
              {i === lastAnalysis && activityLine}
            </div>
          </div>
        ))}
        {hasOtherReply && (
          <div className="bubble ai" data-msg={msgIndex}>
            {otherViews.map((v, i) => (
              <ToolView
                // biome-ignore lint/suspicious/noArrayIndexKey: views append in order
                key={i}
                payload={v}
                onOpenSession={onOpenSession}
                onDeferredComplete={onDeferredComplete}
                onPlanChanged={onPlanChanged}
              />
            ))}
            {stagedAffordance}
            {interruptedSpawn && <InterruptedSubagentsNote />}
            {generalKnowledge && <GeneralKnowledgeNote />}
            {loopNote}
            {stopLine}
          </div>
        )}
        {standaloneFanBlocks}
      </>
    );
  }

  // The live sub-agent fan renders as its own bordered block below the answer bubble
  // (the accordion reads the parent turn's `subagent_*` events folded onto the spawn
  // call) ONLY while the turn streams (`fanBlocks`, computed above). On settle it stands
  // down and the persisted `subagent_synthesis` roster card (rendered with the answer's
  // views) takes its place — so a finished fan looks the same live as it does on reopen.
  // The block sits directly under the turn it belongs to, but OUTSIDE the bubble — the
  // same placement the sub-agent fan takes, and for the same reason: it is its OWN
  // object, not part of the answer's prose. It is interactive where the bubble is read,
  // it freezes on its own, and drawing an amber-ruled block inside the bubble's own
  // border would be a frame inside a frame. Width is NOT the reason (R3f's review,
  // finding 3): `.fb-shell .bubble.ai` is already `max-width: 100%` — the 80% cap is on
  // the owner's own bubble. Only this render path carries the block; the image-split and
  // analysis-card paths belong to tools a note conversation's tool set does not hold, so
  // a question can never land in one.
  const questionBlock = ask ? (
    <QuestionBlock
      questions={ask.questions}
      answers={ask.answers}
      onAnswer={ask.onAnswer}
      sent={ask.sent}
      readOnly={ask.readOnly}
    />
  ) : null;

  // The prose bubbles and media bubbles in answer order; the turn's foot (proposals, notes,
  // the Thinking / Worked line) closes the last prose bubble, or one of its own after a
  // closing picture. The structure is the same with or without pictures, so the first image
  // to land doesn't remount the cards already on screen.
  const groups: (
    | { media: true; key: string; node: ReactNode }
    | { media: false; nodes: ReactNode[] }
  )[] =
    message.plan && message.plan.length > 0
      ? [{ media: false, nodes: [<CoderPlanCard key="plan" entries={message.plan} />] }]
      : [];
  runs.forEach((r, i) => {
    const node = renderRun(r, i);
    const open = groups.at(-1);
    if (isMedia(r)) groups.push({ media: true, key: r.kind === "item" ? r.item.key : "", node });
    else if (open && !open.media) open.nodes.push(node);
    else groups.push({ media: false, nodes: [node] });
  });
  // A turn that used Jerv's browser carries the way onto it, so signing in to the page it
  // opened is one tap from the answer (owner, 2026-12-19).
  const usedDesktop = !shared && message.tools.some((t) => t.name === "desktop");
  const foot = (
    <>
      {usedDesktop && <TakeControlButton />}
      {stagedAffordance}
      {interruptedSpawn && <InterruptedSubagentsNote />}
      {generalKnowledge && <GeneralKnowledgeNote />}
      {loopNote}
      {stopLine}
      {activityLine}
    </>
  );
  // The foot needs a prose bubble to close: a turn that is still only thinking, or one
  // that ends on a picture, gets one of its own — as a group, so a thinking-only bubble keeps
  // its key when prose fills it and the open disclosure isn't remounted shut. (When a picture
  // lands the foot moves to the bubble after it, and remounts there, as it always did.)
  const last = groups.at(-1);
  // A piece the owner's mid-turn message cut while jerv was still thinking holds no words
  // after its last picture (or none at all): an empty frame over the foot read as a blank
  // reply (owner, 2026-12-22).
  const interruptedLine = (
    <p className="fb-answer-pending" key="interrupted">
      Interrupted
    </p>
  );
  const hasFoot =
    usedDesktop ||
    stagedAffordance !== null ||
    interruptedSpawn ||
    generalKnowledge ||
    loopNote !== null ||
    activityLine !== null;
  if (last === undefined) {
    groups.push({
      media: false,
      nodes: answerPending
        ? [
            // Ghost lines where the answer will land, a slow sweep crossing them (owner's
            // pick C of `docs/mocks/thinking-placeholder/`): a static word read as stalled.
            // The word stays in the node, clipped from view, so a screen reader reading it finds it.
            <output className="fb-ghost" key="pending">
              <span className="fb-ghost-bar" aria-hidden="true" />
              <span className="fb-ghost-bar" aria-hidden="true" />
              <span className="fb-ghost-bar" aria-hidden="true" />
              <span className="fb-ghost-label">Thinking…</span>
            </output>,
          ]
        : wrotePlan
          ? [
              <p className="fb-answer-pending" key="wrote-plan">
                Wrote a plan
              </p>,
            ]
          : savedQuietly
            ? [
                <p className="fb-answer-pending" key="saved-quietly">
                  Saved to Artifacts
                </p>,
              ]
            : interrupted
              ? [interruptedLine]
              : [],
    });
  } else if (last.media && hasFoot)
    groups.push({ media: false, nodes: interrupted ? [interruptedLine] : [] });
  return (
    <>
      {calc && (
        <ComputationPopover
          target={calc.target}
          anchor={calc.anchor}
          onClose={() => setCalc(null)}
        />
      )}
      {groups.map((g, i) =>
        g.media ? (
          <div className="bubble ai bubble-media" key={g.key}>
            {g.node}
          </div>
        ) : (
          // biome-ignore lint/suspicious/noArrayIndexKey: bubbles append in answer order
          <div className="bubble ai" key={`b-${i}`} data-msg={msgIndex}>
            {g.nodes}
            {i === groups.length - 1 && foot}
          </div>
        ),
      )}
      {questionBlock}
      {standaloneFanBlocks}
    </>
  );
}

// The common JSON string escapes, undone so markup or prose in an argument reads as written.
function unescapeJsonText(raw: string): string {
  return raw.replace(/\\(["\\/nrt])/g, (_, c: string) =>
    c === "n" ? "\n" : c === "t" ? "\t" : c === "r" ? "" : c,
  );
}

// The tool call the model is writing, live, at the end of the thinking trace: which tool, how
// long its arguments have grown, and their last few lines, under a line for each call of the
// round already written. Gone once the call is whole (its
// step joins the trace where it was called) or the turn settles.
function DraftTrace({ draft }: { draft: DraftCall }): ReactNode {
  // The server sends the argument in quarter-second slices, which landed as four jumps a
  // second against the token-by-token flow of the reasoning above it (owner, 2026-12-18). Each
  // slice's words fade in, rippling across the slice, like every other streamed text.
  let raw = draft.tail;
  // Never stop mid-escape, or a `\n` about to land flashes as a bare backslash.
  if (/(^|[^\\])(\\\\)*\\$/.test(raw)) raw = raw.slice(0, -1);
  // The whole kept tail, not a sliding cut: the window scrolls through it, and a front that
  // moved on every chunk rewrapped every line in view.
  const preview = unescapeJsonText(raw);
  // The tail is its own four-line window inside the trace, kept on its newest line, so a
  // long argument doesn't push the reasoning out of view (owner, 2026-12-15).
  const tail = useRef<HTMLSpanElement>(null);
  // The kept tail's front is trimmed as it grows, so the fade counts the argument's characters,
  // as shown: escapes undone are fewer characters than the raw count.
  useStreamFade(tail, true, preview, {
    total: draft.typed - draft.tail.length + preview.length,
    fadeMs: TOOL_FADE_MS,
  });
  // Eased to its newest line on every slice rather than snapped (footFollow.ts).
  const noText = useRef<HTMLElement | null>(null);
  useFootFollow(tail, noText, true, preview);
  return (
    <>
      {draft.written?.map((call, i) => (
        // biome-ignore lint/suspicious/noArrayIndexKey: a round's calls append in order
        <span className="fb-think-tool" key={i}>
          <span className="fb-think-mark" aria-hidden="true">
            ·
          </span>
          <span className="fb-think-name">Wrote {call.name || "a tool call"}</span>
          <span className="fb-think-arg">{charCount(call.chars)}</span>
        </span>
      ))}
      <span className="fb-think-tool live">
        <span className="fb-think-mark" aria-hidden="true">
          ·
        </span>
        <span className="fb-think-name">Writing {draft.name || "a tool call"}</span>
        <span className="fb-think-arg">{charCount(draft.chars)}</span>
      </span>
      <span ref={tail} className="fb-draft-tail">
        {preview}
      </span>
    </>
  );
}

/** The chat's latest plan write, from the `plan_card` views its plan tools return: which plan
 * and when. The plan pop-up re-reads the plan on a newer write and opens for a new draft. */
export function latestPlanWrite(
  messages: readonly TranscriptMessage[],
): { planId: string; stamp: string; status: string } | null {
  for (let i = messages.length - 1; i >= 0; i--) {
    const views = messages[i]?.views ?? [];
    for (let j = views.length - 1; j >= 0; j--) {
      const v = views[j];
      if (v?.view === "plan_card" && typeof v.data.plan_id === "string") {
        return {
          planId: v.data.plan_id,
          stamp: typeof v.data.updated_at === "string" ? v.data.updated_at : "",
          status: typeof v.data.status === "string" ? v.data.status : "",
        };
      }
    }
  }
  return null;
}

// A card set into the answer at its call's point (`answerRuns`): an image render still in
// flight, a phase status, or a finished tool view.
type AnswerItem =
  | { kind: "preview"; key: string; tool: ToolActivity }
  | { kind: "status"; key: string; tool: ToolActivity }
  | { kind: "crew"; key: string; tool: ToolActivity }
  | { kind: "view"; key: string; payload: ViewPayload };

// One item in the interleaved "Thinking" trace: a run of reasoning text, or a tool
// call dropped in at the point it happened (mirrors a sub-agent's ChildTrace).
type ThinkItem = { kind: "text"; text: string } | { kind: "tool"; step: ToolStep };

// Weave the flat reasoning string and the flat tools list back into one ordered trace
// using each tool's reasoning-offset (the reasoning length when it was called). Offsets
// only grow, so call order already IS trace order; a tool with no offset (an older
// persisted turn) lands at the end rather than being dropped. Pure, so it's testable
// and the render stays declarative.
function thinkingTrace(reasoning: string, tools: ToolActivity[], running: boolean): ThinkItem[] {
  const placed = tools
    .map((t) => ({ t, off: Math.min(t.reasoningOffset ?? reasoning.length, reasoning.length) }))
    .sort((a, b) => a.off - b.off);
  const items: ThinkItem[] = [];
  let cursor = 0;
  for (const { t, off } of placed) {
    const at = Math.max(cursor, off);
    if (at > cursor) items.push({ kind: "text", text: reasoning.slice(cursor, at) });
    items.push({ kind: "tool", step: toolStep(t, running) });
    cursor = at;
  }
  if (cursor < reasoning.length) items.push({ kind: "text", text: reasoning.slice(cursor) });
  return items;
}

// One message between a helper and jerv in the helper's own chat: jerv's on the right, where
// the person's own words sit in a chat, the helper's on the left.
function HelperSaid({
  from,
  verb,
  text,
}: {
  from: "helper" | "jerv";
  verb: string;
  text: string;
}): ReactNode {
  return (
    <div className={`fb-hs fb-hs-${from}`}>
      <p className="fb-hs-who">{verb}</p>
      <p className="fb-hs-text">{text}</p>
    </div>
  );
}

// A helper turn's work above its answer, in the order it happened: each run of its thinking
// whole (no capped box: in its own chat the work is what is read), its tool steps as one-line
// rows, and its talk with jerv as messages.
function HelperWork({ message }: { message: TranscriptMessage }): ReactNode {
  const items = helperTimeline(message);
  let thought = false;
  return (
    <>
      {items.map((it) => {
        if (it.kind === "said")
          return <HelperSaid key={it.key} from={it.from} verb={it.verb} text={it.text} />;
        if (it.kind === "step")
          return (
            <p key={it.key} className="fb-hw-step">
              <ThinkTool step={toolStep(it.tool, message.streaming)} />
            </p>
          );
        const first = !thought;
        thought = true;
        return (
          <div key={it.key} className="fb-hw-think">
            {(first || it.live) && (
              <p className="fb-hw-label">
                {it.live && <span className="fb-act-pulse" aria-hidden="true" />}
                {it.live ? "Thinking…" : "Thought"}
              </p>
            )}
            {/* Live, it is text the chat follows (`liveTrace`): eased like an answer, or
                each wrapped line bounced everything under it, the Stop button most of all. */}
            <div className="fb-hw-trace" data-trace-live={it.live ? "" : undefined}>
              {it.text.trim()}
            </div>
          </div>
        );
      })}
      {/* Between a step landing and its next words nothing above moves, so say it works. */}
      {message.streaming && message.text === "" && items.at(-1)?.kind !== "think" && (
        <p className="fb-answer-pending">Working…</p>
      )}
    </>
  );
}

// A tool call shown inline inside the "Thinking" trace: a ✓/✕/· mark, the friendly
// step label, and (when it has one) the query/url/target it ran — the compact register a
// sub-agent's trace uses, so a heavy-tool-use turn reads as one flowing thought rather
// than a wall. The full args/sources/raw stay a tap away in the "Worked" segment.
function ThinkTool({ step }: { step: ToolStep }): ReactNode {
  const mark = step.ok === false ? "✕" : step.ok === undefined ? "·" : "✓";
  const cls = step.ok === false ? " bad" : step.ok === undefined ? " live" : "";
  const arg = step.inline;
  return (
    <span className={`fb-think-tool${cls}`}>
      <span className="fb-think-mark" aria-hidden="true">
        {mark}
      </span>
      <span className="fb-think-name">{step.label}</span>
      {arg && (
        <span className="fb-think-arg" title={arg}>
          {arg}
        </span>
      )}
    </span>
  );
}

// The one disclosure line at the foot of an assistant bubble: the model's reasoning
// trace ("Thinking") and its tool steps ("Worked") as two segments on a single row,
// each expanding its own body in place (the violet/steel registers from DESIGN.md).
// While the model is still thinking the trace auto-opens, a pulse marks it live, and
// the trace auto-follows the newest text; it stays open through answer text and tool calls
// until the turn settles, then collapses to a tap away. Once the turn SETTLES the
// label reads the turn's whole wall time, send → settle (owner request 2026-10-06), and a
// turn with no reasoning still shows it, as plain text in the same spot.
// The "Worked" segment appears as soon as a tool runs — on the same line — so a turn that
// thinks AND uses tools reads as one foot strip; it opens only by hand (`nextAutoSection`).
function ActivityLine({
  reasoning,
  draft,
  thinking,
  streaming,
  answerLength,
  answerPending = false,
  tools,
  turnMs,
  copyText,
  audio,
  onOpenNote,
  onOpenEntity,
  focus,
  onWorkShown,
}: {
  reasoning: string;
  /** The tool call being written now, streamed at the end of the trace. */
  draft?: DraftCall | undefined;
  thinking: boolean;
  streaming: boolean;
  answerLength: number;
  // A "Thinking…" placeholder sits above the strip, so it doesn't lead the bubble.
  answerPending?: boolean;
  tools: ToolActivity[];
  /** The settled turn's total wall time (send → settle, or the transcript's `elapsed_ms`);
   * undefined while it streams, or when no figure is known (a pre-feature turn). */
  turnMs?: number | undefined;
  /** The settled answer text to copy; "" while streaming or empty (no copy button). */
  copyText: string;
  /** Read-aloud control for this turn — present only when read-aloud (piper) is on.
   * Its presence also compacts the copy button to an icon to make room. */
  audio?: AudioControl | undefined;
  onOpenNote?: ((noteId: string) => void) | undefined;
  onOpenEntity?: ((entityId: string) => void) | undefined;
  /** An inline tool mark was tapped: open Worked to its step(s). */
  focus?: MarkFocus | null | undefined;
  /** Whether the Worked body is showing — the tapped mark keeps its tint only while it is. */
  onWorkShown?: ((shown: boolean) => void) | undefined;
}): ReactNode {
  // The trace and the steps are one disclosure with two segments: at most one body
  // is open, and tapping a segment switches the view to it (tapping the open one
  // closes it). While the turn is live, `nextAutoSection` picks the body the stream wants
  // open; a section the owner toggles by hand is his for the rest of the turn.
  // A tool call being written streams at the end of the trace, so it opens the trace too.
  const drafting = draft !== undefined;
  // The strip remounts mid-turn (a picture landing moves the foot to the bubble after it), so
  // a live turn that has reasoned starts on the trace, which stays open until it settles.
  const [open, setOpen] = useState<FootSection>(
    thinking || drafting || (streaming && reasoning !== "") ? "think" : "none",
  );
  const ownedRef = useRef<Set<FootSection>>(new Set());
  const startRef = useRef<number | null>(null);
  const [ms, setMs] = useState<number | null>(null);
  const traceRef = useRef<HTMLDivElement | null>(null);
  const flowRef = useRef<HTMLDivElement | null>(null);
  // What the trace's follow moves by the part of a pixel its scroll cannot show.
  const shiftRef = useRef<HTMLDivElement | null>(null);
  useStreamFade(flowRef, streaming, reasoning);
  const stepsRef = useRef<HTMLDivElement | null>(null);
  const rowRef = useRef<HTMLDivElement | null>(null);
  // Thought, Worked and closed swap in one panel; it glides between their heights so the
  // chat above moves by the pixel, not by the whole difference (heightGlide.ts).
  const bodyRef = useRef<HTMLDivElement | null>(null);
  // Growth while the turn streams (a reasoning line, a step) eases too, so what sits under the
  // strip (the helpers' lanes) is never pushed down a line in a frame.
  useHeightGlide(bodyRef, open, {
    live: streaming,
    natural: (el) => (open === "none" ? 0 : (el.firstElementChild?.scrollHeight ?? 0)),
    content: (el) => el.firstElementChild?.children ?? [],
  });
  // The view last shown stays laid out under a closed panel (clipped to nothing there), so
  // closing glides shut over what was showing rather than an emptied box; inert while closed,
  // so focus, a screen reader and find-in-page skip it as they did a hidden view.
  const lastView = useRef<FootSection>(open);
  if (open !== "none") lastView.current = open;
  // React 18 has no `inert` prop: passed through as a plain attribute.
  const closedView = open === "none" ? { inert: "" } : {};
  const viewClass = (v: FootSection) =>
    `fb-act-view${open === v ? " show" : open === "none" && lastView.current === v ? " was" : ""}`;

  const signal = (s: FootSignal) => {
    const target = nextAutoSection(s);
    setOpen((cur) => reconcileFoot(cur, target, ownedRef.current));
  };
  const openByHand = (section: Exclude<FootSection, "none">, toggle = true) => {
    ownedRef.current.add(section);
    setOpen((v) => (toggle && v === section ? "none" : section));
  };

  // biome-ignore lint/correctness/useExhaustiveDependencies: a thinking flip is the only trigger
  useEffect(() => {
    if (thinking) {
      if (startRef.current === null) startRef.current = performance.now();
      // A model that interleaves thinking and answer text (Qwen Flash-Next) comes back here
      // mid-turn: the trace re-opens if the owner had not closed it.
      signal("think");
    } else {
      // A thinking phase ended — add its duration to the turn's total (an interleaving model
      // thinks in several phases). The trace stays open until the turn settles.
      const started = startRef.current;
      if (started !== null) {
        startRef.current = null;
        setMs((prev) => (prev ?? 0) + (performance.now() - started));
      }
    }
  }, [thinking]);

  // A tapped mark is the owner's own act — the same as tapping Worked, so it is HIS section
  // (`reconcileFoot` will not auto-close it), opened rather than toggled.
  // biome-ignore lint/correctness/useExhaustiveDependencies: a new tap is the only trigger
  useEffect(() => {
    if (focus) openByHand("work", false);
  }, [focus?.nonce]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: the open section is the only trigger
  useEffect(() => {
    onWorkShown?.(open === "work");
  }, [open]);

  // A settled turn ends collapsed, bar a section the owner opened by hand.
  // biome-ignore lint/correctness/useExhaustiveDependencies: settling is the only trigger
  useEffect(() => {
    if (!streaming) signal("settle");
  }, [streaming]);

  // A tool call being written streams at the end of the trace, so the trace opens for it
  // whatever the thinking state, and stays open, like thinking, until the turn settles —
  // unless the turn has no reasoning, when the landed call leaves the trace nothing to show.
  const draftingRef = useRef(drafting);
  // biome-ignore lint/correctness/useExhaustiveDependencies: a draft starting or ending is the only trigger
  useEffect(() => {
    const was = draftingRef.current;
    draftingRef.current = drafting;
    if (drafting && !was) signal("think");
    else if (!drafting && was && reasoning === "") signal("settle");
  }, [drafting]);

  // Follow the newest line while it streams, so a long trace stays readable without the owner
  // chasing the scrollbar (only while live and open), by the pixel of the reasoning as it is
  // written (footFollow.ts); a draft being written is eased to instead, its own window below.
  // The reasoning, tool count and draft growth are the triggers.
  const drafted = useRef(drafting);
  drafted.current = drafting;
  const traceLive = useMemo(
    () => ({
      get current() {
        return drafted.current ? null : flowRef.current;
      },
    }),
    [],
  );
  // Live tool rows land in the open trace after thinking ends too, so it follows them.
  const followTrace = streaming && open === "think";
  // The reader scrolling up in the trace lets it go, and back down to its foot takes it up
  // again: without it the trace was held to its foot while it streamed (owner, 2026-12-24).
  const traceStick = useStickToFoot(16);
  const stepsStick = useStickToFoot(16);
  // A body opened again starts at its foot, wherever it was left. Before the follows below, so
  // the commit that opens it is followed.
  useLayoutEffect(() => {
    if (open === "think") traceStick.stick.current = true;
    if (open === "work") stepsStick.stick.current = true;
  }, [open, traceStick.stick, stepsStick.stick]);
  useFootFollow(
    traceRef,
    traceLive,
    followTrace,
    `${reasoning.length}:${tools.length}:${draft?.chars}`,
    traceStick.stick,
    shiftRef,
    traceStick.followed,
  );

  // The Worked list is capped and scrolls like the trace, so a long run of calls never
  // pushes the answer off screen; while live it eases to the newest step, whose words fade in
  // (footFollow.ts, streamFade.ts).
  const followSteps = streaming && open === "work";
  const stepsKey = tools
    .map((t) => `${t.name}${t.result?.length ?? 0}${t.progress?.label ?? ""}`)
    .join("|");
  const noText = useRef<HTMLElement | null>(null);
  useFootFollow(
    stepsRef,
    noText,
    followSteps,
    stepsKey,
    stepsStick.stick,
    undefined,
    stepsStick.followed,
  );

  const hasReasoning = reasoning !== "" || draft !== undefined;
  const steps = tools.map((t) => toolStep(t, streaming));
  const sourceCount = steps.reduce((n, s) => n + s.sources.length, 0);
  // A JStream call the studio refused is a failure too, so the header agrees with a group's count.
  const failCount = steps.filter(stepFailed).length;
  const writeSummary = turnWriteSummary(steps);
  const ledger = ledgerRows(steps);
  // Each row that lands while the list is followed fades in whole (FadeIn); rows already there
  // when it opened don't. Per row rather than the list's end: a row rewritten in place (a
  // group's count, a parallel call's result) sits mid-list, where an end-of-list fade lands on
  // the wrong words. Decided once per row key, by whether its first step was ever on screen:
  // calls folding into a group remount it under a new key, but its words are already shown.
  const stepItems = groupSteps(steps, streaming);
  const shownSteps = useRef(new Set<string>());
  const rowFade = useRef(new Map<string, boolean>());
  if (!followSteps) for (const k of rowFade.current.keys()) rowFade.current.set(k, false);
  const rowFresh = (key: string, firstId: string) => {
    let fresh = rowFade.current.get(key);
    if (fresh === undefined) {
      fresh = followSteps && !shownSteps.current.has(firstId);
      rowFade.current.set(key, fresh);
    }
    return fresh;
  };
  useEffect(() => {
    for (const st of steps) shownSteps.current.add(st.id);
  });
  // Settled: the whole turn's time. Live: the reasoning time so far (the status line carries
  // the running turn total meanwhile).
  const shownMs = thinking ? null : !streaming && turnMs !== undefined ? turnMs : ms;
  // Long turns run past a minute, so carry minutes (and hours) the same way the turn timer
  // does — `formatElapsed` gives "45s" / "2m 5s" / "1h 3m" — rather than an ever-growing
  // seconds count ("Thought for 137s"). "Thought for" is its own span so a crowded strip
  // can drop it to the time alone (`useTightStrip`) instead of overlapping Worked.
  const timed =
    shownMs !== null ? (
      <span>
        <span className="fb-act-for">Thought for </span>
        {formatElapsed(Math.max(1000, shownMs))}
      </span>
    ) : null;
  const label = thinking || drafting ? "Thinking…" : (timed ?? "Thought");
  // No reasoning to disclose, but a settled turn still says how long it took — as text, not
  // a chip, since there is nothing behind it to open.
  const plainTime = !hasReasoning && !streaming && turnMs !== undefined;
  const tight = useTightStrip(rowRef, timed !== null && !(thinking || drafting), [
    shownMs,
    tools.length,
    audio !== undefined,
    copyText !== "",
  ]);
  // No top border (and flush to the top) while the line leads a still-thinking
  // bubble with nothing above it yet.
  const bare = (thinking || drafting) && answerLength === 0 && !answerPending;

  return (
    // The line and its disclosure share one foot strip — a single flex child of the
    // bubble, so a closed body adds no gap and the line stays tight to the card foot.
    // The two segments are a segmented control over ONE panel: selecting a chip swaps
    // the panel's content (reasoning ⇄ steps), selecting the open chip closes it. With
    // a single body the open height and bottom spacing are identical for either view.
    // `has-ledger` drops the activity strip's top rule. The rule separates the ANSWER
    // from the strip, and the ledger card — which has its own border — now sits between
    // them, so drawing both stacks two separators and leaves the rule looking orphaned
    // under the card.
    <div className={`fb-act-foot${bare ? " bare" : ""}${ledger.length > 0 ? " has-ledger" : ""}`}>
      <TurnLedger rows={ledger} onOpenSteps={() => openByHand("work", false)} />
      <div className={`fb-activity${tight ? " tight" : ""}`} ref={rowRef}>
        {hasReasoning && (
          <button
            type="button"
            className={`fb-act-chip fb-act-think${open === "think" ? " on" : ""}`}
            aria-expanded={open === "think"}
            onClick={() => openByHand("think")}
          >
            <BrainGlyph className="fb-act-ic" />
            <span className="fb-act-lab">
              {(thinking || drafting) && <span className="fb-act-pulse" aria-hidden="true" />}
              {label}
            </span>
          </button>
        )}
        {plainTime && (
          <span className="fb-act-turn">
            <BrainGlyph className="fb-act-ic" />
            <span className="fb-act-lab">{label}</span>
          </span>
        )}
        {tools.length > 0 && (
          <button
            type="button"
            className={`fb-act-chip fb-act-work${open === "work" ? " on" : ""}`}
            aria-expanded={open === "work"}
            onClick={() => openByHand("work")}
          >
            <GearGlyph />
            <span className="fb-act-lab">
              {streaming && tools.some((t) => t.ok === undefined) ? "Working" : "Worked"}
            </span>
            <span className="fb-act-count">
              {" · "}
              {/* What landed leads; the step count follows it. A turn that wrote to the
                  owner's graph and reported only "1 step" is why he could not tell his
                  entities had been recorded. */}
              {writeSummary !== undefined ? (
                <span className="fb-worked-wrote">{writeSummary}</span>
              ) : (
                <>
                  {steps.length} step{steps.length === 1 ? "" : "s"}
                </>
              )}
              {writeSummary !== undefined &&
                ` · ${steps.length} step${steps.length === 1 ? "" : "s"}`}
              {sourceCount > 0 && ` · ${sourceCount} source${sourceCount === 1 ? "" : "s"}`}
              {failCount > 0 && <span className="fb-worked-fail"> · {failCount} failed</span>}
            </span>
          </button>
        )}
        {audio && <PlayButton audio={audio} />}
        {copyText && <CopyButton text={copyText} compact={audio !== undefined} />}
      </div>
      {(hasReasoning || tools.length > 0) && (
        <div className={`fb-act-body${open !== "none" ? " open" : ""}`} ref={bodyRef}>
          <div className="fb-act-inner">
            {hasReasoning && (
              <div className={viewClass("think")} {...closedView}>
                <div
                  className="fb-thinking-trace"
                  ref={traceRef}
                  onScroll={traceStick.onScroll}
                  // Kept through a tool draft too: dropping it as the draft began shrank the
                  // trace a line under the follow.
                  data-stream-runway={followTrace ? "" : undefined}
                >
                  <div ref={shiftRef}>
                    {/* Its own fade, apart from the draft's: the draft's text is trimmed. */}
                    <div className="fb-trace-flow" ref={flowRef}>
                      {thinkingTrace(reasoning, tools, streaming).map((it, i) =>
                        it.kind === "text" ? (
                          // biome-ignore lint/suspicious/noArrayIndexKey: trace items append in order
                          <span key={i}>{it.text}</span>
                        ) : (
                          // biome-ignore lint/suspicious/noArrayIndexKey: trace items append in order
                          <ThinkTool key={i} step={it.step} />
                        ),
                      )}
                    </div>
                    {draft && <DraftTrace draft={draft} />}
                  </div>
                </div>
              </div>
            )}
            {tools.length > 0 && (
              <div className={viewClass("work")} {...closedView}>
                <div className="fb-steps" ref={stepsRef} onScroll={stepsStick.onScroll}>
                  {stepItems.map((item) =>
                    item.kind === "step" ? (
                      <FadeIn key={item.step.id} fresh={rowFresh(item.step.id, item.step.id)}>
                        <StepRow
                          step={item.step}
                          onOpenNote={onOpenNote}
                          onOpenEntity={onOpenEntity}
                          focusNonce={focus?.ids.includes(item.step.id) ? focus.nonce : undefined}
                          scrollOnFocus={focus?.ids[0] === item.step.id}
                        />
                      </FadeIn>
                    ) : (
                      <FadeIn key={item.id} fresh={rowFresh(item.id, item.steps[0]?.id ?? item.id)}>
                        <StepGroup
                          name={item.name}
                          label={item.label}
                          arg={item.arg}
                          result={item.result}
                          steps={item.steps}
                          live={streaming}
                          onOpenNote={onOpenNote}
                          onOpenEntity={onOpenEntity}
                          focus={focus}
                        />
                      </FadeIn>
                    ),
                  )}
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

// Whether the foot strip's items run into each other: a chip whose own content overflows it
// (Worked shrunk below its label), or two items overlapping / spilling past the row. Box
// edges, not the row's scrollWidth — the copy and play buttons' 44px tap overlays hang past
// the row by design and would always read as overflow.
function stripCrowded(row: HTMLElement): boolean {
  const edge = row.getBoundingClientRect();
  let prevRight = edge.left;
  for (const kid of Array.from(row.children) as HTMLElement[]) {
    if (kid.classList.contains("fb-act-chip") && kid.scrollWidth > kid.clientWidth + 1) return true;
    const box = kid.getBoundingClientRect();
    if (box.left < prevRight - 1 || box.right > edge.right + 1) return true;
    prevRight = box.right;
  }
  return false;
}

// A narrow phone at a large text size can't fit "Thought for 1m 52s", Worked and Copy on one
// line. Rather than wrap or overlap, the strip goes `tight` and drops the words "Thought for"
// to the time alone (still in the accessible name). Measured, because the strip's width
// is the bubble's (shrink-to-fit) and its contents' widths scale with the font setting. It
// relaxes only once the COLUMN has grown by the dropped words' width, judged on the column
// rather than the row: a short answer's bubble narrows with its strip, so the row alone
// would never show the room coming back.
function useTightStrip(
  rowRef: { current: HTMLDivElement | null },
  timed: boolean,
  deps: readonly unknown[],
): boolean {
  const [tight, setTight] = useState(false);
  const tightRef = useRef(false);
  const relaxAt = useRef(0);
  const check = useRef<() => void>(() => {});
  check.current = () => {
    const row = rowRef.current;
    if (!row || !timed) return;
    const column = row.closest(".bubble")?.parentElement ?? row;
    const avail = column.clientWidth;
    if (!tightRef.current) {
      if (!stripCrowded(row)) return;
      const words = row.querySelector<HTMLElement>(".fb-act-for");
      relaxAt.current = avail + (words?.offsetWidth ?? 0);
      tightRef.current = true;
      setTight(true);
    } else if (avail >= relaxAt.current) {
      tightRef.current = false;
      setTight(false);
    }
  };
  // biome-ignore lint/correctness/useExhaustiveDependencies: the strip's content is the trigger
  useLayoutEffect(() => check.current(), [timed, ...deps]);
  // biome-ignore lint/correctness/useExhaustiveDependencies: observe once; `check` reads refs
  useEffect(() => {
    const row = rowRef.current;
    if (!row || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => check.current());
    ro.observe(row);
    const column = row.closest(".bubble")?.parentElement;
    if (column) ro.observe(column);
    return () => ro.disconnect();
  }, []);
  return tight;
}

// Copy the answer to the clipboard, pinned to the right of the activity line: a glyph
// plus a "Copy" label that briefly swaps to a green check + "Copied" then resets — the
// same confirmation pattern as the review trace. With read-aloud on it shares the row
// with the play control, so `compact` drops the label to just the icon to save room.
function CopyButton({ text, compact }: { text: string; compact?: boolean }): ReactNode {
  const [copied, setCopied] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => clearTimeout(timer.current ?? undefined), []);
  return (
    <button
      type="button"
      className={`fb-act-copy${compact ? " compact" : ""}${copied ? " done" : ""}`}
      aria-label={copied ? "Copied" : "Copy response"}
      onClick={() => {
        void navigator.clipboard?.writeText(withoutChatLinks(text));
        setCopied(true);
        clearTimeout(timer.current ?? undefined);
        timer.current = setTimeout(() => setCopied(false), 1500);
      }}
    >
      {copied ? <CheckGlyph className="fb-act-ic" /> : <CopyGlyph className="fb-act-ic" />}
      {!compact && <span className="fb-act-copy-lab">{copied ? "Copied" : "Copy"}</span>}
    </button>
  );
}

// Read-aloud control for an answer, sitting just left of the copy button (present only
// when read-aloud is enabled — on every settled answer, and on a streaming turn while
// auto-play is speaking it, so a long turn can be paused before it finalizes). Three
// states: play (tap to speak this turn), pause (it's speaking — tap to stop), and auto
// (auto-play armed, shown with a loop-marked triangle). A long-press on the control
// arms/disarms auto-play, so new turns speak themselves as they stream; a quick tap
// always plays/pauses this turn.
function PlayButton({ audio }: { audio: AudioControl }): ReactNode {
  const { playing, autoPlay, onToggle, onToggleAuto } = audio;
  // Long-press detection: a press held past LONG_PRESS_MS fires the auto-play toggle
  // and marks the gesture so the trailing click doesn't also play the turn.
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const longFired = useRef(false);
  const cancel = () => {
    if (timer.current) {
      clearTimeout(timer.current);
      timer.current = null;
    }
  };
  // Clear a pending long-press timer if the bubble unmounts mid-hold (refs only,
  // so the empty dep list is exhaustive).
  useEffect(() => () => clearTimeout(timer.current ?? undefined), []);
  const start = () => {
    longFired.current = false;
    cancel();
    timer.current = setTimeout(() => {
      longFired.current = true;
      onToggleAuto();
    }, LONG_PRESS_MS);
  };

  const label = playing
    ? "Pause reading aloud"
    : autoPlay
      ? "Auto-play on — long-press to turn off"
      : "Read response aloud — long-press for auto-play";
  const glyph = playing ? (
    <PauseGlyph className="fb-act-ic" />
  ) : autoPlay ? (
    <AutoPlayGlyph className="fb-act-ic" />
  ) : (
    <PlayGlyph className="fb-act-ic" />
  );
  return (
    <button
      type="button"
      className={`fb-act-play${playing ? " on" : ""}${autoPlay ? " auto" : ""}`}
      aria-label={label}
      aria-pressed={playing || autoPlay}
      onPointerDown={start}
      onPointerUp={cancel}
      onPointerLeave={cancel}
      onPointerCancel={cancel}
      onClick={() => {
        // A completed long-press already toggled auto-play — swallow the click.
        if (longFired.current) {
          longFired.current = false;
          return;
        }
        onToggle();
      }}
    >
      {glyph}
    </button>
  );
}

// A filled play triangle for the read-aloud affordance.
function PlayGlyph({ className }: { className?: string }): ReactNode {
  return (
    <svg className={className} viewBox="0 0 24 24" aria-hidden="true">
      <path d="M7 5v14l12-7z" fill="currentColor" stroke="none" />
    </svg>
  );
}

// Two bars — the pause state the play glyph becomes while a turn is speaking.
function PauseGlyph({ className }: { className?: string }): ReactNode {
  return (
    <svg className={className} viewBox="0 0 24 24" aria-hidden="true">
      <rect x="6" y="5" width="4" height="14" rx="1" fill="currentColor" stroke="none" />
      <rect x="14" y="5" width="4" height="14" rx="1" fill="currentColor" stroke="none" />
    </svg>
  );
}

// The auto-play state: a small play triangle ringed by a repeat loop — "every turn
// speaks itself" — distinct from the bare play triangle.
function AutoPlayGlyph({ className }: { className?: string }): ReactNode {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M17 5a8 8 0 1 0 2.5 5" />
      <path d="M20 3v5h-5" />
      <path d="M10 9.5v5l4-2.5z" fill="currentColor" stroke="none" />
    </svg>
  );
}

// A check glyph for the copy button's brief confirmation state.
function CheckGlyph({ className }: { className?: string }): ReactNode {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      aria-hidden="true"
    >
      <path d="M5 13l4 4L19 7" />
    </svg>
  );
}

// A clipboard glyph for the copy affordance (two offset rounded rectangles).
function CopyGlyph({ className }: { className?: string }): ReactNode {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      aria-hidden="true"
    >
      <rect x="9" y="9" width="11" height="11" rx="2" />
      <path d="M5 15V5a2 2 0 0 1 2-2h10" />
    </svg>
  );
}

// A small "brain" glyph for the thinking disclosure (icons.tsx has none).
// A calm, neutral footer note under an answer the agent gave from its own general
// knowledge (no retrieval). Deliberately NOT the amber "unverified" flag (DESIGN.md:
// warning=amber, info=steel) — a quiet ⓘ glyph + a muted one-liner, not an alarm.
function GeneralKnowledgeNote(): ReactNode {
  return (
    <p className="fb-genknow" role="note">
      <svg className="fb-genknow-ic" viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="12" cy="12" r="9" />
        <path d="M12 11v5" />
        <path d="M12 8h.01" />
      </svg>
      From general knowledge — not your notes
    </p>
  );
}

// A round the router stopped for repeating itself, or one the output cap cut off inside a tool
// call (`loop_stopped`). The amber warning register (DESIGN.md: warning=amber): it is a failure
// on the turn, retried or final.
function StopNote({ text }: { text: string }): ReactNode {
  return (
    <p className="fb-genknow fb-loopnote" role="note">
      <svg className="fb-genknow-ic" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M12 3 2 20h20L12 3Z" />
        <path d="M12 10v4" />
        <path d="M12 17h.01" />
      </svg>
      {text}
    </p>
  );
}

function LoopNote({
  again,
  cutOff,
  gaveUp,
  retrying,
}: {
  again: boolean;
  cutOff: boolean;
  gaveUp: boolean;
  retrying: boolean;
}): ReactNode {
  const text = cutOff
    ? gaveUp
      ? `Stopped: a tool call ran past the output limit${again ? " again" : ""}. Try asking for it in smaller pieces.`
      : retrying
        ? "A tool call ran past the output limit. Trying that step again in smaller pieces…"
        : "A tool call ran past the output limit once; that step was redone in smaller pieces."
    : gaveUp
      ? "Stopped: the model got stuck repeating itself again. Try asking again, or in smaller pieces."
      : retrying
        ? "The model got stuck repeating itself. Stopped it and trying that step again…"
        : "The model got stuck repeating itself once; that step was stopped and redone.";
  return (
    <p className="fb-genknow fb-loopnote" role="note">
      <svg className="fb-genknow-ic" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M12 3 2 20h20L12 3Z" />
        <path d="M12 10v4" />
        <path d="M12 17h.01" />
      </svg>
      {text}
    </p>
  );
}

// A settled spawn turn whose sub-agent fan was cut before it produced a roster (a Stop,
// a dropped connection, a timeout). A calm steel ⓘ note — NOT the amber warning flag
// (DESIGN.md: warning=amber, info=steel) — so the turn reads as interrupted, not broken;
// the children that were minted are reachable from the chats panel's nested rail.
function InterruptedSubagentsNote(): ReactNode {
  return (
    <p className="fb-genknow" role="note">
      <svg className="fb-genknow-ic" viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="12" cy="12" r="9" />
        <path d="M12 11v5" />
        <path d="M12 8h.01" />
      </svg>
      Sub-agent run interrupted — any sub-agents that started are in the chats panel
    </p>
  );
}

// The "Review proposal" affordance, shown in the answer itself so acting on a
// staged change is one tap on the response (not buried in the Worked drop-down).
// DEFERRED CONCEPT: this is a navigational chip — it opens the Proposals panel.
// The richer idea (an interactive inline component that shows the proposal's
// diff, takes approve/reject in place, reflects live state, AND notifies the
// agent of the outcome so it can follow up) is a separate, larger change that
// needs a backend feedback loop; it is intentionally not built here.
// The two image-gen tools, by name — the only tools that drive a live preview
// surface (so an in-flight render shows the sharpening frame, not a Worked step).
const IMAGE_TOOL_NAMES = new Set(["generate_image", "edit_image"]);

// Self-framed, full-bleed tool-view cards that stand alone as their own media message
// (the same treatment a generated image gets): the card in a frameless bubble, and the
// turn's "Thinking / Worked" foot on a SEPARATE normal bubble below — so the disclosure
// keeps a real inset bubble to live in. video_analysis is the final analysis card;
// task_status is its deferred "analyzing…" placeholder that later swaps to it.
const ANALYSIS_VIEWS = new Set(["video_analysis", "task_status"]);

// A live status line for a multi-phase non-image tool (analyze_video): its streamed
// phase label, with a thin determinate bar while a counted phase (frame i/N) advances.
// Ephemeral — the tool's final view (the card) replaces it once the result lands.
function LiveToolStatus({ tool }: { tool: ToolActivity }): ReactNode {
  const p = tool.progress;
  const counted = p !== undefined && p.total > 0;
  const pct = counted && p ? Math.round((p.step / p.total) * 100) : 0;
  // analyze_video's label already says "Analyzing frame 12/30": don't say it twice.
  const showCount = counted && p !== undefined && !/\d+\s*\/\s*\d+/.test(p.label ?? "");
  return (
    <output className={counted ? "fb-toolstatus is-counted" : "fb-toolstatus"} aria-live="polite">
      <span className="fb-toolstatus-spin" aria-hidden="true" />
      <span className="fb-toolstatus-label">{p?.label ?? "Working…"}</span>
      {counted && p && (
        <>
          <span className="fb-toolstatus-bar" aria-hidden="true">
            <span className="fb-toolstatus-fill" style={{ width: `${pct}%` }} />
          </span>
          {showCount && (
            <span className="fb-toolstatus-count">
              {p.step.toLocaleString()} / {p.total.toLocaleString()}
            </span>
          )}
        </>
      )}
    </output>
  );
}

// The deep_research pipeline stages, indexed by the backend `_phase` step ordinal (1-8,
// deep_research.py). A "dark" orchestration stage (Plan / Coverage / Write / Revise spawns
// no sub-agent row) used to show only a spinner; this checklist gives every stage a
// `DeepResearchProgress` (the live deep_research timeline) and `DeepestRunCard` (its
// backgrounded deepest-research wrapper) live in their own module so the tool-view registry
// can render the `deepest_run` view without an import cycle; imported at the top for inline
// use (the surface renders DeepResearchProgress) and re-exported here for existing importers.
export { DeepResearchProgress, DeepestRunCard };

// aspect arg → CSS ratio, so the preview frame holds a stable size before the
// first preview frame arrives (matching generate_image's five aspects).
const PREVIEW_ASPECT: Record<string, string> = {
  square: "1 / 1",
  portrait: "3 / 4",
  landscape: "4 / 3",
  tall: "9 / 16",
  wide: "16 / 9",
};

// The live "image-as-progress" surface (docs/mocks/image-gen-live, Variant A): the
// preview fills the final image slot and sharpens as the render advances, with a slim
// progress bar and a corner Stop. Replaced by the final generated_image view the moment
// the tool's result lands, which holds this same frame at this same blur until the
// full image has loaded and fades it in over it — one continuous picture, no blank.
//
// One bar spans the whole render. Before the first tick (the diffusion model loading
// beside the LLM) there's no `progress` yet: "preparing…" with an indeterminate stripe.
// The sampler's steps then fill the first SAMPLE_SHARE of it. Once the last step lands
// the VAE decode runs (a few seconds, no ticks of its own reach here), so the bar keeps
// creeping toward full on a clock instead of stalling or restarting.
const SAMPLE_SHARE = 85;
// How fast the finishing creep closes on 100% (ms per e-fold); it never quite reaches it,
// so a slow decode keeps moving and a fast one is cut short by the final image.
const FINISH_TAU_MS = 2500;
const PREVIEW_BLUR_MAX = 20;

/** The render's overall progress, 0–100, and the preview's blur in px. Exported for tests. */
export function renderProgress(
  step: number,
  total: number,
  finishingMs: number,
): { pct: number; blur: number } {
  if (total <= 0) return { pct: 0, blur: PREVIEW_BLUR_MAX };
  const f = Math.min(1, Math.max(0, step / total));
  if (f < 1) {
    return {
      pct: SAMPLE_SHARE * f,
      blur: PREVIEW_BLUR_FLOOR + (PREVIEW_BLUR_MAX - PREVIEW_BLUR_FLOOR) * (1 - f),
    };
  }
  const creep = 1 - Math.exp(-Math.max(0, finishingMs) / FINISH_TAU_MS);
  return { pct: SAMPLE_SHARE + (99 - SAMPLE_SHARE) * creep, blur: PREVIEW_BLUR_FLOOR };
}

function GeneratingPreview({ tool }: { tool: ToolActivity }): ReactNode {
  const [stopping, setStopping] = useState(false);
  const p = tool.progress;
  const preview = p?.preview;
  const started = p !== undefined && p.total > 0;
  const finishing = started && p !== undefined && p.step >= p.total;

  // The finishing creep's clock: when the last sampler step landed, ticked a few times a
  // second so the bar keeps easing while the decode runs.
  const [finishedAt, setFinishedAt] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!finishing) return;
    setFinishedAt((t) => t ?? Date.now());
    const id = setInterval(() => setNow(Date.now()), 250);
    return () => clearInterval(id);
  }, [finishing]);
  const { pct, blur } = renderProgress(
    p?.step ?? 0,
    p?.total ?? 0,
    finishing && finishedAt !== null ? now - finishedAt : 0,
  );

  // The aspect arg sizes the frame before any frame arrives; the first frame's own shape
  // then takes over, so an edit (which keeps its source's shape, not an aspect arg) is
  // already the size its result will be.
  const [natural, setNatural] = useState<string | null>(null);
  const aspect = natural ?? PREVIEW_ASPECT[String(tool.args?.aspect ?? "square")] ?? "1 / 1";

  // Cross-fade successive frames instead of snapping: the new frame fades in over the
  // previous one (kept beneath) so the preview evolves smoothly step to step.
  const [frames, setFrames] = useState<{ prev: string | undefined; cur: string | undefined }>({
    prev: undefined,
    cur: undefined,
  });
  useEffect(() => {
    if (preview) setFrames((f) => (preview === f.cur ? f : { prev: f.cur, cur: preview }));
  }, [preview]);

  const label = stopping
    ? "stopping…"
    : !started || p === undefined
      ? // Before the first step the render core says what it waits on (queued, freeing,
        // loading); without a word from it the card is only preparing.
        (p?.label ?? "preparing…")
      : finishing
        ? "finishing…"
        : `step ${p.step} of ${p.total}`;

  const stop = () => {
    setStopping(true);
    // Best-effort — a 409/502 just means the render finishes; the result lands either way.
    void api.interruptImageRender().catch(() => {});
  };

  return (
    <div className="fb-genprev">
      <div className="fb-genprev-frame" style={{ aspectRatio: aspect }}>
        {frames.cur ? (
          <div className="fb-genprev-stage" style={{ filter: `blur(${blur}px)` }}>
            {frames.prev && <img className="fb-genprev-img" src={frames.prev} alt="" />}
            <img
              className="fb-genprev-img fb-genprev-fade"
              key={frames.cur}
              src={frames.cur}
              alt=""
              onLoad={(e) => {
                const { naturalWidth: w, naturalHeight: h } = e.currentTarget;
                if (w > 0 && h > 0) setNatural(`${w} / ${h}`);
              }}
            />
          </div>
        ) : (
          <div className="fb-genprev-skeleton" />
        )}
        {!stopping && (
          <button type="button" className="fb-genprev-stop" onClick={stop}>
            <span className="fb-genprev-sq" aria-hidden="true" />
            Stop
          </button>
        )}
        <div className="fb-genprev-overlay">
          <span className="fb-genprev-step">{label}</span>
          {started && <span className="fb-genprev-pct">{Math.round(pct)}%</span>}
        </div>
        <div className="fb-genprev-bar">
          {started ? <i style={{ width: `${pct}%` }} /> : <i className="fb-genprev-indet" />}
        </div>
      </div>
    </div>
  );
}

function ProposalChip({
  proposal,
  onOpen,
}: {
  proposal: ProposalRef;
  onOpen?: ((proposalId: string) => void) | undefined;
}): ReactNode {
  return (
    <button type="button" className="proposal-chip" onClick={() => onOpen?.(proposal.proposal_id)}>
      <svg className="tw-ic" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M9 5H7a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2" />
        <rect x="9" y="3" width="6" height="4" rx="1" />
        <path d="m9 14 2 2 4-4" />
      </svg>
      Review proposal
      <ChevronGlyph className="tw-chev" />
    </button>
  );
}

// How many entity chips a step shows before the rest tuck behind a "+N more"
// toggle. A read_entity/neighborhood step surfaces every related entity as a chip
// (one per relationship edge), so a richly-connected entity turns the result into a
// wall; the cap keeps the step calm on a phone with every entity still one tap away.
// jerv's calls that change what is on the desk (BUILDER_AGENTS_PLAN B1): each settled one
// re-reads the helpers' desk row.
const DESK_TOOLS = new Set(["pad_write", "pad_edit", "pad_delete", "desk_share", "desk_handoff"]);

const ENTITY_CHIP_CAP = 6;

// How many ledger lines show on the face of a turn before the rest defer to the steps
// view. Four is what fits above the fold on a phone beside the chips; a long reading's
// twelve writes would otherwise push the owner's own next message off the screen.
const LEDGER_CAP = 4;

// WHAT CHANGED, on the face of the turn (DESIGN.md — "the ledger is not a disclosure").
// The owner's report is the whole of why this is not inside the Worked pulldown: *"I
// don't see how it actually added the entity to the database, the conversation kinda
// looks like after that actually took place?"* The agent said what it had recorded, the
// graph agreed with it, and the only evidence on screen was a step count behind two
// taps. Prose is a claim; this is the receipt, and it is the one thing on a note turn
// that must not need finding.
//
// Only CHANGES — a re-reading is mostly facts already on file, and listing those would
// bury the one line that is news. The count of them is the turn's summary's job.
function TurnLedger({
  rows,
  onOpenSteps,
}: {
  rows: readonly LedgerRow[];
  onOpenSteps: () => void;
}): ReactNode {
  if (rows.length === 0) return null;
  const shown = rows.slice(0, LEDGER_CAP);
  const rest = rows.length - shown.length;
  return (
    <ul className="fb-ledger">
      {shown.map((row) => (
        <li key={row.key} className={`fb-ledger-row fbw-${row.face}`}>
          <span
            className="ent-dot"
            aria-hidden="true"
            style={{ background: DOMAIN_COLOR[row.domain] ?? "var(--text-3)" }}
          />
          <span className="fb-ledger-txt">{row.text}</span>
          <span className="fb-ledger-verb">{ledgerWord(row.face)}</span>
        </li>
      ))}
      {rest > 0 && (
        <li className="fb-ledger-row fb-ledger-rest">
          {/* Not a second expander: the steps view already holds every write with its
              domain, its diff and the reason it was held, so the overflow goes there
              rather than growing a list that duplicates it. */}
          <button type="button" className="fb-ledger-more" onClick={onOpenSteps}>
            +{rest} more
          </button>
        </li>
      )}
    </ul>
  );
}

// The entities a step resolved, as a tappable chip grid capped at ENTITY_CHIP_CAP —
// the overflow reveals in place on tap (the same disclosure register as "raw
// result"/"show all lines"), so the wall never leads but nothing is lost.
function EntityChips({
  entities,
  onOpenEntity,
}: {
  entities: EntityRef[];
  onOpenEntity?: ((entityId: string) => void) | undefined;
}): ReactNode {
  const [expanded, setExpanded] = useState(false);
  const overflowing = entities.length > ENTITY_CHIP_CAP;
  const shown = expanded || !overflowing ? entities : entities.slice(0, ENTITY_CHIP_CAP);
  return (
    <div className="toolwork-ents">
      {shown.map((e) => (
        <button
          key={e.entity_id}
          type="button"
          className={`entity-chip${e.created === true ? " ent-new" : ""}`}
          onClick={() => onOpenEntity?.(e.entity_id)}
        >
          <span
            className="ent-dot"
            style={{ background: DOMAIN_COLOR[e.domain] ?? "var(--text-3)" }}
          />
          {e.label}
          {/* Whether the box MADE this record or matched one the owner already had. The
              write path has always known it and has always told the model; it reached
              the owner nowhere, so a note introducing his dog rendered identically to a
              note mentioning him again — and "did you make a new Boss?" is the whole of
              what he wants to know there. Undefined on a ref persisted before the field
              existed, which marks nothing rather than guessing. */}
          {e.created === true && <span className="ent-new-tag">new</span>}
        </button>
      ))}
      {overflowing && (
        <button
          type="button"
          className="entity-chip entity-chip-more"
          aria-expanded={expanded}
          onClick={() => setExpanded((v) => !v)}
        >
          {expanded ? "show less" : `+${entities.length - ENTITY_CHIP_CAP} more`}
        </button>
      )}
    </div>
  );
}

// A run of calls to one tool, folded into one row (stepGroups.ts; binding mock
// docs/mocks/tool-groups/a-grouped-run.html): the label once, how many calls, how many
// failed. Tapped, it lists each call as a grouped StepRow, each still its own pulldown.
function StepGroup({
  name,
  label,
  arg,
  result,
  steps,
  live,
  onOpenNote,
  onOpenEntity,
  focus,
}: {
  name: string;
  label: string;
  /** Replaces "N calls" in the argument column (a Coder run names its files). */
  arg?: string | undefined;
  /** Replaces "ok" on the right of a clean run (a Coder edit run's line totals). */
  result?: string | undefined;
  steps: ToolStep[];
  /** The turn is still streaming: a call failing now opens the group to show it. */
  live: boolean;
  onOpenNote?: ((noteId: string) => void) | undefined;
  onOpenEntity?: ((entityId: string) => void) | undefined;
  focus: MarkFocus | null | undefined;
}): ReactNode {
  const { calls, errors, live: running } = groupSummary(steps);
  const focused = focus != null && steps.some((s) => focus.ids.includes(s.id));
  const [open, setOpen] = useState(false);
  // A tapped inline mark pointing inside the group has to land on a visible step; the
  // nonce re-opens it when the same mark is tapped again after the owner closed it.
  // biome-ignore lint/correctness/useExhaustiveDependencies: a new tap is the trigger
  useEffect(() => {
    if (focused) setOpen(true);
  }, [focused, focus?.nonce]);
  // A failure while the owner watches is news; one found on reopening a settled chat was
  // already recovered from, and opening the group for it would rebuild the wall of rows.
  useEffect(() => {
    if (live && errors > 0) setOpen(true);
  }, [live, errors]);
  const mark = errors > 0 ? "bad" : running ? "live" : "";
  return (
    <div className={`fb-step fb-step-group${open ? " open" : ""}`}>
      <button
        type="button"
        className="fb-step-row has-arg"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        <StepGlyph name={name} />
        <span className="fb-step-lab">{label}</span>
        <span className="fb-step-arg">{arg || `${calls} calls`}</span>
        <span className={`fb-step-mark ${mark}`} aria-hidden="true" />
        {errors > 0 ? (
          <span className="fb-step-cnt fbl-bad">
            {errors} error{errors === 1 ? "" : "s"}
          </span>
        ) : (
          !running && <span className="fb-step-cnt fbl-res">{result ?? "ok"}</span>
        )}
        <ChevronGlyph className="fb-step-caret" />
      </button>
      {open && name === "coder.execute" && <CoderTerminal steps={steps} />}
      {open && name !== "coder.execute" && (
        <div className="fb-step-kids">
          {steps.map((s) => (
            <StepRow
              key={s.id}
              step={s}
              grouped
              onOpenNote={onOpenNote}
              onOpenEntity={onOpenEntity}
              focusNonce={focus?.ids.includes(s.id) ? focus.nonce : undefined}
              scrollOnFocus={focus?.ids[0] === s.id}
            />
          ))}
        </div>
      )}
    </div>
  );
}

// One tool step, itself a pulldown: tap the row to reveal its arguments-in and
// result-out; a failed step opens by default with its error text. Search/read
// steps that surfaced source cards also offer a "raw result" rung for the
// verbatim backend text (docs/archive/research/brain-tooluse-ux/B-verbose-logging.md).
function StepRow({
  step,
  onOpenNote,
  onOpenEntity,
  focusNonce,
  scrollOnFocus = false,
  grouped = false,
}: {
  step: ToolStep;
  /** Inside a StepGroup: the group's row already carries the glyph and label, so this row
   * leads with its target ("source.create") and a shorter result. */
  grouped?: boolean;
  onOpenNote?: ((noteId: string) => void) | undefined;
  onOpenEntity?: ((entityId: string) => void) | undefined;
  /** Bumped when an inline tool mark pointing here is tapped: open, light briefly. */
  focusNonce?: number | undefined;
  /** This is the first step of the tapped mark: scroll it into view as well. */
  scrollOnFocus?: boolean;
}): ReactNode {
  const isErr = step.ok === false;
  // Inside a group a refused call opens like a failed one: its error is why the owner opened it.
  const [open, setOpen] = useState(isErr || (grouped && stepFailed(step)));
  const [flash, setFlash] = useState(false);
  const rowRef = useRef<HTMLDivElement | null>(null);
  // biome-ignore lint/correctness/useExhaustiveDependencies: a new tap is the only trigger
  useEffect(() => {
    if (focusNonce === undefined) {
      // Another mark took the focus: whatever light this step had goes with it.
      setFlash(false);
      return;
    }
    setOpen(true);
    // Off for a frame, then on: a second tap restarts the light rather than finding it lit.
    // Cleared on a timer rather than on animationend, which reduced motion never fires.
    setFlash(false);
    const frame = requestAnimationFrame(() => setFlash(true));
    const unlit = setTimeout(() => setFlash(false), MARK_FLASH_MS);
    const scroll = scrollOnFocus
      ? // After the Worked body has started to open, so the step has somewhere to scroll to.
        setTimeout(() => {
          const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
          rowRef.current?.scrollIntoView?.({ block: "start", behavior: still ? "auto" : "smooth" });
        }, MARK_SCROLL_DELAY_MS)
      : undefined;
    return () => {
      cancelAnimationFrame(frame);
      clearTimeout(unlit);
      clearTimeout(scroll);
    };
  }, [focusNonce]);
  // A step that comes back failed opens itself so the error is visible without a
  // tap — including when it transitions mid-stream (it mounts in-flight).
  useEffect(() => {
    if (isErr) setOpen(true);
  }, [isErr]);
  const hasSources = step.sources.length > 0;
  const hasEntities = step.entities.length > 0;
  const hasWebSources = step.webSources.length > 0;
  // D3: a graph write is expandable to WHAT CHANGED, in the step that made it. The
  // rung leads the detail (it is the consequence; the arguments are the request), and
  // renders for a write tool even when nothing landed.
  const writes = stepWriteState(step);
  // In flight or failed, there is nothing to expand to yet: the row's own mark and its
  // phrase already say "writing…" / "failed", and a rung reading "nothing was written"
  // over a call still running would be a lie the owner cannot tell from the truth.
  const hasWrites = writes !== "none" && writes !== "writing" && writes !== "failed";
  const ledger = stepLedger(step);
  const stepArgs =
    step.args != null && Object.keys(step.args).length > 0
      ? (step.args as Record<string, unknown>)
      : undefined;
  const summary = step.summary?.trim();
  // The verbatim raw payload is worth a rung only when a friendly result (source
  // cards, entity links, or web source cards) stands in for it; otherwise the text
  // already is the summary. Entity steps especially: the raw text carries bare ids
  // we'd rather not parade, so the links are the result and the ids hide behind "raw".
  const rawText = hasSources || hasEntities || hasWebSources ? summary : undefined;
  const mark = isErr || (grouped && stepFailed(step)) ? "bad" : step.ok === undefined ? "live" : "";
  const result = ledger && grouped ? groupedResult(step, ledger.text) : ledger?.text;
  // A JStream schema look-up or catalog listing is the agent reading the manual, not doing
  // the work: inside a group it steps back so the calls that changed something lead.
  const quiet = grouped && step.name === "jstream" && step.args?.action !== "call";
  // Every tool carries its target inline on the row — the searched query, the
  // fetched url, the action it ran (toolSummary.ts INLINE_ARGS) — so the call reads
  // at a glance without expanding it. It truncates with an ellipsis rather than
  // wrapping (no phone overflow).
  const inline = step.inline;

  return (
    <div
      ref={rowRef}
      className={`fb-step${isErr ? " err" : ""}${open ? " open" : ""}${flash ? " flash" : ""}${grouped ? " kid" : ""}${quiet ? " quiet" : ""}${grouped && stepFailed(step) ? " failed" : ""}`}
    >
      <button
        type="button"
        className={`fb-step-row${inline ? " has-arg" : ""}`}
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        {grouped ? (
          <span className="fb-step-op" title={inline ?? step.label}>
            {inline ?? step.label}
          </span>
        ) : (
          <>
            <StepGlyph name={step.name} />
            <span className="fb-step-lab">{step.label}</span>
            {inline && (
              <span className="fb-step-arg" title={inline}>
                {inline}
              </span>
            )}
          </>
        )}
        <span className={`fb-step-mark ${mark}`} aria-hidden="true" />
        {/* What came back, in one phrase — for EVERY tool, not the four that used to be
            named here (`stepLedger` decides; a write keeps its own D3 wording, a resolve
            its cast, and a tool that authored an answer wins over any count). A row with
            nothing on its right is a row the owner cannot check. */}
        {ledger !== undefined && result !== undefined && (
          <span
            className={`fb-step-cnt ${grouped && stepFailed(step) ? "fbl-bad" : ledger.cls}`.trimEnd()}
          >
            {result}
          </span>
        )}
        <ChevronGlyph className="fb-step-caret" />
      </button>
      <div className="fb-step-detail">
        {step.todos ? (
          <div className="fb-step-di">
            <CoderPlanCard entries={step.todos} />
          </div>
        ) : step.name === "coder.execute" && !grouped ? (
          // In the clip like every other rung: the closed row is a zero-height grid track,
          // and the terminal's own padding and border would show through it as a sliver.
          <div className="fb-step-di">
            <CoderTerminal steps={[step]} />
          </div>
        ) : (
          <div className="fb-step-di">
            {/* The tool's OWN view, above the fixed cascade — the one rung a tool can fill
              itself. `run_python`'s code listing does not fit args→sources→summary, and the
              alternative was a bespoke `code` rung that G's popover would then have to
              duplicate. This way the step and the popover render the same component
              (SHOW_THE_WORKING_PLAN.md D2); `ToolView` renders nothing for a name the
              registry does not hold, so an unknown view is silently no rung at all. */}
            {step.view && <ToolView payload={step.view} />}
            {step.diffs?.map((d, i) => (
              // biome-ignore lint/suspicious/noArrayIndexKey: one diff per file, in arrival order
              <ToolView key={i} payload={d} />
            ))}
            {hasWrites && <EntityWrites facts={step.facts} truncated={step.truncated} />}
            {isErr ? (
              <>
                <div className="fb-res-lab">error</div>
                <div className="fb-res-txt err">{summary || "the tool returned an error"}</div>
                {/* A failed call is exactly where the arguments matter — what it was asked
                  to do is half of why it did not. */}
                <SentBlock args={stepArgs} text={undefined} />
              </>
            ) : hasSources ? (
              <>
                <div className="fb-res-lab">result</div>
                <div className="toolwork-srcs">
                  {step.sources.map((src) => (
                    <SourceCard key={src.noteId} src={src} onOpen={onOpenNote} />
                  ))}
                </div>
                <SentBlock args={stepArgs} text={rawText} />
              </>
            ) : hasEntities ? (
              <>
                <div className="fb-res-lab">result</div>
                <EntityChips entities={step.entities} onOpenEntity={onOpenEntity} />
                <SentBlock args={stepArgs} text={rawText} />
              </>
            ) : hasWebSources ? (
              <>
                <div className="fb-res-lab">sources</div>
                <div className="toolwork-srcs">
                  {step.webSources.map((w) => (
                    <WebSourceCard key={w.url} src={w} />
                  ))}
                </div>
                <SentBlock args={stepArgs} text={rawText} />
              </>
            ) : step.view || step.diffs?.length ? (
              // A step that rendered its OWN view has already shown its result, structurally.
              // The generic rung below would print the model-facing text again — for a
              // `run_python` step that is the same stdout and the same result a second time,
              // in prose, under the view that just showed them. The raw payload stays one tap
              // away, which is where DESIGN.md puts it ("a step's arguments are not its
              // result").
              <SentBlock args={stepArgs} text={summary} />
            ) : summary ? (
              <>
                <div className="fb-res-lab">result</div>
                <div className="fb-res-txt">{summary}</div>
                <SentBlock args={stepArgs} text={undefined} />
              </>
            ) : (
              <SentBlock args={stepArgs} text={undefined} />
            )}
          </div>
        )}
      </div>
    </div>
  );
}

// A Coder session's commands read as the terminal they ran in (owner, 2026-12-13): each
// command on a prompt line, its output under it, one block for a whole run, rather than a
// row per call with a "result" rung and the arguments behind a toggle.
const TERM_LINES = 14;

/** What an ask card in turn `m` may do: answer only while it is the chat's last turn and
 * nothing runs (`live`); the owner's next message, once there is one, is its answer. */
function askState(
  m: TranscriptMessage,
  live: boolean,
  answer: string | undefined,
  send: (text: string) => void,
  sendCard: (text: string, answer: CardAnswer) => void,
): CoderAskState | null {
  // The pronunciation picker's "More like B" chips and a new puppet's Try again answer the same
  // way the Coder's ask does, and a refused future task's *Just remind me* sends the owner's
  // ask for a plain reminder, and a widget's Allow sends his reply so Dave carries on.
  const asks = (v: { view: string }) =>
    v.view === "coder_ask" ||
    v.view === "pronunciation_picker" ||
    v.view === "puppet_draft" ||
    v.view === "future_task" ||
    v.view === "widget_approval";
  if (m.role !== "assistant" || !m.views.some(asks)) return null;
  return { live, answer, send, sendCard };
}

export function CoderTerminal({ steps }: { steps: readonly ToolStep[] }): ReactNode {
  const [full, setFull] = useState(false);
  // Roughly what the clamped block shows; past it, offer the rest.
  const lines = steps.reduce((n, s) => n + 1 + (s.summary?.split("\n").length ?? 0), 0);
  // A terminal shows its newest output (owner, 2026-12-15): the block opens at the bottom
  // and follows what a running command prints, until the reader scrolls up to read back.
  const boxRef = useRef<HTMLDivElement | null>(null);
  const { stick, onScroll } = useStickToFoot(16);
  // While a command runs, what it prints fades in and is followed by the pixel like any other
  // streamed text (streamFade.ts, footFollow.ts); a finished block just opens at its bottom.
  // Both read the runs alone, not the "show all" under them.
  const runsRef = useRef<HTMLDivElement | null>(null);
  const running = steps.some((s) => s.ok === undefined);
  const printed = steps.reduce((n, s) => n + (s.summary?.length ?? 0) + 1, 0);
  useStreamFade(runsRef, running, printed, { fadeExisting: false, fadeMs: TOOL_FADE_MS });
  useFootFollow(boxRef, runsRef, running, printed, stick);
  // biome-ignore lint/correctness/useExhaustiveDependencies: re-pin per output change; the effect reads the DOM.
  useLayoutEffect(() => {
    const el = boxRef.current;
    if (el && stick.current && !running) el.scrollTop = el.scrollHeight;
  }, [steps, full]);
  return (
    <div
      ref={boxRef}
      className={`fb-term${full ? " full" : ""}`}
      data-stream-runway={running ? "" : undefined}
      role="log"
      aria-label="Commands"
      onScroll={onScroll}
    >
      <div className="fb-term-runs" ref={runsRef} style={{ display: "contents" }}>
        {steps.map((s) => {
          const command = typeof s.args?.title === "string" ? s.args.title : s.inline;
          const out = s.summary?.replace(/<\/?mark>/g, "").replace(/\s+$/, "");
          const state =
            s.ok === false || stepFailed(s) ? " bad" : s.ok === undefined ? " live" : "";
          return (
            <div key={s.id} className={`fb-term-run${state}`}>
              <div className="fb-term-cmd">
                <span className="fb-term-ps" aria-hidden="true">
                  $
                </span>
                {command || s.label}
              </div>
              {out ? (
                <pre className="fb-term-out">{out}</pre>
              ) : s.ok === undefined ? (
                <span className="fb-term-cursor" aria-label="running" />
              ) : null}
            </div>
          );
        })}
      </div>
      {!full && lines > TERM_LINES && (
        <button type="button" className="fb-term-more" onClick={() => setFull(true)}>
          show all
        </button>
      )}
    </div>
  );
}

// A step's arguments as a flat, one-level key/value list — values are monospace
// so an id or a date stays legible; deeper structure stringifies rather than
// recursing (kept calm for a phone).
function ArgsList({ args }: { args: Record<string, unknown> }): ReactNode {
  return (
    <dl className="fb-args">
      {Object.entries(args).map(([k, v]) => (
        <div key={k} className="fb-args-row">
          <dt>{k}</dt>
          <dd>{typeof v === "string" ? v : JSON.stringify(v)}</dd>
        </div>
      ))}
    </dl>
  );
}

// The machine rung of a step: what the agent SENT and, where a friendly result stands
// in for it, what came back verbatim. One disclosure for both halves — ⟲ the arguments
// used to render unconditionally, above the result, so every step opened onto a JSON
// dump of its own request before the owner reached what it did; the raw payload was a
// second toggle beside it. Neither is what he opens a step for: the writes are, and they
// now lead. This is where a reader who wants the machine's own words goes, once.
function SentBlock({
  args,
  text,
}: {
  args: Record<string, unknown> | undefined;
  text: string | undefined;
}): ReactNode {
  const [open, setOpen] = useState(false);
  const [full, setFull] = useState(false);
  const [copied, setCopied] = useState(false);
  if (args === undefined && text === undefined) return null;
  const clean = (text ?? "").replace(/<\/?mark>/g, "");
  const overflowing = clean.split("\n").length > 6;

  function copy(): void {
    void navigator.clipboard?.writeText(clean).catch(() => {});
    setCopied(true);
    setTimeout(() => setCopied(false), 1400);
  }

  return (
    <div className="fb-raw-wrap">
      <button
        type="button"
        className="fb-raw-toggle"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        {open ? "hide what the agent sent" : "what the agent sent"}
      </button>
      {open && args !== undefined && <ArgsList args={args} />}
      {open && text !== undefined && (
        <div className="fb-raw">
          <pre className={`fb-raw-pre${full ? " full" : ""}`}>{clean}</pre>
          <button type="button" className="fb-raw-copy" aria-label="copy raw result" onClick={copy}>
            {copied ? (
              <svg className="tw-ic" viewBox="0 0 24 24" aria-hidden="true">
                <path d="m5 13 4 4L19 7" />
              </svg>
            ) : (
              <svg className="tw-ic" viewBox="0 0 24 24" aria-hidden="true">
                <rect x="9" y="9" width="11" height="11" rx="2" />
                <path d="M5 15V5a2 2 0 0 1 2-2h10" />
              </svg>
            )}
          </button>
          {overflowing && !full && (
            <button type="button" className="fb-raw-more" onClick={() => setFull(true)}>
              show all lines
            </button>
          )}
        </div>
      )}
    </div>
  );
}

function SourceCard({
  src,
  onOpen,
}: {
  src: SourceRef;
  onOpen?: ((noteId: string) => void) | undefined;
}): ReactNode {
  const dot = (
    <span className="tw-dot" style={{ background: DOMAIN_COLOR[src.domain] ?? "var(--text-3)" }} />
  );
  if (onOpen) {
    return (
      <button type="button" className="toolwork-card" onClick={() => onOpen(src.noteId)}>
        {dot}
        <span className="tw-text">{src.text}</span>
        <ChevronGlyph className="tw-chev" />
      </button>
    );
  }
  return (
    <div className="toolwork-card">
      {dot}
      <span className="tw-text">{src.text}</span>
    </div>
  );
}

// A web source in the expanded "Worked" step: a favicon + the page title, opening
// the page in a new tab. The favicon is served on-box (faviconUrl); on load failure
// it falls back to the host's initial so the card never shows a broken image.
function WebSourceCard({ src }: { src: WebSource }): ReactNode {
  const host = (() => {
    try {
      return new URL(src.url).hostname.replace(/^www\./, "");
    } catch {
      return "";
    }
  })();
  const [failed, setFailed] = useState(false);
  // The URL came off the web: an unsafe scheme keeps the card but drops the link.
  const href = safeHref(src.url);
  const body = (
    <>
      {host && !failed ? (
        <img
          className="tw-favicon"
          src={faviconUrl(host)}
          alt=""
          aria-hidden="true"
          onError={() => setFailed(true)}
        />
      ) : (
        <span className="tw-favicon tw-favicon-ph" aria-hidden="true">
          {host.slice(0, 1).toUpperCase() || "·"}
        </span>
      )}
      <span className="tw-text">
        <span className="tw-web-title">{src.title || host || src.url}</span>
        {host && <span className="tw-web-host">{host}</span>}
      </span>
    </>
  );
  if (!href) {
    return (
      <div className="toolwork-card tw-web" title={src.url}>
        {body}
      </div>
    );
  }
  return (
    <a
      className="toolwork-card tw-web"
      href={href}
      target="_blank"
      rel="noreferrer noopener"
      title={src.url}
    >
      {body}
      <ChevronGlyph className="tw-chev" />
    </a>
  );
}

function GearGlyph(): ReactNode {
  return (
    <svg className="tw-ic" viewBox="0 0 24 24" aria-hidden="true">
      <circle cx="12" cy="12" r="3" />
      <path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M19.1 4.9 17 7M7 17l-2.1 2.1" />
    </svg>
  );
}

function ChevronGlyph({ className }: { className: string }): ReactNode {
  return (
    <svg className={className} viewBox="0 0 24 24" aria-hidden="true">
      <path d="m9 6 6 6-6 6" />
    </svg>
  );
}

/** An inline tool mark the owner tapped: which mark, the steps it opens, and a counter so
 * tapping the same mark again lands again. */
interface MarkFocus {
  key: string;
  ids: string[];
  nonce: number;
}

// Long enough for the Worked body's open transition to begin, as the mock does.
const MARK_SCROLL_DELAY_MS = 200;
// The step's light, matching the stylesheet's `fb-flash` animation.
const MARK_FLASH_MS = 1400;

/** A quiet mark in the answer where the model stopped to use a tool (inline-tool-marks.html):
 * text-3, no fill, a hairline, smaller than the prose — punctuation, not a link. */
function ToolMark({
  group,
  on,
  onTap,
}: {
  group: ToolMarkGroup;
  on: boolean;
  onTap: () => void;
}): ReactNode {
  return (
    <button
      type="button"
      className={`tmark${on ? " on" : ""}`}
      data-mark={group.key}
      aria-label={`${group.label}${group.brief ? ` · ${group.brief.text}` : ""} — show the step`}
      onClick={onTap}
    >
      <MarkGlyph name={group.name} />
      {group.label}
      {group.brief && (
        <span className={`v${group.brief.ok ? "" : " bad"}`}> · {group.brief.text}</span>
      )}
    </button>
  );
}

function MarkGlyph({ name }: { name: string | undefined }): ReactNode {
  if (name === "web_search" || name === "search") {
    return (
      <svg className="tw-ic" viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="11" cy="11" r="6" />
        <path d="M20 20l-4.5-4.5" />
      </svg>
    );
  }
  if (name === "web_fetch" || name?.startsWith("read_")) {
    return (
      <svg className="tw-ic" viewBox="0 0 24 24" aria-hidden="true">
        <rect x="4" y="3" width="16" height="18" rx="2" />
        <path d="M8 8h8M8 12h8M8 16h5" />
      </svg>
    );
  }
  if (name === "browse") {
    return (
      <svg className="tw-ic" viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="12" cy="12" r="9" />
        <path d="M3 12h18M12 3c2.5 2.6 3.8 5.6 3.8 9s-1.3 6.4-3.8 9c-2.5-2.6-3.8-5.6-3.8-9S9.5 5.6 12 3z" />
      </svg>
    );
  }
  return <GearGlyph />;
}

function StepGlyph({ name }: { name: string }): ReactNode {
  if (name === "coder.read") {
    return (
      <svg className="tw-ic" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" />
        <path d="M14 3v5h5" />
      </svg>
    );
  }
  if (name === "coder.execute") {
    return (
      <svg className="tw-ic" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M4 17l6-6-6-6M12 19h8" />
      </svg>
    );
  }
  if (name === "coder.edit" || name === "coder.move" || name === "coder.delete") {
    return (
      <svg className="tw-ic" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M4 20h4L19 9l-4-4L4 16z" />
      </svg>
    );
  }
  if (name === "search" || name === "coder.search") {
    return (
      <svg className="tw-ic" viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="11" cy="11" r="7" />
        <path d="m20 20-3.5-3.5" />
      </svg>
    );
  }
  if (name === "read_note" || name === "read_entity") {
    return (
      <svg className="tw-ic" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" />
        <path d="M14 3v5h5M9 13h6M9 17h6" />
      </svg>
    );
  }
  if (name.includes("list")) {
    return (
      <svg className="tw-ic" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01" />
      </svg>
    );
  }
  return <span className="tw-ic tw-bullet" aria-hidden="true" />;
}
