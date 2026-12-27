// Opening a chat at the turn where a watch was set (docs/plans/WIDGETS_PLAN.md §7, the watch
// UI): a tap on a watch in the Tasks tab, the Tasks page, the floating watch button or its push
// asks for it here, the chat opens as it always does, and the transcript scrolls to the watch's
// receipt card once that card is drawn. The receipt names its watch (`data-watch`), so the watch
// id is the whole jump target: the first card naming it is the turn that set it up.

import { useEffect } from "react";

interface Pending {
  session: string;
  watch: string;
  at: number;
}

/** How long a jump waits for its chat to open and its receipt to draw before giving up, so a
 *  jump asked for and never landed can't pull the view somewhere later. */
export const JUMP_WAIT_MS = 12_000;
const FLASH_MS = 1600;

let pending: Pending | null = null;
const listeners = new Set<() => void>();

/** Ask for chat `session` to land on watch `watch`'s receipt the next time it is shown. */
export function requestWatchJump(session: string, watch: string): void {
  pending = { session, watch, at: Date.now() };
  for (const l of listeners) l();
}

/** The watch a jump into `session` waits for, if one does and it hasn't run out. */
export function pendingWatchJump(session: string | undefined, now = Date.now()): string | null {
  if (!pending || !session || pending.session !== session) return null;
  if (now - pending.at > JUMP_WAIT_MS) {
    pending = null;
    return null;
  }
  return pending.watch;
}

export function clearWatchJump(): void {
  pending = null;
}

/** The first receipt card in `chat` naming `watch`: where it was set. */
export function receiptOf(chat: ParentNode, watch: string): HTMLElement | null {
  return chat.querySelector<HTMLElement>(`[data-watch="${CSS.escape(watch)}"]`);
}

/** Lands the open chat on a pending jump's receipt: tried when the chat or its transcript
 *  changes, and every few hundred ms meanwhile (the card draws after the transcript). `onLand`
 *  runs first, so the chat stops following its foot before it is scrolled. */
export function useWatchJump(
  chat: HTMLElement | null,
  session: string | undefined,
  turns: number,
  onLand: () => void,
): void {
  // biome-ignore lint/correctness/useExhaustiveDependencies: turns is the re-try trigger
  useEffect(() => {
    if (!chat || !session) return;
    let timer: number | undefined;
    const tryLand = (): boolean => {
      const watch = pendingWatchJump(session);
      if (watch === null) return true;
      const el = receiptOf(chat, watch);
      if (!el) return false;
      clearWatchJump();
      onLand();
      const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
      el.scrollIntoView?.({ block: "center", behavior: still ? "auto" : "smooth" });
      el.classList.add("msg-flash");
      window.setTimeout(() => el.classList.remove("msg-flash"), FLASH_MS);
      return true;
    };
    const again = () => {
      window.clearInterval(timer);
      if (tryLand()) return;
      timer = window.setInterval(() => {
        if (tryLand()) window.clearInterval(timer);
      }, 250);
    };
    again();
    listeners.add(again);
    return () => {
      listeners.delete(again);
      window.clearInterval(timer);
    };
  }, [chat, session, turns, onLand]);
}

/** The watch a push into chat `session` was about: the chat's watch whose newest push is later
 *  than the chat's last turn (a wake's turn comes after its push, and then the chat's foot is
 *  where to land). Null when no watch there pushed since, and when the chat's row wasn't read
 *  (`lastActive` undefined): with nothing to measure "since" by, every old push would pass. */
export function pushedWatch(
  watches: readonly { id: string; session_id: string; last_push_at?: string | null }[],
  session: string,
  lastActive: string | undefined,
): string | null {
  if (lastActive === undefined) return null;
  const since = Date.parse(lastActive);
  if (Number.isNaN(since)) return null;
  let best: { id: string; at: number } | null = null;
  for (const w of watches) {
    if (w.session_id !== session || !w.last_push_at) continue;
    const at = Date.parse(w.last_push_at);
    if (Number.isNaN(at) || at <= since) continue;
    if (!best || at > best.at) best = { id: w.id, at };
  }
  return best?.id ?? null;
}
