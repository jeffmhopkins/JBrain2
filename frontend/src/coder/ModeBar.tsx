// The Coder chat's Build | Plan tabs and its plan pill, both inside the composer the way the
// home box carries its mode row and jerv's plan pill (owner, 2026-12-19: "more like normal
// chat, where if it makes a plan it goes into the combo box"). Plan runs OpenCode's no-edit
// plan agent, so the coder reads and proposes before it changes anything; when a plan turn
// has answered, the pill reads "awaiting approval" and its sheet holds the plan and
// "Build this plan", which switches back to Build and tells the agent to go ahead.
//
// The pick is the owner's per session, kept on this device: OpenCode holds a session's mode
// in memory only, so every turn sends it and the server never needs to remember it.
import { type CSSProperties, type ReactNode, useCallback, useRef, useState } from "react";
import { CoderPlanCard } from "../agent/CoderPlanCard";
import { Markdown } from "../agent/markdown";
import type { CoderMode, PlanEntry } from "../agent/types";
import { Sheet } from "../components/Sheet";
import { CodeIcon, ListIcon } from "../components/icons";

export const BUILD_PROMPT = "The plan is approved. Go ahead and build it.";

const KEY = "jbrain.coder.mode.";
export const PLAN_HINT = "Reads and proposes; changes nothing.";

// Build is the steel of a live write, Plan the amber of read-only (DESIGN.md mode coding).
const TAB_COLOR: Record<CoderMode, CSSProperties> = {
  build: { "--mode": "var(--steel)", "--mode-tint": "var(--steel-tint)" } as CSSProperties,
  plan: { "--mode": "var(--amber)", "--mode-tint": "var(--amber-tint)" } as CSSProperties,
};

export function readMode(sid: string): CoderMode {
  try {
    return localStorage.getItem(KEY + sid) === "plan" ? "plan" : "build";
  } catch {
    return "build";
  }
}

/** The session's mode, remembered on this device. */
export function useCoderMode(sid: string): [CoderMode, (mode: CoderMode) => void] {
  const [mode, setState] = useState<CoderMode>(() => readMode(sid));
  const set = useCallback(
    (next: CoderMode) => {
      setState(next);
      try {
        if (next === "plan") localStorage.setItem(KEY + sid, next);
        else localStorage.removeItem(KEY + sid);
      } catch {
        // A private window keeps the pick for this visit only.
      }
    },
    [sid],
  );
  return [mode, set];
}

type Msg = { role: string; text: string; streaming: boolean; stopReason?: string };

/** Whether the chat's newest turn is a settled answer a plan could be built from. */
export function planReady(messages: readonly Msg[]): boolean {
  const last = messages[messages.length - 1];
  return (
    last !== undefined &&
    last.role === "assistant" &&
    !last.streaming &&
    last.text.trim() !== "" &&
    (last.stopReason === undefined || last.stopReason === "end_turn")
  );
}

/** Build | Plan as the composer's header row, in the home box's own segment styling. */
export function ModeTabs({
  mode,
  onMode,
}: {
  mode: CoderMode;
  onMode: (mode: CoderMode) => void;
}): ReactNode {
  return (
    <fieldset className="seg-row coder-modetabs" aria-label="Agent mode">
      {(["build", "plan"] as const).map((value) => {
        const on = mode === value;
        const Ic = value === "plan" ? ListIcon : CodeIcon;
        return (
          <button
            key={value}
            type="button"
            aria-pressed={on}
            className={`seg${on ? " seg-on" : ""}`}
            style={on ? TAB_COLOR[value] : undefined}
            title={value === "plan" ? PLAN_HINT : undefined}
            onClick={() => onMode(value)}
          >
            <span className="seg-ic">
              <Ic size={18} />
            </span>
            {value === "plan" ? "Plan" : "Build"}
          </button>
        );
      })}
    </fieldset>
  );
}

/**
 * The plan's pill in the composer foot. A plan turn that has answered is a proposal awaiting
 * approval, and its sheet carries the plan and the Build button; otherwise the agent's newest
 * checklist shows its progress, and its sheet the checklist. Nothing to show draws nothing.
 */
export function PlanPill({
  entries,
  proposal,
  busy,
  onBuild,
}: {
  entries: readonly PlanEntry[];
  /** The answered plan turn's text, when one is waiting to be built; null otherwise. */
  proposal: string | null;
  busy: boolean;
  /** Absent on a stopped session: there is no agent to build it. */
  onBuild?: (() => Promise<boolean>) | undefined;
}): ReactNode {
  const [open, setOpen] = useState(false);
  const [sending, setSending] = useState(false);
  // Two taps can land before the disabled button re-renders; one approval is one build turn.
  const inFlight = useRef(false);
  const awaiting = proposal !== null && onBuild !== undefined && !busy;
  if (!awaiting && entries.length === 0) return null;
  const done = entries.filter((e) => e.status === "completed").length;
  const all = entries.length > 0 && done === entries.length;
  const [flag, label] = awaiting
    ? ["not_approved", "awaiting approval"]
    : all
      ? ["complete", "plan complete"]
      : busy
        ? ["in_work", `working to plan · ${done}/${entries.length}`]
        : ["approved", `plan · ${done}/${entries.length}`];
  return (
    <>
      <button
        type="button"
        className={`plan-pill flag-${flag}`}
        title="The coder's plan — tap to see it"
        aria-label={
          awaiting ? "Plan: awaiting approval" : `Plan: ${done} of ${entries.length} done`
        }
        onClick={() => setOpen(true)}
      >
        <span className="plan-pill-dot" aria-hidden="true" />
        {label}
      </button>
      {open && (
        <Sheet title="Plan" onClose={() => setOpen(false)}>
          <div className="coder-plansheet">
            {entries.length > 0 && <CoderPlanCard entries={entries} bare />}
            {awaiting && (
              <>
                <div className="coder-plansheet-text">
                  <Markdown text={proposal} />
                </div>
                <button
                  type="button"
                  className="coder-btn pri"
                  disabled={sending}
                  onClick={async () => {
                    if (inFlight.current) return;
                    inFlight.current = true;
                    setSending(true);
                    // A refused send keeps the sheet open with its button, to try again.
                    const ok = await onBuild();
                    inFlight.current = false;
                    setSending(false);
                    if (ok) setOpen(false);
                  }}
                >
                  Build this plan
                </button>
              </>
            )}
          </div>
        </Sheet>
      )}
    </>
  );
}
