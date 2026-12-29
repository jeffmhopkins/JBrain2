import { act, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import { type PlotLine, type StackedColumn, StackedGpuPlot, chipTops } from "./StackedGpuPlot";
import type { PlotView } from "./plotView";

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

describe("pinching and dragging the plot", () => {
  const columns: StackedColumn[] = Array.from({ length: 90 }, () => ({
    gpu: 50,
    peak: null,
    parts: [50],
  }));
  const bounds = { lo: -1000, hi: 90, minSpan: 8, maxSpan: 500 };

  function Harness({ initial = { from: 0, to: 90 } }: { initial?: PlotView }) {
    const [view, setView] = useState<PlotView>(initial);
    const [log, setLog] = useState<string[]>([]);
    return (
      <>
        <StackedGpuPlot
          columns={columns}
          layers={[{ key: "chat", color: "red" }]}
          showPeak={false}
          renderTip={(i) => <span>column {i}</span>}
          label="plot"
          view={view}
          bounds={bounds}
          onView={setView}
          onSettle={() => setLog((l) => [...l, "settle"])}
          onReset={() => setLog((l) => [...l, "reset"])}
        />
        <p data-testid="view">{`${view.from}-${view.to}`}</p>
        <p data-testid="log">{log.join(",")}</p>
      </>
    );
  }

  const plotBox = (): HTMLElement => {
    const el = screen.getByRole("img").parentElement as HTMLElement;
    el.getBoundingClientRect = () => ({ left: 0, width: 900 }) as DOMRect;
    return el;
  };
  const touch = (pointerId: number, clientX: number) => ({
    pointerId,
    clientX,
    pointerType: "touch",
  });

  it("pinches in around the fingers, and says when they lift", () => {
    render(<Harness />);
    const el = plotBox();
    fireEvent.pointerDown(el, touch(1, 400));
    fireEvent.pointerDown(el, touch(2, 500));
    fireEvent.pointerMove(el, touch(2, 600));
    // Spread doubled: half the columns. The column under the fingers' midpoint (45, at
    // 450px) follows it to 500px, so the window starts at 45 - 45 * 5/9 = 20.
    expect(screen.getByTestId("view").textContent).toBe("20-65");
    expect(screen.getByRole("img").getAttribute("viewBox")).toBe("20 0 45 100");
    expect(screen.getByTestId("log").textContent).toBe("");
    fireEvent.pointerUp(el, touch(2, 600));
    fireEvent.pointerUp(el, touch(1, 400));
    expect(screen.getByTestId("log").textContent).toBe("settle");
  });

  it("one finger drags the window back past the columns drawn, and never opens the box", () => {
    render(<Harness />);
    const el = plotBox();
    fireEvent.pointerDown(el, touch(1, 100));
    fireEvent.pointerMove(el, touch(1, 550));
    expect(screen.getByTestId("view").textContent).toBe("-45-45");
    fireEvent.pointerUp(el, touch(1, 550));
    fireEvent.pointerDown(el, touch(1, 300));
    fireEvent.pointerUp(el, touch(1, 300));
    expect(screen.queryByText(/^column/)).toBeNull();
  });

  it("a mouse hovering still names a column", () => {
    render(<Harness initial={{ from: 30, to: 60 }} />);
    const el = plotBox();
    fireEvent.pointerMove(el, { pointerId: 9, clientX: 0, pointerType: "mouse" });
    expect(screen.getByText("column 30")).toBeTruthy();
  });

  it("lets go of a mouse whose button came up outside the plot", () => {
    render(<Harness initial={{ from: 30, to: 60 }} />);
    const el = plotBox();
    const mouse = { pointerId: 9, pointerType: "mouse", button: 0 };
    fireEvent.pointerDown(el, { ...mouse, clientX: 300, buttons: 1 });
    // Released off the plot: back over it with no button down, it hovers, never pans.
    fireEvent.pointerMove(el, { ...mouse, clientX: 600, buttons: 0 });
    expect(screen.getByTestId("view").textContent).toBe("30-60");
    expect(screen.getByText("column 50")).toBeTruthy();
    fireEvent.pointerMove(el, { ...mouse, clientX: 0, buttons: 0 });
    expect(screen.getByTestId("view").textContent).toBe("30-60");
  });

  it("lets go of a press that left before it dragged, and ignores a right button", () => {
    render(<Harness initial={{ from: 30, to: 60 }} />);
    const el = plotBox();
    const mouse = { pointerId: 9, pointerType: "mouse" };
    fireEvent.pointerDown(el, { ...mouse, clientX: 300, button: 0, buttons: 1 });
    fireEvent.pointerLeave(el, { ...mouse, clientX: 302 });
    fireEvent.pointerMove(el, { ...mouse, clientX: 600, buttons: 1 });
    expect(screen.getByTestId("view").textContent).toBe("30-60");
    fireEvent.pointerDown(el, { ...mouse, clientX: 300, button: 2, buttons: 2 });
    fireEvent.pointerMove(el, { ...mouse, clientX: 600, buttons: 2 });
    expect(screen.getByTestId("view").textContent).toBe("30-60");
  });

  it("ignores a third finger during a pinch", () => {
    render(<Harness />);
    const el = plotBox();
    fireEvent.pointerDown(el, touch(1, 400));
    fireEvent.pointerDown(el, touch(2, 500));
    fireEvent.pointerDown(el, touch(3, 100));
    fireEvent.pointerMove(el, touch(2, 600));
    expect(screen.getByTestId("view").textContent).toBe("20-65");
  });

  it("a double tap resets; two quick taps far apart do not", () => {
    render(<Harness />);
    const el = plotBox();
    for (const x of [100, 700]) {
      fireEvent.pointerDown(el, touch(1, x));
      fireEvent.pointerUp(el, touch(1, x));
    }
    expect(screen.getByTestId("log").textContent).not.toContain("reset");
    for (let i = 0; i < 2; i++) {
      fireEvent.pointerDown(el, touch(1, 450));
      fireEvent.pointerUp(el, touch(1, 450));
    }
    expect(screen.getByTestId("log").textContent).toContain("reset");
  });

  it("a trackpad pinch zooms; a plain wheel is left to the page", () => {
    render(<Harness />);
    const el = plotBox();
    const plain = new WheelEvent("wheel", { deltaY: 100, cancelable: true, clientX: 450 });
    el.dispatchEvent(plain);
    expect(plain.defaultPrevented).toBe(false);
    expect(screen.getByTestId("view").textContent).toBe("0-90");
    const pinch = new WheelEvent("wheel", {
      deltaY: -100,
      ctrlKey: true,
      cancelable: true,
      clientX: 450,
    });
    act(() => {
      el.dispatchEvent(pinch);
    });
    expect(pinch.defaultPrevented).toBe(true);
    expect(screen.getByTestId("view").textContent).not.toBe("0-90");
  });
});
