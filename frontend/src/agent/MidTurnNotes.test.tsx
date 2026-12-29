import { act, render, screen } from "@testing-library/react";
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
