// Ops → Engine's one Sheet (binding mock: docs/mocks/engine-three/c-engine-sheet.html, the
// owner's pick of 2026-12-18). The three engines as radios, each with what it serves and what it
// loads; the Pooled engine keeps its model and pool choice, and Gufo the same model list (G7) with
// the picked model's K/V cache type and a memory bar. Continue only hands the choice back: the page arms its inline confirm,
// so nothing that touches a running engine happens from here.

import { useState } from "react";
import type { EngineId, EngineState, FlashModel } from "../api/client";
import { ENGINE_LABEL, openOnBoxModels } from "../engineState";
import { FlashModelOptions, flashModelName, poolLabel } from "./FlashModelSheet";
import { Sheet } from "./Sheet";

export type EngineChoice =
  | { engine: "standard" }
  /** `id` and `pool` are null from a server that predates the Pooled engine's model choice. */
  | { engine: "flash-next"; id: string | null; pool: number | null }
  /** `ram` is the memory for chat checkpoints, null where the model has no choice of it. */
  | { engine: "gufo"; id: string; pool: number; kv: string | null; ram: number | null };

const ENGINES: EngineId[] = ["standard", "flash-next", "gufo"];

/** The model the Gufo engine serves: the server's `gufo_model` (its selection, else its first
 *  installed entry), else its first installed entry, else its first (a server from before the
 *  choice sends no `gufo_model`). */
export function gufoModel(s: EngineState): FlashModel | null {
  const models = s.gufo_models ?? [];
  return (
    models.find((m) => m.id === s.gufo_model) ??
    models.find((m) => m.installed) ??
    models[0] ??
    null
  );
}

/** The Gufo model the Sheet starts on: the served one when installed, else the first installed. */
function gufoPicked(s: EngineState): string | null {
  const g = gufoModel(s);
  if (g?.installed) return g.id;
  return (s.gufo_models ?? []).find((m) => m.installed)?.id ?? g?.id ?? null;
}

function defaultKv(m: FlashModel): string | null {
  return m.kv_type ?? m.default_kv_type ?? null;
}

/** "10 GB · chats to 700K", or "Off": one size of the memory kept for chat checkpoints, at the
 * picked K/V type. */
function ramLabel(c: { gb: number; tokens: Record<string, number> }, kv: string | null): string {
  if (c.gb === 0) return "Off";
  const tokens = c.tokens[kv ?? ""];
  if (tokens === undefined) return `${c.gb} GB`;
  const size =
    tokens >= 1_000_000
      ? `${(tokens / 1_000_000).toFixed(2).replace(/\.?0+$/, "")}M`
      : `${Math.round(tokens / 1000)}K`;
  return `${c.gb} GB · chats to ${size}`;
}

/** What a load of `m` books at `pool` and `kv`, as the server priced it; null when it did not. */
export function loadGb(m: FlashModel, pool: number, kv: string | null): number | null {
  const hit = m.load_choices?.find((c) => c.pool_cells === pool && (c.kv_type ?? null) === kv);
  if (hit) return hit.load_gb;
  return pool === m.pool_cells && kv === (m.kv_type ?? null) ? m.load_gb : null;
}

/** `loadGb` plus the system memory the engine's prompt cache takes at `ram`, or at its fixed size
 * where the model has no choice of one. */
export function memoryGb(
  m: FlashModel,
  pool: number,
  kv: string | null,
  ram: number | null,
): number | null {
  const gb = loadGb(m, pool, kv);
  if (gb === null) return null;
  const cache =
    ram === null
      ? (m.cache_host_gb ?? 0)
      : (m.cache_ram_choices?.find((c) => c.gb === ram)?.host_gb ?? ram);
  return gb + cache;
}

export function gbText(gb: number | null): string {
  return gb === null ? "—" : `${gb.toFixed(1)} GB`;
}

function flashPicked(s: EngineState): string | null {
  const models = s.flash_models ?? [];
  return (
    models.find((m) => m.id === s.flash_model && m.installed)?.id ??
    models.find((m) => m.installed)?.id ??
    null
  );
}

/** Whether `c` differs from what the box serves now. Picking another engine is always a
 *  change; on the serving engine only its model, pool or K/V is. */
