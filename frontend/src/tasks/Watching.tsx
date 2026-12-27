// The Tasks page's *Watching* view (docs/plans/WIDGETS_PLAN.md §7): every watch on the box, one
// card each as its chat's Tasks tab draws it (Rows A of docs/mocks/widgets/watch-layouts.html),
// with the chat it lives in. Pause, Resume and Stop work here too, through the receipt's own
// routes; a tap on a card opens its chat at the turn that set it.

import type { ReactNode } from "react";
import { WatchRow } from "../agent/ChatTasks";
import { requestWatchJump } from "../agent/watchJump";
import type { BoxWatch } from "../api/client";

/** How many chats the watches sit in. */
export function chatCount(rows: BoxWatch[]): number {
  return new Set(rows.map((w) => w.session_id)).size;
}

export function WatchingSection({
  rows,
  max,
  onOpenChat,
  onChanged,
}: {
  rows: BoxWatch[];
  /** The box's cap on watches, as the server reports it. */
  max: number;
  onOpenChat: (sessionId: string, agent: string) => void;
  /** Read the list again after a Pause, Resume or Stop. */
  onChanged?: (() => void) | undefined;
}): ReactNode {
  const chats = chatCount(rows);
  return (
    <section className="tw ct-tab" aria-label="Watching">
      <p className="tw-lead">
        {rows.length} of {max} watches on the box, in {chats} {chats === 1 ? "chat" : "chats"}. Tap
        a watch to jump to where you set it up in its chat.
      </p>
      <div className="ct-was">
        {rows.map((w) => (
          <WatchRow
            key={w.id}
            watch={w}
            chatTitle={w.chat_title}
            onChanged={() => onChanged?.()}
            onJump={(x) => {
              requestWatchJump(x.session_id, x.id);
              onOpenChat(x.session_id, x.agent);
            }}
          />
        ))}
      </div>
    </section>
  );
}
