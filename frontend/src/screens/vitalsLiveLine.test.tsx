import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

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

  describe("the one-line view's glide", () => {
    afterEach(() => vi.restoreAllMocks());

    it("slides a read's new words in from the right edge at a steady pace", () => {
      const animate = vi.fn(() => ({ cancel: vi.fn() }) as unknown as Animation);
      Object.defineProperty(HTMLElement.prototype, "animate", {
        value: animate,
        configurable: true,
      });
      // Each character measures 6 px wide.
      Object.defineProperty(Range.prototype, "getBoundingClientRect", {
        value(this: Range) {
          return { width: (this.endOffset - this.startOffset) * 6 } as DOMRect;
        },
        configurable: true,
      });
      const { rerender } = render(<LiveLine text="Let me look" />);
      expect(animate).not.toHaveBeenCalled();
      rerender(<LiveLine text="Let me look at it" />);
      expect(animate).toHaveBeenCalledTimes(1);
      const [frames, timing] = animate.mock.calls[0] as unknown as [
        Keyframe[],
        KeyframeAnimationOptions,
      ];
      expect(frames[0]?.transform).toMatch(/^translateX\(/);
      expect(frames[1]?.transform).toBe("translateX(0)");
      expect(timing).toMatchObject({ duration: 2000, easing: "linear" });
      // jsdom has neither: take the stand-ins away again.
      Reflect.deleteProperty(HTMLElement.prototype, "animate");
      Reflect.deleteProperty(Range.prototype, "getBoundingClientRect");
    });
  });
});
