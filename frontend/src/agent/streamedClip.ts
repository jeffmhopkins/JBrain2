// A read-aloud clip played while the box is still rendering it. A Qwen3 voice takes about a
// third of a clip's length to render, and an <audio> element of a Blob waits out all of it
// before the first word; the box streams the frames as Gufo writes them, so this reads the
// response body as it lands and schedules each stretch on Web Audio. A whole WAV (Kokoro, a
// voice with effects, a Qwen3 voice Kokoro stood in for) arrives through the same reader and
// plays the same way.

/** What read-aloud's queue drives on whichever clip is playing: an <audio> or a stream. */
export interface ClipPlayer {
  play(): Promise<void>;
  pause(): void;
}

// One context for the page: a phone allows only a few, and clips play one at a time. It runs
// at the box's rate, so a stretch isn't resampled on its own and can't click at its edges.
const BOX_RATE = 24000;
let shared: AudioContext | null = null;
// A tap has asked the context to start: from then on it may run without one.
let unlocked = false;
function context(): AudioContext {
  if (!shared) {
    try {
      shared = new AudioContext({ sampleRate: BOX_RATE });
    } catch {
      shared = new AudioContext();
    }
  }
  return shared;
}

// Stretches shorter than this wait for more, so a run of tiny network reads doesn't become
// hundreds of buffers; the stream's end flushes whatever is left.
const MIN_FRAMES = 4800;
// What is held before the first stretch plays: a render that briefly falls behind then eats
// into this instead of into the speech.
const START_FRAMES = BOX_RATE * 0.3;
// How long play() waits for the context to start: a page that may not start sound leaves
// resume() pending forever rather than refusing.
const RESUME_WAIT_MS = 1500;
// Lead time for a stretch scheduled from silence: a stretch started "now" clicks in late.
const START_S = 0.03;
const UNKNOWN = 0xffffffff;

interface Format {
  rate: number;
  channels: number;
  // Bytes of PCM the header promises; UNKNOWN when the box streams it.
  size: number;
}

/** The format and where the samples start, or null until enough of the header has arrived.
 * Throws on a body that is not 16-bit PCM WAV. */
export function readWavHeader(bytes: Uint8Array): { format: Format; offset: number } | null {
  if (bytes.length < 12) return null;
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const tag = (at: number) => String.fromCharCode(...bytes.subarray(at, at + 4));
  if (tag(0) !== "RIFF" || tag(8) !== "WAVE") throw new Error("not a WAV");
  let at = 12;
  let rate = 0;
  let channels = 0;
  while (at + 8 <= bytes.length) {
    const id = tag(at);
    const size = view.getUint32(at + 4, true);
    if (id === "data") {
      if (!rate) throw new Error("no format before the samples");
      return { format: { rate, channels, size }, offset: at + 8 };
    }
    if (at + 8 + size > bytes.length) return null;
    if (id === "fmt ") {
      if (view.getUint16(at + 8, true) !== 1 || view.getUint16(at + 22, true) !== 16)
        throw new Error("not 16-bit PCM");
      channels = view.getUint16(at + 10, true);
      rate = view.getUint32(at + 12, true);
    }
    at += 8 + size + (size % 2);
  }
  return null;
}

export class StreamedClip implements ClipPlayer {
  onended: (() => void) | null = null;
  /** Settles when the first audio is in hand (a failed render before any rejects), so the
   * queue can still fall back to the device's voice. */
  readonly ready: Promise<void>;
  private readonly abort = new AbortController();
  private format: Format | null = null;
  private head = new Uint8Array(0);
  private carry: Uint8Array | null = null;
  private pending: Float32Array[] = [];
  private pendingFrames = 0;
  private remaining = UNKNOWN;
  private readonly sources = new Set<AudioBufferSourceNode>();
  private nextAt = 0;
  private scheduledFrames = 0;
  private started = false;
  private held = false;
  private done = false;
  private stopped = false;
  private ended = false;

  constructor(open: (signal: AbortSignal) => Promise<Response>) {
    this.ready = new Promise<void>((resolve, reject) => {
      void this.read(open, resolve, reject);
    });
    // The queue awaits `ready`; a later failure only ends the clip.
    this.ready.catch(() => {});
  }

  private async read(
    open: (signal: AbortSignal) => Promise<Response>,
    resolve: () => void,
    reject: (e: unknown) => void,
  ): Promise<void> {
    let first = true;
    try {
      const response = await open(this.abort.signal);
      if (!response.body) {
        this.take(new Uint8Array(await response.arrayBuffer()));
      } else {
        const reader = response.body.getReader();
        for (;;) {
          const { done, value } = await reader.read();
          if (done || this.stopped) break;
          if (value) this.take(value);
          if (first && this.pendingFrames + this.scheduledFrames > 0) {
            first = false;
            resolve();
          }
        }
      }
      this.done = true;
      this.flush(true);
      if (first) {
        if (this.pendingFrames + this.scheduledFrames > 0 || this.stopped) resolve();
        else reject(new Error("no audio"));
      }
      this.maybeEnd();
    } catch (e) {
      this.done = true;
      if (first) reject(e);
      else {
        // Cut mid-clip: play what came, then end, as a short clip would.
        this.flush(true);
        this.maybeEnd();
      }
    }
  }

