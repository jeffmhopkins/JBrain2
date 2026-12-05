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
  label: "Qwen3.8 Flash-Next · vision + reasoning (own engine)",
  quant: "UD-IQ4_XS",
  installed: true,
  pool_cells: 524288,
  pool_choices: [524288, 1048576],
  load_gb: 84,
  supports_vision: true,
};
const Q4: FlashModel = {
  id: "qwen4-35b-a3b",
  label: "Qwen4 35B-A3B · vision + reasoning (Flash engine)",
  quant: "UD-Q4_K_XL",
  installed: true,
  pool_cells: 1048576,
  pool_choices: [524288, 1048576],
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

describe("Flash engine model switcher", () => {
  it("shows the served model and changes it through the sheet and the confirm", async () => {
    const calls = stub(flashServing());
    render(<LocalEngineSection />);
    expect(await screen.findByText("Qwen3.8 Flash-Next")).toBeInTheDocument();
    expect(screen.getByText(/UD-IQ4_XS · 512k pool · 11 slots/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Change" }));
    const sheet = await screen.findByRole("dialog");
    const continueBtn = within(sheet).getByRole("button", { name: "Continue" });
    // Nothing changed yet: Continue would do nothing, so it is off.
    expect(continueBtn).toBeDisabled();
    fireEvent.click(within(sheet).getByRole("radio", { name: /Qwen4 35B-A3B/ }));
    fireEvent.click(continueBtn);

    const confirm = await screen.findByRole("region", { name: "Confirm model change" });
    expect(within(confirm).getByText("Serve Qwen4 35B-A3B?")).toBeInTheDocument();
    expect(confirm).toHaveTextContent("1M");
    expect(calls.puts).toEqual([]); // the pool was not touched
    fireEvent.click(within(confirm).getByRole("button", { name: "Serve it" }));
    await vi.waitFor(() =>
      expect(calls.posts).toEqual([{ engine: "flash-next", force: false, model: Q4.id }]),
    );
  });

  it("saves a pool change on the served model without reloading it", async () => {
    const calls = stub(flashServing());
    render(<LocalEngineSection />);
    fireEvent.click(await screen.findByRole("button", { name: "Change" }));
    const sheet = await screen.findByRole("dialog");
    const fnOpt = within(sheet)
      .getByRole("radio", { name: /Flash-Next/ })
      .closest(".fmodel-opt");
    expect(fnOpt).not.toBeNull();
    fireEvent.click(within(fnOpt as HTMLElement).getByRole("button", { name: "1M" }));
    fireEvent.click(within(sheet).getByRole("button", { name: "Continue" }));

    expect(
      await screen.findByText(/pool is set to 1M; it applies the next time it loads/),
    ).toBeInTheDocument();
    expect(calls.puts).toEqual([
      {
        path: `/api/settings/llm/local-models/${encodeURIComponent(FN.id)}/context-window`,
        body: { context_window: 1048576 },
      },
    ]);
    expect(calls.posts).toEqual([]);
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

  it("has no Model row on a server that predates model selection", async () => {
    stub(flashServing({ flash_models: undefined, flash_model: undefined }));
    render(<LocalEngineSection />);
    expect(await screen.findByText("Flash-Next serving")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Change" })).toBeNull();
  });
});
