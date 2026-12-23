import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";
import type {
  EngineEffortInfo,
  EngineEffortTask,
  EngineEffortTier,
  ImageSettings,
  KvPoolSlot,
  LlmSettings,
  LlmTask,
  LocalModelInfo,
  ReasoningEffort,
} from "../api/client";
import { fmtTokens } from "../components/KvPoolSheet";
import { LLMSettingsScreen, LLM_OPEN_KEY, engineModelName } from "./LLMSettingsScreen";

// Build a LocalModelInfo with sensible defaults; tests override what they assert on.
function lm(over: Partial<LocalModelInfo> & Pick<LocalModelInfo, "id" | "label">): LocalModelInfo {
  const m: LocalModelInfo = {
    enabled: false,
    available: false,
    queued: false,
    remove_queued: false,
    loaded: false,
    supports_vision: false,
    supports_tools: true,
    supports_reasoning: false,
    tiers: [],
    quant: "Q8_0",
    size_gb: 0,
    disk_gb: null,
    download_gb: null,
    note: "",
    context_window: 32768,
    max_context_window: 32768,
    context_window_override: null,
    kv_gb: 0,
    keep_loaded: false,
    image_min_tokens: null,
    image_min_tokens_default: null,
    ...over,
  };
  // Default effective-available to provisioned unless a test sets it explicitly.
  return { ...m, available: over.available ?? m.enabled };
}

function initialSettings(): LlmSettings {
  return {
    providers: [
      { id: "glm-4.5v", label: "GLM-4.5V", supports_reasoning: true, supports_vision: true },
      {
        id: "qwen3-vl-235b",
        label: "Qwen3-VL 235B",
        supports_reasoning: false,
        supports_vision: true,
      },
      { id: "local", label: "Local model", supports_reasoning: false, supports_vision: true },
    ],
    reasoning_efforts: ["none", "low", "medium", "high"],
    reasoning_default: "low",
    tasks: [
      { id: "agent.turn", label: "Agent turn", provider: "glm-4.5v", reasoning_effort: "medium" },
      {
        id: "integrate.note",
        label: "Integrate note",
        provider: "glm-4.5v",
        reasoning_effort: "medium",
      },
      {
        id: "fact.adjudicate",
        label: "Fact adjudicate",
        provider: "glm-4.5v",
        reasoning_effort: "medium",
      },
      {
        id: "entity.disambiguate",
        label: "Entity disambiguate",
        provider: "glm-4.5v",
        reasoning_effort: "medium",
      },
      { id: "note.extract", label: "Note extract", provider: "glm-4.5v", reasoning_effort: "low" },
    ],
    local_hosting_enabled: false,
    local_models: [
      lm({
        id: "qwen3-vl-30b",
        label: "Qwen3-VL 30B",
        supports_vision: true,
        tiers: ["vision", "low"],
        size_gb: 32,
      }),
    ],
    host_memory: null,
    free_ram: { fraction: 0.15, default: 0.15, override: null },
    auto_restore: true,
    jcode: {
      enabled: false,
      model: "",
      default: "qwen3-coder-next",
      planner: "gpt-oss-120b",
      planner_default: "gpt-oss-120b",
      planner_same: "same",
      options: [],
    },
  };
}

const USAGE = {
  today: { input_tokens: 41_200, output_tokens: 12_400, cost_usd: 0.08 },
  month: { input_tokens: 1_240_000, output_tokens: 338_000, cost_usd: 2.41 },
  all_time: { input_tokens: 48_900_000, output_tokens: 12_600_000, cost_usd: 94.7 },
  by_task: [
    { task: "note.extract", input_tokens: 982_000, output_tokens: 241_000, cost_usd: 1.83 },
    // No price-table entry: the line must omit the cost cleanly.
    { task: "vision.ocr", input_tokens: 2_400_000, output_tokens: 990, cost_usd: null },
  ],
  days: [],
};

