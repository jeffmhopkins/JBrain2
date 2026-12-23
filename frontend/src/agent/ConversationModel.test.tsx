import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactElement } from "react";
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

// The level sits in the sheet the Reasoning row opens, so a test opens it first.
async function renderOpen(ui: ReactElement) {
  render(ui);
  fireEvent.click(await screen.findByRole("button", { name: /^Reasoning/ }));
}

describe("ConversationModel", () => {
  it("lists no models: a chat runs on the default route", async () => {
    await renderOpen(<ConversationModel effort={null} onChooseEffort={noop} />);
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
    await renderOpen(<ConversationModel effort={null} onChooseEffort={noop} />);
    await screen.findByRole("button", { name: /\(default\)/ });

    // agent.turn's effective effort (medium) carries the "(default)" marker and reads as
    // the pressed pill while no override is set; there is no "Auto" pill.
    expect(screen.queryByRole("button", { name: "Auto" })).not.toBeInTheDocument();
    const pick = screen.getByRole("group", { name: "Reasoning level" });
    const def = within(pick).getByRole("button", { name: /Medium/ });
    expect(def).toHaveTextContent("(default)");
    expect(def).toHaveAttribute("aria-pressed", "true");
  });

  it("sets a reasoning level for the chat", async () => {
    const onChooseEffort = vi.fn();
    await renderOpen(<ConversationModel effort={null} onChooseEffort={onChooseEffort} />);
    await screen.findByRole("button", { name: /\(default\)/ });

    fireEvent.click(screen.getByRole("button", { name: "High" }));
    expect(onChooseEffort).toHaveBeenCalledWith("high");
  });

  it("reflects the active effort and clears it via the (default) pill", async () => {
    const onChooseEffort = vi.fn();
    await renderOpen(<ConversationModel effort="high" onChooseEffort={onChooseEffort} />);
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

  it("shows the picked level on its row, in the accent when it isn't the default", async () => {
    render(<ConversationModel effort="high" onChooseEffort={noop} />);
    const row = await screen.findByRole("button", { name: /^Reasoning/ });
    expect(row).toHaveTextContent("High");
    expect(row.querySelector(".cp-line-v")).toHaveClass("changed");
  });

  describe("while Gufo serves", () => {
    function gufoSettings(effective: string | null, modelDefault?: string, spec?: string) {
      return {
        local_models: [
          { id: "gpt-oss-120b", label: "GPT-OSS 120B", loaded: true, supports_reasoning: true },
        ],
        tasks: [
          {
            id: "agent.turn",
            reasoning_effort: "medium",
            effective_spec: spec ?? "local:qwen4-35b-a3b-q8e-gufo",
          },
        ],
        reasoning_default: "low",
        engine_efforts: {
          gufo: {
            label: "Gufo",
            active: true,
            levels: ["none", "low", "medium", "high"],
            ...(modelDefault === undefined ? {} : { model_default: modelDefault }),
            level: effective,
            effective,
          },
        },
      };
    }

    async function markedPill(settings: unknown) {
      vi.mocked(api.getLlmSettings).mockResolvedValueOnce(settings as never);
      await renderOpen(<ConversationModel effort={null} onChooseEffort={noop} />);
      await screen.findByRole("button", { name: /\(default\)/ });
      return screen.getByRole("button", { name: /\(default\)/ });
    }

    it("marks the engine's one level, not the routing pick's effort", async () => {
      expect(await markedPill(gufoSettings("low"))).toHaveTextContent("Low");
    });

    it("marks the model's own default when the engine sends no level", async () => {
      expect(await markedPill(gufoSettings(null, "high"))).toHaveTextContent("High");
    });

    it("keeps the routing pick's effort when agent.turn stays off the box", async () => {
      expect(await markedPill(gufoSettings("low", "high", "off-box:retired"))).toHaveTextContent(
        "Medium",
      );
    });

    it("offers only the levels the engine's model honors", async () => {
      const settings = gufoSettings(null, "medium");
      settings.engine_efforts.gufo.levels = ["none", "low", "medium"];
      await markedPill(settings);
      expect(screen.queryByRole("button", { name: "High" })).not.toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Low" })).toBeInTheDocument();
    });

    it("still marks a stored default the model no longer offers", async () => {
      const settings = gufoSettings("high", "medium");
      settings.engine_efforts.gufo.levels = ["none", "low", "medium"];
      expect(await markedPill(settings)).toHaveTextContent("High");
    });

    it("keeps a picked level the model no longer offers, so it can be cleared", async () => {
      const settings = gufoSettings(null, "medium");
      settings.engine_efforts.gufo.levels = ["none", "low", "medium"];
      vi.mocked(api.getLlmSettings).mockResolvedValueOnce(settings as never);
      await renderOpen(<ConversationModel effort="high" onChooseEffort={noop} />);
      await screen.findByRole("button", { name: /\(default\)/ });
      expect(screen.getByRole("button", { name: "High" })).toHaveAttribute("aria-pressed", "true");
    });
  });
});
