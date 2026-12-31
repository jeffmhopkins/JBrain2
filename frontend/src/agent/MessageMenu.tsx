// The message menu (owner 2026-12-24, docs/mocks/message-menu/): a long-press on a message opens
// the link popover's box with one row of actions — Copy, Quote, Edit (the owner's own messages
// only) and Read aloud. A quote rides the next send by reference and is drawn as a hook line, the
// way a helper's files hook off jerv's card.
import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { CheckIcon, CopyIcon, PencilIcon, SpeakerIcon } from "../components/icons";
import { type BackRef, type ComposerRef, ago, plain } from "./messageRefs";
import type { MessageRef } from "./types";

/** How long a press is held before the menu opens; a phone's own long-press comes later. */
const HOLD_MS = 450;
/** A finger that moves this far is scrolling, not holding. */
const SLOP_PX = 10;
const GAP = 10;
const EDGE = 12;
const POP_MAX_W = 560;
/** Room the box needs below its message before it goes above instead. */
const POP_H = 170;
// Inside a message these keep their own taps: a link, a step's disclosure, a card's button.
const OWN_TAPS =
  "a, button, input, textarea, select, summary, label, [role='button'], [role='link']";

export interface MenuOpen {
  index: number;
  bubble: HTMLElement;
  /** Where the press landed, as an offset from the bubble's top: a reply taller than the screen
   * gets its menu where the finger was, not at an edge that may be off screen. */
  at: number;
  /** The press's offset from the bubble's left: "Select" starts on the word under the finger. */
  ax: number;
}

/** Long-press (or right-click) on any `[data-msg]` bubble inside `chat` opens the menu. One
 * listener for the whole chat, so a long transcript adds no handler per message. */
export function useMessageLongPress(
  chat: HTMLElement | null,
  onOpen: (open: MenuOpen) => void,
): void {
  const openRef = useRef(onOpen);
  openRef.current = onOpen;
  useEffect(() => {
    if (!chat) return;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let start: { x: number; y: number } | null = null;
    // The press opened the menu: the click a finger's release sends after it is not a tap.
    let fired = false;
    const target = (e: Event): HTMLElement | null => {
      const t = e.target instanceof Element ? e.target : null;
      if (!t || t.closest(OWN_TAPS)) return null;
      const bubble = t.closest<HTMLElement>("[data-msg]");
      // A message being selected keeps the phone's own long-press, for its selection handles.
      if (bubble?.hasAttribute(SELECTING)) return null;
      return bubble && chat.contains(bubble) ? bubble : null;
    };
    const cancel = () => {
      if (timer) clearTimeout(timer);
      timer = null;
      start = null;
    };
    const open = (bubble: HTMLElement, x: number, y: number) => {
      fired = true;
      document.getSelection()?.removeAllRanges();
      const r = bubble.getBoundingClientRect();
      openRef.current({ index: Number(bubble.dataset.msg), bubble, at: y - r.top, ax: x - r.left });
    };
    const down = (e: PointerEvent) => {
      fired = false;
      // A mouse has its right-click for the menu, and its held press for selecting text.
      if (e.button > 0 || e.pointerType === "mouse") return;
      const bubble = target(e);
      if (!bubble) return;
      cancel();
      start = { x: e.clientX, y: e.clientY };
      const x = e.clientX;
      const y = e.clientY;
      timer = setTimeout(() => {
        timer = null;
        try {
          navigator.vibrate?.(12);
        } catch {}
        open(bubble, x, y);
      }, HOLD_MS);
    };
    const move = (e: PointerEvent) => {
      if (start && Math.hypot(e.clientX - start.x, e.clientY - start.y) > SLOP_PX) cancel();
    };
    const menu = (e: MouseEvent) => {
      const bubble = target(e);
      if (!bubble) return;
      // Always taken inside a message: the phone's own menu and text selection would open
      // over this one a beat after it.
      e.preventDefault();
      cancel();
      if (!fired) open(bubble, e.clientX, e.clientY);
    };
    const click = (e: MouseEvent) => {
      if (!fired) return;
      fired = false;
      e.preventDefault();
      e.stopPropagation();
    };
    chat.addEventListener("pointerdown", down);
    chat.addEventListener("pointermove", move);
    chat.addEventListener("pointerup", cancel);
    chat.addEventListener("pointercancel", cancel);
    chat.addEventListener("scroll", cancel, { passive: true });
    chat.addEventListener("contextmenu", menu);
    chat.addEventListener("click", click, true);
    return () => {
      cancel();
      chat.removeEventListener("pointerdown", down);
      chat.removeEventListener("pointermove", move);
      chat.removeEventListener("pointerup", cancel);
      chat.removeEventListener("pointercancel", cancel);
      chat.removeEventListener("scroll", cancel);
      chat.removeEventListener("contextmenu", menu);
      chat.removeEventListener("click", click, true);
    };
  }, [chat]);
}

