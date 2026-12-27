import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, type WatchState, api } from "../api/client";
import { TurnDivider } from "./FullBrainSurface";
import type { ViewPayload } from "./types";
import { ToolView } from "./views/registry";

const DIGEST = "d".repeat(64);
const UNTIL = new Date(Date.now() + 2 * 3600_000).toISOString();

const view = (data: Record<string, unknown>): ViewPayload =>
  ({ view: "watch_receipt", surface: "inline", refs: [], data }) as unknown as ViewPayload;

const base = {
  watch_id: "wa1",
  session_id: "s1",
  widget_id: "w1",
  name: "airspace-sweep",
  every_seconds: 120,
  expires_at: UNTIL,
  push_when: "a plane inside 10 nm of SLC-4E",
  wake_when: "a plane inside 5 nm, under 8,000 ft",
  hold: 1,
  state: "watching",
  digest: DIGEST,
};

function state(over: Partial<WatchState> = {}): WatchState {
  return {
    id: "wa1",
    session_id: "s1",
    widget_id: "w1",
    name: "airspace-sweep",
    state: "watching",
    every_seconds: 120,
    expires_at: UNTIL,
    push_when: base.push_when,
    wake_when: base.wake_when,
    hold: 1,
    digest: DIGEST,
    code_changed: false,
    pushes_today: 0,
    wakes_today: 0,
    failing: false,
    last_error: null,
    last_run_at: null,
    ...over,
  };
}

afterEach(() => vi.restoreAllMocks());

