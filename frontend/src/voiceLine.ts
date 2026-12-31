/* One line read aloud to teach the GrowBot a voice (the Voices tab, docs/plans/VOICE_ID_PLAN.md
 * V2): the mic's audio taken down to 16 kHz mono as it arrives, a level and a count of seconds
 * of speech for the sheet's meter, and the take as the 16-bit WAV the box's
 * `POST /api/growbot/voices/{id}/samples` reads.
 *
 * Built from hold-to-dictate's parts rather than a third recorder: `Downsampler` for the rate
 * (Safari won't run a context at 16 kHz), `PhraseCutter` for the speech gate, so "seconds of
 * speech" means here what it means to dictation, and `wavFromPcm16` for the file. Not
 * `voiceMessage.startRecording`: a MediaRecorder hands back nothing until it stops, and the
 * meter and the speech count are needed while the person reads.
 */

import { Downsampler, type Gate, PhraseCutter, RATE } from "./dictation";
import { wavFromPcm16 } from "./doorTalk";
import { normalisingGain } from "./voiceMessage";

export interface LineTake {
  wav: Blob;
  /** Seconds of speech the gate heard, which the box's own count of voice is close to. */
  speech: number;
}

export interface LineRecorder {
  /** Stop, release the mic, and hand back the take. */
  stop: () => LineTake;
  /** Release the mic and keep nothing. */
  cancel: () => void;
}

/** Each audio chunk: the level now (0..1) and seconds of speech so far. */
export type LineTick = (level: number, speech: number) => void;

export type StartLine = (
  onTick: LineTick,
  onLost: () => void,
  /** Each chunk at 16 kHz, for a caller that keeps its own; the take is then left empty. */
  onSamples?: (samples: Float32Array) => void,
) => Promise<LineRecorder>;

type Ctor = typeof AudioContext;

function audioCtor(): Ctor | undefined {
  const w = window as unknown as { AudioContext?: Ctor; webkitAudioContext?: Ctor };
  return w.AudioContext ?? w.webkitAudioContext;
}

export function lineSupported(): boolean {
  return (
    typeof navigator !== "undefined" &&
    !!navigator.mediaDevices?.getUserMedia &&
    typeof window !== "undefined" &&
    !!audioCtor()
  );
}

/** A cloned voice's recording rate: Qwen3-TTS hears at 24 kHz, and a 16 kHz take loses the top
 *  of the voice (its breath and edge), which a clone then cannot copy. */
export const CLONE_RATE = 24000;

/** The samples heard, as the 16-bit WAV the box takes, leveled as a voice message is. */
export function takeToWav(chunks: Float32Array[], rate: number = RATE): Blob {
  const n = chunks.reduce((a, c) => a + c.length, 0);
  const all = new Float32Array(n);
  let at = 0;
  for (const c of chunks) {
    all.set(c, at);
    at += c.length;
  }
  const gain = normalisingGain(all);
  const pcm = new Int16Array(n);
  for (let i = 0; i < n; i++) {
    const v = (all[i] ?? 0) * gain;
    pcm[i] = Math.round((v > 1 ? 1 : v < -1 ? -1 : v) * 32767);
  }
  return wavFromPcm16(pcm.buffer, rate);
}

/** Seconds of speech in what the cutter has heard: every closed phrase plus the open one. */
export class SpeechCount {
  private readonly cutter: PhraseCutter;
  private closedMs = 0;

  /** `gate` low for a raw mic: with the browser's gain off, a voice arrives quieter. */
  constructor(gate?: Gate) {
    this.cutter = new PhraseCutter(0, gate);
  }

  push(samples: Float32Array): void {
    for (const p of this.cutter.push(samples)) this.closedMs += p.endMs - p.startMs;
  }

  get level(): number {
    return this.cutter.level;
  }

  get speech(): number {
    return (this.closedMs + this.cutter.speakingForMs) / 1000;
  }
}

interface LineOptions {
  /** The take's rate; the meter and the speech count stay at 16 kHz either way. */
  rate: number;
  /** The mic as it hears, with the browser's echo canceling, noise suppression and automatic
   *  gain off: they reshape a voice, and a clone copies the reshaping. */
  raw: boolean;
}

function lineStarter({ rate, raw }: LineOptions): StartLine {
  return async (onTick, onLost, onSamples) => {
    const Ctx = audioCtor();
    if (!Ctx) throw new Error("This browser can't record");
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: raw
        ? { echoCancellation: false, noiseSuppression: false, autoGainControl: false }
        : true,
    });
    const release = () => {
      for (const t of stream.getTracks()) t.stop();
    };
    let ctx: AudioContext | null = null;
    let source: MediaStreamAudioSourceNode;
    let tap: ScriptProcessorNode;
    try {
      ctx = new Ctx();
      source = ctx.createMediaStreamSource(stream);
      // A ScriptProcessor, as dictation's: one chunk at a time is all a meter needs.
      tap = ctx.createScriptProcessor(4096, 1, 1);
    } catch (e) {
      // A browser out of audio contexts (iOS caps them) must not keep the mic it granted.
      release();
      void ctx?.close();
      throw e;
    }
    const down = new Downsampler(ctx.sampleRate);
    const keep = rate === RATE ? null : new Downsampler(ctx.sampleRate, rate);
    const count = new SpeechCount(raw ? "low" : undefined);
    const chunks: Float32Array[] = [];
    let open = true;
    tap.onaudioprocess = (ev) => {
      if (!open) return;
      const input = ev.inputBuffer.getChannelData(0);
      const s = down.push(input);
      if (onSamples) {
        // A listener runs for minutes; it keeps its own few seconds, not the whole take.
        onSamples(s);
        return;
      }
      chunks.push(keep ? keep.push(input) : s);
      count.push(s);
      onTick(count.level, count.speech);
    };
    source.connect(tap);
    // A processor that reaches no destination is never run by Chrome; its output is silence.
    tap.connect(ctx.destination);
    void ctx.resume?.();
    const close = () => {
      if (!open) return;
      open = false;
      tap.onaudioprocess = null;
      source.disconnect();
      tap.disconnect();
      release();
      void ctx?.close();
    };
    for (const t of stream.getTracks()) {
      t.addEventListener?.("ended", () => {
        if (!open) return;
        close();
        onLost();
      });
    }
    return {
      cancel: close,
      stop: () => {
        close();
        return { wav: takeToWav(chunks, rate), speech: count.speech };
      },
    };
  };
}

