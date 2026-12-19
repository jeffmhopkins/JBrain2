/* Hold-to-dictate's ear: the pure half of it, so the timing rules can be tested without a
 * microphone. `useDictation` feeds this the mic's samples and acts on what it reports.
 *
 * THE PHONE CUTS THE PHRASES, NOT THE BOX. Each pause ends a phrase, and each phrase goes to
 * the box's own speech-to-text (`POST /api/dictate`, Parakeet or whisper) as one short clip.
 * The words land a phrase at a time rather than word by word: the price of never sending the
 * owner's voice off the box, which a browser's built-in recognizer would (Chrome's goes to
 * Google). Cutting here also puts the silence that the spoken commands depend on in the one
 * place that measures it as it happens.
 *
 * THE COMMANDS ARE A WORD SAID ALONE BETWEEN SILENCES (owner, 2026-12-19: *"3s blank audio,
 * 'send', 3s blank audio submitted my turn"*). A phrase whose whole text is the word, after
 * `COMMAND_QUIET_MS` of quiet, is the command; anything else is dictation, so "send it to Mom"
 * mid-sentence is only ever text. Send and clear also wait out the same quiet AFTER the word,
 * which makes the wait an undo: speak again, or tap Cancel, and nothing happens. Pause, resume
 * and stop (which ends listening; the owner's later ask) act at once, so the first words after
 * a resume are never lost. While paused only resume and stop are heard, and with no quiet
 * needed before them: nothing else is being written down for them to be confused with.
 */

import { PANEL_RATE } from "./voiceMessage";

export const RATE = PANEL_RATE;

/** The longest phrase sent as one clip; matches `MAX_PHRASE_MS` in the box's `dictate.py`.
 *  A speaker who never pauses is cut here so the text still arrives. */
export const MAX_PHRASE_MS = 30_000;

/** Silence that ends a phrase. Short enough that the words land soon after a breath, long
 *  enough that the gap between two words is not a pause. */
export const PHRASE_END_MS = 700;

/** The quiet around a spoken command (the owner's "3s blank audio"). */
export const COMMAND_QUIET_MS = 3_000;

/** Audio kept from before speech is detected, so the first consonant is not clipped off. */
export const PREROLL_MS = 300;

/** Listening turns itself off after this long with nothing said (or paused). A mic left on in
 *  a pocket is the failure this guards against. */
export const IDLE_OFF_MS = 120_000;

/** While paused, only a phrase this short is transcribed: "resume" is one word, and a longer
 *  phrase is the room's conversation, which there is no reason to send anywhere. */
export const PAUSED_MAX_PHRASE_MS = 2_000;

const FRAME = (RATE * 20) / 1000; // 20 ms analysis frames
const FRAME_MS = 20;
// A burst of voice shorter than this is a click or a bump, not a word.
const MIN_VOICED_MS = 120;
// The floor of the speech gate, ~-40 dBFS RMS: a quiet room never opens it however the
// adaptive floor drifts.
const MIN_GATE = 0.01;
// Past this much of one phrase, the floor starts following the level (see `frame`).
const LONG_PHRASE_MS = 5_000;

export type Command = "send" | "pause" | "resume" | "clear" | "stop";

const COMMANDS: readonly Command[] = ["send", "pause", "resume", "clear", "stop"];

/** The command a transcribed phrase is, if its whole text is one command word. Engines add
 *  capitals and a full stop ("Send."), so both are ignored. */
export function parseCommand(text: string): Command | null {
  const word = text
    .toLowerCase()
    .replace(/[^a-z]+/g, " ")
    .trim();
  return (COMMANDS as readonly string[]).includes(word) ? (word as Command) : null;
}

export interface Phrase {
  /** 16 kHz mono s16, the box's one audio format. */
  pcm: Int16Array;
  startMs: number;
  endMs: number;
  /** Silence before it: since the last phrase ended, or since listening began. */
  quietBeforeMs: number;
}

/** Cuts a stream of 16 kHz samples into phrases at each pause.
 *
 *  The gate adapts: it sits at three times the room's own level, never below `MIN_GATE`,
 *  tracked on quiet frames and, slowly, through a long phrase, so a fan or a car does not
 *  read as an endless phrase. */
