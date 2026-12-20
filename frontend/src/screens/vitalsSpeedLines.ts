// The prefill and decode lines drawn over the Box vitals graph (owner's mock C,
// docs/mocks/vitals-speed-lines/): per column of the graph, the speed of the calls that ran
// in it, so the lines say how fast the box read and wrote while the bars say who held it.
//
// Each line covers only its own phase of a call: prefill from the call's start to its
// first word, decode from there to its end. A call reads, then writes, never both at
// once, so drawing both speeds across its whole span showed the box doing both at the
// same moment (owner, 2026-12-16). On a wide range a column still holds both phases of
// many calls; that is two averages over one stretch of time, not two things at once.
//
// Per column, not per call: a busy box runs a call every few seconds (a creature thinking
// between chat turns), and a step per call drew a saw of spikes. Each column is the tokens
// its calls moved over the time ANY of them ran in it, on the graph's own anchored grid, so
// a column keeps its value from one poll to the next. Calls running at once add up: three
// helpers writing together draw the model's whole speed, as the top bar reads it, not one
// helper's (owner, 2026-12-20); calls one after another still draw their own speeds.
//
// Two measures a decade apart (prefill ~450 t/s, decode ~40) share no honest linear axis,
// so each line has its own scale and band, and the numbers ride as chips at the right edge
// instead of on an axis that would read as one scale for both.

import type { ModelCall, SpeedPoint } from "../api/client";

/** The graph's coordinates: x in columns, y in percent of the plot from the top. */
export interface SpeedLine {
  /** Columns that only finished calls ran in. */
  d: string;
  /** Columns a running call is in, drawn dashed: their speed is still moving. */
  live: string;
  /** The newest speed (a running call's if one has it) and where it sits, for its chip. */
  last: number | null;
  lastY: number | null;
}

/** How much of the plot's height each line's own scale spans from the bottom. Prefill gets
 *  the tall band and decode the low one, so the two usually lie apart instead of crossing. */
const BAND = { prefill: 92, decode: 55 } as const;

interface Span {
  at: number;
  end: number;
  v: number;
  live: boolean;
}

/** A speed per column as the box measured it: decode from each call's output over time,
 *  prefill from its once-a-second meter. Null where it measured nothing. */
export interface MeasuredColumns {
  startMs: number;
  stepMs: number;
  values: (number | null)[];
  /** The speed this second, when the measure is live (the box reading a prompt now): it
   *  leads the chip and dashes the newest column. */
  now?: number | null;
}

