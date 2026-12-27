import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../api/client";
import type { NoteActions } from "../notes/useNoteActions";
import type { NotesController } from "../notes/useNotes";
import { HomeScreen } from "../screens/HomeScreen";
import { PastChatsFound, SearchableSwitch, dropUnshownChats, latestAsk } from "./PastChats";
import { Markdown } from "./markdown";
import { OpenChatContext, askThisChat, withoutChatLinks } from "./openChat";
import { ShareModeContext } from "./shareMode";
import { speakable } from "./speakable";
import { stepLabel } from "./toolSummary";
import type { AgentSession, ChatEvent, ChatRequest, PastChatAsk, ViewPayload } from "./types";
import type { FullBrainDeps } from "./useFullBrain";
import { ToolView } from "./views/registry";

const CHAT: AgentSession = {
  id: "s1",
  title: "Porch repaint",
  status: "active",
  agent: "jerv",
  domain_scopes: [],
  subject_ids: [],
  created_at: "2026-12-21T00:00:00Z",
  last_active_at: "2026-12-21T01:00:00Z",
  turn_count: 1,
  searchable: true,
  search_eligible: true,
  can_search_chats: true,
  past_chats_allowed: false,
};
const OLD: AgentSession = {
  ...CHAT,
  id: "old",
  title: "Porch paint",
  last_active_at: "2026-12-07",
};

const view = (name: string, data: Record<string, unknown>): ViewPayload =>
  ({ view: name, surface: "inline", refs: [], data }) as unknown as ViewPayload;

/** The box: one chat in which jerv has asked, and what each answer makes of it. */
function box(over: { chat?: Partial<AgentSession>; ask?: Partial<PastChatAsk> } = {}) {
  let sessions = [{ ...CHAT, ...over.chat }, OLD];
  let ask: PastChatAsk = {
    id: "a1",
    session_id: "s1",
    words: "porch paint",
    answer: null,
    state: "waiting",
    ...over.ask,
  };
  const sent: ChatRequest[] = [];
  let finish: (() => void) | null = null;
  let hold = false;
  let stored = false;
  let refuse: unknown = null;
  vi.spyOn(api, "pastChatAsk").mockImplementation(async () => ask);
  const answer = vi.spyOn(api, "answerPastChatAsk").mockImplementation(async (_id, given) => {
    ask = { ...ask, answer: given, state: "ready" };
    if (given === "chat") sessions = sessions.map((s) => ({ ...s, past_chats_allowed: true }));
    return ask;
  });
  // The box ends the grant and marks the ask that gave it stopped.
  const stop = vi.spyOn(api, "stopPastChats").mockImplementation(async () => {
    sessions = sessions.map((s) => ({ ...s, past_chats_allowed: false }));
    if (ask.answer === "chat") ask = { ...ask, state: "stopped" };
  });
  const searchable = vi.fn(async (id: string, on: boolean) => {
    sessions = sessions.map((s) => (s.id === id ? { ...s, searchable: on } : s));
  });
  const deps = {
    listSessions: async () => sessions,
    createSession: vi.fn(),
    async *chat(body: ChatRequest): AsyncGenerator<ChatEvent> {
      sent.push(body);
      if (refuse) throw refuse;
      yield { type: "run", run_id: "r1" } as ChatEvent;
      if (hold)
        await new Promise<void>((done) => {
          finish = done;
        });
      ask = { ...ask, state: "done" };
      yield { type: "text_delta", text: "Sage Gray." };
      yield { type: "done", stop_reason: "end_turn" };
    },
    chatResume: async function* () {},
    sessionLiveRun: vi.fn(async () => null),
    cancelChatRun: async () => {},
    stopChatHelper: async () => {},
    getTranscript: async (id: string) =>
      id === "s1"
        ? [
            { role: "user", content: "search my past chats", tools: [], attachments: [] },
            {
              role: "assistant",
              content: "I need your OK first.",
              tools: [
                {
                  id: "t1",
                  name: "search_chats",
                  args: { words: "porch paint" },
                  ok: true,
                  summary: "asked",
                  sources: [],
                  view: view("past_chats_ask", { ask_id: "a1", words: "porch paint" }),
                },
              ],
            },
            ...(stored
              ? [{ role: "assistant", content: "Sage Gray, stored.", tools: [], attachments: [] }]
              : []),
          ]
        : [{ role: "user", content: "satin for the porch", tools: [], attachments: [] }],
    renameSession: async () => {},
    deleteSession: async () => {},
    archiveSession: async () => {},
    unarchiveSession: async () => {},
    rescopeSession: async () => {},
    setSessionSearchable: searchable,
    uploadChatAttachment: vi.fn(),
    getChatCapabilities: async () => ({
      supports_vision: false,
      can_analyze_images: false,
      context_window: 1000,
    }),
  } as unknown as FullBrainDeps;
  const open = () =>
    render(
      <HomeScreen
        notes={{ notes: [], items: [], loading: false, error: null } as unknown as NotesController}
        actions={{} as NoteActions}
        onOpenNote={vi.fn()}
        onOpenSearch={vi.fn()}
        onOpenLauncher={vi.fn()}
        onOpenRadio={vi.fn()}
        onOpenVitals={vi.fn()}
        fbDeps={deps}
      />,
    );
  return {
    open,
    sent,
    answer,
    stop,
    searchable,
    refuseWith: (err: unknown) => {
      refuse = err;
    },
    holdReply: () => {
      hold = true;
      return () => finish?.();
    },
    /** The reply ran, but this screen never heard: its response was lost. */
    loseReply: () => {
      refuse = new TypeError("network");
    },
    setAsk: (over: Partial<PastChatAsk>) => {
      ask = { ...ask, ...over };
    },
    setChat: (over: Partial<AgentSession>) => {
      sessions = sessions.map((s) => (s.id === "s1" ? { ...s, ...over } : s));
    },
    store: () => {
      stored = true;
    },
  };
}

