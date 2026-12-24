import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import { MIN_SPAN, TimeBar, clampView, panView, ticks, zoomView } from "./LocationTimeBar";

const T0 = new Date(2026, 11, 22, 0, 0).getTime();
const HOUR = 3_600_000;
const DAY = 24 * HOUR;

describe("time bar views", () => {
  it("zooms around the anchor, no closer than the floor and no wider than the range", () => {
    const whole = { from: T0, to: T0 + DAY };
    const z = zoomView(whole, T0, T0 + DAY, T0 + 6 * HOUR, 4);
    expect(z.to - z.from).toBe(6 * HOUR);
    // 6 AM sat a quarter of the way along, and still does.
    expect((T0 + 6 * HOUR - z.from) / (z.to - z.from)).toBeCloseTo(0.25, 5);
    expect(zoomView(z, T0, T0 + DAY, T0, 1e6).to - zoomView(z, T0, T0 + DAY, T0, 1e6).from).toBe(
      MIN_SPAN,
    );
    expect(zoomView(z, T0, T0 + DAY, T0, 1e-6)).toEqual(whole);
  });

  it("scrolls within the range without changing the span", () => {
    const v = { from: T0 + HOUR, to: T0 + 3 * HOUR };
    expect(panView(v, T0, T0 + DAY, -5 * HOUR)).toEqual({ from: T0, to: T0 + 2 * HOUR });
    expect(panView(v, T0, T0 + DAY, 40 * HOUR)).toEqual({ from: T0 + 22 * HOUR, to: T0 + DAY });
    expect(clampView({ from: T0 - DAY, to: T0 + 2 * DAY }, T0, T0 + DAY)).toEqual({
      from: T0,
      to: T0 + DAY,
    });
  });

  it("marks a whole day at round hours and a zoomed hour at quarter hours", () => {
    // Midnights carry the date, so a scrolled bar always says which day it is on.
    expect(ticks({ from: T0, to: T0 + DAY }).map((k) => k.label)).toEqual([
      expect.stringMatching(/22/),
      "6 AM",
      "Noon",
      "6 PM",
      expect.stringMatching(/23/),
    ]);
    const near = ticks({ from: T0 + 9 * HOUR + 5 * 60_000, to: T0 + 10 * HOUR + 5 * 60_000 });
    expect(near[0]?.label).toBe("9:15 AM");
    expect(near.length).toBeLessThanOrEqual(5);
    // A week marks days, not hours.
    expect(ticks({ from: T0, to: T0 + 7 * DAY })[0]?.label).toMatch(/22/);
  });
});

function Harness({ onChange }: { onChange?: (t: number) => void }) {
  const [v, setV] = useState(T0 + 12 * HOUR);
  return (
    <TimeBar
      start={T0}
      end={T0 + DAY}
      limit={T0 + 20 * HOUR}
      value={v}
      bands={[{ key: "a", start: T0 + 8 * HOUR, end: T0 + 9 * HOUR, className: "lr-c0" }]}
      label="Time of day"
      valueText={String(v)}
      step={60_000}
      onChange={(t) => {
        setV(t);
        onChange?.(t);
      }}
    />
  );
}

function layOut(): HTMLElement {
  const bar = screen.getByTestId("time-bar");
  bar.getBoundingClientRect = () => ({ left: 0, width: 1000 }) as DOMRect;
  return bar;
}

const value = () => Number(screen.getByRole("slider").getAttribute("aria-valuenow"));

