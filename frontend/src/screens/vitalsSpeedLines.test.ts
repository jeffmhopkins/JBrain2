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
): SpeedPoint => ({
  at_ms: at,
  end_ms: end,
  prefill_tps: prefill,
  decode_tps: decode,
});

describe("buildSpeedLines", () => {
  it("draws one point per column at the speed of the calls in it", () => {
    const { decode } = buildSpeedLines([pt(10_000, 29_000, null, 40)], [], grid, 100_000);
    // Columns 1 and 2, at their centres, at one height.
    expect(decode.d).toMatch(/^M1\.50,([\d.]+)L2\.50,\1$/);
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
    expect(decode.d).toMatch(/^M0\.50,([\d.]+)L1\.50,\1/);
  });

  it("bridges a short quiet and breaks across a long one", () => {
    const near = buildSpeedLines(
      [pt(0, 9000, null, 40), pt(30_000, 39_000, null, 30)],
      [],
      grid,
      100_000,
    );
    expect(near.decode.d).toMatch(/^M0\.50,[\d.]+L3\.50,/);
    const far = buildSpeedLines(
      [pt(0, 9000, null, 40), pt(60_000, 69_000, null, 30)],
      [],
      grid,
      100_000,
    );
    // Two lone columns, each a short level stroke.
    expect(far.decode.d).toMatch(/^M0\.00,([\d.]+)L1\.00,\1M6\.00,([\d.]+)L7\.00,\2$/);
  });

  it("puts prefill on the tall band and decode on the low one, each on its own scale", () => {
    const { prefill, decode } = buildSpeedLines([pt(0, 9000, 450, 40)], [], grid, 100_000);
    // Each line's top value sits at 1/1.1 of its band: 92% for prefill, 55% for decode.
    expect(prefill.lastY).toBeCloseTo(100 - 92 / 1.1);
    expect(decode.lastY).toBeCloseTo(100 - 55 / 1.1);
  });

  it("draws a running call dashed to now and leads the chip with its own speed", () => {
    const running = { started_ms: 80_000, prefill_tps: null, decode_tps: 24 } as ModelCall;
    const { decode, prefill } = buildSpeedLines(
      [pt(60_000, 85_000, 400, 40)],
      [running],
      grid,
      95_000,
    );
    // Columns 8 and 9 hold the running call: the step into them is dashed.
    expect(decode.d).toMatch(/^M6\.50,[\d.]+L7\.50,[\d.]+$/);
    expect(decode.live).toMatch(/^M7\.50,[\d.]+L8\.50,[\d.]+M8\.50,[\d.]+L9\.50,/);
    // Column 8 blends both calls, but the chip is the running call's own 24.
    expect(decode.last).toBe(24);
    // No prefill speed yet on the running call: its chip keeps the last finished one.
    expect(prefill.live).toBe("");
    expect(prefill.last).toBe(400);
  });

  it("keeps a call of a few seconds visible on a wide range", () => {
    const { decode } = buildSpeedLines([pt(10_000, 10_500, null, 40)], [], grid, 100_000);
    expect(decode.d).toMatch(/^M1\.00,[\d.]+L2\.00,/);
  });

  it("keeps a call ending on a column's edge out of the next column", () => {
    const { decode } = buildSpeedLines([pt(10_000, 20_000, null, 40)], [], grid, 100_000);
    expect(decode.d).toMatch(/^M1\.00,[\d.]+L2\.00,/);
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
  it("finds the newest call that ran in a column", () => {
    const points = [pt(0, 25_000, 400, 40), pt(15_000, 18_000, 500, 30)];
    expect(speedDuring(points, 10_000, 20_000)?.decode_tps).toBe(30);
    expect(speedDuring(points, 20_000, 30_000)?.decode_tps).toBe(40);
    expect(speedDuring(points, 40_000, 50_000)).toBeNull();
    // A call that ended on the column's left edge did not run in it.
    expect(speedDuring([pt(0, 10_000, 400, 40)], 10_000, 20_000)).toBeNull();
  });
});
