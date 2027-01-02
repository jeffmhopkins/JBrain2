// The bottom-docked composer (docs/reference/DESIGN.md "The omnibox home").
// Compact by default — two lines to type — and it grows with the text; the
// segmented row morphs between the main trio and the entry sub-types, and
// Medical/Financial expose an in-box destination row.

import {
  type CSSProperties,
  type ClipboardEvent,
  Fragment,
  type ReactNode,
  type PointerEvent as ReactPointerEvent,
  type TouchEvent,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import { ComposerRefRows } from "../agent/MessageMenu";
import { attachmentKind } from "../agent/attachmentKind";
import { type CompactOverride, compactLevels } from "../agent/compaction";
import type { ComposerRef } from "../agent/messageRefs";
import { isLargePaste, lineCount, pastedFile } from "../agent/pasteFile";
import { asksBeforeSending } from "../agent/shelf";
import type { AppointmentRef } from "../agent/types";
import type { ContextUsage } from "../agent/useFullBrain";
import { type ModelLoad, api } from "../api/client";
import { type LiveShown, placePhrase, showLive, typedOverLive } from "../dictation";
import { useGrowBox } from "../growBox";
import { useBlurOnKeyboardClose } from "../keyboardClose";
import { MarkupSheet } from "../markup/MarkupSheet";
import { MODES, type Mode, ROWS, type SegState, tapSegment } from "../notes/modes";
import type { SendInput } from "../notes/useNotes";
import { usePublishHeight } from "../publishHeight";
import { useDictation } from "../useDictation";
import { BoxFade } from "./BoxFade";
import { ContextSheet, fmtContext } from "./ContextSheet";
import { DictatePill, DictationStrip, keepsFocus, micLook, useHold } from "./DictationStrip";
import { Sheet } from "./Sheet";
import {
  BotIcon,
  CameraIcon,
  ClipIcon,
  FileIcon,
  FinancialIcon,
  ImageIcon,
  MedicalIcon,
  MicIcon,
  PencilIcon,
  PlusIcon,
  SearchIcon,
  SendIcon,
  StopIcon,
} from "./icons";

const MODE_ICON: Record<Mode, (p: { size?: number }) => ReactNode> = {
  entry: PlusIcon,
  research: SearchIcon,
  fullbrain: BotIcon,
  medical: MedicalIcon,
  financial: FinancialIcon,
};

const SWIPE_UP_PX = 48;
const PANEL_PX = 56; // horizontal travel that commits a Full Brain lateral panel
// Long-press a main-row tab to open the chat's panel: hold this long without
// moving past the slop (so a swipe or a scroll never trips it).
const LONG_PRESS_MS = 450;
const LONG_PRESS_SLOP_PX = 10;
// How long Stop stays inert after the box empties under the owner's finger.
const STOP_SETTLE_MS = 1000;
/** How long a keyboard's word may sit unchanged before it no longer counts as being typed. A
 *  word paused over longer than this while dictating can take a phrase beside it, the price of
 *  never losing a whole dictation to a composition the keyboard left open. */
export const COMPOSE_STALE_MS = 3000;
// Whether a hold on Send has put the mic beside it, kept per device so it stays put.
const MIC_SHOWN_KEY = "jbrain.omniboxMicShown";

function readMicShown(): boolean {
  try {
    return localStorage.getItem(MIC_SHOWN_KEY) === "1";
  } catch {
    return false;
  }
}

function saveMicShown(shown: boolean): void {
  try {
    if (shown) localStorage.setItem(MIC_SHOWN_KEY, "1");
    else localStorage.removeItem(MIC_SHOWN_KEY);
  } catch {
    // A private window without storage just forgets it at reload.
  }
}

// The composer-foot plan pill's labels, keyed by `plan_status`. The status is a flag
// enum the theme colors (`.plan-pill.flag-*`) — never a model-sent color. The three
// live server states plus the two derived ones jerv's plan can reach, so the pill reads
// right whichever the session carries.
const PLAN_PILL_LABELS: Record<string, string> = {
  not_approved: "awaiting approval",
  approved: "plan approved",
  in_work: "working to plan",
  await_owner: "waiting for you",
  complete: "plan complete",
};

interface OmniboxProps {
  /** Mode state is lifted so the home stream can scope itself to the mode. */
  seg: SegState;
  onSegChange: (seg: SegState) => void;
  /** Non-null = the box is PATCHing an existing note instead of capturing. */
  onSend: (input: SendInput) => void;
  /** Full Brain routes the typed body to the live transcript; Research toasts.
   * Staged files ride along (chat attachments). Resolves true once the send is
   * under way so the box can clear them; false (e.g. an upload failed) keeps them
   * staged for a retry. A void/undefined return is treated as success. */
  onConversation: (body: string, files: File[]) => undefined | Promise<boolean>;
  /** This send is a TURN, not a capture. Research and Full Brain are conversations by
   * definition (`MODES[mode].domain === null`); **Entry** is one only while a note's
   * conversation is open in the main view — the notes list is its picker, and the same box
   * captures a new note when no note is selected. One omnibox, as the owner settled it on
   * 2026-09-14: *"I want you to keep the one omnibox just like jerv."* */
  conversation?: boolean;
  /** Float the box over the content above it instead of stacking under it: the dock leaves
   * the flow at the exact spot it held, turns to frosted glass, and publishes its height as
   * `--dock-h` on its parent so the scroller can pad itself clear. Home only — the owner
   * wanted the chat to scroll behind the box rather than be cut off at its top edge. */
  floating?: boolean;
  /** Override the mode's own placeholder — Entry's box says "Write an entry…" over the
   * notes list and "Reply about this note…" inside a note's conversation. */
  placeholder?: string | undefined;
  /** A turn is streaming — an empty box's send button becomes a Stop button, and a send
   * goes to the turn (`onMidTurn`) or waits for it to end. */
  busy?: boolean;
  /** Abort the in-flight turn. When present, `busy` and the box empty, the send button turns
   * into a Stop button that calls this; absent outside the conversation surface. */
  onStop?: (() => void) | undefined;
  /** Send to the turn that is running (owner 2026-12-21): while `busy`, typed text or staged
   * files turn Stop into Send and go here, riding in on jerv's next tool step. False when it
   * could not go (the turn just ended): the message is queued to send once it finishes.
   * Absent: a send while busy only queues. */
  onMidTurn?: ((text: string, files: File[]) => Promise<boolean>) | undefined;
  /** Live context-window fill for the open chat — rendered as a compact meter in the
   * composer foot. Null/absent hides it (capture modes, or before the first turn). */
  contextUsage?: ContextUsage | null;
  /** The open chat's own prompt read, while the box is reading it: the meter turns into that
   * read's progress bar until the first token (owner's pick C of `docs/mocks/prefill-meter/`). */
  prefill?: ModelLoad | null | undefined;
  /** The open chat, whose Context sheet a tap on the meter opens. Absent: the meter is a
   * readout only. */
  contextSessionId?: string | null;
  /** The open chat's next turn compacts first (Compact now, in the Context sheet). */
  compactRequested?: boolean;
  onCompactRequest?: ((on: boolean) => void) | undefined;
  onOpenLauncher: () => void;
  /** Per-segment label overrides. The active research-mode tab reads "Teacher"
   * while a Teacher session is open, otherwise the mode's own label stands. */
  labels?: Partial<Record<Mode, string>> | undefined;
  /** Text to seed the composer with — a calendar "reschedule" handoff, or the typed half
   * of a note-thread send that reached nothing. Seeded ABOVE anything already typed rather
   * than over it; the seam has two writers and neither may discard the other's words. */
  draft?: string;
  /** Files to stage with `draft`: a mid-turn message's, handed back by a Stop. */
  draftFiles?: File[] | undefined;
  onConsumeDraft?: () => void;
  /** A calendar handoff's appointment, shown as a removable pill in the attach
   * area; its id rides the next Full Brain send so the agent resolves it. */
  apptRef?: AppointmentRef | null;
  /** The message menu's quotes and correction for the next send, drawn as hook rows above the
   * text; each one's × calls `onDropRef` with its place. */
  composerRefs?: ComposerRef[] | undefined;
  onDropRef?: ((index: number) => void) | undefined;
  onClearApptRef?: () => void;
  /** Full Brain only: a committed horizontal swipe across the box opens a lateral
   * panel (`dx` is the signed travel — right opens Sessions, left opens Artifacts).
   * The panels cover this box, so back closes them, not a swipe. Absent elsewhere,
   * so the gesture is inert outside the conversation surface. */
  onLateralSwipe?: ((dx: number) => void) | undefined;
  /** Whether the attach paperclip is offered. Capture modes always allow it (note
   * attachments). A conversation mode allows it only when the agent's model is
   * vision-capable; with vision off the paperclip is simply hidden. Defaults to true. */
  attachEnabled?: boolean;
  /** Long-press (or right-click) a main-row tab (Entry / Research / Brain) → the caller opens
   * the chat on screen at the panel tab that mode stands for. Medical and Financial never fire
   * it; a long press suppresses the tab-switch tap that would otherwise follow. Absent = no
   * long press. */
  /** A session holds the tuner. Gates the composer's radio icon entirely. */
  /** Opens the tuner sheet. The icon stays inert without it, like the plan pill. */
  onLongPressTab?: ((mode: Mode) => void) | undefined;
  /** The active conversation's model pick, shown as a chip in the composer foot so the
   * owner sees the turn isn't on the default route. Null/absent = the default. */
  modelLabel?: string | null | undefined;
  /** The active session's jerv plan state — the LIVE derived state
   * (`approved | in_work | await_owner | complete`, or null when there's no plan / it's
   * still a draft) shown as a status pill in the composer foot. Tapping it opens the plan
   * popover (see `onPlanPillTap`); a draft shows inline in the chat instead, so it's null
   * here. */
  planStatus?: string | null | undefined;
  /** Tap the plan pill → open the plan popover (status + Continue now / Stop). Absent =
   * the pill is a non-interactive status chip. */
  onPlanPillTap?: (() => void) | undefined;
  /** A note thread with an open question block: how many of its questions are answered
   * in the transcript above, waiting to ride the next send (§3b I7). Shown as the carry
   * strip over the input, and it makes SEND live on an empty box — an answers-only reply
   * is a real turn. Absent/null outside a note thread, which is everywhere else. */
  carry?: { answered: number; total: number } | null | undefined;
  /** Draw the mode row. Off only on a conversation surface that is not one of the home
   * modes (the Coder session): the box is the same box, but Entry / Research / Full Brain
   * would be doors out of a screen they do not belong to. */
  modeRow?: boolean;
  /** Drawn where the mode row would be when `modeRow` is off: the Coder's Build | Plan
   * tabs head the box the way Entry / Research / Brain head the home one. */
  header?: ReactNode;
  /** A pill of the surface's own in the composer foot, beside the plan pill's place: the
   * Coder's plan, which lives in the box the way jerv's does. */
  footPill?: ReactNode;
  /** Put files on the open chat's Artifacts shelf instead of sending them (owner 2026-12-22,
   * the artifact-upload mock's frame 4). Present: a video, a track or a big file picked here
   * asks first, with the shelf the default. Absent: every file goes with the message. */
  onShelve?: ((files: File[]) => void) | undefined;
  /** Keep the mic beside Send while it is off too, a tap to start listening: the phone's
   * assistant sheet, where the owner wanted it in sight but not live (owner 2026-12-24). */
  micAlways?: boolean;
  /** A camera button beside the paperclip: the phone assistant's live viewfinder. Absent: none. */
  onCamera?: (() => void) | undefined;
  /** A staged file to take back out of the box: the screenshot, once the owner turns to the camera. */
  withdraw?: File | null | undefined;
  /** Opens Mark up on a staged picture, a new object for each ask (the same file twice still
   *  opens): the assistant's long press on the screen above it. */
  markup?: { file: File } | null | undefined;
  /** A *Mark up* chip beside each staged picture: the phone assistant's alone (owner,
   *  2026-12-27: "I don't want the markup on there. As an option in the regular Omni box"). */
  markupChips?: boolean;
  /** The staged files, each time they change, for a host that tracks one of its own in there. */
  onFilesChange?: ((files: File[]) => void) | undefined;
  /** Mark up's Done swapped `marked` in for `from`. */
  onMarked?: ((from: File, marked: File) => void) | undefined;
}

export function Omnibox({
  seg,
  onSegChange,
  onSend,
  onConversation,
  conversation,
  floating = false,
  placeholder,
  busy = false,
  onStop,
  onMidTurn,
  contextUsage,
  prefill,
  contextSessionId,
  compactRequested = false,
  onCompactRequest,
  onOpenLauncher,
  labels,
  draft,
  draftFiles,
  onConsumeDraft,
  apptRef,
  onClearApptRef,
  composerRefs,
  onDropRef,
  onLateralSwipe,
  attachEnabled = true,
  onLongPressTab,
  modelLabel,
  planStatus,
  onPlanPillTap,
  carry,
  modeRow = true,
  header,
  footPill,
  onShelve,
  micAlways = false,
  onCamera,
  withdraw,
  markup,
  markupChips = false,
  onFilesChange,
  onMarked,
}: OmniboxProps) {
  const [text, setText] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  // A staged picture open in Mark up; Done swaps the marked copy in for it.
  const [marking, setMarking] = useState<File | null>(null);
  // Picked files that ask before they go: send with the message, or just shelve them. Asked
  // about one chat only: another chat, or none, drops the question rather than shelving there.
  const [asking, setAsking] = useState<File[]>([]);
  const canShelve = onShelve !== undefined;
  // A big paste held while the owner says how it goes: as a text file, or into the box.
  const [pasting, setPasting] = useState<HeldPaste | null>(null);
  // biome-ignore lint/correctness/useExhaustiveDependencies: the chat and the shelf are the triggers
  useEffect(() => setAsking([]), [contextSessionId, canShelve]);
  // Remember the chosen destination per mode so flipping modes keeps it.
  const [destinations, setDestinations] = useState<Partial<Record<Mode, string>>>({});
  // The Context sheet, opened by a tap on the meter.
  const [slotsOpen, setSlotsOpen] = useState(false);
  // Another chat (or none) closes the sheet, so it can't pop back open on its own later.
  // biome-ignore lint/correctness/useExhaustiveDependencies: the id change is the trigger
  useEffect(() => setSlotsOpen(false), [contextSessionId]);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const dockRef = useRef<HTMLDivElement>(null);
  const touchStartY = useRef<number | null>(null);
  const touchStartX = useRef<number | null>(null);
  // Long-press state for opening the chat's panel: a pending timer, the press origin (to
  // cancel on a swipe/scroll), and whether the long press already fired (so the tap
  // that follows the release doesn't also switch tabs).
  const pressTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pressOrigin = useRef<{ x: number; y: number } | null>(null);
  const longFired = useRef(false);

  // HOLD-TO-DICTATE (docs/mocks/hold-to-dictate/). Phrases land at the caret, which the
  // textarea keeps while unfocused, so dictating hands-free appends and tapping into a word
  // first replaces it. `textRef` because several phrases can land in one drain, before a render.
  const textRef = useRef(text);
  textRef.current = text;
  // Where the selection goes once the text just set has rendered (setting a textarea's value
  // moves it to the end); until then it is where the next phrase lands, not the element's.
  const caretAfter = useRef<{ s: number; e: number } | null>(null);
  // Live words showing in the box as a phrase is said (`showLive`), and, once the owner typed
  // over them, held back until that phrase's own words land.
  const liveShown = useRef<LiveShown | null>(null);
  const livePaused = useRef(false);
  // A send while busy goes to the running turn: only words, so staged files wait for it.
  const midTurnRef = useRef(false);
  const sendRef = useRef<() => void>(() => {});
  const nothingToSendRef = useRef(false);
  // Phrases that arrived while the keyboard was mid-word (Android's IME composes in place),
  // held until it commits so the two do not write over each other.
  // A word no key has touched for `COMPOSE_STALE_MS` is not being typed: the keyboard can leave
  // a composition open with no end (a caret resting in a word, a value set under it), and the
  // flag stuck on held every phrase after it, live words too, until the box lost focus. The
  // owner spoke ten seconds, saw nothing, and his words landed later, doubled with the
  // keyboard's own dictation of them (owner, 2027-01-02 recording).
  const composing = useRef(false);
  const composeIdle = useRef<ReturnType<typeof setTimeout> | null>(null);
  const heldPhrases = useRef<string[]>([]);
  // A send while a turn still streams that the turn can't take waits for it to end.
  const [queued, setQueued] = useState(false);
  // The chat a send was queued in: only that chat's turn ending sends it.
  const queuedChat = useRef<string | null | undefined>(undefined);
  const chatRef = useRef(contextSessionId);
  chatRef.current = contextSessionId;
  function queue() {
    queuedChat.current = chatRef.current;
    setQueued(true);
  }
  function flushHeld() {
    if (composeIdle.current) clearTimeout(composeIdle.current);
    composeIdle.current = null;
    composing.current = false;
    for (const p of heldPhrases.current.splice(0)) placeAtCaret(p);
  }

  function selection(): { s: number; e: number } {
    const pending = caretAfter.current;
    if (pending) return pending;
    const el = inputRef.current;
    const len = textRef.current.length;
    return { s: el?.selectionStart ?? len, e: el?.selectionEnd ?? len };
  }

  function setPlaced(next: string, s: number, e = s) {
    textRef.current = next;
    caretAfter.current = { s, e };
    setText(next);
  }

  // The live words, if they still show as they were put there; anything else changed them.
  function liveIntact(): LiveShown | null {
    const shown = liveShown.current;
    return shown && textRef.current === shown.text ? shown : null;
  }

  function placeAtCaret(phrase: string) {
    // Its live words make way: the phrase lands where they stood, over the text they hid.
    const shown = liveIntact();
    liveShown.current = null;
    const base = shown ? shown.base : textRef.current;
    const sel = shown ? { s: shown.selStart, e: shown.selEnd } : selection();
    const placed = placePhrase(base, sel.s, sel.e, phrase);
    setPlaced(placed.text, placed.caret);
  }

  // Whether the words went up, so a backspace on them is matched to their phrase.
  function showLiveWords(words: string): boolean {
    const shown = liveShown.current;
    if (!words) {
      // The phrase's own words have landed (or it was dropped): live words may show again.
      livePaused.current = false;
      const intact = liveIntact();
      liveShown.current = null;
      if (intact) setPlaced(intact.base, intact.selStart, intact.selEnd);
      return false;
    }
    if (livePaused.current || composing.current) return false;
    if (shown && !liveIntact()) {
      liveShown.current = null;
      livePaused.current = true;
      return false;
    }
    const sel = shown ? { s: shown.selStart, e: shown.selEnd } : selection();
    const next = showLive(shown ? shown.base : textRef.current, sel.s, sel.e, words);
    liveShown.current = next;
    setPlaced(next.text, next.caret);
    return true;
  }

  function typed(value: string, caret: number) {
    const shown = liveShown.current;
    if (!shown) return setText(value);
    liveShown.current = null;
    livePaused.current = true;
    const kept = typedOverLive(shown, value, caret);
    if (kept.kept) dictation.keepLive(shown.words);
    // Left as typed when nothing needs taking out: a rewrite mid-word can upset a keyboard's
    // composing.
    if (kept.text === value) return setText(value);
    setPlaced(kept.text, kept.caret);
  }

  const dictation = useDictation({
    onText: (phrase) => {
      if (composing.current) {
        heldPhrases.current.push(phrase);
        return;
      }
      placeAtCaret(phrase);
    },
    onLive: showLiveWords,
  });
  // Holding Send (or Stop) shows the mic beside it, or hides it, and never starts listening:
  // the tap on the mic does that (owner, 2026-12-29). Hiding it while it listens turns it off,
  // keeping the words so far in the box. Where the mic always shows, there is nothing to hold.
  const [micShown, setMicShown] = useState(readMicShown);
  const micLive = dictation.state !== "off" || dictation.opening;
  const canHold = dictation.supported && !micAlways;
  const hold = useHold(canHold, () => {
    const hide = micShown || micLive;
    if (hide && micLive) dictation.stop();
    setMicShown(!hide);
    saveMicShown(!hide);
  });

  // Put the caret back after the phrase just placed: setting a textarea's value moves it to
  // the end, which would make the next phrase skip past the words after it.
  // biome-ignore lint/correctness/useExhaustiveDependencies: runs after each text change
  useLayoutEffect(() => {
    const at = caretAfter.current;
    if (at === null) return;
    caretAfter.current = null;
    inputRef.current?.setSelectionRange(at.s, at.e);
  }, [text]);

  // The box grows with what is typed, staged and banner'd, so the scroller needs its live height.
  usePublishHeight(dockRef, "--dock-h", floating);

  // The queued send goes the moment the turn ends (or was stopped by Send now). It belongs to
  // the chat it was queued in: another chat opening (idle, most likely) drops it instead.
  useEffect(() => {
    if (!queued) return;
    if (queuedChat.current !== contextSessionId) setQueued(false);
    else if (!busy) {
      setQueued(false);
      sendRef.current();
    }
  }, [queued, busy, contextSessionId]);

  // A handoff (e.g. the calendar's "reschedule") seeds the composer once, then
  // clears so a re-render can't re-seed; the owner reviews and sends themselves.
  //
  // ⟲ **It used to `setText(draft)` outright, which DELETED whatever was typed** (R3f's
  // fifth review, finding 5). That was survivable while the only writer was a calendar tap
  // the owner had just made; the second writer is a note-thread send that reached nothing
  // (`useFullBrain.restoredText`), and it fires while the box is live — the composer is
  // never disabled during a turn, only SEND becomes Stop — so anything typed while waiting
  // was overwritten the moment the window closed, silently, by the owner's own older
  // words. Neither half is this seam's to throw away: a handoff goes ABOVE what is already
  // there (it is the older text in both cases, and the owner can see both and edit).
  useEffect(() => {
    if (withdraw) setFiles((cur) => cur.filter((f) => f !== withdraw));
  }, [withdraw]);

  useEffect(() => {
    const back = draftFiles ?? [];
    if (draft || back.length) {
      if (draft) setText((cur) => (cur.trim() === "" ? draft : `${draft}\n\n${cur}`));
      if (back.length) setFiles((cur) => [...back, ...cur.filter((f) => !back.includes(f))]);
      onConsumeDraft?.();
      inputRef.current?.focus();
    }
  }, [draft, draftFiles, onConsumeDraft]);

  // After the draft's files: the assistant stages the screenshot and opens it in one go.
  useEffect(() => {
    if (markup) setMarking(markup.file);
  }, [markup]);

  const filesChanged = useRef(onFilesChange);
  filesChanged.current = onFilesChange;
  useEffect(() => {
    filesChanged.current?.(files);
  }, [files]);

  // The mode too: each has its own placeholder, and an empty box is as tall as that needs.
  useGrowBox(inputRef, `${seg.mode}\n${text}`);
  useBlurOnKeyboardClose(inputRef);

  // Entering edit mode loads the note body; leaving it restores blank capture.
  const meta = MODES[seg.mode];
  const destination = meta.dest ? (destinations[seg.mode] ?? meta.dest.options[0] ?? null) : null;
  // The send's destination: a live conversation, or this mode's note domain. A mode with
  // no domain is always a conversation; Entry becomes one while a note is open above.
  const conversing = meta.domain === null || conversation === true;

  function send() {
    // Live words are only shown, never sent: the box gets the text as it was without them, and
    // the phrase's own words land after, as words said after a send always have.
    const shown = liveIntact();
    liveShown.current = null;
    livePaused.current = false;
    if (shown) {
      textRef.current = shown.base;
      setText(shown.base);
    }
    if (busy) {
      const words = textRef.current.trim();
      // Words are checked on the ref: a settled send runs before the render that would
      // update `nothingToSendRef` for the phrase that just landed.
      if (words === "" && nothingToSendRef.current) return;
      const staged = files;
      if (!midTurnRef.current || !onMidTurn || (words === "" && staged.length === 0)) {
        // The running turn can't take this (a reminder's turn, the coder, answers alone): it
        // waits in the box and goes the moment the turn ends, never a Stop.
        queue();
        return;
      }
      textRef.current = "";
      setText("");
      setFiles([]);
      void onMidTurn(words, staged).then((ok) => {
        if (ok) return;
        // It could not go (the turn ended first, an upload failed): the message comes back,
        // files and all, queued to go the moment the turn settles.
        setText((cur) => (cur === "" ? words : `${words} ${cur}`));
        setFiles((cur) => [...staged, ...cur.filter((f) => !staged.includes(f))]);
        queue();
      });
      return;
    }
    // The ref, not the state: a phrase can land in the same tick as the tap.
    const body = textRef.current.trim();
    if (conversing) {
      // Research / Full Brain hand off to the conversation surface, staged files
      // riding along as chat attachments. A files-only turn is allowed (caption
      // optional). Clear the typed text at once — the transcript already shows the
      // message optimistically, so leaving it in the box makes it read twice while
      // the model (perhaps still loading) spins up. Staged files clear only once the
      // send confirms, since an upload can still fail; on any failure the text comes
      // back (unless a new one's been typed) so the owner can retry without re-typing.
      // An answers-only send is a real turn: the block above holds the message (§3b I7).
      if (body === "" && files.length === 0 && !carrying) return;
      const staged = files;
      textRef.current = "";
      setText("");
      const result = onConversation(body, staged);
      if (result instanceof Promise) {
        void result.then((ok) => {
          if (ok) setFiles((cur) => cur.filter((f) => !staged.includes(f)));
          else setText((cur) => (cur === "" ? body : cur));
        });
      } else {
        setFiles([]);
      }
      return;
    }
    if (body === "" || meta.domain === null) return;
    onSend({ domain: meta.domain, destination, body, files });
    textRef.current = "";
    setText("");
    setFiles([]);
  }

  sendRef.current = send;

  // A tap on Send while the mic is on waits for the words still being said or written, then
  // sends them all; before, the last phrase landed in the emptied box as the next turn's start.
  // One wait at a time: a second tap during it would send the same staged files or answers
  // again, since nothing re-renders between the two. It belongs to the chat it was tapped in.
  const settling = useRef(false);
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (composeIdle.current) clearTimeout(composeIdle.current);
    };
  }, []);
  function tapSend() {
    // The message is away, so the phone's keyboard goes with it (owner, 2027-01-02); a tap in
    // the box brings it back for the next one. A mouse keeps the box focused to type on.
    if (window.matchMedia?.("(pointer: coarse)").matches) inputRef.current?.blur();
    if (dictation.state === "off" && dictation.writing === 0) {
      send();
      return;
    }
    if (settling.current) return;
    settling.current = true;
    const chat = chatRef.current;
    void dictation.settle().then(() => {
      settling.current = false;
      if (mountedRef.current && chatRef.current === chat) sendRef.current();
    });
  }

  function onPaste(event: ClipboardEvent<HTMLTextAreaElement>) {
    // Only where a message goes to jerv: a capture mode's paste is the note itself, and a
    // note can't be saved with a file and no words. No paperclip (vision off, or a box that
    // takes no files) means no chips either, so the paste just goes in as text there.
    if (!conversing || !attachEnabled) return;
    const pasted = event.clipboardData.getData("text/plain");
    if (!isLargePaste(pasted)) return;
    event.preventDefault();
    const el = event.currentTarget;
    setPasting({ text: pasted, at: textRef.current, s: el.selectionStart, e: el.selectionEnd });
  }

  function pasteAsText(held: HeldPaste) {
    // Dictation can go on while the sheet is up, so the caret saved at the paste may no longer
    // fit the box: live words make way as they do for a phrase (pasting inside them would see
    // the paste thrown out with them), and a box that changed takes the caret where it is now.
    const shown = liveIntact();
    liveShown.current = null;
    const base = shown ? shown.base : textRef.current;
    const sel = shown
      ? { s: shown.selStart, e: shown.selEnd }
      : base === held.at
        ? { s: held.s, e: held.e }
        : selection();
    setPlaced(base.slice(0, sel.s) + held.text + base.slice(sel.e), sel.s + held.text.length);
  }

  function stageFiles(list: FileList | null) {
    if (!list) return;
    const picked = Array.from(list);
    const ask = onShelve ? picked.filter(asksBeforeSending) : [];
    const send = picked.filter((f) => !ask.includes(f));
    if (send.length) setFiles((prev) => [...prev, ...send]);
    if (ask.length) setAsking(ask);
  }

  // Both omnibox gestures live on the segment row only (Entry / Research / Full
  // Brain), so a swipe never fights typing, scrolling, or text selection in the
  // composer below: swipe up opens the card launcher; a horizontal swipe (Full
  // Brain only) shuttles the lateral panels.
  function onTouchStart(event: TouchEvent) {
    const touch = event.touches[0];
    if (touch === undefined) {
      touchStartX.current = null;
      touchStartY.current = null;
      return;
    }
    touchStartX.current = touch.clientX;
    touchStartY.current = touch.clientY;
  }

  function onTouchMove(event: TouchEvent) {
    const startY = touchStartY.current;
    const touch = event.touches[0];
    if (startY === null || touch === undefined) return;
    const dy = startY - touch.clientY;
    const dx = Math.abs((touchStartX.current ?? touch.clientX) - touch.clientX);
    // Clearly vertical and upward — don't fire on horizontal panel swipes.
    if (dy > SWIPE_UP_PX && dy > dx * 2) {
      touchStartY.current = null;
      touchStartX.current = null;
      onOpenLauncher();
    }
  }

  function onTouchEnd(event: TouchEvent) {
    const startX = touchStartX.current;
    touchStartX.current = null;
    touchStartY.current = null;
    const touch = event.changedTouches[0];
    if (startX === null || touch === undefined || onLateralSwipe === undefined) return;
    const dx = touch.clientX - startX;
    // A committed, clearly-horizontal drag shuttles the panels; a tap or a short
    // travel leaves them be (so typing and segment taps are never hijacked).
    if (Math.abs(dx) >= PANEL_PX) onLateralSwipe(dx);
  }

  // Long-press only on the main row's three tabs (each opens one of the chat's panel tabs);
  // Medical and Financial keep their plain tap. Fires after the hold, and marks `longFired`
  // so the release tap doesn't also flip the tab.
  const longPressable = (mode: Mode) => onLongPressTab !== undefined && ROWS.main.includes(mode);

  function clearPress() {
    if (pressTimer.current) {
      clearTimeout(pressTimer.current);
      pressTimer.current = null;
    }
    pressOrigin.current = null;
  }

  function startPress(mode: Mode, event: ReactPointerEvent) {
    if (!longPressable(mode)) return;
    longFired.current = false;
    pressOrigin.current = { x: event.clientX, y: event.clientY };
    pressTimer.current = setTimeout(() => {
      pressTimer.current = null;
      longFired.current = true;
      // A browser that started selecting under the hold before the CSS could say no (an
      // older WebView) would carry that selection into the panel that opens.
      window.getSelection()?.removeAllRanges();
      onLongPressTab?.(mode);
    }, LONG_PRESS_MS);
  }

  function movePress(event: ReactPointerEvent) {
    const origin = pressOrigin.current;
    if (!origin) return;
    if (
      Math.abs(event.clientX - origin.x) > LONG_PRESS_SLOP_PX ||
      Math.abs(event.clientY - origin.y) > LONG_PRESS_SLOP_PX
    ) {
      clearPress();
    }
  }

  // Drop a pending long-press timer if the box unmounts mid-hold.
  useEffect(
    () => () => {
      if (pressTimer.current) clearTimeout(pressTimer.current);
    },
    [],
  );

  // A send is worth making when there are answers to carry, even with nothing typed.
  const carrying = (carry?.answered ?? 0) > 0;
  const nothingToSend = text.trim() === "" && !(conversing && (files.length > 0 || carrying));
  // Typed words or staged files while jerv works go to the turn; an empty box keeps Stop.
  const midTurn = busy && onMidTurn !== undefined && conversing;
  midTurnRef.current = midTurn;
  const sendMidTurn = midTurn && (text.trim() !== "" || files.length > 0);
  nothingToSendRef.current = nothingToSend;
  // Stop stands only over an EMPTY box: anything typed or staged while jerv works gets Send,
  // so a tap meant to send can never end the turn and its helpers (owner 2026-12-24, who lost
  // three helpers to a Stop that stood where Send should have been, during a plan step).
  const showStop = busy && onStop !== undefined && nothingToSend;
  // The box just emptied under a finger (a send went, or the words were cleared): Stop comes
  // back on the very spot Send was, so a second tap of the same press is held off a beat.
  const hadWords = useRef(false);
  const [stopSettling, setStopSettling] = useState(false);
  useEffect(() => {
    const had = hadWords.current;
    hadWords.current = !nothingToSend;
    if (!(had && showStop)) return;
    setStopSettling(true);
    const t = setTimeout(() => setStopSettling(false), STOP_SETTLE_MS);
    // Cut short (the turn ended, or words came back), it must not leave the next Stop dead.
    return () => {
      clearTimeout(t);
      setStopSettling(false);
    };
  }, [nothingToSend, showStop]);
  const boxStyle = { "--mode": meta.color, "--mode-tint": meta.tint } as CSSProperties;
  const ModeIcon = MODE_ICON[seg.mode];

  return (
    <div className={floating ? "dock dock-float" : "dock"} ref={dockRef}>
      <div
        className={`omnibox${dictation.state === "listening" ? " dictating" : ""}`}
        style={boxStyle}
      >
        {modeRow && (
          <div
            className="seg-row"
            role="tablist"
            onTouchStart={onTouchStart}
            onTouchMove={onTouchMove}
            onTouchEnd={onTouchEnd}
          >
            {ROWS[seg.row].map((mode) => {
              const m = MODES[mode];
              const active = mode === seg.mode;
              const Ic = MODE_ICON[mode];
              return (
                <button
                  key={mode}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  className={`seg${active ? " seg-on" : ""}`}
                  style={
                    active
                      ? ({ "--mode": m.color, "--mode-tint": m.tint } as CSSProperties)
                      : undefined
                  }
                  onClick={() => {
                    // Swallow the tap that trails a long press (it already opened the panel).
                    if (longFired.current) {
                      longFired.current = false;
                      return;
                    }
                    onSegChange(tapSegment(seg, mode));
                  }}
                  onPointerDown={(e) => startPress(mode, e)}
                  onPointerMove={movePress}
                  onPointerUp={clearPress}
                  onPointerLeave={clearPress}
                  onPointerCancel={clearPress}
                  onContextMenu={(e) => {
                    // Desktop long-press analog: right-click a main-row tab opens the chat's
                    // panel instead of the browser menu. A tab has no use for that menu either
                    // way, and on Android the same hold raises it on Medical and Financial too.
                    e.preventDefault();
                    if (!longPressable(mode)) return;
                    onLongPressTab?.(mode);
                  }}
                >
                  <span className="seg-ic">
                    <Ic size={18} />
                  </span>
                  {labels?.[mode] ?? m.label}
                </button>
              );
            })}
          </div>
        )}

        {!modeRow && header}

        <div className="omnibox-body">
          {meta.dest && (
            <div className="dest-row">
              <span className="dest-ic">
                <ModeIcon size={18} />
              </span>
              <span className="dest-path">{meta.dest.path}</span>
              <select
                aria-label="Destination"
                value={destination ?? ""}
                onChange={(e) =>
                  setDestinations((prev) => ({ ...prev, [seg.mode]: e.target.value }))
                }
              >
                {meta.dest.options.map((opt) => (
                  <option key={opt}>{opt}</option>
                ))}
              </select>
              {/* Custom destinations land with the wiki tree; placeholder for parity with the approved mock. */}
              <button type="button" className="dest-new" disabled>
                + New
              </button>
            </div>
          )}

          {/* The carry strip: what rides the next send. Modeled on the calendar handoff's
              appointment pill — a piece of state that sits in the composer and goes with
              the turn — and it is also what says "you are replying in a thread", which is
              why the MODE ROW still renders above it (the mock hides it; the mock is
              wrong: it is the app's primary navigation and the only way back to capture). */}
          {carry && carry.total > 0 && (
            <output className="omni-carry">
              <span className="omni-carry-n">
                {carry.answered} of {carry.total}
              </span>
              {carry.answered === 0
                ? "answered — answer above, or just reply"
                : "answered — rides with your next send"}
            </output>
          )}

          {queued && (
            <DictatePill
              text="Queued · sends when jerv finishes"
              action={onStop ? "Send now" : undefined}
              onAction={onStop}
              onDismiss={() => setQueued(false)}
            />
          )}
          <DictationStrip dictation={dictation} />
          {composerRefs && onDropRef && <ComposerRefRows refs={composerRefs} onDrop={onDropRef} />}

          <textarea
            ref={inputRef}
            className={`composer-input${queued ? " composer-queued" : ""}`}
            // The CSS floor decides the empty height (two lines, one on a short landscape
            // screen); the browser's default of two rows would otherwise outvote a lower one.
            rows={1}
            // Held only once the keyboard is actually changing a word (an update), not on a
            // bare compositionstart: Gboard opens one just for a caret resting in a word,
            // which would otherwise hold every phrase back.
            onCompositionUpdate={() => {
              composing.current = true;
              if (composeIdle.current) clearTimeout(composeIdle.current);
              composeIdle.current = setTimeout(flushHeld, COMPOSE_STALE_MS);
            }}
            onCompositionEnd={() => {
              // After React has taken the committed word, so the caret is where it ended.
              setTimeout(() => flushHeld(), 0);
            }}
            onBlur={() => flushHeld()}
            onPaste={onPaste}
            placeholder={
              composerRefs?.some((r) => r.kind === "fix")
                ? "Fix it here, then send…"
                : composerRefs?.length
                  ? "Say something about it…"
                  : (placeholder ?? meta.placeholder)
            }
            value={text}
            onChange={(e) =>
              typed(e.target.value, e.target.selectionStart ?? e.target.value.length)
            }
            aria-label="Composer"
          />
          {/* New words fade in, dictated, typed or pasted, as a streaming reply's do. */}
          <BoxFade box={inputRef} text={text} />

          {apptRef && (
            <div className="staged-files">
              <button
                type="button"
                className="chip chip-staged chip-appt"
                onClick={onClearApptRef}
                aria-label={`Remove appointment ${apptRef.title}`}
              >
                <svg viewBox="0 0 24 24" aria-hidden="true">
                  <path d="M8 2v4M16 2v4M3 9h18M5 5h14a1 1 0 0 1 1 1v13a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1z" />
                </svg>
                {apptRef.title} ×
              </button>
            </div>
          )}

          {files.length > 0 && (
            <div className="staged-files">
              {files.map((file, index) => {
                const kind = attachmentKind(file.type);
                const FileGlyph = kind === "img" ? ImageIcon : FileIcon;
                return (
                  <Fragment key={`${file.name}-${index}`}>
                    <button
                      type="button"
                      className={`chip chip-staged att-${kind}`}
                      onClick={() => setFiles((prev) => prev.filter((_, i) => i !== index))}
                      aria-label={`Remove ${file.name}`}
                    >
                      <FileGlyph size={12} /> {file.name} ×
                    </button>
                    {markupChips && kind === "img" && (
                      <button
                        type="button"
                        className="chip-markup"
                        onClick={() => setMarking(file)}
                        aria-label={`Mark up ${file.name}`}
                      >
                        <span className="chip chip-staged">
                          <PencilIcon size={12} /> Mark up
                        </span>
                      </button>
                    )}
                  </Fragment>
                );
              })}
            </div>
          )}

          {marking && (
            <MarkupSheet
              file={marking}
              onCancel={() => setMarking(null)}
              onDelete={() => {
                setFiles((prev) => prev.filter((f) => f !== marking));
                setMarking(null);
              }}
              onDone={(marked) => {
                setFiles((prev) => prev.map((f) => (f === marking ? marked : f)));
                if (marked !== marking) onMarked?.(marking, marked);
                setMarking(null);
              }}
            />
          )}

          {/* Vision off on a conversation mode just hides the paperclip — no stand-in
            line (capture modes always keep their attach). */}
          {contextUsage &&
            slotsOpen &&
            contextSessionId &&
            // Out of the box, like ShelveChoice: the floating box's backdrop-filter makes it
            // the containing block for anything fixed inside it, which squashed the sheet's
            // scrim into the composer.
            createPortal(
              <ContextSheet
                sessionId={contextSessionId}
                usage={contextUsage}
                onClose={() => setSlotsOpen(false)}
                compactRequested={compactRequested}
                onCompactRequest={onCompactRequest}
              />,
              document.body,
            )}
          <div className="composer-foot">
            {contextUsage && (
              <ContextMeter
                usage={contextUsage}
                prefill={prefill}
                open={slotsOpen}
                onToggle={contextSessionId ? () => setSlotsOpen(true) : undefined}
              />
            )}
            {modelLabel && (
              <span className="model-pill" title={`This conversation runs on ${modelLabel}`}>
                <BotIcon size={12} />
                {modelLabel}
              </span>
            )}
            {planStatus &&
              PLAN_PILL_LABELS[planStatus] &&
              (onPlanPillTap ? (
                <button
                  type="button"
                  className={`plan-pill flag-${planStatus}`}
                  title="jerv's plan for this conversation — tap for status"
                  onClick={onPlanPillTap}
                >
                  <span className="plan-pill-dot" aria-hidden="true" />
                  {PLAN_PILL_LABELS[planStatus]}
                </button>
              ) : (
                <span
                  className={`plan-pill flag-${planStatus}`}
                  title="jerv's plan for this conversation"
                >
                  <span className="plan-pill-dot" aria-hidden="true" />
                  {PLAN_PILL_LABELS[planStatus]}
                </span>
              ))}
            {footPill}
            <div className="foot-icons">
              {/* The radio icon moved to the top bar, beside the vitals: this row is
                  controls you reach for, and a held lease is a readout of what the box
                  is doing. See TopBar. */}
              {onCamera && (
                <button type="button" className="icon-btn" aria-label="Camera" onClick={onCamera}>
                  <CameraIcon size={24} />
                </button>
              )}
              {attachEnabled && (
                <button
                  type="button"
                  className="icon-btn"
                  aria-label="Attach files"
                  onClick={() => fileInputRef.current?.click()}
                >
                  <ClipIcon size={24} />
                </button>
              )}
              {!micLive && (micAlways || micShown) && dictation.supported && (
                <button
                  key="mic"
                  type="button"
                  // Plain, like the paperclip: the filled mic is for listening only.
                  className="icon-btn"
                  aria-label="Start listening"
                  aria-pressed={false}
                  {...keepsFocus}
                  onClick={() => dictation.start()}
                >
                  <MicIcon size={22} />
                </button>
              )}
              {micLive && (
                // Once listening, the mic sits beside Send as its switch: a tap pauses (the
                // words so far stay put) and another resumes. Send keeps its spot, so a turn
                // goes with one tap whether or not the mic is on. It shows listening from the
                // tap, before the mic has opened, and a tap then calls the open off.
                <button
                  key="mic"
                  type="button"
                  {...micLook(dictation)}
                  aria-label={
                    dictation.state === "paused" && !dictation.opening
                      ? "Resume listening"
                      : "Pause listening"
                  }
                  aria-pressed={dictation.state === "listening" || dictation.opening}
                  {...keepsFocus}
                  onClick={() => {
                    if (dictation.state === "paused" && !dictation.opening) dictation.resume();
                    else dictation.pause();
                  }}
                >
                  <MicIcon size={22} />
                </button>
              )}
              {showStop && (
                // While a turn streams an empty box's send button becomes Stop — one tap
                // aborts the run (the partial answer above stays put, settled as "Stopped").
                // Held, it shows (or hides) the mic instead, so the next turn can be spoken
                // while this one is still being written.
                <button
                  key="stop"
                  type="button"
                  className={`icon-btn stop-btn${hold.holding ? " holding" : ""}`}
                  aria-label="Stop generating"
                  disabled={stopSettling}
                  {...hold.props(onStop)}
                >
                  <StopIcon size={24} />
                </button>
              )}
              {!showStop && (
                // Held, send shows the mic beside it, or hides it again, so it stays live on
                // an empty box wherever the browser can dictate (aria-disabled says it has
                // nothing to send); a tap still only sends.
                <button
                  key="send"
                  type="button"
                  className={`icon-btn send-btn${hold.holding ? " holding" : ""}`}
                  aria-label={
                    sendMidTurn ? "Send to jerv now" : busy ? "Send when jerv finishes" : "Send"
                  }
                  aria-disabled={nothingToSend || undefined}
                  disabled={(busy && nothingToSend) || (nothingToSend && !canHold)}
                  {...hold.props(tapSend)}
                >
                  <SendIcon size={24} />
                </button>
              )}
            </div>
          </div>

          <input
            ref={fileInputRef}
            type="file"
            multiple
            hidden
            onChange={(e) => {
              stageFiles(e.target.files);
              e.target.value = "";
            }}
          />
          {pasting &&
            // Out of the composer's stacking context, like ShelveChoice below.
            createPortal(
              <PasteChoice
                text={pasting.text}
                onAttach={() => {
                  const file = pastedFile(
                    pasting.text,
                    files.map((f) => f.name),
                  );
                  setFiles((prev) => [...prev, file]);
                  setPasting(null);
                  // The sheet took focus; give it back so the phone's keyboard stays up.
                  inputRef.current?.focus();
                }}
                onPaste={() => {
                  pasteAsText(pasting);
                  setPasting(null);
                  inputRef.current?.focus();
                }}
                onCancel={() => {
                  setPasting(null);
                  inputRef.current?.focus();
                }}
              />,
              document.body,
            )}
          {asking.length > 0 &&
            onShelve &&
            // Out of the composer's stacking context, so the sheet covers the whole screen.
            createPortal(
              <ShelveChoice
                files={asking}
                onShelve={() => {
                  onShelve(asking);
                  setAsking([]);
                }}
                onSend={() => {
                  setFiles((prev) => [...prev, ...asking]);
                  setAsking([]);
                }}
                onCancel={() => setAsking([])}
              />,
              document.body,
            )}
        </div>
      </div>
    </div>
  );
}

