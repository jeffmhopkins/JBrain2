import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EngineState, FlashModel } from "../api/client";
import { resetEngineStore } from "../engineState";
import { LocalEngineSection } from "./LocalEngineCard";
import { engineState, switchStatus } from "./engineFixtures";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const FN: FlashModel = {
  id: "qwen3.8-flash-next",
  label: "Qwen3.8 Flash-Next · vision + reasoning (Pooled engine)",
  quant: "UD-IQ4_XS",
  installed: true,
  pool_cells: 524288,
  pool_choices: [524288, 1048576],
  n_slots: 11,
  load_gb: 84,
  supports_vision: true,
};
const Q4: FlashModel = {
  id: "qwen4-35b-a3b",
  label: "Qwen4 35B-A3B · vision + reasoning (Pooled engine)",
  quant: "UD-Q4_K_XL",
  installed: true,
  pool_cells: 1048576,
  pool_choices: [524288, 1048576],
  n_slots: 14,
  load_gb: 49.5,
  supports_vision: true,
};

const flashServing = (over: Partial<EngineState> = {}) =>
  engineState({
    desired: "flash-next",
    effective: "flash-next",
    running: ["flash-next"],
    services: {
      standard: { service: "local-llm", state: "exited" },
      "flash-next": { service: "flash-next", state: "running" },
      gufo: { service: "gufo", state: "missing" },
    },
    flash_model: FN.id,
    flash_models: [FN, Q4],
    ...over,
  });

function stub(state: EngineState) {
  const calls = { posts: [] as unknown[], puts: [] as { path: string; body: unknown }[] };
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (path === "/api/settings/llm/engine" && method === "GET") return json(state);
      if (path === "/api/settings/llm/engine" && method === "POST") {
        calls.posts.push(JSON.parse(String(init?.body)));
        return json(switchStatus({ stage: "draining", target: "flash-next" }), 202);
      }
      if (path.endsWith("/context-window") && method === "PUT") {
        calls.puts.push({ path, body: JSON.parse(String(init?.body)) });
        return json({});
      }
      return json({ detail: "not found" }, 404);
    }),
  );
  return calls;
}

beforeEach(() => resetEngineStore());
afterEach(() => {
  resetEngineStore();
  vi.unstubAllGlobals();
});