/** Ask for the mic and start a take. Rejects when the mic is refused; the caller says so. */
export const startLine: StartLine = lineStarter({ rate: RATE, raw: false });

/** startLine for a cloned voice: a 24 kHz take of the mic as it hears. */
export const startCloneLine: StartLine = lineStarter({ rate: CLONE_RATE, raw: true });

/** A clip of whoever is talking now, for *Test recognition*. */
export interface HeardClip {
  wav: Blob;
  /** Seconds of speech the gate heard in it. */
  speech: number;
}

export interface Listener {
  /** Release the mic. */
  stop: () => void;
}

/** Each audio chunk: the level now (0..1) and whether someone is talking. */
export type ListenTick = (level: number, talking: boolean) => void;

export type StartListen = (
  onTick: ListenTick,
  onClip: (clip: HeardClip) => void,
  onLost: () => void,
) => Promise<Listener>;

/** The newest stretch of talk a clip holds: long enough to know a voice, short enough that when
 *  the next person starts, the clip is theirs a moment later. */
export const CLIP_S = 3;
/** Talk heard before the first clip of a stretch is sent, and between clips while it goes on. */
export const CLIP_EVERY_S = 1.5;

/** Cuts a stream of 16 kHz samples into the clips *Test recognition* sends: every CLIP_EVERY_S
 *  of talk, the last CLIP_S of audio; and when a phrase ends before its first clip, the phrase. */
export class ClipCutter {
  private readonly cutter = new PhraseCutter(0);
  private ring: Float32Array[] = [];
  private ringN = 0;
  /** Talk (ms) in the current phrase when its last clip went. */
  private sentAt = 0;
  private sentInPhrase = false;

  get level(): number {
    return this.cutter.level;
  }

  get talking(): boolean {
    return this.cutter.speakingForMs > 0;
  }

  push(samples: Float32Array): HeardClip[] {
    this.ring.push(samples);
    this.ringN += samples.length;
    const keep = (CLIP_S + 1) * RATE;
    while (this.ring.length > 1 && this.ringN - (this.ring[0]?.length ?? 0) >= keep) {
      this.ringN -= this.ring.shift()?.length ?? 0;
    }
    const out: HeardClip[] = [];
    for (const p of this.cutter.push(samples)) {
      const ms = p.endMs - p.startMs;
      if (!this.sentInPhrase && ms >= CLIP_EVERY_S * 1000) {
        // The phrase's own samples up to its last word: by the time the cutter closes it, the
        // ring's tail (and the phrase's) is the pause that ended it.
        const end = Math.min(p.pcm.length, Math.round((ms * RATE) / 1000));
        const keep = p.pcm.subarray(Math.max(0, end - CLIP_S * RATE), end);
        const f = new Float32Array(keep.length);
        for (let i = 0; i < keep.length; i++) f[i] = (keep[i] ?? 0) / 32768;
        out.push({ wav: takeToWav([f]), speech: Math.min(CLIP_S, ms / 1000) });
      }
      this.sentAt = 0;
      this.sentInPhrase = false;
    }
    const talk = this.cutter.speakingForMs;
    if (talk - this.sentAt >= CLIP_EVERY_S * 1000) {
      this.sentAt = talk;
      this.sentInPhrase = true;
      out.push(this.clip(CLIP_S, Math.min(CLIP_S, talk / 1000)));
    }
    return out;
  }

  private clip(seconds: number, speech: number): HeardClip {
    const want = Math.round(seconds * RATE);
    const tail: Float32Array[] = [];
    let n = 0;
    for (let i = this.ring.length - 1; i >= 0 && n < want; i--) {
      const c = this.ring[i] as Float32Array;
      const take = c.length <= want - n ? c : c.subarray(c.length - (want - n));
      tail.unshift(take);
      n += take.length;
    }
    return { wav: takeToWav(tail), speech };
  }
}

/** Ask for the mic and listen until stopped, handing up a clip of whoever is talking. */
export const startListen: StartListen = async (onTick, onClip, onLost) => {
  let cutter: ClipCutter | null = null;
  const rec = await startLine(
    () => undefined,
    onLost,
    (s) => {
      cutter ??= new ClipCutter();
      for (const c of cutter.push(s)) onClip(c);
      onTick(cutter.level, cutter.talking);
    },
  );
  return { stop: rec.cancel };
};
