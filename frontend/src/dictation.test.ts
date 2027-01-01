import { describe, expect, it } from "vitest";
import {
  DEFAULT_GATE,
  Downsampler,
  GATES,
  type Gate,
  MAX_PHRASE_MS,
  type Phrase,
  PhraseCutter,
  RATE,
  ROOM_KEEP_MS,
  afterKept,
  heardLevel,
  isGate,
  placePhrase,
  recallRoom,
  rememberRoom,
  showLive,
  typedOverLive,
} from "./dictation";

const ms = (n: number) => (RATE * n) / 1000;
const silence = (n: number) => new Float32Array(ms(n));
function voice(n: number, amp = 0.2): Float32Array {
  const out = new Float32Array(ms(n));
  for (let i = 0; i < out.length; i++) out[i] = amp * Math.sin((2 * Math.PI * 220 * i) / RATE);
  return out;
}
/** Gaussian noise at an RMS, seeded, so a room is the same on every run. */
function hiss(n: number, rms: number, seed: number): Float32Array {
  let state = seed;
  const uniform = () => {
    state = (state * 1_103_515_245 + 12_345) % 2_147_483_648;
    return (state + 1) / 2_147_483_649;
  };
  const out = new Float32Array(ms(n));
  for (let i = 0; i < out.length; i++)
    out[i] = rms * Math.sqrt(-2 * Math.log(uniform())) * Math.cos(2 * Math.PI * uniform());
  return out;
}
function feed(c: PhraseCutter, ...parts: Float32Array[]): Phrase[] {
  return parts.flatMap((p) => c.push(p));
}
describe("PhraseCutter", () => {
  it("cuts a phrase at a pause, starting just before the voice", () => {
    const c = new PhraseCutter();
    const out = feed(c, silence(3_500), voice(500), silence(1_000));
    expect(out).toHaveLength(1);
    const [p] = out as [Phrase];
    // The phrase carries a little pre-roll, so it starts a touch before the voice does.
    expect(p.startMs).toBeGreaterThanOrEqual(3_100);
    expect(p.startMs).toBeLessThanOrEqual(3_500);
    expect(p.endMs - p.startMs).toBeGreaterThanOrEqual(500);
  });

  it("keeps the gap between two words inside one phrase", () => {
    const c = new PhraseCutter();
    expect(feed(c, voice(300), silence(300), voice(300), silence(1_000))).toHaveLength(1);
  });

  it("splits two phrases a second apart", () => {
    const c = new PhraseCutter();
    const out = feed(c, voice(400), silence(1_000), voice(400), silence(1_000));
    expect(out).toHaveLength(2);
    const [first, second] = out as [Phrase, Phrase];
    expect(second.startMs - first.endMs).toBeGreaterThan(600);
    expect(second.startMs - first.endMs).toBeLessThan(1_000);
  });

  it("drops a click too short to be a word", () => {
    const c = new PhraseCutter();
    expect(feed(c, silence(500), voice(60), silence(1_000))).toHaveLength(0);
  });

  it("cuts a speaker who never pauses at the cap", () => {
    const c = new PhraseCutter();
    const out = feed(c, voice(MAX_PHRASE_MS + 2_000));
    expect(out).toHaveLength(1);
    expect((out[0] as Phrase).endMs - (out[0] as Phrase).startMs).toBeLessThanOrEqual(
      MAX_PHRASE_MS,
    );
  });

  it("hands back the phrase in progress on flush", () => {
    const c = new PhraseCutter();
    feed(c, voice(400));
    expect(c.speakingForMs).toBeGreaterThan(0);
    expect(c.flush()).not.toBeNull();
    expect(c.speakingForMs).toBe(0);
  });

  it("ends a phrase of loud steady noise well before the cap", () => {
    const c = new PhraseCutter();
    const noise = new Float32Array(ms(MAX_PHRASE_MS));
    for (let i = 0; i < noise.length; i++) noise[i] = i % 2 ? 0.05 : -0.05;
    const out = feed(c, silence(500), noise);
    expect(out.length).toBeGreaterThanOrEqual(1);
    expect((out[0] as Phrase).endMs - (out[0] as Phrase).startMs).toBeLessThan(20_000);
  });

  it("is not opened by quiet room noise", () => {
    const c = new PhraseCutter();
    expect(feed(c, voice(3_000, 0.004), silence(1_000))).toHaveLength(0);
  });
});

