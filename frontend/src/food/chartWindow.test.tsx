import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { Window } from "./bands";
import { useChartWindow, useGestures } from "./chartWindow";

/** A bare surface with the gesture grammar bound, reporting its window and cursor. */
function Surface({ initial }: { initial: Window }) {
  const ctl = useChartWindow(100, initial, 5);
  const ref = useGestures({
    ctl,
    insetLeft: 0,
    insetRight: 0,
    cursor: null,
    onCursor: () => {},
    outSpan: 50,
  });
  return (
    <div ref={ref} data-testid="surface">
      {ctl.w.a.toFixed(1)}–{ctl.w.b.toFixed(1)}
    </div>
  );
}

function surface(): HTMLElement {
  const el = screen.getByTestId("surface");
  el.getBoundingClientRect = () => ({ left: 0, width: 200, top: 0, height: 100 }) as DOMRect;
  return el;
}

describe("the chart window's gestures", () => {
  it("pinches around the fingers' midpoint", () => {
    render(<Surface initial={{ a: 20, b: 60 }} />);
    const el = surface();
    fireEvent.pointerDown(el, { clientX: 50, pointerId: 1 });
    fireEvent.pointerDown(el, { clientX: 150, pointerId: 2 });
    // Fingers twice as far apart: half the span, the middle day (40) staying in the middle.
    fireEvent.pointerMove(el, { clientX: 0, pointerId: 1 });
    fireEvent.pointerMove(el, { clientX: 200, pointerId: 2 });
    expect(el).toHaveTextContent("30.0–50.0");
    fireEvent.pointerUp(el, { clientX: 0, pointerId: 1 });
    // The finger left behind carries on as a pan.
    fireEvent.pointerMove(el, { clientX: 100, pointerId: 2 });
    expect(el).toHaveTextContent("40.0–60.0");
  });

  it("zooms on a trackpad pinch, pans on a sideways swipe, and leaves a plain wheel to the page", () => {
    render(<Surface initial={{ a: 20, b: 60 }} />);
    const el = surface();
    act(() => {
      fireEvent.wheel(el, { deltaX: 50, deltaY: 0, clientX: 100 });
    });
    expect(el).toHaveTextContent("30.0–70.0");
    act(() => {
      fireEvent.wheel(el, { deltaX: 0, deltaY: 120, clientX: 100 });
    });
    expect(el).toHaveTextContent("30.0–70.0");
    act(() => {
      fireEvent.wheel(el, { deltaX: 0, deltaY: -69.3, ctrlKey: true, clientX: 100 });
    });
    expect(el).toHaveTextContent("40.0–60.0");
  });
});
