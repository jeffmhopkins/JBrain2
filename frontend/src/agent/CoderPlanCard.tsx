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

/** The entry the agent is on: the one marked in progress, else the next one still to do. */
export function currentEntry(entries: readonly PlanEntry[]): PlanEntry | undefined {
  return (
    entries.find((e) => e.status === "in_progress") ?? entries.find((e) => e.status === "pending")
  );
}

/** An entry's state as a glyph: an open ring to do, a turning arc while on it, a check done. */
export function PlanStatusIcon({ status }: { status: PlanEntry["status"] }): ReactNode {
  return (
    <svg className={`coder-plan-ic ${status}`} viewBox="0 0 16 16" aria-hidden="true">
      {status === "completed" ? (
        <>
          <circle cx="8" cy="8" r="7.25" />
          <path d="M4.9 8.2l2.1 2.1 4.1-4.4" />
        </>
      ) : status === "in_progress" ? (
        <>
          <circle className="trk" cx="8" cy="8" r="6.25" />
          <path className="arc" d="M8 1.75a6.25 6.25 0 0 1 6.25 6.25" />
          <circle className="dot" cx="8" cy="8" r="2.25" />
        </>
      ) : (
        <circle cx="8" cy="8" r="6.25" />
      )}
    </svg>
  );
}

export function CoderPlanCard({
  entries,
  bare = false,
}: {
  entries: readonly PlanEntry[];
  /** Inside a sheet already titled "Plan": no frame and no title of its own. */
  bare?: boolean;
}): ReactNode {
  const done = entries.filter((e) => e.status === "completed").length;
  const now = currentEntry(entries);
  return (
    <section className={bare ? "coder-plan bare" : "coder-plan"} aria-label="Plan">
      <div className="coder-plan-head">
        {!bare && <b>Plan</b>}
        <span className="coder-plan-count">
          {done} of {entries.length} done
        </span>
      </div>
      {/* One segment per entry, so the bar reads which steps are done, not only how many. */}
      <div className="coder-plan-bar" aria-hidden="true">
        {entries.map((e, i) => (
          // biome-ignore lint/suspicious/noArrayIndexKey: the plan is replaced whole, never reordered in place
          <i key={i} className={e.status} />
        ))}
      </div>
      <ol>
        {entries.map((e, i) => (
          <li
            // biome-ignore lint/suspicious/noArrayIndexKey: the plan is replaced whole, never reordered in place
            key={i}
            className={`coder-plan-item ${e.status}${e === now ? " now" : ""}`}
            aria-current={e === now ? "step" : undefined}
          >
            <PlanStatusIcon status={e.status} />
            <span className="coder-plan-main">
              <span className="coder-plan-text">{e.content}</span>
              {e.status === "in_progress" ? (
                <span className="coder-plan-st">{STATUS_LABEL.in_progress}</span>
              ) : (
                <span className="coder-plan-sr">{STATUS_LABEL[e.status] ?? e.status}</span>
              )}
            </span>
            {e.priority === "high" && e.status !== "completed" && (
              <span className="coder-plan-pri">high</span>
            )}
          </li>
        ))}
      </ol>
    </section>
  );
}
