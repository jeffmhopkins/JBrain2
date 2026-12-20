import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { VideoRenderStatus, stillAt, timeLeft } from "./VideoRenderStatus";
import type { ToolActivity } from "./transcript";

const STRIP = [
  { t: 3, src: "data:image/jpeg;base64,AAA" },
  { t: 9, src: "data:image/jpeg;base64,BBB" },
  { t: 15, src: "data:image/jpeg;base64,CCC" },
];

function tool(progress?: ToolActivity["progress"]): ToolActivity {
  return { id: "v1", name: "make_video", args: {}, progress } as ToolActivity;
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("stillAt", () => {
  it("picks the last still the render has passed, else the first", () => {
    expect(stillAt(STRIP, 0)?.t).toBe(3);
    expect(stillAt(STRIP, 9)?.t).toBe(9);
    expect(stillAt(STRIP, 14.9)?.t).toBe(9);
    expect(stillAt(STRIP, 99)?.t).toBe(15);
    expect(stillAt([], 5)).toBeUndefined();
  });
});

describe("timeLeft", () => {
  it("waits for a rate, then projects the frames left", () => {
    expect(timeLeft(null, 10, 100, 0)).toBeNull();
    expect(timeLeft({ step: 0, at: 0 }, 10, 100, 1000)).toBeNull();
    expect(timeLeft({ step: 0, at: 0 }, 0, 100, 10_000)).toBeNull();
    expect(timeLeft({ step: 0, at: 0 }, 50, 100, 10_000)).toBe("~10s left");
    expect(timeLeft({ step: 0, at: 0 }, 10, 100, 10_000)).toBe("~2m left");
    expect(timeLeft({ step: 0, at: 0 }, 100, 100, 10_000)).toBeNull();
  });
});

describe("VideoRenderStatus", () => {
  it("starts as a pill with a sweeping bar before the first frame", () => {
    render(<VideoRenderStatus tool={tool({ step: 0, total: 0, label: "frames" })} />);
    expect(screen.getByText("Starting the render")).toBeInTheDocument();
    const bar = screen.getByRole("progressbar", { name: "Rendering the video" });
    expect(bar).toHaveClass("is-indeterminate");
    expect(bar).not.toHaveAttribute("aria-valuenow");
  });

  it("says where in the video the render is, with the reached still", () => {
    const { container } = render(
      <VideoRenderStatus
        tool={tool({ step: 300, total: 900, label: "frames", fps: 30, strip: STRIP })}
      />,
    );
    expect(screen.getByText("0:10 of 0:30")).toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "33");
    expect(container.querySelector(".fb-vrender-thumb img")).toHaveAttribute("src", STRIP[1]?.src);
  });

  it("falls back to a percentage without a frame rate", () => {
    render(<VideoRenderStatus tool={tool({ step: 25, total: 100, label: "frames" })} />);
    expect(screen.getByText("25%")).toBeInTheDocument();
  });

  it("opens into the monitor and its filmstrip, and closes again", () => {
    const { container } = render(
      <VideoRenderStatus
        tool={tool({ step: 300, total: 900, label: "frames", fps: 30, strip: STRIP })}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /Show the frames/ }));
    expect(screen.getByAltText("The video at 0:09")).toBeInTheDocument();
    expect(screen.getByText("0:10 / 0:30")).toBeInTheDocument();
    expect(screen.getByText("Frame 300 of 900 · 33%")).toBeInTheDocument();
    const cells = container.querySelectorAll(".fb-vrender-strip > span:not(.fb-vrender-head)");
    expect([...cells].map((c) => c.classList.contains("is-done"))).toEqual([true, true, false]);
    fireEvent.click(screen.getByRole("button", { name: "Hide the frames" }));
    expect(screen.getByRole("button", { name: /Show the frames/ })).toBeInTheDocument();
  });

  it("shows a bar in the monitor until the stills arrive", () => {
    render(<VideoRenderStatus tool={tool({ step: 10, total: 900, label: "frames", fps: 30 })} />);
    fireEvent.click(screen.getByRole("button", { name: /Show the frames/ }));
    expect(screen.getByText("Pictures of the video are on their way")).toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toBeInTheDocument();
  });

  it("says it is finishing once every frame is made", () => {
    render(
      <VideoRenderStatus
        tool={tool({ step: 900, total: 900, label: "frames", fps: 30, strip: STRIP })}
      />,
    );
    expect(screen.getByText("Finishing the video")).toBeInTheDocument();
  });

  it("shows a time left once the render has a rate", () => {
    vi.useFakeTimers();
    const { rerender } = render(
      <VideoRenderStatus tool={tool({ step: 100, total: 900, label: "frames", fps: 30 })} />,
    );
    act(() => {
      vi.advanceTimersByTime(10_000);
    });
    rerender(
      <VideoRenderStatus tool={tool({ step: 500, total: 900, label: "frames", fps: 30 })} />,
    );
    act(() => {
      vi.advanceTimersByTime(1000);
    });
    expect(screen.getByText(/~\d+s left/)).toBeInTheDocument();
  });
});