describe("PhraseCutter's gate", () => {
  const heard = (gate: Gate, ...parts: Float32Array[]) => feed(new PhraseCutter(0, gate), ...parts);

  it("defaults to medium", () => {
    expect(DEFAULT_GATE).toBe("medium");
    // A cough-length burst: through low, held back by the default.
    expect(feed(new PhraseCutter(), silence(500), voice(200), silence(1_000))).toHaveLength(0);
  });

  it("asks for longer sounds as it rises", () => {
    const cough = [silence(500), voice(200), silence(1_000)];
    expect(heard("low", ...cough)).toHaveLength(1);
    expect(heard("medium", ...cough)).toHaveLength(0);
    const word = [silence(500), voice(320), silence(1_000)];
    expect(heard("medium", ...word)).toHaveLength(1);
    expect(heard("high", ...word)).toHaveLength(0);
    expect(heard("high", silence(500), voice(500), silence(1_000))).toHaveLength(1);
  });

  it("asks for louder sounds as it rises", () => {
    // ~-37 dBFS RMS: a murmur across the room, or breath on the mic.
    const murmur = [silence(500), voice(600, 0.02), silence(1_000)];
    expect(heard("low", ...murmur)).toHaveLength(1);
    expect(heard("medium", ...murmur)).toHaveLength(0);
    // ~-32 dBFS: soft speech.
    const soft = [silence(500), voice(600, 0.035), silence(1_000)];
    expect(heard("medium", ...soft)).toHaveLength(1);
    expect(heard("high", ...soft)).toHaveLength(0);
    // Ordinary speech goes through every gate.
    for (const g of GATES)
      expect(heard(g, silence(500), voice(600), silence(1_000))).toHaveLength(1);
  });

  it("is not raised past the next word by soft syllables just after a word", () => {
    // A word, a pause that ends it, a soft murmur just under the gate, then words a little over
    // it. The murmur used to lift the room's level as fast as the room itself, so the gate
    // climbed past the words after it and they were never heard.
    const c = new PhraseCutter(0, "low");
    const out = feed(
      c,
      silence(500),
      voice(400, 0.05),
      silence(800),
      voice(1_000, 0.0099),
      voice(600, 0.025),
      silence(1_000),
    );
    expect(out).toHaveLength(2);
  });

  it("keeps a long run of loud and soft words whole on every step", () => {
    // Loud words, soft ones between, short pauses, for 27 s over a steady room: the creep on the
    // loud words must not lift the gate past the voice before the run ends.
    for (const g of GATES) {
      const c = new PhraseCutter(0, g);
      const parts = [hiss(1_500, 0.004, 4)];
      for (let k = 0; k < 40; k++) {
        const loud = voice(150, 0.085);
        const soft = voice(400, 0.018);
        parts.push(loud, soft, hiss(120, 0.004, 5 + k));
      }
      parts.push(hiss(1_500, 0.004, 99));
      const out = feed(c, ...parts);
      const last = c.flush();
      if (last) out.push(last);
      const heard = out.reduce((a, p) => a + (p.endMs - p.startMs), 0);
      expect(heard, g).toBeGreaterThan(26_000);
    }
  });

  it("does not end a phrase on a soft word between louder ones", () => {
    const c = new PhraseCutter(0, "medium");
    const out = feed(
      c,
      silence(500),
      voice(400, 0.1),
      voice(1_500, 0.014),
      voice(400, 0.1),
      silence(1_000),
    );
    expect(out).toHaveLength(1);
  });

  it("takes a noise that comes up just under the gate, long after speech, for the room", () => {
    // A fan at 95% of the Low gate, five seconds into a quiet listening.
    const c = new PhraseCutter(0, "low");
    const out = [...feed(c, hiss(5_000, 0.002, 1), hiss(20_000, 0.0095, 2))];
    const last = c.flush();
    if (last) out.push(last);
    expect(out).toHaveLength(0);
  });

  it("ends a word in an uneven room at its pause", () => {
    // A room swelling and fading by 70% (a TV, a fan's surge) around one word.
    const room = hiss(12_000, 0.006, 3);
    for (let i = 0; i < room.length; i++)
      room[i] = (room[i] as number) * (1 + 0.7 * Math.sin((2 * Math.PI * 0.7 * i) / RATE));
    const word = voice(500, 0.06);
    for (let i = 0; i < word.length; i++)
      room[ms(5_000) + i] = (room[ms(5_000) + i] as number) + (word[i] as number);
    const c = new PhraseCutter(0, "low");
    const out = [...feed(c, room)];
    const last = c.flush();
    if (last) out.push(last);
    expect(out).toHaveLength(1);
    expect((out[0] as Phrase).endMs - (out[0] as Phrase).startMs).toBeLessThan(1_500);
  });

  it("sits further over a noisy room as it rises", () => {
    // A steady hum the floor learns, then a voice only a little louder than it.
    // The hum stays under every gate's own minimum, so the room's level is learned from it;
    // the voice clears each minimum, and only the room multiple tells the gates apart.
    // The voice stands ~9.5 dB over it: over Low's and Medium's least multiples, under High's.
    const hum = voice(3_000, 0.014);
    const over = [hum, voice(600, 0.042), hum];
    expect(heard("low", ...over)).toHaveLength(1);
    expect(heard("medium", ...over)).toHaveLength(1);
    expect(heard("high", ...over)).toHaveLength(0);
  });

  it("hears a voice that stands only a little over a loud room", () => {
    // ~10 dB over a steady room: under Medium's full multiple (12 dB), which is all the gate
    // asked before, so in a café or a car the words were never heard.
    const hum = voice(3_000, 0.014);
    const out = heard("medium", hum, voice(600, 0.045), hum);
    expect(out).toHaveLength(1);
    expect((out[0] as Phrase).endMs - (out[0] as Phrase).startMs).toBeLessThan(1_200);
  });

  it("asks a loud voice to stand further over the room before it begins", () => {
    // A loud voice learned, the bar sits well over the room: a bump ~9 dB over it, which a soft
    // voice's bar would take, is left alone.
    const c = new PhraseCutter(0, "medium");
    const hum = voice(2_000, 0.014);
    const bump = voice(400, 0.04);
    expect(feed(c, hum, voice(600, 0.3), hum, bump, hum)).toHaveLength(1);
  });

  it("keeps the room between listenings", () => {
    const loud = { floor: 0.03, voice: 0 };
    rememberRoom(loud, 1_000);
    expect(recallRoom(1_000 + ROOM_KEEP_MS)).toEqual(loud);
    expect(recallRoom(2_000 + ROOM_KEEP_MS)).toBeUndefined();
    expect(recallRoom(500)).toBeUndefined();
  });

  it("does not take a loud room it already knows for a phrase", () => {
    // A café at ~-30 dBFS. Started from a quiet room's guess, the room itself opens a phrase at
    // once; started from the room the last listening learned, only the voice over it does.
    const cafe = () => hiss(4_000, 0.03, 11);
    const said = hiss(600, 0.03, 12);
    const speech = voice(600, 0.134);
    for (let i = 0; i < said.length; i++) said[i] = (said[i] as number) + (speech[i] as number);
    const fresh = new PhraseCutter(0, "medium");
    const guessed = [...feed(fresh, cafe())];
    const last = fresh.flush();
    if (last) guessed.push(last);
    expect(guessed.length).toBeGreaterThan(0);
    expect((guessed[0] as Phrase).startMs).toBeLessThan(500);

    const known = new PhraseCutter(0, "medium", { floor: 0.03, voice: 0 });
    const out = feed(known, cafe(), said, cafe());
    expect(out).toHaveLength(1);
    expect((out[0] as Phrase).startMs).toBeGreaterThan(3_500);
    expect(known.room.floor).toBeGreaterThan(0.025);
    expect(known.room.voice).toBeGreaterThan(0.06);
  });

  it("keeps the room as heard in quiet, not as the voice lifted it", () => {
    // Twenty seconds of talk, stopped mid-phrase: the floor inside it climbed toward the voice.
    const c = new PhraseCutter(0, "medium");
    const parts = [hiss(3_000, 0.004, 21)];
    for (let k = 0; k < 10; k++) parts.push(voice(1_700, 0.1), hiss(300, 0.004, 30 + k));
    feed(c, ...parts, voice(1_000, 0.1));
    expect(c.room.floor).toBeLessThan(0.006);
    // The next listening hears a sentence said from its first instant.
    const next = new PhraseCutter(0, "medium", c.room);
    const out = feed(next, voice(1_700, 0.1), hiss(1_000, 0.004, 50));
    expect(out).toHaveLength(1);
  });

  it("hears speech at once in a room that has gone quiet since", () => {
    const c = new PhraseCutter(0, "medium", { floor: 0.03, voice: 0.1 });
    expect(feed(c, silence(300), voice(500, 0.06), silence(1_000))).toHaveLength(1);
  });

  it("cuts a long run of speech no sooner at a higher step", () => {
    // Speech with no pause: a 4 Hz syllable swell that never drops to quiet.
    const run = voice(20_000);
    const swell = (i: number) => 0.6 + 0.4 * Math.sin((2 * Math.PI * 4 * i) / RATE);
    run.forEach((v, i) => {
      run[i] = v * swell(i);
    });
    const first = (g: Gate) => {
      const [p] = heard(g, run, silence(1_000)) as [Phrase];
      return p.endMs - p.startMs;
    };
    // Within a second or so: High's own minimum still drops the quietest syllable dips.
    const low = first("low");
    expect(first("medium")).toBeGreaterThan(low - 1_500);
    expect(first("high")).toBeGreaterThan(low - 1_500);
  });

  it("knows its levels", () => {
    expect(GATES.every(isGate)).toBe(true);
    expect(isGate("loud")).toBe(false);
    expect(isGate(null)).toBe(false);
  });
});

