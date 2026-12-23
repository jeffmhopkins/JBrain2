import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { StrictMode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EngineState } from "../api/client";
import {
  ENGINE_POLL_IDLE_MS,
  armEngineSwitch,
  hhmmss,
  nextDelay,
  peekEngineSnapshot,
  refreshEngine,
  resetEngineStore,
  setEngineState,
} from "../engineState";
import { LocalEngineSection, engineGlance } from "./LocalEngineCard";
import { GUFO, engineState, switchStatus } from "./engineFixtures";

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** GET serves `current`; POST records its body and answers `postReply`. */
function stubEngine(initial: EngineState) {
  const ctl = {
    current: initial,
    posts: [] as { engine: string; force: boolean }[],
    postReply: (): Response => json(switchStatus({ stage: "draining" }), 202),
  };
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof fetch>(async (input, init) => {
      const path = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (path === "/api/settings/llm/engine" && method === "GET") return json(ctl.current);
      if (path === "/api/settings/llm/engine" && method === "POST") {
        ctl.posts.push(JSON.parse(String(init?.body)) as { engine: string; force: boolean });
        return ctl.postReply();
      }
      return json({ detail: "not found" }, 404);
    }),
  );
  return ctl;
}

const armedNow = () => peekEngineSnapshot().armed;

// A switch that left nothing up: the case the page's one Start exists for.
const noEngine = (over: Partial<EngineState> = {}) =>
  engineState({
    running: [],
    consistent: false,
    services: { gufo: { service: "gufo", state: "exited" } },
    switch: switchStatus({
      stage: "failed",
      no_engine_up: true,
      reason: "gufo did not report running; the previous model could NOT be put back",
    }),
    ...over,
  });

/** Tap the no-engine notice's Start and return the confirm it arms. */
async function armStart() {
  const alert = await screen.findByRole("alert");
  fireEvent.click(within(alert).getByRole("button", { name: "Start Gufo" }));
  return screen.getByRole("region", { name: "Confirm engine start" });
}

beforeEach(() => resetEngineStore());
afterEach(() => {
  resetEngineStore();
  vi.unstubAllGlobals();
});

