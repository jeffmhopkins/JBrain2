import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, type SharedWidget, api } from "../api/client";
import { REDRAW_EVERY_MS, WidgetShareApp } from "./WidgetShareApp";

const share = vi.hoisted(() => ({ token: "tok" as string | null }));
vi.mock("../agent/widgetShare", async (orig) => ({
  ...(await orig<typeof import("../agent/widgetShare")>()),
  parseWidgetSharePath: () => share.token,
}));

const OLD: SharedWidget = {
  title: "Episode Countdown",
  description: "A countdown to the next episode.",
  has_picture: true,
  drawn_at: "2026-12-29T20:00:00Z",
  width: 720,
};
const NEW: SharedWidget = { ...OLD, drawn_at: "2026-12-29T22:15:00Z" };

describe("WidgetShareApp", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    share.token = "tok";
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("shows the widget, then the picture its redraw drew", async () => {
    vi.spyOn(api, "widgetShareView").mockResolvedValue(OLD);
    const redraw = vi.spyOn(api, "redrawWidgetShare").mockResolvedValue(NEW);
    render(<WidgetShareApp />);
    expect(await screen.findByRole("heading", { name: "Episode Countdown" })).toBeInTheDocument();
    expect(screen.getByText("A countdown to the next episode.")).toBeInTheDocument();
    const img = await screen.findByRole("img");
    await vi.waitFor(() =>
      expect(img.getAttribute("src")).toBe(
        `/api/widget-share/tok/picture?v=${encodeURIComponent(NEW.drawn_at as string)}`,
      ),
    );
    expect(redraw).toHaveBeenCalledWith("tok");
  });

  it("asks again every two minutes while it is on screen", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.spyOn(api, "widgetShareView").mockResolvedValue(OLD);
    const redraw = vi.spyOn(api, "redrawWidgetShare").mockResolvedValue(NEW);
    render(<WidgetShareApp />);
    await screen.findByRole("heading", { name: "Episode Countdown" });
    await vi.waitFor(() => expect(redraw).toHaveBeenCalledTimes(1));
    await act(async () => {
      vi.advanceTimersByTime(REDRAW_EVERY_MS);
    });
    await vi.waitFor(() => expect(redraw).toHaveBeenCalledTimes(2));
  });

  it("says a revoked link no longer works", async () => {
    vi.spyOn(api, "widgetShareView").mockRejectedValue(new ApiError(404, "gone"));
    render(<WidgetShareApp />);
    expect(await screen.findByText("This link no longer works")).toBeInTheDocument();
  });

  it("keeps the picture when a redraw fails", async () => {
    vi.spyOn(api, "widgetShareView").mockResolvedValue(OLD);
    vi.spyOn(api, "redrawWidgetShare").mockRejectedValue(new ApiError(429, "rate limited"));
    render(<WidgetShareApp />);
    expect(await screen.findByRole("img")).toBeInTheDocument();
    await vi.waitFor(() => expect(screen.getByText(/Drawn/)).toBeInTheDocument());
  });

  it("labels the research its picture draws, in the box's words", async () => {
    const helped: SharedWidget = {
      ...OLD,
      research: { hosts: ["reuters.com"], at: "2026-12-29T15:02:00Z", stopped: false },
    };
    vi.spyOn(api, "widgetShareView").mockResolvedValue(helped);
    vi.spyOn(api, "redrawWidgetShare").mockResolvedValue(helped);
    render(<WidgetShareApp />);
    expect(await screen.findByText(/^Research · reuters\.com · /)).toBeInTheDocument();
  });
});
