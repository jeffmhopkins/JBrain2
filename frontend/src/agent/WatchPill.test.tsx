import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { WatchPillChip, pillLabel } from "./WatchPill";
import type { WatchPill } from "./types";

function pill(over: Partial<WatchPill> = {}): WatchPill {
  const now = Date.now();
  return {
    count: 1,
    state: "watching",
    started_at: new Date(now - 45 * 60_000).toISOString(),
    expires_at: new Date(now + 75 * 60_000 + 30_000).toISOString(),
    ...over,
  };
}

describe("the chats list's watch pill", () => {
  it("shows a ring and the time left while it runs", () => {
    render(<WatchPillChip pill={pill()} />);
    const chip = screen.getByRole("img", { name: /^A watch running, 1:16 left$/ });
    expect(chip.className).toContain("watch-pill ok");
    expect(chip.querySelector(".wf-arc")).not.toBeNull();
    expect(chip.textContent).toContain("1:16");
  });

  it("says pushed, failing or paused in its colour, and counts several", () => {
    const { rerender } = render(<WatchPillChip pill={pill({ state: "pushed" })} />);
    expect(screen.getByRole("img").className).toContain("amb");
    expect(screen.getByText("pushed")).toBeTruthy();
    rerender(<WatchPillChip pill={pill({ state: "failing", count: 2 })} />);
    expect(screen.getByRole("img").className).toContain("bad");
    expect(screen.getByText("·2")).toBeTruthy();
    expect(screen.getByRole("img").querySelector(".wf-glyph")?.textContent).toBe("!");
    rerender(<WatchPillChip pill={pill({ state: "paused" })} />);
    expect(screen.getByRole("img").className).toContain("grey");
    expect(pillLabel(pill({ state: "paused", count: 2 }), Date.now())).toBe("2 watches: paused");
  });
});