describe("TimeBar", () => {
  it("jumps to a tapped time, never past the limit", () => {
    render(<Harness />);
    const bar = layOut();
    fireEvent.pointerDown(bar, { pointerId: 1, clientX: 250 });
    fireEvent.pointerUp(bar, { pointerId: 1, clientX: 250 });
    expect(value()).toBe(T0 + 6 * HOUR);
    fireEvent.pointerDown(bar, { pointerId: 1, clientX: 990 });
    fireEvent.pointerUp(bar, { pointerId: 1, clientX: 990 });
    expect(value()).toBe(T0 + 20 * HOUR);
  });

  it("drags the time with the handle", () => {
    render(<Harness />);
    const bar = layOut();
    fireEvent.pointerDown(screen.getByRole("slider"), { pointerId: 1, clientX: 500 });
    fireEvent.pointerMove(bar, { pointerId: 1, clientX: 750 });
    expect(value()).toBe(T0 + 18 * HOUR);
    fireEvent.pointerUp(bar, { pointerId: 1, clientX: 750 });
  });

  it("pinches to zoom, then a drag scrolls without moving the time", () => {
    const onChange = vi.fn();
    render(<Harness onChange={onChange} />);
    const bar = layOut();
    // Two fingers 100px apart around noon spread to 400px: four times closer.
    fireEvent.pointerDown(bar, { pointerId: 1, clientX: 450 });
    fireEvent.pointerDown(bar, { pointerId: 2, clientX: 550 });
    fireEvent.pointerMove(bar, { pointerId: 1, clientX: 300 });
    fireEvent.pointerMove(bar, { pointerId: 2, clientX: 700 });
    fireEvent.pointerUp(bar, { pointerId: 1, clientX: 300 });
    fireEvent.pointerUp(bar, { pointerId: 2, clientX: 700 });
    expect(screen.getByRole("button", { name: "Zoom out" })).toBeInTheDocument();
    expect(screen.getByText("Noon")).toBeInTheDocument();
    expect(screen.queryByText("6 AM")).toBeNull();

    // Six hours across the bar: dragging 500px right shows three hours earlier.
    fireEvent.pointerDown(bar, { pointerId: 3, clientX: 200 });
    fireEvent.pointerMove(bar, { pointerId: 3, clientX: 700 });
    fireEvent.pointerUp(bar, { pointerId: 3, clientX: 700 });
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByText("6 AM")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Zoom out" }));
    expect(screen.queryByRole("button", { name: "Zoom out" })).toBeNull();
  });

  it("holds a dragged handle to the bar's edge instead of running off", () => {
    render(<Harness />);
    const bar = layOut();
    fireEvent.wheel(bar, { deltaY: -400, clientX: 500 });
    const handle = screen.getByRole("slider");
    fireEvent.pointerDown(handle, { pointerId: 1, clientX: 500 });
    fireEvent.pointerMove(bar, { pointerId: 1, clientX: 1400 });
    const first = value();
    fireEvent.pointerMove(bar, { pointerId: 1, clientX: 1450 });
    // At the edge of the view, and the next move past it doesn't push it further.
    expect(value()).toBe(first);
    expect(first).toBeLessThan(T0 + 20 * HOUR);
    fireEvent.pointerUp(bar, { pointerId: 1, clientX: 1450 });
  });

  it("keeps a pinch going when a third finger lifts", () => {
    render(<Harness />);
    const bar = layOut();
    fireEvent.pointerDown(bar, { pointerId: 1, clientX: 450 });
    fireEvent.pointerDown(bar, { pointerId: 2, clientX: 550 });
    fireEvent.pointerDown(bar, { pointerId: 3, clientX: 900 });
    fireEvent.pointerUp(bar, { pointerId: 3, clientX: 900 });
    fireEvent.pointerMove(bar, { pointerId: 1, clientX: 300 });
    fireEvent.pointerMove(bar, { pointerId: 2, clientX: 700 });
    expect(screen.getByRole("button", { name: "Zoom out" })).toBeInTheDocument();
  });

  it("zooms with the wheel and steps with the keys", () => {
    render(<Harness />);
    const bar = layOut();
    fireEvent.wheel(bar, { deltaY: -400, clientX: 500 });
    expect(screen.getByRole("button", { name: "Zoom out" })).toBeInTheDocument();
    const handle = screen.getByRole("slider");
    fireEvent.keyDown(handle, { key: "ArrowRight" });
    expect(value()).toBe(T0 + 12 * HOUR + 60_000);
    fireEvent.keyDown(handle, { key: "PageDown" });
    expect(value()).toBe(T0 + 11 * HOUR + 60_000);
    fireEvent.keyDown(handle, { key: "End" });
    expect(value()).toBe(T0 + 20 * HOUR);
  });
});
