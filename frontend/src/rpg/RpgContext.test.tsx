import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { RpgGame, RpgThinking } from "../api/client";
import { Line } from "./GameView";
import { RpgContextMeter, RpgContextSheet, fmtTokens } from "./RpgContext";

const LEVELS = ["none", "low", "medium", "high"] as const;
const THINKING: RpgThinking = {
  show: false,
  efforts: {
    gm: { default: "medium", levels: [...LEVELS], override: null },
    seat: { default: "low", levels: [...LEVELS], override: null },
    ask: { default: "low", levels: [...LEVELS], override: null },
    talk: { default: "low", levels: [...LEVELS], override: null },
  },
};

const ctx = (prompt: number, window: number) => ({
  prompt,
  cached: prompt - 500,
  out: 500,
  window,
  effort: "medium",
  model: "qwen4-35b-a3b-q8e-gufo",
  at: "x",
});

function game(context?: RpgGame["state"]["context"]): RpgGame {
  return {
    id: 3,
    campaign_id: 7,
    kind: "starter",
    title: "Dock",
    status: "playing",
    sessions: 1,
    updated_at: "x",
    state: {
      version: 1,
      scene: { title: "Dock", number: 1, summary_so_far: "" },
      spotlight: null,
      seats: [
        { seat: "gm", kind: "persona", persona: "jerv" },
        { seat: "s1", kind: "persona", persona: "crew", sheet: { name: "Ines" } },
        { seat: "s2", kind: "empty" },
      ],
      clocks: [],
      ship: { name: "Kettle" },
      pending: null,
      queued: false,
      budget: { turns: 1, turn_cap: 10, started_at: "x" },
      ...(context ? { context } : {}),
    },
  } as unknown as RpgGame;
}

describe("the game's context meter and sheet", () => {
  it("shows the GM's fill, and a plain label before any call", () => {
    const open = vi.fn();
    const { rerender } = render(<RpgContextMeter game={game()} open={false} onOpen={open} />);
    expect(screen.getByRole("button").textContent).toBe("Context");
    rerender(
      <RpgContextMeter game={game({ gm: ctx(51_700, 524_288) })} open={false} onOpen={open} />,
    );
    expect(screen.getByRole("button").textContent).toBe("GM 52k/524k · 10%");
    fireEvent.click(screen.getByRole("button"));
    expect(open).toHaveBeenCalled();
    expect(fmtTokens(850)).toBe("850");
    expect(fmtTokens(1_048_576)).toBe("1M");
  });

  it("lists each voice and saves the switch and a level", async () => {
    const save = vi.fn(async (body: { show?: boolean }) => ({
      ...THINKING,
      show: body.show ?? false,
    }));
    const changed = vi.fn();
    render(
      <RpgContextSheet
        game={game({ gm: ctx(20_000, 524_288), s1: ctx(4000, 0) })}
        personas={[]}
        thinking={THINKING}
        onThinking={changed}
        onClose={() => {}}
        save={save}
      />,
    );
    expect(screen.getByText(/21k of 524k \(4%\)/)).toBeTruthy();
    expect(screen.getByText(/4\.5k · 3\.5k from cache/)).toBeTruthy();
    fireEvent.click(screen.getByRole("switch", { name: "Show thinking" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith({ show: true }));
    await waitFor(() => expect(changed).toHaveBeenCalled());
    const gm = screen.getByRole("radiogroup", { name: "GM thinking" });
    fireEvent.click(gm.querySelectorAll("button")[3] as HTMLButtonElement);
    await waitFor(() => expect(save).toHaveBeenCalledWith({ efforts: { gm: "high" } }));
    // Picking the shipped level clears the override rather than pinning it.
    fireEvent.click(gm.querySelectorAll("button")[2] as HTMLButtonElement);
    await waitFor(() => expect(save).toHaveBeenCalledWith({ efforts: { gm: null } }));
  });
});

describe("a model's thinking in the game", () => {
  it("shows only while the owner has it on, and never a guest's empty copy", () => {
    const thought = {
      t: "thought",
      seat: "s1",
      kind: "reply",
      effort: "low",
      text: "Ines first.",
      at: "x",
    } as const;
    const { container, rerender } = render(
      <Line entry={thought} game={game()} personas={[]} showThinking={false} />,
    );
    expect(container.textContent).toBe("");
    rerender(<Line entry={thought} game={game()} personas={[]} showThinking />);
    expect(container.textContent).toContain("thinking (answering a crewmate) · low");
    expect(container.textContent).toContain("Ines first.");
    rerender(
      <Line
        entry={{ t: "thought", seat: "gm", at: "x" }}
        game={game()}
        personas={[]}
        showThinking
      />,
    );
    expect(container.textContent).toBe("");
  });

  it("names who a crewmate's answer is for", () => {
    const { container } = render(
      <Line
        entry={{ t: "speech", seat: "gm", text: "On it.", reply_to: "s1", at: "x" }}
        game={game()}
        personas={[]}
      />,
    );
    expect(container.textContent).toContain("→ Ines");
  });
});
