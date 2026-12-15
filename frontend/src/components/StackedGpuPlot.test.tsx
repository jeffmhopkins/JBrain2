import { describe, expect, it } from "vitest";

import { type PlotLine, chipTops } from "./StackedGpuPlot";

const line = (key: string, chipY: number | null, chip: string | null = "1"): PlotLine => ({
  key,
  className: key,
  d: "M0,0",
  live: "",
  chip,
  chipY,
});

describe("chipTops", () => {
  it("leaves chips that are already apart where their lines end", () => {
    const tops = chipTops([line("a", 30), line("b", 70)]);
    expect(tops.get("a")).toBe(30);
    expect(tops.get("b")).toBe(70);
  });

  it("pushes touching chips a chip's height apart", () => {
    const tops = chipTops([line("a", 50), line("b", 52)]);
    expect((tops.get("b") ?? 0) - (tops.get("a") ?? 0)).toBeGreaterThanOrEqual(16);
  });

  it("keeps two chips at the floor apart and inside the plot", () => {
    const tops = chipTops([line("a", 99), line("b", 100)]);
    const a = tops.get("a") ?? 0;
    const b = tops.get("b") ?? 0;
    expect(b - a).toBeGreaterThanOrEqual(16);
    expect(b).toBeLessThanOrEqual(92);
  });

  it("places no chip for a line without one", () => {
    expect(chipTops([line("a", 40, null), line("b", null)]).size).toBe(0);
  });
});