describe("watch_receipt card", () => {
  it("names the widget by its title and names its watch for a jump to land on", async () => {
    vi.spyOn(api, "watch").mockResolvedValue(state({ title: "Where's the ISS" }));
    const { container } = render(
      <ToolView payload={view({ ...base, title: "Where's the ISS" })} />,
    );
    expect(await screen.findByText("Where's the ISS")).toBeTruthy();
    expect(container.querySelector('[data-watch="wa1"]')).not.toBeNull();
  });

  it("shows the cadence, the end, both rules and how often it fires, as the mock", async () => {
    vi.spyOn(api, "watch").mockResolvedValue(state());
    render(<ToolView payload={view(base)} />);
    expect(screen.getByText("Every 2 min")).toBeTruthy();
    expect(screen.getByText("a plane inside 10 nm of SLC-4E")).toBeTruthy();
    expect(screen.getByText("a plane inside 5 nm, under 8,000 ft")).toBeTruthy();
    expect(screen.getByText("once per alert, again only after it clears")).toBeTruthy();
    expect(screen.getByText("Wake Dave")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Pause" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Stop" })).toBeTruthy();
  });

  it("Pause, Resume and Stop go to the box and the card follows what it says", async () => {
    vi.spyOn(api, "watch").mockResolvedValue(state());
    const change = vi
      .spyOn(api, "changeWatch")
      .mockResolvedValueOnce(state({ state: "paused" }))
      .mockResolvedValueOnce(state())
      .mockResolvedValueOnce(state({ state: "ended" }));
    render(<ToolView payload={view(base)} />);
    fireEvent.click(screen.getByRole("button", { name: "Pause" }));
    await screen.findByRole("button", { name: "Resume" });
    expect(change).toHaveBeenLastCalledWith("wa1", "pause");
    fireEvent.click(screen.getByRole("button", { name: "Resume" }));
    await screen.findByRole("button", { name: "Pause" });
    expect(change).toHaveBeenLastCalledWith("wa1", "resume");
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    await screen.findByText("Not watching");
    expect(change).toHaveBeenLastCalledWith("wa1", "stop");
  });

  it("an ask has Allow and Don't, bound to the card's digest", async () => {
    vi.spyOn(api, "watch").mockResolvedValue(state({ state: "asking" }));
    const answer = vi.spyOn(api, "answerWatch").mockResolvedValue(state());
    render(<ToolView payload={view({ ...base, state: "asking", reason: "outside" })} />);
    expect(await screen.findByText(/Asked after Dave read outside text/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Allow" }));
    await screen.findByRole("button", { name: "Pause" });
    expect(answer).toHaveBeenCalledWith("wa1", "approve", DIGEST);
  });

  it("Don't ends the ask; a changed ask disables this card's answer", async () => {
    vi.spyOn(api, "watch").mockResolvedValue(state({ state: "asking" }));
    vi.spyOn(api, "answerWatch").mockResolvedValue(state({ state: "ended" }));
    const { unmount } = render(<ToolView payload={view({ ...base, state: "asking" })} />);
    fireEvent.click(await screen.findByRole("button", { name: "Don’t" }));
    await screen.findByText("Not watching");
    unmount();
    vi.spyOn(api, "watch").mockResolvedValue(state({ state: "asking", digest: "e".repeat(64) }));
    render(<ToolView payload={view({ ...base, state: "asking" })} />);
    await screen.findByText("A newer card asks about this watch.");
    expect((screen.getByRole("button", { name: "Allow" }) as HTMLButtonElement).disabled).toBe(
      true,
    );
  });

  it("a refused tap says why and shows the watch as the box has it", async () => {
    vi.spyOn(api, "watch")
      .mockResolvedValueOnce(state())
      .mockResolvedValueOnce(state({ state: "ended" }));
    vi.spyOn(api, "changeWatch").mockRejectedValue(
      new ApiError(409, "This watch has ended or isn't running."),
    );
    render(<ToolView payload={view(base)} />);
    fireEvent.click(screen.getByRole("button", { name: "Pause" }));
    await waitFor(() => expect(screen.getByText("Not watching")).toBeTruthy());
  });

  it("a failing watch says so, and a gone one reads as ended", async () => {
    vi.spyOn(api, "watch").mockResolvedValue(
      state({ failing: true, last_error: "source near.json answered 503" }),
    );
    const { unmount } = render(<ToolView payload={view({ ...base, hold: 2 })} />);
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByText(/keeps trying every 5 min/)).toBeTruthy();
    unmount();
    vi.spyOn(api, "watch").mockRejectedValue(new ApiError(404, "no such watch"));
    render(<ToolView payload={view(base)} />);
    await screen.findByText("Not watching");
  });

  it("a receipt it couldn't read says so and tries again, not Not watching", async () => {
    const got = vi
      .spyOn(api, "watch")
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValueOnce(state());
    render(<ToolView payload={view(base)} />);
    expect(await screen.findByText(/Couldn’t read where the/)).toBeTruthy();
    expect(screen.queryByText("Not watching")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(got).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByText(/Couldn’t read/)).toBeNull());
  });

  it("an ask says when its widget's code changed since the owner approved it", async () => {
    vi.spyOn(api, "watch").mockResolvedValue(state({ state: "asking", code_changed: true }));
    render(<ToolView payload={view({ ...base, state: "asking", code_changed: true })} />);
    expect(await screen.findByText(/code changed since you last approved it/)).toBeTruthy();
  });

  it("draws nothing for a payload without a watch", () => {
    const { container } = render(<ToolView payload={view({ name: "x" })} />);
    expect(container.querySelector(".wr-card")).toBeNull();
  });
});

describe("watch woke divider", () => {
  it("names the alert line that woke Dave", () => {
    render(
      <TurnDivider
        marker={{ watch_woke: "airspace-sweep", line: "N100DZ 4.1 nm from the pad", at: UNTIL }}
      />,
    );
    expect(screen.getByText("Watch woke Dave · N100DZ 4.1 nm from the pad")).toBeTruthy();
  });
});

describe("widget added divider", () => {
  it("says the card under it came from the library, not from Dave", () => {
    render(
      <TurnDivider
        marker={{ widget_added: "Where's the ISS", widget_id: "w9", at: new Date().toISOString() }}
      />,
    );
    expect(screen.getByText(/^Added from the widget library · Where's the ISS · /)).toBeTruthy();
  });
});
