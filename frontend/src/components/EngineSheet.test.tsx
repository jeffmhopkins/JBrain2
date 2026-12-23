import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EngineState, GufoModel } from "../api/client";
import { resetEngineStore, setEngineNavigator, setEngineState } from "../engineState";
import { LocalEngineSection } from "./LocalEngineCard";
import { GUFO, GUFO_FN, engineState, switchStatus } from "./engineFixtures";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const M = 1_048_576;

const gufoServing = (over: Partial<EngineState> = {}) => engineState(over);
const twoModels = (over: Partial<EngineState> = {}) =>
  engineState({ gufo_models: [GUFO, GUFO_FN], ...over });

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
        return json(switchStatus({ stage: "draining" }), 202);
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
const fnPoolPath = `/api/settings/llm/local-models/${encodeURIComponent(GUFO_FN.id)}/context-window`;

async function openSheet() {
  fireEvent.click(await screen.findByRole("button", { name: "Change" }));
  return screen.findByRole("dialog");
}

const confirmRegion = () => screen.queryByRole("region", { name: "Confirm engine change" });

/** Open the Sheet, set Gufo's K/V and pool if given, and Continue. */
async function choose(gufo: { kv?: string; pool?: string } = {}) {
  const sheet = await openSheet();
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

beforeEach(() => resetEngineStore());
afterEach(() => {
  resetEngineStore();
  vi.unstubAllGlobals();
});

describe("Gufo's Sheet", () => {
  it("names the serving engine with its model and pool on the Engine row", async () => {
    stub(gufoServing());
    render(<LocalEngineSection />);
    expect(await screen.findByText("Gufo · Qwen4 35B-A3B · 2M · q8_0")).toBeInTheDocument();
    expect(screen.getByText(/14 sessions/)).toBeInTheDocument();
  });

  it("offers no other engine: no engine radios, only Gufo's settings", async () => {
    stub(gufoServing());
    render(<LocalEngineSection />);
    const sheet = await openSheet();
    expect(within(sheet).queryByRole("radiogroup")).toBeNull();
    expect(within(sheet).queryByRole("radio")).toBeNull();
    expect(sheet).not.toHaveTextContent(/Standard|Pooled/);
    expect(within(sheet).getByRole("group", { name: "Gufo K/V cache" })).toBeInTheDocument();
    expect(sheet).toHaveTextContent("Serving Qwen4 35B-A3B · 14 sessions.");
  });

  it("points at LLM Settings when Gufo isn't installed", async () => {
    stub(gufoServing({ installed: { gufo: false }, running: [] }));
    const models = vi.fn();
    render(<LocalEngineSection />);
    setEngineNavigator({ ops: () => {}, models });
    const sheet = await openSheet();
    expect(sheet).toHaveTextContent("not installed");
    fireEvent.click(within(sheet).getByRole("button", { name: "Download in LLM Settings" }));
    expect(models).toHaveBeenCalledOnce();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("shows the pool and K/V choice with its memory", async () => {
    stub(gufoServing());
    render(<LocalEngineSection />);
    const sheet = await openSheet();
    const kv = within(sheet).getByRole("group", { name: "Gufo K/V cache" });
    // The default first, whatever the server's order.
    expect(
      within(kv)
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual(["q8_0 (default)", "f16"]);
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

  it("offers the q8 types that share q8_0's size, and names only a size a change moves", async () => {
    const q8 = ["q8_0", "q8_fit", "q8_mix", "q8_mix_fit"];
    const variants: GufoModel = {
      ...GUFO,
      kv_types: ["f16", ...q8],
      load_choices: (GUFO.load_choices ?? []).flatMap((c) =>
        (c.kv_type === "q8_0" ? q8 : [c.kv_type]).map((t) => ({ ...c, kv_type: t })),
      ),
    };
    stub(gufoServing({ gufo_models: [variants] }));
    render(<LocalEngineSection />);
    const sheet = await openSheet();
    const kv = within(sheet).getByRole("group", { name: "Gufo K/V cache" });
    expect(
      within(kv)
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual(["q8_0 (default)", "f16", "q8_fit", "q8_mix", "q8_mix_fit"]);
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

  it("changes Gufo's K/V only through the confirm, which says it unloads", async () => {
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
    const model: GufoModel = { ...GUFO, cache_ram_gb: 10, cache_ram_choices: choices };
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
    const model: GufoModel = { ...GUFO, cache_ram_gb: 10, cache_ram_choices: choices };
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
      expect(within(sheet).getByRole("img", { name: `${bar} of 121 GB` })).toBeInTheDocument();
    }
  });

  it("counts a cache of a fixed size, and falls back to GTT without the box's total", async () => {
    const model: GufoModel = { ...GUFO, cache_ram_gb: null, cache_host_gb: 4 };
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

  it("resizes Gufo's pool through a resize confirm", async () => {
    const calls = stub(gufoServing());
    render(<LocalEngineSection />);
    await choose({ pool: "1M" });
    const confirm = await screen.findByRole("region", { name: "Confirm engine change" });
    expect(within(confirm).getByText("Resize Gufo's pool to 1M?")).toBeInTheDocument();
    fireEvent.click(within(confirm).getByRole("button", { name: "Cancel" }));
    expect(calls.puts).toEqual([]);
    expect(confirmRegion()).toBeNull();

    await choose({ pool: "1M" });
    const confirm2 = await screen.findByRole("region", { name: "Confirm engine change" });
    fireEvent.click(within(confirm2).getByRole("button", { name: "Resize it" }));
    await vi.waitFor(() =>
      expect(calls.puts).toEqual([{ path: poolPath, body: { context_window: M } }]),
    );
  });

  it("keeps a guarded change disabled until the tick, then sends it", async () => {
    const calls = stub(twoModels({ guard: "a workflow run is executing" }));
    render(<LocalEngineSection />);
    const sheet = await openSheet();
    fireEvent.click(within(sheet).getByRole("radio", { name: /^Qwen3\.8 Flash-Next/ }));
    fireEvent.click(within(sheet).getByRole("button", { name: "Continue" }));
    const confirm = await screen.findByRole("region", { name: "Confirm engine change" });
    expect(confirm).toHaveTextContent("Not now: a workflow run is executing");
    const go = within(confirm).getByRole("button", { name: "Serve it anyway" });
    expect(go).toBeDisabled();
    fireEvent.click(go);
    expect(calls.posts).toEqual([]);
    fireEvent.click(
      within(confirm).getByRole("checkbox", { name: "I understand — nightly jobs may fail" }),
    );
    expect(go).toBeEnabled();
    fireEvent.click(go);
    await vi.waitFor(() =>
      expect(calls.posts).toEqual([{ engine: "gufo", force: true, model: GUFO_FN.id }]),
    );
    expect(calls.puts).toEqual([]);
  });
});

describe("what the Sheet cannot do", () => {
  it("refuses a change while a one-shot runs", async () => {
    const calls = stub(gufoServing({ oneshot: "update" }));
    render(<LocalEngineSection />);
    await choose({ kv: "f16" });
    expect(await screen.findByRole("alert")).toHaveTextContent(/A server update is running/);
    expect(confirmRegion()).toBeNull();
    expect(calls.puts).toEqual([]);
  });

  it("takes the action away when a one-shot begins under an armed confirm", async () => {
    const calls = stub(gufoServing());
    render(<LocalEngineSection />);
    await choose({ kv: "f16" });
    const confirm = await screen.findByRole("region", { name: "Confirm engine change" });
    expect(within(confirm).getByRole("button", { name: "Change it" })).toBeEnabled();
    act(() => setEngineState(gufoServing({ oneshot: "update" })));
    expect(confirm).toHaveTextContent(/A server update is running/);
    expect(within(confirm).queryByRole("button", { name: /Change it/ })).toBeNull();
    expect(within(confirm).getByRole("button", { name: "Cancel" })).toBeEnabled();
    expect(calls.puts).toEqual([]);
  });

  it("turns the same button disabled when a guard appears, never sends force", async () => {
    const calls = stub(gufoServing());
    render(<LocalEngineSection />);
    await choose({ kv: "f16" });
    const confirm = await screen.findByRole("region", { name: "Confirm engine change" });
    const button = within(confirm).getByRole("button", { name: "Change it" });
    act(() => setEngineState(gufoServing({ guard: "a workflow run is executing" })));
    expect(button).toBeDisabled();
    expect(button).toHaveTextContent("Change it anyway");
    fireEvent.click(button);
    expect(calls.puts).toEqual([]);
  });
});

describe("a Sheet confirm describing a box that moved", () => {
  it("is dropped when a switch starts", async () => {
    stub(gufoServing());
    render(<LocalEngineSection />);
    await choose({ kv: "f16" });
    expect(await screen.findByRole("region", { name: "Confirm engine change" })).toBeVisible();
    act(() =>
      setEngineState(gufoServing({ switching: true, switch: switchStatus({ stage: "draining" }) })),
    );
    expect(confirmRegion()).toBeNull();
  });

  it("is dropped when the served model moves", async () => {
    stub(twoModels());
    render(<LocalEngineSection />);
    await choose({ kv: "f16" });
    expect(await screen.findByRole("region", { name: "Confirm engine change" })).toBeVisible();
    act(() => setEngineState(twoModels({ gufo_model: GUFO_FN.id })));
    expect(confirmRegion()).toBeNull();
  });

  it("drops a K/V confirm when Gufo's pool is set elsewhere", async () => {
    stub(gufoServing());
    render(<LocalEngineSection />);
    await choose({ kv: "f16" });
    expect(await screen.findByRole("region", { name: "Confirm engine change" })).toBeVisible();
    act(() => setEngineState(gufoServing({ gufo_models: [{ ...GUFO, pool_cells: M }] })));
    expect(confirmRegion()).toBeNull();
  });
});

describe("a partial save at the confirm", () => {
  it("says the K/V landed and Gufo unloaded when the pool change fails", async () => {
    const calls = stub(gufoServing());
    calls.putReply = (path) => (path === poolPath ? fail("pool busy") : json({}));
    render(<LocalEngineSection />);
    await choose({ kv: "f16", pool: "1M" });
    const confirm = await screen.findByRole("region", { name: "Confirm engine change" });
    fireEvent.click(within(confirm).getByRole("button", { name: "Change it" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "K/V set to f16 (Gufo unloaded); the pool change failed: pool busy",
    );
    expect(calls.puts.map((p) => p.path)).toEqual([kvPath, poolPath]);
    expect(screen.queryByText(/Gufo was unloaded and reloads/)).toBeNull();
  });

  it("shows a refused PUT's word and leaves the confirm up", async () => {
    const calls = stub(gufoServing());
    calls.putReply = () => fail("the settings store is read-only");
    render(<LocalEngineSection />);
    await choose({ kv: "f16" });
    const confirm = await screen.findByRole("region", { name: "Confirm engine change" });
    fireEvent.click(within(confirm).getByRole("button", { name: "Change it" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("the settings store is read-only");
    expect(confirmRegion()).not.toBeNull();
    expect(calls.posts).toEqual([]);
  });
});

// Gufo's model choice (GUFO_ENGINE_PLAN G7): each model keeps its own pool, set before a switch.
describe("Gufo's model choice", () => {
  it("serves another model through a model confirm, its own pool saved first", async () => {
    const calls = stub(twoModels());
    render(<LocalEngineSection />);
    const sheet = await openSheet();
    expect(sheet).toHaveTextContent("Changing any of these unloads Gufo now.");
    fireEvent.click(within(sheet).getByRole("radio", { name: /^Qwen3\.8 Flash-Next/ }));
    // Flash-Next has a pool of its own and no K/V choice.
    expect(within(sheet).queryByRole("group", { name: "Gufo K/V cache" })).toBeNull();
    const pool = within(sheet).getByRole("group", { name: "Qwen3.8 Flash-Next pool" });
    fireEvent.click(within(pool).getByRole("button", { name: "512k" }));
    expect(sheet).toHaveTextContent("Loads 98.1 GB");
    fireEvent.click(within(sheet).getByRole("button", { name: "Continue" }));

    const confirm = await screen.findByRole("region", { name: "Confirm engine change" });
    expect(within(confirm).getByText("Serve Qwen3.8 Flash-Next?")).toBeInTheDocument();
    expect(confirm).toHaveTextContent("11 sessions with a 512k pool (98.1 GB)");
    expect(confirm).toHaveTextContent("Qwen4 35B-A3B comes back by itself");
    expect(calls.puts).toEqual([]);
    fireEvent.click(within(confirm).getByRole("button", { name: "Serve it" }));
    await vi.waitFor(() =>
      expect(calls.posts).toEqual([{ engine: "gufo", force: false, model: GUFO_FN.id }]),
    );
    expect(calls.puts).toEqual([{ path: fnPoolPath, body: { context_window: 524288 } }]);
  });

  it("offers an uninstalled model only as a pointer to LLM Settings", async () => {
    stub(twoModels({ gufo_models: [GUFO, { ...GUFO_FN, installed: false }] }));
    render(<LocalEngineSection />);
    const sheet = await openSheet();
    expect(within(sheet).getByRole("radio", { name: /^Qwen3\.8 Flash-Next/ })).toBeDisabled();
    expect(within(sheet).getByText(/download it in LLM Settings/)).toBeInTheDocument();
  });

  it("leaves out a model switched off in Settings, unless it is the one serving", async () => {
    stub(twoModels({ gufo_models: [GUFO, { ...GUFO_FN, switched_off: true }] }));
    render(<LocalEngineSection />);
    const sheet = await openSheet();
    expect(within(sheet).queryByRole("radio", { name: /^Qwen3\.8 Flash-Next/ })).toBeNull();
    expect(sheet).not.toHaveTextContent("Flash-Next");
    expect(sheet).toHaveTextContent("Qwen4 35B-A3B");
  });

  it("still names the serving model when it is switched off", async () => {
    stub(
      twoModels({
        gufo_model: GUFO_FN.id,
        gufo_models: [GUFO, { ...GUFO_FN, switched_off: true }],
      }),
    );
    render(<LocalEngineSection />);
    const sheet = await openSheet();
    expect(within(sheet).getByRole("radio", { name: /^Qwen3\.8 Flash-Next/ })).toBeChecked();
  });

  it("names the models while a model change runs", async () => {
    stub(
      twoModels({
        switching: true,
        switch: switchStatus({
          stage: "loading",
          model: GUFO_FN.id,
          flash_model: GUFO_FN.id,
          flash_model_previous: GUFO.id,
        }),
      }),
    );
    render(<LocalEngineSection />);
    expect(await screen.findByText("Changing to Qwen3.8 Flash-Next")).toBeInTheDocument();
    expect(screen.getByText("Qwen4 35B-A3B → Qwen3.8 Flash-Next")).toBeInTheDocument();
  });

  it("names the engine alone on a server that reports no model", async () => {
    stub(gufoServing({ gufo_models: undefined, gufo_model: undefined }));
    render(<LocalEngineSection />);
    expect(await screen.findByText("Gufo serving")).toBeInTheDocument();
  });
});
