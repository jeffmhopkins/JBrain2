import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { JobPitch } from "./CampaignView";
import { MOVE_MODES } from "./RpgComposer";

// jsdom lays nothing out, so a paragraph's overflow is set by hand.
function overflow(by: number) {
  vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockReturnValue(60 + by);
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(60);
}

afterEach(() => vi.restoreAllMocks());

describe("JobPitch", () => {
  it("shows a pitch that fits whole, with no fold", () => {
    overflow(0);
    const { container } = render(<JobPitch text="A quiet run to the next port." title="Run" />);
    expect(screen.getByText("A quiet run to the next port.")).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
    expect(container.querySelectorAll("p")).toHaveLength(1);
  });

  it("folds a pitch whose first paragraph overflows and opens it on a tap", () => {
    overflow(20);
    const { container } = render(<JobPitch text="The mine waits for a ship." title="Mine" />);
    const more = screen.getByRole("button", { name: "Read more: Mine" });
    expect(more).toHaveAttribute("aria-expanded", "false");
    expect(container.firstElementChild).toHaveClass("folded");
    fireEvent.click(more);
    expect(screen.getByRole("button", { name: "Show less: Mine" })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    expect(container.firstElementChild).not.toHaveClass("folded");
  });

  it("folds a second paragraph away even when the first fits", () => {
    overflow(0);
    const { container } = render(<JobPitch text={"Short.\n\nThe hook."} title="Two" />);
    expect(container.querySelectorAll("p")).toHaveLength(2);
    expect(container.firstElementChild).toHaveClass("folded");
    expect(screen.getByRole("button", { name: "Read more: Two" })).toBeInTheDocument();
  });
});

describe("the play composer", () => {
  it("is Turn, Table and Ask, each with its icon, colour and what sending does", () => {
    expect(MOVE_MODES.map((m) => [m.id, m.tone, Boolean(m.icon)])).toEqual([
      ["turn", "steel", true],
      ["table", "amber", true],
      ["ask", "violet", true],
    ]);
    expect(MOVE_MODES.find((m) => m.id === "turn")?.hint).toBe("Ends your turn");
    expect(MOVE_MODES.find((m) => m.id === "table")?.hint).toContain("your turn stays open");
  });
});