/** Jerv's ask, in the chat where it asked. */
const card = async () =>
  (await screen.findByText("Search your past chats?")).closest(".pc-card") as HTMLElement;
const receipt = async (text: RegExp) =>
  (
    await screen.findByText(
      (_, el) =>
        el?.classList.contains("pc-receipt-txt") === true && text.test(el.textContent ?? ""),
    )
  ).closest(".pc-receipt") as HTMLElement;

/** The left swipe across the composer's tabs opens the chat panel; then one of its tabs. */
async function panelTab(name: string): Promise<HTMLElement> {
  const row = document.querySelector(".omnibox .seg-row") as Element;
  fireEvent.touchStart(row, { touches: [{ clientX: 200, clientY: 40 }] });
  fireEvent.touchEnd(row, { changedTouches: [{ clientX: 90, clientY: 44 }] });
  fireEvent.click(await screen.findByRole("tab", { name, hidden: true }));
  return document.querySelector(".panel.right .cp") as HTMLElement;
}

/** Each setting is one row of the tab; its controls sit in the sheet the row opens. */
function openRow(tab: HTMLElement, name: RegExp): void {
  fireEvent.click(within(tab).getByRole("button", { name, hidden: true }));
}

beforeEach(() => {
  vi.restoreAllMocks();
  localStorage.clear();
});

