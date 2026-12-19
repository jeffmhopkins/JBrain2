// Helpers that run beside jerv (docs/plans/JERV_HELPERS_PLAN.md H2): while a chat turn's
// helpers work, each shows as a compact lane (label, glyph, the newest line of its work, a
// step bar) instead of the full accordion, so jerv's own stream stays the thing you read. A
// tap opens the accordion (SubagentFan) for the whole trace. Semantic color only, as the fan:
// steel running, green done, rose failed (DESIGN.md "Sub-agent spawning surfaces").

import { useState } from "react";
import type { ReactNode } from "react";
import { SubagentFan } from "./SubagentFan";
import type { SubagentFan as Fan, SubagentChild, ToolActivity } from "./transcript";

// A step bar needs a denominator the child never reports; this is the default research
// child's step cap (backend agent/tree.py CHILD_MAX_STEPS), so the bar reads "how far into
// its budget", and a child that ends early simply jumps to full.
const STEP_CAP = 42;
const LINE_MAX = 140;

const TOOL_WORD: Record<string, string> = {
  web_search: "Searching",
  web_fetch: "Reading",
  news: "Checking news",
  current_time: "Checking the time",
};

/** The newest thing a helper did, as one plain line: its last tool call, else the tail of
 * its thinking or answer, else its phase. */
export function laneLine(c: SubagentChild): string {
  if (c.status !== "running") {
    const s = (c.summary ?? "").replace(/\s+/g, " ").trim();
    return s.slice(0, LINE_MAX) || c.phase;
  }
  const trace = c.liveTrace ?? [];
  const last = trace.at(-1);
  if (c.liveText?.trim()) return tail(c.liveText);
  if (last?.kind === "tool") {
    const word = TOOL_WORD[last.name] ?? last.name;
    return last.arg ? `${word} · ${last.arg}` : word;
  }
  if (last?.kind === "reasoning") return tail(last.text);
  return c.phase || "queued";
}

function tail(text: string): string {
  const flat = text.replace(/\s+/g, " ").trim();
  return flat.length > LINE_MAX ? `…${flat.slice(-LINE_MAX)}` : flat;
}

function glyph(c: SubagentChild): ReactNode {
  if (c.status === "done")
    return (
      <span className="fb-hl-g done" aria-hidden="true">
        ✓
      </span>
    );
  if (c.status === "failed")
    return (
      <span className="fb-hl-g bad" aria-hidden="true">
        ✕
      </span>
    );
  return (
    <span className="fb-hl-g live" aria-hidden="true">
      <i />
      <i />
      <i />
    </span>
  );
}

function progress(c: SubagentChild): number {
  if (c.status !== "running") return 100;
  return Math.min(95, Math.round(((c.step ?? 0) / STEP_CAP) * 100));
}

// The spawn's result line when it started helpers instead of blocking on them (backend
// agent/spawn.py `_start_helpers`); a blocking fan's line counts "agents" instead. Lanes
// show only while the turn streams: on settle the `subagent_synthesis` roster card takes
// over, as it does for a blocking fan, so a finished and a reopened chat read the same.
const CREW_BRIEF = /^\d+ helpers? started$/;

/** True when this call's fan is a crew running beside jerv, as opposed to a fan jerv
 * blocked on (which keeps the accordion). */
export function isCrewFan(t: ToolActivity): boolean {
  return Boolean(t.fan) && CREW_BRIEF.test(t.result ?? "");
}

export function HelperLanes({
  fan,
  running,
  onStop,
  onOpen,
}: {
  fan: Fan;
  running: boolean;
  onStop?: (() => void) | undefined;
  onOpen?: ((sessionId: string) => void) | undefined;
}): ReactNode {
  const [open, setOpen] = useState(false);
  const children = fan.children;
  if (children.length === 0) return null;
  if (open)
    return (
      <div className="fb-hl-wrap">
        <SubagentFan fan={fan} running={running} onStop={onStop} onOpen={onOpen} />
        <button type="button" className="fb-hl-less" onClick={() => setOpen(false)}>
          Show as lanes
        </button>
      </div>
    );
  const live = children.filter((c) => c.status === "running").length;
  return (
    <section className="fb-hl" aria-label="Helpers">
      <output className="fb-hl-sr">
        {live > 0
          ? `${live} helper${live === 1 ? "" : "s"} running`
          : `${children.length} helpers finished`}
      </output>
      <div className="fb-hl-lanes">
        {children.map((c) => (
          <button
            key={c.childId}
            type="button"
            className={`fb-hl-lane ${c.status}`}
            onClick={() => setOpen(true)}
            aria-label={`${c.label}, ${c.status === "running" ? c.phase || "running" : c.status}. Show details`}
          >
            <span className="fb-hl-top">
              {glyph(c)}
              <span className="fb-hl-nm">{c.label}</span>
            </span>
            <span className="fb-hl-tx">{laneLine(c)}</span>
            <span className="fb-hl-pr" aria-hidden="true">
              <i style={{ width: `${progress(c)}%` }} />
            </span>
          </button>
        ))}
      </div>
    </section>
  );
}

/** The crew's count for the dock above the composer: every crew fan of the turn. */
export function crewCounts(tools: ToolActivity[]): {
  running: number;
  done: number;
  failed: number;
} {
  const n = { running: 0, done: 0, failed: 0 };
  for (const t of tools) {
    if (!isCrewFan(t)) continue;
    for (const c of t.fan?.children ?? []) n[c.status === "failed" ? "failed" : c.status] += 1;
  }
  return n;
}

/** The dock pill above the composer while helpers run: how many, and a Stop for the turn
 * (which ends every helper with it). */
export function HelperDock({
  running,
  done,
  failed = 0,
  onStop,
}: {
  running: number;
  done: number;
  failed?: number;
  onStop?: (() => void) | undefined;
}): ReactNode {
  if (running === 0) return null;
  const marks = [
    ...Array.from({ length: running }, () => "r"),
    ...Array.from({ length: done }, () => "d"),
    ...Array.from({ length: failed }, () => "f"),
  ];
  return (
    <div className="fb-hl-dock">
      <span className="fb-hl-marks" aria-hidden="true">
        {marks.map((m, i) => (
          // biome-ignore lint/suspicious/noArrayIndexKey: marks are positional counts
          <i key={i} className={m} />
        ))}
      </span>
      <span className="fb-hl-dock-t">
        {running} helper{running === 1 ? "" : "s"} running
        {done > 0 ? ` · ${done} done` : ""}
        {failed > 0 ? ` · ${failed} failed` : ""}
      </span>
      {onStop && (
        <button type="button" className="fb-hl-stop" onClick={onStop}>
          Stop
        </button>
      )}
    </div>
  );
}