describe("Downsampler", () => {
  it("takes 48 kHz to 16 kHz with no seam between chunks", () => {
    const d = new Downsampler(48_000);
    const a = d.push(new Float32Array(4096).fill(0.5));
    const b = d.push(new Float32Array(4096).fill(0.5));
    expect(a.length + b.length).toBeGreaterThanOrEqual(2730);
    expect(a.length + b.length).toBeLessThanOrEqual(2732);
    expect([...b].every((v) => Math.abs(v - 0.5) < 1e-6)).toBe(true);
  });

  it("passes 16 kHz through", () => {
    expect(new Downsampler(RATE).push(new Float32Array([0.1, 0.2]))).toEqual(
      new Float32Array([0.1, 0.2]),
    );
  });
});

describe("placePhrase", () => {
  it("appends at the end with one space", () => {
    expect(placePhrase("Hostas and ferns. ", 18, 18, "Which?")).toEqual({
      text: "Hostas and ferns. Which?",
      caret: 24,
    });
    expect(placePhrase("", 0, 0, "Hi.")).toEqual({ text: "Hi.", caret: 3 });
  });

  it("replaces the word the cursor is inside", () => {
    // caret inside "fens"
    expect(placePhrase("hostas and fens are good", 13, 13, "ferns")).toEqual({
      text: "hostas and ferns are good",
      caret: 16,
    });
  });

  it("replaces a selection", () => {
    expect(placePhrase("plant hostas there", 6, 12, "ferns")).toEqual({
      text: "plant ferns there",
      caret: 11,
    });
  });

  it("inserts between words, at the edge of one, without replacing it", () => {
    expect(placePhrase("plant there", 5, 5, "ferns").text).toBe("plant ferns there");
    expect(placePhrase("plant there", 6, 6, "ferns").text).toBe("plant ferns there");
  });

  it("drops the engine's full stop when the phrase lands mid-sentence", () => {
    expect(placePhrase("plant there", 5, 5, "Ferns.").text).toBe("plant Ferns there");
    expect(placePhrase("plant", 5, 5, "Ferns.").text).toBe("plant Ferns.");
  });

  it("counts an apostrophe as part of the word", () => {
    expect(placePhrase("it's here", 2, 2, "that's").text).toBe("that's here");
  });
});

