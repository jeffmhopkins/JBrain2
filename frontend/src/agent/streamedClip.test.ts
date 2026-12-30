import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { StreamedClip, canStream, primeStream, readWavHeader, streamReady } from "./streamedClip";

// A stand-in Web Audio: records what is scheduled, and lets a test end a stretch by hand.
class FakeSource {
  buffer: FakeBuffer | null = null;
  onended: (() => void) | null = null;
  at = -1;
  stopped = false;
  connect() {}
  start(at: number) {
    this.at = at;
  }
  stop() {
    this.stopped = true;
  }
}
class FakeBuffer {
  data: Float32Array[];
  constructor(
    channels: number,
    readonly length: number,
    readonly sampleRate: number,
  ) {
    this.data = Array.from({ length: channels }, () => new Float32Array(length));
  }
  getChannelData(c: number) {
    return this.data[c] as Float32Array;
  }
}
const sources: FakeSource[] = [];
class FakeContext {
  static last: FakeContext | null = null;
  constructor() {
    FakeContext.last = this;
  }
  state = "suspended";
  currentTime = 0;
  destination = {};
  async resume() {
    this.state = "running";
  }
  async suspend() {
    this.state = "suspended";
  }
  createBuffer(channels: number, length: number, rate: number) {
    return new FakeBuffer(channels, length, rate);
  }
  createBufferSource() {
    const s = new FakeSource();
    sources.push(s);
    return s;
  }
}

function header(rate: number, size = 0xffffffff): Uint8Array {
  const b = new Uint8Array(44);
  const v = new DataView(b.buffer);
  b.set(
    [..."RIFF"].map((c) => c.charCodeAt(0)),
    0,
  );
  v.setUint32(4, size === 0xffffffff ? size : size + 36, true);
  b.set(
    [..."WAVEfmt "].map((c) => c.charCodeAt(0)),
    8,
  );
  v.setUint32(16, 16, true);
  v.setUint16(20, 1, true);
  v.setUint16(22, 1, true);
  v.setUint32(24, rate, true);
  v.setUint32(28, rate * 2, true);
  v.setUint16(32, 2, true);
  v.setUint16(34, 16, true);
  b.set(
    [..."data"].map((c) => c.charCodeAt(0)),
    36,
  );
  v.setUint32(40, size, true);
  return b;
}

function pcm(values: number[]): Uint8Array {
  const b = new Uint8Array(values.length * 2);
  const v = new DataView(b.buffer);
  values.forEach((x, i) => v.setInt16(i * 2, x, true));
  return b;
}

function body(parts: Uint8Array[]): Response {
  return new Response(
    new ReadableStream({
      start(ctl) {
        for (const p of parts) ctl.enqueue(p);
        ctl.close();
      },
    }),
  );
}

const flush = () => new Promise((r) => setTimeout(r, 0));

beforeAll(() => vi.stubGlobal("AudioContext", FakeContext));
afterAll(() => vi.unstubAllGlobals());
beforeEach(() => {
  sources.length = 0;
});

describe("readWavHeader", () => {
  it("finds the samples after a streamed header that says the size is unknown", () => {
    expect(readWavHeader(header(24000))).toEqual({
      format: { rate: 24000, channels: 1, size: 0xffffffff },
      offset: 44,
    });
  });

  it("waits for more of a header, and refuses what is not 16-bit PCM WAV", () => {
    expect(readWavHeader(header(24000).subarray(0, 30))).toBeNull();
    expect(() => readWavHeader(new TextEncoder().encode("<html>nope</html>"))).toThrow();
  });
});

