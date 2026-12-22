// The chat's model and reasoning level, in its panel's Settings tab (long-pressing the omnibox's
// Research / Full Brain tab opens it there; the bottom sheet that held these is gone, owner
// 2026-12-22). Lists the on-box models currently loaded (the quick, no-cold-load picks) plus an
// "Automatic" row that clears back to the resolved default. The model and the reasoning level are
// INDEPENDENT per-conversation picks: either can be set without the other, so the owner can dial
// reasoning on the default route (Automatic) without also pinning a model. Both ride every turn of
// the open chat (useFullBrain's per-session overrides) and clear on reload — they never change
// the global task routing in Settings.

import { type ReactNode, useEffect, useState } from "react";
import type { ReasoningEffort } from "../api/client";
import { api } from "../api/client";
import type { ModelPick } from "./useFullBrain";

interface Props {
  /** The open chat's current model pick, or null when it runs on the default route. */
  model: ModelPick | null;
  /** The open chat's current reasoning override, or null when it runs at the route's
   * own effort (shown as the "(default)"-marked pill). */
  effort: ReasoningEffort | null;
  /** Apply a model pick, or null to clear back to Automatic. */
  onChooseModel: (pick: ModelPick | null) => void;
  /** Apply a reasoning level, or null to clear back to the route's default. */
  onChooseEffort: (effort: ReasoningEffort | null) => void;
}

interface Row {
  id: string;
  label: string;
  /** False for the current pick when it's no longer resident (unloaded since chosen). */
  loaded: boolean;
  /** Honors a reasoning level — surfaces the effort control when any listed model does. */
  reasons: boolean;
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
// snapshot) is preferred, so the marked pill reflects what a turn ACTUALLY runs at.
const FALLBACK_DEFAULT: ReasoningEffort = "medium";

export function ConversationModel({
  model,
  effort,
  onChooseModel,
  onChooseEffort,
}: Props): ReactNode {
  // null = still loading; [] = loaded but nothing resident.
  const [rows, setRows] = useState<Row[] | null>(null);
  // agent.turn's effective effort from Settings — what a default-route turn ACTUALLY
  // runs at (a stored override, else the task's bucket, else the global default), marked
  // "(default)" so the owner sees what "leave it alone" means and it matches the truth.
  const [defaultLevel, setDefaultLevel] = useState<ReasoningEffort>(FALLBACK_DEFAULT);
  // Whether the default route (agent.turn) is itself reasoning-capable — the effort
  // control is meaningful on Automatic only then. The backend reports null here for a
  // non-reasoning route.
  const [routeReasons, setRouteReasons] = useState(false);
  // The levels the turn's model honors: an engine's model offers its own subset (Qwen4 has
  // two thinking levels), so a pill that would run exactly like another is not offered.
  const [levels, setLevels] = useState<ReasoningEffort[]>(EFFORTS);

  useEffect(() => {
    let stale = false;
    api
      .getLlmSettings()
      .then((s) => {
        if (stale) return;
        setRows(
          s.local_models
            .filter((m) => m.loaded)
            .map((m) => ({
              id: m.id,
              label: m.label,
              loaded: true,
              reasons: m.supports_reasoning,
            })),
        );
        // While an engine with levels of its own serves (Gufo) and agent.turn runs on
        // it, a turn carries THAT engine's level, not the Standard effort — so the marked
        // pill reads the engine's effective level, else what its model does with none sent.
        const engine = Object.values(s.engine_efforts ?? {}).find((e) => e.active);
        const onEngine = engine?.tasks.find((t) => t.id === "agent.turn" && t.applies);
        if (engine && onEngine) {
          setRouteReasons(engine.levels.length > 0);
          if (engine.levels.length > 0) setLevels(engine.levels);
          setDefaultLevel(onEngine.effective ?? engine.model_default ?? FALLBACK_DEFAULT);
          return;
        }
        const turn = s.tasks?.find((t) => t.id === "agent.turn");
        setRouteReasons(turn?.reasoning_effort != null);
        setDefaultLevel(turn?.reasoning_effort ?? s.reasoning_default ?? FALLBACK_DEFAULT);
      })
      .catch(() => {
        if (!stale) setRows([]);
      });
    return () => {
      stale = true;
    };
  }, []);

  // Keep the current pick visible even if it's no longer resident (unloaded since it
  // was chosen), so the owner still sees — and can clear — the active choice.
  const list: Row[] = rows ?? [];
  const withSelected =
    model && !list.some((r) => r.id === model.id)
      ? [...list, { id: model.id, label: model.label, loaded: false, reasons: false }]
      : list;
  // The level control earns its place when it can ever apply: the default route reasons
  // (so it works on Automatic), or a listed/loaded model does.
  const showEfforts = routeReasons || withSelected.some((r) => r.reasons);
  // A level the model dropped stays visible while it is picked or is still the stored default,
  // so it can be seen and changed.
  const offered = [...levels];
  for (const kept of [defaultLevel, effort]) {
    if (kept != null && !offered.includes(kept)) offered.push(kept);
  }

  // A level is set independently of the model pick — so a default-route conversation can
  // carry a reasoning level with no model change. Tapping the
  // "(default)"-marked pill clears the override (null), so the route's own effort keeps
  // applying (and keeps tracking Settings).
  function armEffort(level: ReasoningEffort) {
    onChooseEffort(level === defaultLevel ? null : level);
  }

  return (
    <>
      <p className="cp-sec">Model</p>
      <div className="cp-group cp-model" aria-label="Agent model">
        <button
          type="button"
          aria-pressed={model === null}
          className="cp-row"
          onClick={() => onChooseModel(null)}
        >
          <span className="cp-meta">
            <b>Automatic</b>
            <small>default route</small>
          </span>
          {model === null && (
            <span className="model-row-check" aria-hidden="true">
              ✓
            </span>
          )}
        </button>
        {withSelected.map((row) => {
          const on = model?.id === row.id;
          return (
            <button
              key={row.id}
              type="button"
              aria-pressed={on}
              className="cp-row"
              onClick={() => onChooseModel({ id: row.id, label: row.label })}
            >
              <span className="cp-meta">
                <b>{row.label}</b>
                <small>{row.loaded ? "loaded" : "not loaded"}</small>
              </span>
              {on && (
                <span className="model-row-check" aria-hidden="true">
                  ✓
                </span>
              )}
            </button>
          );
        })}
        {rows !== null && withSelected.length === 0 && (
          <p className="cp-note">
            No models loaded. Load one from Settings to run this chat on it.
          </p>
        )}
      </div>
      {showEfforts && (
        <>
          <p className="cp-sec">Reasoning</p>
          <div className="seg-row model-effort-row" aria-label="Reasoning level">
            {offered.map((e) => {
              const on = (effort ?? defaultLevel) === e;
              return (
                <button
                  key={e}
                  type="button"
                  className={`seg${on ? " seg-on" : ""}`}
                  aria-pressed={on}
                  onClick={() => armEffort(e)}
                >
                  <span>{EFFORT_LABEL[e]}</span>
                  {e === defaultLevel && <span className="model-effort-default">(default)</span>}
                </button>
              );
            })}
          </div>
          <p className="cp-note">
            How hard a reasoning model thinks in this chat. Applies whether or not a model is
            pinned; models without a reasoning control ignore it.
          </p>
        </>
      )}
    </>
  );
}
