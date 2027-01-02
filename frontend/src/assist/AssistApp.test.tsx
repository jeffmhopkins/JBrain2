import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ChatEvent } from "../agent/types";
import { ApiError, api } from "../api/client";
import {
  AssistApp,
  QUOTE_URL,
  SCREEN_HOLD_MS,
  SETUP_URL,
  SHOT_HOLD_MS,
  SHOT_REASON,
  SHOT_URL,
  barHeight,
  screenCorner,
  withQuote,
} from "./AssistApp";

vi.mock("../api/client", () => ({
  ApiError: class ApiError extends Error {
    constructor(
      readonly status: number,
      message: string,
    ) {
      super(message);
    }
  },
  api: {
    createSession: vi.fn(async () => ({ id: "s1", agent: "jerv" })),
    uploadChatAttachment: vi.fn(async () => ({ id: "a1" })),
    chat: vi.fn(),
    cancelChatRun: vi.fn(async () => {}),
    sessionLiveRun: vi.fn(async () => ({ runId: "r7" })),
    dictate: vi.fn(),
    createNote: vi.fn(async () => ({ id: "n1" })),
    uploadAttachment: vi.fn(async () => ({ id: "na1" })),
  },
}));

// The viewfinder's camera: a still on demand, or none when `blank`.
const cam = { blank: false, stop: vi.fn(), fail: false };
vi.mock("../faceCam", () => ({
  startCamera: vi.fn(async () => {
    if (cam.fail) throw new Error("blocked");
    return {
      stream: null,
      stop: cam.stop,
      grab: async () =>
        cam.blank
          ? null
          : { jpeg: new Blob(["still"], { type: "image/jpeg" }), width: 4, height: 3 },
    };
  }),
}));

async function* reply(...events: ChatEvent[]): AsyncGenerator<ChatEvent> {
  for (const e of events) yield e;
}

const shotBytes = new Blob(["jpeg"], { type: "image/jpeg" });

function serveShot(ok: boolean, why?: string) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      if (url === QUOTE_URL) return new Response("", { status: 404 });
      expect(url).toBe(SHOT_URL);
      return ok
        ? new Response(shotBytes, { status: 200, headers: { "content-type": "image/jpeg" } })
        : new Response("", { status: 404, headers: why ? { [SHOT_REASON]: why } : {} });
    }),
  );
}

const composer = () => screen.getByLabelText("Composer") as HTMLTextAreaElement;
const type = (value: string) => fireEvent.change(composer(), { target: { value } });
const send = () => act(async () => fireEvent.click(screen.getByRole("button", { name: "Send" })));
// The screen goes only when a tap above the box attaches it.
const staged = async () => {
  fireEvent.click(await screen.findByRole("button", { name: "Attach the screen" }));
  return screen.findByRole("button", { name: "Remove screen.jpg" });
};

beforeEach(() => {
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      disconnect() {}
    },
  );
  vi.stubGlobal(
    "URL",
    Object.assign(URL, { createObjectURL: vi.fn(() => "blob:x"), revokeObjectURL: vi.fn() }),
  );
  vi.mocked(api.chat).mockImplementation(() =>
    reply(
      { type: "run", run_id: "r1" },
      { type: "text_delta", text: "Reminder set for " },
      { type: "text_delta", text: "Wed 7 PM." },
      { type: "session_titled", title: "Winter concert" },
      { type: "done", stop_reason: "end" },
    ),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  window.__jbrainAssist = undefined;
});

