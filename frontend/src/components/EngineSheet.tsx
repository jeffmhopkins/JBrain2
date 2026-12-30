// Ops → Engine's one Sheet (binding mock: docs/mocks/engine-three/c-engine-sheet.html, the
// owner's pick of 2026-12-18, with its Standard and Pooled radios gone now that Gufo is the only
// engine). Gufo's model list (G7), the picked model's pool and K/V cache type, and a memory bar.
// Continue only hands the choice back: the page arms its inline confirm, so nothing that touches
// the running engine happens from here.

import { useState } from "react";
import { type EngineState, type GufoModel, type PromptDisk, api } from "../api/client";
import { openOnBoxModels } from "../engineState";
import { GufoModelOptions, gufoModelName, poolLabel } from "./GufoModelOptions";
import { PickOne } from "./PickOne";
import { PromptDiskLine, usePromptDisk } from "./PromptDiskView";
import { Sheet } from "./Sheet";

/** A model, pool, K/V cache type and checkpoint memory for Gufo to serve. */
export interface EngineChoice {
  id: string;
  pool: number;
  kv: string | null;
  /** The memory for chat checkpoints, null where the model has no choice of it. */
  ram: number | null;
}

/** The model the Gufo engine serves: the server's `gufo_model` (its selection, else its first
 *  installed entry), else its first installed entry, else its first (a server from before the
 *  choice sends no `gufo_model`). */
export function gufoModel(s: EngineState): GufoModel | null {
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
  return (s.gufo_models ?? []).find((m) => m.installed && !m.switched_off)?.id ?? g?.id ?? null;
}

