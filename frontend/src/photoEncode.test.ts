import { afterEach, describe, expect, it, vi } from "vitest";
import { WORKER_TIMEOUT_MS, encodeJpeg, resetEncoder, thumbnail } from "./photoEncode";

afterEach(() => {
  resetEncoder();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function canvasOf(w: number, h: number): HTMLCanvasElement {
  const c = document.createElement("canvas");
  c.width = w;
  c.height = h;
  return c;
}

const FROM_WORKER = new Blob(["worker"], { type: "image/jpeg" });
const FROM_PAGE = new Blob(["page"], { type: "image/jpeg" });

/** A worker that answers like photoEncode.worker.ts, or fails to load. */
function stubWorker(answer: "blob" | "error" | "broken" | "silent") {
  const posted: { w: number; h: number; quality: number }[] = [];
  class FakeWorker {
    onmessage: ((e: MessageEvent) => void) | null = null;
    onerror: (() => void) | null = null;
    terminate = vi.fn();
    postMessage(m: { id: number; w: number; h: number; quality: number }) {
      posted.push(m);
      queueMicrotask(() => {
        if (answer === "silent") return;
        if (answer === "broken") return this.onerror?.();
        const data =
          answer === "blob" ? { id: m.id, blob: FROM_WORKER } : { id: m.id, error: "no" };
        this.onmessage?.({ data } as MessageEvent);
      });
    }
  }
  vi.stubGlobal("Worker", FakeWorker);
  vi.stubGlobal("OffscreenCanvas", class {});
  vi.stubGlobal(
    "createImageBitmap",
    vi.fn(async () => ({ close: vi.fn() })),
  );
  return posted;
}

/** The page's own encode, for where there's no worker. */
const sizes: string[] = [];

function stubToBlob() {
  sizes.length = 0;
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
    drawImage: vi.fn(),
  } as unknown as CanvasRenderingContext2D);
  return vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation(function (
    this: HTMLCanvasElement,
    cb: BlobCallback,
  ) {
    sizes.push(`${this.width}x${this.height}`);
    cb(FROM_PAGE);
  });
}

describe("encodeJpeg", () => {
  it("encodes on a worker, at the size kept", async () => {
    const posted = stubWorker("blob");
    const toBlob = stubToBlob();
    const b = await encodeJpeg(canvasOf(1920, 1440), 1280, 0.85);
    expect(b).toBe(FROM_WORKER);
    expect(posted).toEqual([expect.objectContaining({ w: 1280, h: 960, quality: 0.85 })]);
    expect(toBlob).not.toHaveBeenCalled();
  });

  it("encodes on the page where there's no worker, shrunk first", async () => {
    const toBlob = stubToBlob();
    const b = await encodeJpeg(canvasOf(1920, 1440), 1280);
    expect(b).toBe(FROM_PAGE);
    expect(sizes).toEqual(["1280x960"]);
    expect(toBlob).toHaveBeenCalledOnce();
  });

  it("falls back to the page when the worker fails, or won't load", async () => {
    stubWorker("error");
    stubToBlob();
    expect(await encodeJpeg(canvasOf(4, 3), 1280)).toBe(FROM_PAGE);
    resetEncoder();
    stubWorker("broken");
    expect(await encodeJpeg(canvasOf(4, 3), 1280)).toBe(FROM_PAGE);
    // The canvas was already the size kept: encoded as it is.
    expect(sizes).toEqual(["4x3", "4x3"]);
  });
});

describe("encodeJpeg's timeout", () => {
  afterEach(() => vi.useRealTimers());

  it("encodes on the page when the worker never answers", async () => {
    vi.useFakeTimers();
    stubWorker("silent");
    const toBlob = stubToBlob();
    const out = encodeJpeg(canvasOf(4, 3), 1280);
    await vi.advanceTimersByTimeAsync(WORKER_TIMEOUT_MS - 1);
    expect(toBlob).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(await out).toBe(FROM_PAGE);
  });
});

/** A worker the test answers by hand, each new one counted. */
function heldWorker(bitmap: () => Promise<unknown> = async () => ({ close: vi.fn() })) {
  const made: { asks: number[]; terminated: boolean; answer: (id: number) => void }[] = [];
  class FakeWorker {
    onmessage: ((e: MessageEvent) => void) | null = null;
    onerror: (() => void) | null = null;
    readonly me: (typeof made)[number];
    constructor() {
      this.me = {
        asks: [],
        terminated: false,
        answer: (id) => this.onmessage?.({ data: { id, blob: FROM_WORKER } } as MessageEvent),
      };
      made.push(this.me);
    }
    terminate() {
      this.me.terminated = true;
    }
    postMessage(m: { id: number }) {
      this.me.asks.push(m.id);
    }
  }
  vi.stubGlobal("Worker", FakeWorker);
  vi.stubGlobal("OffscreenCanvas", class {});
  vi.stubGlobal("createImageBitmap", vi.fn(bitmap));
  return made;
}