// Amber once the chat is past the level where compacting is suggested, the warning hue
// once its next turn will compact by itself: on a 1M window those come at 384k and 512k, far
// below any share of the window that would otherwise look worth a warning. A cloud chat tints
// at the same 60% / 80% (it was 70% / 90%) though its replay budget is its own: the meter has
// no route to tell them apart, and on a cloud window that is still just "getting full".
export function fillLevel(used: number, window: number, override?: CompactOverride): string {
  if (window <= 0) return "";
  const levels = compactLevels(window, override);
  return used >= levels.force ? "high" : used >= levels.suggest ? "mid" : "";
}

// The live context-usage meter in the composer foot: a thin fill bar plus
// "used / window" and a percentage, so the owner can see how full the model's
// context is getting. It tints toward the warning hue at the chat's compaction levels —
// calm until it actually matters. Tapping it opens the Context sheet: every slot of the shared
// KV pool with which hold this chat, and the prompt caches saved on the SSD.
const readLevels = async (): Promise<CompactOverride> => {
  const s = await api.getSettings();
  return {
    suggest: s.llm_compact_suggest_tokens ?? null,
    force: s.llm_compact_force_tokens ?? null,
  };
};

/** Where a prompt read stands, from the box's exact counts when it sends them and its
 * fraction otherwise. The counts cover the new part only: the cached prefix was never read,
 * and on most turns it is ~96% of the prompt, so a bar over the whole prompt would sit full. */
