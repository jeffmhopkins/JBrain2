import { describe, expect, it } from "vitest";
import {
  EMPTY,
  MAX_ZOOM,
  type Mark,
  NO_ZOOM,
  addMark,
  changed,
  commit,
  cropOrNone,
  dragCrop,
  fit,
  handleAt,
  hits,
  inkWidth,
  isLight,
  markedName,
  pinchView,
  redo,
  replaceMark,
  setCrop,
  textSize,
  undo,
} from "./markup";

const ink = (color = "#ea4335"): Mark => ({
  kind: "ink",
  points: [
    { x: 0, y: 0 },
    { x: 100, y: 0 },
  ],
  color,
  width: 10,
  highlight: false,
});
const word: Mark = { kind: "text", x: 50, y: 50, text: "hi", color: "#fff", size: 20 };
const measure = (m: { text: string; size: number }) => m.text.length * m.size * 0.5;

describe("fit", () => {
  it("centres a tall picture in a wide box at the scale that fits", () => {
    const r = fit(400, 800, 400, 400);
    expect(r.scale).toBe(0.5);
    expect(r).toMatchObject({ w: 200, h: 400, x: 100, y: 0 });
  });
});

describe("undo and redo", () => {
  it("walk marks and crops back and forth in the order they were made", () => {
    const crop = { x: 0, y: 0, w: 50, h: 50 };
    let s = addMark(EMPTY, ink());
    s = setCrop(s, crop);
    expect(changed(s)).toBe(true);
    s = undo(s);
    expect(s.crop).toBeNull();
    expect(s.marks).toHaveLength(1);
    s = undo(s);
    expect(changed(s)).toBe(false);
    expect(undo(s)).toBe(s);
    s = redo(s);
    expect(s.marks).toHaveLength(1);
    s = redo(s);
    expect(s.crop).toEqual(crop);
    expect(redo(s)).toBe(s);
  });

  it("forgets what was undone once something new is done", () => {
    let s = addMark(EMPTY, ink());
    s = undo(s);
    expect(s.future).toHaveLength(1);
    s = addMark(s, ink("#4285f4"));
    expect(s.future).toHaveLength(0);
    expect(redo(s)).toBe(s);
  });

  it("replaces, moves or drops one mark as a single step", () => {
    let s = addMark(addMark(EMPTY, ink()), word);
    s = replaceMark(s, 1, { ...word, text: "there" });
    expect(s.marks[1]).toMatchObject({ text: "there" });
    s = replaceMark(s, 0, null);
    expect(s.marks).toHaveLength(1);
    s = undo(s);
    expect(s.marks).toHaveLength(2);
    s = commit(s, { marks: [] });
    expect(s.crop).toBeNull();
    expect(s.marks).toEqual([]);
  });
});

describe("crop handles", () => {
  const crop = { x: 100, y: 100, w: 200, h: 100 };

  it("takes a corner over an edge, an edge over the inside, and nothing well outside", () => {
    expect(handleAt(crop, { x: 102, y: 98 }, 10)).toBe("nw");
    expect(handleAt(crop, { x: 298, y: 199 }, 10)).toBe("se");
    expect(handleAt(crop, { x: 300, y: 100 }, 10)).toBe("ne");
    expect(handleAt(crop, { x: 100, y: 200 }, 10)).toBe("sw");
    expect(handleAt(crop, { x: 200, y: 101 }, 10)).toBe("n");
    expect(handleAt(crop, { x: 200, y: 199 }, 10)).toBe("s");
    expect(handleAt(crop, { x: 99, y: 150 }, 10)).toBe("w");
    expect(handleAt(crop, { x: 305, y: 150 }, 10)).toBe("e");
    expect(handleAt(crop, { x: 200, y: 150 }, 10)).toBe("move");
    expect(handleAt(crop, { x: 400, y: 150 }, 10)).toBeNull();
  });

  it("drags a side, stays on the picture, and never shrinks below the least", () => {
    expect(dragCrop(crop, "nw", -500, 20, 1000, 1000, 20)).toEqual({
      x: 0,
      y: 120,
      w: 300,
      h: 80,
    });
    expect(dragCrop(crop, "e", -500, 0, 1000, 1000, 20)).toMatchObject({ x: 100, w: 20 });
    expect(dragCrop(crop, "s", 0, 5000, 1000, 400, 20)).toMatchObject({ y: 100, h: 300 });
    expect(dragCrop(crop, "move", 5000, -5000, 1000, 1000, 20)).toEqual({
      x: 800,
      y: 0,
      w: 200,
      h: 100,
    });
  });

  it("never pushes a side off a picture shorter than the least crop", () => {
    const wide = { x: 0, y: 0, w: 1000, h: 50 };
    expect(dragCrop(wide, "n", 0, 40, 1000, 50, 80)).toMatchObject({ y: 0, h: 50 });
  });

  it("calls a box round the whole picture no crop", () => {
    expect(cropOrNone({ x: 0, y: 0, w: 400, h: 300 }, 400, 300)).toBeNull();
    expect(cropOrNone(crop, 400, 300)).toEqual(crop);
  });
});

