import { describe, expect, it } from "vitest";
import { answeredAsks, storedCardAnswer } from "./cardAnswers";
import type { TranscriptMessage } from "./transcript";
import type { ViewPayload } from "./types";

const msg = (
  role: "user" | "assistant",
  over: Partial<TranscriptMessage> = {},
): TranscriptMessage =>
  ({
    role,
    text: "",
    tools: [],
    views: [],
    streaming: false,
    reasoning: "",
    thinking: false,
    ...over,
  }) as TranscriptMessage;

const ask = (id: string): ViewPayload =>
  ({
    view: "health_stats_ask",
    surface: "inline",
    refs: [],
    data: { ask_id: id },
  }) as unknown as ViewPayload;

describe("card answers", () => {
  it("reads a turn's mark, and only a known one", () => {
    expect(storedCardAnswer({ card_answer: "widget_allow" }, "anything")).toBe("widget_allow");
    expect(storedCardAnswer({ card_answer: "drop_tables" }, "hi")).toBeUndefined();
    expect(storedCardAnswer(null, "How was my sleep?")).toBeUndefined();
  });

  it("knows an older chat's card bubbles by their exact words", () => {
    expect(storedCardAnswer(null, "Go ahead and read my health statistics in this chat.")).toBe(
      "health_chat",
    );
    expect(storedCardAnswer(null, "Go ahead and read my location history, just this once.")).toBe(
      "location_once",
    );
    expect(storedCardAnswer(null, "I allowed the widget falcon9-next-launch. Run it.")).toBe(
      "widget_allow",
    );
    // The owner's own words, even close ones, stay his.
    expect(storedCardAnswer(null, "Go ahead and read my health statistics.")).toBeUndefined();
    expect(storedCardAnswer(null, "I allowed the widget. Run it.")).toBeUndefined();
  });

  it("pairs each card with the tap that followed it", () => {
    const answered = answeredAsks(
      [
        msg("assistant", { views: [ask("a1")] }),
        msg("user", { cardAnswer: "health_once" }),
        msg("assistant", { views: [ask("a2")] }),
        msg("user", { text: "never mind" }),
        msg("assistant", { views: [ask("a3")] }),
        msg("user", { cardAnswer: "health_chat" }),
      ],
      "health_stats_ask",
      "health",
    );
    expect([...answered]).toEqual([
      ["a1", "once"],
      ["a3", "chat"],
    ]);
  });
});
