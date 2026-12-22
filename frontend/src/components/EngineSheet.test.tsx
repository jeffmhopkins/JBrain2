import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EngineState, FlashModel } from "../api/client";
import { resetEngineStore, setEngineNavigator, setEngineState } from "../engineState";
import { LocalEngineSection } from "./LocalEngineCard";
import { Q8E, engineState, switchStatus } from "./engineFixtures";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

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
const GUFO: FlashModel = {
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

const installed = { standard: true, "flash-next": true, gufo: true };
const services: EngineState["services"] = {
  standard: { service: "local-llm", state: "exited" },
  "flash-next": { service: "flash-next", state: "running" },
  gufo: { service: "gufo", state: "exited" },
};

const pooledServing = (over: Partial<EngineState> = {}) =>
  engineState({
    desired: "flash-next",
    effective: "flash-next",
    running: ["flash-next"],
    services,
    installed,
    flash_model: Q8E.id,
    flash_models: [Q8E],
    gufo_models: [GUFO],
    ...over,
  });

const gufoServing = (over: Partial<EngineState> = {}) =>
  pooledServing({
    desired: "gufo",
    effective: "gufo",
    running: ["gufo"],
    services: { ...services, "flash-next": { service: "flash-next", state: "exited" } },
    ...over,
  });

/** GET serves `state`; a PUT is recorded, then answered by `putReply` (200 by default). */
function stub(initial: EngineState) {
  const calls = {
    state: initial,
    posts: [] as unknown[],
    puts: [] as { path: string; body: unknown }[],
    putReply: (_path: string): Response | Promise<Response> => json({}),
  };
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (path === "/api/settings/llm/engine" && method === "GET") return json(calls.state);
      if (path === "/api/settings/llm/engine" && method === "POST") {
        calls.posts.push(JSON.parse(String(init?.body)));
        return json(switchStatus({ stage: "draining", target: "gufo" }), 202);
      }
      if (method === "PUT" && path.startsWith("/api/settings/llm/local-models/")) {
        calls.puts.push({ path, body: JSON.parse(String(init?.body)) });
        return calls.putReply(path);
      }
      return json({ detail: "not found" }, 404);
    }),
  );
  return calls;
}

const kvPath = `/api/settings/llm/local-models/${encodeURIComponent(GUFO.id)}/kv-type`;
const poolPath = `/api/settings/llm/local-models/${encodeURIComponent(GUFO.id)}/context-window`;

async function openSheet() {
  fireEvent.click(await screen.findByRole("button", { name: "Change" }));
  return screen.findByRole("dialog");
}

beforeEach(() => resetEngineStore());
afterEach(() => {
  resetEngineStore();
  vi.unstubAllGlobals();
});

