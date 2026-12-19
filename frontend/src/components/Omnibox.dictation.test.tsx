import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Command, DictationState } from "../dictation";
import type { Dictation, PendingCommand } from "../useDictation";

// The microphone is `useDictation`'s (tested on its own); here it is a puppet, so these tests
// drive what it hears and check what the composer does with it.
const fake = {
  state: "off" as DictationState,
  pending: null as PendingCommand | null,
  handlers: null as null | {
    onText: (t: string) => void;
    onCommand: (c: Command) => void;
    canSend?: () => boolean;
  },
  start: vi.fn(),
  stop: vi.fn(),
  resume: vi.fn(),
};
vi.mock("../useDictation", () => ({
  useDictation: (h: typeof fake.handlers): Dictation => {
    fake.handlers = h;
    return {
      supported: true,
      state: fake.state,
      level: 0.5,
      writing: 0,
      pending: fake.pending,
      error: "",
      start: fake.start,
      stop: fake.stop,
      resume: fake.resume,
      cancelPending: vi.fn(),
      dismissError: vi.fn(),
    };
  },
}));

const { Omnibox } = await import("./Omnibox");
const { HOLD_MS } = await import("./DictationStrip");

function box(
  props: { busy?: boolean; onStop?: () => void; onConversation?: ReturnType<typeof vi.fn> } = {},
) {
  return (
    <Omnibox
      seg={{ row: "main", mode: "fullbrain" }}
      onSegChange={vi.fn()}
      onSend={vi.fn()}
      onConversation={props.onConversation ?? vi.fn()}
      onOpenLauncher={vi.fn()}
      busy={props.busy ?? false}
      onStop={props.onStop}
    />
  );
}

const composer = () => screen.getByLabelText("Composer") as HTMLTextAreaElement;
const hear = (t: string) => act(() => fake.handlers?.onText(t));
const say = (c: Command) => act(() => fake.handlers?.onCommand(c));

beforeEach(() => {
  vi.useFakeTimers();
  fake.state = "off";
  fake.pending = null;
  fake.start.mockReset();
  fake.stop.mockReset();
});
afterEach(() => vi.useRealTimers());

