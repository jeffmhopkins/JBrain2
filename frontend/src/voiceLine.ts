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

import { Downsampler, PhraseCutter, RATE } from "./dictation";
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

export type StartLine = (onTick: LineTick, onLost: () => void) => Promise<LineRecorder>;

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

/** The samples heard, as the 16-bit WAV the box takes, levelled as a voice message is. */
export function takeToWav(chunks: Float32Array[]): Blob {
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
  return wavFromPcm16(pcm.buffer, RATE);
}

/** Seconds of speech in what the cutter has heard: every closed phrase plus the open one. */
export class SpeechCount {
  private readonly cutter = new PhraseCutter(0);
  private closedMs = 0;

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

/** Ask for the mic and start a take. Rejects when the mic is refused; the caller says so. */
export const startLine: StartLine = async (onTick, onLost) => {
  const Ctx = audioCtor();
  if (!Ctx) throw new Error("This browser can't record");
  const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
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
  const count = new SpeechCount();
  const chunks: Float32Array[] = [];
  let open = true;
  tap.onaudioprocess = (ev) => {
    if (!open) return;
    const s = down.push(ev.inputBuffer.getChannelData(0));
    chunks.push(s);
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
      return { wav: takeToWav(chunks), speech: count.speech };
    },
  };
};