describe("asking to search past chats", () => {
  it("asks in the chat, with no pill and no pop-up", async () => {
    const b = box();
    b.open();
    expect(within(await card()).getByText("porch paint")).toBeInTheDocument();
    expect(within(await card()).getByText("Needs your OK")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Past chats/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(b.answer).not.toHaveBeenCalled();
    expect(b.sent).toEqual([]);
  });

  it.each([
    [/This reply only/, "once", /Allowed for one reply/],
    [/rest of this chat/, "chat", /Allowed for the rest of this chat/],
    [/Don’t allow/, "no", /Not allowed/],
  ])(
    "%s starts jerv's reply with that answer, then folds to its receipt",
    async (name, given, after) => {
      const b = box();
      b.open();
      fireEvent.click(within(await card()).getByRole("button", { name }));
      expect(await screen.findByText("Sage Gray.")).toBeInTheDocument();
      expect(b.answer).toHaveBeenCalledWith("a1", given);
      expect(b.sent).toHaveLength(1);
      expect(b.sent[0]).toMatchObject({ session_id: "s1", message: "", chat_search_ask: "a1" });
      expect(document.querySelectorAll(".bubble.me")).toHaveLength(1);
      expect(await receipt(after)).toBeInTheDocument();
      expect(screen.queryByText("Search your past chats?")).not.toBeInTheDocument();
    },
  );

  it("offers Continue when the reply never started", async () => {
    const b = box();
    b.refuseWith(new ApiError(409, "a turn is already running for this session"));
    b.open();
    fireEvent.click(within(await card()).getByRole("button", { name: /This reply only/ }));
    const go = await waitFor(() => {
      const button = screen.getByRole("button", { name: "Continue" });
      expect(button).toBeEnabled();
      return button;
    });
    // The empty reply is taken back rather than left waiting on nothing.
    expect(document.querySelectorAll(".bubble.ai")).toHaveLength(1);
    b.refuseWith(null);
    fireEvent.click(go);
    expect(await screen.findByText("Sage Gray.")).toBeInTheDocument();
    expect(b.answer).toHaveBeenCalledTimes(1);
  });

  it("stops asking the moment it is answered, while the reply runs", async () => {
    const b = box();
    const finish = b.holdReply();
    b.open();
    fireEvent.click(within(await card()).getByRole("button", { name: /rest of this chat/ }));
    await waitFor(() => expect(screen.queryByText("Needs your OK")).not.toBeInTheDocument());
    expect(screen.queryByRole("button", { name: /Allow/ })).not.toBeInTheDocument();
    await act(async () => finish());
    expect(await screen.findByText("Sage Gray.")).toBeInTheDocument();
  });

  it("shows a reply whose start it never heard about", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const b = box();
      b.loseReply();
      b.open();
      const allow = within(await card()).getByRole("button", { name: /This reply only/ });
      b.answer.mockImplementationOnce(async () => {
        const answered = { id: "a1", session_id: "s1", words: "", answer: "once", state: "ready" };
        b.setAsk({ answer: "once", state: "running" });
        return answered as PastChatAsk;
      });
      fireEvent.click(allow);
      await waitFor(() => expect(b.sent).toHaveLength(1));
      await act(async () => vi.advanceTimersByTimeAsync(100));
      expect(screen.queryByRole("button", { name: "Continue" })).not.toBeInTheDocument();
      b.store();
      b.setAsk({ state: "done" });
      await act(async () => vi.advanceTimersByTimeAsync(3500));
      expect(await screen.findByText("Sage Gray, stored.")).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("keeps a failed answer's news out of the chat opened meanwhile", async () => {
    const b = box();
    b.open();
    let fail: (err: Error) => void = () => {};
    b.answer.mockImplementationOnce(
      () =>
        new Promise((_ok, no) => {
          fail = no;
        }),
    );
    fireEvent.click(within(await card()).getByRole("button", { name: /This reply only/ }));
    fireEvent.click(screen.getByRole("button", { name: /Porch paint/, hidden: true }));
    await screen.findByText("satin for the porch");
    await act(async () => fail(new ApiError(409, "this question was replaced")));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("starts nothing in a chat the owner has left, and offers Continue on return", async () => {
    const b = box();
    b.open();
    let land: () => void = () => {};
    b.answer.mockImplementationOnce(async () => {
      await new Promise<void>((done) => {
        land = done;
      });
      b.setAsk({ answer: "once", state: "ready" });
      return { id: "a1", session_id: "s1", words: "", answer: "once", state: "ready" };
    });
    fireEvent.click(within(await card()).getByRole("button", { name: /This reply only/ }));
    fireEvent.click(screen.getByRole("button", { name: /Porch paint/, hidden: true }));
    await screen.findByText("satin for the porch");
    await act(async () => land());
    expect(b.sent).toEqual([]);
    fireEvent.click(
      screen.getAllByRole("button", { name: /Porch repaint/, hidden: true })[0] as HTMLElement,
    );
    expect(await screen.findByRole("button", { name: "Continue" })).toBeEnabled();
  });

  it("says why an answer was refused and keeps the question", async () => {
    const b = box();
    b.open();
    b.answer.mockRejectedValueOnce(new ApiError(409, "this chat has a public link"));
    fireEvent.click(within(await card()).getByRole("button", { name: /This reply only/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("this chat has a public link");
    expect(within(await card()).getByRole("button", { name: /This reply only/ })).toBeEnabled();
    expect(b.sent).toEqual([]);
  });

  it("says an approval ran out, with nothing to press", async () => {
    box({ ask: { answer: "once", state: "lapsed" } }).open();
    expect(
      within(
        await screen.findByText("Expired").then((e) => e.closest(".pc-card") as HTMLElement),
      ).queryByRole("button"),
    ).not.toBeInTheDocument();
  });

  it("asks again in the owner's words after a Don't allow", async () => {
    const b = box({ ask: { answer: "no", state: "done" } });
    b.open();
    const line = await receipt(/Not allowed/);
    fireEvent.click(within(line).getByRole("button", { name: "Ask again" }));
    await waitFor(() => expect(b.sent).toHaveLength(1));
    expect(b.sent[0]).toMatchObject({ message: "Search my past chats for porch paint." });
  });

  it("keeps Allowed on the receipt until the grant is really stopped", async () => {
    const b = box();
    b.open();
    fireEvent.click(within(await card()).getByRole("button", { name: /rest of this chat/ }));
    await screen.findByText("Sage Gray.");
    await receipt(/Allowed for the rest of this chat/);
    expect(screen.queryByText(/then stopped/)).not.toBeInTheDocument();
  });

  it("reads the ask again when a grant ends elsewhere", async () => {
    const b = box({ chat: { past_chats_allowed: true }, ask: { answer: "chat", state: "done" } });
    b.open();
    await receipt(/Allowed for the rest of this chat/);
    // A public link was made on another device: the box ended the grant.
    b.setAsk({ state: "stopped" });
    b.setChat({ shared: true, past_chats_allowed: false });
    // Anything that reads the session list again, here the searchable switch, brings the news.
    const tab = await panelTab("Settings");
    openRow(tab, /^Other chats can search this/);
    fireEvent.click(
      within(tab).getByRole("switch", { hidden: true, name: "Future chats can search this one" }),
    );
    expect(await receipt(/then stopped/)).toBeTruthy();
  });

  it("reads the ask again when a grant starts without its card", async () => {
    const b = box();
    b.open();
    await card();
    // Always allow in Settings, on this device or another, answered the waiting ask.
    b.setAsk({ answer: "chat", state: "ready" });
    b.setChat({ past_chats_allowed: true });
    const tab = await panelTab("Settings");
    openRow(tab, /^Other chats can search this/);
    fireEvent.click(
      within(tab).getByRole("switch", { hidden: true, name: "Future chats can search this one" }),
    );
    expect(await screen.findByRole("button", { name: "Continue" })).toBeEnabled();
    expect(screen.queryByText("Search your past chats?")).not.toBeInTheDocument();
  });

  it("says a failed Stop in Settings, where it was pressed", async () => {
    const b = box({ chat: { past_chats_allowed: true }, ask: { answer: "chat", state: "done" } });
    b.stop.mockRejectedValueOnce(new ApiError(503, "the box is restarting"));
    b.open();
    await receipt(/Allowed for the rest of this chat/);
    const tab = await panelTab("Settings");
    openRow(tab, /^Search your past chats/);
    fireEvent.click(within(tab).getByRole("button", { name: "Stop", hidden: true }));
    expect(await within(tab).findByText("the box is restarting")).toBeInTheDocument();
  });

  it("only reads where jerv can't ask", async () => {
    box({ chat: { can_search_chats: false } }).open();
    expect(await receipt(/Asked to search past chats for/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Allow/ })).not.toBeInTheDocument();
  });
});

describe("the chat panel's Settings tab", () => {
  it("shows a grant and stops it, from the tab and from the receipt", async () => {
    const b = box({ chat: { past_chats_allowed: true }, ask: { answer: "chat", state: "done" } });
    b.open();
    expect(
      within(await receipt(/Allowed for the rest of this chat/)).getByRole("button", {
        name: "Stop",
      }),
    ).toBeInTheDocument();
    const tab = await panelTab("Settings");
    openRow(tab, /^Search your past chats/);
    fireEvent.click(within(tab).getByRole("button", { name: "Stop", hidden: true }));
    // The search row's own value: other rows (Location history) read "Asks first" too.
    await waitFor(() =>
      expect(
        within(tab).getByRole("button", {
          name: /^Search your past chats\s*Asks first/,
          hidden: true,
        }),
      ).toBeInTheDocument(),
    );
    expect(b.stop).toHaveBeenCalledWith("s1");
    expect(await receipt(/then stopped/)).toBeInTheDocument();
  });

  it("bars the chat, and puts the switch back when the box refuses", async () => {
    const b = box({ ask: { state: "done" } });
    b.open();
    await screen.findByText("I need your OK first.");
    const tab = await panelTab("Settings");
    openRow(tab, /^Other chats can search this/);
    const sw = within(tab).getByRole("switch", {
      hidden: true,
      name: "Future chats can search this one",
    });
    fireEvent.click(sw);
    expect(sw).toHaveAttribute("aria-checked", "false");
    expect(b.searchable).toHaveBeenCalledWith("s1", false);
    b.searchable.mockRejectedValueOnce(new Error("offline"));
    await act(async () => fireEvent.click(sw));
    expect(sw).toHaveAttribute("aria-checked", "false");
  });

  it("has no switch where no chat could search it", async () => {
    box({ chat: { search_eligible: false }, ask: { state: "done" } }).open();
    await screen.findByText("I need your OK first.");
    const tab = await panelTab("Settings");
    expect(
      within(tab).queryByRole("button", { hidden: true, name: /^Other chats can search this/ }),
    ).not.toBeInTheDocument();
    expect(within(tab).getByText("Search your past chats")).toBeInTheDocument();
  });

  it("says a chat with a public link can't search", async () => {
    box({ chat: { shared: true }, ask: { state: "done" } }).open();
    await screen.findByText("I need your OK first.");
    const tab = await panelTab("Settings");
    expect(
      within(tab).getByRole("button", { name: /^Public link/, hidden: true }),
    ).toHaveTextContent("On");
    openRow(tab, /^Search your past chats/);
    expect(within(tab).getByText(/Off while this chat has a public link/)).toBeInTheDocument();
  });
});

describe("what the transcript shows", () => {
  const msg = (role: "user" | "assistant", views: ViewPayload[] = []) =>
    ({
      role,
      text: "",
      tools: [],
      views,
      streaming: false,
      reasoning: "",
      thinking: false,
    }) as never;

  it("finds the newest ask and whether the owner has moved on", () => {
    const asked = (id: string) => msg("assistant", [view("past_chats_ask", { ask_id: id })]);
    expect(latestAsk([msg("user"), asked("a1"), msg("user"), asked("a2")])).toEqual({
      id: "a2",
      movedOn: false,
    });
    expect(latestAsk([asked("a1"), msg("user"), msg("assistant")])?.movedOn).toBe(true);
    expect(latestAsk([msg("user")])).toBeNull();
  });

  it("draws the chats jerv chose to show, and never what a search merely found", () => {
    const row = { id: "x", title: "x", at: null, text: "" };
    const ask = view("past_chats_ask", { ask_id: "a1" });
    const shown = view("past_chats_results", { chats: [row], shown: true });
    const other = view("table", {});
    // A list stored before jerv could choose has no `shown`.
    const old = view("past_chats_results", { chats: [row] });
    expect(dropUnshownChats([ask, old, other, shown])).toEqual([ask, other, shown]);
  });

  it("doesn't call asking a look", () => {
    expect(stepLabel("search_chats", "asked you")).toBe("Asked to look in past chats");
    expect(stepLabel("search_chats", "2 chats")).toBe("Looked in past chats");
    expect(stepLabel("search_chats", "showed 1 chat")).toBe("Showed past chats");
  });
});

it("withholds the ask from a shared chat, and reads nothing for it", () => {
  const read = vi.spyOn(api, "pastChatAsk");
  render(
    <ShareModeContext.Provider value={true}>
      <ToolView payload={view("past_chats_ask", { ask_id: "a1", words: "porch paint" })} />
    </ShareModeContext.Provider>,
  );
  expect(screen.getByText("Past chats not included in shared chats")).toBeInTheDocument();
  expect(screen.queryByText("porch paint")).not.toBeInTheDocument();
  expect(read).not.toHaveBeenCalled();
});

it("the switch says what it will be", () => {
  const change = vi.fn();
  render(<SearchableSwitch on hint="h" onChange={change} />);
  fireEvent.click(screen.getByRole("switch", { name: "Future chats can search this one" }));
  expect(change).toHaveBeenCalledWith(false);
});

describe("a past chat jerv names in its reply", () => {
  const said = "It was **[Porch paint](chat:s2)**, on Dec 1.";
  const nav = (known = true) => ({ open: vi.fn(), has: () => known });

  it("opens that chat on a tap", () => {
    const chats = nav();
    render(
      <OpenChatContext.Provider value={chats}>
        <Markdown text={said} />
      </OpenChatContext.Provider>,
    );
    fireEvent.click(screen.getByRole("link", { name: "Porch paint" }));
    expect(chats.open).toHaveBeenCalledWith("s2");
  });

  it("offers Ask this chat on a long-press, which only seeds the composer", () => {
    vi.useFakeTimers();
    const chats = { ...nav(), ask: vi.fn() };
    render(
      <OpenChatContext.Provider value={chats}>
        <Markdown text={said} />
      </OpenChatContext.Provider>,
    );
    const link = screen.getByRole("link", { name: "Porch paint" });
    fireEvent.pointerDown(link);
    act(() => vi.advanceTimersByTime(600));
    fireEvent.pointerUp(link);
    // The press that opened the menu is not also a tap.
    fireEvent.click(link);
    expect(chats.open).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("menuitem", { name: "↗ Ask this chat" }));
    expect(chats.ask).toHaveBeenCalledWith("s2");
    expect(screen.queryByRole("menu")).toBeNull();
    fireEvent.contextMenu(link);
    fireEvent.click(screen.getByRole("menuitem", { name: "Open" }));
    expect(chats.open).toHaveBeenCalledWith("s2");
    vi.useRealTimers();
  });

  it("offers Ask this chat beside a found chat that can open", () => {
    const chats = { open: vi.fn(), has: (id: string) => id === "s2", ask: vi.fn() };
    const data = {
      chats: [
        { id: "s2", title: "Porch paint", at: null, text: "" },
        { id: "gone", title: "Old", at: null, text: "" },
      ],
    };
    render(
      <OpenChatContext.Provider value={chats}>
        <PastChatsFound data={data} refs={[]} />
      </OpenChatContext.Provider>,
    );
    expect(screen.getAllByRole("button", { name: /^Ask / })).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Ask Porch paint" }));
    expect(chats.ask).toHaveBeenCalledWith("s2");
    expect(chats.open).not.toHaveBeenCalled();
  });

  it("lets the next tap through after a hold with no click, and closes on Escape or a tap away", () => {
    vi.useFakeTimers();
    const chats = { ...nav(), ask: vi.fn() };
    render(
      <OpenChatContext.Provider value={chats}>
        <Markdown text={said} />
      </OpenChatContext.Provider>,
    );
    const link = screen.getByRole("link", { name: "Porch paint" });
    // A phone's long-press: the hold, then a cancel and no click.
    fireEvent.pointerDown(link);
    act(() => vi.advanceTimersByTime(600));
    fireEvent.pointerCancel(link);
    expect(screen.getByRole("menu")).toBeTruthy();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
    fireEvent.pointerDown(link);
    fireEvent.pointerUp(link);
    fireEvent.click(link);
    expect(chats.open).toHaveBeenCalledWith("s2");
    fireEvent.contextMenu(link);
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole("menu")).toBeNull();
    vi.useRealTimers();
  });

  it("never offers to ask the chat it is in", () => {
    render(
      <OpenChatContext.Provider value={{ ...nav(), ask: vi.fn(), here: "s2" }}>
        <Markdown text={said} />
      </OpenChatContext.Provider>,
    );
    fireEvent.contextMenu(screen.getByRole("link", { name: "Porch paint" }));
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("puts the words that open a message in the composer", () => {
    expect(askThisChat("Launch card")).toBe("Ask that chat (“Launch card”) to ");
    expect(askThisChat(" ")).toBe("Ask that chat (“Untitled chat”) to ");
  });

  it("is only its title once that chat is gone, and on a share page", () => {
    for (const value of [nav(false), null]) {
      const { container, unmount } = render(
        <OpenChatContext.Provider value={value}>
          <Markdown text={said} />
        </OpenChatContext.Provider>,
      );
      expect(container).toHaveTextContent("It was Porch paint, on Dec 1.");
      expect(screen.queryByRole("link")).toBeNull();
      unmount();
    }
  });

  it("never flashes its id while it is written, and copies without it", () => {
    for (const written of ["(", "(ch", "(chat:7f0c"]) {
      const { container, unmount } = render(
        <Markdown text={`It was [Porch paint]${written}`} streaming />,
      );
      expect(container.textContent?.trim()).toBe("It was Porch paint");
      unmount();
    }
    expect(withoutChatLinks(said)).toBe("It was **Porch paint**, on Dec 1.");
    expect(speakable(said)).not.toContain("chat:");
  });
});
