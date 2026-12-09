import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { Sheet } from "../components/Sheet";
import { RulesInfo } from "./RulesInfo";

describe("RulesInfo", () => {
  it("opens the rule's box on a tap and closes it from its ✕", () => {
    render(<RulesInfo topic="stress" />);
    const btn = screen.getByRole("button", { name: "About stress" });
    expect(btn).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(btn);
    expect(btn).toHaveAttribute("aria-expanded", "true");
    const box = screen.getByRole("dialog", { name: "Stress" });
    expect(box).toHaveTextContent("When it hits 9 your character breaks");
    fireEvent.click(screen.getAllByRole("button", { name: "Close" })[1] as HTMLElement);
    expect(screen.queryByRole("dialog", { name: "Stress" })).toBeNull();
  });

  it("puts the lead first and shows the rule's glossary", () => {
    render(<RulesInfo topic="roll" label="this roll" lead="You rolled 3 dice." />);
    fireEvent.click(screen.getByRole("button", { name: "About this roll" }));
    const box = screen.getByRole("dialog", { name: "How a roll works" });
    expect(box.querySelector(".rpg-info-lead")).toHaveTextContent("You rolled 3 dice.");
    expect(box).toHaveTextContent("Highest is 4 or 5");
  });

  it("closes on a tap outside without pressing the row it sits in", () => {
    const row = vi.fn();
    render(
      // biome-ignore lint/a11y/useKeyWithClickEvents: a test row
      <div onClick={row}>
        <RulesInfo topic="harm" />
      </div>,
    );
    fireEvent.click(screen.getByRole("button", { name: "About harm" }));
    fireEvent.click(screen.getAllByRole("button", { name: "Close" })[0] as HTMLElement);
    expect(screen.queryByRole("dialog", { name: "Harm" })).toBeNull();
    expect(row).not.toHaveBeenCalled();
  });

  it("inside a sheet, Escape closes the box and leaves the sheet up", () => {
    const closeSheet = vi.fn();
    render(
      <Sheet title="Downtime for Rook" onClose={closeSheet}>
        <RulesInfo topic="downtime" />
      </Sheet>,
    );
    fireEvent.click(screen.getByRole("button", { name: "About downtime" }));
    expect(document.querySelector(".rpg-info-pop")).not.toBeNull();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(document.querySelector(".rpg-info-pop")).toBeNull();
    expect(closeSheet).not.toHaveBeenCalled();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(closeSheet).toHaveBeenCalledTimes(1);
  });
});