function defaultKv(m: GufoModel): string | null {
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
export function loadGb(m: GufoModel, pool: number, kv: string | null): number | null {
  const hit = m.load_choices?.find((c) => c.pool_cells === pool && (c.kv_type ?? null) === kv);
  if (hit) return hit.load_gb;
  return pool === m.pool_cells && kv === (m.kv_type ?? null) ? m.load_gb : null;
}

/** `loadGb` plus the system memory the engine's prompt cache takes at `ram`, or at its fixed size
 * where the model has no choice of one. */
export function memoryGb(
  m: GufoModel,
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

/** Whether `c` differs from what Gufo is set to serve: its model, pool, K/V or checkpoint
 *  memory. */
export function choiceChanges(s: EngineState, c: EngineChoice): boolean {
  const m = s.gufo_models?.find((x) => x.id === c.id);
  return (
    m !== undefined &&
    (c.id !== gufoModel(s)?.id ||
      c.pool !== m.pool_cells ||
      c.kv !== (m.kv_type ?? null) ||
      c.ram !== (m.cache_ram_gb ?? null))
  );
}

export function EngineSheet({
  s,
  blocked,
  onClose,
  onContinue,
  loadDisk = api.promptDisk,
}: {
  s: EngineState;
  /** Why Gufo cannot be changed right now ("isn't installed", a one-shot), or null. */
  blocked: { kind: string; text: string } | null;
  onClose: () => void;
  onContinue: (choice: EngineChoice) => void;
  /** The SSD line's read, injected in tests. */
  loadDisk?: (modelId: string) => Promise<PromptDisk>;
}) {
  // A model switched off in LLM Settings stays out of the choice, unless it is the one serving.
  const models = (s.gufo_models ?? []).filter((x) => !x.switched_off || x.id === gufoModel(s)?.id);
  // The pick, and each model's own pool and K/V type, set before anything is sent.
  const [picked, setPicked] = useState<string | null>(() => gufoPicked(s));
  const [pools, setPools] = useState<Record<string, number>>(() =>
    Object.fromEntries(models.map((m) => [m.id, m.pool_cells])),
  );
  const [kvs, setKvs] = useState<Record<string, string | null>>(() =>
    Object.fromEntries(models.map((m) => [m.id, defaultKv(m)])),
  );
  const [rams, setRams] = useState<Record<string, number | null>>(() =>
    Object.fromEntries(models.map((m) => [m.id, m.cache_ram_gb ?? null])),
  );
  const m = models.find((x) => x.id === picked) ?? null;
  const pool = m === null ? null : (pools[m.id] ?? m.pool_cells);
  const kv = m === null ? null : (kvs[m.id] ?? defaultKv(m));
  const ram = m === null ? null : (rams[m.id] ?? m.cache_ram_gb ?? null);
  const choice: EngineChoice | null =
    m === null || pool === null ? null : { id: m.id, pool, kv, ram };
  const changed = choice !== null && choiceChanges(s, choice);
  const served = gufoModel(s);
  const serving = s.running.includes("gufo") ? (served?.id ?? null) : null;
  const notInstalled = blocked?.kind === "install";

  return (
    <Sheet title="Gufo" onClose={onClose}>
      <p className="sheet-hint">
        {served ? `Serving ${gufoModelName(models, served.id)} · ${served.n_slots} sessions. ` : ""}
        Picking here changes nothing yet — you confirm on the page.
      </p>
      {notInstalled ? (
        <div className="eng-list">
          <div className="eng-opt off">
            <span className="fmodel-name">
              <b>Gufo</b>
              <small>not installed</small>
            </span>
            <div className="eng-more">
              <button
                type="button"
                className="eng-link"
                onClick={() => {
                  onClose();
                  openOnBoxModels();
                }}
              >
                Download in LLM Settings
              </button>
            </div>
          </div>
        </div>
      ) : (
        <div className="eng-list">
          {models.length > 1 && (
            <GufoModelOptions
              models={models}
              selected={served?.id ?? null}
              serving={serving}
              picked={picked}
              pools={pools}
              onPick={setPicked}
              onPool={(id, c) => setPools((p) => ({ ...p, [id]: c }))}
            />
          )}
          {m !== null && pool !== null && (
            <GufoSettings
              s={s}
              m={m}
              pool={pool}
              kv={kv}
              // The model list carries each model's pool when there is more than one.
              showPool={models.length <= 1}
              onPool={(c) => setPools((p) => ({ ...p, [m.id]: c }))}
              onKv={(k) => setKvs((p) => ({ ...p, [m.id]: k }))}
              ram={ram}
              onRam={(gb) => setRams((p) => ({ ...p, [m.id]: gb }))}
              loadDisk={loadDisk}
            />
          )}
          {m === null && <small className="muted">Gufo reports no model.</small>}
        </div>
      )}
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
  loadDisk,
}: {
  s: EngineState;
  m: GufoModel;
  pool: number;
  kv: string | null;
  showPool: boolean;
  onPool: (cells: number) => void;
  onKv: (kv: string) => void;
  ram: number | null;
  onRam: (gb: number) => void;
  loadDisk: (modelId: string) => Promise<PromptDisk>;
}) {
  const { disk } = usePromptDisk(m.id, loadDisk);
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
        <div className="fmodel-pool">
          <span className="fmodel-pl">Pool</span>
          <PickOne
            label="Gufo pool"
            options={m.pool_choices.map((c) => ({ key: String(c), label: poolLabel(c) }))}
            value={String(pool)}
            onPick={(c) => onPool(Number(c))}
          />
        </div>
      )}
      {types.length > 1 && (
        <div className="fmodel-pool">
          <span className="fmodel-pl">K/V cache</span>
          <PickOne
            label="Gufo K/V cache"
            options={types.map((t) => ({
              key: t,
              label: t,
              sub: t === m.default_kv_type ? "(default)" : undefined,
            }))}
            value={kv}
            onPick={onKv}
          />
        </div>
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
      <PromptDiskLine disk={disk} />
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
          {s.running.includes("gufo") ? " Changing any of these unloads Gufo now." : ""}
        </span>
      </div>
    </div>
  );
}
