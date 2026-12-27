// The Tasks page's *Watching* view (docs/plans/WIDGETS_PLAN.md §7, W4): how many watches run on
// the box and in which chats, one line per chat that opens it. Only the count and the chats: a
// watch's rows, with Pause and Stop, live in its chat's Tasks tab.

import type { ReactNode } from "react";
import type { BoxWatch } from "../api/client";
import { ChevronRightIcon } from "../components/icons";

/** The box's cap on watches, as the server counts it (watches.MAX_ON_BOX). */
export const BOX_MAX = 10;

interface ChatGroup {
  id: string;
  title: string;
  agent: string;
  watches: BoxWatch[];
}

/** Every chat holding a watch, in the order the box listed them (newest watch first). */
export function byChat(rows: BoxWatch[]): ChatGroup[] {
  const groups = new Map<string, ChatGroup>();
  for (const w of rows) {
    const g = groups.get(w.session_id) ?? {
      id: w.session_id,
      title: w.chat_title,
      agent: w.agent,
      watches: [],
    };
    g.watches.push(w);
    groups.set(w.session_id, g);
  }
  return [...groups.values()];
}

function standing(g: ChatGroup): string {
  const names = g.watches.map((w) => w.name || "a widget").join(", ");
  const paused = g.watches.filter((w) => w.state === "paused").length;
  const failing = g.watches.filter((w) => w.failing).length;
  const asking = g.watches.filter((w) => w.state === "asking").length;
  return [
    names,
    paused ? `${paused} paused` : "",
    asking ? `${asking} waits for your OK` : "",
    failing ? `${failing} failing` : "",
  ]
    .filter(Boolean)
    .join(" · ");
}

export function WatchingSection({
  rows,
  onOpenChat,
}: {
  rows: BoxWatch[];
  onOpenChat: (sessionId: string, agent: string) => void;
}): ReactNode {
  const groups = byChat(rows);
  return (
    <section className="tw" aria-label="Watching">
      <p className="tw-lead">
        {rows.length} of {BOX_MAX} watches on the box, in {groups.length}{" "}
        {groups.length === 1 ? "chat" : "chats"}. Pause or stop one in its chat’s Tasks tab.
      </p>
      <div className="tw-list">
        {groups.map((g) => (
          <button
            key={g.id}
            type="button"
            className="tw-row"
            onClick={() => onOpenChat(g.id, g.agent)}
          >
            <span className="tw-meta">
              <b>{g.title || "Untitled chat"}</b>
              <small>{standing(g)}</small>
            </span>
            <span className="tw-n">{g.watches.length}</span>
            <ChevronRightIcon size={16} />
          </button>
        ))}
      </div>
    </section>
  );
}
