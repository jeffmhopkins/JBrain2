import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LiveLine, addedSince } from "./vitalsCalls";

describe("what a running call is writing", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("finds the new writing past the old line's end, wherever the window slid to", () => {
    const old = "the torchlight gutters as the water rises";
    expect(addedSince(old, `${old} past your knees`)).toBe(" past your knees".length);
    // The server keeps only the newest stretch, so the start has scrolled off.
    expect(addedSince(old, "gutters as the water rises past your knees")).toBe(16);
    expect(addedSince(old, old)).toBe(0);
    expect(addedSince("", "hello")).toBe(5);
    expect(addedSince(old, "nothing in common here at all")).toBe(29);
  });

  it("mounts whole, then types out what arrives between reads", () => {
    vi.useFakeTimers();
    const { rerender } = render(<LiveLine text="Let me look" />);
    expect(screen.getByText("Let me look")).toBeInTheDocument();

    rerender(<LiveLine text="Let me look at the logs" />);
    expect(screen.queryByText("Let me look at the logs")).not.toBeInTheDocument();
    act(() => {
      vi.advanceTimersByTime(2000);
    });
    expect(screen.getByText("Let me look at the logs")).toBeInTheDocument();
  });

  it("keeps typing what is left when more arrives mid-line", () => {
    vi.useFakeTimers();
    const { rerender } = render(<LiveLine text="Let me look" />);
    rerender(<LiveLine text="Let me look at the gateway" />);
    act(() => {
      vi.advanceTimersByTime(200);
    });
    rerender(<LiveLine text="Let me look at the gateway logs now" />);
    // Not the whole line at once: the earlier stretch is still being typed.
    expect(screen.queryByText("Let me look at the gateway logs now")).not.toBeInTheDocument();
    act(() => {
      vi.advanceTimersByTime(4000);
    });
    expect(screen.getByText("Let me look at the gateway logs now")).toBeInTheDocument();
  });

  it("shows new writing at once when motion is reduced", () => {
    vi.stubGlobal("matchMedia", () => ({ matches: true }));
    const { rerender } = render(<LiveLine text="Let me look" />);
    rerender(<LiveLine text="Let me look at the logs" />);
    expect(screen.getByText("Let me look at the logs")).toBeInTheDocument();
  });
});