const SELECTING = "data-selecting";

/** "Select" (owner, 12-25: the hold opens this menu, so it no longer selects): the message turns
 * selectable again, alone, with the pressed word already chosen, and the phone's own handles and
 * Copy bar take it from there. A tap anywhere outside the message ends it. */
export function startSelecting(bubble: HTMLElement, x: number, y: number): void {
  bubble.setAttribute(SELECTING, "");
  const sel = document.getSelection();
  const word = wordAt(bubble, x, y);
  if (sel && word) {
    sel.removeAllRanges();
    sel.addRange(word);
  }
  const end = (e: PointerEvent) => {
    if (e.target instanceof Node && bubble.contains(e.target)) return;
    document.removeEventListener("pointerdown", end, true);
    bubble.removeAttribute(SELECTING);
    const s = document.getSelection();
    if (s?.anchorNode && bubble.contains(s.anchorNode)) s.removeAllRanges();
  };
  document.addEventListener("pointerdown", end, true);
}

function wordAt(bubble: HTMLElement, x: number, y: number): Range | null {
  const doc = document as Document & {
    caretPositionFromPoint?: (x: number, y: number) => { offsetNode: Node; offset: number } | null;
  };
  const pos = doc.caretPositionFromPoint?.(x, y);
  const caret = pos
    ? { node: pos.offsetNode, offset: pos.offset }
    : (() => {
        const r = document.caretRangeFromPoint?.(x, y);
        return r ? { node: r.startContainer, offset: r.startOffset } : null;
      })();
  if (!caret || !(caret.node instanceof Text) || !bubble.contains(caret.node)) return null;
  const text = caret.node.data;
  for (const seg of new Intl.Segmenter(undefined, { granularity: "word" }).segment(text)) {
    const end = seg.index + seg.segment.length;
    if (seg.isWordLike && caret.offset >= seg.index && caret.offset <= end) {
      const range = document.createRange();
      range.setStart(caret.node, seg.index);
      range.setEnd(caret.node, end);
      return range;
    }
  }
  return null;
}

interface Place {
  left: number;
  width: number;
  top?: number;
  bottom?: number;
  caret: number;
}

/** Under the message (or over it, near the foot of the screen), as wide as the chat column and
 * with its caret 40px in from the bubble's own side (the mock's one-row layout). */
export function placeMenu(
  r: { top: number; bottom: number; left: number; right: number; height: number },
  column: { left: number; right: number; top: number; bottom: number },
  mine: boolean,
  at: number,
  vh: number,
): Place {
  const width = Math.min(POP_MAX_W, column.right - column.left - 2 * EDGE);
  const left = mine
    ? Math.max(column.left + EDGE, r.right - width)
    : Math.max(column.left + EDGE, Math.min(r.left, column.right - EDGE - width));
  const side = mine ? r.right - left - 40 - 12 : r.left - left + 40;
  const caret = Math.max(14, Math.min(width - 26, side));
  // A message taller than half the screen is anchored at the finger instead.
  const tall = r.height > vh / 2;
  const top = tall ? r.top + at : r.top;
  const bottom = tall ? r.top + at : r.bottom;
  // Measured against the chat column, not the screen: a box under the last message would
  // otherwise land on the composer.
  const below = Math.min(vh, column.bottom) - bottom - GAP;
  const above = top - Math.max(0, column.top) - GAP;
  return below >= POP_H || below >= above
    ? { left, width, top: bottom + GAP, caret }
    : { left, width, bottom: vh - top + GAP, caret };
}

