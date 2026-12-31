import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { IDLE_OFF_MS, RATE } from "./dictation";

const dictate = vi.fn<(pcm: ArrayBuffer) => Promise<string>>();
vi.mock("./api/client", () => ({ api: { dictate: (pcm: ArrayBuffer) => dictate(pcm) } }));

// Live words: off unless a test turns them on, with a fake listening standing in for the box.
let streaming = false;
const liveShows: ((t: string) => void)[] = [];
const opened: { n: number; pcm: number; end: () => Promise<string | null>; cancelled: boolean }[] =
  [];
let streamAnswer: string | null = "Live words.";
vi.mock("./liveDictation", () => ({
  canStreamUploads: () => streaming,
  LiveListening: class {
    landedN: number[] = [];
    shownPhrase: number | null = 1;
    constructor(show: (t: string) => void) {
      liveShows.push(show);
    }
    open(n: number) {
      const s = {
        n,
        pcm: 0,
        cancelled: false,
        end: () => Promise.resolve(streamAnswer),
      };
      opened.push(s);
      return {
        push: (pcm: Int16Array) => {
          s.pcm += pcm.length;
        },
        end: () => s.end(),
        cancel: () => {
          s.cancelled = true;
        },
      };
    }
    landed(n: number) {
      this.landedN.push(n);
      liveShows.at(-1)?.("");
    }
    close() {}
  },
}));

const { DRAIN_BLOCKS, DRAIN_MS, useDictation } = await import("./useDictation");

// A fake mic: the processor's handler is captured so the test can play audio into it at 16 kHz.
let onChunk: ((ev: { inputBuffer: { getChannelData: () => Float32Array } }) => void) | null;
const stopTrack = vi.fn();

class FakeCtx {
  sampleRate = RATE;
  destination = {};
  createMediaStreamSource() {
    return { connect() {}, disconnect() {} };
  }
  createScriptProcessor() {
    // The test plays into the newest processor; an older one still in its tail letting go must
    // not unhook the one a resume just opened.
    let mine: typeof onChunk = null;
    const node = {
      connect() {},
      disconnect() {},
      set onaudioprocess(fn: typeof onChunk) {
        if (fn || onChunk === mine) onChunk = fn;
        mine = fn;
      },
    };
    return node;
  }
  close() {
    return Promise.resolve();
  }
}

const ms = (n: number) => (RATE * n) / 1000;
function play(kind: "voice" | "quiet", n: number) {
  const total = ms(n);
  for (let at = 0; at < total; at += 4096) {
    const len = Math.min(4096, total - at);
    const buf = new Float32Array(len);
    if (kind === "voice") {
      for (let i = 0; i < len; i++) buf[i] = 0.2 * Math.sin((2 * Math.PI * 220 * (at + i)) / RATE);
    }
    act(() => onChunk?.({ inputBuffer: { getChannelData: () => buf } }));
  }
}

function hide(hidden: boolean) {
  Object.defineProperty(document, "visibilityState", {
    value: hidden ? "hidden" : "visible",
    configurable: true,
  });
  act(() => {
    document.dispatchEvent(new Event("visibilitychange"));
  });
}

// After a pause or stop, the audio graph hands over what the mic had captured, then closes.
async function drained() {
  await act(() => new Promise((r) => setTimeout(r, DRAIN_MS + 20)));
  await settle();
}

async function settle() {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
}

beforeEach(() => {
  onChunk = null;
  streaming = false;
  liveShows.length = 0;
  opened.length = 0;
  streamAnswer = "Live words.";
  dictate.mockReset();
  Object.defineProperty(window, "AudioContext", { value: FakeCtx, configurable: true });
  Object.defineProperty(navigator, "mediaDevices", {
    value: { getUserMedia: () => Promise.resolve({ getTracks: () => [{ stop: stopTrack }] }) },
    configurable: true,
  });
});

afterEach(() => {
  Reflect.deleteProperty(navigator, "mediaDevices");
  Reflect.deleteProperty(document, "visibilityState");
});

