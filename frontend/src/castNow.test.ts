import { describe, expect, it } from "vitest";
import type { CastNow } from "./api/client";
import { fromWords, showing, stopsByCast, tvsWords, whenWords } from "./castNow";

const T0 = Date.parse("2026-12-22T19:00:00-05:00");

function row(over: Partial<CastNow> = {}): CastNow {
  return {
    notice_id: "n1",
    tv_id: "tv1",
    tv_name: "Parents",
    sender: "jerv",
    title: "Starbase pad cam",
    started_at: new Date(T0 - 24 * 60_000).toISOString(),
    until: new Date(T0 + 11 * 3600_000).toISOString(),
    kind: "cast",
    ...over,
  };
}

describe("showing", () => {
  it("keeps a row the box hasn't seen leave, and one it can't reach", () => {
    const rows = [
      row(),
      row({ tv_id: "a", on_screen: "cast-1" }),
      row({ tv_id: "b", on_screen: "unknown" }),
      row({ tv_id: "c", on_screen: null }),
      row({ tv_id: "d", ended_at: new Date(T0).toISOString() }),
      row({ tv_id: "e", until: new Date(T0 - 1).toISOString() }),
    ];
    expect(showing(rows, T0).map((r) => r.tv_id)).toEqual(["tv1", "a", "b"]);
  });
});

describe("fromWords", () => {
  it("names the screen, Jerv or the rule that put it up", () => {
    expect(fromWords(row({ sender: "owner" }))).toBe("from Cast");
    expect(fromWords(row({ sender: "owner", kind: "live" }))).toBe("from Cameras");
    expect(fromWords(row())).toBe("started by Jerv");
    expect(fromWords(row({ sender: "workflow:front door" }))).toBe("rule: front door");
    expect(fromWords(row({ sender: "ops" }))).toBe("from Ops");
    expect(fromWords(row({ sender: "debug" }))).toBe("from a jbrain test");
  });
});

describe("whenWords", () => {
  it("says how long it has been up and the time it comes down", () => {
    expect(whenWords(row(), T0, "America/New_York")).toBe("24 min · comes down by 6:00 AM");
  });
  it("counts down its last minutes", () => {
    const r = row({
      started_at: new Date(T0 - 12_000).toISOString(),
      until: new Date(T0 + 18_000).toISOString(),
    });
    expect(whenWords(r, T0)).toBe("just now · 0:18 left");
  });
  it("reads hours past the first", () => {
    const r = row({ started_at: new Date(T0 - 125 * 60_000).toISOString() });
    expect(whenWords(r, T0, "America/New_York")).toMatch(/^2 h 5 min · /);
    const even = row({ started_at: new Date(T0 - 120 * 60_000).toISOString() });
    expect(whenWords(even, T0, "America/New_York")).toMatch(/^2 h · /);
  });
});

describe("tvsWords and stopsByCast", () => {
  it("counts TVs and groups Stop all by cast", () => {
    expect(tvsWords(1)).toBe("1 TV");
    expect(tvsWords(3)).toBe("3 TVs");
    const by = stopsByCast([row(), row({ tv_id: "tv2" }), row({ notice_id: "n2", tv_id: "tv3" })]);
    expect([...by]).toEqual([
      ["n1", ["tv1", "tv2"]],
      ["n2", ["tv3"]],
    ]);
  });
});
