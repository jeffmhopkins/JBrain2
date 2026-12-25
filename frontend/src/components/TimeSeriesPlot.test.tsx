import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { type PlotSeries, TimeSeriesPlot } from "./TimeSeriesPlot";

function series(over: Partial<PlotSeries> = {}): PlotSeries {
  return {
    label: "CPU",
    lines: [{ color: "var(--steel)", values: [1, 2, 3] }],
    fmt: (v) => v.toFixed(1),
    ...over,
  };
}

describe("TimeSeriesPlot", () => {
  it("renders one sparkline per series with current + peak/low readouts", () => {
    const { getByText } = render(
      <TimeSeriesPlot
        series={[series({ lines: [{ color: "var(--steel)", values: [1, 4, 2] }] })]}
      />,
    );
    expect(getByText("CPU")).toBeInTheDocument();
    expect(getByText("2.0")).toBeInTheDocument(); // current = last value
    expect(getByText("4.0 peak")).toBeInTheDocument();
    expect(getByText("1.0 low")).toBeInTheDocument();
  });

  it("omits a series whose values are all null, and renders nothing when all empty", () => {
    const { container, queryByText } = render(
      <TimeSeriesPlot
        series={[
          series({ label: "GPU", lines: [{ color: "var(--steel)", values: [null, null] }] }),
          series({ label: "Fan", lines: [{ color: "var(--steel)", values: [3] }] }),
        ]}
      />,
    );
    expect(queryByText("GPU")).toBeNull(); // all-null series dropped
    expect(queryByText("Fan")).not.toBeNull();

    const { container: empty } = render(
      <TimeSeriesPlot
        series={[series({ lines: [{ color: "var(--steel)", values: [null, null] }] })]}
      />,
    );
    expect(empty.querySelector(".plot-stack")).toBeNull();
    expect(container.querySelector(".plot-stack")).not.toBeNull();
  });

  it("breaks the line at null gaps rather than dropping to zero", () => {
    const { container } = render(
      <TimeSeriesPlot
        series={[series({ lines: [{ color: "var(--steel)", values: [1, null, 3] }] })]}
      />,
    );
    // The stroked line is the last path; a gap starts a new sub-path (two M cmds).
    const paths = container.querySelectorAll("path");
    const d = paths[paths.length - 1]?.getAttribute("d") ?? "";
    expect((d.match(/M/g) ?? []).length).toBe(2);
  });

  it("draws a faint peak line above the average when a band is given", () => {
    const { container } = render(
      <TimeSeriesPlot
        series={[
          series({ lines: [{ color: "var(--steel)", values: [1, 2, 3], band: [2, 3, 5] }] }),
        ]}
      />,
    );
    // The peak is a faint stroked line (not a floor-anchored fill, which reads as
    // "quantity used"): a second path with reduced stroke-opacity and no fill.
    const faint = [...container.querySelectorAll("path")].filter(
      (p) => p.getAttribute("stroke-opacity") === "0.5" && p.getAttribute("fill") === "none",
    );
    expect(faint.length).toBe(1);
    expect(container.querySelector("path[fill-opacity]")).toBeNull(); // no area fill
    // Peak/low span the peak line too, so the true peak (5) is the axis max.
    expect(container.textContent).toContain("5.0 peak");
  });

  it("renders a colored legend swatch per line for a multi-line panel", () => {
    const { container, getByText } = render(
      <TimeSeriesPlot
        series={[
          series({
            label: "Network",
            lines: [
              { label: "down", color: "var(--periwinkle)", values: [1, 2] },
              { label: "up", color: "var(--orchid)", values: [3, 4] },
            ],
          }),
        ]}
      />,
    );
    expect(getByText("down")).toBeInTheDocument();
    expect(getByText("up")).toBeInTheDocument();
    expect(container.querySelectorAll(".plot-swatch").length).toBe(2);
  });
});

describe("a stacked band", () => {
  const stacked = (cache: (number | null)[]) =>
    render(
      <TimeSeriesPlot
        series={[
          {
            label: "Memory",
            lines: [
              { label: "in use", color: "violet", values: [40, 50, 60] },
              { label: "cache", color: "violet", stacked: true, values: cache },
            ],
            fmt: (v) => `${v}%`,
          },
        ]}
      />,
    );

  it("shades between the line and its top instead of drawing a second line", () => {
    const { container, getByText } = stacked([10, 10, 10]);
    const paths = [...container.querySelectorAll(".plot-svg path")];
    // One shaded area and one line: the cache is never stroked.
    expect(paths.filter((p) => p.getAttribute("fill") === "violet")).toHaveLength(1);
    expect(paths.filter((p) => p.getAttribute("stroke") === "violet")).toHaveLength(1);
    // Each readout is its own value, and the axis reports the line, not line + cache.
    expect(getByText("10%")).toBeInTheDocument();
    expect(getByText("60% peak")).toBeInTheDocument();
    expect(getByText("40% low")).toBeInTheDocument();
  });

  it("leaves a gap where the band has no value rather than closing across it", () => {
    const { container } = stacked([10, null, 10]);
    const area = [...container.querySelectorAll(".plot-svg path")].find(
      (p) => p.getAttribute("fill") === "violet",
    );
    expect(area?.getAttribute("d")?.match(/M/g)).toHaveLength(2);
  });

  it("draws no band at all for a bucket range that never had one", () => {
    const { container } = stacked([null, null, null]);
    const fills = [...container.querySelectorAll(".plot-svg path")].filter(
      (p) => p.getAttribute("fill") === "violet",
    );
    expect(fills).toHaveLength(0);
  });
});

describe("a series sitting at its floor", () => {
  it("draws a visible line for an all-zero series rather than clipping it away", () => {
    // A token rate of exactly zero is the commonest case, and it used to land on the
    // viewBox edge with half its stroke outside — so a real zero looked identical to no
    // data. Gap means "we were not told"; floor means "it was zero".
    const { container } = render(
      <TimeSeriesPlot
        series={[
          {
            label: "tokens/sec",
            lines: [{ color: "steel", values: [0, 0, 0] }],
            fmt: (v) => `${v}/s`,
          },
        ]}
      />,
    );

    const path = container.querySelector(".plot-svg path");
    expect(path).not.toBeNull();
    const d = path?.getAttribute("d") ?? "";
    // Every y must sit strictly inside the 32-unit box, not on its boundary.
    const ys = [...d.matchAll(/[ML]\s*[\d.]+\s+([\d.]+)/g)].map((m) => Number(m[1]));
    expect(ys.length).toBeGreaterThan(0);
    for (const y of ys) {
      expect(y).toBeLessThan(32);
      expect(y).toBeGreaterThan(0);
    }
  });

  it("still omits a series that is genuinely all gaps", () => {
    // The distinction this whole change is about: nulls draw nothing at all.
    const { container } = render(
      <TimeSeriesPlot
        series={[
          {
            label: "tokens/sec",
            lines: [{ color: "steel", values: [null, null] }],
            fmt: (v) => `${v}/s`,
          },
        ]}
      />,
    );

    expect(container.querySelector(".plot-svg")).toBeNull();
  });
});
