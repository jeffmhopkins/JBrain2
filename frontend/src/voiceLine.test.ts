import { afterEach, describe, expect, it, vi } from "vitest";
import { RATE } from "./dictation";
import {
  CLIP_EVERY_S,
  CLIP_S,
  CLONE_RATE,
  ClipCutter,
  SpeechCount,
  startCloneLine,
  startLine,
  takeToWav,
} from "./voiceLine";

// A line read to teach a voice: what the box is sent (a 16 kHz mono 16-bit WAV, leveled) and
// the sheet's count of seconds of speech, which only a voice moves.

function tone(secs: number, amp: number): Float32Array {
  const n = Math.round(secs * RATE);
  const out = new Float32Array(n);
  for (let i = 0; i < n; i++) out[i] = amp * Math.sin((2 * Math.PI * 220 * i) / RATE);
  return out;
}

function read(b: Blob): Promise<ArrayBuffer> {
  return new Promise((resolve) => {
    const r = new FileReader();
    r.onload = () => resolve(r.result as ArrayBuffer);
    r.readAsArrayBuffer(b);
  });
}

describe("takeToWav", () => {
  it("joins the chunks into one 16 kHz mono 16-bit WAV, leveled toward full scale", async () => {
    const wav = takeToWav([tone(0.5, 0.1), tone(0.5, 0.1)]);
    expect(wav.type).toBe("audio/wav");
    const v = new DataView(await read(wav));
    expect(String.fromCharCode(v.getUint8(0), v.getUint8(1), v.getUint8(2), v.getUint8(3))).toBe(
      "RIFF",
    );
    expect(v.getUint16(22, true)).toBe(1);
    expect(v.getUint32(24, true)).toBe(16_000);
    expect(v.getUint16(34, true)).toBe(16);
    expect(v.getUint32(40, true)).toBe(RATE * 2);
    let peak = 0;
    for (let i = 44; i < v.byteLength; i += 2) peak = Math.max(peak, Math.abs(v.getInt16(i, true)));
    expect(peak / 32767).toBeGreaterThan(0.8);
    expect(peak / 32767).toBeLessThanOrEqual(0.9);
  });
});

describe("SpeechCount", () => {
  it("counts voice, through a pause, and not the quiet room", () => {
    const c = new SpeechCount();
    c.push(tone(1, 0.0005));
    expect(c.speech).toBe(0);
    c.push(tone(1, 0.3));
    expect(c.level).toBeGreaterThan(0.5);
    expect(c.speech).toBeGreaterThan(0.9);
    c.push(tone(1, 0.0005));
    c.push(tone(1, 0.3));
    expect(c.speech).toBeGreaterThan(1.9);
    expect(c.speech).toBeLessThan(3);
  });
});

describe("ClipCutter", () => {
  // Pushed as the mic hands chunks up, about a quarter second at a time.
  function feed(c: ClipCutter, a: Float32Array) {
    const out = [];
    for (let at = 0; at < a.length; at += 4096) out.push(...c.push(a.subarray(at, at + 4096)));
    return out;
  }

  it("sends the last few seconds every second and a half of talk, and nothing for the room", () => {
    const c = new ClipCutter();
    expect(feed(c, tone(2, 0.0005))).toEqual([]);
    const clips = feed(c, tone(6, 0.3));
    expect(c.talking).toBe(true);
    // One every CLIP_EVERY_S, give or take the chunk the gate opened in.
    expect(clips.length).toBeGreaterThanOrEqual(Math.floor(6 / CLIP_EVERY_S) - 1);
    expect(clips.length).toBeLessThanOrEqual(Math.floor(6 / CLIP_EVERY_S));
    for (const k of clips) {
      expect(k.wav.size).toBeLessThanOrEqual(44 + CLIP_S * RATE * 2);
      expect(k.speech).toBeLessThanOrEqual(CLIP_S);
    }
    expect(clips.at(-1)?.wav.size).toBe(44 + CLIP_S * RATE * 2);
    expect(feed(c, tone(1, 0.0005))).toEqual([]);
    expect(c.talking).toBe(false);
  });

  it("sends a short phrase once it ends, and a cough not at all", async () => {
    const c = new ClipCutter();
    feed(c, tone(1, 0.0005));
    expect(feed(c, tone(0.3, 0.3))).toEqual([]);
    expect(feed(c, tone(1, 0.0005))).toEqual([]);
    expect(feed(c, tone(1.4, 0.3))).toEqual([]);
    const ended = feed(c, tone(1, 0.0005));
    expect(ended.length).toBe(1);
    expect(ended[0]?.speech).toBeGreaterThan(1.2);
    // The phrase itself, not the pause that closed it: most of the clip is the tone.
    const v = new DataView(await read(ended[0]?.wav as Blob));
    let peak = 0;
    for (let i = 44; i < v.byteLength; i += 2) peak = Math.max(peak, Math.abs(v.getInt16(i, true)));
    let loud = 0;
    let n = 0;
    for (let i = 44; i < v.byteLength; i += 2, n++) {
      if (Math.abs(v.getInt16(i, true)) > peak * 0.3) loud++;
    }
    expect(loud / n).toBeGreaterThan(0.55);
  });
});

describe("startCloneLine", () => {
  afterEach(() => vi.unstubAllGlobals());

  // A 48 kHz mic: what the take is sampled down to, and what the browser was asked for.
  function rig() {
    const asked: MediaStreamConstraints[] = [];
    let feed: ((buf: Float32Array) => void) | null = null;
    class Ctx {
      sampleRate = 48_000;
      destination = {};
      createMediaStreamSource() {
        return { connect: () => {}, disconnect: () => {} };
      }
      createScriptProcessor() {
        const tap = {
          onaudioprocess: null as null | ((ev: unknown) => void),
          connect: () => {},
          disconnect: () => {},
        };
        feed = (buf) => tap.onaudioprocess?.({ inputBuffer: { getChannelData: () => buf } });
        return tap;
      }
      resume() {
        return Promise.resolve();
      }
      close() {
        return Promise.resolve();
      }
    }
    vi.stubGlobal("AudioContext", Ctx);
    vi.stubGlobal("navigator", {
      mediaDevices: {
        getUserMedia: async (c: MediaStreamConstraints) => {
          asked.push(c);
          return { getTracks: () => [{ stop: () => {} }] };
        },
      },
    });
    return { asked, push: (b: Float32Array) => feed?.(b) };
  }

  it("takes the mic as it hears, at Qwen3's 24 kHz", async () => {
    const { asked, push } = rig();
    const rec = await startCloneLine(
      () => {},
      () => {},
    );
    push(new Float32Array(48_000).fill(0.1));
    const v = new DataView(await read(rec.stop().wav));
    expect(asked[0]?.audio).toEqual({
      echoCancellation: false,
      noiseSuppression: false,
      autoGainControl: false,
    });
    expect(v.getUint32(24, true)).toBe(CLONE_RATE);
    expect((v.byteLength - 44) / 2).toBe(CLONE_RATE);
  });

  it("leaves a GrowBot line at 16 kHz with the browser's cleanup", async () => {
    const { asked, push } = rig();
    const rec = await startLine(
      () => {},
      () => {},
    );
    push(new Float32Array(48_000).fill(0.1));
    const v = new DataView(await read(rec.stop().wav));
    expect(asked[0]?.audio).toBe(true);
    expect(v.getUint32(24, true)).toBe(RATE);
  });
});
