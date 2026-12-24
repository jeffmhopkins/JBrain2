import { describe, expect, it } from "vitest";
import {
  EMPTY,
  addMark,
  changed,
  cropFrom,
  fit,
  markedName,
  ringFrom,
  setCrop,
  strokeFor,
  undo,
} from "./markup";

describe("fit", () => {
  it("centres a tall picture in a wide box at the scale that fits", () => {
    const r = fit(400, 800, 400, 400);
    expect(r.scale).toBe(0.5);
    expect(r).toMatchObject({ w: 200, h: 400, x: 100, y: 0 });
  });
});

describe("ringFrom", () => {
  it("turns a rough loop into a ring a little outside it", () => {
    const ring = ringFrom(
      [
        { x: 100, y: 100 },
        { x: 300, y: 110 },
        { x: 290, y: 200 },
        { x: 110, y: 190 },
      ],
      1000,
    );
    expect(ring).toMatchObject({ kind: "ring", cx: 200, cy: 150 });
    if (ring?.kind !== "ring") throw new Error("no ring");
    expect(ring.rx).toBeGreaterThan(100);
    expect(ring.ry).toBeGreaterThan(50);
  });

  it("takes a tap for nothing", () => {
    expect(ringFrom([{ x: 1, y: 1 }], 1000)).toBeNull();
    expect(
      ringFrom(
        [
          { x: 10, y: 10 },
          { x: 15, y: 12 },
        ],
        1000,
      ),
    ).toBeNull();
  });
});

describe("cropFrom", () => {
  it("spans the corners whichever way they were dragged, kept on the picture", () => {
    expect(cropFrom({ x: 300, y: 250 }, { x: -20, y: 40 }, 400, 300)).toEqual({
      x: 0,
      y: 40,
      w: 300,
      h: 210,
    });
  });

  it("refuses a box too thin to mean anything", () => {
    expect(cropFrom({ x: 10, y: 10 }, { x: 400, y: 15 }, 400, 300)).toBeNull();
  });
});

describe("undo", () => {
  it("takes back marks and crops in the order they were made", () => {
    const ring = { kind: "ring" as const, cx: 1, cy: 1, rx: 1, ry: 1 };
    const crop = { x: 0, y: 0, w: 50, h: 50 };
    const later = { x: 10, y: 10, w: 60, h: 60 };
    let s = addMark(EMPTY, ring);
    s = setCrop(s, crop);
    s = setCrop(s, later);
    expect(changed(s)).toBe(true);
    s = undo(s);
    expect(s.crop).toEqual(crop);
    s = undo(s);
    expect(s.crop).toBeNull();
    expect(s.marks).toEqual([ring]);
    s = undo(s);
    expect(changed(s)).toBe(false);
    expect(undo(s)).toBe(s);
  });
});

describe("names and strokes", () => {
  it("names a marked copy once, whatever it was", () => {
    expect(markedName("screen.png")).toBe("screen-marked.jpg");
    expect(markedName("screen-marked.jpg")).toBe("screen-marked.jpg");
    expect(markedName(".png")).toBe("picture-marked.jpg");
  });

  it("keeps a stroke readable on a small picture", () => {
    expect(strokeFor(100)).toBe(3);
    expect(strokeFor(1600)).toBe(10);
  });
});
