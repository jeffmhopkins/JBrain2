import { afterEach, describe, expect, it, vi } from "vitest";
import {
  keysymOf,
  parseViewerCommand,
  parseViewerEvent,
  parseViewerHash,
  viewerSrc,
} from "./vncMessages";
import { startViewer } from "./vncViewer";

const SID = "abcdefghijk";

afterEach(() => vi.restoreAllMocks());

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
    expect(parseViewerEvent({ kind: "zoom", level: 2 })).toEqual({ kind: "zoom", level: 2 });
    expect(parseViewerEvent({ kind: "zoom", level: 0.5 })).toBeNull();
    expect(parseViewerEvent({ kind: "zoom", level: 50 })).toBeNull();
    expect(parseViewerEvent({ kind: "zoom", level: "2" })).toBeNull();
    expect(parseViewerCommand({ mode: "tap" })).toEqual({ mode: "tap" });
    expect(parseViewerCommand({ mode: "fly" })).toBeNull();
    expect(parseViewerCommand({ click: "right" })).toEqual({ click: "right" });
    expect(parseViewerCommand({ click: "middle" })).toBeNull();
    expect(parseViewerCommand({ hold: false })).toEqual({ hold: false });
    expect(parseViewerCommand({ fit: true })).toEqual({ fit: true });
    expect(parseViewerCommand({ fit: 1 })).toBeNull();
    expect(parseViewerCommand({ key: 0xff0d })).toEqual({ key: 0xff0d });
    expect(parseViewerCommand({ key: 1.5 })).toBeNull();
    expect(parseViewerCommand({ key: -1 })).toBeNull();
    expect(parseViewerCommand({ key: 0x7fffffff })).toBeNull();
  });

  it("maps a character to the keysym that types it", () => {
    expect(keysymOf("a")).toBe(0x61);
    expect(keysymOf("é")).toBe(0xe9);
    expect(keysymOf("✓")).toBe(0x01002713);
    expect(keysymOf("\n")).toBe(0xff0d);
    expect(keysymOf("\t")).toBe(0xff09);
    expect(keysymOf("\u0007")).toBeNull();
    expect(keysymOf("")).toBeNull();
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
  keys: number[] = [];
  sendKey(keysym: number) {
    this.keys.push(keysym);
  }
}

function env(hash: string, target: HTMLElement = document.createElement("div")) {
  const parent = { postMessage: vi.fn() };
  const listeners: ((e: MessageEvent) => void)[] = [];
  const others: Record<string, ((e: unknown) => void)[]> = {};
  const win = {
    parent,
    location: { hash, pathname: "/coder-vnc.html", protocol: "https:", host: "box.example" },
    history: { replaceState: vi.fn() },
    addEventListener: (type: string, fn: (e: unknown) => void) => {
      if (type === "message") listeners.push(fn);
      else others[type] = [...(others[type] ?? []), fn];
    },
  };
  const sockets: FakeSocket[] = [];
  FakeRfb.made = [];
  startViewer({
    win: win as unknown as Window,
    target,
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
  const fire = (type: string, e: unknown) => {
    for (const fn of others[type] ?? []) fn(e);
  };
  return { win, parent, sockets, post, fire };
}

// A 1280×800 desktop drawn into a 320×200 pane at the frame's top left.
function drawnTarget() {
  const target = document.createElement("div");
  Object.defineProperty(target, "clientWidth", { value: 320 });
  Object.defineProperty(target, "clientHeight", { value: 200 });
  target.getBoundingClientRect = () => DOMRect.fromRect({ x: 0, y: 0, width: 320, height: 200 });
  const canvas = document.createElement("canvas");
  canvas.width = 1280;
  canvas.height = 800;
  canvas.getBoundingClientRect = () => DOMRect.fromRect({ x: 0, y: 0, width: 320, height: 200 });
  target.append(canvas);
  return { target, canvas };
}

function touch(type: string, points: [number, number][]) {
  return {
    type,
    touches: points.map(([x, y], i) => ({ identifier: i, clientX: x, clientY: y })),
    preventDefault: vi.fn(),
    stopPropagation: vi.fn(),
  };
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

  it("routes the tab's pointer commands, and types only under control", () => {
    const { target, canvas } = drawnTarget();
    const { sockets, post } = env(`#${new URLSearchParams({ sid: SID, t: "tkt" })}`, target);
    sockets[0]?.dispatchEvent(new Event("open"));
    const rfb = FakeRfb.made[0];
    const got: [string, number, number][] = [];
    for (const type of ["mousedown", "mouseup", "mousemove"]) {
      canvas.addEventListener(type, (e) => {
        const m = e as MouseEvent;
        got.push([m.type, m.clientX, m.buttons]);
      });
    }
    post({ key: 0x61 });
    expect(rfb?.keys).toEqual([]);
    post({ control: true });
    post({ key: 0x61 });
    expect(rfb?.keys).toEqual([0x61]);
    post({ click: "left" });
    post({ hold: true });
    post({ hold: false });
    post({ mode: "tap" });
    post({ fit: true });
    // The pointer starts mid-desktop: 640 desktop px is 160 frame px at the fit scale.
    expect(got).toEqual([
      ["mousedown", 160, 1],
      ["mouseup", 160, 0],
      ["mousedown", 160, 1],
      ["mouseup", 160, 0],
    ]);
    expect([...document.querySelectorAll(".touch-pointer")].at(-1)?.hasAttribute("hidden")).toBe(
      false,
    );
  });

  it("takes the touches from noVNC: pinch zooms here, a tap clicks at the pointer", () => {
    // jsdom draws nothing; the minimap's redraw skips without a context.
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
    const { target, canvas } = drawnTarget();
    const { parent, sockets, post, fire } = env(
      `#${new URLSearchParams({ sid: SID, t: "tkt" })}`,
      target,
    );
    sockets[0]?.dispatchEvent(new Event("open"));
    post({ control: true });
    const clicks: number[] = [];
    canvas.addEventListener("mousedown", (e) => clicks.push((e as MouseEvent).clientX));
    const start = touch("touchstart", [[100, 100]]);
    fire("touchstart", start);
    fire("touchend", touch("touchend", []));
    expect(start.preventDefault).toHaveBeenCalled();
    expect(start.stopPropagation).toHaveBeenCalled();
    expect(clicks).toEqual([160]);
    fire(
      "touchstart",
      touch("touchstart", [
        [100, 100],
        [140, 100],
      ]),
    );
    fire(
      "touchmove",
      touch("touchmove", [
        [80, 100],
        [160, 100],
      ]),
    );
    fire("touchend", touch("touchend", []));
    expect(target.style.transform).toBe("translate(-120px, -100px) scale(2)");
    expect(parent.postMessage).toHaveBeenLastCalledWith({ kind: "zoom", level: 2 }, "*");
    fire("mousemove", { isTrusted: true });
    expect(target.style.transform).toBe("");
  });

  it("lets go of a held button before going view-only, and scrolls holding it", () => {
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
    const { target, canvas } = drawnTarget();
    const { sockets, post, fire } = env(`#${new URLSearchParams({ sid: SID, t: "tkt" })}`, target);
    sockets[0]?.dispatchEvent(new Event("open"));
    const rfb = FakeRfb.made[0];
    const wheels: [number, number][] = [];
    canvas.addEventListener("wheel", (e) => {
      const w = e as WheelEvent;
      wheels.push([w.deltaY, w.buttons]);
    });
    const ups: boolean[] = [];
    canvas.addEventListener("mouseup", () => ups.push(rfb?.viewOnly ?? true));
    post({ control: true });
    post({ hold: true });
    fire(
      "touchstart",
      touch("touchstart", [
        [100, 100],
        [140, 100],
      ]),
    );
    fire(
      "touchmove",
      touch("touchmove", [
        [100, 40],
        [140, 40],
      ]),
    );
    fire("touchcancel", touch("touchcancel", []));
    // 120 px of scroll is three of noVNC's notches at most, each still holding the button.
    expect(wheels).toEqual([
      [50, 1],
      [50, 1],
      [20, 1],
    ]);
    // A slow scroll's sub-pixel steps still reach noVNC, which sums them into a notch.
    fire(
      "touchstart",
      touch("touchstart", [
        [100, 100],
        [140, 100],
      ]),
    );
    fire(
      "touchmove",
      touch("touchmove", [
        [100, 80],
        [140, 80],
      ]),
    );
    fire(
      "touchmove",
      touch("touchmove", [
        [100, 79.8],
        [140, 79.8],
      ]),
    );
    expect(wheels.at(-1)?.[0]).toBeCloseTo(0.4);
    fire("touchend", touch("touchend", []));
    post({ control: false });
    expect(ups).toEqual([false]);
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