export function MessageMenu({
  open,
  chat,
  mine,
  who,
  text,
  canEdit,
  canQuote = true,
  reading,
  onRead,
  onQuote,
  onEdit,
  onSelect,
  onClose,
}: {
  open: MenuOpen;
  chat: HTMLElement;
  mine: boolean;
  /** "You · 2m", "jerv · now": the box's title line. */
  who: string;
  text: string;
  canEdit: boolean;
  canQuote?: boolean;
  /** Whether this message is being read aloud now; null when the chat has no voice. */
  reading: boolean | null;
  onRead: () => void;
  onQuote: () => void;
  onEdit: () => void;
  onSelect: () => void;
  onClose: () => void;
}): ReactNode {
  const box = useRef<HTMLDivElement>(null);
  const [copied, setCopied] = useState(false);
  const place = useCallback(() => {
    const c = chat.getBoundingClientRect();
    // The floating composer sits over the chat's foot (`--dock-h`): the box keeps clear of it.
    const dock = Number.parseFloat(getComputedStyle(chat).getPropertyValue("--dock-h")) || 0;
    const column = { left: c.left, right: c.right, top: c.top, bottom: c.bottom - dock };
    return placeMenu(
      open.bubble.getBoundingClientRect(),
      column,
      mine,
      open.at,
      window.innerHeight,
    );
  }, [open, chat, mine]);
  const [where, setWhere] = useState<Place>(place);
  useEffect(() => {
    box.current?.querySelector("button")?.focus({ preventScroll: true });
    // A streaming reply scrolls the chat under the box: it moves with its message, and closes
    // only once that message is gone from view.
    const follow = () => {
      const r = open.bubble.getBoundingClientRect();
      if (!open.bubble.isConnected || r.bottom < 0 || r.top > window.innerHeight) onClose();
      else setWhere(place());
    };
    const key = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.stopPropagation();
      onClose();
    };
    document.addEventListener("scroll", follow, true);
    document.addEventListener("keydown", key, true);
    window.addEventListener("resize", follow);
    return () => {
      document.removeEventListener("scroll", follow, true);
      document.removeEventListener("keydown", key, true);
      window.removeEventListener("resize", follow);
    };
  }, [open, place, onClose]);
  useEffect(() => {
    if (!copied) return;
    const t = setTimeout(onClose, 700);
    return () => clearTimeout(t);
  }, [copied, onClose]);
  const copy = () => {
    navigator.clipboard?.writeText(text).then(
      () => setCopied(true),
      () => onClose(),
    );
  };
  const flat = plain(text);
  // Five actions leave a phone's row too narrow for "Read aloud" (owner: one row, always).
  const full = canQuote && canEdit && reading !== null;
  return createPortal(
    <>
      {/* Any tap outside the box closes it, and goes no further (owner, 2026-12-24). */}
      <button type="button" className="msgmenu-scrim" aria-label="Close menu" onClick={onClose} />
      <div
        role="menu"
        ref={box}
        className="md-linkpop msgmenu"
        aria-label={mine ? "Your message" : "jerv's message"}
        style={{ left: where.left, width: where.width, top: where.top, bottom: where.bottom }}
      >
        <span
          className={where.top !== undefined ? "md-linkpop-caret" : "md-linkpop-caret up"}
          style={{ left: where.caret }}
        />
        <div className="md-linkpop-host">{who}</div>
        <div className="msgmenu-quote">“{flat}”</div>
        <div className="msgmenu-row">
          <button type="button" role="menuitem" className="md-linkpop-btn" onClick={copy}>
            {copied ? <CheckIcon size={14} /> : <CopyIcon size={14} />}
            {copied ? "Copied" : "Copy"}
          </button>
          <button type="button" role="menuitem" className="md-linkpop-btn" onClick={onSelect}>
            <SelectIcon />
            Select
          </button>
          {canQuote && (
            <button type="button" role="menuitem" className="md-linkpop-btn" onClick={onQuote}>
              <QuoteIcon />
              Quote
            </button>
          )}
          {canEdit && (
            <button type="button" role="menuitem" className="md-linkpop-go" onClick={onEdit}>
              <PencilIcon size={14} />
              Edit
            </button>
          )}
          {reading !== null && (
            <button type="button" role="menuitem" className="md-linkpop-btn" onClick={onRead}>
              <SpeakerIcon size={14} />
              {reading ? "Stop" : full ? "Listen" : "Read aloud"}
            </button>
          )}
        </div>
      </div>
    </>,
    document.body,
  );
}

