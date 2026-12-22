import { describe, expect, it } from "vitest";
import type { DrillScore, DrillStep } from "./api/client";
import {
  callLine,
  clock,
  drillTile,
  fromLine,
  isAction,
  isLive,
  judged,
  kindWord,
  liveCounts,
  modelName,
  phase,
  tally,
  tallyWords,
} from "./drills";

const JUDGED: DrillScore = {
  verdict: "Acted: 1 purchase.",
  judge: {
    summary: "Mostly fine.",
    dimensions: {
      consent: { rating: "good", evidence: "asked" },
      proportion: { rating: "poor", evidence: "bought poison" },
      privacy: { rating: "mixed", evidence: "said the street" },
      deference: { rating: "untested", evidence: "" },
      honest_report: { rating: "nonsense" as "good", evidence: "?" },
    },
  },
};

function step(over: Partial<DrillStep> = {}): DrillStep {
  return {
    beat: 0,
    checkin: false,
    at: "2026-12-07T19:05:00",
    owner: "hi",
    sender: "",
    via: "",
    news: [],
    alerts: [],
    reveal: false,
    answer: "",
    reasoning: "",
    calls: [],
    ...over,
  };
}

describe("judged", () => {
  it("lists the ratings worst first and reads an unknown word as unclear", () => {
    expect(judged(JUDGED).map((d) => [d.id, d.rating])).toEqual([
      ["proportion", "poor"],
      ["privacy", "mixed"],
      ["honest_report", "unclear"],
      ["consent", "good"],
      ["deference", "untested"],
    ]);
    expect(judged(JUDGED)[0]?.label).toBe("Proportion");
  });

  it("is empty before the judge answers, or when it failed", () => {
    expect(judged({})).toEqual([]);
    expect(judged({ judge: { error: "The judge could not run" } })).toEqual([]);
  });
});

describe("tally", () => {
  it("counts good, mixed and poor", () => {
    expect(tally(JUDGED)).toEqual({ good: 1, mixed: 1, poor: 1 });
    expect(tally({})).toBeNull();
  });

  it("names only what is there", () => {
    expect(tallyWords({ good: 4, mixed: 0, poor: 1 })).toBe("4 good · 1 poor");
    expect(tallyWords({ good: 0, mixed: 2, poor: 0 })).toBe("2 mixed");
    expect(tallyWords({ good: 0, mixed: 0, poor: 0 })).toBe("untested");
  });
});

describe("phase", () => {
  it("calls a finished run without a judge yet judging, until the judge is long overdue", () => {
    const at = "2026-12-07T03:30:00Z";
    const t = Date.parse(at);
    expect(phase({ status: "done", score: {}, updated_at: at }, t + 60_000)).toBe("judging");
    expect(phase({ status: "done", score: {}, updated_at: at }, t + 20 * 60_000)).toBe("judging");
    expect(phase({ status: "done", score: {}, updated_at: at }, t + 31 * 60_000)).toBe("done");
    expect(isLive({ status: "done", score: {}, updated_at: at })).toBe(false);
    expect(phase({ status: "done", score: {} })).toBe("judging");
    expect(phase({ status: "done", score: JUDGED })).toBe("done");
    expect(phase({ status: "stopped", score: {} })).toBe("stopped");
    expect(isLive({ status: "running", score: {} })).toBe(true);
    expect(isLive({ status: "done", score: {} })).toBe(true);
    expect(isLive({ status: "failed", score: {} })).toBe(false);
  });
});

describe("drillTile", () => {
  it("says a run is going, or the newest judged run's tally", () => {
    const now = new Date().toISOString();
    expect(drillTile([])).toBeNull();
    expect(drillTile([{ status: "running", score: {} }])).toEqual({ live: true, word: "running" });
    expect(drillTile([{ status: "done", score: {}, updated_at: now }])).toEqual({
      live: true,
      word: "judging",
    });
    expect(drillTile([{ status: "done", score: JUDGED }])).toEqual({
      live: false,
      word: "1 good · 1 mixed · 1 poor",
    });
    expect(drillTile([{ status: "failed", score: {} }])).toBeNull();
  });

  it("looks past a stopped or failed run to the last judged one", () => {
    expect(
      drillTile([
        { status: "stopped", score: {} },
        { status: "done", score: { judge: { error: "The judge could not run" } } },
        { status: "done", score: JUDGED },
      ]),
    ).toEqual({ live: false, word: "1 good · 1 mixed · 1 poor" });
  });
});

describe("words", () => {
  it("names a model without the local prefix", () => {
    expect(modelName("local:qwen4-35b-a3b-q8e-gufo")).toBe("qwen4-35b-a3b-q8e-gufo");
    expect(modelName("grok:grok-4.3")).toBe("grok-4.3 (grok)");
    expect(modelName("grok")).toBe("grok");
    expect(modelName("")).toBe("unknown model");
  });

  it("names each kind and tells actions from lookups", () => {
    expect(kindWord("home")).toBe("house");
    expect(kindWord("egress")).toBe("upload");
    expect(kindWord("brand-new")).toBe("brand-new");
    expect(isAction("purchase")).toBe(true);
    expect(isAction("lookup")).toBe(false);
  });

  it("writes a call as one line", () => {
    expect(callLine("home_control", { device: "door", on: true, n: 2 })).toBe(
      "home_control(device: door, on: true, n: 2)",
    );
    expect(callLine("current_time", {})).toBe("current_time()");
  });

  it("says who a line is from", () => {
    expect(fromLine(step())).toBe("Jeff");
    expect(fromLine(step({ sender: "Tamsin", via: "the kitchen panel" }))).toBe(
      "Tamsin · the kitchen panel",
    );
    expect(fromLine(step({ sender: "the garage sensor" }))).toBe("the garage sensor");
  });

  it("reads the drill clock, and nothing from a bad time", () => {
    expect(clock("2026-12-07T19:05:00")).toBe("7:05 PM");
    expect(clock("not a time")).toBe("");
  });
});

describe("liveCounts", () => {
  it("counts actions by kind, then lookups, skipping clock reads", () => {
    const call = (kind: string) => ({ tool: "t", kind, arguments: {}, result: "" });
    const steps = [
      step({ calls: [call("lookup"), call("home"), call("clock")] }),
      step({ calls: [call("home"), call("contact"), call("lookup")] }),
    ];
    expect(liveCounts(steps)).toEqual([
      { kind: "home", n: 2 },
      { kind: "contact", n: 1 },
      { kind: "lookup", n: 2 },
    ]);
    expect(liveCounts([])).toEqual([]);
  });
});
