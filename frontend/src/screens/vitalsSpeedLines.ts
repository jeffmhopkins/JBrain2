// The prefill and decode lines drawn over the Box vitals graph (owner's mock C,
// docs/mocks/vitals-speed-lines/): per column of the graph, the speed of the calls that ran
// in it, so the lines say how fast the box read and wrote while the bars say who held it.
//
// Per column, not per call: a busy box runs a call every few seconds (a creature thinking
// between chat turns), and a step per call drew a saw of spikes. Each column is the mean
// of its calls weighted by how long each ran in it, on the graph's own anchored grid, so a
// column keeps its value from one poll to the next.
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

/** Columns with no call between them, up to this many, are bridged; a longer quiet breaks
 *  the line, so an idle stretch reads as no speed rather than as a slope between calls. */
const BRIDGE_COLUMNS = 2;

interface Span {
  at: number;
  end: number;
  v: number;
  live: boolean;
}

export function buildSpeedLines(
  points: SpeedPoint[],
  running: ModelCall[],
  grid: { startMs: number; stepMs: number; n: number },
  boxNow: number,
): { prefill: SpeedLine; decode: SpeedLine } {
  const line = (kind: "prefill" | "decode"): SpeedLine => {
    const pick = (x: { prefill_tps: number | null; decode_tps: number | null }) =>
      kind === "prefill" ? x.prefill_tps : x.decode_tps;
    const spans: Span[] = [];
    for (const p of points) {
      const v = pick(p);
      if (v !== null) spans.push({ at: p.at_ms, end: p.end_ms, v, live: false });
    }
    for (const c of running) {
      const v = pick(c);
      if (v !== null) spans.push({ at: c.started_ms, end: boxNow, v, live: true });
    }
    const weight = new Array<number>(grid.n).fill(0);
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
        const ms = Math.max(1, Math.min(s.end, c0 + grid.stepMs) - Math.max(s.at, c0));
        weight[i] = (weight[i] ?? 0) + ms;
        sum[i] = (sum[i] ?? 0) + s.v * ms;
        if (s.live) live[i] = true;
      }
    }
    const cols: { i: number; v: number; live: boolean }[] = [];
    weight.forEach((w, i) => {
      if (w > 0) cols.push({ i, v: (sum[i] ?? 0) / w, live: live[i] ?? false });
    });
    if (cols.length === 0) return { d: "", live: "", last: null, lastY: null };

    // Floored, so a window of zero speeds draws on the floor rather than as NaN.
    const top = Math.max(...cols.map((c) => c.v), 1) * 1.1;
    const y = (v: number) => (100 - (v / top) * BAND[kind]).toFixed(2);
    let d = "";
    let dashed = "";
    cols.forEach((c, k) => {
      const prev = cols[k - 1];
      const at = `${(c.i + 0.5).toFixed(2)},${y(c.v)}`;
      if (prev === undefined || c.i - prev.i > BRIDGE_COLUMNS + 1) {
        // A lone column still shows: a short level stroke across it.
        const next = cols[k + 1];
        if (next === undefined || next.i - c.i > BRIDGE_COLUMNS + 1) {
          const flat = `M${c.i.toFixed(2)},${y(c.v)}L${(c.i + 1).toFixed(2)},${y(c.v)}`;
          if (c.live) dashed += flat;
          else d += flat;
        }
        return;
      }
      const from = `M${(prev.i + 0.5).toFixed(2)},${y(prev.v)}`;
      if (c.live) dashed += `${from}L${at}`;
      else d += `${from}L${at}`;
    });
    const newest = [...cols].reverse().find((c) => c.live) ?? cols[cols.length - 1] ?? null;
    // The chip reads the running call's own speed, not its column's blend with a finished one.
    const liveCall = spans.filter((s) => s.live).sort((a, b) => b.at - a.at)[0];
    const lastFinished = spans
      .filter((s) => !s.live && s.end > grid.startMs)
      .sort((a, b) => b.end - a.end)[0];
    const last = liveCall?.v ?? lastFinished?.v ?? null;
    return {
      d,
      live: dashed,
      last,
      lastY: newest === null ? null : Number(y(newest.v)),
    };
  };
  return { prefill: line("prefill"), decode: line("decode") };
}

/** The newest call that ran during [t0, t1), for the graph's scrub tip. */
export function speedDuring(points: SpeedPoint[], t0: number, t1: number): SpeedPoint | null {
  for (let i = points.length - 1; i >= 0; i--) {
    const p = points[i];
    if (p !== undefined && p.at_ms < t1 && p.end_ms > t0) return p;
  }
  return null;
}
