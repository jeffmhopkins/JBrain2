/* Hold-to-dictate's ear: the pure half of it, so the timing rules can be tested without a
 * microphone. `useDictation` feeds this the mic's samples and acts on what it reports.
 *
 * THE PHONE CUTS THE PHRASES, NOT THE BOX. Each pause ends a phrase, and each phrase goes to
 * the box's own speech-to-text (`POST /api/dictate`, Parakeet) as one short clip.
 * The words land a phrase at a time rather than word by word: the price of never sending the
 * owner's voice off the box, which a browser's built-in recognizer would (Chrome's goes to
 * Google).
 *
 * NO SPOKEN COMMANDS (owner, 2026-12-24: *"delete the automatic commands … just
 * transcription when the transcription button is on"*). Every word said while listening is
 * text, "send" and "stop" included; the composer's buttons send, pause and resume.
 */

import { splitsMark } from "./spoken";
import { PANEL_RATE } from "./voiceMessage";

export const RATE = PANEL_RATE;

/** The longest phrase sent as one clip; matches `MAX_PHRASE_MS` in the box's `dictate.py`.
 *  A speaker who never pauses is cut here so the text still arrives. */
export const MAX_PHRASE_MS = 30_000;

/** Silence that ends a phrase. Short enough that the words land soon after a breath, long
 *  enough that the gap between two words is not a pause. */
export const PHRASE_END_MS = 700;

/** Audio kept from before speech is detected, so the first consonant is not clipped off. */
export const PREROLL_MS = 300;

/** Listening turns itself off after this long with nothing said (or paused). A mic left on in
 *  a pocket is the failure this guards against. */
export const IDLE_OFF_MS = 120_000;

const FRAME = (RATE * 20) / 1000; // 20 ms analysis frames
const FRAME_MS = 20;
// Past this much of one phrase, the floor starts following the level (see `frame`).
const LONG_PHRASE_MS = 5_000;
// How fast the room's level follows the room (~0.4 s), and a sound just under the gate (~4 s).
const FLOOR_RATE = 0.05;
const FLOOR_RISE_NEAR = 0.005;
const NEAR_VOICE_MS = 2_000;
// Once open, a phrase hears down to this share of the level that opened it.
const HOLD = 0.5;
// The voice's level is read as the 90th percentile of the loud frames, a step of at most
// `VOICE_STEP` (in natural log, ~0.4 dB) a frame: a door slam moves it a few frames' worth, and
// a minute of someone else's talk across the room never outweighs the owner's own close up.
const VOICE_Q = 0.9;
const VOICE_STEP = 0.05;
/** A room heard this recently is where the next listening starts from (`recallRoom`). */
export const ROOM_KEEP_MS = 5 * 60_000;

/** How hard the phone listens before it counts a sound as speech (owner, 2026-12-25: the
 *  engine *"hallucinates when I'm not talking"*). A clip of breath, rustle or a cough sent to
 *  Parakeet comes back as words, so the only sure cure is not sending it. Low is the gate as it
 *  first shipped; each step up asks for a louder sound, further over the room, held longer. */
export type Gate = "low" | "medium" | "high";

export const GATES: Gate[] = ["low", "medium", "high"];

export const DEFAULT_GATE: Gate = "medium";

interface GateRule {
  /** The gate never sits below this RMS, however quiet the room. */
  minLevel: number;
  /** The gate sits at most this many times over the room's own level. */
  overRoom: number;
  /** And at least this many, in a room loud enough that the voice barely clears it. */
  leastOverRoom: number;
  /** A phrase with less voiced time than this is a click or a bump, not a word. */
  minVoicedMs: number;
}

const GATE_RULES: Record<Gate, GateRule> = {
  low: { minLevel: 0.01, overRoom: 3, leastOverRoom: 2, minVoicedMs: 120 }, // ~-40 dBFS
  medium: { minLevel: 0.018, overRoom: 4, leastOverRoom: 2.5, minVoicedMs: 250 }, // ~-35 dBFS
  high: { minLevel: 0.032, overRoom: 6, leastOverRoom: 3.5, minVoicedMs: 400 }, // ~-30 dBFS
};

/** What a cutter has learned of where it listens: the room's level and the voice's (0 until a
 *  voice is heard), as RMS. */
export interface Room {
  floor: number;
  voice: number;
}

let lastRoom: { room: Room; atMs: number } | null = null;

/** Keep what a listening learned of the room for the next one (`recallRoom`). */
export function rememberRoom(room: Room, atMs: number = Date.now()): void {
  lastRoom = { room: { ...room }, atMs };
}