// A stateful stub: GET serves the fixture, PUT applies each task patch the way
// the backend does (a reasoning-capable provider keeps reasoning, others null it)
// and echoes it back.
function stubLlmFetch(seed?: LlmSettings, image?: ImageSettings) {
  const state = seed ?? initialSettings();
  const puts: { tasks: Record<string, { provider: string; reasoning_effort?: string }> }[] = [];
  const jcodePuts: string[] = [];
  const jcodePlannerPuts: string[] = [];
  const freeRamPuts: (number | null)[] = [];
  const autoRestorePuts: boolean[] = [];
  const imageFloorPuts: (number | null)[] = [];
  const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
    const path = String(input);
    // The free-RAM headroom control PUTs the fraction (or null to clear) and gets the
    // full snapshot back, mirroring the backend's effective/override resolution.
    if (path === "/api/settings/llm/free-ram-fraction") {
      const body = JSON.parse(String(init?.body)) as { fraction: number | null };
      freeRamPuts.push(body.fraction);
      state.free_ram = {
        fraction: body.fraction ?? state.free_ram.default,
        default: state.free_ram.default,
        override: body.fraction,
      };
      return new Response(JSON.stringify(state), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    // The end-of-turn restore switch PUTs a bool and gets the full snapshot back.
    if (path === "/api/settings/llm/auto-restore") {
      const body = JSON.parse(String(init?.body)) as { enabled: boolean };
      autoRestorePuts.push(body.enabled);
      state.auto_restore = body.enabled;
      return new Response(JSON.stringify(state), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    // The code-mode executor selector PUTs here and gets the full snapshot back.
    if (path === "/api/settings/llm/jcode-model") {
      const body = JSON.parse(String(init?.body)) as { model: string };
      jcodePuts.push(body.model);
      state.jcode.model = body.model || state.jcode.default;
      return new Response(JSON.stringify(state), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    // The planner selector PUTs here; "" reverts to the split default, "same" is single-model.
    if (path === "/api/settings/llm/jcode-planner") {
      const body = JSON.parse(String(init?.body)) as { planner: string };
      jcodePlannerPuts.push(body.planner);
      state.jcode.planner = body.planner || state.jcode.planner_default;
      return new Response(JSON.stringify(state), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    // The AI-usage drawer self-fetches its telemetry; serve it so the stub
    // doesn't throw on a path the screen now legitimately calls.
    if (path === "/api/ops/llm-usage") {
      return new Response(JSON.stringify(USAGE), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    // The screen also self-fetches the image service; serve a disabled snapshot so
    // these LLM-focused tests don't error on a path they don't care about.
    if (path === "/api/settings/image") {
      return new Response(
        JSON.stringify(image ?? { enabled: false, reachable: false, models: [], memory: null }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    // The Download action + its status poll — an install/uninstall auto-starts it.
    if (path === "/api/ops/local-provision") {
      return new Response(JSON.stringify({ oneshot: "jbrain-provision-1" }), {
        status: 202,
        headers: { "Content-Type": "application/json" },
      });
    }
    if (path === "/api/ops/local-provision/status") {
      return new Response(JSON.stringify({ state: "running", exit_code: null, log_tail: "" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    const imgMin = path.match(/^\/api\/settings\/llm\/local-models\/(.+)\/image-min-tokens$/);
    if (imgMin) {
      const body = JSON.parse(String(init?.body)) as { image_min_tokens: number | null };
      imageFloorPuts.push(body.image_min_tokens);
      return new Response(JSON.stringify(state), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    if (path !== "/api/settings/llm") throw new Error(`Unexpected fetch: ${path}`);
    if ((init?.method ?? "GET").toUpperCase() === "PUT") {
      const body = JSON.parse(String(init?.body)) as (typeof puts)[number];
      puts.push(body);
      for (const [id, patch] of Object.entries(body.tasks)) {
        const task = state.tasks.find((t) => t.id === id);
        if (!task) continue;
        task.provider = patch.provider as typeof task.provider;
        const reasons = state.providers.find((p) => p.id === patch.provider)?.supports_reasoning;
        task.reasoning_effort = reasons
          ? ((patch.reasoning_effort as typeof task.reasoning_effort) ??
            task.reasoning_effort ??
            "low")
          : null;
      }
    }
    return new Response(JSON.stringify(state), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  });
  vi.stubGlobal("fetch", fetchMock);
  return {
    puts,
    jcodePuts,
    jcodePlannerPuts,
    freeRamPuts,
    autoRestorePuts,
    imageFloorPuts,
    state,
  };
}

beforeEach(() => {
  stubLlmFetch();
  // Most tests drive the On-box LLMs list, which starts collapsed for a new device.
  localStorage.setItem(LLM_OPEN_KEY, "1");
});
afterEach(() => vi.unstubAllGlobals());

async function group(name: string): Promise<HTMLElement> {
  const heading = await screen.findByText(name);
  // Climb to the enclosing tier card (the heading's section ancestor).
  const section = heading.closest("section");
  if (!section) throw new Error(`no section for ${name}`);
  return section as HTMLElement;
}

describe("LLMSettingsScreen", () => {
  it("starts On-box LLMs collapsed on a new device and remembers it once opened", async () => {
    localStorage.removeItem(LLM_OPEN_KEY);
    render(<LLMSettingsScreen />);
    const toggle = await screen.findByRole("button", { name: /On-box LLMs/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(localStorage.getItem(LLM_OPEN_KEY)).toBe("1");
  });

  it("renders the tiers from fetched data", async () => {
    render(<LLMSettingsScreen />);
    expect(await screen.findByText("High reasoning")).toBeInTheDocument();
    expect(screen.getByText("Medium reasoning")).toBeInTheDocument();
    expect(screen.getByText("Low reasoning")).toBeInTheDocument();
    // The fixture's arbiter tasks (integrate.note, fact.adjudicate) land in the
    // high-reasoning bucket; agent.turn/note.extract are medium, the one-shots low.
    const high = await group("High reasoning");
    expect(within(high).getByText("2 tasks")).toBeInTheDocument();
  });

  it("hides the code-mode model card when jcode is disabled", async () => {
    // Default fixture has jcode.enabled = false.
    render(<LLMSettingsScreen />);
    await screen.findByText("High reasoning");
    expect(screen.queryByLabelText("Code mode executor model")).not.toBeInTheDocument();
  });

  it("shows the free-RAM headroom control and PUTs a chosen fraction (hosting on)", async () => {
    const seed = initialSettings();
    seed.local_hosting_enabled = true;
    const { freeRamPuts } = stubLlmFetch(seed);
    render(<LLMSettingsScreen />);
    const select = (await screen.findByLabelText("Free-RAM headroom")) as HTMLSelectElement;
    // Effective value is the 15% config default; no Reset shown while it isn't overridden.
    expect(select.value).toBe("0.15");
    expect(screen.queryByRole("button", { name: "Reset" })).not.toBeInTheDocument();
    fireEvent.change(select, { target: { value: "0.25" } });
    await waitFor(() => expect(freeRamPuts).toEqual([0.25]));
    // The snapshot echo flips it to an override, surfacing the Reset affordance.
    await screen.findByRole("button", { name: "Reset" });
  });

  it("turns the end-of-turn restore off from the box card (hosting on)", async () => {
    // The owner has no terminal, so "stop loading models on your own" has to be a control on
    // this screen — it is the switch they reach for while diagnosing the box.
    const seed = initialSettings();
    seed.local_hosting_enabled = true;
    const { autoRestorePuts } = stubLlmFetch(seed);
    render(<LLMSettingsScreen />);
    const toggle = (await screen.findByLabelText("Auto-restore models")) as HTMLInputElement;
    expect(toggle.checked).toBe(true);
    fireEvent.click(toggle);
    await waitFor(() => expect(autoRestorePuts).toEqual([false]));
    // The snapshot echo swaps the hint to the off-state wording.
    await screen.findByText("off — models load only when a turn needs one");
  });

  it("shows real system usage on the meter, not just the model footprints", async () => {
    // The box reports 76 GB used with one ~64 GB model resident — the other ~12 GB is the OS +
    // on-box containers the evictor counts against the floor. The meter must surface that (as a
    // system segment + honest used total), so the displayed usage matches what an eviction
    // preview enforces instead of looking like free room.
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 121, used_gb: 76 };
    s.local_models = [
      lm({
        id: "gpt-oss-120b",
        label: "GPT-OSS 120B",
        enabled: true,
        loaded: true,
        size_gb: 60,
        disk_gb: 60,
        kv_gb: 4,
      }),
    ];
    stubLlmFetch(s);
    render(<LLMSettingsScreen />);
    // The caption reports the real used (76), not the 64 GB model footprint.
    expect(await screen.findByText("76 GB used")).toBeInTheDocument();
    expect(screen.getByText("121 GB total")).toBeInTheDocument();
    // The ~12 GB of OS + containers is surfaced as its own system key.
    expect(screen.getByText(/system 12 GB/)).toBeInTheDocument();
  });

  it("counts only the weights a load pins, not what the engine maps from disk", async () => {
    // Flash-Next's engram table is served memory-mapped; adding it put the model at ~124 GB
    // on a 121 GB box.
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 121, used_gb: 90 };
    s.local_models = [
      lm({
        id: "qwen3.8-flash-next-gufo",
        label: "Flash-Next",
        enabled: true,
        loaded: true,
        size_gb: 88,
        disk_gb: 88,
        resident_weights_gb: 60,
        kv_gb: 28,
      }),
    ];
    stubLlmFetch(s);
    render(<LLMSettingsScreen />);
    expect(await screen.findByText(/88 GB resident/)).toBeInTheDocument();
  });

  it("warns when the gateway is serving stale flags", async () => {
    // The re-stamp now happens ONCE, immediately before a load, and is best-effort. The old
    // per-PUT regen got a free retry on the operator's next edit; this one does not. A
    // swallowed failure would leave a model running at a window this screen claims it is not,
    // with the only trace a log line nobody reads until the model "behaves oddly" weeks on.
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.gateway_config_error = "read-only file system: /models/llama-swap.gufo.yaml";
    stubLlmFetch(s);
    render(<LLMSettingsScreen />);
    expect(await screen.findByText(/serving stale flags/)).toBeInTheDocument();
    expect(screen.getByText(/read-only file system/)).toBeInTheDocument();
  });

  it("says nothing about the gateway config when it is up to date", async () => {
    const s = initialSettings();
    s.local_hosting_enabled = true;
    stubLlmFetch(s);
    render(<LLMSettingsScreen />);
    await screen.findByText("High reasoning");
    expect(screen.queryByText(/serving stale flags/)).not.toBeInTheDocument();
  });

  it("draws page cache as its own segment instead of calling it system", async () => {
    // The bug this pins: `system` was `used - resident`, so page cache landed in a segment
    // labeled "OS, database, on-box services". The gateway serves --no-mmap, so every model
    // load leaves a second copy of its weights in page cache — 39.4 GiB measured on one
    // gpt-oss-120b load — and an operator watching that segment bloat had no way to see why.
    const s = initialSettings();
    s.local_hosting_enabled = true;
    // 76 used, of which 30 is page cache and 64 is the resident model.
    s.host_memory = { total_gb: 121, used_gb: 76, cache_gb: 30 };
    s.local_models = [
      lm({
        id: "gpt-oss-120b",
        label: "GPT-OSS 120B",
        enabled: true,
        loaded: true,
        size_gb: 60,
        disk_gb: 60,
        kv_gb: 4,
      }),
    ];
    stubLlmFetch(s);
    render(<LLMSettingsScreen />);
    expect(await screen.findByText("76 GB used")).toBeInTheDocument();
    expect(screen.getByText(/cache 30 GB/)).toBeInTheDocument();
    // Cache comes OUT of system, it is not added on top: 76 - 64 - 30 clamps to 0, so the
    // system key disappears rather than the bar over-filling past `used`.
    expect(screen.queryByText(/system \d+ GB/)).not.toBeInTheDocument();
    // And the model's 64 GB estimate is cut to the 46 GB `used` really leaves it.
    const labels = [...document.querySelectorAll(".llm-mem-label")].map((e) => e.textContent);
    expect(labels).toContain("GPT-OSS 46G");
  });

  it("never draws more than the box holds: segments add up to measured used", async () => {
    // The owner's screenshot, 2026-12-22: 75 GB used, 8 GB cache, and the GPU holding 49 GB
    // in all. The bar drew Qwen4 at its 63 GB catalog estimate and FLUX.2 at 49 GB — ComfyUI's
    // device-wide reading, which is mostly Qwen4 itself — 120 GB of segments against 75 used.
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 121, used_gb: 75, cache_gb: 8, gpu_used_gb: 49 };
    s.local_models = [
      lm({
        id: "qwen4-35b-a3b-q8e-gufo",
        label: "Qwen4 35B-A3B Q8 engram",
        enabled: true,
        loaded: true,
        size_gb: 40,
        disk_gb: 40,
        resident_weights_gb: 40,
        kv_gb: 23,
      }),
    ];
    stubLlmFetch(s, {
      enabled: true,
      reachable: true,
      models: [],
      // Device-wide: 121 - 72 = 49 GB, the same GPU total the box measured. Its own pool: 6 GB.
      memory: { total_gb: 121, free_gb: 72, process_gb: 6 },
    });
    render(<LLMSettingsScreen />);
    expect(await screen.findByText("75 GB used")).toBeInTheDocument();
    const labels = [...document.querySelectorAll(".llm-mem-label")].map((e) => e.textContent);
    // Qwen4 gets what the GPU holds less ComfyUI's own pool (49 - 6), not its 63 GB estimate.
    expect(labels).toContain("Qwen4 43G");
    expect(labels).toContain("Image 6G");
    // The rest of used is system: 75 - 8 - 43 - 6 = 18.
    expect(screen.getByText(/system 18 GB/)).toBeInTheDocument();
    // The model row agrees with the bar.
    expect(screen.queryByText(/63 GB resident/)).not.toBeInTheDocument();
    // Capping shrinks the segment, not the weights/KV proportion inside it.
    const inner = document.querySelector<HTMLElement>(
      ".llm-mem-seg:not(.llm-mem-sys):not(.llm-mem-cache):not(.llm-mem-img) .llm-mem-w",
    );
    expect(Number.parseFloat(inner?.style.width ?? "")).toBeCloseTo((40 / 63) * 100, 1);
  });

  it("treats a zero GPU reading as unknown, not as an empty GPU", async () => {
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 121, used_gb: 75, cache_gb: 8, gpu_used_gb: 0 };
    s.local_models = [
      lm({
        id: "qwen4-35b-a3b-q8e-gufo",
        label: "Qwen4 35B-A3B Q8 engram",
        enabled: true,
        loaded: true,
        size_gb: 40,
        disk_gb: 40,
        resident_weights_gb: 40,
        kv_gb: 23,
      }),
    ];
    stubLlmFetch(s);
    render(<LLMSettingsScreen />);
    expect(await screen.findByText("75 GB used")).toBeInTheDocument();
    const labels = [...document.querySelectorAll(".llm-mem-label")].map((e) => e.textContent);
    // Capped only by what `used` leaves after the cache (67), which the 63 GB estimate fits.
    expect(labels).toContain("Qwen4 63G");
  });

  it("keeps the old undifferentiated system segment when cache is unavailable", async () => {
    // An older backend (or an unreadable /proc/meminfo) sends no `cache_gb`. The meter must
    // degrade to the previous behavior rather than showing a 0 GB cache segment.
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 121, used_gb: 76 };
    s.local_models = [
      lm({
        id: "gpt-oss-120b",
        label: "GPT-OSS 120B",
        enabled: true,
        loaded: true,
        size_gb: 60,
        disk_gb: 60,
        kv_gb: 4,
      }),
    ];
    stubLlmFetch(s);
    render(<LLMSettingsScreen />);
    expect(await screen.findByText(/system 12 GB/)).toBeInTheDocument();
    expect(screen.queryByText(/cache \d+ GB/)).not.toBeInTheDocument();
  });

  it("clears the free-RAM override with Reset", async () => {
    const seed = initialSettings();
    seed.local_hosting_enabled = true;
    seed.free_ram = { fraction: 0.25, default: 0.15, override: 0.25 };
    const { freeRamPuts } = stubLlmFetch(seed);
    render(<LLMSettingsScreen />);
    fireEvent.click(await screen.findByRole("button", { name: "Reset" }));
    await waitFor(() => expect(freeRamPuts).toEqual([null]));
  });

  it("hides the free-RAM headroom control when hosting is off", async () => {
    // Default fixture has local_hosting_enabled = false.
    render(<LLMSettingsScreen />);
    await screen.findByText("High reasoning");
    expect(screen.queryByLabelText("Free-RAM headroom")).not.toBeInTheDocument();
  });

  function jcodeSeed(): LlmSettings {
    const seed = initialSettings();
    seed.local_hosting_enabled = true;
    seed.jcode = {
      enabled: true,
      model: "qwen3-coder-next",
      default: "qwen3-coder-next",
      planner: "gpt-oss-120b",
      planner_default: "gpt-oss-120b",
      planner_same: "same",
      options: [
        { id: "qwen3-coder-next", label: "Qwen3-Coder-Next 80B" },
        { id: "qwen3-vl-30b", label: "Qwen3-VL 30B" },
        { id: "gpt-oss-120b", label: "GPT-OSS 120B" },
      ],
    };
    return seed;
  }

  it("changes the code-mode executor model via the jcode card", async () => {
    const { jcodePuts } = stubLlmFetch(jcodeSeed());
    render(<LLMSettingsScreen />);
    const select = (await screen.findByLabelText("Code mode executor model")) as HTMLSelectElement;
    expect(select.value).toBe("qwen3-coder-next");
    fireEvent.change(select, { target: { value: "qwen3-vl-30b" } });
    await waitFor(() => expect(jcodePuts).toContain("qwen3-vl-30b"));

    // The card now matches the role-tier styling (.llm-group) and sits LAST — at the
    // bottom of the list, under the vision tier.
    const groupNodes = Array.from(document.querySelectorAll(".llm-group"));
    const codeMode = document.querySelector(".llm-group.llm-jcode");
    expect(codeMode).not.toBeNull();
    expect(groupNodes[groupNodes.length - 1]).toBe(codeMode);
  });

  it("changes the planner and collapses to a single model via the jcode card", async () => {
    const { jcodePlannerPuts } = stubLlmFetch(jcodeSeed());
    render(<LLMSettingsScreen />);
    const planner = (await screen.findByLabelText("Code mode planner model")) as HTMLSelectElement;
    // The split default (the reasoner) is the current planner selection.
    expect(planner.value).toBe("gpt-oss-120b");

    // Picking a specific model PUTs its id.
    fireEvent.change(planner, { target: { value: "qwen3-vl-30b" } });
    await waitFor(() => expect(jcodePlannerPuts).toContain("qwen3-vl-30b"));

    // Picking "Same as executor" PUTs the single-model sentinel.
    fireEvent.change(planner, { target: { value: "same" } });
    await waitFor(() => expect(jcodePlannerPuts).toContain("same"));
  });

  it("hides reasoning and shows the no-level note when a tier moves to a non-reasoner", async () => {
    render(<LLMSettingsScreen />);
    const high = await group("High reasoning");
    // Reasoning segments present while on the reasoning model.
    expect(within(high).getByRole("group", { name: /reasoning/i })).toBeInTheDocument();

    fireEvent.change(within(high).getByLabelText(/High reasoning provider/i), {
      target: { value: "qwen3-vl-235b" },
    });

    await waitFor(() =>
      expect(within(high).queryByRole("group", { name: /reasoning/i })).not.toBeInTheDocument(),
    );
    expect(within(high).getByText("This model takes no reasoning level.")).toBeInTheDocument();
  });

  it("issues an update when a tier's reasoning effort changes", async () => {
    const { puts } = stubLlmFetch();
    render(<LLMSettingsScreen />);
    const med = await group("Medium reasoning");
    const reasoning = within(med).getByRole("group", { name: /Medium reasoning reasoning/i });

    fireEvent.click(within(reasoning).getByRole("button", { name: "High" }));

    // Every task in the tier gets the new level on the wire.
    await waitFor(() => expect(puts.length).toBeGreaterThan(0));
    const lastPatch = puts[puts.length - 1]?.tasks ?? {};
    expect(lastPatch["agent.turn"]).toEqual({ provider: "glm-4.5v", reasoning_effort: "high" });
  });

  it("offers the reasoning control for a reasoning-capable local model", async () => {
    // A task pinned to a local gpt-oss (supports_reasoning) shows the segments and
    // sends the chosen level — the control is capability-driven, not a fixed id list.
    const s = initialSettings();
    s.providers = [
      { id: "glm-4.5v", label: "GLM-4.5V", supports_reasoning: true, supports_vision: true },
      {
        id: "gpt-oss-120b",
        label: "GPT-OSS 120B",
        supports_reasoning: true,
        supports_vision: false,
      },
      { id: "qwen3-30b", label: "Qwen3 30B", supports_reasoning: false, supports_vision: false },
    ];
    s.tasks = [
      { id: "agent.turn", label: "Agent turn", provider: "gpt-oss-120b", reasoning_effort: "low" },
    ];
    const { puts } = stubLlmFetch(s);
    render(<LLMSettingsScreen />);
    const med = await group("Medium reasoning");
    const reasoning = within(med).getByRole("group", { name: /Medium reasoning reasoning/i });

    fireEvent.click(within(reasoning).getByRole("button", { name: "High" }));

    await waitFor(() => expect(puts.length).toBeGreaterThan(0));
    const lastPatch = puts[puts.length - 1]?.tasks ?? {};
    expect(lastPatch["agent.turn"]).toEqual({ provider: "gpt-oss-120b", reasoning_effort: "high" });
  });

  it("drops the reasoning control for a non-reasoning local model", async () => {
    const s = initialSettings();
    s.providers = [
      { id: "glm-4.5v", label: "GLM-4.5V", supports_reasoning: true, supports_vision: true },
      { id: "qwen3-30b", label: "Qwen3 30B", supports_reasoning: false, supports_vision: false },
    ];
    s.tasks = [
      { id: "agent.turn", label: "Agent turn", provider: "qwen3-30b", reasoning_effort: null },
    ];
    stubLlmFetch(s);
    render(<LLMSettingsScreen />);
    const med = await group("Medium reasoning");
    expect(within(med).queryByRole("group", { name: /reasoning/i })).not.toBeInTheDocument();
    expect(within(med).getByText("This model takes no reasoning level.")).toBeInTheDocument();
  });

  it("omits text-only local models from the Vision tier's choices", async () => {
    const s = initialSettings();
    s.providers = [
      { id: "glm-4.5v", label: "GLM-4.5V", supports_reasoning: true, supports_vision: true },
      { id: "qwen3-vl-30b", label: "Qwen3-VL", supports_reasoning: false, supports_vision: true },
      { id: "gpt-oss-120b", label: "GPT-OSS", supports_reasoning: false, supports_vision: false },
    ];
    s.tasks = [
      { id: "vision.ocr", label: "Vision OCR", provider: "glm-4.5v", reasoning_effort: null },
      {
        id: "triage.classify",
        label: "Inbox triage",
        provider: "glm-4.5v",
        reasoning_effort: "low",
      },
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(
        async () =>
          new Response(JSON.stringify(s), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
      ),
    );
    render(<LLMSettingsScreen />);

    const vision = await group("Vision");
    const visionSelect = within(vision).getByLabelText(/Vision provider/i) as HTMLSelectElement;
    const visionOptions = Array.from(visionSelect.options).map((o) => o.value);
    expect(visionOptions).toContain("qwen3-vl-30b");
    expect(visionOptions).not.toContain("gpt-oss-120b");

    // The text reasoner is still available to a non-vision tier.
    const low = await group("Low reasoning");
    const lowSelect = within(low).getByLabelText(/Low reasoning provider/i) as HTMLSelectElement;
    expect(Array.from(lowSelect.options).map((o) => o.value)).toContain("gpt-oss-120b");
  });

  it("shows enabled models with state, chips, and footprint", async () => {
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.local_models = [
      lm({
        id: "qwen3-vl-30b",
        label: "Qwen3-VL 30B",
        enabled: true,
        supports_vision: true,
        tiers: ["vision", "low"],
        size_gb: 32,
        // Provisioned here: a real measured footprint that differs from the estimate.
        disk_gb: 31.7,
      }),
      lm({
        id: "gpt-oss-120b",
        label: "GPT-OSS 120B",
        enabled: true,
        tiers: ["high"],
        quant: "MXFP4",
        size_gb: 59,
        // Enabled but weights not yet on disk → falls back to the flagged estimate.
      }),
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(
        async () =>
          new Response(JSON.stringify(s), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
      ),
    );
    render(<LLMSettingsScreen />);

    // The On-box LLMs section is open by default; its meta count reflects the roster.
    const toggle = await screen.findByRole("button", { name: /On-box LLMs/i });
    expect(toggle).toHaveTextContent("2 available");

    // The Available tab (default) shows the enabled roster.
    expect(await screen.findByText("Qwen3-VL 30B")).toBeInTheDocument();
    // Enabled-but-not-resident reads "available" (both, here).
    expect(screen.getAllByText("available")).toHaveLength(2);
    // The text reasoner shows a reasoning chip, not a vision chip.
    const gpt = screen.getByText("GPT-OSS 120B").closest(".llm-local-row") as HTMLElement;
    expect(within(gpt).getByText("reasoning")).toBeInTheDocument();
    expect(within(gpt).queryByText("vision")).not.toBeInTheDocument();
    // A provisioned model shows its real measured footprint; one still downloading
    // shows the catalog estimate, flagged with "~".
    const qwen = screen.getByText("Qwen3-VL 30B").closest(".llm-local-row") as HTMLElement;
    expect(within(qwen).getByText(/Q8_0 · 31\.7 GB/)).toBeInTheDocument();
    expect(within(gpt).getByText(/MXFP4 · ~59 GB/)).toBeInTheDocument();
  });

  it("offers un-provisioned catalog models with Install in the Catalog tab", async () => {
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.local_models = [
      lm({
        id: "qwen3-vl-30b",
        label: "Qwen3-VL 30B",
        enabled: true,
        supports_vision: true,
        tiers: ["vision", "low"],
        size_gb: 32,
        disk_gb: 31.7,
      }),
      lm({
        id: "gpt-oss-120b",
        label: "GPT-OSS 120B",
        enabled: false,
        tiers: ["high"],
        quant: "MXFP4",
        size_gb: 59,
      }),
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(
        async () =>
          new Response(JSON.stringify(s), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
      ),
    );
    render(<LLMSettingsScreen />);

    // The On-box LLMs section meta counts the installed roster.
    const toggle = await screen.findByRole("button", { name: /On-box LLMs/i });
    expect(toggle).toHaveTextContent("1 available");

    // The provisioned model is in the Available roster (default tab); the
    // un-provisioned one shows under the Catalog tab with an Install button.
    expect(await screen.findByText("Qwen3-VL 30B")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: /Catalog/i }));
    const gpt = (await screen.findByText("GPT-OSS 120B")).closest(".llm-local-row") as HTMLElement;
    expect(within(gpt).getByRole("button", { name: "Install" })).toBeInTheDocument();
  });

  it("shows loaded models and unloads them from memory", async () => {
    const s = initialSettings();
    s.local_hosting_enabled = true;
    // Real used ≈ the lone resident model's footprint (no other containers), so the meter has
    // no separate system chunk here.
    s.host_memory = { total_gb: 128, used_gb: 34 };
    s.local_models = [
      lm({
        id: "qwen3-vl-30b",
        label: "Qwen3-VL 30B",
        enabled: true,
        loaded: true,
        supports_vision: true,
        tiers: ["vision", "low"],
        size_gb: 32,
        disk_gb: 32,
        kv_gb: 2,
      }),
    ];
    const calls: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        const path = String(input);
        const method = (init?.method ?? "GET").toUpperCase();
        if (path === "/api/settings/llm" && method === "GET")
          return new Response(JSON.stringify(s), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        if (path.endsWith("/local-models/qwen3-vl-30b/unload") && method === "POST") {
          calls.push(path);
          const m0 = s.local_models[0];
          if (m0) m0.loaded = false;
          return new Response(JSON.stringify({ loaded: [], reachable: true }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        throw new Error(`unexpected fetch: ${method} ${path}`);
      }),
    );
    render(<LLMSettingsScreen />);

    // The On-box LLMs section is open by default and shows the loaded count.
    const toggle = await screen.findByRole("button", { name: /On-box LLMs/i });
    expect(toggle).toHaveTextContent("1 resident");

    // The resident model reads "resident" and offers an Unload button. It lives in both the
    // Resident and Available tabs; the Available tab is the default.
    expect(await screen.findByText("resident")).toBeInTheDocument();
    // The always-visible shared meter shows the real used memory (here == the 34 GB model).
    expect(screen.getByText("34 GB used")).toBeInTheDocument();
    expect(screen.getByText("128 GB total")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Unload" }));

    await waitFor(() => expect(calls).toHaveLength(1));
    // After unload it flips to available and the button is gone.
    expect(await screen.findByText("available")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Unload" })).not.toBeInTheDocument();
  });

  it("stages (previews) then loads a model, evicting the resident one", async () => {
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 128, used_gb: 62 };
    s.local_models = [
      lm({
        id: "glm-46",
        label: "GLM-4.6",
        enabled: true,
        loaded: true, // resident — the one the preview will evict
        size_gb: 58,
        disk_gb: 58,
        kv_gb: 4,
      }),
      lm({
        id: "qwen3-vl-30b",
        label: "Qwen3-VL 30B",
        enabled: true, // available, not resident — the stage target
        size_gb: 40,
        disk_gb: 40,
        kv_gb: 3,
      }),
    ];
    const calls: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        const path = String(input);
        const method = (init?.method ?? "GET").toUpperCase();
        if (path === "/api/settings/llm" && method === "GET")
          return new Response(JSON.stringify(s), { status: 200 });
        // Stage = dry-run: loading qwen would evict the resident GLM.
        if (path.endsWith("/qwen3-vl-30b/plan-load") && method === "POST") {
          calls.push(`plan ${path}`);
          return new Response(
            JSON.stringify({
              model_id: "qwen3-vl-30b",
              measured: true,
              already_resident: false,
              fits: false,
              over: false,
              victims: [{ id: "glm-46", label: "GLM-4.6", gb: 62 }],
              resident_gb: 62,
              projected_gb: 43,
              ceiling_gb: 96,
              total_gb: 128,
            }),
            { status: 200 },
          );
        }
        // Load = commit: GLM evicted, qwen resident.
        if (path.endsWith("/qwen3-vl-30b/load") && method === "POST") {
          calls.push(`load ${path}`);
          const glm = s.local_models[0];
          const qwen = s.local_models[1];
          if (glm) glm.loaded = false;
          if (qwen) qwen.loaded = true;
          return new Response(JSON.stringify({ loaded: ["qwen3-vl-30b"], reachable: true }), {
            status: 200,
          });
        }
        throw new Error(`unexpected fetch: ${method} ${path}`);
      }),
    );
    render(<LLMSettingsScreen />);
    // The On-box LLMs section + Available tab (with staging) are the defaults.
    await screen.findByRole("button", { name: /On-box LLMs/i });

    // The available (non-resident) model offers Stage.
    const qwenRow = (await screen.findByText("Qwen3-VL 30B")).closest(
      ".llm-local-row",
    ) as HTMLElement;
    fireEvent.click(within(qwenRow).getByRole("button", { name: "Stage" }));

    // The preview appears: the commit bar names the eviction, and GLM is flagged "will evict".
    expect(await screen.findByText("Load now")).toBeInTheDocument();
    expect(await screen.findByText("will evict")).toBeInTheDocument();
    expect(calls.some((c) => c.includes("plan"))).toBe(true);

    // Commit → the load endpoint runs, GLM evicted, qwen resident.
    fireEvent.click(screen.getByRole("button", { name: "Load now" }));
    await waitFor(() => expect(calls.some((c) => c.includes("load"))).toBe(true));
    // qwen now resident, offers Unload; the preview commit bar is gone.
    const qwenAfter = (await screen.findByText("Qwen3-VL 30B")).closest(
      ".llm-local-row",
    ) as HTMLElement;
    expect(await within(qwenAfter).findByText("resident")).toBeInTheDocument();
    expect(screen.queryByText("Load now")).not.toBeInTheDocument();
  });

  it("refuses to load a model that can't fit the box (over-box preview)", async () => {
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 20, used_gb: 2 };
    s.local_models = [
      lm({ id: "gpt-oss-120b", label: "GPT-OSS 120B", enabled: true, size_gb: 63, disk_gb: 63 }),
    ];
    let loadCalled = false;
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        const path = String(input);
        const method = (init?.method ?? "GET").toUpperCase();
        if (path === "/api/settings/llm" && method === "GET")
          return new Response(JSON.stringify(s), { status: 200 });
        if (path.endsWith("/plan-load") && method === "POST")
          return new Response(
            JSON.stringify({
              model_id: "gpt-oss-120b",
              measured: true,
              already_resident: false,
              fits: false,
              over: true,
              over_box: true,
              victims: [],
              resident_gb: 2,
              projected_gb: 65,
              ceiling_gb: 15,
              total_gb: 20,
            }),
            { status: 200 },
          );
        if (path.endsWith("/load") && method === "POST") {
          loadCalled = true;
          return new Response(JSON.stringify({ loaded: [], reachable: true }), { status: 200 });
        }
        throw new Error(`unexpected fetch: ${method} ${path}`);
      }),
    );
    render(<LLMSettingsScreen />);
    await screen.findByRole("button", { name: /On-box LLMs/i });
    fireEvent.click(await screen.findByRole("button", { name: "Stage" }));

    // The commit bar refuses: the button reads "Can't load" and is disabled, and clicking it
    // does not call the load endpoint.
    const cantLoad = await screen.findByRole("button", { name: "Can't load" });
    expect(cantLoad).toBeDisabled();
    expect(screen.getByText(/Too big for this box/i)).toBeInTheDocument();
    fireEvent.click(cantLoad);
    expect(loadCalled).toBe(false);
  });

  it("pins a model as keep-loaded and PUTs it, without loading anything", async () => {
    // The owner, after a 4.3 GB pet model evicted a 59 GB assistant: "I would rather keep OSS
    // 120 loaded all the time and then the Qwen models be able to hotswap first." Which model
    // matters is not readable off a size, so this is where they say it — and it has to be
    // HERE, because they run the box with no terminal (CLAUDE.md #10).
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 128, used_gb: 0 };
    s.local_models = [
      lm({
        id: "gpt-oss-120b",
        label: "GPT-OSS 120B",
        enabled: true,
        size_gb: 59,
        disk_gb: 59,
        keep_loaded: false,
      }),
    ];
    let putBody: { keep: boolean } | null = null;
    const paths: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        const path = String(input);
        const method = (init?.method ?? "GET").toUpperCase();
        paths.push(`${method} ${path}`);
        if (path === "/api/settings/llm" && method === "GET")
          return new Response(JSON.stringify(s), { status: 200 });
        if (path.endsWith("/keep-loaded") && method === "PUT") {
          putBody = JSON.parse(String(init?.body));
          const m0 = s.local_models[0];
          if (m0) m0.keep_loaded = putBody?.keep ?? false;
          return new Response(JSON.stringify(s), { status: 200 });
        }
        throw new Error(`unexpected fetch: ${method} ${path}`);
      }),
    );
    render(<LLMSettingsScreen />);
    await screen.findByRole("button", { name: /On-box LLMs/i });

    const select = (await screen.findByLabelText("keep loaded")) as HTMLSelectElement;
    expect(select.value).toBe("off");
    fireEvent.change(select, { target: { value: "on" } });
    await waitFor(() => expect(putBody).toEqual({ keep: true }));
    // A pin is about the ORDER victims are chosen in. Pulling 59 GB of weights off disk as a
    // side effect of a preference toggle would be a very expensive surprise.
    expect(paths.some((p) => p.includes("/load") || p.includes("/unload"))).toBe(false);
  });

  it("says a keep-loaded pin is an order, not a lock", async () => {
    // The distinction that stops the toggle becoming a trap: a model big enough that nothing
    // else frees the room still takes a pinned one, so a pin set and forgotten can never
    // leave the owner unable to load something they asked for.
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 128, used_gb: 0 };
    s.local_models = [lm({ id: "gpt-oss-120b", label: "GPT-OSS 120B", enabled: true })];
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input) =>
        String(input).includes("/api/settings/llm")
          ? new Response(JSON.stringify(s), { status: 200 })
          : new Response("{}", { status: 200 }),
      ),
    );
    render(<LLMSettingsScreen />);
    await screen.findByRole("button", { name: /On-box LLMs/i });

    const title = (await screen.findByLabelText("keep loaded")).getAttribute("title") ?? "";
    expect(title).toMatch(/not a lock/i);
  });

  it("queues an un-provisioned model for install and starts its download (no system update)", async () => {
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 128, used_gb: 0 };
    s.local_models = [
      lm({ id: "qwen3.6-27b", label: "Qwen3.6 27B", tiers: ["vision", "high"], size_gb: 28 }),
    ];
    const calls: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        const path = String(input);
        const method = (init?.method ?? "GET").toUpperCase();
        if (path === "/api/settings/llm" && method === "GET")
          return new Response(JSON.stringify(s), { status: 200 });
        if (path.endsWith("/qwen3.6-27b/install") && method === "POST") {
          calls.push(path);
          const m0 = s.local_models[0];
          if (m0) m0.queued = true;
          return new Response(JSON.stringify(s), { status: 200 });
        }
        if (path === "/api/ops/local-provision" && method === "POST") {
          calls.push(path);
          return new Response(JSON.stringify({ oneshot: "jbrain-provision-1" }), { status: 202 });
        }
        if (path === "/api/ops/local-provision/status")
          return new Response(
            JSON.stringify({ state: "running", exit_code: null, log_tail: "[local-llm] ↓" }),
            { status: 200 },
          );
        throw new Error(`unexpected fetch: ${method} ${path}`);
      }),
    );
    render(<LLMSettingsScreen />);
    await screen.findByRole("button", { name: /On-box LLMs/i });
    // The un-provisioned model lives in the Catalog tab.
    fireEvent.click(screen.getByRole("tab", { name: /Catalog/i }));

    // No queue bar until something is queued.
    expect(screen.queryByRole("button", { name: /Download now/i })).not.toBeInTheDocument();
    // A single tap both queues the install AND kicks the download — no system update.
    fireEvent.click(await screen.findByRole("button", { name: "Install" }));
    await waitFor(() =>
      expect(calls).toContain("/api/settings/llm/local-models/qwen3.6-27b/install"),
    );
    await waitFor(() => expect(calls).toContain("/api/ops/local-provision"));
    // No system-update endpoint is ever touched.
    expect(calls).not.toContain("/api/ops/update");

    // The queue bar appears with the GB tally.
    expect(await screen.findByText(/1 to download · 28 GB/)).toBeInTheDocument();
  });

  it("surfaces the download bar for a pending uninstall with nothing queued to install", async () => {
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 128, used_gb: 0 };
    // One provisioned model queued for removal, nothing queued for install.
    s.local_models = [
      lm({
        id: "qwen3-vl-30b",
        label: "Qwen3-VL 30B",
        enabled: true,
        remove_queued: true,
        size_gb: 32,
        disk_gb: 32,
      }),
    ];
    const calls: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        const path = String(input);
        const method = (init?.method ?? "GET").toUpperCase();
        if (path === "/api/settings/llm" && method === "GET")
          return new Response(JSON.stringify(s), { status: 200 });
        if (path === "/api/ops/local-provision" && method === "POST") {
          calls.push(path);
          return new Response(JSON.stringify({ oneshot: "jbrain-provision-1" }), { status: 202 });
        }
        if (path === "/api/ops/local-provision/status")
          return new Response(JSON.stringify({ state: "running", exit_code: null, log_tail: "" }), {
            status: 200,
          });
        throw new Error(`unexpected fetch: ${method} ${path}`);
      }),
    );
    render(<LLMSettingsScreen />);
    await screen.findByRole("button", { name: /On-box LLMs/i });
    fireEvent.click(screen.getByRole("tab", { name: /Catalog/i }));

    // The bar reports the pending removal and offers an in-app trigger to apply it.
    expect(await screen.findByText(/1 to remove/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Apply now/i }));
    await waitFor(() => expect(calls).toContain("/api/ops/local-provision"));
  });

  it("renders a live download bar from a queued model's on-disk bytes", async () => {
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 128, used_gb: 0 };
    s.local_models = [
      lm({
        id: "qwen3.6-27b",
        label: "Qwen3.6 27B",
        tiers: ["vision", "high"],
        size_gb: 28,
        queued: true,
        download_gb: 14, // half-way through the download
      }),
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async () => new Response(JSON.stringify(s), { status: 200 })),
    );
    render(<LLMSettingsScreen />);
    await screen.findByRole("button", { name: /On-box LLMs/i });
    fireEvent.click(screen.getByRole("tab", { name: /Catalog/i }));

    // 14 / 28 GB on disk → 50%.
    expect(await screen.findByText(/14 \/ 28 GB · 50%/)).toBeInTheDocument();
  });

  it("measures a linked install against only what it downloads itself", async () => {
    // Gufo's entry serves its base's files too: its bar counts its own ~11.6 GB, not 55.
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 128, used_gb: 0 };
    s.local_models = [
      lm({
        id: "qwen4-35b-a3b-q8e-gufo",
        label: "Qwen4 on Gufo",
        size_gb: 54.86,
        own_size_gb: 11.57,
        queued: true,
        download_gb: 5.8,
      }),
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async () => new Response(JSON.stringify(s), { status: 200 })),
    );
    render(<LLMSettingsScreen />);
    await screen.findByRole("button", { name: /On-box LLMs/i });
    fireEvent.click(screen.getByRole("tab", { name: /Catalog/i }));

    expect(await screen.findByText(/5\.8 \/ 11\.57 GB · 50%/)).toBeInTheDocument();
  });

  it("points at the CLI when local hosting is off", async () => {
    render(<LLMSettingsScreen />); // default fixture: hosting off
    const toggle = await screen.findByRole("button", { name: /On-box LLMs/i });
    expect(toggle).toHaveTextContent("off");
    // The LLM section is open by default, so the CLI hint shows without a click.
    expect(await screen.findByText(/enable-local-models/)).toBeInTheDocument();
  });

  it("surfaces the image service: shared-meter segment, rows, and stop/free", async () => {
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 128, used_gb: 36 };
    s.local_models = [
      lm({
        id: "gpt-oss-120b",
        label: "GPT-OSS 120B",
        enabled: true,
        loaded: true,
        tiers: ["high"],
        quant: "MXFP4",
        size_gb: 59,
        disk_gb: 30,
        kv_gb: 4,
      }),
    ];
    const img: ImageSettings = {
      enabled: true,
      reachable: true,
      models: [
        {
          id: "flux2-klein-4b",
          label: "FLUX.2 [klein] 4B · generate",
          kind: "generate",
          enabled: true,
          recommended: true,
          size_gb: 28,
          disk_gb: 27.3,
          vram_gb: 20,
          note: "",
        },
        {
          id: "flux2-klein-4b-edit",
          label: "FLUX.2 [klein] 4B · edit",
          kind: "edit",
          enabled: false,
          recommended: false,
          size_gb: 44,
          disk_gb: null,
          vram_gb: 38,
          note: "",
        },
      ],
      // 32 GB in ComfyUI's own pool → a bar segment. `total - free` is device-wide and larger.
      memory: { total_gb: 128, free_gb: 60, process_gb: 32 },
    };
    const calls: string[] = [];
    const resp = (o: unknown, status = 200) =>
      new Response(JSON.stringify(o), { status, headers: { "Content-Type": "application/json" } });
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        const path = String(input);
        const method = (init?.method ?? "GET").toUpperCase();
        if (path === "/api/ops/llm-usage") return resp(USAGE);
        if (path === "/api/settings/llm") return resp(s);
        if (path === "/api/settings/image" && method === "GET") return resp(img);
        if (path === "/api/settings/image/free" && method === "POST") {
          calls.push("free");
          img.memory = { total_gb: 128, free_gb: 128, process_gb: 0 };
          return resp(img);
        }
        if (path === "/api/settings/image/service/stop" && method === "POST") {
          calls.push("stop");
          return resp({ service: "comfyui", action: "stop" }, 202);
        }
        if (path === "/api/settings/image/keep-warm") {
          if (method === "PUT") calls.push(`keep-warm ${JSON.parse(String(init?.body)).seconds}`);
          return resp({ seconds: method === "PUT" ? -1 : 300 });
        }
        throw new Error(`Unexpected fetch: ${path}`);
      }),
    );
    render(<LLMSettingsScreen />);

    // The always-visible shared meter carries an image segment (ComfyUI's own 32 GB pool),
    // and the Image section's meta reads "running" — before opening the section.
    const imgToggle = await screen.findByRole("button", { name: /Image models/i });
    expect(imgToggle).toHaveTextContent("running");
    expect(document.querySelector(".llm-mem-img")).not.toBeNull();

    // Open the Image section to reach its service controls + catalog rows.
    fireEvent.click(imgToggle);
    const section = (await screen.findByText("Image · ComfyUI")).closest(
      ".onbox-svc",
    ) as HTMLElement;
    expect(within(section).getByText("running")).toBeInTheDocument();
    // The Installed tab (default) shows the enabled image model.
    expect(await screen.findByText("FLUX.2 [klein] 4B · generate")).toBeInTheDocument();

    // Free unloads the resident model; Stop halts the service — both proxy through.
    fireEvent.click(within(section).getByText("Free"));
    await waitFor(() => expect(calls).toContain("free"));
    fireEvent.click(within(section).getByText("Stop"));
    await waitFor(() => expect(calls).toContain("stop"));

    // Keep-warm: five minutes by default, "Never" for an RPG session.
    const keep = (await within(section).findByLabelText(
      "Keep the image model loaded after a render",
    )) as HTMLSelectElement;
    expect(keep.value).toBe("300");
    fireEvent.change(keep, { target: { value: "-1" } });
    await waitFor(() => expect(calls).toContain("keep-warm -1"));
    await waitFor(() => expect(keep.value).toBe("-1"));
  });

  it("removes a recommended klein with its twin, and both rows follow the run", async () => {
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 128, used_gb: 0 };
    const klein = (id: string, kind: string) => ({
      id,
      label: `FLUX.2 klein 4B · ${kind}`,
      kind,
      enabled: true,
      recommended: true,
      size_gb: 15,
      disk_gb: 15,
      vram_gb: 16.5,
      note: "",
      switchable: true,
    });
    const img = {
      enabled: true,
      reachable: true,
      models: [klein("flux2-klein-4b", "generate"), klein("flux2-klein-4b-edit", "edit")],
      memory: null,
    };
    const posts: string[] = [];
    let provision: Record<string, unknown> = { state: "none" };
    const resp = (o: unknown, status = 200) =>
      new Response(JSON.stringify(o), { status, headers: { "Content-Type": "application/json" } });
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        const path = String(input);
        const method = (init?.method ?? "GET").toUpperCase();
        if (path === "/api/ops/llm-usage") return resp(USAGE);
        if (path === "/api/settings/llm") return resp(s);
        if (path === "/api/settings/image" && method === "GET") return resp(img);
        if (path === "/api/settings/image/keep-warm") return resp({ seconds: 300 });
        if (path === "/api/settings/image/provision/status") return resp(provision);
        if (method === "POST") {
          posts.push(path);
          provision = {
            state: "running",
            exit_code: null,
            log_tail: "[image-models] removing vae/flux2-vae.safetensors\n",
            target: "remove flux2-klein-4b flux2-klein-4b-edit",
          };
          return resp({ oneshot: "jbrain-image-provision-1" }, 202);
        }
        throw new Error(`Unexpected fetch: ${path}`);
      }),
    );
    render(<LLMSettingsScreen />);
    fireEvent.click(await screen.findByRole("button", { name: /Image models/i }));
    const row = async (kind: string) =>
      (await screen.findByText(`FLUX.2 klein 4B · ${kind}`)).closest(".llm-img-row") as HTMLElement;
    const gen = await row("generate");
    expect(within(gen).getByText(/and edit's with it/)).toBeInTheDocument();
    await waitFor(() => within(gen).getByRole("button", { name: "Remove" }));
    fireEvent.click(within(gen).getByRole("button", { name: "Remove" }));
    fireEvent.click(within(gen).getByRole("button", { name: "Confirm remove" }));
    await waitFor(() =>
      expect(posts).toEqual(["/api/settings/image/models/flux2-klein-4b/remove"]),
    );
    await waitFor(() =>
      expect(within(gen).getByRole("button", { name: "Removing…" })).toBeDisabled(),
    );
    const edit = await row("edit");
    await waitFor(() =>
      expect(within(edit).getByRole("button", { name: "Removing…" })).toBeDisabled(),
    );
  });

  it("offers Download again once a klein is removed, though a shared file stays", async () => {
    // Removing the 4B keeps the VAE the 9B reads, so the 4B has a disk size but isn't whole.
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 128, used_gb: 0 };
    const img = {
      enabled: true,
      reachable: true,
      models: [
        {
          id: "flux2-klein-4b",
          label: "FLUX.2 klein 4B · generate",
          kind: "generate",
          enabled: false,
          recommended: true,
          removed: true,
          size_gb: 15,
          disk_gb: 0.3,
          vram_gb: 16.5,
          note: "",
          switchable: true,
        },
      ],
      memory: null,
    };
    const resp = (o: unknown) =>
      new Response(JSON.stringify(o), { headers: { "Content-Type": "application/json" } });
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input) => {
        const path = String(input);
        if (path === "/api/ops/llm-usage") return resp(USAGE);
        if (path === "/api/settings/llm") return resp(s);
        if (path === "/api/settings/image") return resp(img);
        if (path === "/api/settings/image/keep-warm") return resp({ seconds: 300 });
        if (path === "/api/settings/image/provision/status") return resp({ state: "none" });
        throw new Error(`Unexpected fetch: ${path}`);
      }),
    );
    render(<LLMSettingsScreen />);
    fireEvent.click(await screen.findByRole("button", { name: /Image models/i }));
    // The image list's Catalog tab, after the language models' own.
    fireEvent.click(
      (await screen.findAllByRole("tab", { name: /Catalog/i })).at(-1) as HTMLElement,
    );
    const gen = (await screen.findByText("FLUX.2 klein 4B · generate")).closest(
      ".llm-img-row",
    ) as HTMLElement;
    expect(within(gen).getByText(/not provisioned/)).toBeInTheDocument();
    expect(within(gen).getByRole("button", { name: "Download" })).toBeInTheDocument();
    expect(within(gen).queryByRole("button", { name: "Remove" })).toBeNull();
  });

  it("offers no whole-set download for a model the owner removed", async () => {
    // Update leaves a removed model out on purpose, so Settings must not nag to fetch it back.
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 128, used_gb: 0 };
    const img = {
      enabled: true,
      reachable: true,
      models: [
        {
          id: "flux2-klein-9b",
          label: "FLUX.2 klein 9B · generate",
          kind: "generate",
          enabled: false,
          recommended: true,
          removed: true,
          size_gb: 14,
          disk_gb: null,
          vram_gb: 15.5,
          note: "",
        },
      ],
      memory: null,
    };
    const resp = (o: unknown) =>
      new Response(JSON.stringify(o), { headers: { "Content-Type": "application/json" } });
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input) => {
        const path = String(input);
        if (path === "/api/ops/llm-usage") return resp(USAGE);
        if (path === "/api/settings/llm") return resp(s);
        if (path === "/api/settings/image") return resp(img);
        if (path === "/api/settings/image/keep-warm") return resp({ seconds: 300 });
        if (path === "/api/settings/image/provision/status") return resp({ state: "none" });
        throw new Error(`Unexpected fetch: ${path}`);
      }),
    );
    render(<LLMSettingsScreen />);
    fireEvent.click(await screen.findByRole("button", { name: /Image models/i }));
    expect(await screen.findByText("Image · ComfyUI")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Download image model" })).toBeNull();
  });

  it("downloads a missing image model from Settings and starts ComfyUI", async () => {
    // No terminal on the box (CLAUDE.md #10): the image model must never wait on an update.
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 128, used_gb: 0 };
    const model = (id: string, kind: string, disk: number | null) => ({
      id,
      label: `FLUX.2 [klein] 4B · ${kind}`,
      kind,
      enabled: disk != null,
      recommended: true,
      size_gb: 16,
      disk_gb: disk,
      vram_gb: 17,
      note: "",
    });
    let img = {
      enabled: true,
      reachable: false,
      models: [
        model("flux2-klein-4b", "generate", null),
        model("flux2-klein-4b-edit", "edit", null),
      ],
      memory: null,
    };
    const calls: string[] = [];
    let provision = { state: "none", exit_code: null as number | null, log_tail: "" };
    const resp = (o: unknown, status = 200) =>
      new Response(JSON.stringify(o), { status, headers: { "Content-Type": "application/json" } });
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        const path = String(input);
        const method = (init?.method ?? "GET").toUpperCase();
        if (path === "/api/ops/llm-usage") return resp(USAGE);
        if (path === "/api/settings/llm") return resp(s);
        if (path === "/api/settings/image" && method === "GET") return resp(img);
        if (path === "/api/settings/image/keep-warm") return resp({ seconds: 300 });
        if (path === "/api/settings/image/provision/status") return resp(provision);
        if (path === "/api/settings/image/provision" && method === "POST") {
          calls.push("provision");
          provision = { state: "exited", exit_code: 0, log_tail: "[image-models] done\n" };
          img = {
            ...img,
            reachable: true,
            models: [
              model("flux2-klein-4b", "generate", 16.2),
              model("flux2-klein-4b-edit", "edit", 16.2),
            ],
          };
          return resp({ oneshot: "jbrain-image-provision-1" }, 202);
        }
        throw new Error(`Unexpected fetch: ${path}`);
      }),
    );
    render(<LLMSettingsScreen />);
    fireEvent.click(await screen.findByRole("button", { name: /Image models/i }));
    const button = await screen.findByRole("button", { name: "Download image model" });
    expect(screen.getByText(/About 16 GB, once/)).toBeInTheDocument();
    fireEvent.click(button);
    await waitFor(() => expect(calls).toEqual(["provision"]));
    // Done: the settings re-read shows the model in and ComfyUI up, and the row goes away.
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Download image model" })).toBeNull(),
    );
    const section = screen.getByText("Image · ComfyUI").closest(".onbox-svc") as HTMLElement;
    expect(within(section).getByText("running")).toBeInTheDocument();
  });

  it("downloads and removes an opt-in model on its own row, never through the whole set", async () => {
    // YuE2 is opt-in: the recommended Download row stays away while it is missing, and its
    // own row offers Download, then Remove once its files are in.
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 128, used_gb: 0 };
    const klein = {
      id: "flux2-klein-4b",
      label: "FLUX.2 [klein] 4B · generate",
      kind: "generate",
      enabled: true,
      recommended: true,
      size_gb: 16,
      disk_gb: 16.2,
      vram_gb: 17,
      note: "",
    };
    const yue2 = (installed: boolean) => ({
      id: "yue2-3b",
      label: "YuE2 3B · music",
      kind: "music",
      enabled: installed,
      recommended: false,
      size_gb: 7.3,
      disk_gb: installed ? 7.3 : null,
      vram_gb: 11,
      note: "",
    });
    let img = { enabled: true, reachable: true, models: [klein, yue2(false)], memory: null };
    const calls: string[] = [];
    // The last run was a failed whole-set download: the shared one-shot's status, which
    // must not show on YuE2's row as its own failure.
    let provision = {
      state: "exited",
      exit_code: 1 as number | null,
      log_tail: "[image-models] hf: 503\n",
      target: "",
    };
    const resp = (o: unknown, status = 200) =>
      new Response(JSON.stringify(o), { status, headers: { "Content-Type": "application/json" } });
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        const path = String(input);
        const method = (init?.method ?? "GET").toUpperCase();
        if (path === "/api/ops/llm-usage") return resp(USAGE);
        if (path === "/api/settings/llm") return resp(s);
        if (path === "/api/settings/image" && method === "GET") return resp(img);
        if (path === "/api/settings/image/keep-warm") return resp({ seconds: 300 });
        if (path === "/api/settings/image/provision/status") return resp(provision);
        const action = /^\/api\/settings\/image\/models\/yue2-3b\/(download|remove)$/.exec(path);
        if (action && method === "POST") {
          const verb = action[1] ?? "";
          calls.push(verb);
          provision = {
            state: "exited",
            exit_code: 0,
            log_tail: "[image-models] done\n",
            target: `${verb} yue2-3b`,
          };
          img = { ...img, models: [klein, yue2(verb === "download")] };
          return resp({ oneshot: "jbrain-image-provision-1" }, 202);
        }
        throw new Error(`Unexpected fetch: ${path}`);
      }),
    );
    render(<LLMSettingsScreen />);
    fireEvent.click(await screen.findByRole("button", { name: /Image models/i }));
    const tabs = await screen.findByRole("tablist", { name: "Image models" });
    fireEvent.click(within(tabs).getByRole("tab", { name: /Catalog/i }));
    const yueRow = () => screen.getByText(/YuE2 3B/).closest(".llm-img-row") as HTMLElement;
    await screen.findByText(/YuE2 3B/);
    fireEvent.click(within(yueRow()).getByRole("button", { name: "Download" }));
    await waitFor(() => expect(calls).toEqual(["download"]));
    expect(screen.queryByRole("button", { name: "Download image model" })).toBeNull();
    expect(screen.queryByText(/The remove stopped|The download stopped/)).toBeNull();
    // Remove deletes gigabytes, so it takes a second tap to confirm.
    await waitFor(() => within(yueRow()).getByRole("button", { name: "Remove" }));
    fireEvent.click(within(yueRow()).getByRole("button", { name: "Remove" }));
    expect(calls).toEqual(["download"]);
    fireEvent.click(within(yueRow()).getByRole("button", { name: "Confirm remove" }));
    await waitFor(() => expect(calls).toEqual(["download", "remove"]));
    expect(await screen.findByRole("button", { name: "Download" })).toBeInTheDocument();
  });

  it("switches a music model off and on from its row, and puts it back when the save fails", async () => {
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 128, used_gb: 0 };
    let off = false;
    let fail = false;
    const sent: unknown[] = [];
    const ace = () => ({
      id: "ace-step-1.5-turbo",
      label: "ACE-Step 1.5 · music",
      kind: "music",
      enabled: true,
      recommended: true,
      size_gb: 9.3,
      disk_gb: 9.3,
      vram_gb: 6,
      note: "",
      off,
      switchable: true,
    });
    const klein = {
      id: "flux2-klein-4b",
      label: "FLUX.2 [klein] 4B · generate",
      kind: "generate",
      enabled: true,
      recommended: true,
      size_gb: 16,
      disk_gb: 16.2,
      vram_gb: 17,
      note: "",
      switchable: false,
    };
    const resp = (o: unknown, status = 200) =>
      new Response(JSON.stringify(o), { status, headers: { "Content-Type": "application/json" } });
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        const path = String(input);
        const method = (init?.method ?? "GET").toUpperCase();
        if (path === "/api/ops/llm-usage") return resp(USAGE);
        if (path === "/api/settings/llm") return resp(s);
        if (path === "/api/settings/image" && method === "GET")
          return resp({ enabled: true, reachable: true, models: [klein, ace()], memory: null });
        if (path === "/api/settings/image/keep-warm") return resp({ seconds: 300 });
        if (path === "/api/settings/image/provision/status")
          return resp({ state: "none", exit_code: null, log_tail: "", target: "" });
        if (path === "/api/settings/image/models/ace-step-1.5-turbo/switch" && method === "PUT") {
          const body = JSON.parse(String(init?.body)) as { on: boolean };
          sent.push(body);
          if (fail) return resp({ detail: "boom" }, 500);
          off = !body.on;
          return resp({ id: "ace-step-1.5-turbo", off });
        }
        throw new Error(`Unexpected fetch: ${path}`);
      }),
    );
    render(<LLMSettingsScreen />);
    fireEvent.click(await screen.findByRole("button", { name: /Image models/i }));
    const toggle = await screen.findByRole("switch", { name: "Use ACE-Step 1.5" });
    // Only the music models have a switch.
    expect(screen.queryByRole("switch", { name: /FLUX/ })).toBeNull();
    expect(toggle).toHaveAttribute("aria-checked", "true");
    fireEvent.click(toggle);
    await waitFor(() => expect(sent).toEqual([{ on: false }]));
    await waitFor(() => expect(toggle).toHaveAttribute("aria-checked", "false"));
    expect(await screen.findByText(/switched off/)).toBeInTheDocument();
    fail = true;
    fireEvent.click(toggle);
    expect(await screen.findByText("Couldn't save that; try again.")).toBeInTheDocument();
    expect(toggle).toHaveAttribute("aria-checked", "false");
  });

  it("keeps an opt-in model's row apart from another run, and offers Remove for a partial one", async () => {
    // A whole-set download is running: YuE2's row stays its own (not busy, not disabled).
    // Half its files are on disk from a cut-off run, so Remove is what frees them.
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 128, used_gb: 0 };
    const yue2 = {
      id: "yue2-3b",
      label: "YuE2 3B · music",
      kind: "music",
      enabled: false,
      recommended: false,
      size_gb: 7.3,
      disk_gb: 3.1,
      vram_gb: 11,
      note: "",
    };
    const img = { enabled: true, reachable: true, models: [yue2], memory: null };
    const provision = {
      state: "running",
      exit_code: null,
      log_tail: "[image-models] fetching klein\n",
      target: "",
    };
    const resp = (o: unknown) =>
      new Response(JSON.stringify(o), { headers: { "Content-Type": "application/json" } });
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input) => {
        const path = String(input);
        if (path === "/api/ops/llm-usage") return resp(USAGE);
        if (path === "/api/settings/llm") return resp(s);
        if (path === "/api/settings/image") return resp(img);
        if (path === "/api/settings/image/keep-warm") return resp({ seconds: 300 });
        if (path === "/api/settings/image/provision/status") return resp(provision);
        throw new Error(`Unexpected fetch: ${path}`);
      }),
    );
    render(<LLMSettingsScreen />);
    fireEvent.click(await screen.findByRole("button", { name: /Image models/i }));
    const tabs = await screen.findByRole("tablist", { name: "Image models" });
    fireEvent.click(within(tabs).getByRole("tab", { name: /Catalog/i }));
    const remove = await screen.findByRole("button", { name: "Remove" });
    expect(remove).toBeEnabled();
    expect(screen.queryByText(/fetching klein/)).toBeNull();
  });

  it("offers an opt-in model's cut-off download again as Retry download", async () => {
    // Its own download was cut off with some files in: the row keeps the download's verb
    // (a retry resumes it) rather than the Remove its files on disk would otherwise offer.
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 128, used_gb: 0 };
    const yue2 = {
      id: "yue2-3b",
      label: "YuE2 3B · music",
      kind: "music",
      enabled: false,
      recommended: false,
      size_gb: 7.3,
      disk_gb: 3.1,
      vram_gb: 11,
      note: "",
    };
    const img = { enabled: true, reachable: true, models: [yue2], memory: null };
    const provision = {
      state: "exited",
      exit_code: 1,
      log_tail: "[image-models] disk error\n",
      target: "download yue2-3b",
    };
    const resp = (o: unknown) =>
      new Response(JSON.stringify(o), { headers: { "Content-Type": "application/json" } });
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input) => {
        const path = String(input);
        if (path === "/api/ops/llm-usage") return resp(USAGE);
        if (path === "/api/settings/llm") return resp(s);
        if (path === "/api/settings/image") return resp(img);
        if (path === "/api/settings/image/keep-warm") return resp({ seconds: 300 });
        if (path === "/api/settings/image/provision/status") return resp(provision);
        throw new Error(`Unexpected fetch: ${path}`);
      }),
    );
    render(<LLMSettingsScreen />);
    fireEvent.click(await screen.findByRole("button", { name: /Image models/i }));
    const tabs = await screen.findByRole("tablist", { name: "Image models" });
    fireEvent.click(within(tabs).getByRole("tab", { name: /Catalog/i }));
    expect(await screen.findByRole("button", { name: "Retry download" })).toBeEnabled();
    expect(screen.getByText(/The download stopped: .*disk error/)).toBeInTheDocument();
  });

  it("follows a running image download through the parent's re-renders to its failure", async () => {
    // The parent polls its settings every 4 s with a fresh callback; the download's own 5 s
    // poll must survive that, or a failure never shows and Retry is never offered. A model
    // with one file in (disk_gb set) is still missing until every file is.
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const s = initialSettings();
      s.local_hosting_enabled = true;
      s.host_memory = { total_gb: 128, used_gb: 0 };
      const img = {
        enabled: true,
        reachable: false,
        models: [
          {
            id: "flux2-klein-4b",
            label: "FLUX.2 [klein] 4B · generate",
            kind: "generate",
            enabled: false,
            recommended: true,
            size_gb: 16,
            disk_gb: 7.8,
            vram_gb: 17,
            note: "",
          },
        ],
        memory: null,
      };
      let provision = { state: "none", exit_code: null as number | null, log_tail: "" };
      const resp = (o: unknown, status = 200) =>
        new Response(JSON.stringify(o), {
          status,
          headers: { "Content-Type": "application/json" },
        });
      vi.stubGlobal(
        "fetch",
        vi.fn<typeof fetch>(async (input, init) => {
          const path = String(input);
          const method = (init?.method ?? "GET").toUpperCase();
          if (path === "/api/ops/llm-usage") return resp(USAGE);
          if (path === "/api/settings/llm") return resp(s);
          if (path === "/api/settings/image" && method === "GET") return resp(img);
          if (path === "/api/settings/image/keep-warm") return resp({ seconds: 300 });
          if (path === "/api/settings/image/provision/status") return resp(provision);
          if (path === "/api/settings/image/provision" && method === "POST") {
            provision = {
              state: "running",
              exit_code: null,
              log_tail: "[image-models] downloading flux-2-klein-4b\n",
            };
            return resp({ oneshot: "jbrain-image-provision-1" }, 202);
          }
          throw new Error(`Unexpected fetch: ${path}`);
        }),
      );
      render(<LLMSettingsScreen />);
      fireEvent.click(await screen.findByRole("button", { name: /Image models/i }));
      fireEvent.click(await screen.findByRole("button", { name: "Download image model" }));
      expect(
        await screen.findByText("[image-models] downloading flux-2-klein-4b"),
      ).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Downloading…" })).toBeDisabled();
      provision = { state: "exited", exit_code: 1, log_tail: "[image-models] NOT ENOUGH DISK\n" };
      await vi.advanceTimersByTimeAsync(12_000);
      expect(await screen.findByRole("button", { name: "Retry download" })).toBeEnabled();
      expect(
        screen.getByText(/The download stopped: \[image-models\] NOT ENOUGH DISK/),
      ).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("says when another job holds the download guard", async () => {
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 128, used_gb: 0 };
    const img = {
      enabled: true,
      reachable: false,
      models: [
        {
          id: "flux2-klein-4b",
          label: "FLUX.2 [klein] 4B · generate",
          kind: "generate",
          enabled: false,
          recommended: true,
          size_gb: 16,
          disk_gb: null,
          vram_gb: 17,
          note: "",
        },
      ],
      memory: null,
    };
    const resp = (o: unknown, status = 200) =>
      new Response(JSON.stringify(o), { status, headers: { "Content-Type": "application/json" } });
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        const path = String(input);
        const method = (init?.method ?? "GET").toUpperCase();
        if (path === "/api/ops/llm-usage") return resp(USAGE);
        if (path === "/api/settings/llm") return resp(s);
        if (path === "/api/settings/image" && method === "GET") return resp(img);
        if (path === "/api/settings/image/keep-warm") return resp({ seconds: 300 });
        if (path === "/api/settings/image/provision/status")
          return resp({ state: "none", exit_code: null, log_tail: "" });
        if (path === "/api/settings/image/provision" && method === "POST")
          return resp({ detail: "another one-shot is running" }, 409);
        throw new Error(`Unexpected fetch: ${path}`);
      }),
    );
    render(<LLMSettingsScreen />);
    fireEvent.click(await screen.findByRole("button", { name: /Image models/i }));
    fireEvent.click(await screen.findByRole("button", { name: "Download image model" }));
    expect(await screen.findByText(/another one-shot is running\. Try again/)).toBeInTheDocument();
  });

  it("renders the shared meter, two sections, and omnibox tabs", async () => {
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 128, used_gb: 34 };
    s.local_models = [
      lm({
        id: "qwen3-vl-30b",
        label: "Qwen3-VL 30B",
        enabled: true,
        loaded: true,
        size_gb: 32,
        disk_gb: 32,
        kv_gb: 2,
      }),
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async () => new Response(JSON.stringify(s), { status: 200 })),
    );
    render(<LLMSettingsScreen />);

    // Both section toggles are present; the shared meter is visible without expanding.
    expect(await screen.findByRole("button", { name: /On-box LLMs/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Image models/i })).toBeInTheDocument();
    expect(screen.getByText("34 GB used")).toBeInTheDocument();

    // The LLM section (open by default) carries Resident / Available / Catalog tabs
    // (reversed order); Available is the active segment.
    expect(screen.getByRole("tab", { name: /Resident/i })).toBeInTheDocument();
    const available = screen.getByRole("tab", { name: /Available/i });
    expect(available).toBeInTheDocument();
    expect(available.className).toContain("seg-on");
    expect(screen.getByRole("tab", { name: /Catalog/i })).toBeInTheDocument();
  });

  it("filters by tab: Available / Resident (empty hint) / Catalog", async () => {
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 128, used_gb: 0 };
    s.local_models = [
      lm({ id: "qwen3-vl-30b", label: "Qwen3-VL 30B", enabled: true, size_gb: 32, disk_gb: 32 }),
      lm({ id: "gpt-oss-120b", label: "GPT-OSS 120B", size_gb: 59 }), // un-provisioned
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async () => new Response(JSON.stringify(s), { status: 200 })),
    );
    render(<LLMSettingsScreen />);
    await screen.findByRole("button", { name: /On-box LLMs/i });

    // Available (default): the enabled roster, not the un-provisioned model.
    expect(await screen.findByText("Qwen3-VL 30B")).toBeInTheDocument();
    expect(screen.queryByText("GPT-OSS 120B")).not.toBeInTheDocument();

    // Resident: nothing loaded → the tab's empty hint (which points at staging).
    fireEvent.click(screen.getByRole("tab", { name: /Resident/i }));
    expect(await screen.findByText(/Stage an available model to load one/i)).toBeInTheDocument();

    // Catalog: the full catalog (both models).
    fireEvent.click(screen.getByRole("tab", { name: /Catalog/i }));
    expect(await screen.findByText("GPT-OSS 120B")).toBeInTheDocument();
    expect(screen.getByText("Qwen3-VL 30B")).toBeInTheDocument();
  });

  it("uninstalls a provisioned model from the Catalog tab", async () => {
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 128, used_gb: 0 };
    s.local_models = [
      lm({ id: "qwen3-vl-30b", label: "Qwen3-VL 30B", enabled: true, size_gb: 32, disk_gb: 32 }),
    ];
    const calls: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        const path = String(input);
        const method = (init?.method ?? "GET").toUpperCase();
        if (path === "/api/settings/llm" && method === "GET")
          return new Response(JSON.stringify(s), { status: 200 });
        if (path.endsWith("/qwen3-vl-30b/uninstall") && method === "POST") {
          calls.push(path);
          const m0 = s.local_models[0];
          if (m0) m0.remove_queued = true;
          return new Response(JSON.stringify(s), { status: 200 });
        }
        // Uninstall applies through the same sync one-shot the Download action uses.
        if (path === "/api/ops/local-provision" && method === "POST") {
          calls.push(path);
          return new Response(JSON.stringify({ oneshot: "jbrain-provision-1" }), { status: 202 });
        }
        if (path === "/api/ops/local-provision/status")
          return new Response(JSON.stringify({ state: "running", exit_code: null, log_tail: "" }), {
            status: 200,
          });
        throw new Error(`unexpected fetch: ${method} ${path}`);
      }),
    );
    render(<LLMSettingsScreen />);
    await screen.findByRole("button", { name: /On-box LLMs/i });
    fireEvent.click(screen.getByRole("tab", { name: /Catalog/i }));

    // A provisioned model in Catalog offers a tap-to-confirm Uninstall (danger) button:
    // the first tap only arms it, a second tap confirms and queues the removal.
    fireEvent.click(await screen.findByRole("button", { name: "Uninstall" }));
    expect(calls).toEqual([]); // armed — nothing fired yet
    fireEvent.click(screen.getByRole("button", { name: /confirm/i }));
    await waitFor(() =>
      expect(calls).toContain("/api/settings/llm/local-models/qwen3-vl-30b/uninstall"),
    );
    // The row now reads "uninstalling".
    expect(await screen.findByText("uninstalling")).toBeInTheDocument();
  });

  it("offers Enable + Remove for a disabled-but-on-disk model in the Catalog tab", async () => {
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 128, used_gb: 0 };
    // On disk (disk_gb set) but NOT enabled — an orphaned alt dropped from the roster.
    s.local_models = [
      lm({
        id: "qwen3.6-27b",
        label: "Qwen3.6 27B",
        tiers: ["vision", "high"],
        size_gb: 28,
        disk_gb: 26,
      }),
    ];
    const calls: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        const path = String(input);
        const method = (init?.method ?? "GET").toUpperCase();
        if (path === "/api/settings/llm" && method === "GET")
          return new Response(JSON.stringify(s), { status: 200 });
        if (path.endsWith("/qwen3.6-27b/uninstall") && method === "POST") {
          calls.push(path);
          const m0 = s.local_models[0];
          if (m0) m0.remove_queued = true;
          return new Response(JSON.stringify(s), { status: 200 });
        }
        if (path === "/api/ops/local-provision" && method === "POST") {
          calls.push(path);
          return new Response(JSON.stringify({ oneshot: "jbrain-provision-1" }), { status: 202 });
        }
        if (path === "/api/ops/local-provision/status")
          return new Response(JSON.stringify({ state: "running", exit_code: null, log_tail: "" }), {
            status: 200,
          });
        throw new Error(`unexpected fetch: ${method} ${path}`);
      }),
    );
    render(<LLMSettingsScreen />);
    await screen.findByRole("button", { name: /On-box LLMs/i });
    fireEvent.click(screen.getByRole("tab", { name: /Catalog/i }));

    // On disk but disabled: Enable (re-add, no download) + a danger Remove — never a
    // plain Install, and the meta shows the on-disk size, not the ~estimate.
    expect(await screen.findByRole("button", { name: "Enable" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Install" })).not.toBeInTheDocument();
    expect(screen.getByText(/26 GB on disk/)).toBeInTheDocument();

    // Remove reclaims the orphaned weights — a tap-to-confirm danger button.
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    expect(calls).toEqual([]); // armed — nothing fired yet
    fireEvent.click(screen.getByRole("button", { name: /confirm/i }));
    await waitFor(() =>
      expect(calls).toContain("/api/settings/llm/local-models/qwen3.6-27b/uninstall"),
    );
    expect(await screen.findByText("uninstalling")).toBeInTheDocument();
  });

  it("does not offer Uninstall in the Available tab — Catalog only", async () => {
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 128, used_gb: 0 };
    s.local_models = [
      lm({ id: "qwen3-vl-30b", label: "Qwen3-VL 30B", enabled: true, size_gb: 32, disk_gb: 32 }),
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async () => new Response(JSON.stringify(s), { status: 200 })),
    );
    render(<LLMSettingsScreen />);
    // Available tab is the default; its row offers Stage (the load preview), not Uninstall.
    const row = (await screen.findByText("Qwen3-VL 30B")).closest(".llm-local-row") as HTMLElement;
    expect(within(row).queryByRole("button", { name: "Uninstall" })).not.toBeInTheDocument();
    expect(within(row).getByRole("button", { name: "Stage" })).toBeInTheDocument();
    // Uninstall lives in the Catalog tab.
    fireEvent.click(screen.getByRole("tab", { name: /Catalog/i }));
    expect(await screen.findByRole("button", { name: "Uninstall" })).toBeInTheDocument();
  });

  it("toggles a model available / unavailable from the Catalog tab", async () => {
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 128, used_gb: 0 };
    s.local_models = [
      lm({
        id: "qwen3-vl-30b",
        label: "Qwen3-VL 30B",
        enabled: true,
        available: true,
        size_gb: 32,
        disk_gb: 32,
      }),
    ];
    const calls: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        const path = String(input);
        const method = (init?.method ?? "GET").toUpperCase();
        if (path === "/api/settings/llm" && method === "GET")
          return new Response(JSON.stringify(s), { status: 200 });
        if (path.endsWith("/available") && method === "PUT") {
          calls.push(path);
          const on = (JSON.parse(String(init?.body)) as { available: boolean }).available;
          const m0 = s.local_models[0];
          if (m0) m0.available = on;
          return new Response(JSON.stringify(s), { status: 200 });
        }
        throw new Error(`unexpected fetch: ${method} ${path}`);
      }),
    );
    render(<LLMSettingsScreen />);
    await screen.findByRole("button", { name: /On-box LLMs/i });
    // Available tab (default): the model is in the roster.
    expect(await screen.findByText("Qwen3-VL 30B")).toBeInTheDocument();

    // Catalog tab → make it unavailable.
    fireEvent.click(screen.getByRole("tab", { name: /Catalog/i }));
    fireEvent.click(await screen.findByRole("button", { name: "Make unavailable" }));
    await waitFor(() => expect(calls).toHaveLength(1));

    // It drops out of the Available tab; the Catalog row now offers "Make available".
    fireEvent.click(screen.getByRole("tab", { name: /Available/i }));
    expect(screen.queryByText("Qwen3-VL 30B")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: /Catalog/i }));
    expect(await screen.findByRole("button", { name: "Make available" })).toBeInTheDocument();
  });

  it("arming Uninstall without a second tap does not queue a removal", async () => {
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 128, used_gb: 0 };
    s.local_models = [
      lm({ id: "qwen3-vl-30b", label: "Qwen3-VL 30B", enabled: true, size_gb: 32, disk_gb: 32 }),
    ];
    const calls: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        const path = String(input);
        const method = (init?.method ?? "GET").toUpperCase();
        if (path === "/api/settings/llm" && method === "GET")
          return new Response(JSON.stringify(s), { status: 200 });
        if (path.endsWith("/uninstall")) calls.push(`${method} ${path}`);
        return new Response(JSON.stringify(s), { status: 200 });
      }),
    );
    render(<LLMSettingsScreen />);
    await screen.findByRole("button", { name: /On-box LLMs/i });
    fireEvent.click(screen.getByRole("tab", { name: /Catalog/i }));

    // One tap only arms it (label flips to Confirm?); no request fires, the model stays.
    fireEvent.click(await screen.findByRole("button", { name: "Uninstall" }));
    expect(screen.getByRole("button", { name: /confirm/i })).toBeInTheDocument();
    await waitFor(() => expect(calls).toEqual([]));
  });

  it("cancels a queued uninstall via Keep (DELETE, no confirm)", async () => {
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 128, used_gb: 0 };
    s.local_models = [
      lm({
        id: "qwen3-vl-30b",
        label: "Qwen3-VL 30B",
        enabled: true,
        remove_queued: true,
        size_gb: 32,
        disk_gb: 32,
      }),
    ];
    const calls: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        const path = String(input);
        const method = (init?.method ?? "GET").toUpperCase();
        if (path === "/api/settings/llm" && method === "GET")
          return new Response(JSON.stringify(s), { status: 200 });
        if (path.endsWith("/qwen3-vl-30b/uninstall")) {
          calls.push(`${method} ${path}`);
          if (method === "DELETE") {
            const m0 = s.local_models[0];
            if (m0) m0.remove_queued = false;
          }
          return new Response(JSON.stringify(s), { status: 200 });
        }
        throw new Error(`unexpected fetch: ${method} ${path}`);
      }),
    );
    const confirm = vi.spyOn(window, "confirm");
    render(<LLMSettingsScreen />);
    await screen.findByRole("button", { name: /On-box LLMs/i });
    fireEvent.click(screen.getByRole("tab", { name: /Catalog/i }));

    // A queued removal swaps Uninstall → Keep; clicking it backs the removal out
    // with a DELETE and no confirm prompt.
    fireEvent.click(await screen.findByRole("button", { name: "Keep" }));
    await waitFor(() =>
      expect(calls).toContain("DELETE /api/settings/llm/local-models/qwen3-vl-30b/uninstall"),
    );
    expect(confirm).not.toHaveBeenCalled();
    expect(await screen.findByRole("button", { name: "Uninstall" })).toBeInTheDocument();
    confirm.mockRestore();
  });

  it("shows Install and Uninstall side-by-side in the Catalog tab", async () => {
    const s = initialSettings();
    s.local_hosting_enabled = true;
    s.host_memory = { total_gb: 128, used_gb: 0 };
    s.local_models = [
      lm({ id: "qwen3-vl-30b", label: "Qwen3-VL 30B", enabled: true, size_gb: 32, disk_gb: 32 }),
      lm({ id: "gpt-oss-120b", label: "GPT-OSS 120B", size_gb: 59 }), // un-provisioned
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async () => new Response(JSON.stringify(s), { status: 200 })),
    );
    render(<LLMSettingsScreen />);
    await screen.findByRole("button", { name: /On-box LLMs/i });
    fireEvent.click(screen.getByRole("tab", { name: /Catalog/i }));

    const provisioned = (await screen.findByText("Qwen3-VL 30B")).closest(
      ".llm-local-row",
    ) as HTMLElement;
    expect(within(provisioned).getByRole("button", { name: "Uninstall" })).toBeInTheDocument();
    const unprovisioned = screen.getByText("GPT-OSS 120B").closest(".llm-local-row") as HTMLElement;
    expect(within(unprovisioned).getByRole("button", { name: "Install" })).toBeInTheDocument();
  });

  it("lets a per-task override diverge from its tier", async () => {
    const { state } = stubLlmFetch();
    render(<LLMSettingsScreen />);
    const med = await group("Medium reasoning");

    // Expand the per-task overrides, then move one task off GLM-4.5V.
    fireEvent.click(within(med).getByRole("button", { name: /Per-task overrides/i }));
    const taskSelect = await within(med).findByLabelText(/Agent turn provider/i);
    fireEvent.change(taskSelect, { target: { value: "local" } });

    await waitFor(() =>
      expect(state.tasks.find((t) => t.id === "agent.turn")?.provider).toBe("local"),
    );
    // The siblings stay on GLM-4.5V — the tier control now reflects "mixed".
    expect(state.tasks.find((t) => t.id === "note.extract")?.provider).toBe("glm-4.5v");
    await waitFor(() =>
      expect(
        (within(med).getByLabelText(/Medium reasoning provider/i) as HTMLSelectElement).value,
      ).toBe("mixed"),
    );
  });

  it("AI usage drawer: expands to today/month/all-time and per-task spend, k/M + null cost", async () => {
    render(<LLMSettingsScreen />);
    fireEvent.click(await screen.findByRole("button", { name: /AI usage/i }));

    expect(await screen.findByText("41k in · 12k out · ~$0.08")).toBeInTheDocument();
    // The month line shows both in the collapsed-header summary and the row.
    expect(screen.getAllByText("1.2M in · 338k out · ~$2.41").length).toBeGreaterThan(0);
    // All-time: a lifetime total well beyond the month, formatted in millions.
    expect(screen.getByText("48.9M in · 12.6M out · ~$94.70")).toBeInTheDocument();
    expect(screen.getByText("note.extract")).toBeInTheDocument();
    expect(screen.getByText("982k in · 241k out · ~$1.83")).toBeInTheDocument();
    // vision.ocr has no price-table entry — tokens only, no guessed cost.
    expect(screen.getByText("2.4M in · 990 out")).toBeInTheDocument();
  });
});

