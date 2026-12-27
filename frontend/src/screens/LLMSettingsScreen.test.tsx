import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
  DictationEngines,
  ImageSettings,
  KvPoolSlot,
  LlmSettings,
  LocalModelInfo,
} from "../api/client";
import { fmtTokens } from "../components/KvPoolSheet";
import { LLMSettingsScreen, engineModelName } from "./LLMSettingsScreen";
import { fmtTokens as fmtUsageTokens } from "./aiUsage";

// The Engine card embeds Ops → Engine's section, which has its own tests and its own reads;
// here it stands in as a marker. The served model comes from the engine store.
const engine = vi.hoisted(() => ({ gufoModel: null as string | null }));
vi.mock("../components/LocalEngineCard", () => ({
  LocalEngineSection: ({ compact }: { compact?: boolean }) => (
    <div data-testid="engine-section" data-compact={String(Boolean(compact))} />
  ),
}));
vi.mock("../engineState", () => ({
  useEngineSnapshot: () => ({
    state: engine.gufoModel === null ? null : { gufo_model: engine.gufoModel },
    error: null,
    lastOk: null,
    armed: null,
    dismissed: new Set(),
    focus: false,
  }),
}));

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
  };
}

const USAGE = {
  today: { input_tokens: 41_200, output_tokens: 12_400, cost_usd: 0.08 },
  month: { input_tokens: 1_240_000, output_tokens: 338_000, cost_usd: 2.41 },
  all_time: {
    input_tokens: 1_687_100_000,
    cached_tokens: 1_402_000_000,
    output_tokens: 33_100_000,
    cost_usd: 94.7,
  },
  by_task: [
    {
      task: "note.extract",
      input_tokens: 982_000,
      cached_tokens: 701_000,
      output_tokens: 241_000,
      cost_usd: 1.83,
    },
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
  const imageFloorPuts: (number | null)[] = [];
  const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
    const path = String(input);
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
    imageFloorPuts,
    state,
  };
}

beforeEach(() => {
  stubLlmFetch();
  engine.gufoModel = null;
});
afterEach(() => vi.unstubAllGlobals());

// The Models card's tab ("On the box" or "Catalog") and kind filter.
async function modelsTab(name: "On the box" | "Catalog"): Promise<HTMLElement> {
  const models = await screen.findByRole("region", { name: "Models" });
  fireEvent.click(within(models).getByRole("tab", { name: new RegExp(name) }));
  return models;
}

async function modelRow(name: string): Promise<HTMLElement> {
  return (await screen.findByText(name)).closest(".llm-model-row") as HTMLElement;
}

