// A turn's answer as the reader should meet it: the prose cut at the points where its tools
// ran, with each tool's card dropped in at that point. A turn that drafts a plan, renders
// images, scores a track, then writes on reads in the order it happened, instead of every
// card stacking under (or every image hoisting above) the prose still streaming (owner,
// 2026-12-15). Pure, so the placement is testable without rendering a bubble.

export type AnswerRun<T> = { kind: "text"; base: number; text: string } | { kind: "item"; item: T };

export interface Anchored<T> {
  /** The answer length when the item's tool was called; undefined lands it at the end. */
  at: number | undefined;
  /** Call order, so items anchored to one spot keep the order their tools ran in. */
  order: number;
  item: T;
}

/** `spot` is where an offset will actually sit (`markSpots`), the same boundary an inline
 * tool mark takes, so a card never splits a table, a list or a fence. An offset past the
 * prose revealed so far sits at its end: the card is shown now and the paced reveal keeps
 * writing above it until it reaches the card's own point, then continues below. */
export function answerRuns<T>(
  text: string,
  items: readonly Anchored<T>[],
  spot: (offset: number) => number,
): AnswerRun<T>[] {
  const placed = items
    .map((a, i) => ({
      ...a,
      i,
      pos:
        a.at === undefined || a.at >= text.length
          ? text.length
          : a.at <= 0
            ? 0
            : Math.min(text.length, spot(a.at)),
    }))
    .sort((x, y) => x.pos - y.pos || x.order - y.order || x.i - y.i);
  const runs: AnswerRun<T>[] = [];
  let cursor = 0;
  const flush = (to: number) => {
    const slice = text.slice(cursor, to);
    if (slice.trim() !== "") runs.push({ kind: "text", base: cursor, text: slice });
    cursor = to;
  };
  for (const p of placed) {
    if (p.pos > cursor) flush(p.pos);
    runs.push({ kind: "item", item: p.item });
  }
  flush(text.length);
  return runs;
}
