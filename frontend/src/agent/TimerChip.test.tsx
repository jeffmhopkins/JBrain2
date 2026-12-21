import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TimerChip, timerLabel } from "./TimerChip";

const NOW = Date.parse("2026-12-20T17:04:00Z");

afterEach(() => vi.useRealTimers());

describe("timerLabel", () => {
  it("names how many and when the next goes off", () => {
    expect(timerLabel(new Date(NOW + 56 * 60_000).toISOString(), 5, NOW)).toBe(
      "5 timers, next in 56 min",
    );
    expect(timerLabel(new Date(NOW - 1000).toISOString(), 1, NOW)).toBe("1 timer, going off now");
  });
});

describe("TimerChip", () => {
  it("leaves the count off for a single timer and ticks by the second near the end", () => {
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
    render(<TimerChip at={new Date(NOW + 90_000).toISOString()} count={1} />);
    const chip = screen.getByRole("img");
    expect(chip.textContent).toBe("1:30");
    act(() => {
      vi.advanceTimersByTime(1000);
    });
    expect(chip.textContent).toBe("1:29");
  });
});

describe("TimerChip ticking", () => {
  it("moves from minutes to a per-second count across the ten-minute mark", () => {
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
    render(<TimerChip at={new Date(NOW + 10 * 60_000 + 5_000).toISOString()} count={1} />);
    const chip = screen.getByRole("img");
    expect(chip.textContent).toBe("10 min");
    act(() => {
      vi.advanceTimersByTime(15_000);
    });
    expect(chip.textContent).toBe("9:50");
    act(() => {
      vi.advanceTimersByTime(1000);
    });
    expect(chip.textContent).toBe("9:49");
  });

  it("stops ticking once due", () => {
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
    render(<TimerChip at={new Date(NOW - 1000).toISOString()} count={2} />);
    expect(screen.getByRole("img").textContent).toBe("now·2");
    expect(vi.getTimerCount()).toBe(0);
  });
});
