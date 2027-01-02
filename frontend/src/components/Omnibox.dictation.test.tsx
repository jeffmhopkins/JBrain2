import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DictationState } from "../dictation";
import type { Dictation } from "../useDictation";

// The microphone is `useDictation`'s (tested on its own); here it is a puppet, so these tests
// drive what it hears and check what the composer does with it.
const fake = {
  state: "off" as DictationState,
  opening: false,
  level: 0.5,
  writing: 0,
  error: "",
  handlers: null as null | {
    onText: (t: string) => void;
    onLive?: (t: string) => boolean | undefined;
  },
  start: vi.fn(),
  stop: vi.fn(),
  pause: vi.fn(),
  resume: vi.fn(),
  settle: vi.fn(() => Promise.resolve()),
  dismissError: vi.fn(),
  keepLive: vi.fn(),
};
vi.mock("../useDictation", () => ({
  useDictation: (h: typeof fake.handlers): Dictation => {
    fake.handlers = h;
    return {
      supported: true,
      state: fake.state,
      opening: fake.opening,
      level: fake.level,
      writing: fake.writing,
      error: fake.error,
      start: fake.start,
      stop: fake.stop,
      pause: fake.pause,
      resume: fake.resume,
      settle: fake.settle,
      dismissError: fake.dismissError,
      keepLive: fake.keepLive,
    };
  },
}));

const { COMPOSE_STALE_MS, Omnibox } = await import("./Omnibox");
const { HOLD_MS, RING_DELAY_MS } = await import("./DictationStrip");

function box(
  props: {
    busy?: boolean;
    onStop?: () => void;
    onConversation?: ReturnType<typeof vi.fn>;
    micAlways?: boolean;
  } = {},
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
      micAlways={props.micAlways ?? false}
    />
  );
}

const composer = () => screen.getByLabelText("Composer") as HTMLTextAreaElement;
const hear = (t: string) => act(() => fake.handlers?.onText(t));
const liveWords = (t: string) => act(() => fake.handlers?.onLive?.(t));

beforeEach(() => {
  vi.useFakeTimers();
  fake.state = "off";
  fake.opening = false;
  localStorage.clear();
  fake.level = 0.5;
  fake.writing = 0;
  fake.error = "";
  fake.start.mockReset();
  fake.stop.mockReset();
  fake.pause.mockReset();
  fake.resume.mockReset();
  fake.dismissError.mockReset();
  fake.settle.mockClear();
});
afterEach(() => vi.useRealTimers());

