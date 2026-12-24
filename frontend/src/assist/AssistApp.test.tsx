import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ChatEvent } from "../agent/types";
import { api } from "../api/client";
import { AssistApp, SHOT_URL } from "./AssistApp";

vi.mock("../api/client", () => ({
  api: {
    createSession: vi.fn(async () => ({ id: "s1", agent: "jerv" })),
    uploadChatAttachment: vi.fn(async () => ({ id: "a1" })),
    chat: vi.fn(),
    cancelChatRun: vi.fn(async () => {}),
    sessionLiveRun: vi.fn(async () => ({ runId: "r7" })),
    dictate: vi.fn(),
  },
}));

async function* reply(...events: ChatEvent[]): AsyncGenerator<ChatEvent> {
  for (const e of events) yield e;
}

const shotBytes = new Blob(["jpeg"], { type: "image/jpeg" });

function serveShot(ok: boolean) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      expect(url).toBe(SHOT_URL);
      return ok
        ? new Response(shotBytes, { status: 200, headers: { "content-type": "image/jpeg" } })
        : new Response("", { status: 404 });
    }),
  );
}

beforeEach(() => {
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
  it("sends the screen with the first turn and shows jerv's answer in the sheet", async () => {
    serveShot(true);
    const open = vi.fn();
    window.__jbrainAssist = { open, close: vi.fn() };
    render(<AssistApp />);
    await screen.findByRole("button", { name: "Mark up your screen" });
    fireEvent.change(screen.getByRole("textbox", { name: "Message jerv" }), {
      target: { value: "Remind me about this" },
    });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Send" })));
    await screen.findByText(/Wed 7 PM/);
    expect(api.createSession).toHaveBeenCalledWith({ domain_scopes: [], agent: "jerv" });
    expect(vi.mocked(api.uploadChatAttachment).mock.calls[0]?.[0]).toBe("s1");
    expect(api.chat).toHaveBeenCalledWith(
      { session_id: "s1", message: "Remind me about this", attachment_ids: ["a1"] },
      expect.any(AbortSignal),
    );
    expect(screen.getByText(/Winter concert/)).toBeInTheDocument();
    for (const b of screen.getAllByRole("button", { name: "Open in JBrain" })) fireEvent.click(b);
    expect(open).toHaveBeenCalledTimes(2);
    expect(open).toHaveBeenCalledWith("s1");
  });

  it("sends no picture once the owner drops the screen, and only one with the first turn", async () => {
    serveShot(true);
    render(<AssistApp />);
    fireEvent.click(await screen.findByRole("button", { name: "Don’t send your screen" }));
    expect(screen.queryByRole("button", { name: "Mark up your screen" })).not.toBeInTheDocument();
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Weather?" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Send" })));
    await screen.findByText(/Wed 7 PM/);
    expect(api.uploadChatAttachment).not.toHaveBeenCalled();
    expect(api.chat).toHaveBeenCalledWith(
      { session_id: "s1", message: "Weather?" },
      expect.any(AbortSignal),
    );
  });

  it("works with no screen when the phone gave none, and follows up in the same chat", async () => {
    serveShot(false);
    render(<AssistApp />);
    const box = screen.getByRole("textbox");
    expect(box).toHaveAttribute("placeholder", "Ask jerv…");
    fireEvent.change(box, { target: { value: "Hi" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Send" })));
    await screen.findByText(/Wed 7 PM/);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "And?" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Send" })));
    await waitFor(() => expect(api.chat).toHaveBeenCalledTimes(2));
    expect(api.createSession).toHaveBeenCalledTimes(1);
    expect(api.uploadChatAttachment).not.toHaveBeenCalled();
  });

  it("closes through the app when the scrim is tapped", async () => {
    serveShot(false);
    const close = vi.fn();
    window.__jbrainAssist = { open: vi.fn(), close };
    render(<AssistApp />);
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(close).toHaveBeenCalled();
  });

  it("takes the turn back when the upload fails, so a retry sends the screen again", async () => {
    serveShot(true);
    vi.mocked(api.uploadChatAttachment).mockRejectedValueOnce(new Error("down"));
    render(<AssistApp />);
    await screen.findByRole("button", { name: "Mark up your screen" });
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "What is this?" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Send" })));
    await screen.findByText(/Couldn’t reach jerv/);
    expect(screen.getByRole("textbox")).toHaveValue("What is this?");
    expect(screen.getByRole("button", { name: "Mark up your screen" })).toBeInTheDocument();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Send" })));
    await screen.findByText(/Wed 7 PM/);
    expect(api.uploadChatAttachment).toHaveBeenCalledTimes(2);
    expect(api.createSession).toHaveBeenCalledTimes(1);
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
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Long one" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Send" })));
    await act(async () => fireEvent.click(await screen.findByRole("button", { name: "Stop" })));
    expect(api.cancelChatRun).toHaveBeenCalledWith("r9");
    await act(async () => release());
    expect(screen.queryByText(/Couldn’t reach jerv/)).not.toBeInTheDocument();
    expect(screen.getByText("Stopped.")).toBeInTheDocument();
    expect(screen.getByText("Long one")).toBeInTheDocument();
  });

  it("takes back a turn stopped before it reached jerv, keeping the screen to send", async () => {
    serveShot(true);
    let upload: (v: { id: string }) => void = () => undefined;
    vi.mocked(api.uploadChatAttachment).mockImplementationOnce(
      () =>
        new Promise((done) => {
          upload = done as (v: { id: string }) => void;
        }) as never,
    );
    render(<AssistApp />);
    await screen.findByRole("button", { name: "Mark up your screen" });
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Wait" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Send" })));
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    await act(async () => upload({ id: "a1" }));
    await waitFor(() => expect(screen.getByRole("textbox")).toHaveValue("Wait"));
    expect(screen.getByRole("button", { name: "Mark up your screen" })).toBeInTheDocument();
    expect(screen.queryByText(/Couldn’t reach jerv/)).not.toBeInTheDocument();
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
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Went out" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Send" })));
    fireEvent.click(await screen.findByRole("button", { name: "Stop" }));
    await act(async () => release());
    await waitFor(() => expect(api.cancelChatRun).toHaveBeenCalledWith("r7"));
    expect(api.sessionLiveRun).toHaveBeenCalledWith("s1");
    expect(screen.getByText("Went out")).toBeInTheDocument();
    expect(screen.getByText("Stopped.")).toBeInTheDocument();
    expect(screen.getByRole("textbox")).toHaveValue("");
  });

  it("takes the turn back when the box turns the send down", async () => {
    serveShot(true);
    vi.mocked(api.chat).mockImplementationOnce(async function* () {
      yield* [];
      throw new Error("503");
    });
    render(<AssistApp />);
    await screen.findByRole("button", { name: "Mark up your screen" });
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Busy?" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Send" })));
    await screen.findByText(/Couldn’t reach jerv/);
    expect(screen.getByRole("textbox")).toHaveValue("Busy?");
    expect(screen.getByRole("button", { name: "Mark up your screen" })).toBeInTheDocument();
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
    expect(screen.queryByRole("button", { name: "Mark up your screen" })).not.toBeInTheDocument();
  });

  it("says so and keeps the words when jerv can't be reached", async () => {
    serveShot(false);
    vi.mocked(api.createSession).mockRejectedValueOnce(new Error("down"));
    render(<AssistApp />);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Hello" } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Send" })));
    await screen.findByText(/Couldn’t reach jerv/);
    expect(screen.getByRole("textbox")).toHaveValue("Hello");
  });
});