describe("image detail floor", () => {
  it("offers the control only on a model with a projector", async () => {
    // A floor on a text-only entry is never read by llama.cpp, so the row must be ABSENT
    // rather than present-and-inert — a dead control in the drawer is a support question.
    const seed = initialSettings();
    seed.local_hosting_enabled = true;
    seed.local_models = [
      lm({
        id: "seer",
        label: "Seer",
        enabled: true,
        available: true,
        supports_vision: true,
        image_min_tokens: 1024,
        image_min_tokens_default: 1024,
      }),
      lm({ id: "reader", label: "Reader", enabled: true, available: true }),
    ];
    stubLlmFetch(seed);
    render(<LLMSettingsScreen />);
    await screen.findByText("Seer");
    expect(screen.queryAllByLabelText("image detail")).toHaveLength(1);
  });

  it("sends null for the catalog default so no redundant override is stored", async () => {
    const seed = initialSettings();
    seed.local_hosting_enabled = true;
    seed.local_models = [
      lm({
        id: "seer",
        label: "Seer",
        enabled: true,
        available: true,
        supports_vision: true,
        image_min_tokens: 2048,
        image_min_tokens_default: 1024,
      }),
    ];
    const { imageFloorPuts } = stubLlmFetch(seed);
    render(<LLMSettingsScreen />);
    const select = await screen.findByLabelText("image detail");
    fireEvent.change(select, { target: { value: "1024" } });
    await waitFor(() => expect(imageFloorPuts).toEqual([null]));
    fireEvent.change(select, { target: { value: "4096" } });
    await waitFor(() => expect(imageFloorPuts).toEqual([null, 4096]));
  });
});

