import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { type CastNow, api } from "../api/client";
import { CastFloat } from "./CastFloat";

vi.mock("../api/client", () => ({
  api: {
    castNow: vi.fn(),
    castStop: vi.fn(async () => ({ id: "n1", stopped: {} })),
    castVolume: vi.fn(),
    castControl: vi.fn(async () => ({ done: true, why: "", player: {} })),
  },
  castFrameUrl: (id: string) => `/api/cast/${id}/frame`,
}));
const castNow = vi.mocked(api.castNow);
const castStop = vi.mocked(api.castStop);
const castVolume = vi.mocked(api.castVolume);
const castControl = vi.mocked(api.castControl);

function row(over: Partial<CastNow> = {}): CastNow {
  const now = Date.now();
  return {
    notice_id: "n1",
    tv_id: "parents",
    tv_name: "Parents",
    sender: "jerv",
    title: "Starbase pad cam",
    started_at: new Date(now - 60_000).toISOString(),
    until: new Date(now + 3600_000).toISOString(),
    kind: "cast",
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
});
afterEach(() => {
  vi.useRealTimers();
  vi.clearAllMocks();
});

describe("CastFloat", () => {
  it("shows nothing while nothing is casting", async () => {
    castNow.mockResolvedValue([]);
    const { container } = render(<CastFloat />);
    await settle();
    expect(container).toBeEmptyDOMElement();
  });

  it("floats one button with the TV count and opens the list", async () => {
    castNow.mockResolvedValue([
      row(),
      row({
        notice_id: "n2",
        tv_id: "living",
        tv_name: "Living room",
        kind: "live",
        sender: "owner",
        title: "Porch · live",
      }),
    ]);
    render(<CastFloat />);
    const button = await screen.findByRole("button", { name: "Casting to 2 TVs: show what's on" });
    expect(button).toHaveTextContent("2");
    fireEvent.click(button);
    expect(screen.getByText("Casting to 2 TVs")).toBeInTheDocument();
    expect(screen.getByText("Parents · started by Jerv")).toBeInTheDocument();
    expect(screen.getByText("Living room · from Cameras")).toBeInTheDocument();
    expect(screen.getByText("LIVE")).toBeInTheDocument();
  });

  it("stops one TV and lets the box's next read drop it", async () => {
    castNow.mockResolvedValue([row(), row({ tv_id: "kitchen", tv_name: "Kitchen" })]);
    render(<CastFloat />);
    fireEvent.click(await screen.findByRole("button", { name: /^Casting to 2 TVs/ }));
    await settle();
    castNow.mockResolvedValue([row({ tv_id: "kitchen", tv_name: "Kitchen" })]);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Stop Starbase pad cam on Parents" }));
    });
    expect(castStop).toHaveBeenCalledWith("n1", ["parents"]);
    expect(screen.getByText("Casting to 1 TV")).toBeInTheDocument();
    expect(screen.queryByText(/^Parents ·/)).toBeNull();
  });

  it("asks a second tap before Stop all, and stops each cast on its own TVs", async () => {
    castNow.mockResolvedValue([
      row(),
      row({ tv_id: "kitchen", tv_name: "Kitchen" }),
      row({ notice_id: "n2", tv_id: "den", tv_name: "Den" }),
    ]);
    render(<CastFloat />);
    fireEvent.click(await screen.findByRole("button", { name: /^Casting to 3 TVs/ }));
    await settle();
    castNow.mockResolvedValue([]);
    fireEvent.click(screen.getByRole("button", { name: "Stop all" }));
    expect(castStop).not.toHaveBeenCalled();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Tap again to stop all" }));
    });
    expect(castStop).toHaveBeenCalledWith("n1", ["parents", "kitchen"]);
    expect(castStop).toHaveBeenCalledWith("n2", ["den"]);
    expect(screen.queryByRole("button", { name: /^Casting to/ })).toBeNull();
  });

  it("gives a row its Stop back when the stop never reached the box", async () => {
    castNow.mockResolvedValue([row()]);
    castStop.mockRejectedValueOnce(new Error("offline"));
    render(<CastFloat />);
    fireEvent.click(await screen.findByRole("button", { name: /^Casting to 1 TV/ }));
    await settle();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Stop Starbase pad cam on Parents" }));
    });
    expect(castStop).toHaveBeenCalledWith("n1", ["parents"]);
    expect(
      screen.getByRole("button", { name: "Stop Starbase pad cam on Parents" }),
    ).toBeInTheDocument();
  });

  it("closes on Escape and on the scrim", async () => {
    castNow.mockResolvedValue([row()]);
    const { container } = render(<CastFloat />);
    const button = await screen.findByRole("button", { name: /^Casting to 1 TV/ });
    fireEvent.click(button);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByText("Casting to 1 TV")).toBeNull();
    fireEvent.click(button);
    const scrim = container.querySelector(".cast-float-scrim");
    expect(scrim).not.toBeNull();
    fireEvent.click(scrim as Element);
    expect(screen.queryByText("Casting to 1 TV")).toBeNull();
    expect(screen.queryByRole("button", { name: "Stop all" })).toBeNull();
  });

  it("says when the TV can't be reached, and picks up a cast that starts later", async () => {
    castNow.mockResolvedValueOnce([]);
    render(<CastFloat />);
    await settle();
    castNow.mockResolvedValue([row({ on_screen: "unknown" })]);
    await act(async () => {
      vi.advanceTimersByTime(15_000);
    });
    fireEvent.click(await screen.findByRole("button", { name: /^Casting to 1 TV/ }));
    expect(screen.getByText(/^Can't reach the TV right now · /)).toBeInTheDocument();
  });

  it("says a cast the box lost track of, with no volume to set", async () => {
    castNow.mockResolvedValue([row({ on_screen: "lost", volume: null })]);
    render(<CastFloat />);
    fireEvent.click(await screen.findByRole("button", { name: /^Casting to 1 TV/ }));
    expect(screen.getByText(/^The box restarted and lost track of it · /)).toBeInTheDocument();
    expect(screen.queryByRole("slider")).toBeNull();
    expect(screen.getByRole("button", { name: /^Dismiss Starbase pad cam/ })).toBeInTheDocument();
  });

  it("sets the TV's volume from the slider and the steps", async () => {
    castNow.mockResolvedValue([row({ volume: 40 })]);
    castVolume.mockImplementation(async (_id, _tv, level) => ({
      set: true,
      volume: level ?? 40,
      why: "",
    }));
    render(<CastFloat />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: /Casting to 1 TV/ }));
    const slider = screen.getByLabelText("Parents volume") as HTMLInputElement;
    expect(slider.value).toBe("40");
    fireEvent.change(slider, { target: { value: "20" } });
    fireEvent.pointerUp(slider);
    await settle();
    expect(castVolume).toHaveBeenLastCalledWith("n1", "parents", 20);
    // The poll still reads 40 from before the change: the level asked for stays shown.
    expect(slider.value).toBe("20");
    fireEvent.click(screen.getByRole("button", { name: "Turn Parents down" }));
    await settle();
    expect(castVolume).toHaveBeenLastCalledWith("n1", "parents", 15);
    // A TV that rounded it to its own step: after a while the slider shows what the TV says.
    await act(async () => {
      vi.advanceTimersByTime(7_000);
    });
    expect(slider.value).toBe("40");
  });

  it("sends a drag that ended without a release", async () => {
    castNow.mockResolvedValue([row({ volume: 40 })]);
    castVolume.mockResolvedValue({ set: true, volume: 60, why: "" });
    render(<CastFloat />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: /Casting to 1 TV/ }));
    const slider = screen.getByLabelText("Parents volume");
    fireEvent.change(slider, { target: { value: "60" } });
    fireEvent.pointerCancel(slider);
    await settle();
    expect(castVolume).toHaveBeenCalledWith("n1", "parents", 60);
  });

  it("says why a TV kept its volume, and offers no slider for a fixed one", async () => {
    castNow.mockResolvedValue([
      row({ volume: 40 }),
      row({ notice_id: "n2", tv_id: "den", tv_name: "Den", volume: 30, volume_fixed: true }),
    ]);
    castVolume.mockResolvedValue({ set: false, volume: 40, why: "busy" });
    render(<CastFloat />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: /Casting to 2 TVs/ }));
    expect(screen.queryByLabelText("Den volume")).toBeNull();
    expect(screen.getByText(/only the TV's remote changes it/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Turn Parents up" }));
    await settle();
    expect(screen.getByText(/busy starting a cast/)).toBeInTheDocument();
    expect((screen.getByLabelText("Parents volume") as HTMLInputElement).value).toBe("40");
  });

  it("shows no volume for a TV whose volume can't be read", async () => {
    castNow.mockResolvedValue([row({ volume: null })]);
    render(<CastFloat />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: /Casting to 1 TV/ }));
    expect(screen.queryByLabelText("Parents volume")).toBeNull();
  });

  it("opens a remote for a video and works its player", async () => {
    castNow.mockResolvedValue([
      row({
        volume: 40,
        player_state: "PLAYING",
        position: 100,
        duration: 600,
        can_pause: true,
        can_seek: true,
      }),
    ]);
    render(<CastFloat />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: /Casting to 1 TV/ }));
    fireEvent.click(screen.getByRole("button", { name: "Remote for Parents" }));
    expect(screen.getByText("1:40")).toBeInTheDocument();
    expect(screen.getByText("10:00")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Pause Starbase pad cam on Parents" }));
    await settle();
    expect(castControl).toHaveBeenLastCalledWith("n1", "parents", "pause", undefined);
    fireEvent.click(screen.getByRole("button", { name: "Ahead 30 seconds on Parents" }));
    await settle();
    expect(castControl).toHaveBeenLastCalledWith("n1", "parents", "jump", 30);
    const bar = screen.getByLabelText("Where Starbase pad cam is on Parents");
    fireEvent.change(bar, { target: { value: "300" } });
    // One drag ends as a pointerup and then a mouseup: one seek.
    fireEvent.pointerUp(bar);
    fireEvent.mouseUp(bar);
    await settle();
    expect(castControl.mock.calls.filter((c) => c[2] === "seek")).toHaveLength(1);
    expect(castControl).toHaveBeenLastCalledWith("n1", "parents", "seek", 300);
    fireEvent.click(screen.getByRole("button", { name: "Mute Parents" }));
    await settle();
    expect(castControl).toHaveBeenLastCalledWith("n1", "parents", "mute", undefined);
    // Arrow keys move the bar and send once they stop; Tab sends nothing.
    castControl.mockClear();
    fireEvent.change(bar, { target: { value: "310" } });
    fireEvent.keyUp(bar, { key: "ArrowRight" });
    fireEvent.change(bar, { target: { value: "320" } });
    fireEvent.keyUp(bar, { key: "ArrowRight" });
    fireEvent.keyUp(bar, { key: "Tab" });
    await act(async () => {
      vi.advanceTimersByTime(500);
    });
    expect(castControl.mock.calls).toEqual([["n1", "parents", "seek", 320]]);
  });

  it("loops a YouTube video, and offers no loop for anything else", async () => {
    const video = {
      player_state: "PLAYING",
      position: 30,
      duration: 120,
      can_pause: true,
      can_seek: true,
    };
    castNow.mockResolvedValue([
      row({ ...video, can_loop: true, loop: false }),
      row({ ...video, notice_id: "n2", tv_id: "den", tv_name: "Den", title: "Clip" }),
    ]);
    render(<CastFloat />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: /Casting to 2 TVs/ }));
    fireEvent.click(screen.getByRole("button", { name: "Remote for Parents" }));
    fireEvent.click(screen.getByRole("button", { name: "Remote for Den" }));
    expect(screen.queryByRole("button", { name: "Loop Clip on Den" })).toBeNull();
    const loop = screen.getByRole("button", { name: "Loop Starbase pad cam on Parents" });
    expect(loop).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(loop);
    await settle();
    expect(castControl).toHaveBeenLastCalledWith("n1", "parents", "loop", undefined);
  });

  it("turns a loop that is on off", async () => {
    castNow.mockResolvedValue([
      row({
        player_state: "PLAYING",
        position: 30,
        duration: 120,
        can_pause: true,
        can_seek: true,
        can_loop: true,
        loop: true,
      }),
    ]);
    render(<CastFloat />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: /Casting to 1 TV/ }));
    fireEvent.click(screen.getByRole("button", { name: "Remote for Parents" }));
    const loop = screen.getByRole("button", { name: "Loop Starbase pad cam on Parents" });
    expect(loop).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(loop);
    await settle();
    expect(castControl).toHaveBeenLastCalledWith("n1", "parents", "unloop", undefined);
  });

  it("offers no remote for a still, and no scrub bar for a live stream", async () => {
    castNow.mockResolvedValue([
      row({ volume: 40 }),
      row({
        notice_id: "n2",
        tv_id: "den",
        tv_name: "Den",
        title: "News",
        player_state: "PAUSED",
        position: 5,
        duration: null,
        can_pause: true,
      }),
    ]);
    castControl.mockResolvedValueOnce({ done: false, why: "no_answer", player: {} });
    render(<CastFloat />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: /Casting to 2 TVs/ }));
    const toggles = screen.getAllByRole("button", { name: /^Remote for/ });
    expect(toggles).toHaveLength(1);
    fireEvent.click(toggles[0] as HTMLElement);
    expect(screen.getByText("LIVE")).toBeInTheDocument();
    expect(screen.getByText("Paused")).toBeInTheDocument();
    expect(screen.queryByLabelText(/Where News is/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Play News on Den" }));
    await settle();
    expect(screen.getByText(/didn't answer/)).toBeInTheDocument();
  });
  it("shows a live stream as live, or how far behind it is, and jumps back to live", async () => {
    // The Big TV's 24/7 fireplace: hours of media time in, with a duration that is no end.
    const live = {
      volume: 40,
      player_state: "PLAYING",
      position: 1272853,
      duration: 1276453,
      can_pause: true,
      can_seek: true,
      live: true,
      live_start: 1272853 - 3600,
      live_end: 1272853,
    };
    castNow.mockResolvedValue([row(live)]);
    render(<CastFloat />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: /Casting to 1 TV/ }));
    fireEvent.click(screen.getByRole("button", { name: "Remote for Parents" }));
    expect(screen.getByText("LIVE")).toBeInTheDocument();
    expect(screen.queryByText(/353:/)).toBeNull();
    // At live there is nothing to jump ahead into.
    expect(screen.getByRole("button", { name: "Ahead 30 seconds on Parents" })).toBeDisabled();
    const bar = screen.getByLabelText("Where Starbase pad cam is on Parents") as HTMLInputElement;
    expect([bar.min, bar.max, bar.value]).toEqual(["1269253", "1272853", "1272853"]);
    // Dragged back ten minutes: moved by how far, since the place is past what a seek names.
    fireEvent.change(bar, { target: { value: String(1272853 - 600) } });
    expect(screen.getByText("10 min behind")).toBeInTheDocument();
    fireEvent.pointerUp(bar);
    await settle();
    expect(castControl).toHaveBeenLastCalledWith("n1", "parents", "jump", -600);
    castNow.mockResolvedValue([row({ ...live, position: 1272853 - 3570 })]);
    await act(async () => {
      vi.advanceTimersByTime(6000);
    });
    await settle();
    const back = screen.getByRole("button", {
      name: /^59 min behind live: jump to live on Parents/,
    });
    expect(screen.queryByText("LIVE")).toBeNull();
    fireEvent.click(back);
    await settle();
    const [, , op, by] = castControl.mock.calls.at(-1) ?? [];
    expect(op).toBe("jump");
    expect(by).toBeGreaterThanOrEqual(3570);
  });

  it("stops every cast when the button is dragged onto the delete target", async () => {
    castNow.mockResolvedValue([
      row(),
      row({ notice_id: "n2", tv_id: "kitchen", tv_name: "Kitchen" }),
    ]);
    render(<CastFloat />);
    const button = await screen.findByRole("button", { name: /^Casting to 2 TVs/ });
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (
      this: HTMLElement,
    ) {
      const trash = this.classList.contains("snap-trash");
      return {
        left: trash ? 450 : 0,
        right: trash ? 570 : 0,
        top: trash ? 640 : 0,
        bottom: trash ? 700 : 0,
      } as DOMRect;
    });
    fireEvent.pointerDown(button, { button: 0, pointerId: 1, clientX: 990, clientY: 80 });
    fireEvent.pointerMove(button, { pointerId: 1, clientX: 700, clientY: 400 });
    fireEvent.pointerMove(button, { pointerId: 1, clientX: 500, clientY: 660 });
    expect(screen.getByText("Let go to stop all casts")).toBeInTheDocument();
    fireEvent.pointerUp(button, { pointerId: 1, clientX: 500, clientY: 660 });
    fireEvent.click(button);
    await settle();
    expect(castStop).toHaveBeenCalledWith("n1", ["parents"]);
    expect(castStop).toHaveBeenCalledWith("n2", ["kitchen"]);
    // The drag's own click doesn't open the panel.
    expect(screen.queryByText("Casting to 2 TVs")).not.toBeInTheDocument();
    vi.restoreAllMocks();
  });
});