  private take(chunk: Uint8Array): void {
    let bytes = chunk;
    if (!this.format) {
      const joined = new Uint8Array(this.head.length + bytes.length);
      joined.set(this.head);
      joined.set(bytes, this.head.length);
      const header = readWavHeader(joined);
      if (!header) {
        this.head = joined;
        return;
      }
      this.format = header.format;
      this.remaining = header.format.size;
      this.head = new Uint8Array(0);
      bytes = joined.subarray(header.offset);
    }
    if (this.remaining !== UNKNOWN) {
      bytes = bytes.subarray(0, Math.min(bytes.length, this.remaining));
      this.remaining -= bytes.length;
    }
    if (this.carry) {
      const joined = new Uint8Array(this.carry.length + bytes.length);
      joined.set(this.carry);
      joined.set(bytes, this.carry.length);
      bytes = joined;
      this.carry = null;
    }
    const frameBytes = 2 * this.format.channels;
    const whole = bytes.length - (bytes.length % frameBytes);
    if (whole < bytes.length) this.carry = bytes.slice(whole);
    if (!whole) return;
    const view = new DataView(bytes.buffer, bytes.byteOffset, whole);
    const samples = new Float32Array(whole / 2);
    for (let i = 0; i < samples.length; i++) samples[i] = view.getInt16(i * 2, true) / 32768;
    this.pending.push(samples);
    this.pendingFrames += samples.length / this.format.channels;
    this.flush(false);
  }

  private flush(all: boolean): void {
    const format = this.format;
    if (!format || !this.started || this.stopped || !this.pendingFrames) return;
    const want = this.scheduledFrames ? MIN_FRAMES : START_FRAMES;
    if (!all && this.pendingFrames < want) return;
    const ctx = context();
    const frames = this.pendingFrames;
    const buffer = ctx.createBuffer(format.channels, frames, format.rate);
    const channels = Array.from({ length: format.channels }, (_, c) => buffer.getChannelData(c));
    let frame = 0;
    for (const part of this.pending) {
      for (let i = 0; i < part.length; i += format.channels) {
        for (let c = 0; c < format.channels; c++) {
          const out = channels[c];
          if (out) out[frame] = part[i + c] ?? 0;
        }
        frame += 1;
      }
    }
    this.pending = [];
    this.pendingFrames = 0;
    const source = ctx.createBufferSource();
    source.buffer = buffer;
    source.connect(ctx.destination);
    // Back to back with the stretch before, or just ahead of now after a stall.
    const at = Math.max(this.nextAt, ctx.currentTime + START_S);
    source.start(at);
    this.nextAt = at + frames / format.rate;
    this.scheduledFrames += frames;
    this.sources.add(source);
    source.onended = () => {
      this.sources.delete(source);
      this.maybeEnd();
    };
  }

  private maybeEnd(): void {
    if (this.ended || this.stopped || !this.started || !this.done) return;
    if (this.pendingFrames || this.sources.size) return;
    this.ended = true;
    this.onended?.();
  }

  async play(): Promise<void> {
    if (this.stopped) throw new Error("stopped");
    this.held = false;
    const ctx = context();
    if (ctx.state !== "running") {
      let timer: ReturnType<typeof setTimeout> | undefined;
      await Promise.race([
        ctx.resume(),
        new Promise<void>((r) => {
          timer = setTimeout(r, RESUME_WAIT_MS);
        }),
      ]).finally(() => clearTimeout(timer));
    }
    // Refused, as <audio> refuses a play() the page may not make.
    if (ctx.state !== "running") throw new Error("audio not allowed");
    // Paused while it waited: interrupted, as <audio> rejects a play() a pause cuts short.
    if (this.held) throw new Error("paused");
    if (!this.started) {
      this.started = true;
      // A clip still rendering holds its first START_FRAMES; one that has all arrived plays now.
      this.flush(this.done);
      this.maybeEnd();
    }
  }

  /** Holds the clip where it is; play() carries on from there. Clips play one at a time, so
   * holding the page's context holds only this one. */
  pause(): void {
    if (this.stopped) return;
    this.held = true;
    if (this.started && shared && shared.state === "running") void shared.suspend();
  }

  /** Ends it for good: no more audio, no `onended`, and the box stops rendering for nobody.
   * A clip held paused gives the context back running, so the next clip needs no tap. */
  stop(): void {
    if (this.stopped) return;
    this.stopped = true;
    // Whatever its state reads: a suspend asked a moment ago may not have settled yet.
    if (this.held && this.started && shared) void shared.resume();
    this.held = false;
    this.abort.abort();
    for (const source of this.sources) {
      source.onended = null;
      try {
        source.stop();
      } catch {
        /* never started */
      }
    }
    this.sources.clear();
    this.pending = [];
    this.pendingFrames = 0;
  }
}

/** Lets the page's context make sound: call it from a tap, since a phone starts Web Audio only
 * from one. Auto-played clips after that need no tap. */
export function primeStream(): void {
  if (!canStream()) return;
  try {
    // On an iPhone Web Audio follows the ring switch unless the page says it plays media, as
    // <audio> does; without it a phone on silent would read Qwen3 voices to no one.
    const session = (navigator as Navigator & { audioSession?: { type: string } }).audioSession;
    if (session && session.type === "auto") session.type = "playback";
    void context().resume();
    unlocked = true;
  } catch {
    /* no audio device: clips fall back as any failed render does */
  }
}

/** Whether a clip may stream now: the page can, and a tap has let its context start. Before
 * that (an answer read out with no tap yet), clips take the whole-WAV path, which <audio>
 * plays under the same rules it always has. */
export function streamReady(): boolean {
  return canStream() && (unlocked || shared?.state === "running");
}

/** Whether this page can play a streamed clip (Web Audio and a readable fetch body). */
export function canStream(): boolean {
  return typeof AudioContext !== "undefined" && typeof ReadableStream !== "undefined";
}