export function choiceChanges(s: EngineState, c: EngineChoice): boolean {
  if (c.engine !== s.effective) return true;
  if (c.engine === "flash-next") {
    const m = s.flash_models?.find((x) => x.id === c.id);
    return m !== undefined && (c.id !== (s.flash_model ?? null) || c.pool !== m.pool_cells);
  }
  if (c.engine === "gufo") {
    const m = s.gufo_models?.find((x) => x.id === c.id);
    return (
      m !== undefined &&
      (c.id !== gufoModel(s)?.id ||
        c.pool !== m.pool_cells ||
        c.kv !== (m.kv_type ?? null) ||
        c.ram !== (m.cache_ram_gb ?? null))
    );
  }
  return false;
}

export function EngineSheet({
  s,
  blocked,
  onClose,
  onContinue,
}: {
  s: EngineState;
  /** Why an engine cannot be switched to ("isn't installed"), or null. */
  blocked: (e: EngineId) => { kind: string; text: string } | null;
  onClose: () => void;
  onContinue: (choice: EngineChoice) => void;
}) {
  const flashModels = s.flash_models ?? [];
  const gufoModels = s.gufo_models ?? [];
  const [eng, setEng] = useState<EngineId>(s.effective);
  const [picked, setPicked] = useState<string | null>(() => flashPicked(s));
  const [pools, setPools] = useState<Record<string, number>>(() =>
    Object.fromEntries(flashModels.map((m) => [m.id, m.pool_cells])),
  );
  // Gufo's pick, and each of its models' own pool and K/V type, set before any switch.
  const [gPicked, setGPicked] = useState<string | null>(() => gufoPicked(s));
  const [gPools, setGPools] = useState<Record<string, number>>(() =>
    Object.fromEntries(gufoModels.map((m) => [m.id, m.pool_cells])),
  );
  const [gKvs, setGKvs] = useState<Record<string, string | null>>(() =>
    Object.fromEntries(gufoModels.map((m) => [m.id, defaultKv(m)])),
  );
  const [gRams, setGRams] = useState<Record<string, number | null>>(() =>
    Object.fromEntries(gufoModels.map((m) => [m.id, m.cache_ram_gb ?? null])),
  );
  const gufo = gufoModels.find((m) => m.id === gPicked) ?? null;
  const gPool = gufo === null ? null : (gPools[gufo.id] ?? gufo.pool_cells);
  const gKv = gufo === null ? null : (gKvs[gufo.id] ?? defaultKv(gufo));
  const gRam = gufo === null ? null : (gRams[gufo.id] ?? gufo.cache_ram_gb ?? null);

  const choice = ((): EngineChoice | null => {
    if (eng === "standard") return { engine: "standard" };
    if (eng === "flash-next") {
      const m = flashModels.find((x) => x.id === picked);
      if (m === undefined)
        return flashModels.length === 0 ? { engine: "flash-next", id: null, pool: null } : null;
      return { engine: "flash-next", id: m.id, pool: pools[m.id] ?? m.pool_cells };
    }
    if (gufo === null || gPool === null) return null;
    return { engine: "gufo", id: gufo.id, pool: gPool, kv: gKv, ram: gRam };
  })();
  const changed = choice !== null && choiceChanges(s, choice);

  function pick(e: EngineId) {
    setEng(e);
    if (e === "flash-next" && picked === null) setPicked(flashPicked(s));
  }

  function line(e: EngineId): string {
    if (e === "standard") return "llama-server · the on-box model roster";
    if (e === "flash-next") {
      const m = flashModels.find((x) => x.id === s.flash_model);
      return m
        ? `${flashModelName(flashModels, m.id)} · ${m.n_slots} slots`
        : "one model on a shared pool";
    }
    const g = gufoModel(s);
    return g ? `${flashModelName(gufoModels, g.id)} · ${g.n_slots} sessions` : "no model reported";
  }

  function size(e: EngineId): string | null {
    if (e === "standard")
      return s.effective === "standard" && s.memory.gtt_used_gb != null
        ? `${gbText(s.memory.gtt_used_gb)} loaded now`
        : null;
    if (e === "flash-next") {
      const m = flashModels.find((x) => x.id === (eng === e ? picked : s.flash_model));
      if (!m) return null;
      const pool = pools[m.id] ?? m.pool_cells;
      return `${gbText(loadGb(m, pool, m.kv_type ?? null))} at ${poolLabel(pool)}`;
    }
    if (!gufo || gPool === null) return null;
    return `${gbText(memoryGb(gufo, gPool, gKv, gRam))} at ${poolLabel(gPool)}${gKv ? ` · ${gKv}` : ""}`;
  }

  return (
    <Sheet title="Local engine" onClose={onClose}>
      <p className="sheet-hint">
        One engine runs at a time. Picking one here changes nothing yet — you confirm on the page.
      </p>
      <div className="eng-list" role="radiogroup" aria-label="Local engine">
        {ENGINES.map((e) => {
          const sel = eng === e;
          const why = e === s.effective ? null : blocked(e);
          const off = why !== null && why.kind !== "oneshot";
          const gb = off ? null : size(e);
          return (
            <div key={e} className={`eng-opt${sel ? " sel" : ""}${off ? " off" : ""}`}>
              <label className="fmodel-head">
                <input
                  type="radio"
                  name="engine"
                  checked={sel}
                  disabled={off}
                  onChange={() => pick(e)}
                />
                <span className="fmodel-name">
                  <b>{ENGINE_LABEL[e]}</b>
                  {e === s.effective && <span className="fmodel-chip on">serving</span>}
                  <small>{line(e)}</small>
                  {off ? (
                    <small>{why.kind === "install" ? "not installed" : why.text}</small>
                  ) : (
                    gb !== null && <small>{gb}</small>
                  )}
                </span>
              </label>
              {off && why.kind === "install" && (
                <div className="eng-more">
                  <button
                    type="button"
                    className="eng-link"
                    onClick={() => {
                      onClose();
                      openOnBoxModels();
                    }}
                  >
                    Install in On-box models
                  </button>
                </div>
              )}
              {sel && e === "flash-next" && flashModels.length > 0 && (
                <div className="eng-more">
                  <FlashModelOptions
                    models={flashModels}
                    selected={s.flash_model ?? null}
                    serving={s.effective === "flash-next" ? (s.flash_model ?? null) : null}
                    picked={picked}
                    pools={pools}
                    onPick={setPicked}
                    onPool={(id, c) => setPools((p) => ({ ...p, [id]: c }))}
                  />
                </div>
              )}
              {sel && e === "gufo" && gufoModels.length > 1 && (
                <div className="eng-more">
                  <FlashModelOptions
                    name="gufo-model"
                    models={gufoModels}
                    selected={gufoModel(s)?.id ?? null}
                    serving={s.effective === "gufo" ? (gufoModel(s)?.id ?? null) : null}
                    picked={gPicked}
                    pools={gPools}
                    onPick={setGPicked}
                    onPool={(id, c) => setGPools((p) => ({ ...p, [id]: c }))}
                  />
                </div>
              )}
              {sel && e === "gufo" && gufo !== null && gPool !== null && (
                <GufoSettings
                  s={s}
                  m={gufo}
                  pool={gPool}
                  kv={gKv}
                  // The model list carries each model's pool when there is more than one.
                  showPool={gufoModels.length <= 1}
                  onPool={(c) => setGPools((p) => ({ ...p, [gufo.id]: c }))}
                  onKv={(k) => setGKvs((p) => ({ ...p, [gufo.id]: k }))}
                  ram={gRam}
                  onRam={(gb) => setGRams((p) => ({ ...p, [gufo.id]: gb }))}
                />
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
          disabled={!changed}
          onClick={() => {
            if (choice !== null && changed) onContinue(choice);
          }}
        >
          {changed ? "Continue" : "Nothing changed"}
        </button>
      </div>
    </Sheet>
  );
}

function GufoSettings({
  s,
  m,
  pool,
  kv,
  showPool,
  onPool,
  onKv,
  ram,
  onRam,
}: {
  s: EngineState;
  m: FlashModel;
  pool: number;
  kv: string | null;
  showPool: boolean;
  onPool: (cells: number) => void;
  onKv: (kv: string) => void;
  ram: number | null;
  onRam: (gb: number) => void;
}) {
  const gb = loadGb(m, pool, kv);
  const total = s.memory.gtt_total_gb;
  // GTT is part of the box's one memory, and the checkpoints are in the rest of it, so the bar
  // is drawn against all of it. GTT alone where the box's total was not read.
  const all = memoryGb(m, pool, kv, ram);
  const box = s.memory.host_total_gb;
  const whole = box ?? total;
  const filled = box != null ? all : gb;
  // The default first, as the server's order is its pricing table's.
  const types = [...(m.kv_types ?? [])].sort(
    (a, b) => Number(b === m.default_kv_type) - Number(a === m.default_kv_type),
  );
  // Only what a switch would change: several types share one size (the q8 ones differ in
  // how they round, not in bytes), so they are named together and the chosen size is left out.
  const bySize = new Map<string, string[]>();
  for (const t of types) {
    const size = gbText(loadGb(m, pool, t));
    if (size !== gbText(gb)) bySize.set(size, [...(bySize.get(size) ?? []), t]);
  }
  const others = [...bySize].map(
    ([size, names]) => `${names.join(", ")} would be ${size} at ${poolLabel(pool)}.`,
  );
  if (types.some((t) => t.startsWith("q8_") && t !== "q8_0"))
    others.push("q8_fit, q8_mix and q8_mix_fit are q8_0's size with finer rounding, on trial.");
  return (
    <div className="eng-more">
      {showPool && m.pool_choices.length > 1 && (
        <fieldset className="fmodel-pool" aria-label="Gufo pool">
          <span className="fmodel-pl">Pool</span>
          {m.pool_choices.map((c) => (
            <button key={c} type="button" aria-pressed={pool === c} onClick={() => onPool(c)}>
              {poolLabel(c)}
            </button>
          ))}
        </fieldset>
      )}
      {types.length > 1 && (
        <fieldset className="fmodel-pool" aria-label="Gufo K/V cache">
          <span className="fmodel-pl">K/V cache</span>
          {types.map((t) => (
            <button key={t} type="button" aria-pressed={kv === t} onClick={() => onKv(t)}>
              {t}
              {t === m.default_kv_type ? " · default" : ""}
            </button>
          ))}
        </fieldset>
      )}
      {ram !== null && (m.cache_ram_choices?.length ?? 0) > 1 && (
        <label className="eng-ram">
          <span className="fmodel-pl">Chat checkpoints</span>
          <select
            aria-label="Memory for chat checkpoints"
            value={ram}
            onChange={(e) => onRam(Number(e.target.value))}
          >
            {m.cache_ram_choices?.map((c) => (
              <option key={c.gb} value={c.gb}>
                {ramLabel(c, kv)}
              </option>
            ))}
          </select>
          <small>
            System memory on top of the load. It lets a chat you stop mid-answer pick up again
            without re-reading it all. The chat you replied in last always comes first.
          </small>
        </label>
      )}
      <div className="eng-mem">
        <span>
          Loads <b>{gbText(gb)}</b>
          {gb !== null && total != null
            ? ` of ${total.toFixed(0)} GB GTT · ${(total - gb).toFixed(1)} GB left`
            : ""}
        </span>
        {all !== null && box != null ? (
          <span>
            {ram ? `With ${ram} GB of checkpoints, ` : "Takes "}
            <b>{gbText(all)}</b>
            {` of the box's ${box.toFixed(0)} GB · ${(box - all).toFixed(1)} GB left`}
          </span>
        ) : null}
        {gb !== null && filled !== null && whole ? (
          <div
            className="eng-mbar"
            role="img"
            aria-label={`${filled.toFixed(1)} of ${whole.toFixed(0)} GB`}
          >
            <i className="ram" style={{ width: `${Math.min(100, (filled / whole) * 100)}%` }} />
            <i style={{ width: `${Math.min(100, (gb / whole) * 100)}%` }} />
          </div>
        ) : null}
        <span>
          {others.join(" ")}
          {s.effective === "gufo" ? " Changing any of these unloads Gufo now." : ""}
        </span>
      </div>
    </div>
  );
}
