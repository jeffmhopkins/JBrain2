import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { clearWatchJump, pendingWatchJump } from "../agent/watchJump";
import { type BoxWatch, api } from "../api/client";
import { WatchFloat, floatLook, unseenPushes } from "./WatchFloat";

vi.mock("../api/client", () => ({
  ApiError: Error,
  api: {
    boxWatches: vi.fn(),
    changeWatch: vi.fn(async () => ({})),
  },
  generatedImageSmallUrl: (id: string) => `/api/images/generated/${id}/small/640`,
}));
const boxWatches = vi.mocked(api.boxWatches);
const changeWatch = vi.mocked(api.changeWatch);

function row(over: Partial<BoxWatch> = {}): BoxWatch {
  const now = Date.now();
  return {
    id: "wa1",
    session_id: "s1",
    chat_title: "ISS Position Tracking",
    agent: "jerv",
    name: "wheres-the-iss",
    title: "Where's the ISS",
    state: "watching",
    every_seconds: 300,
    started_at: new Date(now - 45 * 60_000).toISOString(),
    expires_at: new Date(now + 75 * 60_000).toISOString(),
    failing: false,
    image_id: "img-1",
    last_run_at: new Date(now - 60_000).toISOString(),
    ...over,
  };
}

async function settle(): Promise<void> {
  await act(async () => {
    await Promise.resolve();
  });
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  localStorage.clear();
  clearWatchJump();
});
afterEach(() => {
  vi.useRealTimers();
  vi.clearAllMocks();
});

describe("the floating watch button", () => {
  it("shows nothing while no watch is open", async () => {
    boxWatches.mockResolvedValue({ watches: [], max: 10 });
    const { container } = render(<WatchFloat onOpenChat={() => undefined} />);
    await settle();
    expect(container).toBeEmptyDOMElement();
  });

  it("floats one round button with a ring and opens a row per watch", async () => {
    boxWatches.mockResolvedValue({ watches: [row()], max: 10 });
    render(<WatchFloat onOpenChat={() => undefined} />);
    await settle();
    const button = screen.getByRole("button", { name: "Watching Where's the ISS: show" });
    expect(button.className).toContain("watch-float ok");
    expect(button.querySelector(".wf-arc")).not.toBeNull();
    expect(button.getAttribute("data-snap-float")).toBe("");
    fireEvent.click(button);
    expect(screen.getByRole("region", { name: "Watches" })).toBeTruthy();
    expect(screen.getByText("Where's the ISS")).toBeTruthy();
    expect(screen.getByText("1h 15m left")).toBeTruthy();
    expect(screen.getByText(/^Checked .* · nothing pushed yet$/)).toBeTruthy();
    expect(document.querySelector(".watch-float-pic img")?.getAttribute("src")).toContain("img-1");
  });

  it("turns amber with a badge after a push until opened", async () => {
    const pushed = row({
      last_push_at: new Date().toISOString(),
      pushed_today: true,
      last_push_line: "Over the north",
    });
    boxWatches.mockResolvedValue({ watches: [pushed, row({ id: "wa2", title: "Moon" })], max: 10 });
    render(<WatchFloat onOpenChat={() => undefined} />);
    await settle();
    const button = screen.getByRole("button", { name: /^A watch pushed/ });
    expect(button.className).toContain("amb");
    expect(button.className).toContain("fired");
    expect(button.querySelector(".watch-float-badge")?.textContent).toBe("1");
    fireEvent.click(button);
    expect(screen.getByText(/^Pushed .*: Over the north$/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    // Seen: back to the plain look, with the two watches' count.
    const again = screen.getByRole("button", { name: "Watching 2 widgets: show" });
    expect(again.className).not.toContain("fired");
    expect(again.querySelector(".watch-float-badge")?.textContent).toBe("2");
  });

  it("goes red with ! when any watch is failing", async () => {
    boxWatches.mockResolvedValue({
      watches: [row(), row({ id: "wa2", failing: true }), row({ id: "wa3" })],
      max: 10,
    });
    render(<WatchFloat onOpenChat={() => undefined} />);
    await settle();
    const button = screen.getByRole("button", { name: /^A watch is failing/ });
    expect(button.className).toContain("bad");
    expect(button.querySelector(".wf-glyph")?.textContent).toBe("!");
    expect(button.querySelector(".watch-float-badge")?.textContent).toBe("3");
  });

  it("pauses, stops on a second tap, and goes to the chat at the watch", async () => {
    boxWatches.mockResolvedValue({ watches: [row()], max: 10 });
    const open = vi.fn();
    render(<WatchFloat onOpenChat={open} />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: /^Watching/ }));
    fireEvent.click(screen.getByRole("button", { name: "Pause Where's the ISS" }));
    await settle();
    expect(changeWatch).toHaveBeenCalledWith("wa1", "pause");
    fireEvent.click(screen.getByRole("button", { name: "Stop Where's the ISS" }));
    expect(changeWatch).not.toHaveBeenCalledWith("wa1", "stop");
    fireEvent.click(screen.getByRole("button", { name: "Tap again to stop Where's the ISS" }));
    await settle();
    expect(changeWatch).toHaveBeenCalledWith("wa1", "stop");
    fireEvent.click(screen.getByRole("button", { name: "Go to chat" }));
    expect(open).toHaveBeenCalledWith("s1", "jerv");
    expect(pendingWatchJump("s1")).toBe("wa1");
  });
});

describe("its look", () => {
  it("counts only pushes after the owner last looked", () => {
    const at = Date.parse("2026-12-27T17:00:00Z");
    const push = { last_push_at: "2026-12-27T17:10:00Z" };
    const rows = [row({ ...push, pushed_today: true }), row({ id: "b" })];
    expect(unseenPushes(rows, at)).toHaveLength(1);
    // Yesterday's push, unseen or not, lights nothing: amber is for today's.
    expect(unseenPushes([row({ ...push, pushed_today: false })], at)).toHaveLength(0);
    expect(unseenPushes(rows, at + 3_600_000)).toHaveLength(0);
  });

  it("is grey with a pause glyph when every watch is paused", () => {
    const look = floatLook([row({ state: "paused" })], 0, Date.now());
    expect(look.tone).toBe("grey");
    expect(look.glyph).toBe("pause");
  });
});
