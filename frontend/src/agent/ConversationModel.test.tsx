import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { ConversationModel } from "./ConversationModel";

// The level reads agent.turn's effective effort (the "(default)" marker) from the live client.
// agent.turn reasons at medium here, so the level control is drawn.
vi.mock("../api/client", () => ({
  api: {
    getLlmSettings: vi.fn(async () => ({
      local_models: [
        { id: "gpt-oss-120b", label: "GPT-OSS 120B", loaded: true, supports_reasoning: true },
        { id: "qwen3-vl-30b", label: "Qwen3-VL 30B", loaded: false, supports_reasoning: false },
      ],
      tasks: [{ id: "agent.turn", reasoning_effort: "medium" }],
      reasoning_default: "low",
    })),
  },
}));

const noop = () => {};

describe("ConversationModel", () => {
  it("lists no models: a chat runs on the default route", async () => {
    render(<ConversationModel effort={null} onChooseEffort={noop} />);
    await screen.findByRole("button", { name: /\(default\)/ });
    expect(screen.queryByText("GPT-OSS 120B")).not.toBeInTheDocument();
    expect(screen.queryByText("Automatic")).not.toBeInTheDocument();
  });

  it("draws no level when the default route doesn't reason", async () => {
    vi.mocked(api.getLlmSettings).mockResolvedValueOnce({
      local_models: [],
      tasks: [{ id: "agent.turn", reasoning_effort: null }],
      reasoning_default: "low",
    } as never);
    render(<ConversationModel effort={null} onChooseEffort={noop} />);
    await waitFor(() => expect(api.getLlmSettings).toHaveBeenCalled());
    expect(screen.queryByText("Reasoning")).not.toBeInTheDocument();
  });

  it("marks the route's default level and selects it absent an override", async () => {
    render(<ConversationModel effort={null} onChooseEffort={noop} />);
    await screen.findByRole("button", { name: /\(default\)/ });

    // agent.turn's effective effort (medium) carries the "(default)" marker and reads as
    // the pressed pill while no override is set; there is no "Auto" pill.
    expect(screen.queryByRole("button", { name: "Auto" })).not.toBeInTheDocument();
    const def = screen.getByRole("button", { name: /Medium/ });
    expect(def).toHaveTextContent("(default)");
    expect(def).toHaveAttribute("aria-pressed", "true");
  });

  it("sets a reasoning level for the chat", async () => {
    const onChooseEffort = vi.fn();
    render(<ConversationModel effort={null} onChooseEffort={onChooseEffort} />);
    await screen.findByRole("button", { name: /\(default\)/ });

    fireEvent.click(screen.getByRole("button", { name: "High" }));
    expect(onChooseEffort).toHaveBeenCalledWith("high");
  });

  it("reflects the active effort and clears it via the (default) pill", async () => {
    const onChooseEffort = vi.fn();
    render(<ConversationModel effort="high" onChooseEffort={onChooseEffort} />);
    await screen.findByRole("button", { name: /\(default\)/ });
    // The active override reads as pressed.
    expect(screen.getByRole("button", { name: "High" })).toHaveAttribute("aria-pressed", "true");

    // Tapping a different level applies it; tapping the "(default)"-marked pill clears
    // the override so the route's own effort applies again.
    fireEvent.click(screen.getByRole("button", { name: "Low" }));
    expect(onChooseEffort).toHaveBeenCalledWith("low");
    fireEvent.click(screen.getByRole("button", { name: /Medium/ }));
    expect(onChooseEffort).toHaveBeenLastCalledWith(null);
  });

  describe("while Gufo serves", () => {
    function gufoSettings(effective: string | null, applies = true, modelDefault?: string) {
      return {
        local_models: [
          { id: "gpt-oss-120b", label: "GPT-OSS 120B", loaded: true, supports_reasoning: true },
        ],
        tasks: [{ id: "agent.turn", reasoning_effort: "medium" }],
        reasoning_default: "low",
        engine_efforts: {
          gufo: {
            label: "Gufo",
            active: true,
            levels: ["none", "low", "medium", "high"],
            ...(modelDefault === undefined ? {} : { model_default: modelDefault }),
            tiers: [],
            tasks: [
              {
                id: "agent.turn",
                tier: "medium",
                level: effective,
                fallback: null,
                fallback_source: "standard",
                effective,
                applies,
              },
            ],
          },
        },
      };
    }

    async function markedPill(settings: unknown) {
      vi.mocked(api.getLlmSettings).mockResolvedValueOnce(settings as never);
      render(<ConversationModel effort={null} onChooseEffort={noop} />);
      await screen.findByRole("button", { name: /\(default\)/ });
      return screen.getByRole("button", { name: /\(default\)/ });
    }

    it("marks the engine's level for agent.turn, not the routing pick's effort", async () => {
      expect(await markedPill(gufoSettings("low"))).toHaveTextContent("Low");
    });

    it("marks the model's own default when the engine sends no level", async () => {
      expect(await markedPill(gufoSettings(null, true, "high"))).toHaveTextContent("High");
    });

    it("keeps the routing pick's effort when agent.turn stays on a cloud model", async () => {
      expect(await markedPill(gufoSettings("low", false, "high"))).toHaveTextContent("Medium");
    });

    it("offers only the levels the engine's model honors", async () => {
      const settings = gufoSettings(null, true, "medium");
      settings.engine_efforts.gufo.levels = ["none", "low", "medium"];
      await markedPill(settings);
      expect(screen.queryByRole("button", { name: "High" })).not.toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Low" })).toBeInTheDocument();
    });

    it("still marks a stored default the model no longer offers", async () => {
      const settings = gufoSettings("high", true, "medium");
      settings.engine_efforts.gufo.levels = ["none", "low", "medium"];
      expect(await markedPill(settings)).toHaveTextContent("High");
    });

    it("keeps a picked level the model no longer offers, so it can be cleared", async () => {
      const settings = gufoSettings(null, true, "medium");
      settings.engine_efforts.gufo.levels = ["none", "low", "medium"];
      vi.mocked(api.getLlmSettings).mockResolvedValueOnce(settings as never);
      render(<ConversationModel effort="high" onChooseEffort={noop} />);
      await screen.findByRole("button", { name: /\(default\)/ });
      expect(screen.getByRole("button", { name: "High" })).toHaveAttribute("aria-pressed", "true");
    });
  });
});