describe("the three-engine Sheet", () => {
  it("names the serving engine with its model and pool on the Engine row", async () => {
    stub(gufoServing());
    render(<LocalEngineSection />);
    expect(await screen.findByText("Gufo · Qwen4 35B-A3B · 2M · q8_0")).toBeInTheDocument();
    expect(screen.getByText(/14 sessions/)).toBeInTheDocument();
  });

  it("lists the three engines, the serving one marked, each with what it loads", async () => {
    stub(pooledServing());
    render(<LocalEngineSection />);
    const sheet = await openSheet();
    const radios = within(sheet).getAllByRole("radio", { name: /^(Standard|Pooled|Gufo)/ });
    expect(radios.map((r) => r.closest("label")?.querySelector("b")?.textContent)).toEqual([
      "Standard",
      "Pooled",
      "Gufo",
    ]);
    const pooled = within(sheet).getByRole("radio", { name: /^Pooled/ });
    expect(pooled).toBeChecked();
    expect(pooled.closest("label")).toHaveTextContent("serving");
    expect(within(sheet).getByRole("radio", { name: /^Gufo/ }).closest("label")).toHaveTextContent(
      "52.7 GB at 2M · q8_0",
    );
    for (const r of radios) expect(r).toBeEnabled();
  });

  it("disables a not-installed engine and points at On-box models", async () => {
    stub(pooledServing({ installed: { ...installed, gufo: false } }));
    const models = vi.fn();
    render(<LocalEngineSection />);
    setEngineNavigator({ ops: () => {}, models });
    const sheet = await openSheet();
    const gufo = within(sheet).getByRole("radio", { name: /^Gufo/ });
    expect(gufo).toBeDisabled();
    expect(gufo.closest("label")).toHaveTextContent("not installed");
    fireEvent.click(within(sheet).getByRole("button", { name: "Install in On-box models" }));
    expect(models).toHaveBeenCalledOnce();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("reveals Gufo's pool and K/V choice with its memory when picked", async () => {
    stub(pooledServing());
    render(<LocalEngineSection />);
    const sheet = await openSheet();
    expect(within(sheet).queryByRole("group", { name: "Gufo K/V cache" })).toBeNull();
    fireEvent.click(within(sheet).getByRole("radio", { name: /^Gufo/ }));
    const kv = within(sheet).getByRole("group", { name: "Gufo K/V cache" });
    // The default first, whatever the server's order.
    expect(
      within(kv)
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual(["q8_0 · default", "f16"]);
    expect(within(kv).getByRole("button", { name: /q8_0/ })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(sheet).toHaveTextContent("Loads 52.7 GB of 120 GB GTT");
    expect(sheet).toHaveTextContent("f16 would be 73.3 GB at 2M.");

    fireEvent.click(within(kv).getByRole("button", { name: "f16" }));
    expect(within(kv).getByRole("button", { name: "f16" })).toHaveAttribute("aria-pressed", "true");
    expect(sheet).toHaveTextContent("Loads 73.3 GB of 120 GB GTT");
    const pool = within(sheet).getByRole("group", { name: "Gufo pool" });
    fireEvent.click(within(pool).getByRole("button", { name: "1.5M" }));
    expect(sheet).toHaveTextContent("Loads 61.9 GB of 120 GB GTT");
    expect(sheet).toHaveTextContent("q8_0 would be 46.5 GB at 1.5M.");
    expect(within(sheet).getByRole("img", { name: "61.9 of 121 GB" })).toBeInTheDocument();
  });

  it("offers the q8 types that share q8_0's size, and names only a size a switch changes", async () => {
    const q8 = ["q8_0", "q8_fit", "q8_mix", "q8_mix_fit"];
    const variants: FlashModel = {
      ...GUFO,
      kv_types: ["f16", ...q8],
      load_choices: PRICES.flatMap(([pool_cells, kv_type, load_gb]) =>
        (kv_type === "q8_0" ? q8 : [kv_type]).map((t) => ({ pool_cells, kv_type: t, load_gb })),
      ),
    };
    stub(pooledServing({ gufo_models: [variants] }));
    render(<LocalEngineSection />);
    const sheet = await openSheet();
    fireEvent.click(within(sheet).getByRole("radio", { name: /^Gufo/ }));
    const kv = within(sheet).getByRole("group", { name: "Gufo K/V cache" });
    expect(
      within(kv)
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual(["q8_0 · default", "f16", "q8_fit", "q8_mix", "q8_mix_fit"]);
    expect(sheet).toHaveTextContent("f16 would be 73.3 GB at 2M.");
    expect(sheet).not.toHaveTextContent("q8_mix would be");
    expect(sheet).toHaveTextContent("q8_0's size with finer rounding, on trial.");

    fireEvent.click(within(kv).getByRole("button", { name: "q8_mix" }));
    expect(within(kv).getByRole("button", { name: "q8_mix" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(sheet).toHaveTextContent("Loads 52.7 GB of 120 GB GTT");
    fireEvent.click(within(kv).getByRole("button", { name: "f16" }));
    expect(sheet).toHaveTextContent("q8_0, q8_fit, q8_mix, q8_mix_fit would be 52.7 GB at 2M.");
  });

  it("arms the switch confirm for another engine, and saves its idle settings directly", async () => {
    const calls = stub(pooledServing());
    render(<LocalEngineSection />);
    const sheet = await openSheet();
    fireEvent.click(within(sheet).getByRole("radio", { name: /^Gufo/ }));
    fireEvent.click(within(sheet).getByRole("button", { name: "f16" }));
    fireEvent.click(within(sheet).getByRole("button", { name: "Continue" }));

    // Gufo is not serving, so its K/V is saved straight away, with a note.
    expect(
      await screen.findByText("Gufo's K/V is set to f16; it applies when Gufo next starts."),
    ).toBeInTheDocument();
    expect(calls.puts).toEqual([{ path: kvPath, body: { kv_type: "f16" } }]);
    const confirm = await screen.findByRole("region", { name: "Confirm engine change" });
    expect(within(confirm).getByText("Switch to Gufo?")).toBeInTheDocument();
    expect(confirm).toHaveTextContent("2M pool and f16 K/V (73.3 GB)");
    expect(confirm).toHaveTextContent("Qwen4 35B-A3B Q8 engram comes back by itself");
    expect(calls.posts).toEqual([]);
    fireEvent.click(within(confirm).getByRole("button", { name: "Switch" }));
    await vi.waitFor(() => expect(calls.posts).toEqual([{ engine: "gufo", force: false }]));
  });

  it("keeps a guarded Gufo switch disabled until the tick, then forces it", async () => {
    const calls = stub(pooledServing({ guard: "a workflow run is executing" }));
    render(<LocalEngineSection />);
    const sheet = await openSheet();
    fireEvent.click(within(sheet).getByRole("radio", { name: /^Gufo/ }));
    fireEvent.click(within(sheet).getByRole("button", { name: "Continue" }));
    const confirm = await screen.findByRole("region", { name: "Confirm engine change" });
    expect(confirm).toHaveTextContent("Not now: a workflow run is executing");
    const go = within(confirm).getByRole("button", { name: "Switch anyway" });
    expect(go).toBeDisabled();
    fireEvent.click(go);
    expect(calls.posts).toEqual([]);
    fireEvent.click(
      within(confirm).getByRole("checkbox", { name: "I understand — nightly jobs may fail" }),
    );
    expect(go).toBeEnabled();
    fireEvent.click(go);
    await vi.waitFor(() => expect(calls.posts).toEqual([{ engine: "gufo", force: true }]));
    // Nothing was set on Gufo: the pick kept its settings.
    expect(calls.puts).toEqual([]);
  });

  it("changes Gufo's K/V while it serves only through the confirm, which says it unloads", async () => {
    const calls = stub(gufoServing());
    render(<LocalEngineSection />);
    const sheet = await openSheet();
    expect(within(sheet).getByRole("button", { name: "Nothing changed" })).toBeDisabled();
    expect(sheet).toHaveTextContent("Changing any of these unloads Gufo now.");
    fireEvent.click(within(sheet).getByRole("button", { name: "f16" }));
    fireEvent.click(within(sheet).getByRole("button", { name: "Continue" }));

    const confirm = await screen.findByRole("region", { name: "Confirm engine change" });
    expect(within(confirm).getByText("Change Gufo's K/V to f16?")).toBeInTheDocument();
    expect(confirm).toHaveTextContent("unloads now");
    expect(confirm).toHaveTextContent("reloads on its next call");
    expect(confirm).toHaveTextContent("Memory goes from 52.7 GB to 73.3 GB");
    expect(calls.puts).toEqual([]); // nothing sent from the Sheet
    fireEvent.click(within(confirm).getByRole("button", { name: "Change it" }));
    expect(
      await screen.findByText("Gufo was unloaded and reloads at 2M · f16 on its next call."),
    ).toBeInTheDocument();
    expect(calls.puts).toEqual([{ path: kvPath, body: { kv_type: "f16" } }]);
    expect(calls.posts).toEqual([]);
  });

  it("sizes the memory for chat checkpoints from a dropdown, through the confirm", async () => {
    const choices = [
      { gb: 0, tokens: { q8_0: 0, f16: 0 } },
      { gb: 5, tokens: { q8_0: 350_000, f16: 200000 } },
      { gb: 10, tokens: { q8_0: 700_000, f16: 400000 } },
      { gb: 16, tokens: { q8_0: 1_150_000, f16: 650000 } },
    ];
    const model: FlashModel = { ...GUFO, cache_ram_gb: 10, cache_ram_choices: choices };
    const calls = stub(gufoServing({ gufo_models: [model] }));
    render(<LocalEngineSection />);
    const sheet = await openSheet();
    const pick = within(sheet).getByRole("combobox", { name: "Memory for chat checkpoints" });
    expect(pick).toHaveValue("10");
    expect(
      within(pick)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["Off", "5 GB · chats to 350K", "10 GB · chats to 700K", "16 GB · chats to 1.15M"]);
    // The lengths follow the picked K/V type, whose rows are what a checkpoint holds.
    fireEvent.click(within(sheet).getByRole("button", { name: "f16" }));
    expect(within(pick).getByText("10 GB · chats to 400K")).toBeInTheDocument();
    fireEvent.click(within(sheet).getByRole("button", { name: /^q8_0/ }));
    fireEvent.change(pick, { target: { value: "5" } });
    fireEvent.click(within(sheet).getByRole("button", { name: "Continue" }));
    const confirm = await screen.findByRole("region", { name: "Confirm engine change" });
    expect(within(confirm).getByText("Set chat checkpoints to 5 GB?")).toBeInTheDocument();
    expect(confirm).toHaveTextContent("unloads now");
    expect(confirm).toHaveTextContent("Memory goes from 62.7 GB to 57.7 GB.");
    expect(calls.puts).toEqual([]);
    fireEvent.click(within(confirm).getByRole("button", { name: "Change it" }));
    await vi.waitFor(() =>
      expect(calls.puts).toEqual([
        { path: kvPath.replace("kv-type", "cache-ram"), body: { gb: 5 } },
      ]),
    );
  });

  it("counts the checkpoints in the box's memory, not in GTT", async () => {
    const choices = [0, 10, 16].map((gb) => ({
      gb,
      tokens: { q8_0: gb * 70_000 },
      host_gb: gb || 0.5,
    }));
    const model: FlashModel = { ...GUFO, cache_ram_gb: 10, cache_ram_choices: choices };
    const state = gufoServing({ gufo_models: [model] });
    stub({ ...state, memory: { ...state.memory, gtt_total_gb: 105, host_total_gb: 121 } });
    render(<LocalEngineSection />);
    const sheet = await openSheet();
    const pick = within(sheet).getByRole("combobox", { name: "Memory for chat checkpoints" });
    for (const [gb, line, bar] of [
      ["16", "With 16 GB of checkpoints, 68.7 GB of the box's 121 GB · 52.3 GB left", "68.7"],
      ["0", "Takes 53.2 GB of the box's 121 GB · 67.8 GB left", "53.2"],
    ] as const) {
      fireEvent.change(pick, { target: { value: gb } });
      expect(sheet).toHaveTextContent("Loads 52.7 GB of 105 GB GTT · 52.3 GB left");
      expect(sheet).toHaveTextContent(line);
      expect(sheet).toHaveTextContent(`${bar} GB at 2M`);
      expect(within(sheet).getByRole("img", { name: `${bar} of 121 GB` })).toBeInTheDocument();
    }
  });

  it("counts a cache of a fixed size, and falls back to GTT without the box's total", async () => {
    const model: FlashModel = { ...GUFO, cache_ram_gb: null, cache_host_gb: 4 };
    const state = gufoServing({ gufo_models: [model] });
    stub({ ...state, memory: { ...state.memory, gtt_total_gb: 105, host_total_gb: 121 } });
    const { unmount } = render(<LocalEngineSection />);
    expect(await openSheet()).toHaveTextContent("Takes 56.7 GB of the box's 121 GB · 64.3 GB left");
    unmount();
    resetEngineStore();
    stub({ ...state, memory: { ...state.memory, gtt_total_gb: 105, host_total_gb: null } });
    render(<LocalEngineSection />);
    const sheet = await openSheet();
    expect(sheet).not.toHaveTextContent("of the box's");
    expect(within(sheet).getByRole("img", { name: "52.7 of 105 GB" })).toBeInTheDocument();
  });

  it("offers no checkpoint size where the server names none", async () => {
    stub(gufoServing());
    render(<LocalEngineSection />);
    const sheet = await openSheet();
    expect(within(sheet).queryByRole("combobox")).toBeNull();
  });

  it("resizes Gufo's pool while it serves through a resize confirm", async () => {
    const calls = stub(gufoServing());
    render(<LocalEngineSection />);
    const sheet = await openSheet();
    const pool = within(sheet).getByRole("group", { name: "Gufo pool" });
    fireEvent.click(within(pool).getByRole("button", { name: "1M" }));
    fireEvent.click(within(sheet).getByRole("button", { name: "Continue" }));
    const confirm = await screen.findByRole("region", { name: "Confirm engine change" });
    expect(within(confirm).getByText("Resize Gufo's pool to 1M?")).toBeInTheDocument();
    fireEvent.click(within(confirm).getByRole("button", { name: "Cancel" }));
    expect(calls.puts).toEqual([]);
    expect(screen.queryByRole("region", { name: "Confirm engine change" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Change" }));
    const again = await screen.findByRole("dialog");
    fireEvent.click(
      within(within(again).getByRole("group", { name: "Gufo pool" })).getByRole("button", {
        name: "1M",
      }),
    );
    fireEvent.click(within(again).getByRole("button", { name: "Continue" }));
    const confirm2 = await screen.findByRole("region", { name: "Confirm engine change" });
    fireEvent.click(within(confirm2).getByRole("button", { name: "Resize it" }));
    await vi.waitFor(() =>
      expect(calls.puts).toEqual([{ path: poolPath, body: { context_window: M } }]),
    );
  });

  it("switches away from Gufo to Standard", async () => {
    const calls = stub(gufoServing());
    render(<LocalEngineSection />);
    const sheet = await openSheet();
    fireEvent.click(within(sheet).getByRole("radio", { name: /^Standard/ }));
    fireEvent.click(within(sheet).getByRole("button", { name: "Continue" }));
    const confirm = await screen.findByRole("region", { name: "Confirm engine change" });
    expect(within(confirm).getByText("Switch to Standard?")).toBeInTheDocument();
    expect(confirm).toHaveTextContent("Gufo stops");
    fireEvent.click(within(confirm).getByRole("button", { name: "Switch" }));
    await vi.waitFor(() => expect(calls.posts).toEqual([{ engine: "standard", force: false }]));
  });
});

const confirmRegion = () => screen.queryByRole("region", { name: "Confirm engine change" });

/** Open the Sheet, pick `engine`, set Gufo's K/V and pool if given, and Continue. */
async function choose(engine: RegExp, gufo: { kv?: string; pool?: string } = {}) {
  const sheet = await openSheet();
  fireEvent.click(within(sheet).getByRole("radio", { name: engine }));
  if (gufo.kv) fireEvent.click(within(sheet).getByRole("button", { name: gufo.kv }));
  if (gufo.pool)
    fireEvent.click(
      within(within(sheet).getByRole("group", { name: "Gufo pool" })).getByRole("button", {
        name: gufo.pool,
      }),
    );
  fireEvent.click(within(sheet).getByRole("button", { name: "Continue" }));
}

const fail = (detail: string) => json({ detail }, 500);

describe("what the Sheet cannot do", () => {
  it("offers no action for another engine while a one-shot runs", async () => {
    const calls = stub(pooledServing({ oneshot: "update" }));
    render(<LocalEngineSection />);
    await choose(/^Gufo/, { kv: "f16" });
    expect(await screen.findByRole("alert")).toHaveTextContent(/A server update is running/);
    expect(confirmRegion()).toBeNull();
    expect(calls.puts).toEqual([]);
  });

  it("refuses a change to the serving engine's settings while a one-shot runs", async () => {
    const calls = stub(gufoServing({ oneshot: "update" }));
    render(<LocalEngineSection />);
    await choose(/^Gufo/, { kv: "f16" });
    expect(await screen.findByRole("alert")).toHaveTextContent(/A server update is running/);
    expect(confirmRegion()).toBeNull();
    expect(calls.puts).toEqual([]);
  });

  it("takes the action away when a one-shot begins under an armed confirm", async () => {
    const calls = stub(pooledServing());
    render(<LocalEngineSection />);
    await choose(/^Gufo/);
    const confirm = await screen.findByRole("region", { name: "Confirm engine change" });
    expect(within(confirm).getByRole("button", { name: "Switch" })).toBeEnabled();
    act(() => setEngineState(pooledServing({ oneshot: "update" })));
    expect(confirm).toHaveTextContent(/A server update is running/);
    expect(within(confirm).queryByRole("button", { name: /Switch/ })).toBeNull();
    expect(within(confirm).getByRole("button", { name: "Cancel" })).toBeEnabled();
    expect(calls.posts).toEqual([]);
  });

  it("turns the same Switch button disabled when a guard appears, never sends force", async () => {
    const calls = stub(pooledServing());
    render(<LocalEngineSection />);
    await choose(/^Gufo/);
    const confirm = await screen.findByRole("region", { name: "Confirm engine change" });
    const button = within(confirm).getByRole("button", { name: "Switch" });
    act(() => setEngineState(pooledServing({ guard: "a workflow run is executing" })));
    expect(button).toBeDisabled();
    expect(button).toHaveTextContent("Switch anyway");
    fireEvent.click(button);
    expect(calls.posts).toEqual([]);
  });
});

describe("a Sheet confirm describing a box that moved", () => {
  it("is dropped when the serving engine changes", async () => {
    stub(pooledServing());
    render(<LocalEngineSection />);
    await choose(/^Standard/);
    expect(await screen.findByRole("region", { name: "Confirm engine change" })).toBeVisible();
    act(() => setEngineState(gufoServing()));
    expect(confirmRegion()).toBeNull();
  });

  it("is dropped when a switch starts", async () => {
    stub(gufoServing());
    render(<LocalEngineSection />);
    await choose(/^Standard/);
    expect(await screen.findByRole("region", { name: "Confirm engine change" })).toBeVisible();
    act(() =>
      setEngineState(
        gufoServing({
          switching: true,
          switch: switchStatus({ stage: "draining", target: "gufo" }),
        }),
      ),
    );
    expect(confirmRegion()).toBeNull();
  });

  it("drops a Gufo K/V confirm when Gufo's pool is set elsewhere", async () => {
    stub(gufoServing());
    render(<LocalEngineSection />);
    await choose(/^Gufo/, { kv: "f16" });
    expect(await screen.findByRole("region", { name: "Confirm engine change" })).toBeVisible();
    act(() => setEngineState(gufoServing({ gufo_models: [{ ...GUFO, pool_cells: M }] })));
    expect(confirmRegion()).toBeNull();
  });

  it("drops a Pooled resize confirm when the served model's pool is set elsewhere", async () => {
    stub(pooledServing());
    render(<LocalEngineSection />);
    const sheet = await openSheet();
    fireEvent.click(
      within(within(sheet).getByRole("group", { name: /pool$/ })).getByRole("button", {
        name: "1M",
      }),
    );
    fireEvent.click(within(sheet).getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("region", { name: "Confirm engine change" })).toBeVisible();
    act(() => setEngineState(pooledServing({ flash_models: [{ ...Q8E, pool_cells: M }] })));
    expect(confirmRegion()).toBeNull();
  });

  it("keeps a switch confirm when Gufo's settings move, as it reads only its own choice", async () => {
    stub(pooledServing());
    render(<LocalEngineSection />);
    await choose(/^Gufo/);
    expect(await screen.findByRole("region", { name: "Confirm engine change" })).toBeVisible();
    act(() => setEngineState(pooledServing({ gufo_models: [{ ...GUFO, kv_type: "f16" }] })));
    expect(confirmRegion()).not.toBeNull();
  });
});

describe("saving at Continue", () => {
  it("says a pool-only change in a sentence", async () => {
    const calls = stub(pooledServing());
    render(<LocalEngineSection />);
    await choose(/^Gufo/, { pool: "1M" });
    expect(
      await screen.findByText("Gufo's pool is set to 1M; it applies when Gufo next starts."),
    ).toBeInTheDocument();
    expect(calls.puts).toEqual([{ path: poolPath, body: { context_window: M } }]);
  });

  it("shows a refused PUT's word and arms nothing", async () => {
    const calls = stub(pooledServing());
    calls.putReply = () => fail("the settings store is read-only");
    render(<LocalEngineSection />);
    await choose(/^Gufo/, { kv: "f16" });
    expect(await screen.findByRole("alert")).toHaveTextContent("the settings store is read-only");
    expect(confirmRegion()).toBeNull();
    expect(screen.queryByText(/it applies when Gufo next starts/)).toBeNull();
  });

  it("says what landed when the K/V saves and the pool does not", async () => {
    const calls = stub(pooledServing());
    calls.putReply = (path) => (path === poolPath ? fail("pool busy") : json({}));
    render(<LocalEngineSection />);
    await choose(/^Gufo/, { kv: "f16", pool: "1M" });
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Gufo's K/V is set to f16; the pool change failed: pool busy",
    );
    expect(confirmRegion()).toBeNull();
  });

  it("holds Change during the save, and arms nothing if a switch started meanwhile", async () => {
    const calls = stub(pooledServing());
    let release: () => void = () => {};
    calls.putReply = () =>
      new Promise((resolve) => {
        release = () => resolve(json({}));
      });
    render(<LocalEngineSection />);
    await choose(/^Gufo/, { kv: "f16" });
    await vi.waitFor(() => expect(calls.puts).toHaveLength(1));
    expect(screen.getByRole("button", { name: "Change" })).toBeDisabled();

    const switching = pooledServing({
      switching: true,
      switch: switchStatus({ stage: "draining", target: "standard" }),
    });
    calls.state = switching;
    act(() => setEngineState(switching));
    await act(async () => release());
    expect(
      await screen.findByText("Gufo's K/V is set to f16; it applies when Gufo next starts."),
    ).toBeInTheDocument();
    expect(confirmRegion()).toBeNull();
  });
});

describe("a partial save at the confirm", () => {
  it("says the K/V landed and Gufo unloaded when the pool change fails", async () => {
    const calls = stub(gufoServing());
    calls.putReply = (path) => (path === poolPath ? fail("pool busy") : json({}));
    render(<LocalEngineSection />);
    await choose(/^Gufo/, { kv: "f16", pool: "1M" });
    const confirm = await screen.findByRole("region", { name: "Confirm engine change" });
    fireEvent.click(within(confirm).getByRole("button", { name: "Change it" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "K/V set to f16 (Gufo unloaded); the pool change failed: pool busy",
    );
    expect(calls.puts.map((p) => p.path)).toEqual([kvPath, poolPath]);
    expect(screen.queryByText(/Gufo was unloaded and reloads/)).toBeNull();
  });
});

// Gufo's model choice (GUFO_ENGINE_PLAN G7): each model keeps its own pool, set before a switch.
const FN_GUFO: FlashModel = {
  id: "qwen3.8-flash-next-gufo",
  label: "Qwen3.8 Flash-Next · vision + reasoning (Gufo engine)",
  quant: "UD-Q4_K_XL",
  installed: true,
  pool_cells: 262_144,
  pool_choices: [262_144, 393_216, 524_288],
  n_slots: 11,
  load_gb: 91.2,
  supports_vision: true,
  kv_type: null,
  kv_types: [],
  default_kv_type: null,
  load_choices: [
    { pool_cells: 262_144, kv_type: null, load_gb: 91.2 },
    { pool_cells: 393_216, kv_type: null, load_gb: 94.6 },
    { pool_cells: 524_288, kv_type: null, load_gb: 98.1 },
  ],
};
const fnPoolPath = `/api/settings/llm/local-models/${encodeURIComponent(FN_GUFO.id)}/context-window`;

describe("Gufo's model choice", () => {
  it("sets the picked model's own pool before the switch, and switches with that model", async () => {
    const calls = stub(pooledServing({ gufo_model: GUFO.id, gufo_models: [GUFO, FN_GUFO] }));
    render(<LocalEngineSection />);
    const sheet = await openSheet();
    fireEvent.click(within(sheet).getByRole("radio", { name: /^Gufo/ }));
    fireEvent.click(within(sheet).getByRole("radio", { name: /^Qwen3\.8 Flash-Next/ }));
    // Flash-Next has a pool of its own and no K/V choice.
    expect(within(sheet).queryByRole("group", { name: "Gufo K/V cache" })).toBeNull();
    const pool = within(sheet).getByRole("group", { name: "Qwen3.8 Flash-Next pool" });
    fireEvent.click(within(pool).getByRole("button", { name: "384k" }));
    expect(sheet).toHaveTextContent("Loads 94.6 GB");
    fireEvent.click(within(sheet).getByRole("button", { name: "Continue" }));

    expect(
      await screen.findByText(
        "Qwen3.8 Flash-Next's pool is set to 384k; it applies when Gufo next starts.",
      ),
    ).toBeInTheDocument();
    expect(calls.puts).toEqual([{ path: fnPoolPath, body: { context_window: 393_216 } }]);
    const confirm = await screen.findByRole("region", { name: "Confirm engine change" });
    expect(confirm).toHaveTextContent("loads Qwen3.8 Flash-Next with a 384k pool (94.6 GB)");
    fireEvent.click(within(confirm).getByRole("button", { name: "Switch" }));
    await vi.waitFor(() =>
      expect(calls.posts).toEqual([{ engine: "gufo", force: false, model: FN_GUFO.id }]),
    );
  });

  it("serves another model on a running Gufo through a model confirm", async () => {
    const calls = stub(gufoServing({ gufo_model: GUFO.id, gufo_models: [GUFO, FN_GUFO] }));
    render(<LocalEngineSection />);
    const sheet = await openSheet();
    expect(sheet).toHaveTextContent("Changing any of these unloads Gufo now.");
    fireEvent.click(within(sheet).getByRole("radio", { name: /^Qwen3\.8 Flash-Next/ }));
    fireEvent.click(within(sheet).getByRole("button", { name: "Continue" }));
    const confirm = await screen.findByRole("region", { name: "Confirm engine change" });
    expect(within(confirm).getByText("Serve Qwen3.8 Flash-Next?")).toBeInTheDocument();
    expect(confirm).toHaveTextContent("11 sessions with a 256k pool (91.2 GB)");
    expect(calls.puts).toEqual([]);
    fireEvent.click(within(confirm).getByRole("button", { name: "Serve it" }));
    await vi.waitFor(() =>
      expect(calls.posts).toEqual([{ engine: "gufo", force: false, model: FN_GUFO.id }]),
    );
    expect(calls.puts).toEqual([]);
  });
});
