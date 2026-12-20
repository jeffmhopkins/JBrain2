import { describe, expect, it } from "vitest";

import type { ModelCall, SpeedPoint } from "../api/client";
import { buildSpeedLines, speedDuring } from "./vitalsSpeedLines";

// Ten 10-second columns from t=0.
const grid = { startMs: 0, stepMs: 10_000, n: 10 };
const pt = (
  at: number,
  end: number,
  prefill: number | null,
  decode: number | null,
  firstToken: number | null = null,
): SpeedPoint => ({
  at_ms: at,
  first_token_ms: firstToken,
  end_ms: end,
  prefill_tps: prefill,
  decode_tps: decode,
});

/** The columns a path draws a level step across, as [from, to] pairs. */
const steps = (d: string): [number, number][] =>
  [...d.matchAll(/M(\d+),[\d.]+L\d+,[\d.]+L(\d+),/g)].map((m) => [Number(m[1]), Number(m[2])]);

describe("buildSpeedLines", () => {
  it("draws each column as a level step across its own width", () => {
    const { decode } = buildSpeedLines([pt(10_000, 29_000, null, 40)], [], grid, 100_000);
    expect(steps(decode.d)).toEqual([
      [1, 2],
      [2, 3],
    ]);
    // Both steps at one height, joined straight down (no slope) where they meet.
    expect(decode.d).toMatch(/^M1,([\d.]+)L1,\1L2,\1M2,\1L2,\1L3,\1$/);
    expect(decode.last).toBe(40);
  });

  it("weights a column's calls by how long each ran in it", () => {
    const { decode } = buildSpeedLines(
      [pt(0, 7500, null, 40), pt(7500, 10_000, null, 20), pt(10_000, 20_000, null, 35)],
      [],
      grid,
      100_000,
    );
    // Column 0 is 3/4 at 40 and 1/4 at 20: 35, level with column 1.
    expect(decode.d).toMatch(/^M0,([\d.]+)L0,\1L1,\1M1,\1L1,\1L2,\1$/);
  });

  it("adds up calls writing at once, as the top bar does", () => {
    // Three helpers on one model drew one helper's speed (owner, 2026-12-20).
    const together = buildSpeedLines(
      [pt(0, 10_000, null, 40), pt(0, 10_000, null, 45), pt(0, 10_000, null, 42)],
      [],
      grid,
      100_000,
    );
    const alone = buildSpeedLines([pt(0, 10_000, null, 127)], [], grid, 100_000);
    expect(together.decode.d).toBe(alone.decode.d);
    // Once they finish the chip still says their sum, level with the line.
    expect(together.decode.last).toBeCloseTo(127);
  });

  it("adds two running calls' speeds into the chip", () => {
    const run = (at: number, v: number) =>
      ({ started_ms: at, first_token_ms: at + 1000, prefill_tps: 500, decode_tps: v }) as ModelCall;
    const { decode } = buildSpeedLines([], [run(80_000, 40), run(82_000, 45)], grid, 95_000);
    expect(decode.last).toBe(85);
  });

  it("breaks at any column with no call, never sloping across idle time", () => {
    const { decode } = buildSpeedLines(
      [pt(0, 9000, null, 40), pt(20_000, 29_000, null, 30)],
      [],
      grid,
      100_000,
    );
    // Column 2 starts afresh at its own height instead of rising from column 0's.
    expect(decode.d).toMatch(/^M0,([\d.]+)L0,\1L1,\1M2,([\d.]+)L2,\2L3,\2$/);
  });

  it("draws prefill while a call reads and decode while it writes, never both at once", () => {
    // Reads for 20 s, writes for 40 s.
    const { prefill, decode } = buildSpeedLines(
      [pt(0, 60_000, 450, 40, 20_000)],
      [],
      grid,
      100_000,
    );
    expect(steps(prefill.d)).toEqual([
      [0, 1],
      [1, 2],
    ]);
    expect(steps(decode.d).map(([a]) => a)).toEqual([2, 3, 4, 5]);
  });

  it("puts prefill on the tall band and decode on the low one, each on its own scale", () => {
    const { prefill, decode } = buildSpeedLines([pt(0, 9000, 450, 40)], [], grid, 100_000);
    // Each line's top value sits at 1/1.1 of its band: 92% for prefill, 55% for decode.
    expect(prefill.lastY).toBeCloseTo(100 - 92 / 1.1);
    expect(decode.lastY).toBeCloseTo(100 - 55 / 1.1);
  });

  it("draws a running call's writing dashed to now and leads the chip with its own speed", () => {
    const running = {
      started_ms: 78_000,
      first_token_ms: 80_000,
      prefill_tps: 500,
      decode_tps: 24,
    } as ModelCall;
    const { decode, prefill } = buildSpeedLines(
      [pt(60_000, 85_000, 400, 40)],
      [running],
      grid,
      95_000,
    );
    expect(steps(decode.d).map(([a]) => a)).toEqual([6, 7]);
    expect(steps(decode.live).map(([a]) => a)).toEqual([8, 9]);
    // Column 8 blends both calls, but the chip is the running call's own 24.
    expect(decode.last).toBe(24);
    // Its reading is over, so its prefill is drawn solid, not as a live line.
    expect(prefill.live).toBe("");
  });

  it("draws decode from the box's per-column reading when it has one", () => {
    const { decode } = buildSpeedLines(
      [pt(0, 40_000, null, 40)],
      [],
      grid,
      100_000,
      // Read on a grid one column earlier: shifted onto this one.
      { decode: { startMs: -10_000, stepMs: 10_000, values: [null, 44, 40, null, 30] } },
    );
    // Columns 0, 1 and 3 from the reading; column 2 had none, so the call's own 40 stands in.
    expect(steps(decode.d).map(([a]) => a)).toEqual([0, 1, 2, 3]);
    const heights = [...decode.d.matchAll(/L(\d+),([\d.]+)M|L(\d+),([\d.]+)$/g)].map((m) =>
      Number(m[2] ?? m[4]),
    );
    expect(new Set(heights).size).toBe(3);
  });

  it("falls back to a call's own average where the per-column reading has none", () => {
    const running = {
      started_ms: 80_000,
      first_token_ms: 81_000,
      prefill_tps: 500,
      decode_tps: 24,
    } as ModelCall;
    const { decode } = buildSpeedLines(
      [pt(0, 9000, null, 40), pt(20_000, 29_000, null, 35)],
      [running],
      grid,
      95_000,
      // Column 2's call was too short to time per column, and the read predates column 9.
      {
        decode: {
          startMs: 0,
          stepMs: 10_000,
          values: [44, null, null, null, null, null, null, null, 26],
        },
      },
    );
    expect(steps(decode.d).map(([a]) => a)).toEqual([0, 2]);
    expect(steps(decode.live).map(([a]) => a)).toEqual([8, 9]);
  });

  it("draws prefill from the box's per-second meter, leading the chip while it reads", () => {
    const { prefill } = buildSpeedLines(
      // A call whose reading spans columns 0 and 1 at an average of 400.
      [pt(0, 30_000, 400, 40, 20_000)],
      [],
      grid,
      100_000,
      {
        prefill: {
          startMs: 0,
          stepMs: 10_000,
          // The meter saw it slow as the prompt grew; a later prompt is being read now.
          values: [600, 300, null, null, null, null, null, null, null, 520],
          now: 520,
        },
      },
    );
    expect(steps(prefill.d).map(([a]) => a)).toEqual([0, 1]);
    expect(steps(prefill.live).map(([a]) => a)).toEqual([9]);
    expect(prefill.last).toBe(520);
  });

  it("ignores a per-column reading cut for another range", () => {
    const { decode } = buildSpeedLines([pt(0, 9000, null, 40)], [], grid, 100_000, {
      decode: { startMs: 0, stepMs: 60_000, values: [10, 10] },
    });
    expect(decode.last).toBe(40);
    expect(steps(decode.d)).toEqual([[0, 1]]);
  });

  it("keeps a call ending on a column's edge out of the next column", () => {
    const { decode } = buildSpeedLines([pt(10_000, 20_000, null, 40)], [], grid, 100_000);
    expect(steps(decode.d)).toEqual([[1, 2]]);
  });

  it("draws a window of zero speeds on the floor, not as NaN", () => {
    const { decode } = buildSpeedLines([pt(0, 9000, null, 0)], [], grid, 100_000);
    expect(decode.d).not.toContain("NaN");
    expect(decode.lastY).toBe(100);
  });

  it("leaves out calls that ended before the graph begins", () => {
    const { decode } = buildSpeedLines([pt(-30_000, -20_000, null, 40)], [], grid, 100_000);
    expect(decode).toEqual({ d: "", live: "", last: null, lastY: null });
  });
});