describe("AssistApp", () => {
  it("stages the screen in the app's own box and sends it with the turn", async () => {
    serveShot(true);
    const open = vi.fn();
    window.__jbrainAssist = { open, close: vi.fn(), settings: vi.fn() };
    render(<AssistApp />);
    await staged();
    expect(screen.getByRole("button", { name: "Mark up screen.jpg" })).toBeInTheDocument();
    // The box opens on Research with all three tabs, and the mic is off.
    for (const tab of ["Entry", "Research", "Brain"]) {
      expect(screen.getByRole("tab", { name: tab })).toBeInTheDocument();
    }
    expect(screen.queryByRole("button", { name: "Pause listening" })).not.toBeInTheDocument();
    type("Remind me about this");
    await send();
    await screen.findByText(/Wed 7 PM/);
    expect(api.createSession).toHaveBeenCalledWith({
      domain_scopes: [],
      agent: "jerv",
      from_assistant: true,
    });
    expect(vi.mocked(api.uploadChatAttachment).mock.calls[0]?.[0]).toBe("s1");
    expect(api.chat).toHaveBeenCalledWith(
      { session_id: "s1", message: "Remind me about this", attachment_ids: ["a1"] },
      expect.any(AbortSignal),
    );
    expect(screen.queryByRole("button", { name: "Remove screen.jpg" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Open in JBrain" }));
    expect(open).toHaveBeenCalledWith("s1");
  });

  it("sends no picture once the owner drops the screen, and follows up in the same chat", async () => {
    serveShot(true);
    render(<AssistApp />);
    fireEvent.click(await staged());
    type("Weather?");
    await send();
    await screen.findByText(/Wed 7 PM/);
    type("And?");
    await send();
    await waitFor(() => expect(api.chat).toHaveBeenCalledTimes(2));
    expect(api.createSession).toHaveBeenCalledTimes(1);
    expect(api.uploadChatAttachment).not.toHaveBeenCalled();
  });

  it("clears the answer on a sideways swipe, and the next question starts a new chat", async () => {
    serveShot(false);
    const { container } = render(<AssistApp />);
    type("Weather?");
    await send();
    await screen.findByText(/Wed 7 PM/);
    const card = container.querySelector(".assist-card") as HTMLElement;
    const swipe = (x: number, y: number) => {
      fireEvent.pointerDown(card, { pointerId: 1, clientX: 100, clientY: 100 });
      fireEvent.pointerMove(card, { pointerId: 1, clientX: 100 + x / 2, clientY: 100 + y / 2 });
      fireEvent.pointerMove(card, { pointerId: 1, clientX: 100 + x, clientY: 100 + y });
      fireEvent.pointerUp(card, { pointerId: 1, clientX: 100 + x, clientY: 100 + y });
    };
    vi.spyOn(card, "offsetWidth", "get").mockReturnValue(400);
    // Up and down is the card's own scroll, and a short slow nudge springs back.
    swipe(10, 200);
    swipe(30, 2);
    await act(() => new Promise((r) => setTimeout(r, 250)));
    expect(screen.getByText(/Wed 7 PM/)).toBeInTheDocument();
    expect(card.style.transform).toBe("");
    swipe(-200, 12);
    await waitFor(() => expect(screen.queryByText(/Wed 7 PM/)).not.toBeInTheDocument());
    expect(container.querySelector(".assist-card")).toBeNull();
    type("Is it Tuesday?");
    await send();
    await screen.findByText(/Wed 7 PM/);
    expect(api.createSession).toHaveBeenCalledTimes(2);
    expect(vi.mocked(api.chat).mock.calls[1]?.[0]).toEqual({
      session_id: "s1",
      message: "Is it Tuesday?",
    });
  });

  it("throws the card on a quick flick, however short", async () => {
    serveShot(false);
    const { container } = render(<AssistApp />);
    type("Weather?");
    await send();
    await screen.findByText(/Wed 7 PM/);
    const card = container.querySelector(".assist-card") as HTMLElement;
    vi.spyOn(card, "offsetWidth", "get").mockReturnValue(400);
    fireEvent.pointerDown(card, { pointerId: 1, clientX: 100, clientY: 100 });
    fireEvent.pointerMove(card, { pointerId: 1, clientX: 130, clientY: 100 });
    fireEvent.pointerMove(card, { pointerId: 1, clientX: 160, clientY: 100 });
    fireEvent.pointerUp(card, { pointerId: 1, clientX: 160, clientY: 100 });
    await waitFor(() => expect(screen.queryByText(/Wed 7 PM/)).not.toBeInTheDocument());
  });

  it("starts the new chat with a question sent while the card slides off, and keeps its answer", async () => {
    serveShot(false);
    const { container } = render(<AssistApp />);
    type("Weather?");
    await send();
    await screen.findByText(/Wed 7 PM/);
    const card = container.querySelector(".assist-card") as HTMLElement;
    fireEvent.pointerDown(card, { pointerId: 1, clientX: 300, clientY: 100 });
    fireEvent.pointerMove(card, { pointerId: 1, clientX: 200, clientY: 100 });
    fireEvent.pointerMove(card, { pointerId: 1, clientX: 50, clientY: 100 });
    fireEvent.pointerUp(card, { pointerId: 1, clientX: 50, clientY: 100 });
    type("Quick one");
    await send();
    await act(() => new Promise((r) => setTimeout(r, 250)));
    expect(api.createSession).toHaveBeenCalledTimes(2);
    expect(screen.getByText("Quick one")).toBeInTheDocument();
    expect(screen.queryByText("Weather?")).not.toBeInTheDocument();
    expect(screen.getByText(/Wed 7 PM/)).toBeInTheDocument();
  });

  it("springs a turn still being written back rather than clearing it", async () => {
    serveShot(false);
    let finish: () => void = () => undefined;
    vi.mocked(api.chat).mockImplementation(async function* () {
      yield { type: "run", run_id: "r1" } as ChatEvent;
      yield { type: "text_delta", text: "Halfway" } as ChatEvent;
      await new Promise<void>((r) => {
        finish = r;
      });
      yield { type: "done", stop_reason: "end" } as ChatEvent;
    });
    const { container } = render(<AssistApp />);
    type("Long one");
    await send();
    await screen.findByText(/Halfway/);
    const card = container.querySelector(".assist-card") as HTMLElement;
    fireEvent.pointerDown(card, { pointerId: 1, clientX: 100, clientY: 100 });
    fireEvent.pointerMove(card, { pointerId: 1, clientX: 200, clientY: 100 });
    fireEvent.pointerMove(card, { pointerId: 1, clientX: 340, clientY: 100 });
    fireEvent.pointerUp(card, { pointerId: 1, clientX: 340, clientY: 100 });
    await act(() => new Promise((r) => setTimeout(r, 250)));
    expect(screen.getByText(/Halfway/)).toBeInTheDocument();
    expect(card.style.transform).toBe("");
    await act(async () => finish());
  });

  it("asks the Brain in a Curator chat of its own", async () => {
    serveShot(false);
    render(<AssistApp />);
    fireEvent.click(screen.getByRole("tab", { name: "Brain" }));
    type("What did I note about the furnace?");
    await send();
    await screen.findByText(/Wed 7 PM/);
    expect(api.createSession).toHaveBeenCalledWith({
      domain_scopes: ["general", "health", "finance", "location"],
      agent: "curator",
      from_assistant: true,
    });
  });

  it("saves an Entry as a note, the screen attached", async () => {
    serveShot(true);
    render(<AssistApp />);
    await staged();
    fireEvent.click(screen.getByRole("tab", { name: "Entry" }));
    type("Parking spot B4");
    await send();
    await screen.findByText("Saved to your notes.");
    expect(api.createNote).toHaveBeenCalledWith(
      expect.objectContaining({ body: "Parking spot B4", domain: "general" }),
    );
    expect(vi.mocked(api.uploadAttachment).mock.calls[0]?.[2]).toBe("screen.jpg");
    expect(api.createSession).not.toHaveBeenCalled();
  });

  it("knows the screen handed back by a refused Entry, so the next tap takes it out", async () => {
    serveShot(true);
    vi.mocked(api.createNote).mockRejectedValueOnce(new ApiError(422, "no"));
    render(<AssistApp />);
    await staged();
    fireEvent.click(screen.getByRole("tab", { name: "Entry" }));
    type("Parking spot B4");
    await send();
    expect(await screen.findByRole("button", { name: "Remove screen.jpg" })).toBeInTheDocument();
    const above = screen.getByRole("button", { name: "Remove the screen" });
    fireEvent.click(above);
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Remove screen.jpg" })).not.toBeInTheDocument(),
    );
  });

  it("queues an Entry the box can't be reached for, for the app to send", async () => {
    serveShot(false);
    vi.mocked(api.createNote).mockRejectedValueOnce(new TypeError("offline"));
    render(<AssistApp />);
    fireEvent.click(screen.getByRole("tab", { name: "Entry" }));
    type("Buy milk");
    await send();
    await screen.findByText(/JBrain sends it when it’s next open/);
  });

  it("hands an Entry the box refused back to the box", async () => {
    serveShot(false);
    vi.mocked(api.createNote).mockRejectedValueOnce(new ApiError(422, "no"));
    render(<AssistApp />);
    fireEvent.click(screen.getByRole("tab", { name: "Entry" }));
    type("Buy milk");
    await send();
    await screen.findByText(/Couldn’t save the note/);
    await waitFor(() => expect(composer()).toHaveValue("Buy milk"));
  });

  it("keeps the jerv chat across an Entry, and Brain starts its own", async () => {
    serveShot(false);
    render(<AssistApp />);
    type("Hi");
    await send();
    await screen.findByText(/Wed 7 PM/);
    fireEvent.click(screen.getByRole("tab", { name: "Entry" }));
    fireEvent.click(screen.getByRole("tab", { name: "Research" }));
    expect(screen.getByText(/Wed 7 PM/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Brain" }));
    expect(screen.queryByText(/Wed 7 PM/)).not.toBeInTheDocument();
  });

  it("stays on the tab whose answer is still coming", async () => {
    serveShot(false);
    vi.mocked(api.chat).mockImplementationOnce(async function* () {
      await new Promise<void>(() => undefined);
      yield* [];
    });
    render(<AssistApp />);
    type("Long one");
    await send();
    await screen.findByRole("button", { name: "Stop generating" });
    fireEvent.click(screen.getByRole("tab", { name: "Brain" }));
    expect(screen.getByRole("tab", { name: "Research" })).toHaveAttribute("aria-selected", "true");
  });

  it("asks about what the camera sees: Send takes the still and goes with it", async () => {
    serveShot(false);
    render(<AssistApp />);
    fireEvent.click(screen.getByRole("button", { name: "Camera" }));
    expect(await screen.findByRole("region", { name: "Camera" })).toBeInTheDocument();
    await act(async () => undefined);
    type("What is this?");
    await send();
    await screen.findByText(/Wed 7 PM/);
    const sent = vi.mocked(api.uploadChatAttachment).mock.calls.map((c) => (c[1] as File).name);
    expect(sent).toEqual(["camera.jpg"]);
    expect(screen.queryByRole("region", { name: "Camera" })).not.toBeInTheDocument();
    expect(cam.stop).toHaveBeenCalled();
  });

  it("takes the screenshot out of the box once the owner turns to the camera", async () => {
    serveShot(true);
    render(<AssistApp />);
    await staged();
    fireEvent.click(screen.getByRole("button", { name: "Camera" }));
    await screen.findByRole("region", { name: "Camera" });
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Remove screen.jpg" })).not.toBeInTheDocument(),
    );
    type("And this?");
    await send();
    await screen.findByText(/Wed 7 PM/);
    const sent = vi.mocked(api.uploadChatAttachment).mock.calls.map((c) => (c[1] as File).name);
    expect(sent).toEqual(["camera.jpg"]);
  });

  it("hands the still back with the words when the send never reached the box", async () => {
    serveShot(false);
    vi.mocked(api.createSession).mockRejectedValueOnce(new Error("down"));
    render(<AssistApp />);
    fireEvent.click(screen.getByRole("button", { name: "Camera" }));
    await screen.findByRole("region", { name: "Camera" });
    await act(async () => undefined);
    type("What is this?");
    await send();
    await screen.findByText(/Couldn’t reach the box/);
    expect(await screen.findByRole("button", { name: "Remove camera.jpg" })).toBeInTheDocument();
    await waitFor(() => expect(composer()).toHaveValue("What is this?"));
  });

  it("stages the shutter's still in the box, to ask about after", async () => {
    serveShot(false);
    render(<AssistApp />);
    fireEvent.click(screen.getByRole("button", { name: "Camera" }));
    await screen.findByRole("region", { name: "Camera" });
    await act(async () => undefined);
    await act(async () =>
      fireEvent.click(screen.getByRole("button", { name: "Take the picture" })),
    );
    expect(await screen.findByRole("button", { name: "Remove camera.jpg" })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Camera" })).not.toBeInTheDocument();
  });

  it("keeps the words when the camera has no picture yet", async () => {
    serveShot(false);
    cam.blank = true;
    render(<AssistApp />);
    fireEvent.click(screen.getByRole("button", { name: "Camera" }));
    await screen.findByRole("region", { name: "Camera" });
    await act(async () => undefined);
    type("What is this?");
    await send();
    await screen.findByText(/no picture yet/);
    await waitFor(() => expect(composer()).toHaveValue("What is this?"));
    expect(api.chat).not.toHaveBeenCalled();
    cam.blank = false;
  });

  it("says so when the camera won't open, and back closes the viewfinder", async () => {
    serveShot(false);
    cam.fail = true;
    render(<AssistApp />);
    fireEvent.click(screen.getByRole("button", { name: "Camera" }));
    await screen.findByText("Couldn’t open the camera.");
    expect(screen.queryByRole("region", { name: "Camera" })).not.toBeInTheDocument();
    cam.fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Camera" }));
    await screen.findByRole("region", { name: "Camera" });
    fireEvent.click(screen.getByRole("button", { name: "Close camera" }));
    expect(screen.queryByRole("region", { name: "Camera" })).not.toBeInTheDocument();
  });

  it("offers the screenshot switch when only it can get the screen, and opens it", async () => {
    const fetched = vi.fn(async (url: string) =>
      url === SHOT_URL
        ? new Response("", { status: 404, headers: { [SHOT_REASON]: "setup" } })
        : new Response(null, { status: 204 }),
    );
    vi.stubGlobal("fetch", fetched);
    render(<AssistApp />);
    const turnOn = await screen.findByRole("button", { name: "Turn on screenshots" });
    expect(composer().placeholder).toBe("No screenshot yet. Ask anyway…");
    await act(async () => fireEvent.click(turnOn));
    expect(fetched).toHaveBeenCalledWith(SETUP_URL, {
      cache: "no-store",
      headers: { "X-Assist-Setup": "1" },
    });
  });

  const serveQuote = (quote: object) =>
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) =>
        url === QUOTE_URL
          ? new Response(JSON.stringify(quote), { status: 200 })
          : new Response("", { status: 404, headers: { [SHOT_REASON]: "late" } }),
      ),
    );

  it("opens on jerv with text picked in another app quoted, and asks with it", async () => {
    serveQuote({ text: "free-return trajectory", from: "Chrome", kind: "picked" });
    render(<AssistApp />);
    await screen.findByText("free-return trajectory");
    expect(screen.getByText("from Chrome")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Research" })).toBeInTheDocument();
    expect(composer().placeholder).toBe("Ask about this…");
    type("How does that work?");
    await send();
    await screen.findByText(/Wed 7 PM/);
    expect(api.chat).toHaveBeenCalledWith(
      { session_id: "s1", message: "> free-return trajectory\n\nHow does that work?" },
      expect.any(AbortSignal),
    );
    expect(screen.queryByText("free-return trajectory")).not.toBeInTheDocument();
  });

  it("offers what was just copied, and quotes it only once tapped", async () => {
    serveQuote({ text: "copied words", from: "", kind: "copied" });
    render(<AssistApp />);
    const use = await screen.findByRole("button", { name: "Use copied text" });
    expect(screen.queryByText("copied words")).not.toBeInTheDocument();
    fireEvent.click(use);
    expect(screen.getByText("copied words")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Remove the quote" }));
    expect(screen.queryByText("copied words")).not.toBeInTheDocument();
  });

  it("quotes every line of a quote", () => {
    expect(withQuote("a\nb", "why?")).toBe("> a\n> b\n\nwhy?");
    expect(withQuote(null, "why?")).toBe("why?");
    // No line break steps outside the quote.
    expect(withQuote("a\rb\u2028c", "why?")).toBe("> a\n> b\n> c\n\nwhy?");
  });

  it("reads the system bars' heights the app reports", () => {
    window.history.replaceState(null, "", "/assist?top=24&bottom=16");
    expect(barHeight("top")).toBe(24);
    expect(barHeight("bottom")).toBe(16);
    window.history.replaceState(null, "", "/assist?top=oops");
    expect(barHeight("top")).toBe(0);
    window.history.replaceState(null, "", "/assist");
    expect(barHeight("bottom")).toBe(0);
  });

  it("rounds the edge glow to the screen's own corners", () => {
    const height = vi.spyOn(window.screen, "height", "get").mockReturnValue(915);
    try {
      window.history.replaceState(null, "", "/assist?top=24&bottom=16&corner=48");
      expect(screenCorner()).toBe(48);
      render(<AssistApp />);
      expect(document.documentElement.style.getPropertyValue("--assist-corner")).toBe("48px");
      // The frame keeps the screen's height, so the keyboard never pulls its corners up.
      expect(document.documentElement.style.getPropertyValue("--assist-screen-h")).toBe("915px");
      height.mockReturnValue(412);
      act(() => {
        window.dispatchEvent(new Event("resize"));
      });
      expect(document.documentElement.style.getPropertyValue("--assist-screen-h")).toBe("412px");
      window.history.replaceState(null, "", "/assist?corner=999");
      expect(screenCorner()).toBe(0);
    } finally {
      window.history.replaceState(null, "", "/assist");
      document.documentElement.style.removeProperty("--assist-corner");
      document.documentElement.style.removeProperty("--assist-screen-h");
      height.mockRestore();
    }
  });

  // The 400 ms cap is held off (its timer alone is swallowed; the queries still poll), so what
  // settles the page here is the picture, never the clock.
  const heldShot = async () => {
    const real = window.setTimeout;
    vi.spyOn(window, "setTimeout").mockImplementation(((fn: () => void, ms?: number) =>
      ms === SHOT_HOLD_MS ? 0 : real(fn, ms)) as typeof window.setTimeout);
    let give: (r: Response) => void = () => undefined;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) =>
        url === QUOTE_URL
          ? new Response("", { status: 404 })
          : new Promise<Response>((r) => {
              give = r;
            }),
      ),
    );
    const view = render(<AssistApp />);
    expect(view.container.querySelector(".assist-hold")).not.toBeNull();
    await act(async () =>
      give(new Response(shotBytes, { status: 200, headers: { "content-type": "image/jpeg" } })),
    );
    await staged();
    // Arrived is not enough: the glass would show nothing under it until the picture decodes.
    expect(view.container.querySelector(".assist-hold")).not.toBeNull();
    return view.container.querySelector("img.assist-screen") as HTMLImageElement;
  };
  const held = () => document.querySelector(".assist-hold") !== null;

  it("stays unseen until the screenshot is decoded, so it never flicks from solid to glass", async () => {
    try {
      const shown = vi.fn();
      window.__jbrainAssist = { open: vi.fn(), close: vi.fn(), settings: vi.fn(), shown };
      const img = await heldShot();
      let decoded: () => void = () => undefined;
      img.decode = () =>
        new Promise<void>((r) => {
          decoded = r;
        });
      fireEvent.load(img);
      expect(held()).toBe(true);
      await act(async () => decoded());
      expect(held()).toBe(false);
      // The app's timing note hears what let it show, once, after the sheet's first frame.
      await waitFor(() => expect(shown).toHaveBeenCalledTimes(1));
      expect(shown.mock.calls[0]?.[0]).toMatchObject({ by: "picture" });
    } finally {
      vi.mocked(window.setTimeout).mockRestore();
    }
  });

  it("shows at once when the screenshot can't be decoded or drawn", async () => {
    try {
      const img = await heldShot();
      img.decode = () => Promise.reject(new Error("EncodingError"));
      await act(async () => fireEvent.load(img));
      expect(held()).toBe(false);
    } finally {
      vi.mocked(window.setTimeout).mockRestore();
    }
    cleanup();
    try {
      const img = await heldShot();
      act(() => {
        fireEvent.error(img);
      });
      expect(held()).toBe(false);
    } finally {
      vi.mocked(window.setTimeout).mockRestore();
    }
  });

  it("shows without the screenshot once it has waited long enough", async () => {
    vi.useFakeTimers();
    try {
      vi.stubGlobal(
        "fetch",
        vi.fn(async (url: string) =>
          url === QUOTE_URL ? new Response("", { status: 404 }) : new Promise<Response>(() => {}),
        ),
      );
      const close = vi.fn();
      const shown = vi.fn();
      window.__jbrainAssist = { open: vi.fn(), close, settings: vi.fn(), shown };
      const { container } = render(<AssistApp />);
      expect(container.querySelector(".assist-hold")).not.toBeNull();
      // A tap on the sheet before it shows closes it, as the app's own guard does.
      fireEvent.pointerDown(document.body);
      expect(close).toHaveBeenCalledTimes(1);
      act(() => vi.advanceTimersByTime(SHOT_HOLD_MS));
      fireEvent.pointerDown(document.body);
      expect(close).toHaveBeenCalledTimes(1);
      expect(container.querySelector(".assist-hold")).toBeNull();
      act(() => vi.advanceTimersByTime(20));
      expect(shown.mock.calls[0]?.[0]).toMatchObject({ by: "cap" });
    } finally {
      vi.useRealTimers();
    }
  });

  it("shows the screenshot only behind the sheet, the live app above it", async () => {
    let at = 480;
    const watchers: (() => void)[] = [];
    vi.stubGlobal(
      "ResizeObserver",
      class {
        constructor(cb: () => void) {
          watchers.push(cb);
        }
        observe() {}
        disconnect() {}
      },
    );
    const top = vi.spyOn(HTMLElement.prototype, "offsetTop", "get").mockImplementation(function (
      this: HTMLElement,
    ) {
      return this.classList.contains("assist-sheet") ? at : 0;
    });
    try {
      serveShot(true);
      const { container } = render(<AssistApp />);
      await staged();
      const img = container.querySelector("img.assist-screen") as HTMLImageElement;
      expect(img.style.clipPath).toBe("inset(478px 0 0 0)");
      // The keyboard opening moves the sheet up without resizing it.
      at = 200;
      act(() => {
        window.dispatchEvent(new Event("resize"));
      });
      expect(img.style.clipPath).toBe("inset(198px 0 0 0)");
      // The answer card growing the sheet upward is the sheet's own resize.
      at = 120;
      act(() => {
        for (const watch of watchers) watch();
      });
      expect(img.style.clipPath).toBe("inset(118px 0 0 0)");
    } finally {
      top.mockRestore();
    }
  });

  it("lays the screenshot under the glass, and goes near solid without one", async () => {
    serveShot(true);
    const { container, unmount } = render(<AssistApp />);
    await staged();
    expect(container.querySelector("img.assist-screen")).not.toBeNull();
    expect(container.querySelector(".assist-solid")).toBeNull();
    // The edge glow sits over the screenshot and under the box.
    const glow = container.querySelector(".assist-glow");
    expect(glow?.previousElementSibling?.className).toBe("assist-screen");
    expect(glow?.getAttribute("aria-hidden")).toBe("true");
    unmount();
    serveShot(false);
    const again = render(<AssistApp />);
    await act(async () => undefined);
    expect(again.container.querySelector(".assist-solid")).not.toBeNull();
    expect(again.container.querySelector(".assist-glow")?.nextElementSibling?.className).toBe(
      "assist-scrim",
    );
  });

  it("opens with no screenshot attached; a tap above the box attaches it and another removes it", async () => {
    serveShot(true);
    const close = vi.fn();
    window.__jbrainAssist = { open: vi.fn(), close, settings: vi.fn() };
    render(<AssistApp />);
    const above = await screen.findByRole("button", { name: "Attach the screen" });
    expect(above).toHaveAttribute("aria-pressed", "false");
    expect(screen.queryByRole("button", { name: "Remove screen.jpg" })).not.toBeInTheDocument();
    fireEvent.click(above);
    expect(await screen.findByRole("button", { name: "Remove screen.jpg" })).toBeInTheDocument();
    expect(above).toHaveAccessibleName("Remove the screen");
    fireEvent.click(above);
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Remove screen.jpg" })).not.toBeInTheDocument(),
    );
    // Taken out with its chip's × instead, the next tap attaches it again.
    fireEvent.click(above);
    fireEvent.click(await screen.findByRole("button", { name: "Remove screen.jpg" }));
    await waitFor(() => expect(above).toHaveAccessibleName("Attach the screen"));
    fireEvent.click(above);
    expect(await screen.findByRole("button", { name: "Remove screen.jpg" })).toBeInTheDocument();
    expect(close).not.toHaveBeenCalled();
    type("What is this?");
    await send();
    await screen.findByText(/Wed 7 PM/);
    expect(api.uploadChatAttachment).toHaveBeenCalledTimes(1);
    expect(above).toHaveAccessibleName("Attach the screen");
  });

  it("sends no picture unless the screen was attached", async () => {
    serveShot(true);
    render(<AssistApp />);
    await screen.findByRole("button", { name: "Attach the screen" });
    type("Just words");
    await send();
    await screen.findByText(/Wed 7 PM/);
    expect(api.uploadChatAttachment).not.toHaveBeenCalled();
    expect(api.chat).toHaveBeenCalledWith(
      { session_id: "s1", message: "Just words" },
      expect.any(AbortSignal),
    );
  });

  it("attaches the screen and opens it in Mark up on a long press above the box", async () => {
    serveShot(true);
    render(<AssistApp />);
    const above = await screen.findByRole("button", { name: "Attach the screen" });
    fireEvent.pointerDown(above, { clientX: 100, clientY: 100 });
    await act(() => new Promise((r) => setTimeout(r, SCREEN_HOLD_MS + 20)));
    fireEvent.pointerUp(above);
    // The hold's own release is not a tap that takes the screen back out.
    fireEvent.click(above);
    expect(await screen.findByRole("region", { name: "Mark up" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Remove screen.jpg" })).toBeInTheDocument();
  });

  it("takes a finger that slides away as no hold", async () => {
    serveShot(true);
    render(<AssistApp />);
    const above = await screen.findByRole("button", { name: "Attach the screen" });
    fireEvent.pointerDown(above, { clientX: 100, clientY: 100 });
    fireEvent.pointerMove(above, { clientX: 100, clientY: 160 });
    await act(() => new Promise((r) => setTimeout(r, SCREEN_HOLD_MS + 20)));
    expect(screen.queryByRole("region", { name: "Mark up" })).not.toBeInTheDocument();
  });

  it("still closes on a long press when there is no screenshot to mark up", async () => {
    serveShot(false);
    const close = vi.fn();
    window.__jbrainAssist = { open: vi.fn(), close, settings: vi.fn() };
    render(<AssistApp />);
    await act(async () => undefined);
    const above = screen.getByRole("button", { name: "Close" });
    fireEvent.pointerDown(above, { clientX: 100, clientY: 100 });
    await act(() => new Promise((r) => setTimeout(r, SCREEN_HOLD_MS + 20)));
    fireEvent.pointerUp(above);
    fireEvent.click(above);
    expect(close).toHaveBeenCalled();
  });

  it("closes through the app when the scrim is tapped", async () => {
    serveShot(false);
    const close = vi.fn();
    window.__jbrainAssist = { open: vi.fn(), close, settings: vi.fn() };
    render(<AssistApp />);
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(close).toHaveBeenCalled();
  });

  it("says why there is no screenshot in the box's own placeholder", async () => {
    serveShot(false, "off");
    render(<AssistApp />);
    await waitFor(() => expect(composer().placeholder).toMatch(/Android didn’t share the screen/));
    // Nothing is drawn around the box for it.
    expect(screen.queryByRole("button", { name: "Settings" })).not.toBeInTheDocument();
  });

  it("names an app that blocks the screenshot", async () => {
    serveShot(false, "none");
    render(<AssistApp />);
    await waitFor(() => expect(composer().placeholder).toMatch(/this app blocks them/));
  });

  it("says nothing when there was no hold to take a screenshot from", async () => {
    serveShot(false);
    render(<AssistApp />);
    await act(async () => undefined);
    expect(composer().placeholder).not.toMatch(/No screenshot/);
  });

  it("keeps the words and the screen when the upload fails, so a retry sends both", async () => {
    serveShot(true);
    vi.mocked(api.uploadChatAttachment).mockRejectedValueOnce(new Error("down"));
    render(<AssistApp />);
    await staged();
    type("What is this?");
    await send();
    await screen.findByText(/Couldn’t reach the box/);
    await waitFor(() => expect(composer()).toHaveValue("What is this?"));
    expect(screen.getByRole("button", { name: "Remove screen.jpg" })).toBeInTheDocument();
    await send();
    await screen.findByText(/Wed 7 PM/);
    expect(api.uploadChatAttachment).toHaveBeenCalledTimes(2);
    expect(api.createSession).toHaveBeenCalledTimes(1);
  });

  it("follows the answer as it comes, but not once the reader scrolls back up", async () => {
    serveShot(false);
    let more: () => void = () => undefined;
    vi.mocked(api.chat).mockImplementationOnce(async function* () {
      yield { type: "text_delta", text: "First part. " } as ChatEvent;
      await new Promise<void>((done) => {
        more = done;
      });
      yield { type: "text_delta", text: "Second part." } as ChatEvent;
      yield { type: "done", stop_reason: "end" } as ChatEvent;
    });
    const { container } = render(<AssistApp />);
    type("Tell me");
    await send();
    await screen.findByText(/First part/);
    const turns = container.querySelector(".assist-turns") as HTMLDivElement;
    Object.defineProperty(turns, "scrollHeight", { value: 1000, configurable: true });
    Object.defineProperty(turns, "clientHeight", { value: 300, configurable: true });
    turns.scrollTop = 700;
    fireEvent.scroll(turns);
    turns.scrollTop = 120;
    fireEvent.scroll(turns);
    await act(async () => more());
    await screen.findByText(/Second part/);
    expect(turns.scrollTop).toBe(120);
  });

  it("stops the turn at the box too", async () => {
    serveShot(false);
    let release: () => void = () => undefined;
    vi.mocked(api.chat).mockImplementationOnce(async function* () {
      yield { type: "run", run_id: "r9" } as ChatEvent;
      await new Promise<void>((done) => {
        release = done;
      });
      throw new DOMException("aborted", "AbortError");
    });
    render(<AssistApp />);
    type("Long one");
    await send();
    const stop = await screen.findByRole("button", { name: "Stop generating" });
    // Stop holds off a beat after a send, so the same press can't end the turn it sent.
    await waitFor(() => expect(stop).not.toBeDisabled());
    await act(async () => fireEvent.click(stop));
    await waitFor(() => expect(api.cancelChatRun).toHaveBeenCalledWith("r9"));
    await act(async () => release());
    expect(screen.queryByText(/Couldn’t reach/)).not.toBeInTheDocument();
    expect(screen.getByText("Stopped.")).toBeInTheDocument();
    expect(screen.getByText("Long one")).toBeInTheDocument();
  });

  it("takes back a turn stopped before it reached the box", async () => {
    serveShot(false);
    let made: (v: { id: string; agent: string }) => void = () => undefined;
    vi.mocked(api.createSession).mockImplementationOnce(
      () =>
        new Promise((done) => {
          made = done as typeof made;
        }) as never,
    );
    render(<AssistApp />);
    type("Wait");
    await send();
    const stop = await screen.findByRole("button", { name: "Stop generating" });
    await waitFor(() => expect(stop).not.toBeDisabled());
    fireEvent.click(stop);
    await act(async () => made({ id: "s1", agent: "jerv" }));
    await waitFor(() => expect(composer()).toHaveValue("Wait"));
    expect(screen.queryByText(/Couldn’t reach/)).not.toBeInTheDocument();
    expect(api.chat).not.toHaveBeenCalled();
  });

  it("keeps a turn stopped after it went out, and ends it at the box by its live run", async () => {
    serveShot(false);
    let release: () => void = () => undefined;
    vi.mocked(api.chat).mockImplementationOnce(async function* () {
      await new Promise<void>((done) => {
        release = done;
      });
      throw new DOMException("aborted", "AbortError");
    });
    render(<AssistApp />);
    type("Went out");
    await send();
    const stop = await screen.findByRole("button", { name: "Stop generating" });
    await waitFor(() => expect(stop).not.toBeDisabled());
    fireEvent.click(stop);
    await act(async () => release());
    await waitFor(() => expect(api.cancelChatRun).toHaveBeenCalledWith("r7"));
    expect(api.sessionLiveRun).toHaveBeenCalledWith("s1");
    expect(screen.getByText("Went out")).toBeInTheDocument();
    expect(screen.getByText("Stopped.")).toBeInTheDocument();
    expect(composer()).toHaveValue("");
  });

  it("takes the words and the screen back when the box turns the send down", async () => {
    serveShot(true);
    vi.mocked(api.chat).mockImplementationOnce(async function* () {
      yield* [];
      throw new Error("503");
    });
    render(<AssistApp />);
    await staged();
    type("Busy?");
    await send();
    await screen.findByText(/Couldn’t reach the box/);
    await waitFor(() => expect(composer()).toHaveValue("Busy?"));
    expect(screen.getByRole("button", { name: "Remove screen.jpg" })).toBeInTheDocument();
  });

  it("ignores a page the box answered in place of the screen", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response("<html>", { status: 200, headers: { "content-type": "text/html" } }),
      ),
    );
    render(<AssistApp />);
    await act(async () => undefined);
    expect(screen.queryByRole("button", { name: "Remove screen.jpg" })).not.toBeInTheDocument();
  });

  it("says so and keeps the words when the box can't be reached", async () => {
    serveShot(false);
    vi.mocked(api.createSession).mockRejectedValueOnce(new Error("down"));
    render(<AssistApp />);
    type("Hello");
    await send();
    await screen.findByText(/Couldn’t reach the box/);
    await waitFor(() => expect(composer()).toHaveValue("Hello"));
  });
});
