import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { GrowbotFaceSeen, GrowbotVoiceHeard } from "../api/client";
import type { StartCamera } from "../faceCam";
import type { HeardClip, ListenTick, StartListen } from "../voiceLine";
import {
  FACE_HOLD_MS,
  GrowbotVoiceTest,
  LISTEN_MAX_MS,
  type Seen,
  VOICE_HOLD_MS,
  whosHere,
} from "./GrowbotVoiceTest";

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

const jeff = {
  id: "v-jeff",
  name: "Jeff",
  samples: 12,
  seconds: 40,
  created_at: "2026-12-01T00:00:00Z",
  last_heard_at: null,
};
const quorra = { ...jeff, id: "v-quorra", name: "Quorra" };
const tamsin = { ...jeff, id: "v-tamsin", name: "Tamsin" };

describe("GrowbotVoiceTest", () => {
  it("shows who is talking, live, as the voices take turns", async () => {
    const box = serve();
    const { m, listen } = fakeMic();
    render(<GrowbotVoiceTest listen={listen} voices={[jeff, quorra]} onClose={() => undefined} />);
    // One button starts it all; nothing is listed until it runs.
    expect(screen.queryByRole("list", { name: "Who's here" })).toBeNull();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start testing" })));
    expect(screen.getByRole("button", { name: "Stop" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Start testing" })).toBeNull();

    await say(m);
    await box.release();
    const list = screen.getByRole("list", { name: "Who's here" });
    expect(list.querySelector("li")?.textContent).toContain("Jeff");
    expect(list).toHaveTextContent("voice 0.72");
    expect(list).toHaveTextContent("heard");

    box.answers.push([200, heard({ name: null, guess: "a child", scores: [] })]);
    await say(m);
    await box.release();
    expect(list).toHaveTextContent("Someone new");
    expect(list).toHaveTextContent("maybe a child");
  });

  it("sends one clip at a time, and only the newest of those that waited", async () => {
    const box = serve();
    const { m, listen } = fakeMic();
    render(<GrowbotVoiceTest listen={listen} onClose={() => undefined} />);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start testing" })));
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
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start testing" })));
    box.answers.push([422, { detail: "too short" }], [404, { detail: "Not Found" }]);
    await say(m);
    await box.release();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(m.stopped).toBe(0);
    await say(m);
    await box.release();
    await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("Ops → Update"));
    expect(m.stopped).toBe(1);
    expect(screen.getByRole("button", { name: "Start testing" })).toBeTruthy();
  });

  it("never leaves the mic on: closed, lost, or left listening too long", async () => {
    vi.useFakeTimers();
    serve();
    const { m, listen } = fakeMic();
    const { unmount } = render(<GrowbotVoiceTest listen={listen} onClose={() => undefined} />);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start testing" })));
    await act(async () => vi.advanceTimersByTime(LISTEN_MAX_MS));
    expect(m.stopped).toBe(1);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start testing" })));
    act(() => m.onLost?.());
    expect(screen.getByRole("alert").textContent).toContain("microphone stopped");
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start testing" })));
    unmount();
    expect(m.stopped).toBe(3);
  });

  it("drops an answer that comes back after the listen it was for has stopped", async () => {
    const box = serve();
    const { m, listen } = fakeMic();
    render(<GrowbotVoiceTest listen={listen} onClose={() => undefined} />);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start testing" })));
    box.answers.push([503, { detail: "down" }]);
    await say(m);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Stop" })));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start testing" })));
    await box.release();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("button", { name: "Stop" })).toBeTruthy();
  });

  it("says so when the mic is refused", async () => {
    serve();
    const listen: StartListen = () => Promise.reject(new Error("denied"));
    render(<GrowbotVoiceTest listen={listen} onClose={() => undefined} />);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start testing" })));
    expect(screen.getByRole("alert").textContent).toContain("Microphone blocked");
  });
});

// -- the camera (FACE_ID_PLAN F1b) ------------------------------------------------------------

function face(over: Partial<GrowbotFaceSeen> = {}): GrowbotFaceSeen {
  return {
    box: [100, 50, 300, 250],
    name: "Jeff",
    maybe: null,
    scores: [
      { name: "Jeff", score: 0.68 },
      { name: "Quorra", score: 0.12 },
    ],
    ...over,
  };
}

