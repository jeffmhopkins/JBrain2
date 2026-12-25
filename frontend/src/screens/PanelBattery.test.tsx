import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { PanelStatusOut } from "../api/client";
import { lineValue } from "./DeskPanels";
import { PanelBattery, batteryLabel } from "./PanelBattery";

function json(body: unknown): Response {
  return new Response(JSON.stringify(body), { headers: { "Content-Type": "application/json" } });
}

function panel(over: Partial<PanelStatusOut> = {}): PanelStatusOut {
  return {
    device_id: "panel-quorra",
    name: "Quorra",
    role: "jpet",
    reported_at: "",
    version: "0.4.28",
    age_s: 120,
    report: {},
    ...over,
  };
}

describe("batteryLabel", () => {
  it("says the level, and charging", () => {
    expect(batteryLabel(panel({ battery_pct: 64 }))).toBe("Battery 64%");
    expect(batteryLabel(panel({ battery_pct: 64, battery_charging: true }))).toBe(
      "Battery 64%, charging",
    );
  });

  it("marks a quiet panel's level as the last one it sent", () => {
    expect(batteryLabel(panel({ battery_pct: 12, age_s: 3 * 86_400 }))).toBe(
      "Battery 12% when last heard, 3 days ago",
    );
  });

  it("has nothing to say for a panel that cannot measure one", () => {
    expect(batteryLabel(panel())).toBeNull();
    expect(batteryLabel(panel({ battery_pct: null }))).toBeNull();
  });
});

describe("lineValue", () => {
  it("puts the level between the role and the age", () => {
    expect(lineValue(panel({ battery_pct: 64 }))).toBe("64% · 2 min ago");
    expect(lineValue(panel({ role: "display", battery_pct: 9, battery_charging: true }))).toBe(
      "display · 9% charging · 2 min ago",
    );
    expect(lineValue(panel())).toBe("2 min ago");
  });
});

describe("PanelBattery", () => {
  const fetchMock = vi.fn<typeof fetch>();
  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
  });
  afterEach(() => vi.unstubAllGlobals());

  it("plots the history with the quiet stretch left as a gap", async () => {
    fetchMock.mockResolvedValue(
      json({ start_ms: 0, step_ms: 1_800_000, pct: [90, 80, null, null, 60], charging: [] }),
    );
    const { container } = render(<PanelBattery panel={panel({ battery_pct: 60 })} />);
    await waitFor(() => expect(container.querySelector(".plot-svg")).not.toBeNull());
    expect(String(fetchMock.mock.calls[0]?.[0])).toBe(
      "/api/endpoint/panels/panel-quorra/battery?seconds=86400&buckets=48",
    );
    expect(screen.getByText("Battery 60%")).toBeTruthy();
    // Two runs, one either side of the gap: the line lifts rather than bridging it.
    const line = [...container.querySelectorAll(".plot-svg path")].find(
      (p) => p.getAttribute("fill") === "none",
    );
    expect(line?.getAttribute("d")?.match(/M/g)?.length).toBe(2);
  });

  it("shows nothing for a panel with no level and no history", async () => {
    fetchMock.mockResolvedValue(json({ start_ms: 0, step_ms: 60_000, pct: [null], charging: [] }));
    const { container } = render(<PanelBattery panel={panel()} />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    await waitFor(() => expect(container.innerHTML).toBe(""));
  });

  it("keeps the range picker after switching to a range with no levels", async () => {
    fetchMock.mockImplementation(async (input) =>
      json(
        String(input).includes("seconds=86400")
          ? { start_ms: 0, step_ms: 60_000, pct: [70, 71], charging: [] }
          : { start_ms: 0, step_ms: 60_000, pct: [null, null], charging: [] },
      ),
    );
    // No level on the latest report: the cell was pulled, but the day before had one.
    render(<PanelBattery panel={panel()} />);
    await waitFor(() => expect(screen.getByRole("button", { name: "30d" })).toBeTruthy());
    fireEvent.click(screen.getByRole("button", { name: "30d" }));
    await waitFor(() => expect(screen.getByText("No levels in this range.")).toBeTruthy());
    expect(screen.getByRole("button", { name: "24h" })).toBeTruthy();
  });
});