describe("Omnibox hold-to-dictate", () => {
  it("starts listening when send is held, and the release is not a send", () => {
    const onConversation = vi.fn();
    render(box({ onConversation }));
    const send = screen.getByRole("button", { name: "Send" });
    // Live on an empty box so it can be held, but says it has nothing to send.
    expect(send).not.toBeDisabled();
    expect(send).toHaveAttribute("aria-disabled", "true");
    fireEvent.pointerDown(send);
    act(() => vi.advanceTimersByTime(HOLD_MS));
    fireEvent.pointerUp(send);
    fireEvent.click(send);
    expect(fake.start).toHaveBeenCalledTimes(1);
    expect(onConversation).not.toHaveBeenCalled();
  });

  it("keeps listening when the release lands on the mic that replaced send", () => {
    const view = render(box());
    fake.start.mockImplementation(() => {
      fake.state = "listening";
      view.rerender(box());
    });
    const send = screen.getByRole("button", { name: "Send" });
    fireEvent.pointerDown(send);
    act(() => vi.advanceTimersByTime(HOLD_MS));
    const mic = screen.getByRole("button", { name: "Stop listening" });
    fireEvent.pointerUp(mic);
    fireEvent.click(mic);
    expect(fake.stop).not.toHaveBeenCalled();
    fireEvent.click(mic);
    expect(fake.stop).toHaveBeenCalledTimes(1);
  });

  it("does not abort jerv's turn when a held Stop is released after listening latches", () => {
    const onStop = vi.fn();
    const view = render(box({ busy: true, onStop }));
    fake.start.mockImplementation(() => {
      fake.state = "listening";
      view.rerender(box({ busy: true, onStop }));
    });
    const stop = screen.getByRole("button", { name: "Stop generating" });
    fireEvent.pointerDown(stop);
    act(() => vi.advanceTimersByTime(HOLD_MS));
    fireEvent.pointerUp(stop);
    fireEvent.click(screen.getByRole("button", { name: "Stop generating" }));
    expect(onStop).not.toHaveBeenCalled();
    expect(fake.stop).not.toHaveBeenCalled();
  });

  it("holds a phrase that arrives mid-word on the keyboard until the word commits", () => {
    fake.state = "listening";
    render(box());
    fireEvent.compositionUpdate(composer());
    hear("hello");
    expect(composer().value).toBe("");
    fireEvent.compositionEnd(composer());
    act(() => vi.advanceTimersByTime(0));
    expect(composer().value).toBe("hello");
  });

  it("keeps listening and the turn when the finger stays down long after the latch", () => {
    const onStop = vi.fn();
    const view = render(box({ busy: true, onStop }));
    fake.start.mockImplementation(() => {
      fake.state = "listening";
      view.rerender(box({ busy: true, onStop }));
    });
    const stop = screen.getByRole("button", { name: "Stop generating" });
    fireEvent.pointerDown(stop);
    act(() => vi.advanceTimersByTime(HOLD_MS + 3_000));
    fireEvent.pointerUp(stop);
    fireEvent.click(screen.getByRole("button", { name: "Stop generating" }));
    expect(onStop).not.toHaveBeenCalled();
    // The swallow ends shortly after the release, so the next tap stops as usual.
    act(() => vi.advanceTimersByTime(500));
    fireEvent.click(screen.getByRole("button", { name: "Stop generating" }));
    expect(onStop).toHaveBeenCalledTimes(1);
  });

  it("swallows the release of a second long press made soon after the first", () => {
    const onStop = vi.fn();
    const view = render(box({ busy: true, onStop }));
    const latch = () => {
      fake.state = "listening";
      view.rerender(box({ busy: true, onStop }));
    };
    fake.start.mockImplementation(latch);
    const press = (ms: number) => {
      const stop = screen.getByRole("button", { name: "Stop generating" });
      fireEvent.pointerDown(stop);
      act(() => vi.advanceTimersByTime(ms));
      fireEvent.pointerUp(stop);
      fireEvent.click(screen.getByRole("button", { name: "Stop generating" }));
    };
    press(HOLD_MS);
    fake.state = "off";
    view.rerender(box({ busy: true, onStop }));
    act(() => vi.advanceTimersByTime(300));
    press(HOLD_MS + 20_000);
    expect(onStop).not.toHaveBeenCalled();
  });

  it("sends a phrase held back by the keyboard along with a spoken send", () => {
    fake.state = "listening";
    const onConversation = vi.fn();
    render(box({ onConversation }));
    fireEvent.compositionUpdate(composer());
    hear("held words");
    say("send");
    expect(onConversation).toHaveBeenCalledWith("held words", []);
  });

  it("does not count down a spoken send with nothing to send", () => {
    render(box());
    expect(fake.handlers?.canSend?.()).toBe(false);
    hear("something");
    expect(fake.handlers?.canSend?.()).toBe(true);
  });

  it("still sends on a tap", () => {
    const onConversation = vi.fn();
    render(box({ onConversation }));
    fireEvent.change(composer(), { target: { value: "hello" } });
    const send = screen.getByRole("button", { name: "Send" });
    fireEvent.pointerDown(send);
    act(() => vi.advanceTimersByTime(HOLD_MS - 100));
    fireEvent.pointerUp(send);
    fireEvent.click(send);
    expect(fake.start).not.toHaveBeenCalled();
    expect(onConversation).toHaveBeenCalledWith("hello", []);
  });

  it("starts listening from a held Stop while jerv answers, and a tap still stops", () => {
    const onStop = vi.fn();
    render(box({ busy: true, onStop }));
    const stop = screen.getByRole("button", { name: "Stop generating" });
    fireEvent.pointerDown(stop);
    act(() => vi.advanceTimersByTime(HOLD_MS));
    fireEvent.pointerUp(stop);
    fireEvent.click(stop);
    expect(fake.start).toHaveBeenCalledTimes(1);
    expect(onStop).not.toHaveBeenCalled();
    fireEvent.click(stop);
    expect(onStop).toHaveBeenCalledTimes(1);
  });

  it("places each phrase at the cursor, replacing the word it sits in", () => {
    fake.state = "listening";
    render(box());
    hear("Plant hostas there.");
    expect(composer().value).toBe("Plant hostas there.");
    composer().setSelectionRange(8, 8); // inside "hostas"
    hear("ferns");
    expect(composer().value).toBe("Plant ferns there.");
    expect(composer().selectionStart).toBe(11);
  });

  it("shows the mic in the send slot and Stop beside it while both run", () => {
    fake.state = "listening";
    const onStop = vi.fn();
    render(box({ busy: true, onStop }));
    expect(screen.getByRole("button", { name: "Stop generating" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Stop listening" }));
    expect(fake.stop).toHaveBeenCalled();
    expect(screen.getByText(/Listening/)).toBeInTheDocument();
  });

  it("sends on a spoken 'send'", () => {
    fake.state = "listening";
    const onConversation = vi.fn();
    render(box({ onConversation }));
    hear("What about lungwort?");
    say("send");
    expect(onConversation).toHaveBeenCalledWith("What about lungwort?", []);
  });

  it("queues a spoken 'send' while jerv answers, and sends when the turn ends", () => {
    fake.state = "listening";
    const onConversation = vi.fn();
    const onStop = vi.fn();
    const { rerender } = render(box({ busy: true, onStop, onConversation }));
    hear("Does it spread?");
    say("send");
    expect(onConversation).not.toHaveBeenCalled();
    expect(screen.getByText(/Queued · sends when jerv finishes/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Send now" }));
    expect(onStop).toHaveBeenCalled();
    rerender(box({ busy: false, onStop, onConversation }));
    expect(onConversation).toHaveBeenCalledWith("Does it spread?", []);
    expect(screen.queryByText(/Queued/)).not.toBeInTheDocument();
  });

  it("unqueues on ✕ and keeps the text", () => {
    fake.state = "listening";
    const onConversation = vi.fn();
    const { rerender } = render(box({ busy: true, onStop: vi.fn(), onConversation }));
    hear("Does it spread?");
    say("send");
    fireEvent.click(screen.getByRole("button", { name: "Unqueue" }));
    rerender(box({ busy: false, onStop: vi.fn(), onConversation }));
    expect(onConversation).not.toHaveBeenCalled();
    expect(composer().value).toBe("Does it spread?");
  });

  it("clears on a spoken 'clear', with Undo for ten seconds", () => {
    fake.state = "listening";
    render(box());
    hear("wrong thing");
    say("clear");
    expect(composer().value).toBe("");
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(composer().value).toBe("wrong thing");
    say("clear");
    act(() => vi.advanceTimersByTime(10_000));
    expect(screen.queryByRole("button", { name: "Undo" })).not.toBeInTheDocument();
  });

  it("reads paused in amber with resume on the mic", () => {
    fake.state = "paused";
    render(box());
    expect(screen.getByText(/Paused · not writing anything down/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Resume listening" }));
    expect(fake.resume).toHaveBeenCalled();
  });

  it("shows the countdown when a command is waiting out its quiet", () => {
    fake.state = "listening";
    fake.pending = { command: "send", id: 1, ms: 2_500 };
    render(box());
    expect(screen.getByText(/sending…/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeInTheDocument();
  });
});