/** The room the last listening learned, if it ended within `ROOM_KEEP_MS`. Each listening used to
 *  start from a quiet room's guess, so in a loud one the first second of every dictation opened
 *  a phrase of the room itself and held it until the floor crept up to it, with the first words
 *  glued on. A room that has since gone quiet is unlearned within a second of quiet. */
export function recallRoom(atMs: number = Date.now()): Room | undefined {
  if (!lastRoom || atMs - lastRoom.atMs > ROOM_KEEP_MS || atMs < lastRoom.atMs) return undefined;
  return { ...lastRoom.room };
}

/** The mic's level as the keyboard's ring shows it (`JBrainVoice`): in decibels, over the span a
 *  voice actually covers, a quiet room (-56 dBFS) to speech close up (-28), so the ring swings
 *  with each word. `level` is the cutter's linear one (RMS × 8); linear, ordinary speech only
 *  moved the ring a third of its way. */
export function heardLevel(level: number): number {
  const rms = Math.max(level / 8, 1e-6);
  return Math.max(0, Math.min(1, (20 * Math.log10(rms) + 56) / 28));
}

export function isGate(v: unknown): v is Gate {
  return GATES.includes(v as Gate);
}
export interface Phrase {
  /** 16 kHz mono s16, the box's one audio format. */
  pcm: Int16Array;
  startMs: number;
  endMs: number;
  /** The phrase's own number in this cutter, as its live stream was told ([PhraseLive]). */
  n: number;
}

/** A phrase's audio as it is said, for live words: [began] as the phrase opens (with the
 *  pre-roll as its first [audio]), each frame after, then [ended], kept or dropped as a click. */
export interface PhraseLive {
  began: (n: number) => void;
  audio: (n: number, pcm: Int16Array) => void;
  ended: (n: number, kept: boolean) => void;
}

/** Cuts a stream of 16 kHz samples into phrases at each pause.
 *
 *  The gate adapts: it sits a `Gate`'s multiple over the room's own level, never below its
 *  floor, tracked on quiet frames and, slowly, through a long phrase, so a fan or a car does not
 *  read as an endless phrase.
 *
 *  And the bar to begin a phrase follows the voice as well as the room (owner, 2027-01-01: *"in
 *  higher, noisier background locations the higher noise floor seems to mess with"*). A fixed
 *  multiple asked a voice to stand 12 dB over the room on Medium, which a voice in a café or a
 *  car does not, so it was never heard. The bar sits halfway (in dB) between the room and the
 *  voice, never higher than the multiple and never under `leastOverRoom`. What holds a phrase
 *  open, and so where it ends, is the gate as it was. */
export class PhraseCutter {
  private readonly rule: GateRule;
  private floor: number;
  private voice = 0;
  // The floor as last heard with nobody speaking for a while, which is what is kept for the next
  // listening: in and just after a phrase the floor climbs on the voice on purpose, and a room
  // saved from there put the next listening's bar over the owner's first words.
  private quietFloor: number;
  private pending = new Float32Array(0);
  private preroll: Float32Array[] = [];
  private phrase: Float32Array[] | null = null;
  private phraseStart = 0;
  private voicedMs = 0;
  private lastVoice = 0;
  private lastEnd: number;
  private clock: number;
  private count = 0;
  /** The newest frame's level, 0..1, for the meter. */
  level = 0;
  /** Told of each phrase while it is said; set to stream phrases for live words. */
  live: PhraseLive | null = null;

  constructor(startMs = 0, gate: Gate = DEFAULT_GATE, room?: Room) {
    this.rule = GATE_RULES[gate];
    this.floor = room?.floor ?? this.rule.minLevel / this.rule.overRoom;
    this.voice = room?.voice ?? 0;
    this.quietFloor = this.floor;
    this.clock = startMs;
    this.lastEnd = startMs;
    // Nothing heard yet: the start of listening is not "soon after speech".
    this.lastVoice = startMs - NEAR_VOICE_MS;
  }

  /** What has been learned of the room, for `rememberRoom`. */
  get room(): Room {
    return { floor: this.quietFloor, voice: this.voice };
  }

  /** When the last voiced frame was heard (or listening began). */
  get lastVoiceMs(): number {
    return Math.max(this.lastVoice, this.lastEnd);
  }

