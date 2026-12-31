// An approval card's tap, carried as the turn it starts (backend agent/card_answers.py): the
// PWA names what was tapped and the box writes the words, so the chat draws no bubble the owner
// never typed (owner, 2026-12-28); the card shows what was chosen instead.

import type { TranscriptMessage } from "./transcript";

export type CardAnswerKind =
  | "health_once"
  | "health_chat"
  | "location_once"
  | "location_chat"
  | "widget_allow"
  | "widget_kept"
  | "widget_declined"
  | "widget_fix";

export interface CardAnswer {
  kind: CardAnswerKind;
  /** A widget's slug, for a widget's answer. */
  name?: string;
}

// The words those taps posted as the owner's own message before the box wrote them, so a chat
// that already holds such a bubble hides it too. Only these exact sentences, which the cards
// wrote and nobody types word for word.
const LEGACY: Record<string, CardAnswerKind> = {
  "Go ahead and read my health statistics, just this once.": "health_once",
  "Go ahead and read my health statistics in this chat.": "health_chat",
  "Go ahead and read my location history, just this once.": "location_once",
  "Go ahead and read my location history in this chat.": "location_chat",
};
const LEGACY_WIDGET: [RegExp, CardAnswerKind][] = [
  [/^I allowed the widget [a-z0-9][a-z0-9-]{0,39}\. Run it\.$/, "widget_allow"],
  [
    /^Don’t change the widget [a-z0-9][a-z0-9-]{0,39}\. Keep what it fetched before\.$/,
    "widget_kept",
  ],
  [/^Don’t add the widget [a-z0-9][a-z0-9-]{0,39}\.$/, "widget_declined"],
];

const KINDS = new Set<string>([
  "health_once",
  "health_chat",
  "location_once",
  "location_chat",
  "widget_allow",
  "widget_kept",
  "widget_declined",
  "widget_fix",
]);

/** The tap a stored user turn carries: its mark, or for an older chat its exact words. */
export function storedCardAnswer(meta: unknown, text: string): CardAnswerKind | undefined {
  const marked =
    meta && typeof meta === "object" ? (meta as Record<string, unknown>).card_answer : undefined;
  if (typeof marked === "string" && KINDS.has(marked)) return marked as CardAnswerKind;
  const legacy = LEGACY[text];
  if (legacy) return legacy;
  return LEGACY_WIDGET.find(([re]) => re.test(text))?.[1];
}

/** Each card's answer, by the id of the ask it answered: the tap that followed it. */
export function answeredAsks(
  messages: readonly TranscriptMessage[],
  askView: string,
  prefix: "health" | "location",
): Map<string, "once" | "chat"> {
  const out = new Map<string, "once" | "chat">();
  messages.forEach((m, i) => {
    if (m.role !== "assistant") return;
    const view = m.views.findLast((v) => v.view === askView);
    const id = typeof view?.data.ask_id === "string" ? view.data.ask_id : null;
    const tap = messages[i + 1]?.cardAnswer;
    if (id && (tap === `${prefix}_once` || tap === `${prefix}_chat`))
      out.set(id, tap === `${prefix}_once` ? "once" : "chat");
  });
  return out;
}
