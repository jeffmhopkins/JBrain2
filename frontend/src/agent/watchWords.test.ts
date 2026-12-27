import { describe, expect, it } from "vitest";
import {
  type WatchLike,
  cadencePill,
  leftFraction,
  newsLine,
  prettyName,
  shortLeft,
  timeLeft,
  watchTitle,
  watchTone,
} from "./watchWords";

const NOW = Date.parse("2026-12-27T17:20:00Z");
const iso = (minutes: number) => new Date(NOW + minutes * 60_000).toISOString();

function w(over: Partial<WatchLike> = {}): WatchLike {
  return {
    name: "wheres-the-iss",
    state: "watching",
    every_seconds: 300,
    expires_at: iso(75),
    failing: false,
    started_at: iso(-45),
    last_run_at: iso(-1),
    ...over,
  };
}

describe("a watch's words", () => {
  it("reads by its title, else its slug prettified", () => {
    expect(watchTitle(w())).toBe("Wheres the iss");
    expect(watchTitle(w({ title: "Where's the ISS" }))).toBe("Where's the ISS");
    expect(prettyName("")).toBe("Widget");
  });

  it("pills its cadence, or that it is paused or asking", () => {
    expect(cadencePill(w())).toEqual({ text: "Every 5 min", tone: "ok" });
    expect(cadencePill(w({ every_seconds: 60 })).text).toBe("Every minute");
    expect(cadencePill(w({ every_seconds: 90 })).text).toBe("Every 90 s");
    expect(cadencePill(w({ state: "paused" }))).toEqual({ text: "Paused", tone: "grey" });
    expect(cadencePill(w({ failing: true })).tone).toBe("bad");
    expect(cadencePill(w({ last_push_at: iso(-8), pushed_today: true })).tone).toBe("amb");
    // A push from before the owner's day is news, not a warning.
    expect(cadencePill(w({ last_push_at: iso(-8), pushed_today: false })).tone).toBe("ok");
  });

  it("says the newest news: failing, paused, pushed or when it last looked", () => {
    expect(newsLine(w())).toEqual({
      text: expect.stringMatching(/^Checked .* · nothing pushed yet$/),
      tone: "ok",
    });
    expect(newsLine(w({ last_run_at: null })).text).toBe("Not run yet · nothing pushed yet");
    const push = { last_push_at: iso(-8), last_push_line: "N100DZ 4.1 nm" };
    const pushed = newsLine(w({ ...push, pushed_today: true }));
    expect(pushed.tone).toBe("amb");
    expect(pushed.text).toMatch(/^Pushed \d.*: N100DZ 4.1 nm$/);
    expect(watchTone(w({ ...push, pushed_today: true }))).toBe("amb");
    // Yesterday's push still reads in the news line, with its day, but colours nothing.
    const older = newsLine(w({ ...push, pushed_today: false }));
    expect(older.tone).toBe("ok");
    expect(older.text).toMatch(/^Pushed \D+ ?\d+, .*: N100DZ 4.1 nm$/);
    expect(watchTone(w({ ...push, pushed_today: false }))).toBe("ok");
    const failing = newsLine(w({ failing: true, last_error: "503", last_ok_at: iso(-40) }));
    expect(failing.tone).toBe("bad");
    expect(failing.text).toMatch(/^Failing: 503 · last good /);
    expect(newsLine(w({ state: "paused", paused_at: iso(-15) })).text).toMatch(/^Paused at /);
    expect(newsLine(w({ state: "asking" })).text).toBe("Waits for your OK on its card in the chat");
    expect(watchTone(w({ state: "paused", failing: true }))).toBe("grey");
  });

  it("counts its time down", () => {
    expect(leftFraction(w(), NOW)).toBeCloseTo(75 / 120);
    expect(leftFraction(w({ started_at: null }), NOW)).toBe(0);
    expect(timeLeft(iso(75), NOW)).toBe("1h 15m left");
    expect(timeLeft(iso(60), NOW)).toBe("1h left");
    expect(timeLeft(iso(40), NOW)).toBe("40m left");
    expect(timeLeft(iso(0.5), NOW)).toBe("under a minute left");
    expect(timeLeft(iso(-1), NOW)).toBe("ending");
    expect(shortLeft(iso(75), NOW)).toBe("1:15");
    expect(shortLeft(iso(28), NOW)).toBe("0:28");
    expect(shortLeft(iso(-3), NOW)).toBe("0:00");
  });
});