export function prefillProgress(load: ModelLoad): {
  frac: number | null;
  read: number | null;
  total: number | null;
} {
  const { prompt_tokens: prompt, cached_tokens: cached, read_tokens: read } = load;
  if (prompt != null && cached != null && read != null && prompt > cached) {
    const total = prompt - cached;
    const done = Math.min(Math.max(read - cached, 0), total);
    return { frac: done / total, read: done, total };
  }
  const pct = load.percent;
  return { frac: pct == null ? null : Math.min(Math.max(pct, 0), 1), read: null, total: null };
}

function ContextMeter({
  usage,
  prefill,
  open,
  onToggle,
  loadLevels = readLevels,
}: {
  usage: ContextUsage;
  prefill?: ModelLoad | null | undefined;
  open: boolean;
  /** Injected in tests; the settings read otherwise. */
  loadLevels?: () => Promise<CompactOverride>;
  /** Absent with no chat to read: the meter is a plain readout, not a sheet opener. */
  onToggle?: (() => void) | undefined;
}): ReactNode {
  const frac = usage.window > 0 ? Math.min(usage.used / usage.window, 1) : 0;
  const pct = Math.round(frac * 100);
  // The carried-forward floor, clamped under the peak so the solid segment never
  // overruns the transient one it sits on (window guards a zero/garbage window).
  const baseFrac = usage.window > 0 ? Math.min(usage.base / usage.window, frac) : 0;
  const basePct = Math.round(baseFrac * 100);
  // The owner's own levels (set in Server settings), read on mount and again each time the
  // Context sheet closes.
  const [override, setOverride] = useState<CompactOverride | undefined>();
  useEffect(() => {
    if (open) return;
    let stale = false;
    loadLevels()
      .then((o) => {
        if (!stale) setOverride(o);
      })
      .catch(() => {
        // Unread: the meter keeps the levels it had, or the window's defaults.
      });
    return () => {
      stale = true;
    };
  }, [open, loadLevels]);
  const level = fillLevel(usage.used, usage.window, override);
  const transient = Math.max(usage.used - usage.base, 0);
  const fmt = (n: number) => fmtContext(n, usage.window);
  const reading = prefill?.kind === "prefill" ? prefillProgress(prefill) : null;
  if (reading) {
    // The owner's pick C, minus the word: the dotted lane is the new prompt and the fill is how
    // much of it is read, so the label needs only the counts.
    const readPct = reading.frac == null ? null : Math.round(reading.frac * 100);
    const counts =
      reading.read != null && reading.total != null
        ? `${fmt(reading.read)}/${fmt(reading.total)}`
        : null;
    const label = [counts, readPct == null ? null : `${readPct}%`].filter(Boolean).join(" · ");
    return (
      <button
        type="button"
        className={`ctx-meter ctx-prefill${level ? ` ctx-${level}` : ""}`}
        aria-haspopup={onToggle ? "dialog" : undefined}
        aria-expanded={onToggle ? open : undefined}
        aria-label={`Reading the prompt${label ? `: ${label}` : ""}.${onToggle ? " Opens the context sheet" : ""}`}
        onClick={onToggle}
      >
        {/* Keyed by the read's start, so a new read (the next round of a tool loop, or the
            plain meter's spans) mounts fresh instead of easing its fill back down to 0. */}
        <span className="ctx-bar" aria-hidden="true" key={`read-${prefill?.at_ms}`}>
          <span className="ctx-fill ctx-fill-lane" style={{ width: "100%" }} />
          <span className="ctx-fill ctx-fill-read" style={{ width: `${readPct ?? 0}%` }} />
        </span>
        {label && <span className="ctx-text">{label}</span>}
      </button>
    );
  }
  return (
    <button
      type="button"
      className={`ctx-meter${level ? ` ctx-${level}` : ""}`}
      aria-haspopup={onToggle ? "dialog" : undefined}
      aria-expanded={onToggle ? open : undefined}
      aria-label={`Context used: ${usage.used} of ${usage.window} tokens (${pct}%) — ${usage.base} carried, ${transient} this turn.${onToggle ? " Opens the context sheet" : ""}`}
      title={`${usage.base.toLocaleString()} carried + ${transient.toLocaleString()} this turn / ${usage.window.toLocaleString()} tokens`}
      onClick={onToggle}
    >
      {/* Two stacked fills: the lighter peak reaches `pct`, the solid base layers over
          its left to `basePct`. The base is painted last so it sits on top. */}
      <span className="ctx-bar" aria-hidden="true">
        <span className="ctx-fill ctx-fill-peak" style={{ width: `${pct}%` }} />
        <span className="ctx-fill ctx-fill-base" style={{ width: `${basePct}%` }} />
      </span>
      <span className="ctx-text">
        {fmt(usage.used)}/{fmt(usage.window)} · {pct}%
      </span>
    </button>
  );
}

