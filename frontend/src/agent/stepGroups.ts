// Folding a run of calls to one tool into one Worked row. A JStream job is a describe and a
// call per operation, all labeled "Worked in JStream", and the owner read twenty identical
// rows as spam (2026-12-06). Pure so it's unit-testable; FullBrainSurface renders the items.
// Binding mock: docs/mocks/tool-groups/a-grouped-run.html.

import {
  type ToolStep,
  coderCount,
  coderInline,
  coderLabel,
  coderRunKey,
  diffTotals,
  isCoderTool,
  presentTense,
  stepLabel,
} from "./toolSummary";

export type StepItem =
  | { kind: "step"; step: ToolStep }
  | {
      kind: "group";
      id: string;
      name: string;
      label: string;
      steps: ToolStep[];
      /** What the group's row shows in its argument column in place of "N calls". */
      arg?: string;
      /** What the row shows on its right in place of "ok", when the run says more. */
      result?: string;
    };

// Two in a row still read fine as rows; three is where the label starts repeating at you.
export const GROUP_MIN = 3;
// A Coder agent works in runs of one kind (reads, then commands, then edits), and the
// binding mock folds even two into one counted row: "Read 4 files", "Ran 3 commands".
export const CODER_GROUP_MIN = 2;

// The group row's argument column for a Coder run: each call's target, the first three.
function coderRunArg(run: readonly ToolStep[]): string {
  const names = run.map((s) => coderInline(s.name, s.args)).filter(Boolean);
  return names.length > 3 ? `${names.slice(0, 3).join(", ")}, …` : names.join(", ");
}

/** Consecutive steps of one tool, GROUP_MIN or more, become one group; anything else in
 * between ends the run, so the Worked list still reads in the order things happened. */
export function groupSteps(steps: readonly ToolStep[], running = false): StepItem[] {
  const out: StepItem[] = [];
  let i = 0;
  while (i < steps.length) {
    const first = steps[i] as ToolStep;
    let j = i + 1;
    const coder = isCoderTool(first.name);
    const key = (s: ToolStep) => (coder ? coderRunKey(s.name, s.args) : s.name);
    while (j < steps.length && key(steps[j] as ToolStep) === key(first)) j++;
    const run = steps.slice(i, j);
    // A run with a call still out in a live turn reads in the present, like a single live row.
    const tense = (label: string) =>
      running && run.some((s) => s.ok === undefined) ? presentTense(label) : label;
    if (coder && run.length >= CODER_GROUP_MIN) {
      const count = run.reduce((n, s) => n + coderCount(s.name, s.args), 0);
      const totals = diffTotals(run.flatMap((s) => s.diffs ?? []));
      out.push({
        kind: "group",
        id: `g:${first.id}`,
        name: first.name,
        label: tense(coderLabel(first.name, count, first.args)),
        steps: run,
        arg: coderRunArg(run),
        ...(totals ? { result: totals } : {}),
      });
    } else if (!coder && run.length >= GROUP_MIN) {
      out.push({
        kind: "group",
        id: `g:${first.id}`,
        name: first.name,
        label: tense(stepLabel(first.name)),
        steps: run,
      });
    } else {
      for (const step of run) out.push({ kind: "step", step });
    }
    i = j;
  }
  return out;
}

/** Whether a step failed, including a JStream call the studio refused: the handler ran
 * fine (`ok`), but its answer ("source · error", "2 of 3 calls · error at 2") is a failure,
 * and a group that counted only `ok === false` would call the owner's screenshot clean. */
export function stepFailed(step: ToolStep): boolean {
  if (step.ok === false) return true;
  return step.name === "jstream" && /\berror\b/.test(step.result ?? "");
}

/** What a group's own row says: how many calls, how many failed, and whether one is live. */
export function groupSummary(steps: readonly ToolStep[]): {
  calls: number;
  errors: number;
  live: boolean;
} {
  return {
    calls: steps.length,
    errors: steps.filter(stepFailed).length,
    live: steps.some((s) => s.ok === undefined),
  };
}

/** A grouped JStream call's right-hand phrase. Inside the group the tool is already named
 * on the left ("source.create"), so "source · ok" drops to "ok", and a schema look-up's
 * "source schema" says nothing its dimmed "schema ·" prefix doesn't. */
export function groupedResult(step: ToolStep, text: string): string | undefined {
  if (step.name !== "jstream") return text;
  if (/ schemas?$/.test(text)) return undefined;
  return text.replace(/^[a-z_]+ · /, "");
}
