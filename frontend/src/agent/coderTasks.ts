// A Coder turn read as its plan rather than as its calls (the Overview, owner 2026-12-13,
// mock docs/mocks/coder-session/views.html): each plan item with the steps the agent took
// while that item was the one in progress. The agent marks an item in progress through its
// todo tool, so a step belongs to whichever item the latest todo call before it named.

import { stepFailed } from "./stepGroups";
import { type ToolStep, toolStep } from "./toolSummary";
import type { ToolActivity } from "./transcript";
import type { PlanEntry } from "./types";

export interface CoderTask {
  /** The item's text, without the "- " that marks a subtask. */
  content: string;
  status: PlanEntry["status"];
  /** A subtask of the item above it: written "- …" (deploy/coder/AGENTS.md asks for it). */
  sub: boolean;
  steps: ToolStep[];
  failed: number;
}

export interface CoderTurnTasks {
  tasks: CoderTask[];
  /** Steps taken while no item was in progress: before the first plan, or between items. */
  loose: ToolStep[];
  /** The item in progress now, if any. */
  current: CoderTask | undefined;
  /** The plan as the agent wrote it (subtask marks kept): the next turn's `prior`. */
  entries: readonly PlanEntry[];
}

const SUB = /^\s*(?:[-*•]\s+|\s{2,})/;

/** `prior` is the plan as the turn began (the newest earlier one), so a turn that only
 * works on, and never rewrites, the plan still files its steps under the item. */
export function coderTasks(
  tools: readonly ToolActivity[],
  plan: readonly PlanEntry[] | undefined,
  prior: readonly PlanEntry[] = [],
): CoderTurnTasks {
  let latest: readonly PlanEntry[] = prior;
  let current = prior.find((e) => e.status === "in_progress")?.content;
  const byItem = new Map<string, ToolStep[]>();
  const loose: ToolStep[] = [];
  for (const tool of tools) {
    const step = toolStep(tool);
    if (step.todos) {
      latest = step.todos;
      current = step.todos.find((e) => e.status === "in_progress")?.content;
      continue;
    }
    if (current === undefined) {
      loose.push(step);
      continue;
    }
    const list = byItem.get(current);
    if (list) list.push(step);
    else byItem.set(current, [step]);
  }
  // The plan event, when the agent sent one, is the newest whole list; a todo call is too.
  const final = plan && plan.length > 0 ? plan : latest;
  const tasks = final.map((e): CoderTask => {
    const steps = byItem.get(e.content) ?? [];
    byItem.delete(e.content);
    return {
      content: e.content.replace(SUB, ""),
      status: e.status,
      sub: SUB.test(e.content),
      steps,
      failed: steps.filter(stepFailed).length,
    };
  });
  // An item renamed or dropped since its steps ran: its steps are still the turn's work.
  for (const steps of byItem.values()) loose.push(...steps);
  return { tasks, loose, current: tasks.find((t) => t.status === "in_progress"), entries: final };
}
