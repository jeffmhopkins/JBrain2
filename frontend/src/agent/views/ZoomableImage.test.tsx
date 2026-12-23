import { act, fireEvent, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ZoomableImage } from "./ZoomableImage";

// jsdom lays nothing out, so the frame is given a 400×300 box at (100, 50): its center,
// the zoom anchor, is (300, 200).
beforeEach(() => {
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({
    left: 100,
    top: 50,
    width: 400,
    height: 300,
    right: 500,
    bottom: 350,
    x: 100,
    y: 50,
    toJSON: () => ({}),
  });
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
});

const frame = () => document.querySelector(".zoomimg") as HTMLElement;
function transform(): { x: number; y: number; scale: number } {
  const img = frame().querySelector("img") as HTMLElement;
  const m = img.style.transform.match(/translate\((-?[\d.]+)px, (-?[\d.]+)px\) scale\(([\d.]+)\)/);
  if (!m) throw new Error(`unexpected transform: ${img.style.transform}`);
  return { x: Number(m[1]), y: Number(m[2]), scale: Number(m[3]) };
}

describe("ZoomableImage", () => {
  it("pinches out around the fingers' midpoint", () => {
    render(<ZoomableImage src="/a.png" alt="a" />);
    // Fingers 100px apart centered 100px right of the frame's center, spread to 200px.
    fireEvent.pointerDown(frame(), { pointerId: 1, clientX: 350, clientY: 200 });
    fireEvent.pointerDown(frame(), { pointerId: 2, clientX: 450, clientY: 200 });
    fireEvent.pointerMove(frame(), { pointerId: 1, clientX: 300, clientY: 200 });
    fireEvent.pointerMove(frame(), { pointerId: 2, clientX: 500, clientY: 200 });
    const t = transform();
    expect(t.scale).toBeCloseTo(2, 5);
    // The midpoint stays put: x = 100·(1 − 2) = −100.
    expect(t.x).toBeCloseTo(-100, 5);
    expect(t.y).toBeCloseTo(0, 5);
  });

  it("drags the picture with the fingers' midpoint during a pinch", () => {
    render(<ZoomableImage src="/a.png" alt="a" />);
    fireEvent.pointerDown(frame(), { pointerId: 1, clientX: 250, clientY: 200 });
    fireEvent.pointerDown(frame(), { pointerId: 2, clientX: 350, clientY: 200 });
    // The spread doubles while both fingers slide 50px down: 2× and carried down 50px.
    fireEvent.pointerMove(frame(), { pointerId: 1, clientX: 200, clientY: 250 });
    fireEvent.pointerMove(frame(), { pointerId: 2, clientX: 400, clientY: 250 });
    expect(transform()).toEqual({ x: 0, y: 50, scale: 2 });
  });

  it("pans with one finger once zoomed, and never below fit", () => {
    render(<ZoomableImage src="/a.png" alt="a" />);
    fireEvent.wheel(frame(), { deltaY: -100, clientX: 300, clientY: 200 });
    fireEvent.pointerDown(frame(), { pointerId: 1, clientX: 300, clientY: 200 });
    fireEvent.pointerMove(frame(), { pointerId: 1, clientX: 340, clientY: 230 });
    fireEvent.pointerUp(frame(), { pointerId: 1, clientX: 340, clientY: 230 });
    expect(transform()).toMatchObject({ x: 40, y: 30 });
    for (let i = 0; i < 10; i++) fireEvent.wheel(frame(), { deltaY: 100, clientX: 0, clientY: 0 });
    expect(transform()).toEqual({ x: 0, y: 0, scale: 1 });
  });

  it("double-tap zooms in and out without counting as a tap", () => {
    vi.useFakeTimers();
    const onTap = vi.fn();
    render(<ZoomableImage src="/a.png" alt="a" onTap={onTap} />);
    const tap = () => {
      fireEvent.pointerDown(frame(), { pointerId: 1, clientX: 300, clientY: 200 });
      fireEvent.pointerUp(frame(), { pointerId: 1, clientX: 300, clientY: 200 });
    };
    tap();
    tap();
    expect(transform().scale).toBeCloseTo(2.5, 5);
    act(() => vi.advanceTimersByTime(400));
    expect(onTap).not.toHaveBeenCalled();
    tap();
    tap();
    expect(transform().scale).toBe(1);
  });

  it("a lone tap at fit calls onTap; a pinch's lift does not", () => {
    vi.useFakeTimers();
    const onTap = vi.fn();
    render(<ZoomableImage src="/a.png" alt="a" onTap={onTap} />);
    fireEvent.pointerDown(frame(), { pointerId: 1, clientX: 300, clientY: 200 });
    fireEvent.pointerDown(frame(), { pointerId: 2, clientX: 400, clientY: 200 });
    fireEvent.pointerUp(frame(), { pointerId: 2, clientX: 400, clientY: 200 });
    fireEvent.pointerUp(frame(), { pointerId: 1, clientX: 300, clientY: 200 });
    act(() => vi.advanceTimersByTime(400));
    expect(onTap).not.toHaveBeenCalled();
    vi.advanceTimersByTime(400);
    fireEvent.pointerDown(frame(), { pointerId: 1, clientX: 300, clientY: 200 });
    fireEvent.pointerUp(frame(), { pointerId: 1, clientX: 300, clientY: 200 });
    act(() => vi.advanceTimersByTime(400));
    expect(onTap).toHaveBeenCalledTimes(1);
  });
});
