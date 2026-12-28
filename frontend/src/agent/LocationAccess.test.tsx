import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { HEALTH_ASK_VIEW, waitingAsk } from "./HealthStats";
import {
  LOCATION_ASK_VIEW,
  LOCATION_REPLY,
  type LocationAccess,
  LocationAccessAsk,
  LocationAccessContext,
  LocationAccessSection,
  useLocationAccess,
} from "./LocationAccess";
import { SHARE_WITHHELD_VIEWS } from "./shareMode";
import type { TranscriptMessage } from "./transcript";
import type { AgentSession, ViewPayload } from "./types";
import type { FullBrain } from "./useFullBrain";

afterEach(() => vi.restoreAllMocks());

const CHAT: AgentSession = {
  id: "s1",
  title: "Lunch",
  status: "active",
  agent: "jerv",
  domain_scopes: [],
  subject_ids: [],
  created_at: "2026-12-27T00:00:00Z",
  last_active_at: "2026-12-27T01:00:00Z",
};

const card = (askId: string, view = LOCATION_ASK_VIEW): ViewPayload =>
  ({
    view,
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

function shown(st: Partial<LocationAccess> | null, askId = "a2") {
  const value: LocationAccess | null =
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
    <LocationAccessContext.Provider value={value}>
      <LocationAccessAsk data={{ session_id: "s1", ask_id: askId }} refs={[]} />
    </LocationAccessContext.Provider>,
  );
  return value;
}

describe("location card", () => {
  it("tells its own card from the health one", () => {
    const messages = [msg("assistant", [card("loc"), card("hp", HEALTH_ASK_VIEW)])];
    expect(waitingAsk(messages, LOCATION_ASK_VIEW)).toBe("loc");
    expect(waitingAsk(messages)).toBe("hp");
  });

  it("offers Just once and All chat, and sends the tap", () => {
    const st = shown({});
    expect(screen.getByText("Read your location history?")).toBeInTheDocument();
    expect(screen.getByText(/search the web/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Just once/ }));
    expect(st?.answer).toHaveBeenCalledWith("once");
    fireEvent.click(screen.getByRole("button", { name: /All chat/ }));
    expect(st?.answer).toHaveBeenCalledWith("chat");
  });

  it("reads only once on, for an older card, or with no chat on screen", () => {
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
  });

  it("is withheld from a shared chat", () => {
    expect(SHARE_WITHHELD_VIEWS.has(LOCATION_ASK_VIEW)).toBe(true);
  });
});

describe("useLocationAccess", () => {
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
    const answer = vi.spyOn(api, "answerLocationAccess").mockResolvedValue();
    const brain = fb();
    const { result } = renderHook(() => useLocationAccess(brain, true));
    expect(result.current?.waiting).toBe("a1");
    act(() => result.current?.answer("once"));
    await waitFor(() =>
      expect(brain.send).toHaveBeenCalledWith(LOCATION_REPLY.once, {
        cardAnswer: { kind: "location_once" },
      }),
    );
    expect(answer).toHaveBeenCalledWith("s1", "once");
    expect(brain.reloadSessions).not.toHaveBeenCalled();
  });

  it("All chat reloads the chat's settings", async () => {
    vi.spyOn(api, "answerLocationAccess").mockResolvedValue();
    const brain = fb();
    const { result } = renderHook(() => useLocationAccess(brain, true));
    act(() => result.current?.answer("chat"));
    await waitFor(() =>
      expect(brain.send).toHaveBeenCalledWith(LOCATION_REPLY.chat, {
        cardAnswer: { kind: "location_chat" },
      }),
    );
    expect(brain.reloadSessions).toHaveBeenCalled();
  });

  it("takes a Just once back when Jerv is busy", async () => {
    vi.spyOn(api, "answerLocationAccess").mockResolvedValue();
    const brain = fb({ send: vi.fn(async () => false) } as Partial<FullBrain>);
    const { result } = renderHook(() => useLocationAccess(brain, true));
    act(() => result.current?.answer("once"));
    await waitFor(() => expect(result.current?.error).toMatch(/busy/));
    expect(api.answerLocationAccess).toHaveBeenLastCalledWith("s1", "drop");
  });

  it("is nothing off screen", () => {
    const { result } = renderHook(() => useLocationAccess(fb(), false));
    expect(result.current).toBeNull();
  });
});

describe("LocationAccessSection", () => {
  it("asks first by default and switches from a Jerv chat's Settings", () => {
    const setPolicy = vi.fn();
    render(<LocationAccessSection chat={CHAT} setPolicy={setPolicy} />);
    expect(screen.getByText("Asks first")).toBeInTheDocument();
    fireEvent.click(screen.getByText("Location history"));
    fireEvent.click(screen.getByRole("switch", { name: /location history/ }));
    expect(setPolicy).toHaveBeenCalledWith("s1", { location_access: true });
  });

  it("is absent from a Brain chat and a helper's", () => {
    const { container } = render(
      <>
        <LocationAccessSection chat={{ ...CHAT, agent: "curator" }} setPolicy={vi.fn()} />
        <LocationAccessSection chat={{ ...CHAT, parent_session_id: "p" }} setPolicy={vi.fn()} />
      </>,
    );
    expect(container).toBeEmptyDOMElement();
  });
});