describe("heardLevel", () => {
  // The cutter's level is RMS × 8; the ring reads it in dB over -56..-28 dBFS, as the keyboard.
  const at = (dbfs: number) => 8 * 10 ** (dbfs / 20);
  it("spans a quiet room to speech close up", () => {
    expect(heardLevel(0)).toBe(0);
    expect(heardLevel(at(-60))).toBe(0);
    expect(heardLevel(at(-56))).toBeCloseTo(0, 5);
    expect(heardLevel(at(-42))).toBeCloseTo(0.5, 5);
    expect(heardLevel(at(-28))).toBeCloseTo(1, 5);
    expect(heardLevel(1)).toBe(1);
  });

  it("moves ordinary speech most of the way, where the linear level moved it a third", () => {
    // RMS 0.03 is ordinary speech at arm's length: 0.24 linear.
    expect(heardLevel(0.24)).toBeGreaterThan(0.7);
  });
});

describe("a phrase placed as the keyboard places it", () => {
  it("puts a mark said on its own against the word before", () => {
    expect(placePhrase("Is it raining", 13, 13, "?").text).toBe("Is it raining?");
    expect(placePhrase("Dear Sam", 8, 8, ",").text).toBe("Dear Sam,");
    expect(placePhrase("Dear Sam,", 9, 9, "\nThanks.").text).toBe("Dear Sam,\nThanks.");
  });

  it("puts no space before a mark that follows, nor doubles its full stop", () => {
    expect(placePhrase("? And then", 0, 0, "Is it.").text).toBe("Is it? And then");
  });

  it("keeps the full stop before a new line", () => {
    expect(placePhrase("\nMore", 0, 0, "Done.").text).toBe("Done.\nMore");
  });
});

