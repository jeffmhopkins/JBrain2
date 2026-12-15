import { afterEach, describe, expect, it, vi } from "vitest";
import { MAX_WAVE_BYTES, loadPeaks, peaksOf } from "./waveform";

describe("peaksOf", () => {
  it("takes each slice's loudest sample across channels, the loudest bar at 1", () => {
    const left = new Float32Array([0.1, -0.2, 0, 0.05]);
    const right = new Float32Array([0, 0, -0.4, 0]);
    expect(peaksOf([left, right], 2)).toEqual([0.5, 1]);
  });

  it("draws silence flat and nothing as nothing", () => {
    expect(peaksOf([new Float32Array(8)], 4)).toEqual([0, 0, 0, 0]);
    expect(peaksOf([], 4)).toEqual([]);
  });

  it("gives every bar a sample when the sound is shorter than the bars", () => {
    const got = peaksOf([new Float32Array([0.5, 1])], 4);
    expect(got).toHaveLength(4);
    expect(Math.max(...got)).toBe(1);
  });
});

// jsdom's Blob has no arrayBuffer(); every browser the app runs in does.
const sound = (size = 3) =>
  ({ size, arrayBuffer: async () => new ArrayBuffer(size) }) as unknown as Blob;

describe("loadPeaks", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  function stubDecoder(samples: Float32Array) {
    const decodeAudioData = vi.fn(async () => ({
      numberOfChannels: 1,
      getChannelData: () => samples,
    }));
    const rates: number[] = [];
    // A class, since the loader constructs it with `new`.
    vi.stubGlobal(
      "OfflineAudioContext",
      class {
        decodeAudioData = decodeAudioData;
        constructor(_ch: number, _len: number, rate: number) {
          rates.push(rate);
        }
      },
    );
    return { decodeAudioData, rates };
  }

  it("decodes a sound once, at a low rate, and keeps its bars", async () => {
    const { decodeAudioData, rates } = stubDecoder(new Float32Array([0.25, 0.5]));
    const fetchBlob = vi.fn(async () => sound());
    const first = await loadPeaks("t:once", fetchBlob);
    const again = await loadPeaks("t:once", fetchBlob);
    expect(first?.length).toBe(48);
    expect(Math.max(...(first ?? []))).toBe(1);
    expect(again).toBe(first);
    expect(fetchBlob).toHaveBeenCalledTimes(1);
    expect(decodeAudioData).toHaveBeenCalledTimes(1);
    expect(rates).toEqual([8000]);
  });

  it("decodes one sound at a time, and a failed one doesn't stop the next", async () => {
    stubDecoder(new Float32Array([1]));
    let release: (b: Blob) => void = () => {};
    const slow = vi.fn(
      () =>
        new Promise<Blob>((r) => {
          release = r;
        }),
    );
    const broken = vi.fn(() => Promise.reject(new Error("offline")));
    const next = vi.fn(async () => sound());
    const a = loadPeaks("t:slow", slow);
    const b = loadPeaks("t:broken", broken);
    const c = loadPeaks("t:next", next);
    await Promise.resolve();
    await Promise.resolve();
    expect(slow).toHaveBeenCalled();
    expect(broken).not.toHaveBeenCalled();
    release(sound());
    expect(await a).not.toBeNull();
    expect(await b).toBeNull();
    expect((await c)?.length).toBe(48);
  });

  it("forgets a fetch that failed or stalled, so the next look tries again", async () => {
    const { decodeAudioData } = stubDecoder(new Float32Array([1]));
    expect(await loadPeaks("t:flaky", () => Promise.reject(new Error("offline")))).toBeNull();
    expect(await loadPeaks("t:flaky", async () => sound())).not.toBeNull();
    vi.useFakeTimers();
    let land: (b: Blob) => void = () => {};
    const stalled = loadPeaks(
      "t:stall",
      () =>
        new Promise<Blob>((r) => {
          land = r;
        }),
    );
    await vi.advanceTimersByTimeAsync(20_000);
    expect(await stalled).toBeNull();
    vi.useRealTimers();
    // Bytes that arrive after the deadline are dropped, never decoded beside the next job.
    const decodes = decodeAudioData.mock.calls.length;
    land(sound());
    await new Promise((r) => setTimeout(r, 0));
    expect(decodeAudioData.mock.calls.length).toBe(decodes);
    // The queue moved on, and the stalled sound is asked for again.
    expect(await loadPeaks("t:stall", async () => sound())).not.toBeNull();
  });

  it("remembers a sound it can't decode or afford, without fetching it again", async () => {
    const { decodeAudioData } = stubDecoder(new Float32Array([1]));
    decodeAudioData.mockRejectedValueOnce(new Error("bad audio"));
    const bad = vi.fn(async () => sound());
    expect(await loadPeaks("t:bad", bad)).toBeNull();
    expect(await loadPeaks("t:bad", bad)).toBeNull();
    expect(bad).toHaveBeenCalledTimes(1);
    expect(await loadPeaks("t:empty", async () => sound(0))).toBeNull();
    expect(await loadPeaks("t:huge", async () => sound(MAX_WAVE_BYTES + 1))).toBeNull();
  });

  it("falls back to a rate older engines accept, and gives up with no decoder", async () => {
    const rates: number[] = [];
    vi.stubGlobal(
      "OfflineAudioContext",
      class {
        decodeAudioData = async () => ({
          numberOfChannels: 1,
          getChannelData: () => new Float32Array([1]),
        });
        constructor(_ch: number, _len: number, rate: number) {
          rates.push(rate);
          if (rate < 22050) throw new Error("NotSupportedError");
        }
      },
    );
    expect(await loadPeaks("t:old", async () => sound())).not.toBeNull();
    expect(rates).toEqual([8000, 22050]);
    vi.stubGlobal("OfflineAudioContext", undefined);
    expect(await loadPeaks("t:none", async () => sound())).toBeNull();
  });
});
