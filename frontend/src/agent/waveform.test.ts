import { afterEach, describe, expect, it, vi } from "vitest";
import { loadPeaks, peaksOf } from "./waveform";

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
  });

  function stubDecoder(samples: Float32Array) {
    const close = vi.fn(() => Promise.resolve());
    const decodeAudioData = vi.fn(async () => ({
      numberOfChannels: 1,
      getChannelData: () => samples,
    }));
    // A class, since the loader constructs it with `new`.
    vi.stubGlobal(
      "AudioContext",
      class {
        decodeAudioData = decodeAudioData;
        close = close;
      },
    );
    return { decodeAudioData, close };
  }

  it("decodes a sound once and keeps its bars", async () => {
    const { decodeAudioData, close } = stubDecoder(new Float32Array([0.25, 0.5]));
    const fetchBlob = vi.fn(async () => sound());
    const first = await loadPeaks("t:once", fetchBlob);
    const again = await loadPeaks("t:once", fetchBlob);
    expect(first?.length).toBe(48);
    expect(Math.max(...(first ?? []))).toBe(1);
    expect(again).toBe(first);
    expect(fetchBlob).toHaveBeenCalledTimes(1);
    expect(decodeAudioData).toHaveBeenCalledTimes(1);
    // The context is let go: an open one holds the audio hardware.
    expect(close).toHaveBeenCalledTimes(1);
  });

  it("gives up quietly on a sound it can't fetch, decode or afford", async () => {
    const { decodeAudioData, close } = stubDecoder(new Float32Array([1]));
    decodeAudioData.mockRejectedValueOnce(new Error("bad audio"));
    expect(await loadPeaks("t:bad", async () => sound())).toBeNull();
    expect(close).toHaveBeenCalled();
    expect(await loadPeaks("t:offline", () => Promise.reject(new Error("offline")))).toBeNull();
    expect(await loadPeaks("t:empty", async () => sound(0))).toBeNull();
    expect(await loadPeaks("t:huge", async () => sound(41 * 1024 * 1024))).toBeNull();
  });
});
