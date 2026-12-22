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

describe("zooming the plot", () => {
  const columns: StackedColumn[] = Array.from({ length: 90 }, () => ({
    gpu: 50,
    peak: null,
    parts: [50],
  }));

  function Harness({ initial = null }: { initial?: PlotView | null }) {
    const [view, setView] = useState<PlotView | null>(initial);
    return (
      <>
        <StackedGpuPlot
          columns={columns}
          layers={[{ key: "chat", color: "red" }]}
          showPeak={false}
          renderTip={(i) => <span>column {i}</span>}
          label="plot"
          view={view}
          onView={setView}
        />
        <p data-testid="view">{view === null ? "all" : `${view.from}-${view.to}`}</p>
      </>
    );
  }

  const plotBox = (): HTMLElement => {
    const el = screen.getByRole("img").parentElement as HTMLElement;
    el.getBoundingClientRect = () => ({ left: 0, width: 900 }) as DOMRect;
    return el;
  };

  it("pinches in around the fingers", () => {
    render(<Harness />);
    const el = plotBox();
    fireEvent.pointerDown(el, { pointerId: 1, clientX: 400, pointerType: "touch" });
    fireEvent.pointerDown(el, { pointerId: 2, clientX: 500, pointerType: "touch" });
    fireEvent.pointerMove(el, { pointerId: 2, clientX: 600, pointerType: "touch" });
    // Spread doubled: half the columns. The column under the fingers' midpoint (45, at
    // 450px) follows it to 500px, so the window starts at 45 - 45 * 5/9 = 20.
    expect(screen.getByTestId("view").textContent).toBe("20-65");
    expect(screen.getByRole("img").getAttribute("viewBox")).toBe("20 0 45 100");
  });

  it("drags a zoomed plot, and a tap still pins a column", () => {
    render(<Harness initial={{ from: 30, to: 60 }} />);
    const el = plotBox();
    fireEvent.pointerDown(el, { pointerId: 1, clientX: 600, pointerType: "touch" });
    fireEvent.pointerMove(el, { pointerId: 1, clientX: 300, pointerType: "touch" });
    fireEvent.pointerUp(el, { pointerId: 1, clientX: 300, pointerType: "touch" });
    expect(screen.getByTestId("view").textContent).toBe("40-70");
    expect(screen.queryByText(/^column/)).toBeNull();

    fireEvent.pointerDown(el, { pointerId: 1, clientX: 0, pointerType: "touch" });
    fireEvent.pointerUp(el, { pointerId: 1, clientX: 0, pointerType: "touch" });
    expect(screen.getByText("column 40")).toBeTruthy();
  });

  it("scrubs with a drag while unzoomed, as it always has", () => {
    render(<Harness />);
    const el = plotBox();
    fireEvent.pointerDown(el, { pointerId: 1, clientX: 100, pointerType: "touch" });
    fireEvent.pointerMove(el, { pointerId: 1, clientX: 455, pointerType: "touch" });
    expect(screen.getByText("column 45")).toBeTruthy();
    expect(screen.getByTestId("view").textContent).toBe("all");
  });

  it("a double tap shows the whole range again", () => {
    render(<Harness initial={{ from: 30, to: 60 }} />);
    const el = plotBox();
    for (let i = 0; i < 2; i++) {
      fireEvent.pointerDown(el, { pointerId: 1, clientX: 450, pointerType: "touch" });
      fireEvent.pointerUp(el, { pointerId: 1, clientX: 450, pointerType: "touch" });
    }
    expect(screen.getByTestId("view").textContent).toBe("all");
  });

  it("ignores a third finger during a pinch", () => {
    render(<Harness />);
    const el = plotBox();
    fireEvent.pointerDown(el, { pointerId: 1, clientX: 400, pointerType: "touch" });
    fireEvent.pointerDown(el, { pointerId: 2, clientX: 500, pointerType: "touch" });
    fireEvent.pointerDown(el, { pointerId: 3, clientX: 100, pointerType: "touch" });
    fireEvent.pointerMove(el, { pointerId: 2, clientX: 600, pointerType: "touch" });
    expect(screen.getByTestId("view").textContent).toBe("20-65");
  });

  it("two quick taps far apart are not a double tap", () => {
    render(<Harness initial={{ from: 30, to: 60 }} />);
    const el = plotBox();
    for (const x of [100, 700]) {
      fireEvent.pointerDown(el, { pointerId: 1, clientX: x, pointerType: "touch" });
      fireEvent.pointerUp(el, { pointerId: 1, clientX: x, pointerType: "touch" });
    }
    expect(screen.getByTestId("view").textContent).toBe("30-60");
  });

  it("a trackpad pinch zooms; a plain wheel is left to the page", () => {
    render(<Harness />);
    const el = plotBox();
    const plain = new WheelEvent("wheel", { deltaY: 100, cancelable: true, clientX: 450 });
    el.dispatchEvent(plain);
    expect(plain.defaultPrevented).toBe(false);
    expect(screen.getByTestId("view").textContent).toBe("all");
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
    expect(screen.getByTestId("view").textContent).not.toBe("all");
  });
});