describe("whosHere", () => {
  const at = 10_000;
  it("marks each person seen, heard, both, a maybe, or away, those here first", () => {
    const seen: Seen = {
      faces: [
        face(),
        face({ name: null, maybe: "Quorra", scores: [{ name: "Quorra", score: 0.31 }] }),
        face({ name: null, scores: [] }),
      ],
      width: 640,
      height: 480,
      at,
    };
    const voice = { ...heard(), at, n: 1 };
    const got = whosHere([tamsin, quorra, jeff], seen, voice, at + 1000);
    expect(got.people.map((r) => [r.name, r.status])).toEqual([
      ["Jeff", "seen + heard"],
      ["Quorra", "maybe seen"],
      ["Tamsin", "not here"],
    ]);
    expect(got.people[0]?.face).toEqual({ maybe: false, score: 0.68 });
    expect(got.people[0]?.heard).toBe(0.72);
    expect(got.stranger).toEqual({ faces: 1, voice: null });
  });

  it("lets a face fade sooner than a voice, and names a voice it doesn't know", () => {
    const seen: Seen = { faces: [face()], width: 640, height: 480, at };
    const stranger = { ...heard({ name: null, guess: "a child" }), at, n: 1 };
    const later = whosHere([jeff], seen, stranger, at + FACE_HOLD_MS + 1);
    expect(later.people[0]?.status).toBe("not here");
    expect(later.stranger).toEqual({ faces: 0, voice: "a child" });
    expect(whosHere([jeff], seen, stranger, at + VOICE_HOLD_MS + 1).stranger).toBeNull();
    const voice = { ...heard(), at, n: 1 };
    expect(whosHere([jeff], null, voice, at + 100).people[0]?.status).toBe("heard");
  });
});

/** A camera the test drives: every grab is a 640 x 480 frame; `lost` ends it. */
function fakeCamera() {
  const c = { grabs: 0, stopped: 0, facing: [] as string[], lost: null as (() => void) | null };
  const camera: StartCamera = async (facing, onLost) => {
    c.facing.push(facing);
    c.lost = onLost;
    return {
      stream: null,
      grab: async () => {
        c.grabs++;
        return { jpeg: new Blob(["jpeg"], { type: "image/jpeg" }), width: 640, height: 480 };
      },
      stop: () => void c.stopped++,
    };
  };
  return { c, camera };
}

function serveFaces(answer: () => [number, unknown]) {
  let posts = 0;
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    expect(String(input)).toBe("/api/growbot/faces/identify");
    expect(init?.method).toBe("POST");
    posts++;
    const [status, body] = answer();
    return new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    });
  });
  return { posts: () => posts };
}

