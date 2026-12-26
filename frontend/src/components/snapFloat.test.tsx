import { fireEvent, render, screen } from "@testing-library/react";
import { useRef, useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { nearestSpot, readSpot, spotCorner, useSnapFloat } from "./snapFloat";

const KEY = "jb.floatSpot.test";
const TRASH = { left: 452, right: 572, top: 640, bottom: 696 };
/** Where the held button is on screen when it is let go. */
let held = { left: 964, top: 60 };

function Harness({ onDelete }: { onDelete: () => void }) {
  const ref = useRef<HTMLButtonElement>(null);
  const [taps, setTaps] = useState(0);
  const snap = useSnapFloat(ref, {
    storageKey: KEY,
    shown: true,
    deleteLabel: "Let go to bin it",
    onDelete,
  });
  return (
    <>
      <button ref={ref} type="button" onClick={() => setTaps((n) => n + 1)} {...snap.bind}>
        tapped {taps}
      </button>
      {snap.tray}
    </>
  );
}

function box(b: { left: number; top: number; right?: number; bottom?: number }): DOMRect {
  const right = b.right ?? b.left + 46;
  const bottom = b.bottom ?? b.top + 46;
  return {
    ...b,
    right,
    bottom,
    x: b.left,
    y: b.top,
    width: right - b.left,
    height: bottom - b.top,
    toJSON: () => b,
  } as DOMRect;
}

beforeEach(() => {
  held = { left: 964, top: 60 };
  // jsdom lays nothing out: the button sits where its CSS would put it, top right of a
  // 1024 × 768 screen, 14 px in from the side.
  vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(46);
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockReturnValue(46);
  vi.spyOn(HTMLElement.prototype, "offsetTop", "get").mockReturnValue(60);
  vi.spyOn(HTMLElement.prototype, "offsetLeft", "get").mockReturnValue(964);
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (
    this: HTMLElement,
  ) {
    return this.classList.contains("snap-trash") ? box(TRASH) : box(held);
  });
});
afterEach(() => {
  localStorage.clear();
  vi.restoreAllMocks();
});

function drag(el: HTMLElement, to: { x: number; y: number }) {
  fireEvent.pointerDown(el, {
    button: 0,
    isPrimary: true,
    pointerId: 1,
    clientX: 987,
    clientY: 83,
  });
  fireEvent.pointerMove(el, { pointerId: 1, clientX: 960, clientY: 120 });
  fireEvent.pointerMove(el, { pointerId: 1, clientX: to.x, clientY: to.y });
}

describe("the floating buttons' snap spots", () => {
  const area = { left: 14, top: 60, right: 1010, bottom: 754 };

  it("puts each spot's corner on its side and row", () => {
    expect(spotCorner({ side: "right", row: "top" }, area, 46, 46)).toEqual({ x: 964, y: 60 });
    expect(spotCorner({ side: "left", row: "bottom" }, area, 46, 46)).toEqual({ x: 14, y: 708 });
    expect(spotCorner({ side: "left", row: "middle" }, area, 46, 46)).toEqual({ x: 14, y: 384 });
  });

  it("snaps to the nearest spot, passing over one another button holds", () => {
    expect(nearestSpot(40, 700, area, 46, 46, [])).toEqual({ side: "left", row: "bottom" });
    expect(nearestSpot(990, 400, area, 46, 46, [])).toEqual({ side: "right", row: "middle" });
    const there = box({ left: 964, top: 384 });
    expect(nearestSpot(990, 400, area, 46, 46, [there])).not.toEqual({
      side: "right",
      row: "middle",
    });
  });

  it("reads back only a spot it could have written", () => {
    localStorage.setItem(KEY, "{not json");
    expect(readSpot(KEY)).toBeNull();
    localStorage.setItem(KEY, JSON.stringify({ side: "up", row: "top" }));
    expect(readSpot(KEY)).toBeNull();
    localStorage.setItem(KEY, JSON.stringify({ side: "left", row: "middle" }));
    expect(readSpot(KEY)).toEqual({ side: "left", row: "middle" });
  });
});

describe("dragging a floating button", () => {
  it("leaves a tap a tap", () => {
    render(<Harness onDelete={vi.fn()} />);
    const b = screen.getByRole("button");
    fireEvent.pointerDown(b, { button: 0, isPrimary: true, clientX: 987, clientY: 83 });
    fireEvent.pointerMove(b, { clientX: 990, clientY: 85 });
    fireEvent.pointerUp(b, { clientX: 990, clientY: 85 });
    fireEvent.click(b);
    expect(b).toHaveTextContent("tapped 1");
    expect(document.querySelector(".snap-trash")).toBeNull();
  });

  it("snaps where it is let go, remembers it, and swallows the click", () => {
    render(<Harness onDelete={vi.fn()} />);
    const b = screen.getByRole("button");
    drag(b, { x: 40, y: 720 });
    expect(screen.getByText("Drop here to delete")).toBeInTheDocument();
    held = { left: 20, top: 700 };
    fireEvent.pointerUp(b, { pointerId: 1, clientX: 40, clientY: 720 });
    fireEvent.click(b);
    expect(b).toHaveTextContent("tapped 0");
    expect(readSpot(KEY)).toEqual({ side: "left", row: "bottom" });
    expect(b.style.left).toBe("14px");
    expect(b.style.top).toBe("708px");
    expect(b).toHaveAttribute("data-snap-side", "left");
    expect(document.querySelector(".snap-trash")).toBeNull();
  });

  it("goes back to where CSS keeps it when let go near home", () => {
    localStorage.setItem(KEY, JSON.stringify({ side: "left", row: "middle" }));
    render(<Harness onDelete={vi.fn()} />);
    const b = screen.getByRole("button");
    expect(b.style.left).toBe("14px");
    expect(b.style.top).toBe("384px");
    drag(b, { x: 980, y: 90 });
    held = { left: 960, top: 70 };
    fireEvent.pointerUp(b, { pointerId: 1, clientX: 980, clientY: 90 });
    expect(localStorage.getItem(KEY)).toBeNull();
    expect(b.style.left).toBe("");
    expect(b.style.top).toBe("");
  });

  it("does its delete when dropped on the bottom-middle target", () => {
    const onDelete = vi.fn();
    render(<Harness onDelete={onDelete} />);
    const b = screen.getByRole("button");
    drag(b, { x: 500, y: 660 });
    expect(screen.getByText("Let go to bin it")).toBeInTheDocument();
    expect(document.querySelector(".snap-trash.over")).not.toBeNull();
    fireEvent.pointerUp(b, { pointerId: 1, clientX: 500, clientY: 660 });
    fireEvent.click(b);
    expect(onDelete).toHaveBeenCalledTimes(1);
    expect(b).toHaveTextContent("tapped 0");
    expect(localStorage.getItem(KEY)).toBeNull();
  });

  it("puts it back untouched when the drag is cancelled", () => {
    const onDelete = vi.fn();
    render(<Harness onDelete={onDelete} />);
    const b = screen.getByRole("button");
    drag(b, { x: 500, y: 660 });
    expect(b.style.transform).not.toBe("");
    fireEvent.pointerCancel(b, { pointerId: 1 });
    expect(b.style.transform).toBe("");
    expect(onDelete).not.toHaveBeenCalled();
    expect(document.querySelector(".snap-trash")).toBeNull();
    expect(localStorage.getItem(KEY)).toBeNull();
  });
});
