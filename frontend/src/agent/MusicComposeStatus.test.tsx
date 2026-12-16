import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { MusicComposeStatus, composeProgress } from "./MusicComposeStatus";
import type { ToolActivity } from "./transcript";

function tool(over: Partial<ToolActivity> = {}): ToolActivity {
  return {
    id: "m1",
    name: "generate_music",
    args: { prompt: "ambient, starport", seconds: 90, bpm: 84, title: "Dock Lights" },
    ...over,
  } as ToolActivity;
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("composeProgress", () => {
  it("sweeps before a step, fills with the steps, then creeps without reaching full", () => {
    expect(composeProgress(0, 0, 0)).toBeNull();
    expect(composeProgress(0, 8, 0)).toBe(0);
    const mid = composeProgress(4, 8, 0) ?? 0;
    const last = composeProgress(8, 8, 0) ?? 0;
    const later = composeProgress(8, 8, 10_000) ?? 0;
    expect(mid).toBeGreaterThan(0);
    expect(last).toBeGreaterThan(mid);
    expect(later).toBeGreaterThan(last);
    expect(composeProgress(8, 8, 3_600_000)).toBeLessThan(100);
  });
});

describe("MusicComposeStatus", () => {
  it("shows the track and an indeterminate bar before the first step", () => {
    render(<MusicComposeStatus tool={tool()} />);
    expect(screen.getByText("Dock Lights")).toBeInTheDocument();
    expect(screen.getByText("Getting ready to compose")).toBeInTheDocument();
    expect(screen.getByText("84 BPM")).toBeInTheDocument();
    expect(screen.getByText("1:30")).toBeInTheDocument();
    const bar = screen.getByRole("progressbar", { name: "Composing" });
    expect(bar).toHaveClass("is-indeterminate");
    expect(bar).not.toHaveAttribute("aria-valuenow");
  });

  it("counts the sampler's steps, then finishes", () => {
    const { rerender } = render(
      <MusicComposeStatus tool={tool({ progress: { step: 3, total: 8, label: "x" } })} />,
    );
    expect(screen.getByText("Composing · step 3 of 8")).toBeInTheDocument();
    const bar = screen.getByRole("progressbar", { name: "Composing" });
    expect(bar).not.toHaveClass("is-indeterminate");
    expect(bar).toHaveAttribute("aria-valuenow", "32");
    rerender(<MusicComposeStatus tool={tool({ progress: { step: 8, total: 8, label: "x" } })} />);
    expect(screen.getByText("Finishing the track")).toBeInTheDocument();
  });

  it("ticks an elapsed clock while it runs", () => {
    vi.useFakeTimers();
    render(<MusicComposeStatus tool={tool()} />);
    expect(screen.getByText("0:00")).toBeInTheDocument();
    act(() => {
      vi.advanceTimersByTime(65_000);
    });
    expect(screen.getByText("1:05")).toBeInTheDocument();
  });

  it("stops the render on the box", () => {
    const interrupt = vi.spyOn(api, "interruptImageRender").mockResolvedValue();
    render(<MusicComposeStatus tool={tool()} />);
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(interrupt).toHaveBeenCalledOnce();
    expect(screen.getByText("Stopping…")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
  });

  it("shows a loop cut from a chat track as its own phase, with no Stop", () => {
    render(
      <MusicComposeStatus
        tool={tool({ name: "make_loop", args: { source_music_id: "t1", bars: 16 } })}
      />,
    );
    expect(screen.getByText("Seamless loop")).toBeInTheDocument();
    expect(screen.getByText("Cutting a seamless loop")).toBeInTheDocument();
    expect(screen.getByText("16 bars")).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "Cutting the loop" })).toHaveClass(
      "is-indeterminate",
    );
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
  });

  it("moves a prompted loop from composing to the cut when the backend says so", () => {
    const args = { prompt: "chiptune", bars: "32" };
    const { rerender } = render(
      <MusicComposeStatus
        tool={tool({ name: "make_loop", args, progress: { step: 2, total: 8, label: "x" } })}
      />,
    );
    expect(screen.getByText("Composing · step 2 of 8")).toBeInTheDocument();
    expect(screen.getByText("32 bars")).toBeInTheDocument();
    rerender(
      <MusicComposeStatus
        tool={tool({
          name: "make_loop",
          args,
          progress: { step: 0, total: 0, label: "Cutting a seamless loop" },
        })}
      />,
    );
    expect(screen.getByText("Cutting a seamless loop")).toBeInTheDocument();
  });

  it("shows a sung track's lyric check as its own phase once the track is composed", () => {
    render(
      <MusicComposeStatus
        tool={tool({ progress: { step: 0, total: 0, label: "Checking the lyrics" } })}
      />,
    );
    expect(screen.getByText("Checking the lyrics")).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "Checking the lyrics" })).toBeInTheDocument();
  });
});