describe("the camera", () => {
  it("starts and stops with the mic, on one button", async () => {
    serveFaces(() => [200, { faces: [] }]);
    const { c, camera } = fakeCamera();
    const { m, listen } = fakeMic();
    render(<GrowbotVoiceTest camera={camera} listen={listen} onClose={() => undefined} />);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start testing" })));
    expect(c.facing).toEqual(["user"]);
    expect(m.onClip).not.toBeNull();
    expect(screen.getByLabelText("Camera")).toBeTruthy();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Stop" })));
    expect([c.stopped, m.stopped]).toEqual([1, 1]);
    expect(screen.getByRole("button", { name: "Start testing" })).toBeTruthy();
  });

  it("shows it has started while the camera and mic are still opening", async () => {
    const never: StartCamera = () => new Promise(() => undefined);
    const listen: StartListen = () => new Promise(() => undefined);
    render(<GrowbotVoiceTest camera={never} listen={listen} onClose={() => undefined} />);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start testing" })));
    expect(screen.getByText("Starting…")).toBeTruthy();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Stop" })));
    expect(screen.getByRole("button", { name: "Start testing" })).toBeTruthy();
  });

  it("keeps listening when the camera is refused", async () => {
    serve();
    const { m, listen } = fakeMic();
    const blocked: StartCamera = async () => {
      throw new Error("NotAllowedError");
    };
    render(<GrowbotVoiceTest camera={blocked} listen={listen} onClose={() => undefined} />);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start testing" })));
    expect(screen.getByRole("alert")).toHaveTextContent("Camera blocked");
    expect(screen.getByText("Listening — talk, or take turns")).toBeTruthy();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Stop" })));
    expect(m.stopped).toBe(1);
  });

  it("says so when the camera gives no picture, rather than showing nobody", async () => {
    const box = serveFaces(() => [200, { faces: [] }]);
    const camera: StartCamera = async () => ({
      stream: null,
      grab: async () => null,
      stop: () => {},
    });
    render(<GrowbotVoiceTest camera={camera} frameGapMs={5} onClose={() => undefined} />);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start testing" })));
    expect(await screen.findByRole("alert")).toHaveTextContent("isn't giving a picture");
    expect(box.posts()).toBe(0);
  });

  it("sends frames on its own, boxes each face and lists who's here", async () => {
    const box = serveFaces(() => [
      200,
      { faces: [face(), face({ box: [400, 60, 500, 160], name: null, maybe: "Quorra" })] },
    ]);
    const { c, camera } = fakeCamera();
    const { unmount } = render(
      <GrowbotVoiceTest
        camera={camera}
        voices={[jeff, quorra, tamsin]}
        frameGapMs={20}
        onClose={() => undefined}
      />,
    );
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start testing" })));
    // No tap per picture: frame after frame goes by itself.
    await waitFor(() => expect(box.posts()).toBeGreaterThanOrEqual(3));
    const list = screen.getByRole("list", { name: "Who's here" });
    expect(list).toHaveTextContent("Jeff");
    expect(list).toHaveTextContent("seen");
    expect(list).toHaveTextContent("face 0.68");
    expect(list).toHaveTextContent("maybe seen");
    expect(list).toHaveTextContent("not here");
    const tags = [...document.querySelectorAll(".gb-vo-fbox")].map((b) => [
      b.className,
      b.textContent,
    ]);
    expect(tags).toEqual([
      ["gb-vo-fbox known", "Jeff"],
      ["gb-vo-fbox maybe", "Quorra?"],
    ]);
    // The box is its corners; the front camera is a mirror, so its boxes are too: a face from
    // 100 to 300 px is drawn from 340.
    const first = document.querySelector<HTMLElement>(".gb-vo-fbox");
    expect(first?.style.left).toBe(`${(100 * 340) / 640}%`);
    expect(first?.style.width).toBe(`${(100 * 200) / 640}%`);
    expect(first?.style.height).toBe(`${(100 * 200) / 480}%`);
    await act(async () =>
      fireEvent.click(screen.getByRole("button", { name: "Use the back camera" })),
    );
    expect(c.facing).toEqual(["user", "environment"]);
    expect(c.stopped).toBe(1);
    unmount();
    expect(c.stopped).toBe(2);
    const sent = box.posts();
    await new Promise((r) => setTimeout(r, 60));
    expect(box.posts()).toBe(sent);
  });

  it("lets a failed frame pass, and stops after a few in a row", async () => {
    let n = 0;
    const box = serveFaces(() =>
      n++ === 0
        ? [503, { detail: "The box can't read faces right now." }]
        : [200, { faces: [face()] }],
    );
    const { camera } = fakeCamera();
    const { unmount } = render(
      <GrowbotVoiceTest
        camera={camera}
        voices={[jeff]}
        frameGapMs={10}
        onClose={() => undefined}
      />,
    );
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start testing" })));
    await waitFor(() => expect(box.posts()).toBeGreaterThanOrEqual(3));
    expect(screen.getByRole("list", { name: "Who's here" })).toHaveTextContent("seen");
    unmount();
    serveFaces(() => [503, { detail: "The box can't read faces right now." }]);
    render(<GrowbotVoiceTest camera={camera} frameGapMs={10} onClose={() => undefined} />);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start testing" })));
    expect(await screen.findByRole("alert")).toHaveTextContent("can't read faces right now");
    expect(screen.getByRole("button", { name: "Start testing" })).toBeTruthy();
  });

  it("turns off with the box's words on an older box, and when the camera is lost", async () => {
    serveFaces(() => [404, { detail: "Not Found" }]);
    const { c, camera } = fakeCamera();
    render(<GrowbotVoiceTest camera={camera} voices={[jeff]} onClose={() => undefined} />);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start testing" })));
    expect(await screen.findByRole("alert")).toHaveTextContent("can't test faces yet");
    expect(screen.getByRole("button", { name: "Start testing" })).toBeTruthy();
    expect(c.stopped).toBe(1);
    serveFaces(() => [200, { faces: [] }]);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start testing" })));
    await act(async () => c.lost?.());
    expect(screen.getByRole("alert")).toHaveTextContent("The camera stopped");
  });

  it("says so when the camera is blocked, and goes off by itself in time", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    serveFaces(() => [200, { faces: [] }]);
    const blocked: StartCamera = async () => {
      throw new Error("NotAllowedError");
    };
    const { unmount } = render(<GrowbotVoiceTest camera={blocked} onClose={() => undefined} />);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start testing" })));
    expect(screen.getByRole("alert")).toHaveTextContent("Camera blocked");
    unmount();
    const { c, camera } = fakeCamera();
    render(<GrowbotVoiceTest camera={camera} onClose={() => undefined} />);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Start testing" })));
    await act(async () => vi.advanceTimersByTime(LISTEN_MAX_MS + 10));
    expect(c.stopped).toBe(1);
    expect(screen.getByRole("button", { name: "Start testing" })).toBeTruthy();
  });
});