describe("Omnibox hold-to-dictate", () => {
  it("shows the mic when send is held, without listening, and the release is not a send", () => {
    const onConversation = vi.fn();
    render(box({ onConversation }));
    expect(screen.queryByRole("button", { name: "Start listening" })).not.toBeInTheDocument();
    const send = screen.getByRole("button", { name: "Send" });
    // Live on an empty box so it can be held, but says it has nothing to send.
    expect(send).not.toBeDisabled();
    expect(send).toHaveAttribute("aria-disabled", "true");
    fireEvent.pointerDown(send);
    act(() => vi.advanceTimersByTime(HOLD_MS));
    fireEvent.pointerUp(send);
    fireEvent.click(send);
    expect(fake.start).not.toHaveBeenCalled();
    expect(onConversation).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Start listening" })).toBeInTheDocument();
  });

  it("hides the mic again on a second hold, and keeps it shown across a remount", () => {
    const view = render(box());
    const hold = () => {
      const send = screen.getByRole("button", { name: "Send" });
      fireEvent.pointerDown(send);
      act(() => vi.advanceTimersByTime(HOLD_MS));
      fireEvent.pointerUp(send);
      fireEvent.click(send);
      act(() => vi.advanceTimersByTime(500));
    };
    hold();
    view.unmount();
    render(box());
    expect(screen.getByRole("button", { name: "Start listening" })).toBeInTheDocument();
    hold();
    expect(screen.queryByRole("button", { name: "Start listening" })).not.toBeInTheDocument();
    expect(fake.start).not.toHaveBeenCalled();
    expect(fake.stop).not.toHaveBeenCalled();
  });

  it("shows no ring for the first second of a press", () => {
    render(box());
    const send = screen.getByRole("button", { name: "Send" });
    fireEvent.pointerDown(send);
    act(() => vi.advanceTimersByTime(RING_DELAY_MS - 50));
    expect(send).not.toHaveClass("holding");
    act(() => vi.advanceTimersByTime(100));
    expect(send).toHaveClass("holding");
    fireEvent.pointerUp(send);
    expect(send).not.toHaveClass("holding");
  });

  it("shows listening from the tap while the mic is still opening, and a tap calls it off", () => {
    fake.state = "paused";
    const { rerender } = render(box());
    expect(screen.getByRole("button", { name: "Resume listening" })).toHaveClass("paused");
    fake.opening = true;
    rerender(box());
    const mic = screen.getByRole("button", { name: "Pause listening" });
    expect(mic).not.toHaveClass("paused");
    expect(mic).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(mic);
    expect(fake.pause).toHaveBeenCalledTimes(1);
    expect(fake.resume).not.toHaveBeenCalled();
  });

  it("keeps Send where it was once the mic shows, the mic beside it", async () => {
    const onConversation = vi.fn();
    const view = render(box({ onConversation }));
    fake.start.mockImplementation(() => {
      fake.state = "listening";
      view.rerender(box({ onConversation }));
    });
    const send = screen.getByRole("button", { name: "Send" });
    fireEvent.pointerDown(send);
    act(() => vi.advanceTimersByTime(HOLD_MS));
    expect(screen.getByRole("button", { name: "Send" })).toBe(send);
    fireEvent.pointerUp(send);
    fireEvent.click(send);
    act(() => vi.advanceTimersByTime(500));
    fireEvent.click(screen.getByRole("button", { name: "Start listening" }));
    expect(fake.start).toHaveBeenCalledTimes(1);
    expect(fake.stop).not.toHaveBeenCalled();
    expect(fake.pause).not.toHaveBeenCalled();
    const mic = screen.getByRole("button", { name: "Pause listening" });
    expect(mic.nextElementSibling).toBe(send);
    hear("What about lungwort?");
    act(() => vi.advanceTimersByTime(500));
    await act(async () => fireEvent.click(send));
    expect(onConversation).toHaveBeenCalledWith("What about lungwort?", []);
    expect(fake.stop).not.toHaveBeenCalled();
  });

  it("waits for the words still being written before a tapped Send goes", async () => {
    fake.state = "listening";
    let land: () => void = () => {};
    fake.settle.mockImplementationOnce(
      () =>
        new Promise<void>((r) => {
          land = () => {
            fake.handlers?.onText("buy milk");
            r();
          };
        }),
    );
    const onConversation = vi.fn();
    render(box({ onConversation }));
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(onConversation).not.toHaveBeenCalled();
    await act(async () => land());
    expect(onConversation).toHaveBeenCalledWith("buy milk", []);
    expect(composer().value).toBe("");
  });

  it("sends once however often Send is tapped while the words land", async () => {
    fake.state = "listening";
    let land: () => void = () => {};
    fake.settle.mockImplementation(
      () =>
        new Promise<void>((r) => {
          land = () => {
            fake.handlers?.onText("buy milk");
            r();
          };
        }),
    );
    const onConversation = vi.fn();
    render(box({ onConversation }));
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await act(async () => land());
    expect(fake.settle).toHaveBeenCalledTimes(1);
    expect(onConversation).toHaveBeenCalledTimes(1);
    fake.settle.mockImplementation(() => Promise.resolve());
  });

  it("does not abort jerv's turn when a held Stop is released after the mic shows", () => {
    const onStop = vi.fn();
    render(box({ busy: true, onStop }));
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

  it("lets a phrase through once the keyboard's word has sat untouched", () => {
    fake.state = "listening";
    render(box());
    fireEvent.compositionUpdate(composer());
    act(() => vi.advanceTimersByTime(COMPOSE_STALE_MS - 100));
    fireEvent.compositionUpdate(composer());
    hear("hello");
    act(() => vi.advanceTimersByTime(COMPOSE_STALE_MS - 100));
    expect(composer().value).toBe("");
    act(() => vi.advanceTimersByTime(200));
    expect(composer().value).toBe("hello");
    liveWords("and then");
    expect(composer().value).toBe("hello and then");
  });

  it("keeps the turn when the finger stays down long after the hold fires", () => {
    const onStop = vi.fn();
    render(box({ busy: true, onStop }));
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

  it("puts the phone's keyboard away on a tapped Send, and leaves a mouse's box focused", () => {
    const coarse = vi
      .spyOn(window, "matchMedia")
      .mockImplementation(
        (q: string) => ({ matches: q === "(pointer: coarse)" }) as MediaQueryList,
      );
    render(box());
    const input = composer();
    input.focus();
    fireEvent.change(input, { target: { value: "hello" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(document.activeElement).not.toBe(input);
    coarse.mockImplementation(() => ({ matches: false }) as MediaQueryList);
    input.focus();
    fireEvent.change(input, { target: { value: "again" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(document.activeElement).toBe(input);
    coarse.mockRestore();
  });

  it("shows the mic from a held Stop while jerv answers, and a tap still stops", () => {
    const onStop = vi.fn();
    render(box({ busy: true, onStop }));
    const stop = screen.getByRole("button", { name: "Stop generating" });
    fireEvent.pointerDown(stop);
    act(() => vi.advanceTimersByTime(HOLD_MS));
    fireEvent.pointerUp(stop);
    fireEvent.click(stop);
    expect(fake.start).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Start listening" })).toBeInTheDocument();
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

  it("pauses on a mic tap, with Stop in the send slot while both run", () => {
    fake.state = "listening";
    const onStop = vi.fn();
    render(box({ busy: true, onStop }));
    const stop = screen.getByRole("button", { name: "Stop generating" });
    const mic = screen.getByRole("button", { name: "Pause listening" });
    expect(mic.nextElementSibling).toBe(stop);
    fireEvent.click(mic);
    expect(fake.pause).toHaveBeenCalled();
    expect(fake.stop).not.toHaveBeenCalled();
    expect(onStop).not.toHaveBeenCalled();
  });

  it("says it is listening with the mic's ring, not a strip over the box", () => {
    fake.state = "listening";
    fake.level = 0.5;
    const { container, rerender } = render(box());
    const mic = screen.getByRole("button", { name: "Pause listening" });
    expect(mic.style.getPropertyValue("--mic-level")).toBe("0.5");
    expect(mic).not.toHaveClass("writing");
    expect(container.querySelector(".dictate-strip")).toBeNull();
    expect(screen.queryByText(/Listening/)).not.toBeInTheDocument();
    fake.writing = 1;
    fake.level = 1.4;
    rerender(box());
    expect(mic).toHaveClass("writing");
    expect(mic.style.getPropertyValue("--mic-level")).toBe("1");
  });

  it.each(["off", "listening", "paused"] as const)(
    "keeps the strip for an error while %s, with a way to dismiss it",
    (state) => {
      fake.state = state;
      fake.error = "The box couldn't hear that.";
      render(box({ micAlways: true }));
      expect(screen.getByText("The box couldn't hear that.")).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
      expect(fake.dismissError).toHaveBeenCalledTimes(1);
    },
  );

  it("writes spoken command words down and offers no command hint", () => {
    fake.state = "listening";
    const onConversation = vi.fn();
    render(box({ onConversation }));
    hear("send");
    expect(composer().value).toBe("send");
    expect(onConversation).not.toHaveBeenCalled();
    expect(screen.queryByText(/send · pause/)).not.toBeInTheDocument();
  });

  it("turns listening off when Send is held again, keeping the words unsent", () => {
    fake.state = "listening";
    const onConversation = vi.fn();
    render(box({ onConversation }));
    hear("half a thought");
    expect(screen.queryByRole("button", { name: "Stop" })).not.toBeInTheDocument();
    const send = screen.getByRole("button", { name: "Send" });
    fireEvent.pointerDown(send);
    act(() => vi.advanceTimersByTime(HOLD_MS));
    fireEvent.pointerUp(send);
    fireEvent.click(send);
    expect(fake.stop).toHaveBeenCalledTimes(1);
    expect(fake.start).not.toHaveBeenCalled();
    expect(onConversation).not.toHaveBeenCalled();
    expect(composer().value).toBe("half a thought");
  });

  it("queues a tapped send while jerv answers, and sends when the turn ends", async () => {
    fake.state = "listening";
    const onConversation = vi.fn();
    const onStop = vi.fn();
    const { rerender } = render(box({ busy: true, onStop, onConversation }));
    hear("Does it spread?");
    await act(async () =>
      fireEvent.click(screen.getByRole("button", { name: "Send when jerv finishes" })),
    );
    expect(onConversation).not.toHaveBeenCalled();
    expect(screen.getByText(/Queued · sends when jerv finishes/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Send now" }));
    expect(onStop).toHaveBeenCalled();
    rerender(box({ busy: false, onStop, onConversation }));
    expect(onConversation).toHaveBeenCalledWith("Does it spread?", []);
    expect(screen.queryByText(/Queued/)).not.toBeInTheDocument();
  });

  it("unqueues on ✕ and keeps the text", async () => {
    fake.state = "listening";
    const onConversation = vi.fn();
    const { rerender } = render(box({ busy: true, onStop: vi.fn(), onConversation }));
    hear("Does it spread?");
    await act(async () =>
      fireEvent.click(screen.getByRole("button", { name: "Send when jerv finishes" })),
    );
    fireEvent.click(screen.getByRole("button", { name: "Unqueue" }));
    rerender(box({ busy: false, onStop: vi.fn(), onConversation }));
    expect(onConversation).not.toHaveBeenCalled();
    expect(composer().value).toBe("Does it spread?");
  });

  it("reads paused, with resume on the mic", () => {
    fake.state = "paused";
    fake.writing = 1;
    render(box());
    const mic = screen.getByRole("button", { name: "Resume listening" });
    expect(mic).toHaveClass("paused");
    expect(mic).not.toHaveClass("writing");
    expect(mic.style.getPropertyValue("--mic-level")).toBe("0");
    fireEvent.click(screen.getByRole("button", { name: "Resume listening" }));
    expect(fake.resume).toHaveBeenCalled();
  });

  it("keeps an off mic in sight when asked, and a tap starts listening", () => {
    const { rerender } = render(box());
    expect(screen.queryByRole("button", { name: "Start listening" })).not.toBeInTheDocument();
    rerender(box({ micAlways: true }));
    fireEvent.click(screen.getByRole("button", { name: "Start listening" }));
    expect(fake.start).toHaveBeenCalledOnce();
    fake.state = "listening";
    rerender(box({ micAlways: true }));
    expect(screen.queryByRole("button", { name: "Start listening" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Pause listening" })).toBeInTheDocument();
  });

  it("leaves focus in the box when a dictation button is pressed, so the keyboard stays up", () => {
    // A press that moves focus is a mousedown left to run; fireEvent returns false once one
    // was canceled.
    // A hold left the mic shown, so both it and an empty box's Send can be pressed.
    localStorage.setItem("jbrain.omniboxMicShown", "1");
    const { rerender } = render(box());
    expect(fireEvent.mouseDown(screen.getByRole("button", { name: "Start listening" }))).toBe(
      false,
    );
    expect(fireEvent.mouseDown(screen.getByRole("button", { name: "Send" }))).toBe(false);
    fake.state = "listening";
    rerender(box());
    expect(fireEvent.mouseDown(screen.getByRole("button", { name: "Pause listening" }))).toBe(
      false,
    );
  });
});

describe("live words", () => {
  it("show in the box as a phrase is said, then give way to its own words", () => {
    render(box());
    fireEvent.change(composer(), { target: { value: "Plant " } });
    composer().setSelectionRange(6, 6);
    liveWords("hostas");
    expect(composer().value).toBe("Plant hostas");
    liveWords("hostas and ferns");
    expect(composer().value).toBe("Plant hostas and ferns");
    liveWords("");
    hear("Hostas and ferns.");
    expect(composer().value).toBe("Plant Hostas and ferns.");
  });

  it("make way for the phrase's words even before they are taken away", () => {
    render(box());
    liveWords("Hello");
    hear("Hello there.");
    expect(composer().value).toBe("Hello there.");
  });

  it("step aside when the owner types, until that phrase lands", () => {
    render(box());
    fireEvent.change(composer(), { target: { value: "Plant " } });
    composer().setSelectionRange(6, 6);
    liveWords("hostas");
    fireEvent.change(composer(), { target: { value: "Plant hostasx", selectionStart: 13 } });
    expect(composer().value).toBe("Plant x");
    liveWords("hostas and");
    expect(composer().value).toBe("Plant x");
    liveWords("");
    liveWords("ferns");
    expect(composer().value).toBe("Plant x ferns");
  });

  it("stay as typed under a backspace, which the phrase's own words are told of", () => {
    render(box());
    fireEvent.change(composer(), { target: { value: "Plant " } });
    composer().setSelectionRange(6, 6);
    liveWords("hostas and");
    fireEvent.change(composer(), { target: { value: "Plant hostas an", selectionStart: 15 } });
    expect(composer().value).toBe("Plant hostas an");
    expect(fake.keepLive).toHaveBeenCalledWith("hostas and");
    // Still paused for that phrase: its later guesses don't refill what was erased.
    liveWords("hostas and ferns");
    expect(composer().value).toBe("Plant hostas an");
  });
});
