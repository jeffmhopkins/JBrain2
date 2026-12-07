// The Pooled engine's model picker (binding mock: docs/mocks/flash-model/a-model-row-sheet.html).
// The engine serves ONE model at a time, each on its own slot count; this sheet picks which, and
// the shared KV pool size kept per model. Continue hands the choice back to the Engine page,
// which arms its usual inline confirm — nothing changes from the sheet itself.

import { useState } from "react";
import type { FlashModel } from "../api/client";
import { Sheet } from "./Sheet";

/** "Qwen4 35B-A3B · vision + reasoning (Pooled engine)" → "Qwen4 35B-A3B". */
export function shortModelLabel(label: string): string {
  return label.split(" · ")[0] ?? label;
}

/** A Pooled-engine model's name in notices and logs: its short label, plus what sets the build apart
 *  ("+ Q8 engram" in its quant) so two builds of one model never read the same. The id itself
 *  when it is not a known Pooled-engine model. */
export function flashModelName(
  models: readonly FlashModel[] | undefined,
  id: string | null | undefined,
): string | null {
  const m = models?.find((x) => x.id === id);
  if (!m) return id ?? null;
  const variant = m.quant.split(" + ")[1];
  return variant ? `${shortModelLabel(m.label)} ${variant}` : shortModelLabel(m.label);
}

export function poolLabel(cells: number): string {
  return cells >= 1_048_576 ? `${Math.round(cells / 1_048_576)}M` : `${Math.round(cells / 1024)}k`;
}

export interface FlashModelChoice {
  id: string;
  pool: number;
}

export function FlashModelSheet({
  models,
  selected,
  serving,
  onClose,
  onContinue,
}: {
  models: FlashModel[];
  /** The model the Pooled engine is set to serve, and the one it serves now (null while the
   *  Pooled engine is not the one up). */
  selected: string | null;
  serving: string | null;
  onClose: () => void;
  onContinue: (choice: FlashModelChoice) => void;
}) {
  const [picked, setPicked] = useState<string | null>(selected);
  const [pools, setPools] = useState<Record<string, number>>(() =>
    Object.fromEntries(models.map((m) => [m.id, m.pool_cells])),
  );
  const chosen = models.find((m) => m.id === picked) ?? null;
  const pool = chosen ? (pools[chosen.id] ?? chosen.pool_cells) : null;
  const unchanged = chosen === null || (chosen.id === selected && pool === chosen.pool_cells);

  return (
    <Sheet title="Model on the Pooled engine" onClose={onClose}>
      <p className="sheet-hint">
        Installed models that run on this engine. Each serves its own slot count, and the pool size
        is kept per model.
      </p>
      <div className="fmodel-list">
        {models.map((m) => {
          const sel = m.id === picked;
          const cells = pools[m.id] ?? m.pool_cells;
          return (
            <div
              key={m.id}
              className={`fmodel-opt${sel ? " sel" : ""}${m.installed ? "" : " off"}`}
            >
              <label className="fmodel-head">
                <input
                  type="radio"
                  name="flash-model"
                  checked={sel}
                  disabled={!m.installed}
                  onChange={() => setPicked(m.id)}
                />
                <span className="fmodel-name">
                  <b>{shortModelLabel(m.label)}</b>
                  {m.id === serving ? (
                    <span className="fmodel-chip on">serving</span>
                  ) : m.id === selected ? (
                    <span className="fmodel-chip on">selected</span>
                  ) : (
                    <span className="fmodel-chip">{m.quant}</span>
                  )}
                  <small>
                    {m.installed
                      ? `now ${poolLabel(m.pool_cells)} pool, ~${Math.round(m.load_gb)} GB${
                          m.supports_vision ? " · vision" : ""
                        }`
                      : "Not installed — install it under On-box models"}
                  </small>
                </span>
              </label>
              {m.installed && m.pool_choices.length > 1 && (
                <fieldset className="fmodel-pool" aria-label={`${shortModelLabel(m.label)} pool`}>
                  <span className="fmodel-pl">Pool</span>
                  {m.pool_choices.map((c) => (
                    <button
                      key={c}
                      type="button"
                      aria-pressed={cells === c}
                      onClick={() => {
                        setPicked(m.id);
                        setPools((p) => ({ ...p, [m.id]: c }));
                      }}
                    >
                      {poolLabel(c)}
                    </button>
                  ))}
                </fieldset>
              )}
            </div>
          );
        })}
      </div>
      <div className="engine-acts">
        <button type="button" className="engine-btn ghost" onClick={onClose}>
          Cancel
        </button>
        <button
          type="button"
          className="engine-btn primary"
          disabled={unchanged || chosen === null || pool === null}
          onClick={() => {
            if (chosen !== null && pool !== null) onContinue({ id: chosen.id, pool });
          }}
        >
          Continue
        </button>
      </div>
    </Sheet>
  );
}
