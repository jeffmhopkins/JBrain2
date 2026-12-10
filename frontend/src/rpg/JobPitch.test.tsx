import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { JobPitch, PITCH_FOLD } from "./CampaignView";

describe("JobPitch", () => {
  it("shows a short pitch whole, with no fold", () => {
    const { container } = render(<JobPitch text="A quiet run to the next port." />);
    expect(screen.getByText("A quiet run to the next port.")).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
    expect(container.firstElementChild).not.toHaveClass("folded");
  });

  it("folds a long pitch and opens it on a tap", () => {
    const long = `${"The mine waits for a ship. ".repeat(12)}\n\nA second part.`;
    expect(long.length).toBeGreaterThan(PITCH_FOLD);
    const { container } = render(<JobPitch text={long} />);
    expect(container.querySelectorAll("p")).toHaveLength(2);
    const more = screen.getByRole("button", { name: "Read more" });
    expect(more).toHaveAttribute("aria-expanded", "false");
    expect(container.firstElementChild).toHaveClass("folded");
    fireEvent.click(more);
    expect(screen.getByRole("button", { name: "Show less" })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    expect(container.firstElementChild).not.toHaveClass("folded");
  });
});
