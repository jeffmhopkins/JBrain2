import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { Sheet } from "./Sheet";

// Swipe-to-dismiss must engage ONLY from the top grab area (handle + title), never from the
// scrollable body — otherwise scrolling down through long content (a plan's step reports) past
// the threshold dismisses the sheet mid-read.
describe("Sheet swipe-to-dismiss", () => {
  function swipeDown(el: Element): void {
    fireEvent.touchStart(el, { touches: [{ clientY: 100 }] });
    fireEvent.touchMove(el, { touches: [{ clientY: 300 }] }); // 200px > SWIPE_DOWN_PX (96)
  }

  it("does NOT dismiss on a swipe that starts in the body", () => {
    const onClose = vi.fn();
    render(
      <Sheet title="Plan" onClose={onClose}>
        <div data-testid="body">a long report the owner scrolls through</div>
      </Sheet>,
    );
    swipeDown(screen.getByTestId("body"));
    expect(onClose).not.toHaveBeenCalled();
  });

  it("dismisses on a swipe that starts on the grab handle", () => {
    const onClose = vi.fn();
    render(
      <Sheet title="Plan" onClose={onClose}>
        <div>body</div>
      </Sheet>,
    );
    swipeDown(screen.getByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalled();
  });

  it("dismisses on a swipe that starts on the title", () => {
    const onClose = vi.fn();
    render(
      <Sheet title="Plan" onClose={onClose}>
        <div>body</div>
      </Sheet>,
    );
    swipeDown(screen.getByRole("heading", { name: "Plan" }));
    expect(onClose).toHaveBeenCalled();
  });
});

// Focusing the panel is an ON-OPEN behavior. It used to sit in an effect keyed on
// `onClose`, and every caller passes an inline arrow — a new identity on each render —
// so it re-ran on every repaint and pulled focus back out of whatever the owner was
// typing into. On a screen that repaints on a timer (the tuner repaints every second
// off the radio poll) that dismissed the phone's keypad about a second after it
// opened, which reads exactly like the field closing by itself.
describe("Sheet focus", () => {
  it("does not steal focus back on a re-render with a new onClose", () => {
    const { rerender } = render(
      <Sheet title="Tuned station" onClose={() => {}}>
        <input aria-label="Frequency in MHz" />
      </Sheet>,
    );
    const field = screen.getByRole("textbox", { name: "Frequency in MHz" });
    field.focus();
    expect(document.activeElement).toBe(field);

    // Exactly what a parent screen does once a second: same tree, fresh closure.
    rerender(
      <Sheet title="Tuned station" onClose={() => {}}>
        <input aria-label="Frequency in MHz" />
      </Sheet>,
    );

    expect(document.activeElement).toBe(field);
  });
});

describe("Sheet stacked on another", () => {
  it("closes only the top sheet on Escape and keeps the page locked until both close", () => {
    const outer = vi.fn();
    const inner = vi.fn();
    const { rerender, unmount } = render(
      <Sheet title="Voices" onClose={outer}>
        <p>only</p>
      </Sheet>,
    );
    // Add a voice opens from a button inside Voices, after it.
    rerender(
      <Sheet title="Voices" onClose={outer}>
        <Sheet title="Add a voice" onClose={inner}>
          <p>inside</p>
        </Sheet>
      </Sheet>,
    );
    expect(document.body.style.overflow).toBe("hidden");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(inner).toHaveBeenCalledTimes(1);
    expect(outer).not.toHaveBeenCalled();
    rerender(
      <Sheet title="Voices" onClose={outer}>
        <p>again</p>
      </Sheet>,
    );
    expect(document.body.style.overflow).toBe("hidden");
    fireEvent.keyDown(window, { key: "Escape" });
    expect(outer).toHaveBeenCalledTimes(1);
    unmount();
    expect(document.body.style.overflow).toBe("");
  });

  it("swipes away only the sheet the swipe started on", () => {
    const outer = vi.fn();
    const inner = vi.fn();
    const { rerender } = render(
      <Sheet title="Voices" onClose={outer}>
        <p>only</p>
      </Sheet>,
    );
    rerender(
      <Sheet title="Voices" onClose={outer}>
        <Sheet title="Add a voice" onClose={inner}>
          <p>inside</p>
        </Sheet>
      </Sheet>,
    );
    const title = screen.getByText("Add a voice", { selector: ".sheet-title" });
    fireEvent.touchStart(title, { touches: [{ clientY: 100 }] });
    fireEvent.touchMove(title, { touches: [{ clientY: 300 }] });
    expect(inner).toHaveBeenCalledTimes(1);
    expect(outer).not.toHaveBeenCalled();
  });

  it("unlocks the page when both close at once", () => {
    const { unmount } = render(
      <Sheet title="Voices" onClose={() => {}}>
        <Sheet title="Add a voice" onClose={() => {}}>
          <p>inside</p>
        </Sheet>
      </Sheet>,
    );
    unmount();
    expect(document.body.style.overflow).toBe("");
  });
});
