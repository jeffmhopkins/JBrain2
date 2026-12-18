// Shared EngineState fixtures for the engine-switch tests (card, banner, store).

import type { EngineState, EngineSwitchStatus, FlashModel } from "../api/client";

export function engineState(over: Partial<EngineState> = {}): EngineState {
  return {
    desired: "standard",
    effective: "standard",
    services: {
      standard: { service: "local-llm", state: "running" },
      "flash-next": { service: "flash-next", state: "exited" },
      gufo: { service: "gufo", state: "missing" },
    },
    running: ["standard"],
    consistent: true,
    installed: { standard: true, "flash-next": true, gufo: false },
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
    ...over,
  };
}

export function switchStatus(over: Partial<EngineSwitchStatus> = {}): EngineSwitchStatus {
  return {
    id: "sw-1",
    source: "owner",
    target: "flash-next",
    previous: "standard",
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

/** The Q8-engram Qwen4 build: the same short label as the plain Q4, told apart by its quant. */
export const Q8E: FlashModel = {
  id: "qwen4-35b-a3b-q8e",
  label: "Qwen4 35B-A3B · Q8 engram · vision + reasoning (Pooled engine)",
  quant: "UD-Q4_K_XL + Q8 engram",
  installed: true,
  pool_cells: 2097152,
  pool_choices: [1048576, 2097152],
  n_slots: 14,
  load_gb: 60,
  supports_vision: true,
};