describe("LLMSettingsScreen", () => {
  it("leaves thinking, free memory and putting models back to Server settings", async () => {
    // Settings sweep W2: these are owner-wide, so they moved to Server settings → Engine &
    // models; the card keeps the engine, its Change and the pool.
    const seed = initialSettings();
    seed.local_hosting_enabled = true;
    seed.engine_efforts = {
      gufo: {
        label: "Gufo",
        model_label: "Qwen3.8 Flash-Next",
        active: true,
        levels: ["none", "low", "medium", "high"],
        model_default: "high",
        level: null,
        effective: "high",
        replay_reasoning: true,
        replay_supported: true,
      },
    };
    stubLlmFetch(seed);
    render(<LLMSettingsScreen />);
    const card = await screen.findByRole("region", { name: "Engine" });
    expect(within(card).getByTestId("engine-section")).toHaveAttribute("data-compact", "true");
    expect(within(card).queryByRole("combobox", { name: "Thinking" })).toBeNull();
    expect(within(card).queryByRole("switch", { name: "Keep earlier thinking" })).toBeNull();
    expect(screen.queryByRole("combobox", { name: "Keep free before a load" })).toBeNull();
    expect(screen.queryByRole("switch", { name: "Put models back after a turn" })).toBeNull();
    expect(card).toHaveTextContent("Server settings → Engine & models");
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
    await screen.findByRole("region", { name: "Models" });
    expect(screen.queryByText(/serving stale flags/)).not.toBeInTheDocument();
  });

  describe("Models card", () => {
    const QWEN4 = "qwen4-35b-a3b-q8e-gufo";
    // Two models on the box (the engine serves Qwen4) and one in the catalog only.
    function modelSeed(): LlmSettings {
      const s = initialSettings();
      s.local_hosting_enabled = true;
      s.host_memory = { total_gb: 128, used_gb: 0 };
      s.local_models = [
        lm({
          id: QWEN4,
          label: "Qwen4 35B-A3B · Q8 engram · vision + reasoning (Gufo engine)",
          enabled: true,
          size_gb: 55,
          disk_gb: 54.9,
          engine: "gufo",
        }),
        lm({
          id: "qwen3.8-flash-next-gufo",
          label: "Qwen3.8 Flash-Next · vision + reasoning (Gufo engine)",
          enabled: true,
          size_gb: 107,
          disk_gb: 107.1,
          engine: "gufo",
        }),
        lm({ id: "qwen3.6-27b", label: "Qwen3.6 27B", quant: "Q6_K", size_gb: 28 }),
      ];
      return s;
    }

    // Dictation's two engines, as the speech service reports them.
    const speech: DictationEngines = {
      active: "parakeet",
      engines: [
        {
          id: "parakeet",
          label: "Parakeet TDT v2 · after each pause",
          live: false,
          available: true,
          loaded: true,
          disk_gb: 0.65,
        },
        {
          id: "parakeet-unified",
          label: "Parakeet Unified · live words",
          live: true,
          available: true,
          loaded: false,
          disk_gb: 0.65,
        },
      ],
    };

    // Serves the seed and records every write; `handle` answers a write itself first.
    function stubModels(
      s: LlmSettings,
      handle: (method: string, path: string, body: unknown) => Response | null = () => null,
    ) {
      const calls: string[] = [];
      const ok = (o: unknown, status = 200) =>
        new Response(JSON.stringify(o), {
          status,
          headers: { "Content-Type": "application/json" },
        });
      vi.stubGlobal(
        "fetch",
        vi.fn<typeof fetch>(async (input, init) => {
          const path = String(input);
          const method = (init?.method ?? "GET").toUpperCase();
          if (path === "/api/settings/llm" && method === "GET") return ok(s);
          if (path === "/api/ops/llm-usage") return ok(USAGE);
          if (path === "/api/settings/image")
            return ok({ enabled: false, reachable: false, models: [], memory: null });
          if (path === "/api/ops/local-provision/status")
            return ok({ state: "running", exit_code: null, log_tail: "[local-llm] ↓" });
          if (path === "/api/dictate/engines") return ok(speech);
          calls.push(`${method} ${path}`);
          const body = init?.body ? (JSON.parse(String(init.body)) as unknown) : null;
          const answer = handle(method, path, body);
          if (answer) return answer;
          if (path === "/api/ops/local-provision") return ok({ oneshot: "p-1" }, 202);
          return ok(s);
        }),
      );
      return calls;
    }

    it("lists what is on the box, one switch each, with the served model locked", async () => {
      engine.gufoModel = QWEN4;
      stubModels(modelSeed());
      render(<LLMSettingsScreen />);
      const served = await modelRow("Qwen4 35B-A3B Q8 engram");
      expect(within(served).getByText("Serving")).toBeInTheDocument();
      expect(within(served).queryByRole("switch")).toBeNull();
      expect(within(served).getByText("text")).toBeInTheDocument();
      expect(within(served).getByText("Q8_0 · 54.9 GB")).toBeInTheDocument();
      const flash = await modelRow("Qwen3.8 Flash-Next");
      expect(within(flash).getByRole("switch", { name: /Flash-Next on/ })).toHaveAttribute(
        "aria-checked",
        "true",
      );
      // A model only in the catalog is not on the box.
      expect(screen.queryByText("Qwen3.6 27B")).toBeNull();
    });

    it("gives a served model that is switched off its switch back", async () => {
      engine.gufoModel = QWEN4;
      const s = modelSeed();
      const served = s.local_models[0];
      if (!served) throw new Error("no fixture");
      served.available = false;
      stubModels(s);
      render(<LLMSettingsScreen />);
      const row = await modelRow("Qwen4 35B-A3B Q8 engram");
      expect(within(row).queryByText("Serving")).toBeNull();
      expect(
        within(row).getByRole("switch", { name: /Qwen4 35B-A3B Q8 engram on/ }),
      ).toHaveAttribute("aria-checked", "false");
    });

    it("switches a model off, and shows the box's refusal under its row", async () => {
      engine.gufoModel = QWEN4;
      const s = modelSeed();
      let refuse = false;
      const calls = stubModels(s, (_method, path, body) => {
        if (!path.endsWith("/available")) return null;
        if (refuse)
          return new Response(JSON.stringify({ detail: "Flash-Next is what the engine serves" }), {
            status: 409,
            headers: { "Content-Type": "application/json" },
          });
        const m = s.local_models.find((x) => path.includes(`/${x.id}/`));
        if (m) m.available = (body as { available: boolean }).available;
        return null;
      });
      render(<LLMSettingsScreen />);
      const flash = await modelRow("Qwen3.8 Flash-Next");
      const toggle = within(flash).getByRole("switch", { name: /Flash-Next on/ });
      fireEvent.click(toggle);
      await waitFor(() => expect(toggle).toHaveAttribute("aria-checked", "false"));
      expect(calls).toEqual([
        "PUT /api/settings/llm/local-models/qwen3.8-flash-next-gufo/available",
      ]);
      expect(within(flash).getByText(/switched off/)).toBeInTheDocument();
      refuse = true;
      fireEvent.click(toggle);
      expect(await within(flash).findByRole("alert")).toHaveTextContent(
        "Flash-Next is what the engine serves",
      );
      expect(toggle).toHaveAttribute("aria-checked", "false");
    });

    it("downloads a catalog model in one tap, with no system update", async () => {
      const s = modelSeed();
      const calls = stubModels(s, (_method, path) => {
        const m = s.local_models.find((x) => x.id === "qwen3.6-27b");
        if (m && path.endsWith("/qwen3.6-27b/install")) m.queued = true;
        return null;
      });
      render(<LLMSettingsScreen />);
      const models = await modelsTab("Catalog");
      const row = await modelRow("Qwen3.6 27B");
      expect(within(row).getByText("Q6_K · ~28 GB · not on the box")).toBeInTheDocument();
      expect(within(models).queryByRole("button", { name: /Download now/ })).toBeNull();
      fireEvent.click(within(row).getByRole("button", { name: "Download" }));
      await waitFor(() =>
        expect(calls).toEqual([
          "POST /api/settings/llm/local-models/qwen3.6-27b/install",
          "POST /api/ops/local-provision",
        ]),
      );
      expect(await within(models).findByText(/1 to download · 28 GB/)).toBeInTheDocument();
      expect(within(row).getByRole("button", { name: "Cancel" })).toBeInTheDocument();
    });

    it("counts a linked download against only the files it fetches itself", async () => {
      const s = modelSeed();
      const linked = s.local_models[2];
      if (!linked) throw new Error("no fixture");
      Object.assign(linked, { size_gb: 54.86, own_size_gb: 11.57, queued: true, download_gb: 5.8 });
      stubModels(s);
      render(<LLMSettingsScreen />);
      await modelsTab("Catalog");
      const row = await modelRow("Qwen3.6 27B");
      expect(within(row).getByText(/downloading 50%/)).toBeInTheDocument();
    });

    it("removes a model only on a second tap, and never the one the engine serves", async () => {
      engine.gufoModel = QWEN4;
      const s = modelSeed();
      const calls = stubModels(s);
      render(<LLMSettingsScreen />);
      await modelsTab("Catalog");
      const served = await modelRow("Qwen4 35B-A3B Q8 engram");
      expect(within(served).getByText("Serving")).toBeInTheDocument();
      expect(within(served).queryByRole("button", { name: "Remove" })).toBeNull();
      const flash = await modelRow("Qwen3.8 Flash-Next");
      fireEvent.click(within(flash).getByRole("button", { name: "Remove" }));
      expect(calls).toEqual([]);
      fireEvent.click(within(flash).getByRole("button", { name: "Confirm remove" }));
      await waitFor(() =>
        expect(calls).toEqual([
          "POST /api/settings/llm/local-models/qwen3.8-flash-next-gufo/uninstall",
          "POST /api/ops/local-provision",
        ]),
      );
    });

    it("backs a queued remove out with Keep", async () => {
      const s = modelSeed();
      const flash = s.local_models[1];
      if (!flash) throw new Error("no fixture");
      flash.remove_queued = true;
      const calls = stubModels(s, (method) => {
        if (method === "DELETE") flash.remove_queued = false;
        return null;
      });
      render(<LLMSettingsScreen />);
      const models = await modelsTab("Catalog");
      const row = await modelRow("Qwen3.8 Flash-Next");
      expect(within(row).getByText(/removing on the next update/)).toBeInTheDocument();
      expect(within(models).getByText(/1 to remove/)).toBeInTheDocument();
      fireEvent.click(within(row).getByRole("button", { name: "Keep" }));
      await waitFor(() =>
        expect(calls).toEqual([
          "DELETE /api/settings/llm/local-models/qwen3.8-flash-next-gufo/uninstall",
        ]),
      );
      expect(await within(row).findByRole("button", { name: "Remove" })).toBeInTheDocument();
    });

    it("filters the list by kind", async () => {
      stubModels(modelSeed());
      render(<LLMSettingsScreen />);
      const models = await screen.findByRole("region", { name: "Models" });
      await modelRow("Qwen3.8 Flash-Next");
      fireEvent.click(within(models).getByRole("button", { name: "Image" }));
      expect(within(models).queryByText("Qwen3.8 Flash-Next")).toBeNull();
      expect(within(models).getByText("No models of this kind on the box.")).toBeInTheDocument();
      fireEvent.click(within(models).getByRole("button", { name: "Text" }));
      expect(within(models).getByText("Qwen3.8 Flash-Next")).toBeInTheDocument();
    });
  });

  describe("Speech rows", () => {
    function stubSpeech(start: DictationEngines, refuse = false) {
      let state = start;
      const puts: unknown[] = [];
      const ok = (o: unknown, status = 200) =>
        new Response(JSON.stringify(o), {
          status,
          headers: { "Content-Type": "application/json" },
        });
      vi.stubGlobal(
        "fetch",
        vi.fn<typeof fetch>(async (input, init) => {
          const path = String(input);
          const method = (init?.method ?? "GET").toUpperCase();
          if (path === "/api/settings/llm") return ok(initialSettings());
          if (path === "/api/ops/llm-usage") return ok(USAGE);
          if (path === "/api/settings/image")
            return ok({ enabled: false, reachable: false, models: [], memory: null });
          if (path === "/api/dictate/engines") return ok(state);
          if (path === "/api/dictate/engine" && method === "PUT") {
            const body = JSON.parse(String(init?.body)) as { id: DictationEngines["active"] };
            puts.push(body);
            if (refuse) return ok({ detail: "no" }, 500);
            state = { ...state, active: body.id };
            return ok(state);
          }
          throw new Error(`Unexpected fetch: ${method} ${path}`);
        }),
      );
      return puts;
    }

    const both = (unifiedBuilt = true): DictationEngines => ({
      active: "parakeet",
      engines: [
        {
          id: "parakeet",
          label: "Parakeet TDT v2 · after each pause",
          live: false,
          available: true,
          loaded: true,
          disk_gb: 0.65,
        },
        {
          id: "parakeet-unified",
          label: "Parakeet Unified · live words",
          live: true,
          available: unifiedBuilt,
          loaded: false,
          disk_gb: 0.65,
        },
      ],
    });

    async function speechRow(name: string) {
      const models = await screen.findByRole("region", { name: "Models" });
      fireEvent.click(within(models).getByRole("button", { name: "Speech" }));
      const label = await within(models).findByText(name);
      const row = label.closest(".llm-model-row");
      if (!(row instanceof HTMLElement)) throw new Error(`no row for ${name}`);
      return { models, row };
    }

    it("lists both engines under Speech, one in use, and switches with Use", async () => {
      const puts = stubSpeech(both());
      render(<LLMSettingsScreen />);
      const { models, row } = await speechRow("Parakeet Unified · live words");
      const batch = within(models).getByText("Parakeet TDT v2 · after each pause");
      expect(
        within(batch.closest(".llm-model-row") as HTMLElement).getByText("In use"),
      ).toBeTruthy();
      expect(within(row).getByText(/words while you talk/)).toBeInTheDocument();
      expect(within(models).queryByText("Qwen3-VL 30B")).toBeNull();
      fireEvent.click(within(row).getByRole("button", { name: /Use Parakeet Unified/ }));
      await waitFor(() => expect(within(row).getByText("In use")).toBeInTheDocument());
      expect(puts).toEqual([{ id: "parakeet-unified" }]);
      expect(
        within(batch.closest(".llm-model-row") as HTMLElement).getByRole("button"),
      ).toBeTruthy();
    });

    it("can't pick an engine the box hasn't built yet, and says how to get it", async () => {
      stubSpeech(both(false));
      render(<LLMSettingsScreen />);
      const { row } = await speechRow("Parakeet Unified · live words");
      expect(within(row).getByText(/Ops → Update/)).toBeInTheDocument();
      expect(within(row).getByRole("button", { name: /Use Parakeet Unified/ })).toBeDisabled();
    });

    it("says so under the row when the switch fails", async () => {
      stubSpeech(both(), true);
      render(<LLMSettingsScreen />);
      const { row } = await speechRow("Parakeet Unified · live words");
      fireEvent.click(within(row).getByRole("button", { name: /Use Parakeet Unified/ }));
      expect(await within(row).findByRole("alert")).toHaveTextContent("Couldn't switch");
    });

    it("shows the engines on the Catalog tab as built in, with nothing to do", async () => {
      stubSpeech(both());
      render(<LLMSettingsScreen />);
      const models = await screen.findByRole("region", { name: "Models" });
      fireEvent.click(within(models).getByRole("tab", { name: /Catalog/ }));
      const { row } = await speechRow("Parakeet Unified · live words");
      expect(within(row).getByText(/built in/)).toBeInTheDocument();
      expect(within(row).queryByRole("button")).toBeNull();
    });
  });

  it("surfaces the image service: its state, rows, and stop/free", async () => {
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

    // The Images and music card carries the service's state and its controls.
    const section = (await screen.findByText("Image · ComfyUI")).closest(
      ".onbox-svc",
    ) as HTMLElement;
    expect(within(section).getByText("running")).toBeInTheDocument();
    // On the box lists the installed image model, not the one that is only in the catalog.
    expect(await screen.findByText("FLUX.2 [klein] 4B · generate")).toBeInTheDocument();
    expect(screen.queryByText("FLUX.2 [klein] 4B · edit")).toBeNull();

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
    // On the box, generate and edit each have a switch.
    expect(await modelRow("FLUX.2 klein 4B · generate")).toBeInTheDocument();
    expect(await modelRow("FLUX.2 klein 4B · edit")).toBeInTheDocument();
    // The catalog shows the pair as one row, whose Remove takes both.
    await modelsTab("Catalog");
    expect(screen.queryByText("FLUX.2 klein 4B · edit")).toBeNull();
    const pair = await modelRow("FLUX.2 klein 4B");
    expect(within(pair).getByText(/and edit's with it/)).toBeInTheDocument();
    await waitFor(() => within(pair).getByRole("button", { name: "Remove" }));
    fireEvent.click(within(pair).getByRole("button", { name: "Remove" }));
    fireEvent.click(within(pair).getByRole("button", { name: "Confirm remove" }));
    await waitFor(() =>
      expect(posts).toEqual(["/api/settings/image/models/flux2-klein-4b/remove"]),
    );
    await waitFor(() =>
      expect(within(pair).getByRole("button", { name: "Removing…" })).toBeDisabled(),
    );
    // Back on the box, the edit keeps its own switch.
    await modelsTab("On the box");
    const edit = await modelRow("FLUX.2 klein 4B · edit");
    expect(within(edit).getByRole("switch")).toBeInTheDocument();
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
    await screen.findByRole("region", { name: "Images and music" });
    await modelsTab("Catalog");
    const gen = await modelRow("FLUX.2 klein 4B · generate");
    expect(within(gen).getByText(/not on the box/)).toBeInTheDocument();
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
    await screen.findByRole("region", { name: "Images and music" });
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
    await screen.findByRole("region", { name: "Images and music" });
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
    await screen.findByRole("region", { name: "Images and music" });
    await modelsTab("Catalog");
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
    expect(await within(yueRow()).findByRole("button", { name: "Download" })).toBeInTheDocument();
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
    await screen.findByRole("region", { name: "Images and music" });
    const toggle = await screen.findByRole("switch", { name: /^Use ACE-Step 1.5/ });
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
    await screen.findByRole("region", { name: "Images and music" });
    await modelsTab("Catalog");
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
    await screen.findByRole("region", { name: "Images and music" });
    await modelsTab("Catalog");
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
      await screen.findByRole("region", { name: "Images and music" });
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
    await screen.findByRole("region", { name: "Images and music" });
    fireEvent.click(await screen.findByRole("button", { name: "Download image model" }));
    expect(await screen.findByText(/another one-shot is running\. Try again/)).toBeInTheDocument();
  });

  it("AI usage drawer: expands to today/month/all-time and per-task spend, k/M + null cost", async () => {
    render(<LLMSettingsScreen />);
    fireEvent.click(await screen.findByRole("button", { name: /AI usage/i }));

    expect(await screen.findByText("41k in · 12k out · ~$0.08")).toBeInTheDocument();
    // The month line shows both in the collapsed-header summary and the row.
    expect(screen.getAllByText("1.2M in · 338k out · ~$2.41").length).toBeGreaterThan(0);
    // All-time: a lifetime total past a billion reads in B, with the cache's share of it.
    expect(screen.getByText("1.69B in · 1.4B cached · 33.1M out · ~$94.70")).toBeInTheDocument();
    expect(screen.getByText("note.extract")).toBeInTheDocument();
    expect(screen.getByText("982k in · 701k cached · 241k out · ~$1.83")).toBeInTheDocument();
    // vision.ocr has no price-table entry — tokens only, no guessed cost.
    expect(screen.getByText("2.4M in · 990 out")).toBeInTheDocument();
  });
});

describe("AI usage token counts", () => {
  it("formats k, M and B, trimming trailing zeros", () => {
    expect(fmtUsageTokens(950)).toBe("950");
    expect(fmtUsageTokens(41_200)).toBe("41k");
    expect(fmtUsageTokens(874_700_000)).toBe("874.7M");
    expect(fmtUsageTokens(1_687_100_000)).toBe("1.69B");
    expect(fmtUsageTokens(1_500_000_000)).toBe("1.5B");
    expect(fmtUsageTokens(2_000_000_000)).toBe("2B");
    // A count that would round up to 1000 of its tier reads in the next one.
    expect(fmtUsageTokens(999_499)).toBe("999k");
    expect(fmtUsageTokens(999_500)).toBe("1M");
    expect(fmtUsageTokens(999_949_999)).toBe("999.9M");
    expect(fmtUsageTokens(999_950_000)).toBe("1B");
    expect(fmtUsageTokens(999_999_999)).toBe("1B");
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

  // The Engine card shows the pool of the model the engine serves.
  function poolSeed(over: Partial<LocalModelInfo> = {}): LlmSettings {
    engine.gufoModel = "qwen4-35b-a3b-q8e-gufo";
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
    const card = await screen.findByRole("region", { name: "Engine" });
    return (await within(card).findByText("KV pool")).closest(".llm-card-pool") as HTMLElement;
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

  it("shows no pool while the engine serves another model", async () => {
    const seed = poolSeed();
    engine.gufoModel = "qwen3.8-flash-next-gufo";
    stubLlmFetch(seed);
    render(<LLMSettingsScreen />);
    const card = await screen.findByRole("region", { name: "Engine" });
    expect(within(card).getByTestId("engine-section")).toHaveAttribute("data-compact", "true");
    expect(within(card).queryByText("KV pool")).toBeNull();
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