/** A paste held for the big-paste question: its text, the box as it was then, and the selection
 * it would have replaced. */
interface HeldPaste {
  text: string;
  at: string;
  s: number;
  e: number;
}

/** A big paste: as a text file staged with the message (the default), or into the box as typed
 * text. Either way jerv reads it this turn; the file keeps the box short and the bubble tidy. */
function PasteChoice({
  text,
  onAttach,
  onPaste,
  onCancel,
}: {
  text: string;
  onAttach: () => void;
  onPaste: () => void;
  onCancel: () => void;
}) {
  const lines = lineCount(text);
  return (
    <Sheet title="Attach this paste as a text file?" onClose={onCancel}>
      <ul className="shelve-files">
        <li>
          {lines.toLocaleString()} {lines === 1 ? "line" : "lines"} · {text.length.toLocaleString()}{" "}
          characters
        </li>
      </ul>
      <p className="paste-note">
        jerv reads it either way. As a file it rides with your message as a chip, and the box stays
        short.
      </p>
      <div className="shelve-btns">
        <button type="button" className="shelve-btn" onClick={onPaste}>
          Paste as text
        </button>
        <button type="button" className="shelve-btn shelve-btn-go" onClick={onAttach}>
          Attach as file
        </button>
      </div>
    </Sheet>
  );
}