describe("the worker's watchdog", () => {
  afterEach(() => vi.useRealTimers());

  it("gives a silent worker up for every shot waiting, and the next shot starts a fresh one", async () => {
    vi.useFakeTimers();
    const made = heldWorker();
    stubToBlob();
    const a = encodeJpeg(canvasOf(4, 3), 1280);
    const b = encodeJpeg(canvasOf(4, 3), 1280);
    await vi.advanceTimersByTimeAsync(WORKER_TIMEOUT_MS);
    expect(await a).toBe(FROM_PAGE);
    expect(await b).toBe(FROM_PAGE);
    expect(made).toHaveLength(1);
    expect(made[0]?.terminated).toBe(true);

    const c = encodeJpeg(canvasOf(4, 3), 1280);
    await vi.advanceTimersByTimeAsync(0);
    expect(made).toHaveLength(2);
    const fresh = made[1];
    fresh?.answer(fresh.asks[0] ?? -1);
    expect(await c).toBe(FROM_WORKER);
  });

  it("doesn't time out a shot queued behind another while the worker keeps answering", async () => {
    vi.useFakeTimers();
    const made = heldWorker();
    const toBlob = stubToBlob();
    const a = encodeJpeg(canvasOf(4, 3), 1280);
    const b = encodeJpeg(canvasOf(4, 3), 1280);
    await vi.advanceTimersByTimeAsync(WORKER_TIMEOUT_MS - 2000);
    const w = made[0];
    w?.answer(w.asks[0] ?? -1);
    expect(await a).toBe(FROM_WORKER);
    // Sixteen seconds after it was asked, but never ten without an answer.
    await vi.advanceTimersByTimeAsync(WORKER_TIMEOUT_MS - 2000);
    w?.answer(w.asks[1] ?? -1);
    expect(await b).toBe(FROM_WORKER);
    expect(toBlob).not.toHaveBeenCalled();
    expect(w?.terminated).toBe(false);
  });

  it("counts a bitmap that never comes against the worker too", async () => {
    vi.useFakeTimers();
    heldWorker(() => new Promise(() => undefined));
    stubToBlob();
    const out = encodeJpeg(canvasOf(4, 3), 1280);
    await vi.advanceTimersByTimeAsync(WORKER_TIMEOUT_MS);
    expect(await out).toBe(FROM_PAGE);
  });
});

describe("the encode worker", () => {
  afterEach(() => vi.resetModules());

  async function load() {
    const scope: {
      onmessage: ((e: MessageEvent) => void) | null;
      postMessage: ReturnType<typeof vi.fn>;
    } = {
      onmessage: null,
      postMessage: vi.fn(),
    };
    vi.stubGlobal("self", scope);
    await import("./photoEncode.worker");
    return scope;
  }

  it("draws the bitmap at the size asked and posts its JPEG, letting the bitmap go", async () => {
    const draw = vi.fn();
    const made: { w: number; h: number; type?: string; quality?: number }[] = [];
    vi.stubGlobal(
      "OffscreenCanvas",
      class {
        constructor(
          readonly w: number,
          readonly h: number,
        ) {}
        getContext() {
          return { drawImage: draw };
        }
        async convertToBlob(o: { type: string; quality: number }) {
          made.push({ w: this.w, h: this.h, ...o });
          return FROM_WORKER;
        }
      },
    );
    const scope = await load();
    const bmp = { close: vi.fn() };
    scope.onmessage?.({ data: { id: 7, bmp, w: 1280, h: 960, quality: 0.85 } } as MessageEvent);
    await vi.waitFor(() => expect(scope.postMessage).toHaveBeenCalled());
    expect(scope.postMessage).toHaveBeenCalledWith({ id: 7, blob: FROM_WORKER });
    expect(draw).toHaveBeenCalledWith(bmp, 0, 0, 1280, 960);
    expect(made).toEqual([{ w: 1280, h: 960, type: "image/jpeg", quality: 0.85 }]);
    expect(bmp.close).toHaveBeenCalled();
  });

  it("answers with the error when it can't draw", async () => {
    vi.stubGlobal(
      "OffscreenCanvas",
      class {
        getContext() {
          return null;
        }
      },
    );
    const scope = await load();
    const bmp = { close: vi.fn() };
    scope.onmessage?.({ data: { id: 3, bmp, w: 4, h: 3, quality: 0.85 } } as MessageEvent);
    await vi.waitFor(() => expect(scope.postMessage).toHaveBeenCalled());
    expect(scope.postMessage).toHaveBeenCalledWith({ id: 3, error: expect.stringContaining("2d") });
    expect(bmp.close).toHaveBeenCalled();
  });
});

describe("thumbnail", () => {
  it("is a small data URL, or empty where the browser can't draw", () => {
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
    expect(thumbnail(canvasOf(1920, 1440))).toBe("");
    const draw = vi.fn();
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
      drawImage: draw,
    } as unknown as CanvasRenderingContext2D);
    vi.spyOn(HTMLCanvasElement.prototype, "toDataURL").mockReturnValue("data:image/jpeg;x");
    expect(thumbnail(canvasOf(1920, 1440))).toBe("data:image/jpeg;x");
    expect(draw).toHaveBeenCalledWith(expect.anything(), 0, 0, 320, 240);
  });
});