  /** Audio time heard so far, from `startMs`. */
  get nowMs(): number {
    return this.clock;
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
    const gate = Math.max(this.rule.minLevel, this.floor * this.rule.overRoom);
    const opens = this.opensAt();
    const voiced = rms >= gate;
    this.clock += FRAME_MS;
    const now = this.clock;
    const copy = f.slice();
    this.hearVoice(rms);

    // A frame just under the gate (over half of it) soon after speech is most likely a soft
    // syllable, so it lifts the room only slowly: at the room's own pace, a soft speaker's gate
    // climbed past their own voice until only a peak or two got through, a phrase then dropped as
    // a click. Long after speech it is the room, a fan just switched on.
    if (rms < opens && !this.phrase) {
      const soft = rms >= gate * HOLD && rms > this.floor && now - this.lastVoice < NEAR_VOICE_MS;
      const rate = soft ? FLOOR_RISE_NEAR : FLOOR_RATE;
      this.floor = this.floor * (1 - rate) + rms * rate;
    }
    // Inside a phrase too, slowly. A sound HOLD still hears (a noise that came up under the gate
    // mid-phrase would otherwise hold it open until the creep below) aims the gate at three times
    // its level, so no step cuts speech sooner than another. A pause under the room's level
    // brings it down, which keeps the creep's climb on loud words in check; one over it says
    // nothing new about the room.
    else if (!voiced && this.phrase) {
      if (rms >= gate * HOLD)
        this.floor += ((rms * 3) / this.rule.overRoom - this.floor) * FLOOR_RISE_NEAR;
      else if (rms < this.floor) this.floor += (rms - this.floor) * FLOOR_RISE_NEAR;
    }
    // A steady noise that starts loud (a fan switched on, a car) is "voiced" from its first
    // frame, so the quiet-frame update above never sees it. Inside a long phrase the floor
    // also creeps up, slowly (a ~10 s time constant), until the gate rises past the noise and
    // the phrase ends; speech, which dips between words, is only ever split, never lost.
    // The creep aims the HOLD level at three times the level whatever the step, so a higher gate
    // does not cut a long run of speech any sooner than the first-shipped one did.
    else if (this.phrase && now - this.phraseStart > LONG_PHRASE_MS) {
      this.floor = this.floor * 0.998 + ((rms * 3) / (this.rule.overRoom * HOLD)) * 0.002;
    }

    if (this.phrase) {
      this.phrase.push(copy);
      this.live?.audio(this.count, toPcm16([copy]));
      // Once open, a phrase keeps hearing at half the level that opened it: a soft word between
      // louder ones is still speech, not the pause that ends the phrase, and it counts toward
      // minVoicedMs, which is what had soft phrases dropped as clicks. A soft stretch held for
      // more than ~2 s does lift the floor above, and is split.
      if (rms >= gate * HOLD) {
        this.voicedMs += FRAME_MS;
        this.lastVoice = now;
      }
      if (now - this.lastVoice >= PHRASE_END_MS || now - this.phraseStart >= MAX_PHRASE_MS) {
        return this.close(now);
      }
      return null;
    }

    if (now - this.lastVoiceMs >= NEAR_VOICE_MS) this.quietFloor = this.floor;
    this.preroll.push(copy);
    while (this.preroll.length * FRAME_MS > PREROLL_MS) this.preroll.shift();
    if (rms >= opens) {
      this.phrase = this.preroll;
      this.preroll = [];
      this.count += 1;
      this.live?.began(this.count);
      this.live?.audio(this.count, toPcm16(this.phrase));
      this.phraseStart = now - this.phrase.length * FRAME_MS;
      this.voicedMs = FRAME_MS;
      this.lastVoice = now;
    }
    return null;
  }

  // Halfway, in dB, between the room and the voice: as high as the voice allows, so the room's
  // own bumps stay under it, and no higher. Before a voice is heard, the gate as it always was.
  private opensAt(): number {
    const { minLevel, overRoom, leastOverRoom } = this.rule;
    const over =
      this.voice > 0 && this.floor > 0
        ? Math.min(overRoom, Math.max(leastOverRoom, Math.sqrt(this.voice / this.floor)))
        : overRoom;
    return Math.max(minLevel, this.floor * over);
  }

  // Only a sound that could begin a phrase at the lowest bar says anything about the voice; the
  // rest is the room, or a voice too soft to hear over it at all.
  private hearVoice(rms: number): void {
    if (rms < Math.max(this.rule.minLevel, this.floor * this.rule.leastOverRoom)) return;
    if (this.voice <= 0) {
      this.voice = rms;
      return;
    }
    this.voice *= Math.exp(rms > this.voice ? VOICE_STEP * VOICE_Q : -VOICE_STEP * (1 - VOICE_Q));
  }