describe("StreamedClip", () => {
  it("streams only once a tap has let the page's sound start", () => {
    expect(canStream()).toBe(true);
    expect(streamReady()).toBe(false);
    primeStream();
    expect(streamReady()).toBe(true);
  });

  it("plays the frames as they come, split anywhere, and ends after the last", async () => {
    const samples = Array.from({ length: 3000 }, (_, i) => (i % 2 ? 16384 : -16384));
    const all = new Uint8Array([...header(24000), ...pcm(samples)]);
    // Cut inside the header and inside a sample.
    const clip = new StreamedClip(async () =>
      body([all.subarray(0, 20), all.subarray(20, 1001), all.subarray(1001)]),
    );
    await clip.ready;
    const ended = vi.fn();
    clip.onended = ended;
    await clip.play();
    await flush();
    const frames = sources.reduce((n, s) => n + (s.buffer?.length ?? 0), 0);
    expect(frames).toBe(3000);
    const first = sources[0]?.buffer?.getChannelData(0);
    expect(first?.[0]).toBe(-0.5);
    expect(first?.[1]).toBe(0.5);
    // Back to back: each stretch starts where the one before ends.
    for (let i = 1; i < sources.length; i++) {
      const prev = sources[i - 1] as FakeSource;
      expect((sources[i] as FakeSource).at).toBeCloseTo(
        prev.at + (prev.buffer?.length ?? 0) / 24000,
      );
    }
    expect(ended).not.toHaveBeenCalled();
    for (const s of [...sources]) s.onended?.();
    expect(ended).toHaveBeenCalledOnce();
  });

  it("plays a whole WAV only up to the size its header gives", async () => {
    const all = new Uint8Array([...header(16000, 200), ...pcm(Array(100).fill(1000)), 9, 9, 9, 9]);
    const clip = new StreamedClip(async () => body([all]));
    await clip.ready;
    await clip.play();
    expect(sources.reduce((n, s) => n + (s.buffer?.length ?? 0), 0)).toBe(100);
    expect(sources[0]?.buffer?.sampleRate).toBe(16000);
  });

  it("rejects ready when the render fails before any audio, so the queue can fall back", async () => {
    const failed = new StreamedClip(async () => {
      throw new Error("502");
    });
    await expect(failed.ready).rejects.toThrow("502");
    const empty = new StreamedClip(async () => body([header(24000)]));
    await expect(empty.ready).rejects.toThrow("no audio");
  });

  it("stops for good: the request is aborted and nothing more plays or ends", async () => {
    let signal: AbortSignal | undefined;
    let push: ((b: Uint8Array) => void) | undefined;
    const clip = new StreamedClip(async (s) => {
      signal = s;
      return new Response(
        new ReadableStream({
          start(ctl) {
            push = (b) => ctl.enqueue(b);
            ctl.enqueue(new Uint8Array([...header(24000), ...pcm(Array(4096).fill(5))]));
          },
        }),
      );
    });
    await clip.ready;
    const ended = vi.fn();
    clip.onended = ended;
    await clip.play();
    const played = sources.length;
    clip.stop();
    expect(signal?.aborted).toBe(true);
    expect(sources.every((s) => s.stopped)).toBe(true);
    push?.(pcm(Array(4096).fill(5)));
    await flush();
    expect(sources.length).toBe(played);
    expect(ended).not.toHaveBeenCalled();
  });
  it("gives the context back running when a paused clip is stopped; stop alone never holds it", async () => {
    const make = () =>
      new StreamedClip(async () =>
        body([new Uint8Array([...header(24000), ...pcm(Array(9000).fill(3))])]),
      );
    const a = make();
    await a.ready;
    await a.play();
    const ctx = FakeContext.last as FakeContext;
    a.pause();
    await flush();
    expect(ctx.state).toBe("suspended");
    a.stop();
    await flush();
    expect(ctx.state).toBe("running");
    const b = make();
    await b.ready;
    await b.play();
    b.stop();
    await flush();
    expect(ctx.state).toBe("running");
  });
  it("holds a still-rendering clip's first 0.3 s, so a slow render can't gap its first word", async () => {
    let push: ((b: Uint8Array) => void) | undefined;
    let end: (() => void) | undefined;
    const clip = new StreamedClip(
      async () =>
        new Response(
          new ReadableStream({
            start(ctl) {
              push = (b) => ctl.enqueue(b);
              end = () => ctl.close();
              ctl.enqueue(new Uint8Array([...header(24000), ...pcm(Array(1000).fill(1))]));
            },
          }),
        ),
    );
    await clip.ready;
    await clip.play();
    expect(sources).toHaveLength(0);
    push?.(pcm(Array(7000).fill(1)));
    await flush();
    expect(sources.reduce((n, s) => n + (s.buffer?.length ?? 0), 0)).toBe(8000);
    push?.(pcm(Array(100).fill(1)));
    end?.();
    await flush();
    expect(sources.reduce((n, s) => n + (s.buffer?.length ?? 0), 0)).toBe(8100);
  });

  it("rejects a play that a pause cut short while the sound was starting", async () => {
    const clip = new StreamedClip(async () =>
      body([new Uint8Array([...header(24000), ...pcm(Array(9000).fill(3))])]),
    );
    await clip.ready;
    const ctx = FakeContext.last as FakeContext;
    ctx.state = "suspended";
    const playing = clip.play();
    clip.pause();
    await expect(playing).rejects.toThrow("paused");
    await clip.play(); // the resume tap
    expect(sources.length).toBeGreaterThan(0);
  });
});
