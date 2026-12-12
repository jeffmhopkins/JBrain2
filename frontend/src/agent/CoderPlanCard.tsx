// A Coder session's plan (ACP `plan`, CODER_SESSIONS_PLAN §7): a read-only checklist at the
// head of the turn. Unlike jerv's `plan_card` there is nothing to approve — the agent writes
// the plan for itself and marks entries off as it works — so there are no buttons, only each
// entry's state. Binding mock docs/mocks/coder-session/a-own-screen.html (the Plan card).

import type { ReactNode } from "react";
import type { PlanEntry } from "./types";

const STATUS_LABEL: Record<PlanEntry["status"], string> = {
  completed: "completed",
  in_progress: "in progress",
  pending: "pending",
};

export function CoderPlanCard({ entries }: { entries: readonly PlanEntry[] }): ReactNode {
  const done = entries.filter((e) => e.status === "completed").length;
  return (
    <section className="coder-plan" aria-label="Plan">
      <div className="coder-plan-head">
        <b>Plan</b>
        <span>
          {done} of {entries.length} done
        </span>
      </div>
      <ul>
        {entries.map((e, i) => (
          // biome-ignore lint/suspicious/noArrayIndexKey: the plan is replaced whole, never reordered in place
          <li key={i} className={`coder-plan-item ${e.status}`}>
            <span className="coder-plan-box" aria-hidden="true">
              {e.status === "completed" ? "✓" : ""}
            </span>
            <span className="coder-plan-text">{e.content}</span>
            <span className="coder-plan-st">{STATUS_LABEL[e.status] ?? e.status}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}
