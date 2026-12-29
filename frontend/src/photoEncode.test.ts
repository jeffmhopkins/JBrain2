import { afterEach, describe, expect, it, vi } from "vitest";
import { encodeJpeg, resetEncoder, thumbnail } from "./photoEncode";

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
function stubWorker(answer: "blob" | "error" | "broken") {
  const posted: { w: number; h: number; quality: number }[] = [];
  class FakeWorker {
    onmessage: ((e: MessageEvent) => void) | null = null;
    onerror: (() => void) | null = null;
    terminate = vi.fn();
    postMessage(m: { id: number; w: number; h: number; quality: number }) {
      posted.push(m);
      queueMicrotask(() => {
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