describe("staging a model that can't load now", () => {
  afterEach(() => vi.unstubAllGlobals());

  const BLOCKED = "The local engine is switching — load it once the switch finishes";

  function engineSeed(): LlmSettings {
    const seed = initialSettings();
    seed.local_hosting_enabled = true;
    seed.host_memory = { total_gb: 128, used_gb: 10 };
    seed.local_models = [
      lm({ id: "gpt-oss-120b", label: "GPT-OSS 120B", enabled: true, size_gb: 63 }),
      lm({
        id: "qwen3.8-flash-next-gufo",
        label: "Qwen3.8 Flash-Next",
        enabled: true,
        size_gb: 107,
        engine: "gufo",
        loadable_now: false,
        blocked_reason: BLOCKED,
      }),
    ];
    return seed;
  }

  it("disables Stage on a model that can't load now and says why", async () => {
    stubLlmFetch(engineSeed());
    render(<LLMSettingsScreen />);
    const row = (await screen.findByText("Qwen3.8 Flash-Next")).closest(
      ".llm-local-row",
    ) as HTMLElement;
    const stage = within(row).getByRole("button", { name: "Stage" });
    expect(stage).toBeDisabled();
    expect(within(row).getByText(BLOCKED)).toBeInTheDocument();
    expect(stage).toHaveAttribute("aria-describedby", "why-qwen3.8-flash-next-gufo");
    expect(within(row).getByText("unavailable")).toBeInTheDocument();

    // The loadable model is untouched.
    const other = (await screen.findByText("GPT-OSS 120B")).closest(
      ".llm-local-row",
    ) as HTMLElement;
    expect(within(other).getByRole("button", { name: "Stage" })).toBeEnabled();
  });

  it("surfaces a load 409's detail under the row instead of failing silently", async () => {
    const seed = engineSeed();
    const conflict = "The local engine is switching — load it once the switch finishes";
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        const path = String(input);
        const method = (init?.method ?? "GET").toUpperCase();
        if (path === "/api/settings/llm" && method === "GET")
          return new Response(JSON.stringify(seed), { status: 200 });
        if (path.endsWith("/gpt-oss-120b/plan-load"))
          return new Response(
            JSON.stringify({
              model_id: "gpt-oss-120b",
              measured: true,
              already_resident: false,
              fits: true,
              over: false,
              over_box: false,
              victims: [],
              resident_gb: 0,
              projected_gb: 63,
              ceiling_gb: 100,
              total_gb: 128,
            }),
            { status: 200 },
          );
        if (path.endsWith("/gpt-oss-120b/load"))
          return new Response(JSON.stringify({ detail: conflict }), { status: 409 });
        return new Response("{}", { status: 404 });
      }),
    );
    render(<LLMSettingsScreen />);
    const row = (await screen.findByText("GPT-OSS 120B")).closest(".llm-local-row") as HTMLElement;
    fireEvent.click(within(row).getByRole("button", { name: "Stage" }));
    fireEvent.click(await within(row).findByRole("button", { name: "Load now" }));
    expect(await within(row).findByRole("alert")).toHaveTextContent(conflict);
  });

  it("surfaces a stage (plan-load) refusal too", async () => {
    const seed = engineSeed();
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        const path = String(input);
        const method = (init?.method ?? "GET").toUpperCase();
        if (path === "/api/settings/llm" && method === "GET")
          return new Response(JSON.stringify(seed), { status: 200 });
        if (path.endsWith("/plan-load"))
          return new Response(JSON.stringify({ detail: "local hosting is not enabled" }), {
            status: 409,
          });
        return new Response("{}", { status: 404 });
      }),
    );
    render(<LLMSettingsScreen />);
    const row = (await screen.findByText("GPT-OSS 120B")).closest(".llm-local-row") as HTMLElement;
    fireEvent.click(within(row).getByRole("button", { name: "Stage" }));
    expect(await within(row).findByRole("alert")).toHaveTextContent("local hosting is not enabled");
  });

  it("marks a remapped task pick with where it really runs", async () => {
    const seed = initialSettings();
    seed.tasks = seed.tasks.map((t) =>
      t.id === "agent.turn"
        ? {
            ...t,
            provider: "local",
            effective_spec: "local:qwen3.8-flash-next-gufo",
            remapped: true,
            remap_note: "→ Flash-Next (engine active)",
          }
        : t,
    );
    stubLlmFetch(seed);
    render(<LLMSettingsScreen />);
    // On the tier head, with the share of the tier it covers.
    expect(await screen.findByText(/→ Flash-Next \(engine active\) · 1 of/)).toBeInTheDocument();
    // And on the task's own row once the tier is expanded.
    const medium = screen.getByText("Medium reasoning").closest("section") as HTMLElement;
    fireEvent.click(within(medium).getByRole("button", { name: /Per-task overrides/ }));
    const member = within(medium).getByText("Agent turn").closest(".llm-member") as HTMLElement;
    expect(within(member).getByText("→ Flash-Next (engine active)")).toBeInTheDocument();
  });
});

