import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { type StandingWidget, type WidgetHelperLine, type WidgetTasks, api } from "../api/client";
import { WidgetTasksSection, byChat, runsWords } from "./WidgetTasks";

afterEach(() => vi.restoreAllMocks());

const HELPER: WidgetHelperLine = {
  brief: "Today's top stories about NVDA",
  name: "outlook.json",
  produced_at: "2026-12-30T15:02:00Z",
  tried_at: "2026-12-30T15:02:00Z",
  stale: false,
  hosts: ["reuters.com"],
  error: null,
  session_id: "h1",
  running: false,
  shape: "",
  mode: "agent",
  queries: [],
  rows: 3,
  max_age_h: 24,
  items: 3,
};

function row(over: Partial<StandingWidget> = {}): StandingWidget {
  return {
    id: "w1",
    session_id: "s1",
    chat_title: "Stocks",
    agent: "jerv",
    name: "morning-stocks",
    title: "Morning stocks",
    image_id: null,
    approved: true,
    schedule: {
      words: "weekdays at 7:00 AM",
      freq: "weekdays",
      times: ["07:00"],
      days: [],
      tz: "America/Chicago",
      next_run_at: null,
      failures: 0,
    },
    helper: HELPER,
    ...over,
  };
}

const DATA: WidgetTasks = {
  widgets: [
    row(),
    row({ id: "w2", name: "iss", title: "ISS", helper: null }),
    row({ id: "w3", session_id: "s2", chat_title: "Health", title: "Flu", schedule: null }),
  ],
  helpers: 2,
  max_helpers: 8,
  paused: false,
};

describe("the Tasks page's Widgets view", () => {
  it("groups the widgets under their chats and says when each runs", () => {
    const chats = byChat(DATA.widgets);
    expect(chats.map((c) => [c.title, c.rows.length])).toEqual([
      ["Stocks", 2],
      ["Health", 1],
    ]);
    expect(runsWords(DATA.widgets[0] as StandingWidget)).toBe("Runs weekdays at 7:00 AM");
    expect(runsWords(DATA.widgets[2] as StandingWidget)).toMatch(/researches when you refresh/);
  });

  it("shows N of 8 and opens a widget's chat on a tap", () => {
    const open = vi.fn();
    render(<WidgetTasksSection data={DATA} onOpenChat={open} onChanged={() => {}} />);
    expect(screen.getByText(/2 of 8 helpers on the box · 2 scheduled widgets/)).toBeTruthy();
    fireEvent.click(screen.getByText("Flu"));
    expect(open).toHaveBeenCalledWith("s2", "jerv");
  });

  it("pauses every helper and shows the box's answer", async () => {
    const paused = { ...DATA, paused: true };
    const call = vi.spyOn(api, "pauseWidgetHelpers").mockResolvedValue(paused);
    const changed = vi.fn();
    const { rerender } = render(
      <WidgetTasksSection data={DATA} onOpenChat={() => {}} onChanged={changed} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Pause all helpers" }));
    await waitFor(() => expect(changed).toHaveBeenCalledWith(paused));
    expect(call).toHaveBeenCalledWith("pause");
    rerender(<WidgetTasksSection data={paused} onOpenChat={() => {}} onChanged={changed} />);
    expect(screen.getByText(/Helpers are paused/)).toBeTruthy();
    expect(screen.getAllByText("paused")).toHaveLength(2);
    expect(screen.getByRole("button", { name: "Resume helpers" })).toBeTruthy();
  });
});