describe("hits", () => {
  it("finds a stroke within its width and a fingertip, and text within its box", () => {
    expect(hits(ink(), { x: 50, y: 8 }, 4, measure)).toBe(true);
    expect(hits(ink(), { x: 50, y: 30 }, 4, measure)).toBe(false);
    const dot: Mark = { ...(ink() as Extract<Mark, { kind: "ink" }>), points: [{ x: 5, y: 5 }] };
    expect(hits(dot, { x: 8, y: 5 }, 0, measure)).toBe(true);
    const none: Mark = { ...(ink() as Extract<Mark, { kind: "ink" }>), points: [] };
    expect(hits(none, { x: 0, y: 0 }, 99, measure)).toBe(false);
    expect(hits(word, { x: 60, y: 60 }, 0, measure)).toBe(true);
    expect(hits(word, { x: 200, y: 60 }, 0, measure)).toBe(false);
  });
});

describe("sizes, colours and names", () => {
  it("scales a mark with the picture, and a highlighter wider than a pen", () => {
    expect(inkWidth(2, 2000, false)).toBeCloseTo(22);
    expect(inkWidth(2, 2000, true)).toBeGreaterThan(inkWidth(2, 2000, false) * 3);
    expect(inkWidth(0, 100, false)).toBe(2);
    expect(textSize(4, 2000)).toBeGreaterThan(textSize(0, 2000));
  });

  it("tells light colours from dark for the text's edge", () => {
    expect(isLight("#ffffff")).toBe(true);
    expect(isLight("#fbbc04")).toBe(true);
    expect(isLight("#202124")).toBe(false);
  });

  it("names a marked copy once, whatever it was", () => {
    expect(markedName("screen.png")).toBe("screen-marked.jpg");
    expect(markedName("screen-marked.jpg")).toBe("screen-marked.jpg");
    expect(markedName(".png")).toBe("picture-marked.jpg");
  });
});

describe("pinchView", () => {
  const p = (x: number, y: number) => ({ x, y });
  it("keeps the point under the fingers there as they spread", () => {
    const v = pinchView(NO_ZOOM, p(100, 100), p(200, 100), p(50, 100), p(250, 100), 400, 800);
    expect(v.z).toBe(2);
    // The midpoint (150, 100) is still drawn at (150, 100).
    expect(150 * v.z + v.x).toBeCloseTo(150);
    expect(100 * v.z + v.y).toBeCloseTo(100);
  });

  it("never zooms out past the fitted picture or in past the limit", () => {
    expect(pinchView(NO_ZOOM, p(0, 0), p(200, 0), p(50, 0), p(100, 0), 400, 800)).toEqual(NO_ZOOM);
    expect(pinchView(NO_ZOOM, p(0, 0), p(10, 0), p(0, 0), p(400, 0), 400, 800).z).toBe(MAX_ZOOM);
  });

  it("pans with two fingers moved together, but not past the picture's edges", () => {
    const zoomed = { z: 2, x: -100, y: -100 };
    const moved = pinchView(zoomed, p(100, 100), p(200, 100), p(130, 120), p(230, 120), 400, 800);
    expect(moved).toEqual({ z: 2, x: -70, y: -80 });
    const far = pinchView(zoomed, p(100, 100), p(200, 100), p(400, 600), p(500, 600), 400, 800);
    expect(far).toEqual({ z: 2, x: 0, y: 0 });
  });
});