/** How jerv should get a video, a track or a big file picked in the composer: on the shelf,
 * named but never loaded (the default), or with the message, where jerv reads it this turn. */
function ShelveChoice({
  files,
  onShelve,
  onSend,
  onCancel,
}: {
  files: File[];
  onShelve: () => void;
  onSend: () => void;
  onCancel: () => void;
}) {
  const [shelve, setShelve] = useState(true);
  const mb = (n: number) => `${Math.max(0.1, n / (1024 * 1024)).toFixed(1)} MB`;
  const one = files.length === 1;
  return (
    <Sheet
      title={one ? "How should jerv get this?" : "How should jerv get these?"}
      onClose={onCancel}
    >
      <ul className="shelve-files">
        {files.map((f) => (
          <li key={`${f.name}-${f.size}-${f.lastModified}`}>
            {f.name || "file"} · {mb(f.size)}
          </li>
        ))}
      </ul>
      <fieldset className="shelve-opts" aria-label="How jerv gets it">
        <label className={`shelve-opt${shelve ? " on" : ""}`}>
          <input
            type="radio"
            name="shelve-choice"
            className="shelve-radio"
            checked={shelve}
            onChange={() => setShelve(true)}
          />
          <span className="shelve-text">
            <b>Just add to Artifacts</b>
            <small>
              jerv sees {one ? "its" : "their"} name, not {one ? "its" : "their"} contents. Good for
              casting, sharing or keeping.
            </small>
          </span>
        </label>
        <label className={`shelve-opt${shelve ? "" : " on"}`}>
          <input
            type="radio"
            name="shelve-choice"
            className="shelve-radio"
            checked={!shelve}
            onChange={() => setShelve(false)}
          />
          <span className="shelve-text">
            <b>Send with my message</b>
            <small>
              jerv reads or watches {one ? "it" : "them"} this turn. A long video costs context.
            </small>
          </span>
        </label>
      </fieldset>
      <div className="shelve-btns">
        <button type="button" className="shelve-btn" onClick={onCancel}>
          Cancel
        </button>
        <button
          type="button"
          className="shelve-btn shelve-btn-go"
          onClick={shelve ? onShelve : onSend}
        >
          {shelve ? "Add" : "Attach"}
        </button>
      </div>
    </Sheet>
  );
}