describe("a phrase's words after the live words a backspace kept", () => {
  it("are what was said after them", () => {
    expect(afterKept("is this", "Is this working?")).toBe("working?");
    expect(afterKept("is this working", "Is this working?")).toBe("");
  });

  it("line up past a revised word", () => {
    expect(afterKept("I'm gonna go to", "I'm going to go to the store.")).toBe("the store.");
    expect(afterKept("buy si", "Buy six eggs.")).toBe("eggs.");
  });

  it("keep a two-word mark whole when the kept words stopped inside it", () => {
    expect(afterKept("is this working question", "Is this working question mark")).toBe(
      "question mark",
    );
    expect(afterKept("call the plumber new", "Call the plumber new line tomorrow")).toBe(
      "new line tomorrow",
    );
    expect(afterKept("it's a question", "It's a question, mark it.")).toBe("mark it.");
  });

  it("lose as many words as were kept when the hearing differs too much", () => {
    expect(afterKept("plant hostas", "Paint hosts there.")).toBe("there.");
  });
});

describe("live words in the composer", () => {
  it("show where the phrase will land, over the text as it was", () => {
    const shown = showLive("Plant ", 6, 6, "hostas and");
    expect(shown).toMatchObject({ base: "Plant ", text: "Plant hostas and", caret: 16 });
  });

  it("let what the owner typed just after them stay, at the cursor as it was", () => {
    const shown = showLive("Plant  today", 6, 6, "hostas");
    expect(shown.text).toBe("Plant hostas today");
    const kept = typedOverLive(shown, "Plant hostasx today", 13);
    expect(kept).toEqual({ text: "Plant x today", caret: 7 });
  });

  it("keep an edit elsewhere, without the live words", () => {
    const shown = showLive("Plant  today", 6, 6, "hostas");
    expect(typedOverLive(shown, "Xlant hostas today", 1)).toEqual({
      text: "Xlant  today",
      caret: 1,
    });
    expect(typedOverLive(shown, "Plant hostas todayy", 19)).toEqual({
      text: "Plant  todayy",
      caret: 13,
    });
  });

  it("stay as typed under a backspace into them, less what it erased", () => {
    const shown = showLive("Plant ", 6, 6, "hostas and");
    expect(typedOverLive(shown, "Plant hostas an", 15)).toEqual({
      text: "Plant hostas an",
      caret: 15,
      kept: true,
    });
  });

  it("go when a letter is typed inside them", () => {
    const shown = showLive("Plant ", 6, 6, "hostas");
    expect(typedOverLive(shown, "Plant hosxtas", 10)).toEqual({ text: "Plant ", caret: 6 });
  });

  it("keep a letter typed just before them", () => {
    const shown = showLive("Plant ", 6, 6, "hostas");
    expect(typedOverLive(shown, "Plant hhostas", 7)).toEqual({ text: "Plant h", caret: 7 });
  });

  it("let a select-all delete stay deleted", () => {
    const shown = showLive("Plant  today", 6, 6, "hostas");
    expect(typedOverLive(shown, "", 0)).toEqual({ text: "", caret: 0 });
    expect(typedOverLive(shown, "x", 1)).toEqual({ text: "x", caret: 1 });
  });

  it("give back a word they stood in for", () => {
    const shown = showLive("plant fens there", 8, 8, "ferns");
    expect(shown.text).toBe("plant ferns there");
    expect(typedOverLive(shown, "Xlant ferns there", 1).text).toBe("Xlant fens there");
  });
});

describe("PhraseCutter's live phrases", () => {
  it("tells of each phrase as it opens, its audio, and how it ended", () => {
    const events: string[] = [];
    let samples = 0;
    const c = new PhraseCutter();
    c.live = {
      began: (n) => events.push(`began ${n}`),
      audio: (_n, pcm) => {
        samples += pcm.length;
      },
      ended: (n, kept) => events.push(`ended ${n} ${kept}`),
    };
    const phrases = c.push(voice(600)).concat(c.push(silence(1200)));
    expect(events).toEqual(["began 1", "ended 1 true"]);
    expect(phrases[0]?.n).toBe(1);
    expect(samples).toBeGreaterThanOrEqual(phrases[0]?.pcm.length ?? 0);
  });
});
