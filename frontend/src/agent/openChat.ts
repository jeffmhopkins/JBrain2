// Opening another chat from inside a reply: a chat jerv links by name, or a row of a results card.

import { createContext } from "react";

/** How a chat opens, and whether it still can. Absent where the transcript is read-only. */
export interface OpenChat {
  open: (id: string) => void;
  has: (id: string) => boolean;
  /** Puts "Ask that chat (…) to " in the composer: the owner's own words still send it, so they
   * are what lets jerv draft the message. Absent where there is no composer. */
  ask?: (id: string) => void;
  /** The chat open now, which can't be asked: a chat never messages itself. */
  here?: string;
  /** Opens the open chat's Settings tab. */
  settings?: () => void;
  /** Opens the open chat's Tasks tab: a future task's card points there for its list. */
  tasks?: () => void;
}

/** The composer's start for asking a chat, matched by the server's "ask that chat" pattern
 * whatever the title's length. */
export const askThisChat = (title: string): string =>
  `Ask that chat (“${title.trim() || "Untitled chat"}”) to `;
export const OpenChatContext = createContext<OpenChat | null>(null);

/** jerv's link to a past chat, `[title](chat:id)`; `chatsearchtools` hands it over ready-made. */
const CHAT_LINKS = /\[([^[\]\n]+)\]\(chat:[^)\n]*\)/g;
const OPEN_CHAT_LINK = /\[([^[\]\n]+)\]\((?:c|ch|cha|chat|chat:[^)\n]*)?$/;

/** The words of a reply with its chat links down to their titles: outside the app the id is noise. */
export const withoutChatLinks = (text: string): string => text.replace(CHAT_LINKS, "$1");

/** A chat link still being written, shown as its title: the id would flash by as text. */
export const settleChatLink = (text: string): string => text.replace(OPEN_CHAT_LINK, "$1");