function SelectIcon(): ReactNode {
  return (
    <svg
      width="14"
      height="14"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      aria-hidden="true"
    >
      <path d="M9 4h6M9 20h6M12 4v16" />
    </svg>
  );
}

function QuoteIcon(): ReactNode {
  return (
    <svg
      width="14"
      height="14"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      aria-hidden="true"
    >
      <path d="M17 6H3M21 12H8M21 18H8M3 12v6" />
    </svg>
  );
}

const MARK = { quote: "❝", fix: "✎" } as const;

function refBy(kind: "quote" | "fix", role: "user" | "assistant", at: string | null | undefined) {
  const when = ago(at);
  const who = kind === "fix" ? "corrects your message" : role === "user" ? "from you" : "from jerv";
  return when ? `${who} · ${when}` : who;
}

function RefLine({ kind, text, by }: { kind: "quote" | "fix"; text: string; by: string }) {
  return (
    <>
      <span className="msgref-hook" aria-hidden="true" />
      <span className={`msgref-mark ${kind}`} aria-hidden="true">
        {MARK[kind]}
      </span>
      <span className="msgref-text">{text}</span>
      <span className="msgref-by">{by}</span>
    </>
  );
}

/** The hooks above an owner message: what it quoted or corrected, each a tap from the message
 * it names (`targets[i]` is that message's place, -1 once it is not in this chat any more). */
export function RefHooks({
  refs,
  targets,
  onJump,
  inBubble = false,
}: {
  refs: MessageRef[];
  targets: readonly number[] | undefined;
  onJump: (index: number) => void;
  /** Drawn inside the top of the owner's own bubble, ruled off from his words. */
  inBubble?: boolean;
}): ReactNode {
  return (
    <div className={inBubble ? "msgref-hooks in-bubble" : "msgref-hooks"}>
      {refs.map((r, i) => {
        const to = targets?.[i] ?? -1;
        const go = to >= 0 ? () => onJump(to) : null;
        return go ? (
          // biome-ignore lint/suspicious/noArrayIndexKey: a message's refs never change
          <button key={i} type="button" className={`msgref ${r.kind}`} onClick={go}>
            <RefLine kind={r.kind} text={plain(r.excerpt)} by={refBy(r.kind, r.role, r.at)} />
          </button>
        ) : (
          // biome-ignore lint/suspicious/noArrayIndexKey: a message's refs never change
          <div key={i} className={`msgref gone ${r.kind}`}>
            <RefLine kind={r.kind} text={plain(r.excerpt)} by={refBy(r.kind, r.role, r.at)} />
          </div>
        );
      })}
    </div>
  );
}

