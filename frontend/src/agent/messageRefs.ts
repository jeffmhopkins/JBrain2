// The message menu's references (Quote, and Edit on an older message): what the composer
// holds while the owner writes, and how it rides a send. By reference, not pasted text — the
// box resolves each one to its turn (`agent/message_refs.py`) and the bubble draws it as a hook.
import type { ChatRefIn, MessageRef } from "./types";

/** At most this many ride one message; the box refuses more. */
export const MAX_REFS = 4;
/** What a hook line shows of the message it points at. */
const EXCERPT_CHARS = 160;

export interface ComposerRef {
  kind: "quote" | "fix";
  role: "user" | "assistant";
  /** The message's own words, sent so the box can find it when `seq` is not known yet. */
  text: string;
  seq?: number;
  at?: string;
}

/** A reply's words without its markdown, for a one-line excerpt: `**4:35 PM**` reads 4:35 PM. */
export function plain(md: string): string {
  return md
    .replace(/```[^\n]*\n?/g, "")
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/\[[\^=]\d+\]/g, "")
    .replace(/^\s{0,3}(#{1,6}|>|[-*+]|\d+\.)\s+/gm, "")
    .replace(/(\*\*|__|~~|`)/g, "")
    .replace(/(^|\W)[*_](\S(?:[^*_]*\S)?)[*_](?=\W|$)/g, "$1$2")
    .replace(/\s+/g, " ")
    .trim();
}

export function excerpt(text: string): string {
  const flat = plain(text);
  return flat.length > EXCERPT_CHARS ? `${flat.slice(0, EXCERPT_CHARS - 1)}…` : flat;
}

/** A new quote joins the list unless the same message is already there; a correction replaces
 * any other, since one message corrects at most one earlier one. */
export function addRef(refs: ComposerRef[], ref: ComposerRef): ComposerRef[] {
  const same = (r: ComposerRef) =>
    r.role === ref.role && (ref.seq !== undefined ? r.seq === ref.seq : r.text === ref.text);
  const kept = refs.filter((r) => !same(r) && !(ref.kind === "fix" && r.kind === "fix"));
  return [...kept, ref].slice(-MAX_REFS);
}

export function refsIn(refs: ComposerRef[]): ChatRefIn[] {
  return refs.map((r) => ({
    kind: r.kind,
    role: r.role,
    text: r.text,
    ...(r.seq !== undefined ? { seq: r.seq } : {}),
  }));
}

/** What the sent bubble draws before the box's own record comes back on a reload. */
export function shownRefs(refs: ComposerRef[]): MessageRef[] {
  return refs.map((r) => ({
    kind: r.kind,
    role: r.role,
    seq: r.seq ?? null,
    at: r.at ?? null,
    excerpt: excerpt(r.text),
  }));
}

/** A mid-turn note carries no structured refs (it rides a tool result), so its references go
 * in as words the model can read. */
export function midTurnText(text: string, refs: ComposerRef[]): string {
  if (refs.length === 0) return text;
  const lines = refs.map((r) =>
    r.kind === "fix"
      ? `(Correcting my earlier message: “${excerpt(r.text)}”)`
      : `(Quoting ${r.role === "user" ? "my" : "your"} earlier message: “${excerpt(r.text)}”)`,
  );
  return [...lines, text].filter((t) => t !== "").join("\n");
}

/** "1m", "3h", "2d": how long ago a quoted message was written. */
export function ago(at: string | null | undefined, now: number = Date.now()): string {
  if (!at) return "";
  const t = Date.parse(at);
  if (Number.isNaN(t)) return "";
  const s = Math.max(0, Math.round((now - t) / 1000));
  if (s < 60) return "now";
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  if (s < 86400) return `${Math.floor(s / 3600)}h`;
  return `${Math.floor(s / 86400)}d`;
}

/** Which message of `messages` a ref names, looking only above `before` (a message quotes what
 * came before it): by `seq` when both sides know it, else the newest of that role whose words
 * the excerpt opens. -1 when it is not there (rewound, or past a compaction). */
export function refTarget(
  messages: readonly { role: string; text: string; seq?: number }[],
  ref: Pick<MessageRef, "role" | "seq" | "excerpt">,
  before: number,
): number {
  const end = Math.min(before, messages.length);
  if (ref.seq !== null)
    for (let i = end - 1; i >= 0; i--) if (messages[i]?.seq === ref.seq) return i;
  const head = plain(ref.excerpt).replace(/…$/, "");
  for (let i = end - 1; i >= 0; i--) {
    const m = messages[i];
    if (m?.role === ref.role && plain(m.text).startsWith(head)) return i;
  }
  return -1;
}

/** A later message that quoted (or corrected) this one, for the backlink under it. */
export interface BackRef {
  from: number;
  kind: "quote" | "fix";
  at: string | null | undefined;
}

export interface MessageLinks {
  /** Per message, where each of its refs points (-1: not in this chat). */
  targets: (readonly number[] | undefined)[];
  /** Per message, the later messages that point back at it. */
  backs: (readonly BackRef[] | undefined)[];
}

export function messageLinks(
  messages: readonly {
    role: string;
    text: string;
    seq?: number;
    refs?: MessageRef[];
    at?: string;
  }[],
): MessageLinks {
  const targets: (number[] | undefined)[] = [];
  const backs: (BackRef[] | undefined)[] = [];
  messages.forEach((m, i) => {
    if (!m.refs?.length) return;
    const to = m.refs.map((r) => refTarget(messages, r, i));
    targets[i] = to;
    to.forEach((j, k) => {
      // A quote of the message right above it needs no way back: the hook already shows it.
      if (j < 0 || j === i - 1) return;
      const kind = m.refs?.[k]?.kind ?? "quote";
      if (!backs[j]) backs[j] = [];
      backs[j]?.push({ from: i, kind, at: m.at });
    });
  });
  return { targets, backs };
}

/** Keep the previous render's arrays where nothing changed, so a streamed token re-renders no
 * row of a long chat just because its links were worked out again. */
export function steadyLinks(prev: MessageLinks | null, next: MessageLinks): MessageLinks {
  if (!prev) return next;
  const same = <T>(
    a: readonly T[] | undefined,
    b: readonly T[] | undefined,
    eq: (x: T, y: T) => boolean,
  ) =>
    a === b ||
    (a !== undefined &&
      b !== undefined &&
      a.length === b.length &&
      a.every((x, i) => eq(x, b[i] as T)));
  return {
    targets: next.targets.map((t, i) =>
      same(prev.targets[i], t, (x, y) => x === y) ? prev.targets[i] : t,
    ),
    backs: next.backs.map((b, i) =>
      same(prev.backs[i], b, (x, y) => x.from === y.from && x.kind === y.kind && x.at === y.at)
        ? prev.backs[i]
        : b,
    ),
  };
}
