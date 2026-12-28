import { describe, expect, it } from "vitest";

import { type PlotBounds, clampView, panView, pinchView } from "./plotView";

const b: PlotBounds = { lo: -1000, hi: 90, minSpan: 8, maxSpan: 500 };

describe("clampView", () => {
  it("keeps a window inside the bounds without changing its width", () => {
    expect(clampView({ from: -1010, to: -980 }, b)).toEqual({ from: -1000, to: -970 });
    expect(clampView({ from: 80, to: 110 }, b)).toEqual({ from: 60, to: 90 });
  });

  it("keeps the span between its narrowest and widest", () => {
    expect(clampView({ from: 40, to: 41 }, b)).toEqual({ from: 40, to: 48 });
    expect(clampView({ from: -900, to: 0 }, b)).toEqual({ from: -900, to: -400 });
  });
});

describe("pinchView", () => {
  it("zooms in around the fingers, keeping that column under them", () => {
    // Fingers twice as far apart at the window's middle: half the window, centered.
    expect(pinchView({ from: 0, to: 90 }, b, 0.5, 0.5, 0.5)).toEqual({ from: 22.5, to: 67.5 });
  });

  it("drags the graph when the fingers move together", () => {
    // Same spread, fingers moved from 1/4 to 3/4 across: earlier columns come into view.
    expect(pinchView({ from: 30, to: 60 }, b, 1, 0.25, 0.75)).toEqual({ from: 15, to: 45 });
  });

  it("zooms out past the columns loaded, up to the widest span", () => {
    expect(pinchView({ from: 0, to: 90 }, b, 4, 1, 1)).toEqual({ from: -270, to: 90 });
    expect(pinchView({ from: 0, to: 90 }, b, 100, 1, 1)).toEqual({ from: -410, to: 90 });
  });
});

describe("panView", () => {
  it("moves the window against the finger, back past the columns loaded", () => {
    expect(panView({ from: 30, to: 60 }, b, 0.5)).toEqual({ from: 15, to: 45 });
    expect(panView({ from: 0, to: 30 }, b, 2)).toEqual({ from: -60, to: -30 });
  });

  it("stops at now", () => {
    expect(panView({ from: 30, to: 60 }, b, -5)).toEqual({ from: 60, to: 90 });
  });
});