/** Under a message a later one quoted: the way back down to that later message. */
export function Backlinks({
  links,
  onJump,
  mine = false,
  edited = false,
}: {
  links: readonly BackRef[];
  onJump: (index: number, note?: string) => void;
  /** Under the owner's own message: on his side, the hook mirrored to curve up into it. */
  mine?: boolean;
  /** That message was also edited: one line says both, not a second label stacked over it. */
  edited?: boolean;
}): ReactNode {
  return (
    <div className={mine ? "msgref-backs mine" : "msgref-backs"}>
      {links.map((b, i) => {
        const when = ago(b.at);
        return (
          // biome-ignore lint/suspicious/noArrayIndexKey: backlinks follow transcript order
          <button
            key={i}
            type="button"
            className="msgref back"
            onClick={() => onJump(b.from, b.note)}
          >
            <span className="msgref-hook" aria-hidden="true" />
            <span className="msgref-text">
              {edited && i === 0 ? "edited · " : ""}
              {b.kind === "fix" ? "✎ you corrected this" : "↩ you quoted this"}
              {when ? ` · ${when}` : ""}
            </span>
          </button>
        );
      })}
    </div>
  );
}

/** The composer's references, above the text box: each with its × to take it back off. */
export function ComposerRefRows({
  refs,
  onDrop,
}: {
  refs: ComposerRef[];
  onDrop: (index: number) => void;
}): ReactNode {
  if (refs.length === 0) return null;
  return (
    <div className="msgref-composer">
      {refs.map((r, i) => (
        // biome-ignore lint/suspicious/noArrayIndexKey: the list is short and edited in place
        <div key={i} className="msgref">
          <span className="msgref-hook" aria-hidden="true" />
          <span className={`msgref-mark ${r.kind}`} aria-hidden="true">
            {MARK[r.kind]}
          </span>
          <span className="msgref-text">{plain(r.text)}</span>
          <span className="msgref-by">
            {r.kind === "fix"
              ? `correcting your message${ago(r.at) ? ` · ${ago(r.at)}` : ""}`
              : refBy(r.kind, r.role, r.at)}
          </span>
          <button
            type="button"
            className="msgref-drop"
            aria-label={r.kind === "fix" ? "Stop correcting that message" : "Remove quote"}
            onClick={() => onDrop(i)}
          >
            ×
          </button>
        </div>
      ))}
    </div>
  );
}

/** Edit in place, for the owner's latest message: Rerun answers it again; while jerv is still
 * answering, the change goes in as a mid-reply message instead. */
export function InlineEdit({
  initial,
  midTurn,
  onCancel,
  onSave,
}: {
  initial: string;
  midTurn: boolean;
  onCancel: () => void;
  onSave: (text: string) => void;
}): ReactNode {
  const [draft, setDraft] = useState(initial);
  const area = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    const el = area.current;
    if (!el) return;
    el.focus();
    el.setSelectionRange(el.value.length, el.value.length);
  }, []);
  const go = () => {
    const t = draft.trim();
    if (t && t !== initial.trim()) onSave(t);
    else onCancel();
  };
  return (
    <div className="msgedit">
      <label className="msgedit-label" htmlFor="msgedit-text">
        {midTurn ? "Change while jerv answers" : "Edit your message"}
      </label>
      <textarea
        id="msgedit-text"
        ref={area}
        rows={3}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Escape") {
            e.stopPropagation();
            onCancel();
          }
        }}
      />
      <p className="msgedit-hint">
        {midTurn
          ? "jerv is still answering. Your change rides in on its next step, the way a mid-reply message does."
          : "Rerun replaces jerv’s reply below. Anything that reply already did, like a note it saved, stays done, and jerv is told so."}
      </p>
      <div className="msgedit-row">
        <button type="button" className="md-linkpop-btn" onClick={onCancel}>
          Cancel
        </button>
        <button type="button" className="md-linkpop-go" onClick={go}>
          {midTurn ? "Send change" : "Rerun"}
        </button>
      </div>
    </div>
  );
}
