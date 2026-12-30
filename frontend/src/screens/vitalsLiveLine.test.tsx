import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { LiveLine } from "./vitalsCalls";

describe("what a running call is writing", () => {
  // The fade itself is streamFade.test.tsx's.
  it("shows each slice whole as it arrives, nothing held back", () => {
    const { rerender } = render(<LiveLine text="Let me look" />);
    expect(screen.getByText("Let me look")).toBeInTheDocument();
    rerender(<LiveLine text="Let me look at the logs" written={23} />);
    expect(screen.getByText("Let me look at the logs")).toBeInTheDocument();
  });

  it("keeps a reply's paragraph breaks in the four-line view and flattens them on the list", () => {
    const text = "First line.\n\n\nSecond   line.";
    render(<LiveLine text={text} />);
    expect(screen.getByText("First line. Second line.")).toBeInTheDocument();
    const { container } = render(<LiveLine text={text} lines={4} />);
    expect(container.querySelector(".vc-live-lines")?.textContent).toBe(
      "First line.\n\nSecond line.",
    );
  });
});
