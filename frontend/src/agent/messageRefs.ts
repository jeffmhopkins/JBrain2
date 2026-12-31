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

const WORDED_REF =
  /^\((?:Correcting my earlier message|Quoting (my|your) earlier message): “(.*)”\)$/;

/** `midTurnText` read back: a message whose references went in as words draws them as the
 * same hooks a structured send does, and shows the owner only what he wrote under them. The
 * words stay in the turn, since that is how the model reads them. */
export function wordedRefs(text: string): { refs: MessageRef[]; body: string } {
  const lines = text.split("\n");
  const refs: MessageRef[] = [];
  let k = 0;
  for (; k < lines.length && refs.length < MAX_REFS; k++) {
    const m = WORDED_REF.exec(lines[k] ?? "");
    if (!m) break;
    refs.push({
      kind: m[1] === undefined ? "fix" : "quote",
      role: m[1] === "your" ? "assistant" : "user",
      seq: null,
      at: null,
      excerpt: m[2] ?? "",
    });
  }
  return refs.length ? { refs, body: lines.slice(k).join("\n") } : { refs, body: text };
}

const FOLDED_LEAD =
  /^(?:\((?:Correcting my earlier message|Quoting (?:my|your) earlier message): “.*?”\)\s*)+/;

/** A hook's excerpt without a late note's worded lines: the box clips an excerpt from the
 * stored turn, folded onto one line, so they can open it. */
export function hookText(excerpt: string): string {
  return plain(excerpt).replace(FOLDED_LEAD, "") || plain(excerpt);
}

/** A message's hooks: its own record when it has one, else any it carries as words (a
 * mid-turn note that reached jerv only after the turn ended went on as a message). The words
 * never show either way: they are the model's copy of what the hooks say. */
export function refsOf(m: { role: string; text: string; refs?: MessageRef[] }): {
  refs: MessageRef[];
  body: string;
} {
  if (m.role !== "user") return { refs: m.refs ?? [], body: m.text };
  const worded = wordedRefs(m.text);
  return m.refs?.length ? { refs: m.refs, body: worded.body } : worded;
}

/** The leading worded-reference lines of `text` (with their newline), so an edit of the words
 * under them can put them back on: the box knows them only as words. */
export function wordedLead(text: string): string {
  const { refs, body } = wordedRefs(text);
  return refs.length ? text.slice(0, text.length - body.length) : "";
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
    if (m?.role !== ref.role) continue;
    // A mid-turn ref is seq-less and names a late note by the words under its worded lines.
    if (plain(m.text).startsWith(head) || plain(refsOf(m).body).startsWith(head)) return i;
  }
  return -1;
}

/** A later message that quoted (or corrected) this one, for the backlink under it. */
export interface BackRef {
  from: number;
  kind: "quote" | "fix";
  at: string | null | undefined;
  /** Set when the later message is a mid-turn note inside turn `from`: the jump goes to it. */
  note?: string;
}

export type NoteTargets = Readonly<Record<string, readonly number[]>>;

export interface MessageLinks {
  /** Per message, where each of its refs points (-1: not in this chat). */
  targets: (readonly number[] | undefined)[];
  /** Per message, the later messages that point back at it. */
  backs: (readonly BackRef[] | undefined)[];
  /** Per assistant turn, where each of its mid-turn notes' refs points, by note id. */
  notes: (NoteTargets | undefined)[];
}

export function messageLinks(
  messages: readonly {
    role: string;
    text: string;
    seq?: number;
    refs?: MessageRef[];
    at?: string;
    notes?: readonly { id: string; text: string; sentAt: number; relay?: unknown }[];
  }[],
): MessageLinks {
  const targets: (number[] | undefined)[] = [];
  const backs: (BackRef[] | undefined)[] = [];
  const notes: (Record<string, number[]> | undefined)[] = [];
  const back = (j: number, b: BackRef) => {
    if (!backs[j]) backs[j] = [];
    backs[j]?.push(b);
  };
  messages.forEach((m, i) => {
    for (const n of m.notes ?? []) {
      if (n.relay) continue;
      const { refs } = wordedRefs(n.text);
      if (!refs.length) continue;
      const to = refs.map((r) => refTarget(messages, r, i));
      if (!notes[i]) notes[i] = {};
      (notes[i] as Record<string, number[]>)[n.id] = to;
      // A note sits under jerv's turn, never right under what it names, so every one it
      // points at gets its way back: the "you corrected this" under the message he fixed.
      to.forEach((j, k) => {
        if (j >= 0)
          back(j, {
            from: i,
            kind: refs[k]?.kind ?? "quote",
            at: new Date(n.sentAt).toISOString(),
            note: n.id,
          });
      });
    }
    const { refs } = refsOf(m);
    if (!refs.length) return;
    const to = refs.map((r) => refTarget(messages, r, i));
    targets[i] = to;
    to.forEach((j, k) => {
      // A quote of the message right above it needs no way back: the hook already shows it.
      if (j < 0 || j === i - 1) return;
      back(j, { from: i, kind: refs[k]?.kind ?? "quote", at: m.at });
    });
  });
  return { targets, backs, notes };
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
      same(
        prev.backs[i],
        b,
        (x, y) => x.from === y.from && x.kind === y.kind && x.at === y.at && x.note === y.note,
      )
        ? prev.backs[i]
        : b,
    ),
    notes: next.notes.map((n, i) => {
      const was = prev.notes[i];
      if (was === n || !was || !n) return n;
      const ids = Object.keys(n);
      return ids.length === Object.keys(was).length &&
        ids.every((id) => same(was[id], n[id], (x, y) => x === y))
        ? was
        : n;
    }),
  };
}
