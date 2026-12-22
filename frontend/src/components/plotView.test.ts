import { describe, expect, it } from "vitest";

import { MIN_SPAN, clampView, panView, pinchView } from "./plotView";

describe("clampView", () => {
  it("is null for the whole plot or wider", () => {
    expect(clampView(null, 90)).toBeNull();
    expect(clampView({ from: -5, to: 100 }, 90)).toBeNull();
  });

  it("keeps a window inside the plot without changing its width", () => {
    expect(clampView({ from: -10, to: 20 }, 90)).toEqual({ from: 0, to: 30 });
    expect(clampView({ from: 80, to: 110 }, 90)).toEqual({ from: 60, to: 90 });
  });

  it("never goes narrower than the minimum span", () => {
    expect(clampView({ from: 40, to: 41 }, 90)).toEqual({ from: 40, to: 40 + MIN_SPAN });
  });
});

describe("pinchView", () => {
  it("zooms in around the fingers, keeping that column under them", () => {
    // Fingers twice as far apart at the plot's middle: half the range, centred.
    const v = pinchView(null, 90, 0.5, 0.5, 0.5);
    expect(v).toEqual({ from: 22.5, to: 67.5 });
  });

  it("drags the graph when the fingers move together", () => {
    // Same spread, fingers moved from 1/4 to 3/4 across: earlier columns come into view.
    const v = pinchView({ from: 30, to: 60 }, 90, 1, 0.25, 0.75);
    expect(v).toEqual({ from: 15, to: 45 });
  });

  it("zooming back out past the whole range is the whole range", () => {
    expect(pinchView({ from: 30, to: 60 }, 90, 4, 0.5, 0.5)).toBeNull();
  });
});

describe("panView", () => {
  it("moves a zoomed window against the finger and stops at either end", () => {
    expect(panView({ from: 30, to: 60 }, 90, 0.5)).toEqual({ from: 15, to: 45 });
    expect(panView({ from: 30, to: 60 }, 90, -5)).toEqual({ from: 60, to: 90 });
  });

  it("has nothing to move unzoomed", () => {
    expect(panView(null, 90, 0.3)).toBeNull();
  });
});