export class PhraseCutter {
  private floor = MIN_GATE / 3;
  private pending = new Float32Array(0);
  private preroll: Float32Array[] = [];
  private phrase: Float32Array[] | null = null;
  private phraseStart = 0;
  private voicedMs = 0;
  private lastVoice = 0;
  private lastEnd: number;
  private clock: number;
  /** The newest frame's level, 0..1, for the meter. */
  level = 0;

  constructor(startMs = 0) {
    this.clock = startMs;
    this.lastEnd = startMs;
  }

  /** When the last voiced frame was heard (or listening began). */
  get lastVoiceMs(): number {
    return Math.max(this.lastVoice, this.lastEnd);
  }

  /** Audio time heard so far, from `startMs`. */
  get nowMs(): number {
    return this.clock;
  }

  /** When the last phrase that held speech ended (or listening began). */
  get lastEndMs(): number {
    return this.lastEnd;
  }

  /** Voiced time in the phrase being heard now; 0 between phrases. */
  get speakingForMs(): number {
    return this.phrase ? this.voicedMs : 0;
  }

  /** Feed samples; returns any phrases that ended inside them. */
  push(samples: Float32Array): Phrase[] {
    const buf = new Float32Array(this.pending.length + samples.length);
    buf.set(this.pending);
    buf.set(samples, this.pending.length);
    const out: Phrase[] = [];
    let at = 0;
    for (; at + FRAME <= buf.length; at += FRAME) {
      const done = this.frame(buf.subarray(at, at + FRAME));
      if (done) out.push(done);
    }
    this.pending = buf.slice(at);
    return out;
  }

  /** End a phrase in progress now (listening stopped), returning it if it held speech. */
  flush(): Phrase | null {
    return this.phrase ? this.close(this.clock) : null;
  }

  private frame(f: Float32Array): Phrase | null {
    let sum = 0;
    for (const s of f) sum += s * s;
    const rms = Math.sqrt(sum / f.length);
    this.level = Math.min(1, rms * 8);
    const gate = Math.max(MIN_GATE, this.floor * 3);
    const voiced = rms >= gate;
    this.clock += FRAME_MS;
    const now = this.clock;
    const copy = f.slice();

    if (!voiced && !this.phrase) this.floor = this.floor * 0.95 + rms * 0.05;
    // A steady noise that starts loud (a fan switched on, a car) is "voiced" from its first
    // frame, so the quiet-frame update above never sees it. Inside a long phrase the floor
    // also creeps up, slowly (a ~10 s time constant), until the gate rises past the noise and
    // the phrase ends; speech, which dips between words, is only ever split, never lost.
    else if (this.phrase && now - this.phraseStart > LONG_PHRASE_MS) {
      this.floor = this.floor * 0.998 + rms * 0.002;
    }

    if (this.phrase) {
      this.phrase.push(copy);
      if (voiced) {
        this.voicedMs += FRAME_MS;
        this.lastVoice = now;
      }
      if (now - this.lastVoice >= PHRASE_END_MS || now - this.phraseStart >= MAX_PHRASE_MS) {
        return this.close(now);
      }
      return null;
    }

    this.preroll.push(copy);
    while (this.preroll.length * FRAME_MS > PREROLL_MS) this.preroll.shift();
    if (voiced) {
      this.phrase = this.preroll;
      this.preroll = [];
      this.phraseStart = now - this.phrase.length * FRAME_MS;
      this.voicedMs = FRAME_MS;
      this.lastVoice = now;
    }
    return null;
  }

  private close(now: number): Phrase | null {
    const frames = this.phrase ?? [];
    const start = this.phraseStart;
    const quietBeforeMs = Math.max(0, start - this.lastEnd);
    const voicedMs = this.voicedMs;
    this.phrase = null;
    this.voicedMs = 0;
    if (voicedMs < MIN_VOICED_MS) return null;
    // The trailing silence that closed the phrase is not part of it: the next phrase's quiet
    // is counted from the last word, which is what a person means by "a pause".
    const endMs = Math.min(now, this.lastVoice + FRAME_MS);
    this.lastEnd = endMs;
    return { pcm: toPcm16(frames), startMs: start, endMs, quietBeforeMs };
  }
}