describe("speedDuring", () => {
  it("finds the calls reading and writing in a column", () => {
    const points = [pt(0, 25_000, 400, 40), pt(15_000, 18_000, 500, 30)];
    // Both ran at once there, so the tip adds them, as the line does.
    expect(speedDuring(points, 10_000, 20_000)?.decode_tps).toBe(70);
    expect(speedDuring(points, 20_000, 30_000)?.decode_tps).toBe(40);
    expect(speedDuring(points, 40_000, 50_000)).toBeNull();
    // A call that ended on the column's left edge did not run in it.
    expect(speedDuring([pt(0, 10_000, 400, 40)], 10_000, 20_000)).toBeNull();
  });

  it("adds the calls running beside the newest, but not one that ran before it", () => {
    const tip = speedDuring(
      [pt(0, 2000, null, 90), pt(3000, 9000, null, 40), pt(4000, 9000, null, 45)],
      0,
      10_000,
    );
    expect(tip?.decode_tps).toBe(85);
  });

  it("reads each speed only over its own phase", () => {
    const points = [pt(0, 30_000, 400, 40, 10_000)];
    expect(speedDuring(points, 0, 10_000)).toEqual({ prefill_tps: 400, decode_tps: null });
    expect(speedDuring(points, 20_000, 30_000)).toEqual({ prefill_tps: null, decode_tps: 40 });
  });
});
