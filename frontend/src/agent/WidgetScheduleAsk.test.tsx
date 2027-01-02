import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, type WidgetCardState, api } from "../api/client";
import type { ViewPayload } from "./types";
import { ToolView } from "./views/registry";

const view = (data: Record<string, unknown>): ViewPayload =>
  ({ view: "widget_schedule_ask", surface: "inline", refs: [], data }) as unknown as ViewPayload;

const data = {
  widget_id: "w1",
  session_id: "s1",
  name: "snow-watch",
  title: "Boone Snow Watch",
  words: "every 6 hours from 3:00 AM until Tue, Jan 12",
  schedule: {
    freq: "hours",
    times: ["03:00"],
    days: [],
    tz: "America/New_York",
    every: 6,
    until: "2027-01-12",
  },
};

afterEach(() => vi.restoreAllMocks());

describe("widget_schedule_ask card", () => {
  it("says the exact schedule and sets only that one on Allow", async () => {
    const set = vi
      .spyOn(api, "setWidgetSchedule")
      .mockResolvedValue({ id: "w1" } as unknown as WidgetCardState);
    render(<ToolView payload={view(data)} />);
    expect(screen.getByText(/every 6 hours from 3:00 AM until Tue, Jan 12\?/)).toBeTruthy();
    expect(screen.queryByText(/no end day/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Allow" }));
    await waitFor(() => expect(screen.getByText(/runs every 6 hours/)).toBeTruthy());
    expect(set).toHaveBeenCalledWith("w1", {
      freq: "hours",
      times: ["03:00"],
      days: [],
      until: "2027-01-12",
      every: 6,
    });
  });

  it("says when it never ends, that each run researches, and what outside text led to it", () => {
    const forGood = { ...data.schedule, until: undefined };
    render(
      <ToolView
        payload={view({ ...data, schedule: forGood, researches: true, outside: "a web page" })}
      />,
    );
    expect(screen.getByText(/with no end day\?/)).toBeTruthy();
    expect(screen.getByText(/researches the web with its helper/)).toBeTruthy();
    expect(screen.getByText(/\(a web page\)/)).toBeTruthy();
  });

  it("shows the box's words when the tap is refused, and Don't sets nothing", async () => {
    vi.spyOn(api, "setWidgetSchedule").mockRejectedValue(
      new ApiError(400, "until 2027-01-12 has already passed."),
    );
    render(<ToolView payload={view(data)} />);
    fireEvent.click(screen.getByRole("button", { name: "Allow" }));
    expect(await screen.findByRole("alert")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Don’t" }));
    expect(screen.getByText(/stays off a schedule/)).toBeTruthy();
  });
});
