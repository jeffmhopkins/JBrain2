import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import {
  HEALTH_ASK_VIEW,
  HEALTH_REPLY,
  type HealthStats,
  HealthStatsAsk,
  HealthStatsContext,
  HealthStatsSection,
  useHealthStats,
  waitingAsk,
} from "./HealthStats";
import { SHARE_WITHHELD_VIEWS } from "./shareMode";
import type { TranscriptMessage } from "./transcript";
import type { AgentSession, ViewPayload } from "./types";
import type { FullBrain } from "./useFullBrain";

afterEach(() => vi.restoreAllMocks());

const CHAT: AgentSession = {
  id: "s1",
  title: "Sleep",
  status: "active",
  agent: "jerv",
  domain_scopes: [],
  subject_ids: [],
  created_at: "2026-12-27T00:00:00Z",
  last_active_at: "2026-12-27T01:00:00Z",
};

const card = (askId: string): ViewPayload =>
  ({
    view: HEALTH_ASK_VIEW,
    surface: "inline",
    refs: [],
    data: { session_id: "s1", ask_id: askId },
  }) as unknown as ViewPayload;

const msg = (role: "user" | "assistant", views: ViewPayload[] = []): TranscriptMessage =>
  ({
    role,
    text: "",
    tools: [],
    views,
    streaming: false,
    reasoning: "",
    thinking: false,
  }) as unknown as TranscriptMessage;

function shown(st: Partial<HealthStats> | null, askId = "a2") {
  const value: HealthStats | null =
    st === null
      ? null
      : {
          chatId: "s1",
          on: false,
          waiting: "a2",
          answered: new Map(),
          busy: false,
          error: "",
          answer: vi.fn(),
          ...st,
        };
  render(
    <HealthStatsContext.Provider value={value}>
      <HealthStatsAsk data={{ session_id: "s1", ask_id: askId }} refs={[]} />
    </HealthStatsContext.Provider>,
  );
  return value;
}

