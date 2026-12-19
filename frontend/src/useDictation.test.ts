import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { RATE } from "./dictation";

const dictate = vi.fn<(pcm: ArrayBuffer) => Promise<string>>();
vi.mock("./api/client", () => ({ api: { dictate: (pcm: ArrayBuffer) => dictate(pcm) } }));

const { useDictation } = await import("./useDictation");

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
    const node = {
      connect() {},
      disconnect() {},
      set onaudioprocess(fn: typeof onChunk) {
        onChunk = fn;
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

async function settle() {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
}

beforeEach(() => {
  onChunk = null;
  dictate.mockReset();
  Object.defineProperty(window, "AudioContext", { value: FakeCtx, configurable: true });
  Object.defineProperty(navigator, "mediaDevices", {
    value: { getUserMedia: () => Promise.resolve({ getTracks: () => [{ stop: stopTrack }] }) },
    configurable: true,
  });
});

afterEach(() => {
  Reflect.deleteProperty(navigator, "mediaDevices");
});

async function listen() {
  const onText = vi.fn();
  const onCommand = vi.fn();
  const hook = renderHook(() => useDictation({ onText, onCommand }));
  expect(hook.result.current.supported).toBe(true);
  await act(async () => {
    hook.result.current.start();
    await Promise.resolve();
  });
  expect(hook.result.current.state).toBe("listening");
  return { hook, onText, onCommand };
}

describe("useDictation", () => {
  it("writes a phrase down once the box has heard it", async () => {
    dictate.mockResolvedValue("Plant ferns.");
    const { onText, onCommand } = await listen();
    play("voice", 600);
    play("quiet", 900);
    await settle();
    expect(onText).toHaveBeenCalledWith("Plant ferns.");
    expect(onCommand).not.toHaveBeenCalled();
  });

  it("sends on 'send' alone between two 3 s silences", async () => {
    dictate.mockResolvedValue("Send.");
    const { hook, onCommand, onText } = await listen();
    play("quiet", 3_300);
    play("voice", 400);
    play("quiet", 800);
    await settle();
    expect(hook.result.current.pending?.command).toBe("send");
    expect(onCommand).not.toHaveBeenCalled();
    play("quiet", 2_500);
    expect(onCommand).toHaveBeenCalledWith("send");
    expect(onText).not.toHaveBeenCalled();
    expect(hook.result.current.pending).toBeNull();
  });

  it("does not send when talking resumes inside the trailing quiet", async () => {
    dictate.mockResolvedValueOnce("Send.").mockResolvedValueOnce("actually wait");
    const { onCommand, onText } = await listen();
    play("quiet", 3_300);
    play("voice", 400);
    play("quiet", 1_000);
    await settle();
    play("voice", 600);
    play("quiet", 3_500);
    await settle();
    expect(onCommand).not.toHaveBeenCalled();
    expect(onText).toHaveBeenCalledWith("actually wait");
  });

  it("writes 'Send me a picture of a giraffe' down and sends nothing", async () => {
    dictate.mockResolvedValue("Send me a picture of a giraffe.");
    const { onCommand, onText } = await listen();
    play("quiet", 3_300);
    play("voice", 1_500);
    play("quiet", 4_000);
    await settle();
    expect(onText).toHaveBeenCalledWith("Send me a picture of a giraffe.");
    expect(onCommand).not.toHaveBeenCalled();
  });

  it("pauses on 'pause' and writes nothing until 'resume'", async () => {
    dictate
      .mockResolvedValueOnce("Pause.")
      .mockResolvedValueOnce("talking to the room")
      .mockResolvedValueOnce("Resume.")
      .mockResolvedValueOnce("back again");
    const { hook, onText } = await listen();
    play("quiet", 3_300);
    play("voice", 400);
    play("quiet", 800);
    await settle();
    expect(hook.result.current.state).toBe("paused");
    play("voice", 800);
    play("quiet", 800);
    await settle();
    play("voice", 400);
    play("quiet", 800);
    await settle();
    expect(hook.result.current.state).toBe("listening");
    play("voice", 600);
    play("quiet", 800);
    await settle();
    expect(onText.mock.calls).toEqual([["back again"]]);
  });

  it("ends listening at once on a spoken 'stop'", async () => {
    dictate.mockResolvedValue("Stop.");
    stopTrack.mockClear();
    const { hook, onText, onCommand } = await listen();
    play("quiet", 3_300);
    play("voice", 400);
    play("quiet", 800);
    await settle();
    expect(hook.result.current.state).toBe("off");
    expect(stopTrack).toHaveBeenCalled();
    expect(onText).not.toHaveBeenCalled();
    expect(onCommand).not.toHaveBeenCalled();
  });

  it("never sends a long phrase to the box while paused", async () => {
    dictate.mockResolvedValueOnce("Pause.");
    const { hook } = await listen();
    play("quiet", 3_300);
    play("voice", 400);
    play("quiet", 800);
    await settle();
    expect(hook.result.current.state).toBe("paused");
    play("voice", 4_000);
    play("quiet", 800);
    await settle();
    expect(dictate).toHaveBeenCalledTimes(1);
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
    act(() => hook.result.current.stop());
    await settle();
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
    const hook = renderHook(() => useDictation({ onText: vi.fn(), onCommand: vi.fn() }));
    act(() => hook.result.current.start());
    act(() => hook.result.current.start());
    expect(gum).toHaveBeenCalledTimes(1);
    await act(async () => grant({ getTracks: () => [{ stop: stopTrack }] }));
    expect(hook.result.current.state).toBe("listening");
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
    const hook = renderHook(() => useDictation({ onText: vi.fn(), onCommand: vi.fn() }));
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
    const hook = renderHook(() => useDictation({ onText: vi.fn(), onCommand: vi.fn() }));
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

  it("does not count a spoken send down when there is nothing to send", async () => {
    dictate.mockResolvedValue("Send.");
    const onCommand = vi.fn();
    const hook = renderHook(() =>
      useDictation({ onText: vi.fn(), onCommand, canSend: () => false }),
    );
    await act(async () => {
      hook.result.current.start();
      await Promise.resolve();
    });
    play("quiet", 3_300);
    play("voice", 400);
    play("quiet", 800);
    await settle();
    expect(hook.result.current.pending).toBeNull();
  });

  it("lets no command from an earlier session act on a new one", async () => {
    let late: (t: string) => void = () => {};
    dictate.mockImplementationOnce(
      () =>
        new Promise((r) => {
          late = r;
        }),
    );
    const { hook, onCommand } = await listen();
    play("quiet", 3_300);
    play("voice", 400);
    play("quiet", 800);
    act(() => hook.result.current.stop());
    await act(async () => {
      hook.result.current.start();
      await Promise.resolve();
    });
    await act(async () => late("Pause."));
    await settle();
    expect(hook.result.current.state).toBe("listening");
    expect(onCommand).not.toHaveBeenCalled();
  });

  it("turns the mic off when the composer goes away", async () => {
    stopTrack.mockClear();
    const { hook } = await listen();
    hook.unmount();
    expect(stopTrack).toHaveBeenCalled();
  });
});
