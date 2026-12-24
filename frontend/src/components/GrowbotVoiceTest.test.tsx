import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { GrowbotVoiceHeard } from "../api/client";
import type { HeardClip, ListenTick, StartListen } from "../voiceLine";
import { GrowbotVoiceTest, LISTEN_MAX_MS, heardWords } from "./GrowbotVoiceTest";

// Test recognition: the mic listens until stopped, each clip goes to the box one at a time, and
// the sheet shows whose voice it is now, live, as people take turns.

const clip = (): HeardClip => ({ wav: new Blob(["RIFF"], { type: "audio/wav" }), speech: 3 });

function heard(over: Partial<GrowbotVoiceHeard> = {}): GrowbotVoiceHeard {
  return {
    name: "Jeff",
    known: true,
    guess: "a man",
    seconds: 3,
    scores: [
      { name: "Jeff", score: 0.72 },
      { name: "Quorra", score: 0.2 },
    ],
    ...over,
  };
}

/** A mic the test drives: `say` hands up a clip, `stopped` counts releases. */
function fakeMic() {
  const m = {
    onClip: null as ((c: HeardClip) => void) | null,
    onTick: null as ListenTick | null,
    onLost: null as (() => void) | null,
    stopped: 0,
  };
  const listen: StartListen = async (onTick, onClip, onLost) => {
    m.onTick = onTick;
    m.onClip = onClip;
    m.onLost = onLost;
    return { stop: () => void m.stopped++ };
  };
  return { m, listen };
}

/** The box: answers each identify POST from `answers`, in order, when `release` is called. */
function serve() {
  const answers: Array<[number, unknown]> = [];
  const pending: Array<() => void> = [];
  let posts = 0;
  const json = (b: unknown, status: number) =>
    new Response(JSON.stringify(b), { status, headers: { "Content-Type": "application/json" } });
  vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => {
    expect(String(input)).toBe("/api/growbot/voices/identify");
    expect(init?.method).toBe("POST");
    posts++;
    const [status, body] = answers.shift() ?? [200, heard()];
    return new Promise<Response>((resolve) => pending.push(() => resolve(json(body, status))));
  });
  return {
    answers,
    posts: () => posts,
    release: async () => {
      await act(async () => {
        pending.shift()?.();
        for (let i = 0; i < 5; i++) await new Promise((r) => setTimeout(r, 0));
      });
    },
  };
}

/** Hand up clips and let the sheet's requests reach the box. */
async function say(m: { onClip: ((c: HeardClip) => void) | null }, n = 1) {
  await act(async () => {
    for (let i = 0; i < n; i++) m.onClip?.(clip());
    await new Promise((r) => setTimeout(r, 0));
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("heardWords", () => {
  it("names a known voice, and guesses for one it doesn't know", () => {
    expect(heardWords(heard())).toEqual({ who: "Jeff", sub: "a voice it knows" });
    expect(heardWords(heard({ name: null, guess: "a child" }))).toEqual({
      who: "Someone it doesn't know",
      sub: "maybe a child",
    });
    expect(heardWords(heard({ name: null, known: false, guess: "" })).who).toBe(
      "No voices taught yet",
    );
  });
});

describe("GrowbotVoiceTest", () => {
  it("shows who is talking, live, as the voices take turns", async () => {
    const box = serve();
    const { m, listen } = fakeMic();
    render(<GrowbotVoiceTest listen={listen} onClose={() => undefined} />);
    expect(screen.getByText("Nobody yet")).toBeTruthy();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start listening" })));
    expect(screen.getByRole("button", { name: "Stop listening" })).toBeTruthy();

    await say(m);
    await box.release();
    expect(screen.getByRole("status").textContent).toContain("Jeff");
    expect(screen.getByText("0.72")).toBeTruthy();

    box.answers.push([200, heard({ name: null, guess: "a child", scores: [] })]);
    await say(m);
    await box.release();
    expect(screen.getByRole("status").textContent).toContain("Someone it doesn't know");
    expect(screen.getByRole("status").textContent).toContain("maybe a child");
    // The answer before it moves down to "just before".
    expect(screen.getByText("Just before")).toBeTruthy();
  });

  it("sends one clip at a time, and only the newest of those that waited", async () => {
    const box = serve();
    const { m, listen } = fakeMic();
    render(<GrowbotVoiceTest listen={listen} onClose={() => undefined} />);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start listening" })));
    await say(m, 3);
    expect(box.posts()).toBe(1);
    await box.release();
    expect(box.posts()).toBe(2);
    await box.release();
    expect(box.posts()).toBe(2);
  });

  it("lets a clip too short to know pass, and stops on an older box", async () => {
    const box = serve();
    const { m, listen } = fakeMic();
    render(<GrowbotVoiceTest listen={listen} onClose={() => undefined} />);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start listening" })));
    box.answers.push([422, { detail: "too short" }], [404, { detail: "Not Found" }]);
    await say(m);
    await box.release();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(m.stopped).toBe(0);
    await say(m);
    await box.release();
    await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("Ops → Update"));
    expect(m.stopped).toBe(1);
    expect(screen.getByRole("button", { name: "Start listening" })).toBeTruthy();
  });

  it("never leaves the mic on: closed, lost, or left listening too long", async () => {
    vi.useFakeTimers();
    serve();
    const { m, listen } = fakeMic();
    const { unmount } = render(<GrowbotVoiceTest listen={listen} onClose={() => undefined} />);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start listening" })));
    await act(async () => vi.advanceTimersByTime(LISTEN_MAX_MS));
    expect(m.stopped).toBe(1);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start listening" })));
    act(() => m.onLost?.());
    expect(screen.getByRole("alert").textContent).toContain("microphone stopped");
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start listening" })));
    unmount();
    expect(m.stopped).toBe(3);
  });

  it("drops an answer that comes back after the listen it was for has stopped", async () => {
    const box = serve();
    const { m, listen } = fakeMic();
    render(<GrowbotVoiceTest listen={listen} onClose={() => undefined} />);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start listening" })));
    box.answers.push([503, { detail: "down" }]);
    await say(m);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Stop listening" })));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start listening" })));
    await box.release();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("button", { name: "Stop listening" })).toBeTruthy();
  });

  it("says so when the mic is refused", async () => {
    serve();
    const listen: StartListen = () => Promise.reject(new Error("denied"));
    render(<GrowbotVoiceTest listen={listen} onClose={() => undefined} />);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start listening" })));
    expect(screen.getByRole("alert").textContent).toContain("Microphone blocked");
  });
});
