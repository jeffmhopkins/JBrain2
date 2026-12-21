// Shared EngineState fixtures for the engine tests (card, Sheet, banner, store): a Gufo-only box.

import type { EngineState, EngineSwitchStatus, GufoModel } from "../api/client";

const M = 1_048_576;
// The server's own pricing at each pool and K/V type (docs/mocks/engine-three/README.md).
const PRICES: [number, string, number][] = [
  [M, "q8_0", 40.3],
  [M, "f16", 50.6],
  [1.5 * M, "q8_0", 46.5],
  [1.5 * M, "f16", 61.9],
  [2 * M, "q8_0", 52.7],
  [2 * M, "f16", 73.3],
];

/** Qwen4 Q4 with the Q8 engram on Gufo: the default model, priced at every pool and K/V type. */
export const GUFO: GufoModel = {
  id: "qwen4-35b-a3b-q8e-gufo",
  label: "Qwen4 35B-A3B · Q8 engram · vision + reasoning (Gufo engine)",
  quant: "UD-Q4_K_XL",
  installed: true,
  pool_cells: 2 * M,
  pool_choices: [M, 1.5 * M, 2 * M],
  n_slots: 14,
  load_gb: 52.7,
  supports_vision: true,
  kv_type: "q8_0",
  // The server's order is its pricing table's, not the default first.
  kv_types: ["f16", "q8_0"],
  default_kv_type: "q8_0",
  load_choices: PRICES.map(([pool_cells, kv_type, load_gb]) => ({ pool_cells, kv_type, load_gb })),
};

/** Flash-Next on Gufo: a second model, F16 only, on a smaller pool. */
export const GUFO_FN: GufoModel = {
  id: "qwen3.8-flash-next-gufo",
  label: "Qwen3.8 Flash-Next · vision + reasoning (Gufo engine)",
  quant: "UD-Q4_K_XL",
  installed: true,
  pool_cells: 262144,
  pool_choices: [262144, 524288],
  n_slots: 11,
  load_gb: 91.2,
  supports_vision: true,
  kv_type: null,
  kv_types: [],
  default_kv_type: null,
  load_choices: [
    { pool_cells: 262144, kv_type: null, load_gb: 91.2 },
    { pool_cells: 524288, kv_type: null, load_gb: 98.1 },
  ],
};

export function engineState(over: Partial<EngineState> = {}): EngineState {
  return {
    desired: "gufo",
    effective: "gufo",
    services: { gufo: { service: "gufo", state: "running" } },
    running: ["gufo"],
    consistent: true,
    installed: { gufo: true },
    oneshot: null,
    perplexity_running: false,
    switching: false,
    admission: { closed: false, reason: null, until: null },
    memory: {
      gtt_used_gb: 81.9,
      gtt_total_gb: 120,
      gtt_free_gb: 38.1,
      host_total_gb: 121.2,
      host_used_gb: 94.9,
    },
    guard: null,
    switch: null,
    gufo_model: GUFO.id,
    gufo_models: [GUFO],
    ...over,
  };
}

export function switchStatus(over: Partial<EngineSwitchStatus> = {}): EngineSwitchStatus {
  return {
    id: "sw-1",
    source: "owner",
    target: "gufo",
    previous: "gufo",
    force: false,
    stage: "stopping",
    reason: null,
    started_at: "2026-10-02T09:41:05Z",
    updated_at: "2026-10-02T09:41:20Z",
    ended_at: null,
    stages: [
      { stage: "draining", at: "2026-10-02T09:41:05Z" },
      { stage: "stopping", at: "2026-10-02T09:41:14Z" },
    ],
    model: null,
    smoke: [],
    notes: [],
    ...over,
  };
}