describe("LocalEngineSection", () => {
  it("shows the readouts, with an em dash for anything not reported, and one Change", async () => {
    stubEngine(engineState({ gufo_models: undefined, gufo_model: undefined }));
    render(<LocalEngineSection />);
    expect(await screen.findByText("Gufo serving")).toBeInTheDocument();
    // What Gufo serves is picked in the Sheet behind the Engine row's Change, never on the page.
    expect(screen.getByRole("button", { name: "Change" })).toBeEnabled();
    expect(screen.queryByRole("radiogroup")).toBeNull();
    expect(screen.queryByText(/Standard|Pooled/)).toBeNull();
    expect(screen.getByText("81.9 GB")).toBeInTheDocument();
    expect(screen.getByText(/host free 26\.3 GB/)).toBeInTheDocument();
    // No tok/s from the api and no switch yet → dashes, never a fabricated number.
    expect(screen.getAllByText("—").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("No change recorded yet.")).toBeInTheDocument();
  });

  it("keeps to the engine, Change and memory in its compact form", async () => {
    stubEngine(engineState());
    render(<LocalEngineSection compact />);
    expect(await screen.findByRole("button", { name: "Change" })).toBeEnabled();
    expect(screen.getByText("81.9 GB")).toBeInTheDocument();
    // LLM Settings shows what serves; the run's history stays on Ops.
    expect(screen.queryByText("Decode")).toBeNull();
    expect(screen.queryByText("Last smoke")).toBeNull();
    expect(screen.queryByText("No change recorded yet.")).toBeNull();
  });

  it("reads a legacy engine id from an old switch record as sent, never blank", async () => {
    const sw = switchStatus({
      stage: "done",
      // Written before the other engines retired: the wire may still carry one.
      previous: "standard" as unknown as "gufo",
      ended_at: "2026-10-02T09:44:00Z",
      stages: [{ stage: "draining", at: "2026-10-02T09:41:05Z" }],
    });
    stubEngine(engineState({ switch: sw }));
    render(<LocalEngineSection />);
    expect(await screen.findByText("Gufo · Qwen4 35B-A3B · 2M · q8_0")).toBeInTheDocument();
    expect(screen.getByText(/switch → Gufo \(owner\)/)).toBeInTheDocument();
  });

  it("shows phased progress with timestamps while Gufo restarts", async () => {
    const sw = switchStatus({
      stage: "smoke",
      model: GUFO.id,
      stages: [
        { stage: "draining", at: "2026-10-02T09:41:05Z" },
        { stage: "stopping", at: "2026-10-02T09:41:14Z" },
        { stage: "starting", at: "2026-10-02T09:41:35Z" },
        { stage: "loading", at: "2026-10-02T09:41:40Z" },
        { stage: "smoke", at: "2026-10-02T09:42:30Z" },
      ],
      smoke: [{ probe: "text", ok: true, detail: "ok" }],
      notes: ["drain timed out after 60 s with a research run still busy; proceeding"],
    });
    stubEngine(engineState({ switching: true, switch: sw }));
    render(<LocalEngineSection />);
    expect(await screen.findByText(/Step 5 of 5 · Smoke test/)).toBeInTheDocument();
    expect(screen.getByText("Load Qwen4 35B-A3B")).toBeInTheDocument();
    expect(screen.getByText("Starting Gufo")).toBeInTheDocument();
    const stamp = hhmmss("2026-10-02T09:41:14Z") ?? "";
    expect(screen.getAllByText(stamp).length).toBeGreaterThan(0);
    expect(screen.getByText(/drain timed out after 60 s/)).toBeInTheDocument();
  });

  it("names the engine in the log, never its id", async () => {
    const sw = switchStatus({
      stage: "done",
      source: "debug",
      ended_at: "2026-10-02T09:44:00Z",
      stages: [{ stage: "draining", at: "2026-10-02T09:41:05Z" }],
    });
    stubEngine(engineState({ switch: sw }));
    render(<LocalEngineSection />);
    expect(await screen.findByText(/switch → Gufo \(debug\)/)).toBeInTheDocument();
  });

  it("names the build a model change switched to in the log", async () => {
    const q8e = { ...GUFO, quant: "UD-Q4_K_XL + Q8 engram" };
    const sw = switchStatus({
      stage: "done",
      flash_model: q8e.id,
      flash_model_previous: "qwen3.8-flash-next-gufo",
      ended_at: "2026-10-02T09:44:00Z",
      stages: [{ stage: "draining", at: "2026-10-02T09:41:05Z" }],
    });
    stubEngine(engineState({ switch: sw, gufo_models: [q8e] }));
    render(<LocalEngineSection />);
    expect(
      await screen.findByText(/switch → Qwen4 35B-A3B Q8 engram \(owner\)/),
    ).toBeInTheDocument();
  });

  it("after a rolled-back model change shows the reason and Dismiss", async () => {
    const sw = switchStatus({
      stage: "rolled_back",
      flash_model: "qwen3.8-flash-next-gufo",
      flash_model_previous: GUFO.id,
      reason: "smoke test failed: image probe: empty reply; the previous model was put back",
      ended_at: "2026-10-02T09:44:00Z",
      smoke: [
        { probe: "text", ok: true, detail: "ok" },
        { probe: "image", ok: false, detail: "empty reply" },
      ],
    });
    stubEngine(engineState({ switch: sw }));
    render(<LocalEngineSection />);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(
      /Loading qwen3\.8-flash-next-gufo failed — rolled back; Qwen4 35B-A3B is serving again/,
    );
    expect(alert).toHaveTextContent(/Reason: smoke test failed: image probe/);
    expect(screen.getByText("failed")).toBeInTheDocument(); // last smoke
    expect(within(alert).queryByRole("button", { name: /Try again|Switch/ })).toBeNull();
    fireEvent.click(within(alert).getByRole("button", { name: "Dismiss" }));
    await waitFor(() => expect(screen.queryByText(/Reason: smoke test failed/)).toBeNull());
  });

  it("names a failed (not rolled back) switch as such", async () => {
    stubEngine(
      engineState({
        switch: switchStatus({ stage: "failed", reason: "gufo could not be confirmed stopped" }),
      }),
    );
    render(<LocalEngineSection />);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/could not be rolled back cleanly/);
    expect(alert).toHaveTextContent(/could not be confirmed stopped/);
  });

  it("says prominently when no local engine is up, and starts Gufo through the confirm", async () => {
    const ctl = stubEngine(noEngine());
    render(<LocalEngineSection />);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/No local engine is up — gufo did not report running/);
    const confirm = await armStart();
    expect(within(confirm).getByText("Start Gufo?")).toBeInTheDocument();
    expect(confirm).toHaveTextContent(/Local AI pauses/);
    expect(ctl.posts).toEqual([]);
    ctl.current = noEngine({ switching: true, switch: switchStatus({ stage: "draining" }) });
    fireEvent.click(within(confirm).getByRole("button", { name: "Start Gufo" }));
    await waitFor(() => expect(ctl.posts).toEqual([{ engine: "gufo", force: false }]));
    expect(await screen.findByText(/Step 1 of 5 · Drain local calls/)).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Confirm engine start" })).toBeNull();
  });

  it("Cancel disarms without sending anything", async () => {
    const ctl = stubEngine(noEngine());
    render(<LocalEngineSection />);
    const confirm = await armStart();
    fireEvent.click(within(confirm).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("region", { name: "Confirm engine start" })).toBeNull();
    expect(ctl.posts).toEqual([]);
  });

  it("offers no Start when Gufo cannot start", async () => {
    stubEngine(noEngine({ installed: { gufo: false } }));
    render(<LocalEngineSection />);
    const alert = await screen.findByRole("alert");
    expect(within(alert).queryByRole("button")).toBeNull();
  });

  it("behind a guard, force needs a separate acknowledgment", async () => {
    const ctl = stubEngine(noEngine({ guard: "inside the nightly window (02:00–05:00)" }));
    render(<LocalEngineSection />);
    const confirm = await armStart();
    expect(confirm).toHaveTextContent(/Not now: inside the nightly window/);
    const anyway = within(confirm).getByRole("button", { name: "Start Gufo anyway" });
    expect(anyway).toBeDisabled();
    fireEvent.click(anyway);
    expect(ctl.posts).toEqual([]);
    fireEvent.click(within(confirm).getByRole("checkbox", { name: /I understand/ }));
    expect(anyway).toBeEnabled();
    fireEvent.click(anyway);
    await waitFor(() => expect(ctl.posts).toEqual([{ engine: "gufo", force: true }]));
  });

  it("a guard appearing under an armed confirm disables the button, never sends force", async () => {
    const ctl = stubEngine(noEngine());
    render(<LocalEngineSection />);
    const confirm = await armStart();
    const button = within(confirm).getByRole("button", { name: "Start Gufo" });
    // The next poll brings a guard while the finger is on its way to the button.
    act(() => setEngineState(noEngine({ guard: "a workflow run is executing" })));
    // Same element, now disabled and relabeled — a tap lands on nothing.
    expect(button).toBeDisabled();
    expect(button).toHaveTextContent("Start Gufo anyway");
    fireEvent.click(button);
    expect(ctl.posts).toEqual([]);
    // An acknowledgment belongs to one guard text: a new reason needs a new tick.
    fireEvent.click(screen.getByRole("checkbox", { name: /I understand/ }));
    expect(button).toBeEnabled();
    act(() => setEngineState(noEngine({ guard: "inside the nightly window" })));
    expect(button).toBeDisabled();
  });

  it("sends one POST however fast Start is tapped", async () => {
    const ctl = stubEngine(noEngine());
    render(<LocalEngineSection />);
    const confirm = await armStart();
    const button = within(confirm).getByRole("button", { name: "Start Gufo" });
    fireEvent.click(button);
    fireEvent.click(button);
    await waitFor(() => expect(ctl.posts).toHaveLength(1));
  });

  it("makes only the step headline live", async () => {
    stubEngine(engineState({ switching: true, switch: switchStatus({ stage: "stopping" }) }));
    const { container } = render(<LocalEngineSection />);
    const headline = await screen.findByText(/Step 2 of 5 · Stop Gufo/);
    expect(headline.tagName).toBe("OUTPUT");
    expect(container.querySelector("[aria-live]")).toBeNull();
  });

  it("offers Cancel only while draining, and stops offering it if the server has no route", async () => {
    const ctl = stubEngine(
      engineState({ switching: true, switch: switchStatus({ stage: "draining" }) }),
    );
    const calls: string[] = [];
    const base = globalThis.fetch;
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) => {
        const path = String(input);
        if (path.includes("/cancel") || path.endsWith("/engine/switch")) {
          calls.push(`${init?.method} ${path}`);
          return json({ detail: "Not Found" }, 404);
        }
        return base(input, init);
      }),
    );
    render(<LocalEngineSection />);
    fireEvent.click(
      await screen.findByRole("button", { name: /Cancel — nothing has stopped yet/ }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(/can't cancel a switch/);
    expect(calls).toEqual(["POST /api/settings/llm/engine/cancel"]);
    expect(screen.queryByRole("button", { name: /Cancel — nothing has stopped yet/ })).toBeNull();
    // Past draining there is never a cancel.
    act(() =>
      setEngineState(engineState({ switching: true, switch: switchStatus({ stage: "starting" }) })),
    );
    expect(screen.queryByRole("button", { name: /nothing has stopped yet/ })).toBeNull();
    expect(ctl.posts).toEqual([]);
  });

  it("cancels a draining switch and ends neutral", async () => {
    const ctl = stubEngine(
      engineState({ switching: true, switch: switchStatus({ id: "sw-c", stage: "draining" }) }),
    );
    const base = globalThis.fetch;
    const cancelled = switchStatus({
      id: "sw-c",
      stage: "cancelled",
      reason: "canceled while draining — nothing was stopped; gufo serves",
      ended_at: "2026-10-02T09:41:20Z",
    });
    const cancel = vi.fn(async () => {
      ctl.current = engineState({ switching: false, switch: cancelled });
      return json(cancelled, 202);
    });
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) =>
        String(input).endsWith("/engine/cancel") ? cancel() : base(input, init),
      ),
    );
    render(<LocalEngineSection />);
    fireEvent.click(await screen.findByRole("button", { name: /nothing has stopped yet/ }));
    await waitFor(() => expect(cancel).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/Change canceled — Gufo still serving/)).toBeInTheDocument();
    // Neutral: no alert, no progress.
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByText(/Step \d of 5/)).toBeNull();
    // The store's beat is back to idle.
    expect(nextDelay()).toBe(ENGINE_POLL_IDLE_MS);
  });

  it("shows a cancel refused past draining as the server's error", async () => {
    stubEngine(engineState({ switching: true, switch: switchStatus({ stage: "draining" }) }));
    const base = globalThis.fetch;
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input, init) =>
        String(input).endsWith("/engine/cancel")
          ? json({ detail: "only a switch that is still draining can be canceled" }, 409)
          : base(input, init),
      ),
    );
    render(<LocalEngineSection />);
    fireEvent.click(await screen.findByRole("button", { name: /nothing has stopped yet/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/still draining can be canceled/);
    // A 409 is not "unsupported": the button stays on offer while it is draining.
    expect(screen.getByRole("button", { name: /nothing has stopped yet/ })).toBeInTheDocument();
  });

  it("shows a decode rate only when the server reports one", async () => {
    stubEngine(engineState({ decode_tps: 38.24 }));
    render(<LocalEngineSection />);
    expect(await screen.findByText("38.2 tok/s")).toBeInTheDocument();
  });

  it("says when it can't reach the engine, keeping the last reading", async () => {
    const ctl = stubEngine(engineState({ gufo_models: undefined, gufo_model: undefined }));
    render(<LocalEngineSection />);
    await screen.findByText("Gufo serving");
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => json({ detail: "supervisor unreachable" }, 502)),
    );
    await act(async () => {
      await refreshEngine();
    });
    expect(screen.getByText(/Can't reach the engine · last read \d\d:\d\d/)).toBeInTheDocument();
    expect(screen.getByText("Gufo serving")).toBeInTheDocument();
    expect(ctl.posts).toEqual([]);
  });

  it("surfaces a refused POST's detail", async () => {
    const ctl = stubEngine(noEngine());
    ctl.postReply = () =>
      json({ detail: "a supervisor one-shot (update) is running; try once it has finished" }, 409);
    render(<LocalEngineSection />);
    const confirm = await armStart();
    fireEvent.click(within(confirm).getByRole("button", { name: "Start Gufo" }));
    await waitFor(() =>
      expect(
        screen
          .getAllByRole("alert")
          .some((a) => /one-shot \(update\) is running/.test(a.textContent ?? "")),
      ).toBe(true),
    );
  });

  it("announces a start it watched finish", async () => {
    const ctl = stubEngine(noEngine());
    ctl.postReply = () => json(switchStatus({ id: "sw-9", stage: "draining" }), 202);
    render(<LocalEngineSection />);
    const confirm = await armStart();
    ctl.current = engineState({
      switch: switchStatus({
        id: "sw-9",
        stage: "done",
        ended_at: "2026-10-02T09:43:10Z",
        smoke: [{ probe: "text", ok: true, detail: "ok" }],
      }),
    });
    fireEvent.click(within(confirm).getByRole("button", { name: "Start Gufo" }));
    expect(await screen.findByText(/Gufo is serving/)).toBeInTheDocument();
    expect(screen.getByText(/smoke test passed/)).toBeInTheDocument();
  });

  it("keeps a confirm armed from elsewhere through a StrictMode remount, and drops it on leaving", async () => {
    stubEngine(noEngine());
    armEngineSwitch("gufo");
    const { unmount } = render(
      <StrictMode>
        <LocalEngineSection />
      </StrictMode>,
    );
    expect(await screen.findByText("Start Gufo?")).toBeInTheDocument();
    await new Promise((r) => setTimeout(r, 10));
    expect(screen.getByText("Start Gufo?")).toBeInTheDocument();
    // Leaving the page drops it.
    unmount();
    await waitFor(() => expect(armedNow()).toBeNull());
  });

  it("says unavailable when the engine can't be read", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => json({ detail: "supervisor unreachable: boom" }, 502)),
    );
    render(<LocalEngineSection />);
    expect(await screen.findByText(/supervisor unreachable: boom/)).toBeInTheDocument();
  });
});