describe("health statistics card", () => {
  it("only the newest card, with no message from the owner after it, still answers", () => {
    expect(
      waitingAsk([msg("assistant", [card("a1")]), msg("user"), msg("assistant", [card("a2")])]),
    ).toBe("a2");
    expect(waitingAsk([msg("assistant", [card("a1")]), msg("user")])).toBeNull();
    expect(waitingAsk([])).toBeNull();
  });

  it("offers Just once and All chat, and sends the tap", () => {
    const st = shown({});
    expect(screen.getByText("Needs your OK")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Just once/ }));
    expect(st?.answer).toHaveBeenCalledWith("once");
    fireEvent.click(screen.getByRole("button", { name: /All chat/ }));
    expect(st?.answer).toHaveBeenCalledWith("chat");
  });

  it("reads only, once answered, on, an older card or another chat's", () => {
    shown({ on: true });
    expect(screen.getByText("On in this chat")).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("says what the owner chose once he tapped", () => {
    shown({ waiting: null, answered: new Map([["a2", "once" as const]]) });
    expect(screen.getByText("Allowed once")).toBeInTheDocument();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("says Allowed in this chat after All chat, once the switch is off again", () => {
    shown({ waiting: null, answered: new Map([["a2", "chat" as const]]) });
    expect(screen.getByText("Allowed in this chat")).toBeInTheDocument();
  });

  it("an older card has no buttons", () => {
    shown({}, "a1");
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.getByText("Asked")).toBeInTheDocument();
  });

  it("with no chat on screen, the card only reads", () => {
    shown(null);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("is withheld from a shared chat", () => {
    expect(SHARE_WITHHELD_VIEWS.has(HEALTH_ASK_VIEW)).toBe(true);
  });
});

describe("useHealthStats", () => {
  function fb(over: Partial<FullBrain> = {}): FullBrain {
    return {
      active: CHAT,
      messages: [msg("assistant", [card("a1")])],
      send: vi.fn(async () => true),
      reloadSessions: vi.fn(),
      ...over,
    } as unknown as FullBrain;
  }

  it("Just once answers the box, then starts the reply in his words", async () => {
    const answer = vi.spyOn(api, "answerHealthStats").mockResolvedValue();
    const brain = fb();
    const { result } = renderHook(() => useHealthStats(brain, true));
    expect(result.current?.waiting).toBe("a1");
    act(() => result.current?.answer("once"));
    await waitFor(() =>
      expect(brain.send).toHaveBeenCalledWith(HEALTH_REPLY.once, {
        cardAnswer: { kind: "health_once" },
      }),
    );
    expect(answer).toHaveBeenCalledWith("s1", "once");
    expect(brain.reloadSessions).not.toHaveBeenCalled();
  });

  it("All chat turns the switch on and reloads the chat's settings", async () => {
    vi.spyOn(api, "answerHealthStats").mockResolvedValue();
    const brain = fb();
    const { result } = renderHook(() => useHealthStats(brain, true));
    act(() => result.current?.answer("chat"));
    await waitFor(() =>
      expect(brain.send).toHaveBeenCalledWith(HEALTH_REPLY.chat, {
        cardAnswer: { kind: "health_chat" },
      }),
    );
    expect(brain.reloadSessions).toHaveBeenCalled();
  });

  it("says so when Jerv is busy", async () => {
    vi.spyOn(api, "answerHealthStats").mockResolvedValue();
    const brain = fb({ send: vi.fn(async () => false) } as Partial<FullBrain>);
    const { result } = renderHook(() => useHealthStats(brain, true));
    act(() => result.current?.answer("once"));
    await waitFor(() => expect(result.current?.error).toMatch(/busy/));
    expect(api.answerHealthStats).toHaveBeenLastCalledWith("s1", "drop");
  });

  it("is nothing off screen", () => {
    const { result } = renderHook(() => useHealthStats(fb(), false));
    expect(result.current).toBeNull();
  });
});

describe("HealthStatsSection", () => {
  it("is off by default and switches from the chat's Settings", () => {
    const setPolicy = vi.fn();
    render(<HealthStatsSection chat={CHAT} setPolicy={setPolicy} />);
    fireEvent.click(screen.getByRole("button", { name: /Health statistics/ }));
    const sw = screen.getByRole("switch", { name: "Read health statistics in this chat" });
    expect(sw).toHaveAttribute("aria-checked", "false");
    fireEvent.click(sw);
    expect(setPolicy).toHaveBeenCalledWith("s1", { health_stats: true });
  });

  it("has a Food log switch under it, on by default and covered while health is on", () => {
    const setPolicy = vi.fn();
    const { unmount } = render(<HealthStatsSection chat={CHAT} setPolicy={setPolicy} />);
    expect(screen.getByText("Food log only")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Health statistics/ }));
    const food = screen.getByRole("switch", { name: "Read the food log in this chat" });
    expect(food).toHaveAttribute("aria-checked", "true");
    fireEvent.click(food);
    expect(setPolicy).toHaveBeenCalledWith("s1", { food_log: false });
    unmount();
    render(
      <HealthStatsSection
        chat={{ ...CHAT, health_stats: true, food_log: false }}
        setPolicy={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /Health statistics/ }));
    const covered = screen.getByRole("switch", { name: "Read the food log in this chat" });
    expect(covered).toHaveAttribute("aria-checked", "true");
    expect(covered).toBeDisabled();
  });

  it("reads Asks first with the food log switched off too", () => {
    render(<HealthStatsSection chat={{ ...CHAT, food_log: false }} setPolicy={vi.fn()} />);
    expect(screen.getByText("Asks first")).toBeInTheDocument();
  });

  it("reads On when the chat's switch is on, and is not drawn for a helper's chat", () => {
    const { unmount } = render(
      <HealthStatsSection chat={{ ...CHAT, health_stats: true }} setPolicy={vi.fn()} />,
    );
    expect(screen.getByText("On")).toBeInTheDocument();
    unmount();
    render(<HealthStatsSection chat={{ ...CHAT, parent_session_id: "p" }} setPolicy={vi.fn()} />);
    expect(screen.queryByText("Health statistics")).toBeNull();
  });
});
