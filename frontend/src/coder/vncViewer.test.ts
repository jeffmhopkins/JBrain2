import { describe, expect, it, vi } from "vitest";
import { parseViewerCommand, parseViewerEvent, parseViewerHash, viewerSrc } from "./vncMessages";
import { startViewer } from "./vncViewer";

const SID = "abcdefghijk";

describe("the viewer's messages", () => {
  it("round-trips the frame address and refuses a bad one", () => {
    const src = viewerSrc(SID, "tick-et_1");
    expect(src.startsWith("/coder-vnc.html#")).toBe(true);
    expect(parseViewerHash(src.slice(src.indexOf("#")))).toEqual({ sid: SID, ticket: "tick-et_1" });
    expect(parseViewerHash("")).toBeNull();
    expect(parseViewerHash(`#sid=${SID}`)).toBeNull();
    expect(parseViewerHash("#sid=../x&t=a")).toBeNull();
  });

  it("believes only the fixed shapes", () => {
    expect(parseViewerEvent({ kind: "connected" })).toEqual({ kind: "connected" });
    expect(parseViewerEvent({ kind: "closed", code: 4404 })).toEqual({
      kind: "closed",
      code: 4404,
    });
    expect(parseViewerEvent({ kind: "closed", code: "4404" })).toBeNull();
    expect(parseViewerEvent({ kind: "closed", code: 1.5 })).toBeNull();
    expect(parseViewerEvent({ kind: "html", body: "<b>" })).toBeNull();
    expect(parseViewerEvent("connected")).toBeNull();
    expect(parseViewerEvent(null)).toBeNull();
    expect(parseViewerCommand({ control: true })).toEqual({ control: true });
    expect(parseViewerCommand({ control: "yes" })).toBeNull();
    expect(parseViewerCommand(null)).toBeNull();
  });
});

class FakeSocket extends EventTarget {
  sent: unknown[] = [];
  constructor(public url: string) {
    super();
  }
  send(data: unknown) {
    this.sent.push(data);
  }
}

class FakeRfb extends EventTarget {
  static made: FakeRfb[] = [];
  viewOnly = false;
  scaleViewport = false;
  resizeSession = true;
  disconnected = false;
  focused = 0;
  constructor(
    public target: HTMLElement,
    public channel: unknown,
  ) {
    super();
    FakeRfb.made.push(this);
  }
  disconnect() {
    this.disconnected = true;
  }
  focus() {
    this.focused += 1;
  }
}

function env(hash: string) {
  const parent = { postMessage: vi.fn() };
  const listeners: ((e: MessageEvent) => void)[] = [];
  const win = {
    parent,
    location: { hash, pathname: "/coder-vnc.html", protocol: "https:", host: "box.example" },
    history: { replaceState: vi.fn() },
    addEventListener: (_: string, fn: (e: MessageEvent) => void) => listeners.push(fn),
  };
  const sockets: FakeSocket[] = [];
  FakeRfb.made = [];
  startViewer({
    win: win as unknown as Window,
    target: document.createElement("div"),
    Rfb: FakeRfb as never,
    socket: (url) => {
      const s = new FakeSocket(url);
      sockets.push(s);
      return s as unknown as WebSocket;
    },
  });
  const post = (data: unknown, source: unknown = parent) => {
    for (const fn of listeners) fn({ data, source } as MessageEvent);
  };
  return { win, parent, sockets, post };
}

describe("startViewer", () => {
  it("redeems the ticket first, then hands the socket to noVNC, view-only", () => {
    const { win, parent, sockets } = env(`#${new URLSearchParams({ sid: SID, t: "tkt" })}`);
    expect(win.history.replaceState).toHaveBeenCalledWith(null, "", "/coder-vnc.html");
    const ws = sockets[0];
    expect(ws?.url).toBe(`wss://box.example/api/coder/sessions/${SID}/vnc`);
    expect(FakeRfb.made).toHaveLength(0);
    ws?.dispatchEvent(new Event("open"));
    expect(ws?.sent).toEqual(["tkt"]);
    const rfb = FakeRfb.made[0];
    expect(rfb?.channel).toBe(ws);
    expect(rfb?.viewOnly).toBe(true);
    expect(rfb?.scaleViewport).toBe(true);
    expect(rfb?.resizeSession).toBe(false);
    rfb?.dispatchEvent(new Event("connect"));
    expect(parent.postMessage).toHaveBeenCalledWith({ kind: "connected" }, "*");
    rfb?.dispatchEvent(new Event("credentialsrequired"));
    expect(rfb?.disconnected).toBe(true);
    ws?.dispatchEvent(Object.assign(new Event("close"), { code: 4429 }));
    expect(parent.postMessage).toHaveBeenLastCalledWith({ kind: "closed", code: 4429 }, "*");
  });

  it("takes control only when its parent says so", () => {
    const { sockets, post } = env(`#${new URLSearchParams({ sid: SID, t: "tkt" })}`);
    post({ control: true });
    sockets[0]?.dispatchEvent(new Event("open"));
    const rfb = FakeRfb.made[0];
    post({ control: true }, {});
    expect(rfb?.viewOnly).toBe(true);
    post({ control: "yes" });
    expect(rfb?.viewOnly).toBe(true);
    post({ control: true });
    expect(rfb?.viewOnly).toBe(false);
    expect(rfb?.focused).toBe(1);
    post({ control: false });
    expect(rfb?.viewOnly).toBe(true);
  });

  it("runs where the engine refuses the history edit", () => {
    const parent = { postMessage: vi.fn() };
    const urls: string[] = [];
    startViewer({
      win: {
        parent,
        location: { hash: `#sid=${SID}&t=x`, pathname: "/", protocol: "https:", host: "h" },
        history: {
          replaceState: () => {
            throw new Error("SecurityError");
          },
        },
        addEventListener: vi.fn(),
      } as unknown as Window,
      target: document.createElement("div"),
      Rfb: FakeRfb as never,
      socket: (url) => {
        urls.push(url);
        return new FakeSocket(url) as unknown as WebSocket;
      },
    });
    expect(urls).toHaveLength(1);
  });

  it("dials nothing without a usable fragment", () => {
    const { parent, sockets } = env("");
    expect(sockets).toHaveLength(0);
    expect(parent.postMessage).toHaveBeenCalledWith({ kind: "closed", code: 4401 }, "*");
  });

  it("uses ws on plain http", () => {
    const parent = { postMessage: vi.fn() };
    const urls: string[] = [];
    startViewer({
      win: {
        parent,
        location: { hash: `#sid=${SID}&t=x`, pathname: "/", protocol: "http:", host: "h:1" },
        history: { replaceState: vi.fn() },
        addEventListener: vi.fn(),
      } as unknown as Window,
      target: document.createElement("div"),
      Rfb: FakeRfb as never,
      socket: (url) => {
        urls.push(url);
        return new FakeSocket(url) as unknown as WebSocket;
      },
    });
    expect(urls).toEqual([`ws://h:1/api/coder/sessions/${SID}/vnc`]);
  });
});