describe("engineGlance", () => {
  const none = new Set<string>();

  it("names the serving engine when all is well", () => {
    expect(engineGlance(engineState(), null, none)).toEqual({ word: "Gufo", tone: "" });
  });

  it("flags a change, a failure and no engine", () => {
    expect(
      engineGlance(engineState({ switching: true, switch: switchStatus() }), null, none),
    ).toEqual({ word: "changing", tone: "warn" });
    const failed = engineState({ switch: switchStatus({ id: "sw-f", stage: "rolled_back" }) });
    expect(engineGlance(failed, null, none)).toEqual({ word: "start failed", tone: "bad" });
    // Dismissed is dismissed on the tile too.
    expect(engineGlance(failed, null, new Set(["sw-f"]))).toEqual({ word: "Gufo", tone: "" });
    expect(
      engineGlance(
        engineState({ running: [], switch: switchStatus({ stage: "failed", no_engine_up: true }) }),
        null,
        none,
      ),
    ).toEqual({ word: "no engine up", tone: "bad" });
    expect(engineGlance(engineState({ consistent: false }), null, none)).toEqual({
      word: "Gufo · not up",
      tone: "warn",
    });
  });

  it("says checking until the first read, and unavailable when reads fail", () => {
    expect(engineGlance(null, null, none)).toEqual({ word: "checking…", tone: "" });
    expect(engineGlance(null, "boom", none)).toEqual({ word: "unavailable", tone: "" });
  });
});
