import { describe, expect, it } from "vitest";
import {
  type Bucket,
  bandPath,
  bucketDays,
  buckets,
  clampWindow,
  dayTicks,
  niceTicks,
  runPaths,
  runs,
  smoothPath,
  summarize,
  withTrail,
  zoomWindow,
} from "./bands";

describe("band arithmetic", () => {
  it("grows the bucket as the window widens, so none is thinner than the floor", () => {
    expect(bucketDays(14, 300, 5)).toBe(1);
    expect(bucketDays(91, 300, 5)).toBe(2);
    expect(bucketDays(365, 300, 5)).toBe(7);
    expect(bucketDays(365, 100, 5)).toBe(30);
  });

  it("sums up a bucket's low, high, middle half and mean, skipping gaps", () => {
    expect(summarize([null, 4, 1, 3, undefined, 2, 5])).toEqual({
      min: 1,
      max: 5,
      q1: 2,
      q3: 4,
      avg: 3,
      n: 5,
    });
    expect(summarize([null, Number.NaN])).toBeNull();
  });

  it("cuts buckets on fixed boundaries with one spare each side, and drops empty ones", () => {
    const values = [1, 2, 3, 4, null, null, 7, 8, 9, 10];
    const bs = buckets(values, { a: 4.5, b: 6.5 }, 2);
    // [4, 6) is empty; [2, 4) and [8, 10) are the spares either side.
    expect(bs.map((b) => [b.s, b.e, b.avg])).toEqual([
      [2, 4, 3.5],
      [6, 8, 7.5],
      [8, 10, 9.5],
    ]);
  });

  it("gives a bucket under a week the trailing week's spread, keeping its own mean", () => {
    const values = [10, 20, 30, 40, 50, 60, 70, 80];
    const [one] = withTrail(buckets(values, { a: 7, b: 8 }, 1).slice(-1), values);
    // The line runs through the day's own reading, not the week's mean.
    expect(one).toMatchObject({ s: 7, min: 20, max: 80, avg: 80, trail: 50 });
    const [two] = withTrail([buckets(values, { a: 4, b: 6 }, 2)[1] as Bucket], values);
    expect(two).toMatchObject({ s: 4, e: 6, min: 10, max: 60, avg: 55, trail: 35 });
    const wide = buckets(values, { a: 0, b: 8 }, 7).slice(0, 1);
    expect(withTrail(wide, values)).toEqual(wide);
  });

  it("keeps a window in bounds without squashing it, and zooms around the anchor", () => {
    expect(clampWindow({ a: -5, b: 10 }, 100, 5)).toEqual({ a: 0, b: 15 });
    expect(clampWindow({ a: 95, b: 110 }, 100, 5)).toEqual({ a: 85, b: 100 });
    expect(clampWindow({ a: 50, b: 51 }, 100, 5)).toEqual({ a: 50, b: 55 });
    expect(clampWindow({ a: 0, b: 30 }, 10, 5)).toEqual({ a: 0, b: 10 });
    // Halving around the middle keeps the middle day where it was.
    expect(zoomWindow({ a: 20, b: 60 }, 0.5, 0.5, 100, 5)).toEqual({ a: 30, b: 50 });
    // Never narrower than the floor.
    expect(zoomWindow({ a: 20, b: 30 }, 0.1, 0, 100, 5)).toEqual({ a: 20, b: 25 });
  });

  it("picks round grid values", () => {
    expect(niceTicks(181.3, 196.8, 3)).toEqual([185, 190, 195]);
    expect(niceTicks(1700, 3400, 3)).toEqual([2000, 2500, 3000]);
    expect(niceTicks(5, 5)).toEqual([5]);
  });

  it("draws a smooth curve through every point, and closes a band", () => {
    const d = smoothPath([
      [0, 0],
      [10, 10],
      [20, 0],
    ]);
    expect(d.startsWith("M0.0,0.0")).toBe(true);
    expect(d.match(/C/g)).toHaveLength(2);
    expect(d.endsWith("20.0,0.0")).toBe(true);
    expect(smoothPath([])).toBe("");
    const band = bandPath(
      [
        [0, 0],
        [10, 0],
      ],
      [
        [0, 5],
        [10, 5],
      ],
    );
    expect(band).toMatch(/^M0\.0,0\.0.*L10\.0,5\.0.*Z$/);
    expect(bandPath([], [])).toBe("");
  });

  it("labels days, Mondays or months by how much room the window has", () => {
    const start = new Date(2026, 0, 1, 12);
    const dateOf = (i: number) => new Date(start.getTime() + i * 86400000);
    const week = dayTicks({ a: 0, b: 7 }, 350, dateOf);
    expect(week.map((t) => t.i)).toEqual([0, 1, 2, 3, 4, 5, 6]);
    const quarter = dayTicks({ a: 0, b: 91 }, 300, dateOf);
    expect(quarter.every((t) => dateOf(t.i).getDay() === 1 && !t.month)).toBe(true);
    const year = dayTicks({ a: 0, b: 365 }, 300, dateOf);
    expect(year.length).toBeGreaterThan(3);
    expect(year.every((t) => dateOf(t.i).getDate() === 1 && t.month)).toBe(true);
  });
});

/** Every x a path's commands name, in order: points and control points alike. */
function xs(d: string): number[] {
  return [...d.matchAll(/(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)/g)].map((m) => Number(m[1]));
}

describe("the heart line across a gap", () => {
  it("never runs back in x, however unevenly the points fall", () => {
    // A minute apart, then an hour's silence, then a minute apart: the old Catmull-Rom put a
    // control point far past its segment at both ends of the gap, and the line looped back.
    const pts: [number, number][] = [
      [0, 50],
      [1, 52],
      [2, 51],
      [62, 40],
      [63, 42],
      [64, 41],
    ];
    const x = xs(smoothPath(pts));
    for (let i = 1; i < x.length; i++) expect(x[i]).toBeGreaterThanOrEqual(x[i - 1] as number);
  });

  it("matches Catmull-Rom on even spacing", () => {
    const d = smoothPath([
      [0, 0],
      [10, 10],
      [20, 0],
      [30, 10],
    ]);
    // The middle segment's controls: p1 + (p2 - p0) / 6 and p2 - (p3 - p1) / 6.
    expect(d).toContain("C13.3,10.0 16.7,0.0 20.0,0.0");
  });

  it("breaks at a silence longer than the gap, and bridges nothing", () => {
    const pts = [0, 1, 2, 40, 41, 90].map((m) => ({ m, v: 60 }));
    const cut = runs(pts, 15);
    expect(cut.map((r) => r.map((p) => p.m))).toEqual([[0, 1, 2], [40, 41], [90]]);
    const { line, area } = runPaths(
      cut.map((r) => r.map((p) => [p.m, p.v] as const)),
      100,
    );
    expect(line.match(/M/g)).toHaveLength(3);
    // A fill for each run with a line, closed down to the base; none for a lone reading.
    expect(area.match(/Z/g)).toHaveLength(2);
    expect(area).not.toContain("90.0");
    expect(line).toContain("M90.0,60.0h0.1");
  });
});
