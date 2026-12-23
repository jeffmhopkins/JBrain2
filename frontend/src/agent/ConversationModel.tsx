// The chat's reasoning level: a row of its panel's Settings tab whose sheet holds the pick
// (long-pressing the omnibox's Research / Full Brain tab opens the tab). The model list that
// sat above it is gone (owner 2026-12-22: a chat runs on the default route), so this is the
// one per-chat pick. It rides every turn of the open chat (useFullBrain's per-session
// override) and clears on reload; it never changes the global task routing in Settings.

import { type ReactNode, useEffect, useState } from "react";
import type { ReasoningEffort } from "../api/client";
import { api } from "../api/client";
import { PickOne } from "../components/PickOne";
import { SettingRow, SettingSheet } from "./SettingRow";

interface Props {
  /** The open chat's current reasoning override, or null when it runs at the route's
   * own effort (shown as the "(default)"-marked level). */
  effort: ReasoningEffort | null;
  /** Apply a reasoning level, or null to clear back to the route's default. */
  onChooseEffort: (effort: ReasoningEffort | null) => void;
}

const EFFORTS: ReasoningEffort[] = ["none", "low", "medium", "high"];
const EFFORT_LABEL: Record<ReasoningEffort, string> = {
  none: "None",
  low: "Low",
  medium: "Medium",
  high: "High",
};
// What a reasoning model runs at when the route carries no effort at all — the
// model's own built-in default (the router's medium-bucket contract for agent.turn).
// Only a last-resort fallback: the route's real effective effort (from the settings
// snapshot) is preferred, so the marked level reflects what a turn ACTUALLY runs at.
const FALLBACK_DEFAULT: ReasoningEffort = "medium";

export function ConversationModel({ effort, onChooseEffort }: Props): ReactNode {
  // agent.turn's effective effort from Settings — what a default-route turn ACTUALLY
  // runs at (a stored override, else the task's bucket, else the global default), marked
  // "(default)" so the owner sees what "leave it alone" means and it matches the truth.
  const [defaultLevel, setDefaultLevel] = useState<ReasoningEffort>(FALLBACK_DEFAULT);
  // Whether the default route (agent.turn) is itself reasoning-capable — the effort
  // control is drawn only then. The backend reports null here for a
  // non-reasoning route.
  const [routeReasons, setRouteReasons] = useState(false);
  // The levels the turn's model honors: an engine's model offers its own subset (Qwen4 has
  // two thinking levels), so a level that would run exactly like another is not offered.
  const [levels, setLevels] = useState<ReasoningEffort[]>(EFFORTS);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    let stale = false;
    api
      .getLlmSettings()
      .then((s) => {
        if (stale) return;
        // While an engine with levels of its own serves (Gufo) and agent.turn runs on it, a
        // turn carries THAT engine's one level, not the Standard effort — so the marked level
        // reads the engine's effective level, else what its model does with none sent.
        const engine = Object.values(s.engine_efforts ?? {}).find((e) => e.active);
        const turnSpec = s.tasks?.find((t) => t.id === "agent.turn")?.effective_spec;
        const onEngine = turnSpec?.startsWith("local:") ?? false;
        if (engine && onEngine) {
          setRouteReasons(engine.levels.length > 0);
          if (engine.levels.length > 0) setLevels(engine.levels);
          setDefaultLevel(engine.effective ?? engine.model_default ?? FALLBACK_DEFAULT);
          return;
        }
        const turn = s.tasks?.find((t) => t.id === "agent.turn");
        setRouteReasons(turn?.reasoning_effort != null);
        setDefaultLevel(turn?.reasoning_effort ?? s.reasoning_default ?? FALLBACK_DEFAULT);
      })
      // Unread, the level stays hidden: a level shown for a route that may not reason misleads.
      .catch(() => undefined);
    return () => {
      stale = true;
    };
  }, []);

  // A level the model dropped stays visible while it is picked or is still the stored default,
  // so it can be seen and changed.
  const offered = [...levels];
  for (const kept of [defaultLevel, effort]) {
    if (kept != null && !offered.includes(kept)) offered.push(kept);
  }

  // Tapping the "(default)"-marked level clears the override (null), so the route's own effort keeps
  // applying (and keeps tracking Settings).
  function armEffort(level: ReasoningEffort) {
    onChooseEffort(level === defaultLevel ? null : level);
  }

  if (!routeReasons) return null;
  const picked = effort ?? defaultLevel;
  return (
    <>
      <SettingRow
        title="Reasoning"
        value={EFFORT_LABEL[picked]}
        changed={picked !== defaultLevel}
        onOpen={() => setOpen(true)}
      />
      {open && (
        <SettingSheet
          title="Reasoning"
          hint="How hard the model thinks in this chat. Only this chat, until the app reloads."
          onClose={() => setOpen(false)}
        >
          <PickOne
            label="Reasoning level"
            options={offered.map((e) => ({
              key: e,
              label: EFFORT_LABEL[e],
              sub: e === defaultLevel ? "(default)" : undefined,
            }))}
            value={picked}
            onPick={armEffort}
            repick
          />
        </SettingSheet>
      )}
    </>
  );
}