export function buildSpeedLines(
  points: SpeedPoint[],
  running: ModelCall[],
  grid: { startMs: number; stepMs: number; n: number },
  boxNow: number,
  measured: { prefill?: MeasuredColumns | null; decode?: MeasuredColumns | null } = {},
): { prefill: SpeedLine; decode: SpeedLine } {
  const line = (kind: "prefill" | "decode"): SpeedLine => {
    // A read for another range (still in flight after a switch) is not drawn on this grid.
    const given = measured[kind] ?? null;
    const traced = given !== null && Math.abs(given.stepMs - grid.stepMs) < 1 ? given : null;
    const pick = (x: { prefill_tps: number | null; decode_tps: number | null }) =>
      kind === "prefill" ? x.prefill_tps : x.decode_tps;
    const spans: Span[] = [];
    for (const p of points) {
      const v = pick(p);
      if (v === null) continue;
      const [at, end] = phase(kind, p.at_ms, p.first_token_ms, p.end_ms);
      spans.push({ at, end, v, live: false });
    }
    for (const c of running) {
      const v = pick(c);
      if (v === null) continue;
      // A running call has a prefill speed only once it has started writing, so its
      // reading stretch is over: only its decode is still moving.
      const [at, end] = phase(kind, c.started_ms, c.first_token_ms, boxNow);
      spans.push({ at, end, v, live: kind === "decode" });
    }
    const covered: [number, number][][] = Array.from({ length: grid.n }, () => []);
    const sum = new Array<number>(grid.n).fill(0);
    const live = new Array<boolean>(grid.n).fill(false);
    const gridEnd = grid.startMs + grid.n * grid.stepMs;
    for (const s of spans) {
      if (s.end <= grid.startMs || s.at >= gridEnd) continue;
      const first = Math.max(0, Math.floor((s.at - grid.startMs) / grid.stepMs));
      // A call ending on a column's edge never ran in that column; one of no length still
      // lands in the column it started in.
      const lastCol = Math.min(
        grid.n - 1,
        Math.max(first, Math.ceil((s.end - grid.startMs) / grid.stepMs) - 1),
      );
      for (let i = first; i <= lastCol; i++) {
        const c0 = grid.startMs + i * grid.stepMs;
        // A call too short to measure against the column still counts, at a sliver.
        const lo = Math.max(s.at, c0);
        const ms = Math.max(1, Math.min(s.end, c0 + grid.stepMs) - lo);
        covered[i]?.push([lo, lo + ms]);
        sum[i] = (sum[i] ?? 0) + s.v * ms;
        if (s.live) live[i] = true;
      }
    }
    const weight = covered.map(union);
    const cols: { i: number; v: number; live: boolean }[] = [];
    const nowLive = traced?.now != null;
    if (nowLive) live[grid.n - 1] = true;
    if (traced !== null) {
      // The box's own measure, column by column: a call that slowed as its context grew
      // sinks across its span instead of drawing one flat average.
      // Where it has no reading (a call too short to time per column, a reply sent whole,
      // a column newer than the last poll, a stretch before the box kept it) the calls'
      // own averages stand in, so no call drops off the line and a running call's tail
      // never blinks out between polls.
      const shift = Math.round((traced.startMs - grid.startMs) / grid.stepMs);
      weight.forEach((w, i) => {
        const v = traced.values[i - shift] ?? null;
        if (v !== null) cols.push({ i, v, live: live[i] ?? false });
        else if (w > 0) cols.push({ i, v: (sum[i] ?? 0) / w, live: live[i] ?? false });
      });
    } else {
      weight.forEach((w, i) => {
        if (w > 0) cols.push({ i, v: (sum[i] ?? 0) / w, live: live[i] ?? false });
      });
    }
    if (cols.length === 0) return { d: "", live: "", last: null, lastY: null };

    // Floored, so a window of zero speeds draws on the floor rather than as NaN.
    const top = Math.max(...cols.map((c) => c.v), 1) * 1.1;
    const y = (v: number) => (100 - (v / top) * BAND[kind]).toFixed(2);
    let d = "";
    let dashed = "";
    cols.forEach((c, k) => {
      // Each column a flat step across its own width, like the bars beneath it, joined only
      // to the column right before it: any column with no call breaks the line, so idle
      // time never reads as a slope from one call to the next (owner, 2026-12-16).
      const prev = cols[k - 1];
      const yv = y(c.v);
      const from = prev !== undefined && prev.i === c.i - 1 ? y(prev.v) : yv;
      const step = `M${c.i},${from}L${c.i},${yv}L${c.i + 1},${yv}`;
      if (c.live) dashed += step;
      else d += step;
    });
    const newest = [...cols].reverse().find((c) => c.live) ?? cols[cols.length - 1] ?? null;
    // The chip reads the running calls' own speeds together, not their column's blend with a
    // finished one.
    const writing = spans.filter((s) => s.live);
    const liveSum = writing.length === 0 ? null : writing.reduce((x, s) => x + s.v, 0);
    // With nothing running it reads the newest column, the line's own height: calls that
    // ran together drew their sum there, and the last of them alone would say a third of it.
    const last = (nowLive ? traced?.now : null) ?? liveSum ?? newest?.v ?? null;
    // A read in progress sits at its own speed, not its column's average so far, so the
    // chip's height matches its number.
    const atY = nowLive && last !== null ? last : newest?.v;
    return {
      d,
      live: dashed,
      last,
      lastY: atY === undefined ? null : Number(y(atY)),
    };
  };
  return { prefill: line("prefill"), decode: line("decode") };
}

/** Milliseconds at least one of `spans` covers: overlapping calls count their time once. */
function union(spans: [number, number][]): number {
  let total = 0;
  let reach = Number.NEGATIVE_INFINITY;
  for (const [lo, hi] of [...spans].sort((a, b) => a[0] - b[0])) {
    if (hi <= reach) continue;
    total += hi - Math.max(lo, reach);
    reach = hi;
  }
  return total;
}

/** The stretch of a call one speed covers: reading up to its first word, writing after.
 *  A call with no first word (or a box that sent none) keeps its whole span for both. */
function phase(
  kind: "prefill" | "decode",
  at: number,
  firstToken: number | null,
  end: number,
): [number, number] {
  if (firstToken === null || firstToken < at || firstToken > end) return [at, end];
  return kind === "prefill" ? [at, firstToken] : [firstToken, end];
}

/** For the graph's scrub tip: the newest call reading in [t0, t1) and the newest writing
 *  in it, each by its own phase, as the lines draw them, with the calls running beside it
 *  added in, so the tip says what the line says (owner, 2026-12-20). */
export function speedDuring(
  points: SpeedPoint[],
  t0: number,
  t1: number,
): { prefill_tps: number | null; decode_tps: number | null } | null {
  const total = (kind: "prefill" | "decode"): number | null => {
    const spans: { at: number; end: number; v: number }[] = [];
    for (const p of points) {
      const v = kind === "prefill" ? p.prefill_tps : p.decode_tps;
      if (v === null) continue;
      const [at, end] = phase(kind, p.at_ms, p.first_token_ms, p.end_ms);
      if (at < t1 && end > t0) spans.push({ at, end, v });
    }
    const newest = spans.reduce<(typeof spans)[number] | null>(
      (x, s) => (x === null || s.at >= x.at ? s : x),
      null,
    );
    if (newest === null) return null;
    // Only the calls running while the newest did: one that finished before it began ran
    // after another, not beside it.
    return spans
      .filter((s) => s === newest || (s.at < newest.end && s.end > newest.at))
      .reduce((x, s) => x + s.v, 0);
  };
  const prefill = total("prefill");
  const decode = total("decode");
  return prefill === null && decode === null ? null : { prefill_tps: prefill, decode_tps: decode };
}
