import { describe, expect, it } from "vitest";
import { lyricsLengthS } from "./MusicScreen";

describe("lyricsLengthS", () => {
  it("gives each sung line two bars, each tag one, plus four", () => {
    // 4 lines, 1 tag: 13 bars of 4/4 at 120 BPM = 26 s, floored to 30 s.
    expect(lyricsLengthS("[Verse]\na\nb\nc\nd", 120, "4")).toBe(30);
    // 40 lines at 60 BPM in 4/4 = 84 bars x 4 s = 336 s, so 5 min 40.
    expect(lyricsLengthS(Array(40).fill("la").join("\n"), 60, "4")).toBe(340);
    // 80 lines: 164 bars x 4 s, capped at the render's 8 min.
    expect(lyricsLengthS(Array(80).fill("la").join("\n"), 60, "4")).toBe(480);
  });

  it("reads 6/8 as three quarter beats a bar, and ignores blank lines", () => {
    // 10 lines + 4 = 24 bars x 1.5 s at 120 BPM = 36 s, so 40 s.
    expect(lyricsLengthS(`${Array(10).fill("la").join("\n\n")}\n`, 120, "6")).toBe(40);
  });
});
