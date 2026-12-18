import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EngineState, FlashModel } from "../api/client";
import { resetEngineStore, setEngineNavigator } from "../engineState";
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

function stub(state: EngineState) {
  const calls = {
    posts: [] as unknown[],
    puts: [] as { path: string; body: unknown }[],
  };
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (path === "/api/settings/llm/engine" && method === "GET") return json(state);
      if (path === "/api/settings/llm/engine" && method === "POST") {
        calls.posts.push(JSON.parse(String(init?.body)));
        return json(switchStatus({ stage: "draining", target: "gufo" }), 202);
      }
      if (method === "PUT" && path.startsWith("/api/settings/llm/local-models/")) {
        calls.puts.push({ path, body: JSON.parse(String(init?.body)) });
        return json({});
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
    expect(within(sheet).getByRole("img", { name: "61.9 of 120 GB" })).toBeInTheDocument();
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
    expect(sheet).toHaveTextContent("Changing either unloads Gufo now.");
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
