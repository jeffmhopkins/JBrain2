import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import type { EngineState } from "../api/client";
import { type EngineSnapshot, resetEngineStore, setEngineState } from "../engineState";
import { EngineBanner, engineBanners } from "./EngineBanner";
import { GUFO, engineState, switchStatus } from "./engineFixtures";

function snap(over: Partial<EngineSnapshot> = {}): EngineSnapshot {
  return {
    state: engineState(),
    error: null,
    lastOk: null,
    armed: null,
    dismissed: new Set(),
    focus: false,
    ...over,
  };
}

const gufoOn = engineState({
  switch: switchStatus({ stage: "done", ended_at: "2026-10-02T00:24:00Z" }),
});

beforeEach(() => resetEngineStore());
afterEach(() => resetEngineStore());

describe("engineBanners", () => {
  it("is silent with nothing running", () => {
    expect(engineBanners(snap())).toEqual([]);
    expect(engineBanners(snap({ state: null }))).toEqual([]);
  });

  it("is silent while Gufo serves normally", () => {
    expect(engineBanners(snap({ state: gufoOn }))).toEqual([]);
  });

  it("is amber and live while Gufo restarts", () => {
    const [b] = engineBanners(
      snap({
        state: engineState({ switching: true, switch: switchStatus({ stage: "stopping" }) }),
      }),
    );
    expect(b?.tone).toBe("amber");
    expect(b?.live).toBe(true);
    expect(b?.title).toBe("Starting Gufo");
    expect(b?.detail).toMatch(/stop gufo · local AI paused/);
    expect(b?.title).not.toMatch(/Switch|Pooled|Standard/);
  });

  it("names the build it is loading, not its id", () => {
    const q8e = { ...GUFO, quant: "UD-Q4_K_XL + Q8 engram" };
    const sw = switchStatus({ stage: "loading", model: q8e.id });
    const state = engineState({ switching: true, switch: sw, gufo_models: [q8e] });
    const [b] = engineBanners(snap({ state }));
    expect(b?.title).toBe("Loading Qwen4 35B-A3B Q8 engram");
    expect(b?.detail).toBe("load qwen4 35b-a3b q8 engram · local AI paused");
  });

  it("is rose after a rollback until that switch is dismissed", () => {
    const sw = switchStatus({
      id: "sw-7",
      stage: "rolled_back",
      model: "qwen3.8-flash-next-gufo",
      flash_model: "qwen3.8-flash-next-gufo",
      flash_model_previous: GUFO.id,
    });
    const state = engineState({ switch: sw });
    const [b] = engineBanners(snap({ state }));
    expect(b?.tone).toBe("rose");
    expect(b?.title).toBe("Loading qwen3.8-flash-next-gufo failed");
    expect(b?.detail).toBe("rolled back to Qwen4 35B-A3B");
    expect(b?.dismiss).toBeDefined();
    expect(engineBanners(snap({ state, dismissed: new Set(["sw-7"]) }))).toEqual([]);
  });

  it("flags a strip read from a state the api can no longer confirm", () => {
    const state = engineState({ switching: true, switch: switchStatus({ stage: "starting" }) });
    const [b] = engineBanners(snap({ state, error: "Request failed: 502" }));
    expect(b?.detail).toMatch(/ · can't reach the engine$/);
    const [fresh] = engineBanners(snap({ state }));
    expect(fresh?.detail).not.toMatch(/can't reach/);
  });

  it("is silent after a cancel — neither amber nor rose", () => {
    const state = engineState({ switching: false, switch: switchStatus({ stage: "cancelled" }) });
    expect(engineBanners(snap({ state }))).toEqual([]);
  });

  it("is rose and not dismissable while no local engine is up", () => {
    const sw = switchStatus({ stage: "failed", no_engine_up: true });
    const [b] = engineBanners(snap({ state: engineState({ running: [], switch: sw }) }));
    expect(b?.tone).toBe("rose");
    expect(b?.title).toBe("No local engine is up");
    expect(b?.dismiss).toBeUndefined();
    // The flag outlives the outage on the switch record; what runs now decides.
    const [after] = engineBanners(snap({ state: engineState({ switch: sw }) }));
    expect(after?.title).toBe("Starting Gufo failed");
  });

  it("adds an amber strip for a debug hold", () => {
    const held = engineBanners(
      snap({
        state: engineState({
          admission: { closed: true, reason: "debug: tool-probe sweep", until: null },
        }),
      }),
    );
    expect(held.map((b) => [b.tone, b.detail])).toEqual([["amber", "debug: tool-probe sweep"]]);
    // Shows on its own while Gufo serves normally (that state has no strip).
    expect(
      engineBanners(
        snap({
          state: { ...gufoOn, admission: { closed: true, reason: "debug: hold", until: null } },
        }),
      ).map((b) => b.tone),
    ).toEqual(["amber"]);
    // The retired perplexity job draws nothing, whatever an older server still sends.
    expect(
      engineBanners(
        snap({ state: { ...gufoOn, perplexity_running: true } as unknown as EngineState }),
      ).map((b) => b.title),
    ).toEqual([]);
  });
});

describe("EngineBanner", () => {
  it("renders nothing until the store has a reading", () => {
    const { container } = render(<EngineBanner />);
    expect(container).toBeEmptyDOMElement();
  });

  it("dismisses a rollback strip", () => {
    render(<EngineBanner />);
    act(() =>
      setEngineState(engineState({ switch: switchStatus({ id: "sw-8", stage: "rolled_back" }) })),
    );
    expect(screen.getByText("Starting Gufo failed")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText("Starting Gufo failed")).toBeNull();
  });
});
