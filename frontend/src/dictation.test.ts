import { describe, expect, it } from "vitest";
import {
  COMMAND_QUIET_MS,
  Downsampler,
  MAX_PHRASE_MS,
  type Phrase,
  PhraseCutter,
  RATE,
  interpret,
  parseCommand,
  placePhrase,
  worthHearing,
} from "./dictation";

const ms = (n: number) => (RATE * n) / 1000;
const silence = (n: number) => new Float32Array(ms(n));
function voice(n: number, amp = 0.2): Float32Array {
  const out = new Float32Array(ms(n));
  for (let i = 0; i < out.length; i++) out[i] = amp * Math.sin((2 * Math.PI * 220 * i) / RATE);
  return out;
}
function feed(c: PhraseCutter, ...parts: Float32Array[]): Phrase[] {
  return parts.flatMap((p) => c.push(p));
}
const phrase = (quietBeforeMs: number, lenMs = 400): Phrase => ({
  pcm: new Int16Array(0),
  startMs: 10_000,
  endMs: 10_000 + lenMs,
  quietBeforeMs,
});

describe("parseCommand", () => {
  it("hears a command word however the engine dresses it", () => {
    expect(parseCommand("Send.")).toBe("send");
    expect(parseCommand(" pause ")).toBe("pause");
    expect(parseCommand("Resume!")).toBe("resume");
    expect(parseCommand("CLEAR")).toBe("clear");
    expect(parseCommand("Stop.")).toBe("stop");
  });

  it("never hears one inside a sentence", () => {
    expect(parseCommand("Send me a picture of a giraffe")).toBeNull();
    expect(parseCommand("send it")).toBeNull();
    expect(parseCommand("")).toBeNull();
  });
});

describe("interpret", () => {
  it("takes 'send' alone after the quiet as the command", () => {
    expect(interpret("Send.", phrase(COMMAND_QUIET_MS), "listening")).toEqual({
      kind: "command",
      command: "send",
    });
  });

  it("writes 'Send me a picture of a giraffe' down, quiet or not", () => {
    for (const q of [0, COMMAND_QUIET_MS * 2]) {
      expect(interpret("Send me a picture of a giraffe.", phrase(q), "listening")).toEqual({
        kind: "text",
        text: "Send me a picture of a giraffe.",
      });
    }
  });

  it("hears 'stop' alone after the quiet, and writes 'stop at the store' down", () => {
    expect(interpret("Stop.", phrase(COMMAND_QUIET_MS), "listening")).toEqual({
      kind: "command",
      command: "stop",
    });
    expect(interpret("Stop at the store.", phrase(COMMAND_QUIET_MS), "listening").kind).toBe(
      "text",
    );
  });

  it("writes a lone 'send' down when there was no gap before it", () => {
    expect(interpret("Send.", phrase(COMMAND_QUIET_MS - 1), "listening")).toEqual({
      kind: "text",
      text: "Send.",
    });
  });

  it("hears only 'resume' while paused, and with no quiet needed", () => {
    expect(interpret("Resume.", phrase(0), "paused")).toEqual({
      kind: "command",
      command: "resume",
    });
    expect(interpret("Send.", phrase(COMMAND_QUIET_MS), "paused")).toEqual({ kind: "ignore" });
    expect(interpret("Hi there", phrase(0), "paused")).toEqual({ kind: "ignore" });
    expect(interpret("Stop.", phrase(0), "paused")).toEqual({ kind: "command", command: "stop" });
  });

  it("ignores a phrase the engine heard nothing in", () => {
    expect(interpret("  ", phrase(0), "listening")).toEqual({ kind: "ignore" });
  });
});

describe("worthHearing", () => {
  it("skips a long phrase while paused: the room's talk is not 'resume'", () => {
    expect(worthHearing(phrase(0, 5_000), "paused")).toBe(false);
    expect(worthHearing(phrase(0, 600), "paused")).toBe(true);
    expect(worthHearing(phrase(0, 5_000), "listening")).toBe(true);
  });
});

describe("PhraseCutter", () => {
  it("cuts a phrase at a pause and counts the quiet before it", () => {
    const c = new PhraseCutter();
    const out = feed(c, silence(3_500), voice(500), silence(1_000));
    expect(out).toHaveLength(1);
    const [p] = out as [Phrase];
    // The phrase carries a little pre-roll, so its quiet is the silence less that.
    expect(p.quietBeforeMs).toBeGreaterThanOrEqual(3_100);
    expect(p.quietBeforeMs).toBeLessThanOrEqual(3_500);
    expect(p.endMs - p.startMs).toBeGreaterThanOrEqual(500);
  });

  it("keeps the gap between two words inside one phrase", () => {
    const c = new PhraseCutter();
    expect(feed(c, voice(300), silence(300), voice(300), silence(1_000))).toHaveLength(1);
  });

  it("splits two phrases a second apart, the second's quiet counted from the first's end", () => {
    const c = new PhraseCutter();
    const out = feed(c, voice(400), silence(1_000), voice(400), silence(1_000));
    expect(out).toHaveLength(2);
    const second = out[1] as Phrase;
    expect(second.quietBeforeMs).toBeGreaterThan(600);
    expect(second.quietBeforeMs).toBeLessThan(1_000);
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
