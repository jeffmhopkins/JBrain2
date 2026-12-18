// The Pooled engine's model picker (binding mock: docs/mocks/flash-model/a-model-row-sheet.html),
// now shown inside the engine Sheet under the Pooled engine's radio
// (docs/mocks/engine-three/c-engine-sheet.html). The engine serves ONE model at a time, each on
// its own slot count; this picks which, and the shared KV pool size kept per model.

import type { FlashModel } from "../api/client";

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

/** 524288 → "512k", 1048576 → "1M", 1572864 → "1.5M". */
export function poolLabel(cells: number): string {
  return cells >= 1_048_576
    ? `${Number((cells / 1_048_576).toFixed(1))}M`
    : `${Math.round(cells / 1024)}k`;
}

/** The Pooled engine's installed models as radios, each with its own pool buttons. Controlled:
 *  the engine Sheet holds the pick and the per-model pools. */
export function FlashModelOptions({
  models,
  selected,
  serving,
  picked,
  pools,
  onPick,
  onPool,
  name = "flash-model",
}: {
  models: FlashModel[];
  /** The model the Pooled engine is set to serve, and the one it serves now (null while the
   *  Pooled engine is not the one up). */
  selected: string | null;
  serving: string | null;
  picked: string | null;
  pools: Record<string, number>;
  onPick: (id: string) => void;
  onPool: (id: string, cells: number) => void;
  /** The radio group's name; each engine's list needs its own. */
  name?: string;
}) {
  return (
    <div className="fmodel-list">
      {models.map((m) => {
        const sel = m.id === picked;
        const cells = pools[m.id] ?? m.pool_cells;
        return (
          <div key={m.id} className={`fmodel-opt${sel ? " sel" : ""}${m.installed ? "" : " off"}`}>
            <label className="fmodel-head">
              <input
                type="radio"
                name={name}
                checked={sel}
                disabled={!m.installed}
                onChange={() => onPick(m.id)}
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
                    ? `${m.id === serving || m.id === selected ? `${m.quant} · ` : ""}now ${poolLabel(m.pool_cells)} pool, ~${Math.round(m.load_gb)} GB${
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
                      onPick(m.id);
                      onPool(m.id, c);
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
  );
}
