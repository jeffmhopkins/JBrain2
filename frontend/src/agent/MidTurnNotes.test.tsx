import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { MidTurnNotes, READ_FADE_MS, READ_LINE_MS } from "./MidTurnNotes";

describe("MidTurnNotes", () => {
  it("shows a waiting message dashed with a clock, and a read one with when jerv read it", () => {
    vi.useFakeTimers({ now: new Date(2026, 11, 21, 14, 41, 5) });
    onTestFinished(() => {
      vi.useRealTimers();
    });
    const { container } = render(
      <MidTurnNotes
        notes={[
          {
            id: "a",
            text: "skip Estero",
            sentAt: 0,
            readAt: new Date(2026, 11, 21, 14, 41).getTime(),
          },
          { id: "b", text: "and pets", sentAt: 0 },
        ]}
      />,
    );
    const [read, waiting] = Array.from(container.querySelectorAll(".bubble.me.midturn"));
    expect(read).not.toHaveClass("waiting");
    expect(read).toHaveTextContent(/skip Estero.*Read by jerv · 2:41/);
    expect(waiting).toHaveClass("waiting");
    expect(screen.getByText("Sent · jerv reads it after this step")).toBeInTheDocument();
  });
});

describe("a mid-turn correction", () => {
  it("draws the corrected message as a hook, not the words the model reads", () => {
    const onJump = vi.fn();
    const { container } = render(
      <MidTurnNotes
        notes={[
          {
            id: "a",
            text: "(Correcting my earlier message: “She be the widget for this”)\nShow me the widget for this",
            sentAt: 0,
          },
        ]}
        targets={{ a: [3] }}
        onJump={onJump}
      />,
    );
    const bubble = container.querySelector(".bubble.me.midturn");
    expect(bubble).not.toHaveTextContent("Correcting my earlier message");
    expect(bubble).toHaveTextContent(/Show me the widget for this/);
    expect(bubble).toHaveTextContent("Sent · jerv reads it after this step");
    const hook = screen.getByRole("button", { name: /She be the widget for this/ });
    expect(hook).toHaveClass("msgref", "fix");
    fireEvent.click(hook);
    expect(onJump).toHaveBeenCalledWith(3);
  });

  it("shows the hook unlinked when the corrected message is not in this chat", () => {
    const { container } = render(
      <MidTurnNotes
        notes={[{ id: "a", text: "(Correcting my earlier message: “x”)\ny", sentAt: 0 }]}
      />,
    );
    expect(container.querySelector(".msgref.gone.fix")).toHaveTextContent("x");
  });
});

describe("the read line", () => {
  afterEach(() => vi.useRealTimers());

  it("shows for 15 seconds after jerv read it, fades, then leaves the bubble", () => {
    vi.useFakeTimers();
    const readAt = Date.now();
    const { container } = render(
      <MidTurnNotes notes={[{ id: "a", text: "hi", sentAt: 0, readAt }]} />,
    );
    const line = () => container.querySelector(".midturn-state");
    expect(line()).not.toHaveClass("fading");
    act(() => vi.advanceTimersByTime(READ_LINE_MS));
    expect(line()).toHaveClass("fading");
    act(() => vi.advanceTimersByTime(READ_FADE_MS));
    expect(line()).toBeNull();
    expect(container.querySelector(".bubble.me.midturn")).toHaveTextContent("hi");
  });

  it("never shows on a chat opened after the window, not even for a frame", () => {
    vi.useFakeTimers();
    const readAt = Date.now() - READ_LINE_MS - READ_FADE_MS - 1;
    const { container } = render(
      <MidTurnNotes notes={[{ id: "a", text: "hi", sentAt: 0, readAt }]} />,
    );
    expect(container.querySelector(".midturn-state")).toBeNull();
    // Nothing left to step it back through "fading", which would show the line for a frame.
    expect(vi.getTimerCount()).toBe(0);
    expect(container.querySelector(".midturn-state")).toBeNull();
  });

  it("keeps the waiting line until jerv reads it", () => {
    vi.useFakeTimers();
    const { container } = render(<MidTurnNotes notes={[{ id: "a", text: "hi", sentAt: 0 }]} />);
    act(() => vi.advanceTimersByTime(60_000));
    expect(container.querySelector(".midturn-state")).toHaveTextContent("Sent · jerv reads it");
  });
});
