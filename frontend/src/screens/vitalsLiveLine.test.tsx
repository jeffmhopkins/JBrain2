import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { LiveLine, addedSince } from "./vitalsCalls";

describe("what a running call is writing", () => {
  it("finds the new writing past the old line's end, wherever the window slid to", () => {
    const old = "the torchlight gutters as the water rises";
    expect(addedSince(old, `${old} past your knees`)).toBe(" past your knees".length);
    // The server keeps only the newest stretch, so the start has scrolled off.
    expect(addedSince(old, "gutters as the water rises past your knees")).toBe(16);
    expect(addedSince(old, old)).toBe(0);
    expect(addedSince("", "hello")).toBe(5);
    expect(addedSince(old, "nothing in common here at all")).toBe(29);
  });

  // The fade itself (and how a read's words ripple across the wait) is streamFade.test.tsx's.
  it("shows each read whole as it arrives, nothing held back", () => {
    const { rerender } = render(<LiveLine text="Let me look" />);
    expect(screen.getByText("Let me look")).toBeInTheDocument();
    rerender(<LiveLine text="Let me look at the logs" />);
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