describe("Pooled engine model switcher", () => {
  it("shows the served model and changes it through the sheet and the confirm", async () => {
    const calls = stub(flashServing());
    render(<LocalEngineSection />);
    // The Engine row names the engine with its model and pool.
    expect(await screen.findByText("Pooled · Qwen3.8 Flash-Next · 512k")).toBeInTheDocument();
    expect(screen.getByText(/UD-IQ4_XS · 11 slots/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Change" }));
    const sheet = await screen.findByRole("dialog");
    // Nothing changed yet: Continue would do nothing, so it is off and says so.
    expect(within(sheet).getByRole("button", { name: "Nothing changed" })).toBeDisabled();
    fireEvent.click(within(sheet).getByRole("radio", { name: /Qwen4 35B-A3B/ }));
    fireEvent.click(within(sheet).getByRole("button", { name: "Continue" }));

    const confirm = await screen.findByRole("region", { name: "Confirm engine change" });
    expect(within(confirm).getByText("Serve Qwen4 35B-A3B?")).toBeInTheDocument();
    // Each model loads on its own slot count, never Flash-Next's.
    expect(within(confirm).getByText(/loads on its 14 slots/)).toBeInTheDocument();
    expect(confirm).toHaveTextContent("1M");
    expect(calls.puts).toEqual([]); // the pool was not touched
    fireEvent.click(within(confirm).getByRole("button", { name: "Serve it" }));
    await vi.waitFor(() =>
      expect(calls.posts).toEqual([{ engine: "flash-next", force: false, model: Q4.id }]),
    );
  });

  it("resizes the serving model's pool only through the confirm, which says it unloads", async () => {
    const calls = stub(flashServing());
    render(<LocalEngineSection />);
    fireEvent.click(await screen.findByRole("button", { name: "Change" }));
    const sheet = await screen.findByRole("dialog");
    const fnPool = within(sheet).getByRole("group", { name: "Qwen3.8 Flash-Next pool" });
    fireEvent.click(within(fnPool).getByRole("button", { name: "1M" }));
    fireEvent.click(within(sheet).getByRole("button", { name: "Continue" }));

    const confirm = await screen.findByRole("region", { name: "Confirm engine change" });
    expect(
      within(confirm).getByText("Resize Qwen3.8 Flash-Next's pool to 1M?"),
    ).toBeInTheDocument();
    expect(confirm).toHaveTextContent("unloads now");
    expect(calls.puts).toEqual([]); // nothing sent from the sheet
    fireEvent.click(within(confirm).getByRole("button", { name: "Resize it" }));
    expect(await screen.findByText(/was unloaded and reloads with a 1M pool/)).toBeInTheDocument();
    expect(calls.puts).toEqual([
      {
        path: `/api/settings/llm/local-models/${encodeURIComponent(FN.id)}/context-window`,
        body: { context_window: 1048576 },
      },
    ]);
    expect(calls.posts).toEqual([]);
  });

  it("sends one resize for a double tap, and keeps the confirm open when it fails", async () => {
    const calls = stub(flashServing());
    const fetchMock = vi.mocked(fetch);
    const base = fetchMock.getMockImplementation();
    fetchMock.mockImplementation(async (input, init) => {
      if (String(input).endsWith("/context-window")) {
        calls.puts.push({ path: String(input), body: JSON.parse(String(init?.body)) });
        return json({ detail: "pool refused" }, 409);
      }
      return (base as typeof fetch)(input, init);
    });
    render(<LocalEngineSection />);
    fireEvent.click(await screen.findByRole("button", { name: "Change" }));
    const sheet = await screen.findByRole("dialog");
    const fnPool = within(sheet).getByRole("group", { name: "Qwen3.8 Flash-Next pool" });
    fireEvent.click(within(fnPool).getByRole("button", { name: "1M" }));
    fireEvent.click(within(sheet).getByRole("button", { name: "Continue" }));
    const confirm = await screen.findByRole("region", { name: "Confirm engine change" });
    const resize = within(confirm).getByRole("button", { name: "Resize it" });
    fireEvent.click(resize);
    fireEvent.click(resize);
    expect(await screen.findByText("pool refused")).toBeInTheDocument();
    expect(calls.puts).toHaveLength(1);
    expect(screen.getByRole("region", { name: "Confirm engine change" })).toBeInTheDocument();
  });

  it("saves a pool directly while the Pooled engine is off, then arms the switch", async () => {
    const calls = stub(
      engineState({ flash_model: FN.id, flash_models: [FN, Q4] }), // Standard serving
    );
    render(<LocalEngineSection />);
    fireEvent.click(await screen.findByRole("button", { name: "Change" }));
    const sheet = await screen.findByRole("dialog");
    // The models show once the Pooled engine is picked.
    expect(within(sheet).queryByRole("group", { name: "Qwen3.8 Flash-Next pool" })).toBeNull();
    fireEvent.click(within(sheet).getByRole("radio", { name: /^Pooled/ }));
    expect(within(sheet).getByText("selected")).toBeInTheDocument();
    const fnPool = within(sheet).getByRole("group", { name: "Qwen3.8 Flash-Next pool" });
    fireEvent.click(within(fnPool).getByRole("button", { name: "1M" }));
    fireEvent.click(within(sheet).getByRole("button", { name: "Continue" }));
    expect(
      await screen.findByText(/applies when the Pooled engine next starts/),
    ).toBeInTheDocument();
    expect(calls.puts).toHaveLength(1);
    const confirm = await screen.findByRole("region", { name: "Confirm engine change" });
    expect(within(confirm).getByText("Switch to Pooled?")).toBeInTheDocument();
    expect(confirm).toHaveTextContent("Qwen3.8 Flash-Next");
    fireEvent.click(within(confirm).getByRole("button", { name: "Switch" }));
    await vi.waitFor(() =>
      expect(calls.posts).toEqual([{ engine: "flash-next", force: false, model: FN.id }]),
    );
  });

  it("saves the new model's pool only when the change is confirmed", async () => {
    const calls = stub(flashServing());
    render(<LocalEngineSection />);
    fireEvent.click(await screen.findByRole("button", { name: "Change" }));
    const sheet = await screen.findByRole("dialog");
    const q4Pool = within(sheet).getByRole("group", { name: "Qwen4 35B-A3B pool" });
    fireEvent.click(within(q4Pool).getByRole("button", { name: "512k" }));
    fireEvent.click(within(sheet).getByRole("button", { name: "Continue" }));
    const confirm = await screen.findByRole("region", { name: "Confirm engine change" });
    fireEvent.click(within(confirm).getByRole("button", { name: "Cancel" }));
    expect(calls.puts).toEqual([]);
  });

  it("offers an uninstalled model only as a pointer to On-box models", async () => {
    stub(flashServing({ flash_models: [FN, { ...Q4, installed: false }] }));
    render(<LocalEngineSection />);
    fireEvent.click(await screen.findByRole("button", { name: "Change" }));
    const sheet = await screen.findByRole("dialog");
    expect(within(sheet).getByRole("radio", { name: /Qwen4/ })).toBeDisabled();
    expect(within(sheet).getByText(/install it under On-box models/)).toBeInTheDocument();
  });

  it("names the models while a model change runs, not the engines", async () => {
    stub(
      flashServing({
        switching: true,
        switch: switchStatus({
          target: "flash-next",
          previous: "flash-next",
          stage: "loading",
          flash_model: Q4.id,
          flash_model_previous: FN.id,
        }),
      }),
    );
    render(<LocalEngineSection />);
    expect(await screen.findByText("Switching to Qwen4 35B-A3B")).toBeInTheDocument();
    expect(screen.getByText("Qwen3.8 Flash-Next → Qwen4 35B-A3B")).toBeInTheDocument();
  });

  it("names the engine alone on a server that predates model selection", async () => {
    stub(flashServing({ flash_models: undefined, flash_model: undefined }));
    render(<LocalEngineSection />);
    expect(await screen.findByText("Pooled serving")).toBeInTheDocument();
  });

  it("switches to Pooled without a model on a server that predates model selection", async () => {
    const calls = stub(engineState()); // Standard serving, no flash_models
    render(<LocalEngineSection />);
    fireEvent.click(await screen.findByRole("button", { name: "Change" }));
    const sheet = await screen.findByRole("dialog");
    fireEvent.click(within(sheet).getByRole("radio", { name: /^Pooled/ }));
    fireEvent.click(within(sheet).getByRole("button", { name: "Continue" }));
    const confirm = await screen.findByRole("region", { name: "Confirm engine change" });
    fireEvent.click(within(confirm).getByRole("button", { name: "Switch" }));
    await vi.waitFor(() => expect(calls.posts).toEqual([{ engine: "flash-next", force: false }]));
  });
});