function toPcm16(frames: Float32Array[]): Int16Array {
  const n = frames.reduce((a, f) => a + f.length, 0);
  const out = new Int16Array(n);
  let i = 0;
  for (const f of frames) {
    for (const s of f) out[i++] = Math.max(-1, Math.min(1, s)) * 0x7fff;
  }
  return out;
}

/** Streams the mic's own rate down to 16 kHz, chunk by chunk, carrying its position across
 *  chunks so the joins add no clicks. Linear, like `toPanelPcm`, for the same reason: Safari
 *  will not run an audio context at 16 kHz, and for speech the difference is inaudible. */
export class Downsampler {
  private readonly step: number;
  private pos = 0;
  private last = 0;

  constructor(fromRate: number) {
    this.step = fromRate / RATE;
  }

  push(input: Float32Array): Float32Array {
    if (this.step === 1) return input.slice();
    const out: number[] = [];
    // `pos` is measured from the sample before this chunk (`last`), at index -1.
    while (this.pos < input.length) {
      const i = Math.floor(this.pos);
      const frac = this.pos - i;
      const a = i === 0 ? this.last : (input[i - 1] ?? 0);
      const b = input[i] ?? 0;
      out.push(a + (b - a) * frac);
      this.pos += this.step;
    }
    this.pos -= input.length;
    this.last = input[input.length - 1] ?? this.last;
    return Float32Array.from(out);
  }
}

export type DictationState = "off" | "listening" | "paused";

/** What a phrase's words mean, given the state they were heard in. */
export type Heard =
  | { kind: "text"; text: string }
  | { kind: "command"; command: Command }
  | { kind: "ignore" };

export function interpret(text: string, phrase: Phrase, state: DictationState): Heard {
  const command = parseCommand(text);
  if (state === "paused") {
    return command === "resume" || command === "stop"
      ? { kind: "command", command }
      : { kind: "ignore" };
  }
  if (command && command !== "resume" && phrase.quietBeforeMs >= COMMAND_QUIET_MS) {
    return { kind: "command", command };
  }
  const words = text.trim();
  return words ? { kind: "text", text: words } : { kind: "ignore" };
}

/** Whether a phrase is worth sending to the box at all in this state. */
export function worthHearing(phrase: Phrase, state: DictationState): boolean {
  return state !== "paused" || phrase.endMs - phrase.startMs <= PAUSED_MAX_PHRASE_MS;
}

/** Where a phrase lands in the composer: at the cursor (owner, 2026-12-19: *"If cursor is in a
 *  word, transcription replaces it"*). A selection is replaced; a cursor strictly inside a word
 *  replaces that word, so a misheard word is fixed by tapping into it and saying it again; a
 *  cursor between words, or at either end of one, inserts there with a space either side. The
 *  caret comes back just after the phrase, so the next phrase follows on from it. */
export function placePhrase(
  text: string,
  selStart: number,
  selEnd: number,
  phrase: string,
): { text: string; caret: number } {
  let from = Math.max(0, Math.min(selStart, text.length));
  let to = Math.max(from, Math.min(selEnd, text.length));
  if (from === to && isWord(text[from - 1]) && isWord(text[from])) {
    while (from > 0 && isWord(text[from - 1])) from--;
    while (to < text.length && isWord(text[to])) to++;
  }
  const before = text.slice(0, from);
  const after = text.slice(to);
  const lead = before === "" || /\s$/.test(before) ? "" : " ";
  const trail = after === "" || /^\s/.test(after) ? "" : " ";
  // An engine ends every phrase with a full stop; dropped into the middle of a sentence, it
  // would split the sentence in two.
  const words = /^\s*[\p{L}\p{N}]/u.test(after) ? phrase.replace(/\.$/, "") : phrase;
  const head = before + lead + words;
  return { text: head + trail + after, caret: head.length };
}

function isWord(ch: string | undefined): boolean {
  return ch !== undefined && /[\p{L}\p{N}'’]/u.test(ch);
}