async function listen() {
  const onText = vi.fn();
  const hook = renderHook(() => useDictation({ onText, onLive: () => true }));
  expect(hook.result.current.supported).toBe(true);
  await act(async () => {
    hook.result.current.start();
    await Promise.resolve();
  });
  expect(hook.result.current.state).toBe("listening");
  return { hook, onText };
}

describe("useDictation", () => {
  it("streams each phrase while it is said, and lands the words it answers", async () => {
    streaming = true;
    const { onText } = await listen();
    play("voice", 600);
    expect(opened.map((o) => o.n)).toEqual([1]);
    expect(opened[0]?.pcm).toBeGreaterThan(ms(500));
    liveShows[0]?.("Live");
    play("quiet", 1200);
    await settle();
    expect(onText).toHaveBeenCalledWith("Live words.");
    expect(dictate).not.toHaveBeenCalled();
  });

  it("sends a phrase whole when its stream failed", async () => {
    streaming = true;
    streamAnswer = null;
    dictate.mockResolvedValue("Whole.");
    const { onText } = await listen();
    play("voice", 600);
    play("quiet", 1200);
    await settle();
    await settle();
    expect(dictate).toHaveBeenCalledTimes(1);
    expect(onText).toHaveBeenCalledWith("Whole.");
  });

  it("drops a click's stream without a word", async () => {
    streaming = true;
    await listen();
    play("voice", 40);
    play("quiet", 1200);
    await settle();
    expect(opened[0]?.cancelled).toBe(true);
    expect(dictate).not.toHaveBeenCalled();
  });

  it("writes a phrase down once the box has heard it", async () => {
    dictate.mockResolvedValue("Plant ferns.");
    const { onText } = await listen();
    play("voice", 600);
    play("quiet", 900);
    await settle();
    expect(onText).toHaveBeenCalledWith("Plant ferns.");
  });

  it("turns said punctuation into marks, as the keyboard does", async () => {
    dictate.mockResolvedValue("Is it raining question mark");
    const { onText } = await listen();
    play("voice", 600);
    play("quiet", 900);
    await settle();
    expect(onText).toHaveBeenCalledWith("Is it raining?");
  });

  it("lands only what was said after live words a backspace kept", async () => {
    streaming = true;
    streamAnswer = "Is this working question mark";
    const { hook, onText } = await listen();
    play("voice", 600);
    liveShows[0]?.("Is this");
    act(() => hook.result.current.keepLive("Is this"));
    play("quiet", 1200);
    await settle();
    expect(onText.mock.calls).toEqual([["working?"]]);
  });

  it("keeps nothing for live words the composer passed over", async () => {
    streaming = true;
    streamAnswer = "Is this working";
    const onText = vi.fn();
    const hook = renderHook(() => useDictation({ onText, onLive: () => false }));
    await act(async () => {
      hook.result.current.start();
      await Promise.resolve();
    });
    play("voice", 600);
    liveShows[0]?.("Is this");
    act(() => hook.result.current.keepLive("Is this"));
    play("quiet", 1200);
    await settle();
    expect(onText.mock.calls).toEqual([["Is this working"]]);
  });

  it("writes command words down like any others", async () => {
    dictate.mockResolvedValueOnce("Send.").mockResolvedValueOnce("Stop.");
    const { hook, onText } = await listen();
    play("quiet", 3_300);
    play("voice", 400);
    play("quiet", 3_500);
    play("voice", 400);
    play("quiet", 3_500);
    await settle();
    expect(onText.mock.calls).toEqual([["Send."], ["Stop."]]);
    expect(hook.result.current.state).toBe("listening");
  });

  it("lets the mic go while paused, and opens it again on resume", async () => {
    dictate.mockResolvedValue("back again");
    const { hook, onText } = await listen();
    stopTrack.mockClear();
    act(() => hook.result.current.pause());
    expect(hook.result.current.state).toBe("paused");
    await drained();
    expect(stopTrack).toHaveBeenCalled();
    expect(onChunk).toBeNull();
    await act(async () => {
      hook.result.current.resume();
      await Promise.resolve();
    });
    expect(hook.result.current.state).toBe("listening");
    play("voice", 600);
    play("quiet", 900);
    await settle();
    expect(onText.mock.calls).toEqual([["back again"]]);
  });

  it("keeps the words said just before a pause", async () => {
    dictate.mockResolvedValue("last words");
    const { hook, onText } = await listen();
    play("voice", 400);
    act(() => hook.result.current.pause());
    await drained();
    expect(onText).toHaveBeenCalledWith("last words");
    expect(hook.result.current.state).toBe("paused");
  });

  it("stops the mic at the tap, and still writes down what it had captured", async () => {
    dictate.mockResolvedValueOnce("first").mockResolvedValueOnce("still arriving");
    const { hook, onText } = await listen();
    play("voice", 600);
    play("quiet", 900);
    // Said before the tap; the graph hands the rest of it over just after.
    play("voice", 150);
    stopTrack.mockClear();
    act(() => hook.result.current.pause());
    expect(hook.result.current.state).toBe("paused");
    expect(stopTrack).toHaveBeenCalled();
    play("voice", 250);
    await drained();
    expect(onText.mock.calls).toEqual([["first"], ["still arriving"]]);
    expect(stopTrack).toHaveBeenCalled();
  });

  it("pauses and lets the mic go when the app leaves the foreground", async () => {
    dictate.mockResolvedValue("said before leaving");
    const { hook, onText } = await listen();
    stopTrack.mockClear();
    play("voice", 400);
    hide(true);
    // At once: no listening behind the owner's back.
    expect(stopTrack).toHaveBeenCalled();
    await drained();
    expect(hook.result.current.state).toBe("paused");
    expect(onText).toHaveBeenCalledWith("said before leaving");
    hide(false);
    await settle();
    expect(hook.result.current.state).toBe("paused");
    expect(onChunk).toBeNull();
  });

  it("ends the drain once the graph has handed over its last blocks, not on a clock", async () => {
    dictate.mockResolvedValue("handed over");
    const { hook, onText } = await listen();
    play("voice", 400);
    act(() => hook.result.current.pause());
    for (let i = 0; i < DRAIN_BLOCKS; i++) play("quiet", 100);
    await settle();
    expect(onText).toHaveBeenCalledWith("handed over");
  });

  it("lets a waiting Send go when the composer goes away mid-drain", async () => {
    dictate.mockResolvedValue("x");
    const { hook } = await listen();
    play("voice", 400);
    act(() => hook.result.current.pause());
    let settled = false;
    act(() => {
      void hook.result.current.settle().then(() => {
        settled = true;
      });
    });
    hook.unmount();
    await settle();
    expect(settled).toBe(true);
  });

  it("keeps listening after a resume when the paused stream's track ends as it drains", async () => {
    const ended: (() => void)[] = [];
    const track = {
      stop: stopTrack,
      addEventListener: (_: string, fn: () => void) => ended.push(fn),
    };
    Object.defineProperty(navigator, "mediaDevices", {
      value: { getUserMedia: () => Promise.resolve({ getTracks: () => [track] }) },
      configurable: true,
    });
    const { hook } = await listen();
    const first = ended.length;
    act(() => hook.result.current.pause());
    await act(async () => {
      hook.result.current.resume();
      await Promise.resolve();
    });
    expect(hook.result.current.state).toBe("listening");
    act(() => {
      for (const fn of ended.slice(0, first)) fn();
    });
    expect(hook.result.current.state).toBe("listening");
    expect(hook.result.current.error).toBe("");
    await drained();
  });

  it("lets go of a mic granted after the app left, and waits paused", async () => {
    stopTrack.mockClear();
    let grant: (s: unknown) => void = () => {};
    Object.defineProperty(navigator, "mediaDevices", {
      value: {
        getUserMedia: () =>
          new Promise((r) => {
            grant = r;
          }),
      },
      configurable: true,
    });
    const hook = renderHook(() => useDictation({ onText: vi.fn() }));
    act(() => hook.result.current.start());
    hide(true);
    await act(async () => grant({ getTracks: () => [{ stop: stopTrack }] }));
    expect(stopTrack).toHaveBeenCalled();
    expect(onChunk).toBeNull();
    expect(hook.result.current.state).toBe("paused");
  });

  it("forgets the paused countdown once resumed", async () => {
    vi.useFakeTimers();
    try {
      const { hook } = await listen();
      act(() => hook.result.current.pause());
      await act(async () => {
        hook.result.current.resume();
        await Promise.resolve();
      });
      // Keep audio arriving so the stall watch stays quiet past the old deadline.
      for (let s = 0; s < IDLE_OFF_MS / 1_000 + 5; s++) {
        play("quiet", 100);
        act(() => vi.advanceTimersByTime(1_000));
      }
      expect(hook.result.current.state).toBe("listening");
    } finally {
      vi.useRealTimers();
    }
  });

  it("forgets the paused countdown when a resume can't build the audio graph", async () => {
    vi.useFakeTimers();
    try {
      const { hook } = await listen();
      act(() => hook.result.current.pause());
      class Broken extends FakeCtx {
        override createScriptProcessor(): never {
          throw new Error("no more contexts");
        }
      }
      Object.defineProperty(window, "AudioContext", { value: Broken, configurable: true });
      await act(async () => {
        hook.result.current.resume();
        await Promise.resolve();
      });
      expect(hook.result.current.state).toBe("off");
      act(() => vi.advanceTimersByTime(DRAIN_MS));
      expect(vi.getTimerCount()).toBe(0);
    } finally {
      vi.useRealTimers();
    }
  });

  it("turns off after two minutes paused", async () => {
    vi.useFakeTimers();
    try {
      const { hook } = await listen();
      act(() => hook.result.current.pause());
      act(() => vi.advanceTimersByTime(IDLE_OFF_MS - 1_000));
      expect(hook.result.current.state).toBe("paused");
      act(() => vi.advanceTimersByTime(2_000));
      expect(hook.result.current.state).toBe("off");
    } finally {
      vi.useRealTimers();
    }
  });

  it("settles the phrase in progress before a tapped send goes", async () => {
    let answer: (t: string) => void = () => {};
    dictate.mockImplementationOnce(
      () =>
        new Promise((r) => {
          answer = r;
        }),
    );
    const { hook, onText } = await listen();
    play("voice", 400);
    let settled = false;
    act(() => {
      void hook.result.current.settle().then(() => {
        settled = true;
      });
    });
    await settle();
    expect(dictate).toHaveBeenCalledTimes(1);
    expect(settled).toBe(false);
    await act(async () => answer("buy milk"));
    await settle();
    expect(onText).toHaveBeenCalledWith("buy milk");
    expect(settled).toBe(true);
    expect(hook.result.current.state).toBe("listening");
  });

  it("drops what was said while paused when Stop ends it", async () => {
    const { hook } = await listen();
    act(() => hook.result.current.pause());
    await drained();
    play("voice", 400);
    act(() => hook.result.current.stop());
    await drained();
    expect(dictate).not.toHaveBeenCalled();
    expect(hook.result.current.state).toBe("off");
  });

  it("delivers phrases in the order they were said, whatever order the box answers", async () => {
    let first: (t: string) => void = () => {};
    dictate
      .mockImplementationOnce(
        () =>
          new Promise((r) => {
            first = r;
          }),
      )
      .mockResolvedValueOnce("second");
    const { onText } = await listen();
    play("voice", 400);
    play("quiet", 900);
    play("voice", 400);
    play("quiet", 900);
    await settle();
    expect(onText).not.toHaveBeenCalled();
    await act(async () => first("first"));
    await settle();
    expect(onText.mock.calls).toEqual([["first"], ["second"]]);
  });

  it("stops on a box that can't hear, and says so", async () => {
    dictate.mockRejectedValue(Object.assign(new Error("no"), { status: 503 }));
    const { hook } = await listen();
    play("voice", 400);
    play("quiet", 900);
    await settle();
    expect(hook.result.current.state).toBe("off");
    expect(hook.result.current.error).toMatch(/can't hear/);
    expect(stopTrack).toHaveBeenCalled();
  });

  it("keeps the words said just before Stop", async () => {
    dictate.mockResolvedValue("last words");
    const { hook, onText } = await listen();
    play("voice", 400);
    stopTrack.mockClear();
    act(() => hook.result.current.stop());
    expect(stopTrack).toHaveBeenCalled();
    await drained();
    expect(onText).toHaveBeenCalledWith("last words");
    expect(hook.result.current.state).toBe("off");
  });

  it("opens one stream for two holds during the permission prompt", async () => {
    let grant: (s: unknown) => void = () => {};
    const gum = vi.fn(
      () =>
        new Promise((r) => {
          grant = r;
        }),
    );
    Object.defineProperty(navigator, "mediaDevices", {
      value: { getUserMedia: gum },
      configurable: true,
    });
    const hook = renderHook(() => useDictation({ onText: vi.fn() }));
    act(() => hook.result.current.start());
    act(() => hook.result.current.start());
    expect(gum).toHaveBeenCalledTimes(1);
    await act(async () => grant({ getTracks: () => [{ stop: stopTrack }] }));
    expect(hook.result.current.state).toBe("listening");
  });

  it("says it is opening from the start until the mic answers", async () => {
    let grant: (s: unknown) => void = () => {};
    Object.defineProperty(navigator, "mediaDevices", {
      value: {
        getUserMedia: () =>
          new Promise((r) => {
            grant = r;
          }),
      },
      configurable: true,
    });
    const hook = renderHook(() => useDictation({ onText: vi.fn() }));
    expect(hook.result.current.opening).toBe(false);
    act(() => hook.result.current.start());
    expect(hook.result.current.opening).toBe(true);
    expect(hook.result.current.state).toBe("off");
    await act(async () => grant({ getTracks: () => [{ stop: stopTrack }] }));
    expect(hook.result.current.opening).toBe(false);
    expect(hook.result.current.state).toBe("listening");
  });

  it("calls an open off on a pause before the mic answers, and lets the late stream go", async () => {
    stopTrack.mockClear();
    let grant: (s: unknown) => void = () => {};
    Object.defineProperty(navigator, "mediaDevices", {
      value: {
        getUserMedia: () =>
          new Promise((r) => {
            grant = r;
          }),
      },
      configurable: true,
    });
    const hook = renderHook(() => useDictation({ onText: vi.fn() }));
    act(() => hook.result.current.start());
    act(() => hook.result.current.pause());
    expect(hook.result.current.opening).toBe(false);
    await act(async () => grant({ getTracks: () => [{ stop: stopTrack }] }));
    expect(stopTrack).toHaveBeenCalled();
    expect(hook.result.current.state).toBe("off");
  });

  it("closes a stream that arrives after the composer went away", async () => {
    stopTrack.mockClear();
    let grant: (s: unknown) => void = () => {};
    Object.defineProperty(navigator, "mediaDevices", {
      value: {
        getUserMedia: () =>
          new Promise((r) => {
            grant = r;
          }),
      },
      configurable: true,
    });
    const hook = renderHook(() => useDictation({ onText: vi.fn() }));
    act(() => hook.result.current.start());
    hook.unmount();
    await act(async () => grant({ getTracks: () => [{ stop: stopTrack }] }));
    expect(stopTrack).toHaveBeenCalled();
    expect(onChunk).toBeNull();
  });

  it("releases the mic if the audio graph cannot be built", async () => {
    stopTrack.mockClear();
    class Broken extends FakeCtx {
      override createScriptProcessor(): never {
        throw new Error("no more contexts");
      }
    }
    Object.defineProperty(window, "AudioContext", { value: Broken, configurable: true });
    const hook = renderHook(() => useDictation({ onText: vi.fn() }));
    await act(async () => {
      hook.result.current.start();
      await Promise.resolve();
    });
    expect(stopTrack).toHaveBeenCalled();
    expect(hook.result.current.state).toBe("off");
    expect(hook.result.current.error).toMatch(/couldn't start/);
  });

  it("turns off when the audio stops arriving", async () => {
    vi.useFakeTimers();
    try {
      const { hook } = await listen();
      act(() => vi.advanceTimersByTime(6_000));
      expect(hook.result.current.state).toBe("off");
      expect(hook.result.current.error).toMatch(/stopped/);
    } finally {
      vi.useRealTimers();
    }
  });

  it("turns the mic off when the composer goes away", async () => {
    stopTrack.mockClear();
    const { hook } = await listen();
    hook.unmount();
    expect(stopTrack).toHaveBeenCalled();
  });
});