describe("KV pool view (Gufo)", () => {
  afterEach(() => vi.unstubAllGlobals());

  const POOL = {
    n_ctx: 2097152,
    n_slots: 14,
    slots: [
      { slot: 0, role: "interactive", label: "jerv chat", cap: 1048576 },
      { slot: 1, role: "ingest", label: "Ingest and analysis", cap: 131072 },
      { slot: 2, role: "scheduled", label: "Scheduled tasks", cap: 1048576 },
      { slot: 3, role: "research", label: "Research and sub-agents", cap: 524288 },
      { slot: 4, role: "pet", label: "Kid pet", cap: 32768 },
    ],
  };

  function poolSeed(over: Partial<LocalModelInfo> = {}): LlmSettings {
    const seed = initialSettings();
    seed.local_hosting_enabled = true;
    seed.host_memory = { total_gb: 128, used_gb: 10 };
    seed.local_models = [
      lm({
        id: "qwen4-35b-a3b-q8e-gufo",
        label: "Qwen4 35B-A3B",
        enabled: true,
        loaded: true,
        size_gb: 55,
        disk_gb: 55,
        context_window: 1048576,
        max_context_window: 1048576,
        engine: "gufo",
        kv_pool: POOL,
        ...over,
      }),
    ];
    return seed;
  }

  async function poolRow(): Promise<HTMLElement> {
    return (await screen.findByText("Qwen4 35B-A3B")).closest(".llm-local-row") as HTMLElement;
  }

  async function openSheet(): Promise<HTMLElement> {
    fireEvent.click(within(await poolRow()).getByRole("button", { name: /View roles/ }));
    return screen.findByRole("dialog", { name: "KV pool" });
  }

  it("renders the quiet pool line, with no window or slot select", async () => {
    stubLlmFetch(poolSeed());
    render(<LLMSettingsScreen />);
    const row = await poolRow();
    expect(within(row).queryByLabelText("context window")).toBeNull();
    expect(within(row).queryByLabelText("slots")).toBeNull();
    expect(within(row).queryByLabelText("interactive slot")).toBeNull();
    expect(within(row).getByText("KV pool")).toBeInTheDocument();
    expect(within(row).getByText(/shared · 14 sessions/)).toBeInTheDocument();
    expect(row.querySelectorAll(".kvp-ticks i")).toHaveLength(14);
    const open = within(row).getByRole("button", { name: /View roles/ });
    expect(open).toHaveAttribute("aria-haspopup", "dialog");
    // Keep loaded is unchanged by the pool: it stays.
    expect(within(row).getByLabelText("keep loaded")).toBeInTheDocument();
  });

  it("opens a sheet listing each role with its cap, set by the engine", async () => {
    stubLlmFetch(poolSeed());
    render(<LLMSettingsScreen />);
    const sheet = await openSheet();
    expect(within(sheet).getAllByRole("button", { expanded: false })).toHaveLength(5);
    expect(within(sheet).getByText(/its 14 sessions float between these jobs/)).toBeInTheDocument();
    expect(within(sheet).getByText("jerv chat")).toBeInTheDocument();
    expect(within(sheet).getByText("interactive")).toBeInTheDocument();
    expect(within(sheet).getAllByText("1M")).toHaveLength(2);
    expect(within(sheet).getByText("512k")).toBeInTheDocument();
    expect(within(sheet).getByText("32k")).toBeInTheDocument();
    expect(within(sheet).getByText("set by the engine")).toBeInTheDocument();
    // Caps only: no in-use reading invented while the API has none.
    expect(within(sheet).getByText("Caps total")).toBeInTheDocument();
    expect(within(sheet).queryByText(/in use/i)).toBeNull();
    // 2.66M of caps over a 2M pool: Gufo reclaims idle sessions when it would overrun.
    expect(within(sheet).getByText(/come to 2\.66M, more than the 2M pool/)).toBeInTheDocument();
    expect(within(sheet).getByText(/reclaims idle sessions first/)).toBeInTheDocument();
    // Nothing in the sheet is editable, and no retired engine's slot wording remains.
    expect(within(sheet).queryByRole("combobox")).toBeNull();
    expect(
      within(sheet).queryByText(/warm in slot|chat slots that swap|engine is stopped/),
    ).toBeNull();

    fireEvent.click(within(sheet).getByRole("button", { name: "Done" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("expands a role to what it serves, and explains an unknown role plainly", async () => {
    stubLlmFetch(
      poolSeed({
        kv_pool: {
          ...POOL,
          slots: [...POOL.slots, { slot: 5, role: "archive", label: "Archive", cap: 65536 }],
        },
      }),
    );
    render(<LLMSettingsScreen />);
    const sheet = await openSheet();
    fireEvent.click(within(sheet).getByRole("button", { name: /jerv chat/ }));
    expect(within(sheet).getByText("Your chat turns and the omnibox.")).toBeInTheDocument();
    const pet = within(sheet).getByRole("button", { name: /Kid pet/ });
    fireEvent.click(pet);
    expect(pet).toHaveAttribute("aria-expanded", "true");
    expect(within(sheet).getByText("The kid pet.")).toBeInTheDocument();
    fireEvent.click(within(sheet).getByRole("button", { name: /Archive/ }));
    expect(within(sheet).getByText("Serves the archive role.")).toBeInTheDocument();
  });

  it("tolerates an older server's pool rows that carry slot-pinning fields", async () => {
    const legacy = POOL.slots.map((r) => ({ ...r, overflow: null, holds: "warm_prefix" }));
    stubLlmFetch(poolSeed({ kv_pool: { n_ctx: 2097152, slots: legacy as KvPoolSlot[] } }));
    render(<LLMSettingsScreen />);
    // No `n_slots`: the role rows are the only count it has.
    expect(within(await poolRow()).getByText(/shared · 5 sessions/)).toBeInTheDocument();
    const sheet = await openSheet();
    expect(sheet.querySelector(".kvp-hold")).toBeNull();
  });

  it("formats pool sizes in binary steps without a just-under-1M '1024k'", () => {
    expect(fmtTokens(1_048_576)).toBe("1M");
    expect(fmtTokens(1_409_024)).toBe("1.34M");
    expect(fmtTokens(262_144)).toBe("256k");
    expect(fmtTokens(1_048_500)).toBe("1M");
    expect(fmtTokens(1_048_000)).toBe("1023k");
    expect(fmtTokens(512)).toBe("512");
  });
});

describe("Gufo reasoning card (GUI gate B)", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  const FLASH = "local:qwen3.8-flash-next-gufo";

  function fxTask(
    id: string,
    tier: string | null,
    fallback: ReasoningEffort | null,
    applies: boolean,
    level: ReasoningEffort | null = null,
  ): EngineEffortTask {
    return {
      id,
      tier,
      level,
      fallback,
      fallback_source: "standard",
      effective: level ?? fallback,
      applies,
    };
  }

  const localPick = (id: string, label: string, active: boolean): LlmTask => ({
    id,
    label,
    provider: "gpt-oss-120b",
    reasoning_effort: "high",
    effective_spec: active ? FLASH : "local:gpt-oss-120b",
    remapped: active,
    remap_note: active ? "→ Gufo (engine active)" : null,
  });

  // Gufo serving: four local tasks remapped onto it, one stale off-menu pick left where it
  // is, and
  // Vision OCR already set to None. JPet's reply sits in the server's Low tier but in the tier
  // cards' synthesized Other group, as on a real box.
  function fxSeed(active = true): LlmSettings {
    const seed = initialSettings();
    seed.tasks = [
      localPick("fact.adjudicate", "Fact adjudicate", active),
      localPick("agent.turn", "Agent turn", active),
      {
        id: "intake.materialize",
        label: "Intake materialize",
        provider: "off-box:retired",
        reasoning_effort: "medium",
        effective_spec: "off-box:retired",
      },
      localPick("vision.ocr", "Vision OCR", active),
      localPick("pet.turn", "JPet — reply", active),
    ];
    seed.engine_efforts = {
      gufo: {
        label: "Gufo",
        model_label: "Qwen3.8 Flash-Next",
        active,
        levels: ["none", "low", "medium", "high"],
        tiers: [
          { id: "high", label: "High reasoning", level: null, default: "high" },
          { id: "medium", label: "Medium reasoning", level: null, default: null },
          { id: "low", label: "Low reasoning", level: null, default: "low" },
          { id: "vision", label: "Vision", level: null, default: null },
        ],
        tasks: [
          fxTask("fact.adjudicate", "high", "high", active),
          fxTask("agent.turn", "medium", "medium", active),
          fxTask("intake.materialize", "medium", null, false),
          fxTask("vision.ocr", "vision", null, active, "none"),
          fxTask("pet.turn", "low", "low", active),
        ],
      },
    };
    return seed;
  }

  function fxInfo(seed: LlmSettings): EngineEffortInfo {
    const info = seed.engine_efforts?.gufo;
    if (!info) throw new Error("no fixture");
    return info;
  }

  interface StubOpts {
    /** Refuse every write with this 422 detail. */
    refuse?: string;
    /** Writes answer only once this settles. */
    writeGate?: Promise<void>;
    /** When it returns a promise, a GET snapshots the state as it is NOW and answers with
     * that once the promise settles — a poll read that is out while a write lands. */
    getGate?: () => Promise<void> | null;
  }

  // Serves the seed and applies each engine-effort write the way the backend does (a task's
  // Default falls back to its tier's level when one is set), echoing the whole snapshot.
  function stubFx(seed: LlmSettings, opts: StubOpts = {}) {
    const writes: { method: string; path: string; body: unknown }[] = [];
    const info = seed.engine_efforts?.gufo;
    const ok = (body: unknown) =>
      new Response(typeof body === "string" ? body : JSON.stringify(body), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        const path = String(input);
        const method = (init?.method ?? "GET").toUpperCase();
        if (path === "/api/settings/llm" && method === "GET") {
          const gate = opts.getGate?.() ?? null;
          const now = JSON.stringify(seed);
          if (gate) await gate;
          return ok(now);
        }
        if (path === "/api/settings/llm/engine-replay/gufo" && info) {
          const body = JSON.parse(String(init?.body)) as { on: boolean };
          writes.push({ method, path, body });
          if (opts.refuse)
            return new Response(JSON.stringify({ detail: opts.refuse }), {
              status: 422,
              headers: { "Content-Type": "application/json" },
            });
          info.replay_reasoning = body.on;
          return ok(seed);
        }
        const m = path.match(/^\/api\/settings\/llm\/engine-effort\/gufo(?:\/(\w+)\/(.+))?$/);
        if (m && info) {
          const body = init?.body ? (JSON.parse(String(init.body)) as unknown) : null;
          writes.push({ method, path, body });
          if (opts.writeGate) await opts.writeGate;
          if (opts.refuse)
            return new Response(JSON.stringify({ detail: opts.refuse }), {
              status: 422,
              headers: { "Content-Type": "application/json" },
            });
          const [, scope, key] = m;
          const tiers: Record<string, ReasoningEffort | null> = {};
          const tasks: Record<string, ReasoningEffort | null> = {};
          if (scope === undefined) {
            const batch = body as { tiers?: typeof tiers; tasks?: typeof tasks };
            Object.assign(tiers, batch.tiers ?? {});
            Object.assign(tasks, batch.tasks ?? {});
          } else {
            const level = method === "DELETE" ? null : (body as { effort: ReasoningEffort }).effort;
            (scope === "tier" ? tiers : tasks)[decodeURIComponent(key ?? "")] = level;
          }
          for (const tier of info.tiers) if (tier.id in tiers) tier.level = tiers[tier.id] ?? null;
          for (const t of info.tasks) {
            if (t.id in tasks) t.level = tasks[t.id] ?? null;
            const tierLevel = info.tiers.find((x) => x.id === t.tier)?.level ?? null;
            if (tierLevel !== null) {
              t.fallback = tierLevel;
              t.fallback_source = "tier";
            }
            t.effective = t.level ?? t.fallback;
          }
          return ok(seed);
        }
        if (path === "/api/settings/image")
          return ok({ enabled: false, reachable: false, models: [], memory: null });
        if (path === "/api/ops/llm-usage") return ok(USAGE);
        return new Response("{}", { status: 404 });
      }),
    );
    return writes;
  }

  function deferred() {
    let release = () => {};
    const promise = new Promise<void>((resolve) => {
      release = resolve;
    });
    return { promise, release };
  }

  const card = () => screen.findByRole("region", { name: "Gufo reasoning" });
  const fxRow = (fx: HTMLElement, tier: string) =>
    fx.querySelector(`#fx-gufo-${tier}`) as HTMLElement;
  const selectedText = (el: HTMLElement) =>
    (el as HTMLSelectElement).selectedOptions[0]?.textContent ?? "";

  async function openTier(name: RegExp) {
    const fx = await card();
    fireEvent.click(within(fx).getByRole("button", { name }));
    return fx;
  }

  it("lists each tier and its tasks with what Default resolves to", async () => {
    stubFx(fxSeed());
    render(<LLMSettingsScreen />);
    const fx = await card();
    const head = within(fx).getByRole("button", { name: "Gufo reasoning In use" });
    expect(head).toHaveAttribute("aria-expanded", "true");
    expect(head).toHaveAccessibleDescription(/the model is fixed/);
    expect(selectedText(within(fx).getByLabelText("High reasoning on Gufo"))).toBe(
      "Default · High",
    );
    // One set level is counted, and the task row says it overrides its default.
    expect(within(fx).getByText("1 level set · everything else Default")).toBeInTheDocument();

    fireEvent.click(within(fx).getByRole("button", { name: /Medium reasoning/ }));
    const agent = within(fx).getByLabelText("Agent turn on Gufo");
    expect(selectedText(agent)).toBe("Default · Medium");
    expect(within(fx).getByText("Medium · from the routing pick")).toBeInTheDocument();

    fireEvent.click(within(fx).getByRole("button", { name: /^Vision/ }));
    expect(within(fx).getByLabelText("Vision OCR on Gufo")).toHaveValue("none");
    expect(within(fx).getByText("Set · None")).toBeInTheDocument();
    expect(within(fx).getByText(/default would be the model's own/)).toBeInTheDocument();

    // The server's tier decides the row: JPet is in Low here, and no Other row is left over.
    fireEvent.click(within(fx).getByRole("button", { name: /Low reasoning/ }));
    expect(within(fxRow(fx, "low")).getByLabelText("JPet — reply on Gufo")).toBeInTheDocument();
    expect(fxRow(fx, "other")).toBeNull();
  });

  it("names the model the engine serves, not the first catalog entry on it", async () => {
    const seed = fxSeed();
    seed.local_models = [
      ...seed.local_models,
      lm({ id: "qwen3.8-flash-next-gufo", label: "Qwen3.8 Flash-Next", engine: "gufo" }),
      lm({ id: "qwen4-35b-a3b-q8e-gufo", label: "Qwen4 35B-A3B", engine: "gufo" }),
    ];
    fxInfo(seed).model_label = "Qwen4 35B-A3B · Q8 engram · vision + reasoning (Gufo engine)";
    fxInfo(seed).replay_reasoning = true;
    fxInfo(seed).replay_supported = true;
    stubFx(seed);
    render(<LLMSettingsScreen />);
    const fx = await card();
    expect(fx).toHaveTextContent("every local task runs on Qwen4 35B-A3B Q8 engram —");
    expect(fx).toHaveTextContent(
      "Qwen4 35B-A3B Q8 engram sees its own reasoning from earlier steps.",
    );
    expect(fx).not.toHaveTextContent("Qwen3.8 Flash-Next");
  });

  it("says the engine's model when an older server names none", async () => {
    const seed = fxSeed();
    fxInfo(seed).model_label = undefined;
    fxInfo(seed).replay_reasoning = true;
    fxInfo(seed).replay_supported = true;
    stubFx(seed);
    render(<LLMSettingsScreen />);
    const fx = await card();
    expect(fx).toHaveTextContent("every local task runs on the engine's model");
    expect(fx).toHaveTextContent("The engine's model sees its own reasoning from earlier steps.");
  });

  it("turns Keep earlier thinking off and back on from the card", async () => {
    const seed = fxSeed();
    fxInfo(seed).replay_reasoning = true;
    fxInfo(seed).replay_supported = true;
    const writes = stubFx(seed);
    render(<LLMSettingsScreen />);
    const fx = await card();
    const toggle = within(fx).getByRole("switch", { name: "Keep earlier thinking" });
    expect(toggle).toHaveAttribute("aria-checked", "true");
    expect(within(fx).getByText(/sees its own reasoning from earlier steps/)).toBeInTheDocument();

    fireEvent.click(toggle);
    await waitFor(() => expect(toggle).toHaveAttribute("aria-checked", "false"));
    expect(within(fx).getByText(/without their thinking/)).toBeInTheDocument();
    fireEvent.click(toggle);
    await waitFor(() => expect(toggle).toHaveAttribute("aria-checked", "true"));
    expect(writes).toEqual([
      { method: "PUT", path: "/api/settings/llm/engine-replay/gufo", body: { on: false } },
      { method: "PUT", path: "/api/settings/llm/engine-replay/gufo", body: { on: true } },
    ]);
  });

  it("shows a refused replay write under the toggle and keeps it as it was", async () => {
    const seed = fxSeed();
    fxInfo(seed).replay_reasoning = true;
    fxInfo(seed).replay_supported = true;
    stubFx(seed, { refuse: "no levels for that engine" });
    render(<LLMSettingsScreen />);
    const fx = await card();
    const toggle = within(fx).getByRole("switch", { name: "Keep earlier thinking" });
    fireEvent.click(toggle);
    expect(await within(fx).findByText(/no levels for that engine/)).toBeInTheDocument();
    expect(toggle).toHaveAttribute("aria-checked", "true");
  });

  it("disables the toggle where the template can't take the replay", async () => {
    const seed = fxSeed();
    fxInfo(seed).replay_reasoning = true;
    fxInfo(seed).replay_supported = false;
    stubFx(seed);
    render(<LLMSettingsScreen />);
    const fx = await card();
    expect(within(fx).getByRole("switch", { name: "Keep earlier thinking" })).toBeDisabled();
    expect(within(fx).getByText(/so this changes nothing/)).toBeInTheDocument();
  });

  it("offers no replay toggle to an older server that sends none", async () => {
    stubFx(fxSeed());
    render(<LLMSettingsScreen />);
    const fx = await card();
    expect(within(fx).queryByRole("switch", { name: "Keep earlier thinking" })).toBeNull();
  });

  it("offers no level to a task whose pick names no on-box model", async () => {
    stubFx(fxSeed());
    render(<LLMSettingsScreen />);
    const fx = await openTier(/Medium reasoning/);
    expect(within(fx).queryByLabelText("Intake materialize on Gufo")).toBeNull();
    // The tier counts only the task that moves.
    expect(within(fxRow(fx, "medium")).getByText("1 task")).toBeInTheDocument();
  });

  it("names a mixed tier's Default per task, and a set tier's by its bucket", async () => {
    const seed = fxSeed();
    seed.tasks.push(localPick("wiki.ground", "Wiki grounding", true));
    fxInfo(seed).tasks.push(fxTask("wiki.ground", "high", "low", true));
    stubFx(seed);
    render(<LLMSettingsScreen />);
    const fx = await card();
    const high = within(fx).getByLabelText("High reasoning on Gufo");
    expect(selectedText(high)).toBe("Default · per task");
    fireEvent.change(high, { target: { value: "none" } });
    await waitFor(() => expect(high).toHaveValue("none"));
    expect(selectedText(high)).toBe("None");
    const defaultOption = within(high).getByRole("option", { name: /^Default/ });
    expect(defaultOption).toHaveTextContent("Default · High");
  });

  it("sets a task's level and re-renders from the returned snapshot", async () => {
    const writes = stubFx(fxSeed());
    render(<LLMSettingsScreen />);
    const fx = await openTier(/Medium reasoning/);
    fireEvent.change(within(fx).getByLabelText("Agent turn on Gufo"), {
      target: { value: "high" },
    });
    await waitFor(() => expect(within(fx).getByText("Set · High")).toBeInTheDocument());
    expect(writes).toEqual([
      {
        method: "PUT",
        path: "/api/settings/llm/engine-effort/gufo/task/agent.turn",
        body: { effort: "high" },
      },
    ]);
    expect(within(fx).getByLabelText("Agent turn on Gufo")).toHaveValue("high");
  });

  it("locks a row's select while its write is out", async () => {
    const gate = deferred();
    stubFx(fxSeed(), { writeGate: gate.promise });
    render(<LLMSettingsScreen />);
    const fx = await card();
    const high = within(fx).getByLabelText("High reasoning on Gufo");
    fireEvent.change(high, { target: { value: "low" } });
    await waitFor(() => expect(high).toBeDisabled());
    // Other rows stay usable.
    expect(within(fx).getByLabelText("Low reasoning on Gufo")).toBeEnabled();
    gate.release();
    await waitFor(() => expect(high).toBeEnabled());
    expect(high).toHaveValue("low");
  });

  it("takes only the levels from a write's snapshot, not the routing picks in it", async () => {
    const seed = fxSeed();
    stubFx(seed);
    render(<LLMSettingsScreen />);
    const fx = await openTier(/Medium reasoning/);
    // The server's copy of a pick moves on (as a routing edit still in flight would see it);
    // the engine write's echo must not drag the screen's picks along with it.
    seed.tasks = seed.tasks.map((t) => (t.id === "agent.turn" ? { ...t, label: "Renamed" } : t));
    fireEvent.change(within(fx).getByLabelText("High reasoning on Gufo"), {
      target: { value: "low" },
    });
    await waitFor(() =>
      expect(within(fx).getByLabelText("High reasoning on Gufo")).toHaveValue("low"),
    );
    expect(within(fx).getByLabelText("Agent turn on Gufo")).toBeInTheDocument();
    expect(screen.queryByText("Renamed")).toBeNull();
  });

  it("names what the model really runs at when no level is sent", async () => {
    const seed = fxSeed();
    fxInfo(seed).model_default = "high";
    stubFx(seed);
    render(<LLMSettingsScreen />);
    const fx = await openTier(/^Vision/);
    const ocr = within(fx).getByLabelText("Vision OCR on Gufo");
    expect(within(ocr).getByRole("option", { name: /^Default/ })).toHaveTextContent(
      "Default · High (model)",
    );
    expect(within(fx).getByText(/default would be High \(the model's own\)/)).toBeInTheDocument();
    // The tier's Default names it too, since its only task sends no level.
    expect(selectedText(within(fx).getByLabelText("Vision on Gufo"))).toBe(
      "Default · High (model)",
    );
    fireEvent.change(ocr, { target: { value: "default" } });
    expect(
      await within(fx).findByText("High · the model's own default — no level sent"),
    ).toBeInTheDocument();
    expect(selectedText(ocr)).toBe("Default · High (model)");
  });

  it("clears a task's level back to Default with a DELETE", async () => {
    const writes = stubFx(fxSeed());
    render(<LLMSettingsScreen />);
    const fx = await openTier(/^Vision/);
    fireEvent.change(within(fx).getByLabelText("Vision OCR on Gufo"), {
      target: { value: "default" },
    });
    await waitFor(() =>
      expect(within(fx).getByLabelText("Vision OCR on Gufo")).toHaveValue("default"),
    );
    expect(writes).toEqual([
      {
        method: "DELETE",
        path: "/api/settings/llm/engine-effort/gufo/task/vision.ocr",
        body: null,
      },
    ]);
    expect(within(fx).getByText("The model's own default — no level sent")).toBeInTheDocument();
    expect(selectedText(within(fx).getByLabelText("Vision OCR on Gufo"))).toBe(
      "Default · model's own",
    );
  });

  it("sets a tier's level, which its tasks' Default then follows", async () => {
    const writes = stubFx(fxSeed());
    render(<LLMSettingsScreen />);
    const fx = await openTier(/High reasoning/);
    fireEvent.change(within(fx).getByLabelText("High reasoning on Gufo"), {
      target: { value: "medium" },
    });
    await waitFor(() => expect(within(fx).getByText("Medium · from the tier")).toBeInTheDocument());
    expect(selectedText(within(fx).getByLabelText("Fact adjudicate on Gufo"))).toBe(
      "Default · Medium",
    );
    expect(writes[0]).toEqual({
      method: "PUT",
      path: "/api/settings/llm/engine-effort/gufo/tier/high",
      body: { effort: "medium" },
    });
    expect(within(fx).getByLabelText("High reasoning on Gufo")).toHaveValue("medium");
  });

  it("resets a tier's task overrides in one batch write", async () => {
    const seed = fxSeed();
    const info = fxInfo(seed);
    info.tiers = info.tiers.map((t) => (t.id === "vision" ? { ...t, level: "low" } : t));
    const writes = stubFx(seed);
    render(<LLMSettingsScreen />);
    const fx = await openTier(/^Vision/);
    fireEvent.click(within(fx).getByRole("button", { name: "Reset to tier" }));
    await waitFor(() =>
      expect(within(fx).getByLabelText("Vision OCR on Gufo")).toHaveValue("default"),
    );
    expect(writes).toEqual([
      {
        method: "PUT",
        path: "/api/settings/llm/engine-effort/gufo",
        body: { tasks: { "vision.ocr": null } },
      },
    ]);
  });

  it("starts collapsed, as next time it serves, while Gufo is down", async () => {
    stubFx(fxSeed(false));
    render(<LLMSettingsScreen />);
    const fx = await card();
    const head = within(fx).getByRole("button", {
      name: "Gufo reasoning Next time it serves",
    });
    expect(head).toHaveAttribute("aria-expanded", "false");
    expect(head).not.toHaveAttribute("aria-controls");
    expect(within(fx).queryByLabelText("High reasoning on Gufo")).toBeNull();
    fireEvent.click(head);
    expect(head).toHaveAttribute("aria-controls", "fx-gufo-body");
    expect(within(fx).getByText(/Gufo isn't serving/)).toBeInTheDocument();
    // The levels can be set ahead of a switch; the cloud task is still read off its route.
    fireEvent.click(within(fx).getByRole("button", { name: /Medium reasoning/ }));
    expect(within(fx).getByLabelText("Agent turn on Gufo")).toBeInTheDocument();
    expect(within(fx).queryByLabelText("Intake materialize on Gufo")).toBeNull();
  });

  it("reads a task with no route reported as local only when its pick is local", async () => {
    const seed = fxSeed(false);
    seed.tasks = seed.tasks.map(({ effective_spec: _, ...t }) => t);
    seed.local_models = [lm({ id: "gpt-oss-120b", label: "GPT-OSS 120B", enabled: true })];
    stubFx(seed);
    render(<LLMSettingsScreen />);
    const fx = await card();
    fireEvent.click(within(fx).getByRole("button", { name: /Gufo reasoning/ }));
    fireEvent.click(within(fx).getByRole("button", { name: /Medium reasoning/ }));
    expect(within(fx).getByLabelText("Agent turn on Gufo")).toBeInTheDocument();
    expect(within(fx).queryByLabelText("Intake materialize on Gufo")).toBeNull();
  });

  it("shows the server's refusal under the row", async () => {
    stubFx(fxSeed(), { refuse: "Gufo takes none, low, medium, high; not 'max'" });
    render(<LLMSettingsScreen />);
    const fx = await card();
    fireEvent.change(within(fx).getByLabelText("High reasoning on Gufo"), {
      target: { value: "high" },
    });
    expect(await within(fx).findByRole("alert")).toHaveTextContent(
      "Gufo takes none, low, medium, high; not 'max'",
    );
    expect(within(fx).getByLabelText("High reasoning on Gufo")).toHaveValue("default");
  });

  it("keeps a refused task's error in view by opening its tier", async () => {
    const gate = deferred();
    stubFx(fxSeed(), { refuse: "not now", writeGate: gate.promise });
    render(<LLMSettingsScreen />);
    const fx = await openTier(/Medium reasoning/);
    fireEvent.change(within(fx).getByLabelText("Agent turn on Gufo"), {
      target: { value: "low" },
    });
    // Folded away while the write is out, the tier opens again to show why it failed.
    fireEvent.click(within(fx).getByRole("button", { name: /Medium reasoning/ }));
    expect(within(fx).queryByLabelText("Agent turn on Gufo")).toBeNull();
    gate.release();
    expect(await within(fxRow(fx, "medium")).findByRole("alert")).toHaveTextContent("not now");
  });

  it("says the engine's model stays loaded when auto-restore is off", async () => {
    const seed = fxSeed(true);
    seed.local_hosting_enabled = true;
    seed.auto_restore = false;
    stubFx(seed);
    render(<LLMSettingsScreen />);
    expect(
      await screen.findByText(
        "off — the engine's model still stays loaded (the only model on its engine)",
      ),
    ).toBeInTheDocument();
  });

  it("hides the routing cards while Gufo serves", async () => {
    stubFx(fxSeed(true));
    render(<LLMSettingsScreen />);
    await card();
    expect(screen.queryAllByText("Per-task overrides")).toHaveLength(0);
  });

  it("shows the routing cards while Gufo is down", async () => {
    stubFx(fxSeed(false));
    render(<LLMSettingsScreen />);
    await card();
    expect((await screen.findAllByText("Per-task overrides")).length).toBeGreaterThan(0);
  });

  it("renders nothing for an older server that sends no engine levels", async () => {
    // Rebuilt without the key, so the JSON the screen reads has no engine_efforts at all.
    const { engine_efforts: _, ...seed } = fxSeed();
    stubFx(seed);
    render(<LLMSettingsScreen />);
    expect((await screen.findAllByText(/→ Gufo \(engine active\)/)).length).toBeGreaterThan(0);
    expect(screen.queryByRole("region", { name: "Gufo reasoning" })).toBeNull();
  });

  describe("code mode on Gufo", () => {
    // Code mode on, its two roles in the server's "code" tier, and Flash-Next installed so the
    // Code mode card can name the model it runs on.
    function codeSeed(active: boolean, enabled = true): LlmSettings {
      const seed = fxSeed(active);
      seed.local_models = [
        lm({ id: "qwen3.8-flash-next-gufo", label: "Qwen3.8 Flash-Next", engine: "gufo" }),
      ];
      seed.jcode = {
        enabled,
        model: "qwen3-coder-next",
        default: "qwen3-coder-next",
        planner: "gpt-oss-120b",
        planner_default: "gpt-oss-120b",
        planner_same: "same",
        options: [{ id: "qwen3-coder-next", label: "Qwen3-Coder-Next 80B" }],
      };
      const info = fxInfo(seed);
      info.tiers.push({ id: "code", label: "Code mode", level: null, default: null });
      info.tasks.push(
        {
          ...fxTask("jcode.executor", "code", null, active && enabled),
          label: "Code mode — executor",
        },
        {
          ...fxTask("jcode.planner", "code", null, active && enabled, "high"),
          label: "Code mode — planner",
        },
      );
      return seed;
    }

    it("gives code mode its own tier row with both roles, named by the server", async () => {
      stubFx(codeSeed(true));
      render(<LLMSettingsScreen />);
      const fx = await card();
      const row = fxRow(fx, "code");
      expect(row).not.toBeNull();
      expect(row).toHaveClass("llm-jcode");
      expect(within(row).getByText("2 tasks · 1 set")).toBeInTheDocument();
      fireEvent.click(within(row).getByRole("button", { name: /Code mode/ }));
      expect(within(row).getByLabelText("Code mode — executor on Gufo")).toHaveValue("default");
      expect(within(row).getByLabelText("Code mode — planner on Gufo")).toHaveValue("high");
      // No level forwards grok's own, so the row does not claim the model's default.
      expect(within(row).getByText("Grok's own level — none set here")).toBeInTheDocument();
      // The rows read in the server's order: the code tier after the others.
      const ids = Array.from(fx.querySelectorAll(".llm-fxt")).map((el) => el.id);
      expect(ids.at(-1)).toBe("fx-gufo-code");
    });

    it("sets a role's level through the task route", async () => {
      const writes = stubFx(codeSeed(true));
      render(<LLMSettingsScreen />);
      const fx = await openTier(/^Code mode/);
      fireEvent.change(within(fx).getByLabelText("Code mode — executor on Gufo"), {
        target: { value: "low" },
      });
      await waitFor(() =>
        expect(writes).toEqual([
          {
            method: "PUT",
            path: "/api/settings/llm/engine-effort/gufo/task/jcode.executor",
            body: { effort: "low" },
          },
        ]),
      );
    });

    it("replaces the Code mode picks with the model it runs on and a link to its levels", async () => {
      const scrolled = vi.fn();
      const original = Element.prototype.scrollIntoView;
      Element.prototype.scrollIntoView = scrolled;
      onTestFinished(() => {
        Element.prototype.scrollIntoView = original;
      });
      stubFx(codeSeed(true));
      render(<LLMSettingsScreen />);
      const codeCard = await screen.findByRole("region", { name: "Code mode model card" });
      expect(within(codeCard).queryByLabelText("Code mode executor model")).toBeNull();
      expect(within(codeCard).queryByLabelText("Code mode planner model")).toBeNull();
      expect(codeCard).toHaveTextContent(
        "Runs on Qwen3.8 Flash-Next while Gufo serves — set its reasoning in Gufo reasoning ↑",
      );
      // The card is collapsed by the owner; the link opens it and the Code mode row.
      const fx = await card();
      fireEvent.click(within(fx).getByRole("button", { name: "Gufo reasoning In use" }));
      expect(within(fx).queryByLabelText("Code mode — executor on Gufo")).toBeNull();
      fireEvent.click(
        within(codeCard).getByRole("button", { name: "Set code mode reasoning on Gufo" }),
      );
      expect(await within(fx).findByLabelText("Code mode — executor on Gufo")).toBeInTheDocument();
      await waitFor(() => expect(scrolled).toHaveBeenCalled());
      expect(fxRow(fx, "code")).toHaveClass("llm-fx-flash");
    });

    it("leaves the Code mode card's picks alone while Standard serves", async () => {
      stubFx(codeSeed(false));
      render(<LLMSettingsScreen />);
      const codeCard = await screen.findByRole("region", { name: "Code mode model card" });
      expect(within(codeCard).getByLabelText("Code mode executor model")).toBeInTheDocument();
      expect(within(codeCard).getByLabelText("Code mode planner model")).toBeInTheDocument();
      expect(codeCard).not.toHaveTextContent(/Runs on/);
      // Code mode always runs on-box, so its levels can be set ahead of a switch.
      const fx = await card();
      fireEvent.click(within(fx).getByRole("button", { name: /Gufo reasoning/ }));
      expect(fxRow(fx, "code")).not.toBeNull();
    });

    it("leaves the code tier out while code mode is off", async () => {
      stubFx(codeSeed(true, false));
      render(<LLMSettingsScreen />);
      const fx = await card();
      expect(fxRow(fx, "high")).not.toBeNull();
      expect(fxRow(fx, "code")).toBeNull();
      // Not called a cloud task either: it runs nowhere.
      expect(within(fx).queryByText(/Code mode — executor/)).toBeNull();
      expect(screen.queryByRole("region", { name: "Code mode model card" })).toBeNull();
    });
  });

  describe("live poll", () => {
    // The poll runs while hosting is on; only setInterval is faked, so fetches and waitFor
    // keep real promises and timeouts.
    function polledSeed(active: boolean): LlmSettings {
      const seed = fxSeed(active);
      seed.local_hosting_enabled = true;
      seed.host_memory = { total_gb: 128, used_gb: 10 };
      return seed;
    }
    const tick = () => act(() => vi.advanceTimersByTime(4000));

    it("flips the badge when an engine switch shows up in the poll", async () => {
      vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
      const seed = polledSeed(false);
      stubFx(seed);
      render(<LLMSettingsScreen />);
      const fx = await card();
      expect(within(fx).getByText("Next time it serves")).toBeInTheDocument();
      // The box switches: the next read carries the engine as active.
      const info = fxInfo(seed);
      info.active = true;
      info.tasks = info.tasks.map((t) => ({ ...t, applies: t.id !== "intake.materialize" }));
      tick();
      expect(await within(fx).findByText("In use")).toBeInTheDocument();
      expect(within(fx).getByLabelText("High reasoning on Gufo")).toBeInTheDocument();
    });

    it("merges levels changed elsewhere", async () => {
      vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
      const seed = polledSeed(true);
      stubFx(seed);
      render(<LLMSettingsScreen />);
      const fx = await card();
      fxInfo(seed).tiers[0] = { ...(fxInfo(seed).tiers[0] as EngineEffortTier), level: "low" };
      tick();
      await waitFor(() =>
        expect(within(fx).getByLabelText("High reasoning on Gufo")).toHaveValue("low"),
      );
    });

    it("drops a read that was out while a write landed", async () => {
      vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
      const seed = polledSeed(true);
      const write = deferred();
      const read = deferred();
      let holdReads = false;
      stubFx(seed, {
        writeGate: write.promise,
        getGate: () => (holdReads ? read.promise : null),
      });
      render(<LLMSettingsScreen />);
      const fx = await openTier(/Medium reasoning/);
      const agent = within(fx).getByLabelText("Agent turn on Gufo");
      fireEvent.change(agent, { target: { value: "high" } });
      await waitFor(() => expect(agent).toBeDisabled());
      // The poll reads the box BEFORE the write is applied there…
      holdReads = true;
      tick();
      // …the write lands…
      write.release();
      await waitFor(() => expect(agent).toHaveValue("high"));
      // …then the stale read answers, and must not put the old level back.
      read.release();
      await act(async () => {
        await read.promise;
      });
      await waitFor(() => expect(agent).toBeEnabled());
      expect(agent).toHaveValue("high");
      expect(within(fx).getByText("Set · High")).toBeInTheDocument();
    });
  });
});

describe("engineModelName", () => {
  it("drops the capability tail and keeps what tells builds apart", () => {
    expect(engineModelName("Qwen3.8 Flash-Next · vision + reasoning (Gufo engine)")).toBe(
      "Qwen3.8 Flash-Next",
    );
    expect(engineModelName("Qwen4 35B-A3B · Q8 engram · vision + reasoning (Gufo engine)")).toBe(
      "Qwen4 35B-A3B Q8 engram",
    );
    expect(engineModelName("Some Model")).toBe("Some Model");
  });
});
