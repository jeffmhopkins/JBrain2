import { render, screen } from "@testing-library/react";
import { useRef } from "react";
import { describe, expect, it, vi } from "vitest";
import { useGrowBox } from "./growBox";

function Box({ text }: { text: string }) {
  const ref = useRef<HTMLTextAreaElement>(null);
  useGrowBox(ref, text);
  return <textarea ref={ref} value={text} readOnly />;
}

/** jsdom lays nothing out, so the box's width and the height its words need are given. */
function size(width: number, height: number) {
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(width);
  vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockReturnValue(height);
}

const resized = () => {
  const { instances } = globalThis.ResizeObserver as unknown as {
    instances: { trigger(): void }[];
  };
  instances[instances.length - 1]?.trigger();
};

describe("useGrowBox", () => {
  it("fits its words, and again when they change", () => {
    size(300, 75);
    const { rerender } = render(<Box text="one" />);
    expect(screen.getByRole("textbox")).toHaveStyle({ height: "75px" });
    size(300, 100);
    rerender(<Box text="one two" />);
    expect(screen.getByRole("textbox")).toHaveStyle({ height: "100px" });
  });

  it("fits again once a page that started with no width gets one", () => {
    size(0, 457);
    render(<Box text="" />);
    size(300, 75);
    resized();
    expect(screen.getByRole("textbox")).toHaveStyle({ height: "75px" });
  });

  it("leaves a change of height alone", () => {
    size(300, 75);
    render(<Box text="" />);
    size(300, 90);
    resized();
    expect(screen.getByRole("textbox")).toHaveStyle({ height: "75px" });
  });
});
