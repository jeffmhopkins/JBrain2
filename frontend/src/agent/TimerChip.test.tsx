import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TimerChip, soonestTimed, timerLabel } from "./TimerChip";
import type { AgentSession } from "./types";

const NOW = Date.parse("2026-12-20T17:04:00Z");

function chat(id: string, over: Partial<AgentSession> = {}): AgentSession {
  return {
    id,
    title: id,
    status: "active",
    agent: "jerv",
    domain_scopes: [],
    subject_ids: [],
    created_at: "2026-12-20T00:00:00Z",
    last_active_at: "2026-12-20T00:00:00Z",
    ...over,
  };
}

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

describe("soonestTimed", () => {
  it("picks the other chat whose timer fires first", () => {
    const soon = new Date(NOW + 60_000).toISOString();
    const later = new Date(NOW + 3_600_000).toISOString();
    const chats = [
      chat("open", { reminder_count: 1, next_reminder_at: soon }),
      chat("later", { reminder_count: 2, next_reminder_at: later }),
      chat("quiet"),
      chat("next", { reminder_count: 1, next_reminder_at: new Date(NOW + 120_000).toISOString() }),
    ];
    expect(soonestTimed(chats, "open")?.id).toBe("next");
    expect(soonestTimed(chats.slice(0, 1), "open")).toBeNull();
    expect(soonestTimed([chat("quiet")], null)).toBeNull();
  });
});