  private close(now: number): Phrase | null {
    const frames = this.phrase ?? [];
    const start = this.phraseStart;
    const voicedMs = this.voicedMs;
    this.phrase = null;
    this.voicedMs = 0;
    const kept = voicedMs >= this.rule.minVoicedMs;
    this.live?.ended(this.count, kept);
    if (!kept) return null;
    // The trailing silence that closed the phrase is not part of it: the next phrase's quiet
    // is counted from the last word, which is what a person means by "a pause".
    const endMs = Math.min(now, this.lastVoice + FRAME_MS);
    this.lastEnd = endMs;
    return { pcm: toPcm16(frames), startMs: start, endMs, n: this.count };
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

  constructor(fromRate: number, toRate: number = RATE) {
    this.step = fromRate / toRate;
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
  const placed = place(text, selStart, selEnd, phrase);
  return { text: placed.text, caret: placed.caret };
}

// placePhrase, and where in `text` the phrase went: it replaced [from, to) and its words (with
// the spaces put either side) run from `from` to `end` in the result.
function place(
  text: string,
  selStart: number,
  selEnd: number,
  phrase: string,
): { text: string; caret: number; from: number; to: number; end: number } {
  let from = Math.max(0, Math.min(selStart, text.length));
  let to = Math.max(from, Math.min(selEnd, text.length));
  if (from === to && isWord(text[from - 1]) && isWord(text[from])) {
    while (from > 0 && isWord(text[from - 1])) from--;
    while (to < text.length && isWord(text[to])) to++;
  }
  const before = text.slice(0, from);
  const after = text.slice(to);
  // Spaced as JBrain Keyboard spaces a phrase (`JBrainVoice.place`): a mark said on its own
  // ("comma") or a new line sits against what came before, and no space goes before a mark
  // that follows.
  const lead = before === "" || /\s$/.test(before) || /^[.,?!;:\n]/.test(phrase) ? "" : " ";
  const trail = after === "" || /^[\s.,?!;:]/.test(after) ? "" : " ";
  // An engine ends every phrase with a full stop; dropped into the middle of a sentence, or
  // before a mark, it would split the sentence in two or double the mark.
  const words = /^[ \t]*[\p{L}\p{N}.,?!;:]/u.test(after) ? phrase.replace(/\.$/, "") : phrase;
  const head = before + lead + words;
  return {
    text: head + trail + after,
    caret: head.length,
    from,
    to,
    end: head.length + trail.length,
  };
}

function isWord(ch: string | undefined): boolean {
  return ch !== undefined && /[\p{L}\p{N}'’]/u.test(ch);
}

/** Live words shown in the composer as a phrase is said, as JBrain Keyboard shows them in a
 *  field: placed where the phrase will land, over the text as it was (`base`), and taken away
 *  again unchanged when its own words land (or when the owner types). */
export interface LiveShown {
  /** The live words themselves. */
  words: string;
  base: string;
  selStart: number;
  selEnd: number;
  /** The composer's text with the live words in it, and the caret just after them. */
  text: string;
  caret: number;
  /** The base text they replace ([from, to), most often empty), and where they run in `text`. */
  from: number;
  to: number;
  end: number;
}

export function showLive(base: string, selStart: number, selEnd: number, words: string): LiveShown {
  const p = place(base, selStart, selEnd, words);
  return {
    words,
    base,
    selStart,
    selEnd,
    text: p.text,
    caret: p.caret,
    from: p.from,
    to: p.to,
    end: p.end,
  };
}

/** The owner edited the composer while live words showed (`value` is its new text, `caret` its
 *  cursor): the live words go, and the edit stays, on the text as it was without them. Typed
 *  just after them, as a person does, it goes where they were about to land.
 *
 *  A backspace into the live words keeps them as typed text, less what it erased (`kept`), as
 *  JBrain Keyboard does: the caller has the phrase's own words come back without them
 *  (`afterKept`). Taking them all away at one press only had the phrase type them all back as
 *  it landed (owner, 2026-12-31: "I backspace it all ... and it refills it"). */
export function typedOverLive(
  shown: LiveShown,
  value: string,
  caret: number,
): { text: string; caret: number; kept?: true } {
  const old = shown.text;
  const { base, from, to, end } = shown;
  // Read the plainest way first: the edit sits wholly before the live words, wholly after them,
  // or between them and the space put after them, which is where a person types next.
  if (value.endsWith(old.slice(from))) {
    const at = value.length - (old.length - from);
    return { text: value.slice(0, at) + base.slice(from), caret: Math.min(caret, at) };
  }
  if (value.startsWith(old.slice(0, end))) {
    return { text: base.slice(0, to) + value.slice(end), caret: Math.max(to, caret - (end - to)) };
  }
  const head = old.slice(0, shown.caret);
  const tail = old.slice(shown.caret);
  if (value.length >= old.length && value.startsWith(head) && value.endsWith(tail)) {
    const added = value.slice(head.length, value.length - tail.length);
    return { text: base.slice(0, to) + added + base.slice(to), caret: to + added.length };
  }
  let pre = 0;
  while (pre < old.length && pre < value.length && old[pre] === value[pre]) pre++;
  let suf = 0;
  while (
    suf < old.length - pre &&
    suf < value.length - pre &&
    old[old.length - 1 - suf] === value[value.length - 1 - suf]
  )
    suf++;
  const cutEnd = old.length - suf;
  if (pre >= from && cutEnd <= end) {
    // Erased inside the live words (a backspace on them): the rest of them stay, as typed.
    if (value.length < old.length) return { text: value, caret, kept: true };
    // Typed inside them: they go, as for any other key.
    return { text: base, caret: from };
  }
  // Across them (a selection replaced): the edit, on the text as it was around them.
  const added = value.slice(pre, value.length - suf);
  const start = Math.min(pre, from);
  const rest = cutEnd > end ? to + (cutEnd - end) : to;
  return { text: base.slice(0, start) + added + base.slice(rest), caret: start + added.length };
}

/** [landing], a phrase's own words, without the live words of it a backspace kept (`kept`): only
 *  what was said after them. Ported from JBrain Keyboard (`SentWith.afterSent`): a final hearing
 *  revises a word here and there ("gonna" to "going to"), so most of them in order is enough, and
 *  one heard too differently to line up loses as many words off its front as were kept. */
export function afterKept(kept: string, landing: string): string {
  const rest = afterSent(kept, landing) ?? afterWords(landing, (kept.match(/\S+/g) ?? []).length);
  // Kept words that stopped inside a two-word mark ("... question" of "question mark"): its
  // first word goes back with the rest, so the mark is still read as one.
  const last =
    landing
      .slice(0, landing.length - rest.length)
      .trim()
      .split(/\s+/)
      .at(-1) ?? "";
  return rest !== "" && splitsMark(last, rest.split(/\s+/)[0] ?? "") ? `${last} ${rest}` : rest;
}

function afterWords(text: string, n: number): string {
  const tokens = [...text.matchAll(/\S+/g)];
  return n >= tokens.length ? "" : text.slice(tokens[n]?.index);
}

const plainWord = (w: string) => w.toLowerCase().replace(/[^\p{L}\p{N}']/gu, "");

const alike = (a: string, b: string) =>
  a !== "" && b !== "" && (b.startsWith(a) || a.slice(0, 2) === b.slice(0, 2));

function afterSent(sent: string, landing: string): string | null {
  const was = sent.split(/\s+/).map(plainWord).filter(Boolean);
  if (was.length === 0) return null;
  const tokens = [...landing.matchAll(/\S+/g)];
  const now = tokens.map((t) => plainWord(t[0]));
  let i = 0;
  let j = 0;
  let matched = 0;
  while (i < was.length && j < now.length) {
    const w = was[i] as string;
    const h = now[j] as string;
    if (h === "") j++;
    else if (w === h || (j + 1 < now.length && w === now[j + 1])) {
      j += w === h ? 1 : 2;
      i++;
      matched++;
    } else if (i + 1 < was.length && was[i + 1] === h) {
      i += 2;
      j++;
      matched++;
    } else if (i === was.length - 1 && alike(w, h)) {
      // The last live word, cut short or heard again ("si" to "six"), is that word.
      i++;
      j++;
      matched++;
    } else if (i === was.length - 1) {
      // Dropped or merged by the final hearing ("uh"), it takes no new word with it.
      i++;
    } else {
      i++;
      j++;
    }
  }
  // A short run can't spare a word in ten: one word of three may differ, none of two.
  const need =
    was.length <= 2 ? was.length : was.length === 3 ? 2 : Math.floor((was.length * 7 + 9) / 10);
  if (matched < need) return null;
  return j >= tokens.length ? "" : landing.slice(tokens[j]?.index);
}
