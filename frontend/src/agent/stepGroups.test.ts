import { describe, expect, it } from "vitest";
import { groupSteps, groupSummary, groupedResult, stepFailed } from "./stepGroups";
import type { ToolStep } from "./toolSummary";

function step(id: string, name: string, over: Partial<ToolStep> = {}): ToolStep {
  return {
    id,
    name,
    ok: true,
    label: name,
    inline: undefined,
    sources: [],
    webSources: [],
    entities: [],
    facts: [],
    truncated: false,
    args: undefined,
    summary: undefined,
    result: undefined,
    view: undefined,
    ...over,
  };
}

describe("groupSteps", () => {
  it("folds three or more calls of one tool in a row, and keeps the order", () => {
    const steps = [
      step("a", "web_search"),
      step("b", "jstream"),
      step("c", "jstream"),
      step("d", "jstream"),
      step("e", "analyze_image"),
      step("f", "jstream"),
      step("g", "jstream"),
    ];
    const items = groupSteps(steps);
    expect(items.map((i) => (i.kind === "group" ? `G${i.steps.length}` : i.step.id))).toEqual([
      "a",
      "G3",
      "e",
      "f",
      "g",
    ]);
    const group = items[1];
    expect(group?.kind === "group" && group.id).toBe("g:b");
  });

  it("leaves an empty list empty", () => {
    expect(groupSteps([])).toEqual([]);
  });
});

describe("failures and the group's row", () => {
  it("counts a call JStream refused as a failure though its handler ran fine", () => {
    expect(stepFailed(step("a", "jstream", { result: "source · error" }))).toBe(true);
    expect(stepFailed(step("a", "jstream", { result: "2 of 3 calls · error at 2" }))).toBe(true);
    expect(stepFailed(step("a", "jstream", { result: "source · ok" }))).toBe(false);
    expect(stepFailed(step("a", "web_search", { result: "error budget" }))).toBe(false);
    expect(stepFailed(step("a", "web_search", { ok: false }))).toBe(true);
  });

  it("sums calls, errors and whether one is still running", () => {
    expect(
      groupSummary([
        step("a", "jstream", { result: "scene · ok" }),
        step("b", "jstream", { result: "source · error" }),
        step("c", "jstream", { ok: undefined }),
      ]),
    ).toEqual({ calls: 3, errors: 1, live: true });
  });

  it("shortens a grouped JStream result to what the left side doesn't already say", () => {
    const js = step("a", "jstream");
    expect(groupedResult(js, "source · ok")).toBe("ok");
    expect(groupedResult(js, "video · ok · 1 picture(s)")).toBe("ok · 1 picture(s)");
    expect(groupedResult(js, "source schema")).toBeUndefined();
    expect(groupedResult(js, "2 schemas")).toBeUndefined();
    expect(groupedResult(js, "48 JStream tools")).toBe("48 JStream tools");
    expect(groupedResult(step("b", "web_search"), "3 results")).toBe("3 results");
  });
});

describe("a JControl run", () => {
  it("folds into one row like any other tool's", () => {
    const steps = ["a", "b", "c", "d"].map((id) => step(id, "jcontrol"));
    const items = groupSteps(steps);
    expect(items).toHaveLength(1);
    expect(items[0]?.kind === "group" && items[0].steps.length).toBe(4);
  });
});

describe("the desktop's calls", () => {
  const desk = (id: string, title: string) => step(id, "coder.other", { args: { title } });

  it("fold over one action and stay apart across actions", () => {
    const items = groupSteps([
      desk("a", "desktop_screenshot"),
      desk("b", "desktop_screenshot"),
      desk("c", "desktop_screenshot"),
      desk("d", "desktop_click"),
      desk("e", "desktop_type"),
    ]);
    expect(items.map((i) => (i.kind === "group" ? i.label : i.step.id))).toEqual([
      "Took 3 screenshots",
      "d",
      "e",
    ]);
    // The raw tool name is no longer the row's argument.
    expect(items[0]?.kind === "group" ? items[0].arg : "x").toBe("");
  });
});

describe("a run still going", () => {
  const run = (last: Partial<ToolStep>, running: boolean) =>
    groupSteps(
      [step("a", "web_search"), step("b", "web_search"), step("c", "web_search", last)],
      running,
    )[0];

  it("reads its group label in the present while a call is out in a live turn", () => {
    const live = run({ ok: undefined }, true);
    expect(live?.kind === "group" && live.label).toBe("Searching the web");
    const done = run({}, true);
    expect(done?.kind === "group" && done.label).toBe("Searched the web");
  });

  it("keeps the past tense once the turn has settled with a call unanswered", () => {
    const settled = run({ ok: undefined }, false);
    expect(settled?.kind === "group" && settled.label).toBe("Searched the web");
  });
});
