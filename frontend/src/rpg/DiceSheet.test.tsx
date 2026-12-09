import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { RpgPickResult, RpgRollEntry } from "../api/client";
import { DiceSheet } from "./DiceSheet";
import { LAST_REVEAL_MS, REVEAL_MS } from "./dice";

const ROLL: RpgRollEntry = {
  t: "roll",
  seat: "s1",
  roll: "action",
  dice: [3, 5],
  kept: 5,
  outcome: "partial",
  picked_by: "owner",
  at: "",
};

function sheet(over: { sides?: number; picks?: number; picked?: number } = {}) {
  const props = {
    title: "Roll for Rook · Fly",
    note: "2d6, keep the highest",
    sides: 6,
    picks: 2,
    picked: 0,
    ...over,
    onPick: vi.fn<(s: number) => Promise<RpgPickResult>>(),
    onDone: vi.fn(),
    onClose: vi.fn(),
  };
  const { unmount } = render(<DiceSheet {...props} />);
  return { ...props, unmount };
}

async function tap(label: string) {
  await act(async () => {
    fireEvent.click(screen.getByLabelText(label));
  });
}

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe("DiceSheet", () => {
  it("hides every face until a section is tapped", () => {
    sheet();
    expect(screen.getAllByText("?").length).toBeGreaterThanOrEqual(6);
    expect(screen.getByText("Die 1 of 2: tap any section.")).toBeTruthy();
    expect(screen.queryByLabelText(/^Face/)).toBeNull();
  });

  it("reveals the whole die with the pick highlighted, then moves to the next", async () => {
    const p = sheet();
    p.onPick.mockResolvedValueOnce({ face: 3, faces: [4, 3, 6, 1, 2, 5], done: false });
    await tap("Section 2");
    expect(p.onPick).toHaveBeenCalledWith(1);
    expect(screen.getByText("You picked")).toBeTruthy();
    for (const f of [1, 2, 3, 4, 5, 6]) expect(screen.getByLabelText(`Face ${f}`)).toBeTruthy();
    expect(screen.getByLabelText("Face 3").getAttribute("class")).toBe("mine");
    expect(screen.getByLabelText("Face 4").getAttribute("class")).toBe("shown");
    // A tap during the reveal does nothing.
    await tap("Face 4");
    expect(p.onPick).toHaveBeenCalledTimes(1);
    await act(async () => {
      vi.advanceTimersByTime(REVEAL_MS);
    });
    expect(screen.getByText("Die 2 of 2: tap any section.")).toBeTruthy();
  });

  it("shows the outcome on the last die, then closes into the game by itself", async () => {
    const p = sheet({ picks: 1 });
    p.onPick.mockResolvedValueOnce({ face: 5, faces: [5, 1, 2, 3, 4, 6], done: true, roll: ROLL });
    await tap("Section 1");
    const outcome = screen.getByText("Success, with a cost");
    expect(outcome.className).toContain("rpg-warn");
    expect(screen.getByLabelText("Face 5").getAttribute("class")).toBe("mine");
    await act(async () => {
      vi.advanceTimersByTime(LAST_REVEAL_MS - 1);
    });
    expect(p.onDone).not.toHaveBeenCalled();
    await act(async () => {
      vi.advanceTimersByTime(1);
    });
    expect(p.onDone).toHaveBeenCalledWith(ROLL);
  });

  it("reports the total when the last pick carries no roll", async () => {
    const p = sheet({ picks: 1 });
    p.onPick.mockResolvedValueOnce({ face: 4, faces: [4, 1, 2, 3, 5, 6], done: true });
    await tap("Section 1");
    expect(screen.getByText("You rolled 4")).toBeTruthy();
  });

  it("keeps the board up and says why when a pick fails", async () => {
    const p = sheet();
    p.onPick.mockRejectedValueOnce(new Error("That decision has passed."));
    await tap("Section 1");
    expect(screen.getByText("That decision has passed.")).toBeTruthy();
    expect(screen.getByText("Die 1 of 2: tap any section.")).toBeTruthy();
  });

  it("resumes on the right die after a reload", () => {
    sheet({ picks: 3, picked: 2 });
    expect(screen.getByText("Die 3 of 3: tap any section.")).toBeTruthy();
    expect(screen.getAllByText("✓")).toHaveLength(2);
  });

  it("draws a d20 as a checkerboard of squares", async () => {
    const p = sheet({ sides: 20, picks: 1 });
    expect(screen.getByText("Your die: tap any square.")).toBeTruthy();
    expect(screen.getAllByLabelText(/^Square/)).toHaveLength(20);
    const faces = Array.from({ length: 20 }, (_, i) => 20 - i);
    p.onPick.mockResolvedValueOnce({ face: 19, faces, done: true });
    await tap("Square 2");
    expect(screen.getByLabelText("Face 19").className).toContain("mine");
    expect(screen.getByLabelText("Face 20").className).toContain("shown");
  });

  it("picks a d100 as tens then ones", async () => {
    const p = sheet({ sides: 100, picks: 2 });
    expect(screen.getByText("Pick the tens: tap any section.")).toBeTruthy();
    p.onPick.mockResolvedValueOnce({
      face: 0,
      faces: [0, 10, 20, 30, 40, 50, 60, 70, 80, 90],
      done: false,
    });
    await tap("Section 1");
    expect(screen.getAllByText("00").length).toBeGreaterThan(0);
    await act(async () => {
      vi.advanceTimersByTime(REVEAL_MS);
    });
    expect(screen.getByText("Pick the ones: tap any section.")).toBeTruthy();
  });

  it("picks by keyboard too", async () => {
    const p = sheet({ picks: 1 });
    p.onPick.mockResolvedValueOnce({ face: 2, faces: [2, 1, 3, 4, 5, 6], done: true, roll: ROLL });
    await act(async () => {
      fireEvent.keyDown(screen.getByLabelText("Section 1"), { key: "Enter" });
    });
    expect(p.onPick).toHaveBeenCalledWith(0);
  });

  it("sends one pick for a double tap", async () => {
    const p = sheet();
    p.onPick.mockResolvedValue({ face: 3, faces: [4, 3, 6, 1, 2, 5], done: false });
    await act(async () => {
      fireEvent.click(screen.getByLabelText("Section 1"));
      fireEvent.click(screen.getByLabelText("Section 2"));
    });
    expect(p.onPick).toHaveBeenCalledTimes(1);
  });

  it("does nothing more once swiped away with a pick in flight", async () => {
    let answer: (r: RpgPickResult) => void = () => {};
    const p = sheet({ picks: 1 });
    p.onPick.mockReturnValueOnce(
      new Promise((resolve) => {
        answer = resolve;
      }),
    );
    await act(async () => {
      fireEvent.click(screen.getByLabelText("Section 1"));
    });
    p.unmount();
    await act(async () => {
      answer({ face: 5, faces: [5, 1, 2, 3, 4, 6], done: true, roll: ROLL });
    });
    await act(async () => {
      vi.advanceTimersByTime(LAST_REVEAL_MS * 2);
    });
    expect(p.onDone).not.toHaveBeenCalled();
  });
});

describe("many dice", () => {
  it("groups twelve dice as six pairs, so a phone wraps them instead of scrolling", () => {
    sheet({ picks: 12 });
    const pairs = document.querySelectorAll(".rpg-slot-pair");
    expect(pairs).toHaveLength(6);
    for (const pair of pairs) expect(pair.querySelectorAll(".rpg-slot")).toHaveLength(2);
  });

  it("keeps two dice ungrouped", () => {
    sheet();
    expect(document.querySelectorAll(".rpg-slot-pair")).toHaveLength(0);
    expect(document.querySelectorAll(".rpg-slot")).toHaveLength(2);
  });
});
