// The Coder chat's Plan/Build toggle, over the composer. Plan runs OpenCode's read-only plan
// agent, so the coder reads and proposes before it changes anything; when a plan turn has
// answered, "Build this plan" switches back to Build and tells the agent to go ahead.
//
// The pick is the owner's per session, kept on this device: OpenCode holds a session's mode
// in memory only, so every turn sends it and the server never needs to remember it.
import { type ReactNode, useCallback, useState } from "react";
import type { CoderMode } from "../agent/types";

export const BUILD_PROMPT = "The plan is approved. Go ahead and build it.";

const KEY = "jbrain.coder.mode.";
const HINT = "Reads and proposes; changes nothing.";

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

/** Whether the chat's newest turn is a settled answer a plan could be built from. */
export function planReady(
  messages: readonly { role: string; text: string; streaming: boolean; stopReason?: string }[],
): boolean {
  const last = messages[messages.length - 1];
  return (
    last !== undefined &&
    last.role === "assistant" &&
    !last.streaming &&
    last.text.trim() !== "" &&
    (last.stopReason === undefined || last.stopReason === "end_turn")
  );
}

export function ModeBar({
  mode,
  onMode,
  canBuild,
  busy,
  onBuild,
  children,
}: {
  mode: CoderMode;
  onMode: (mode: CoderMode) => void;
  /** A plan turn has answered, so there is a plan to build. */
  canBuild: boolean;
  busy: boolean;
  onBuild: () => void;
  /** The plan line, sharing this row so the composer keeps its height on a phone. */
  children?: ReactNode;
}): ReactNode {
  const build = mode === "plan" && canBuild && !busy;
  return (
    <div className={`coder-modebar${mode === "plan" ? " plan" : ""}`}>
      <fieldset className="coder-modeseg" aria-label="Agent mode">
        {(["build", "plan"] as const).map((value) => (
          <button
            key={value}
            type="button"
            aria-pressed={mode === value}
            className={mode === value ? `on ${value}` : value}
            title={value === "plan" ? HINT : undefined}
            onClick={() => onMode(value)}
          >
            {value === "plan" ? "Plan" : "Build"}
          </button>
        ))}
      </fieldset>
      {build ? (
        <button type="button" className="coder-btn pri coder-buildplan" onClick={onBuild}>
          Build this plan
        </button>
      ) : (
        (children ?? (mode === "plan" && <span className="coder-modehint">{HINT}</span>))
      )}
    </div>
  );
}
