import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../api/client";
import { EditBubble, RelayBubble } from "./ChatMessage";
import { TurnDivider } from "./FullBrainSurface";
import { MidTurnNotes } from "./MidTurnNotes";
import { OpenChatContext } from "./openChat";
import { SHARE_WITHHELD_VIEWS, ShareModeContext } from "./shareMode";
import type { ChatRelay, ViewPayload } from "./types";
import { ToolView } from "./views/registry";

const RELAY: ChatRelay = {
  id: "r1",
  from_chat: { id: "s1", title: "Pre-trade search" },
  to: { id: "s2", title: "Launch card" },
  words: "Make a fresh launch card.",
  answer: null,
  sent_by: null,
  state: "waiting",
};

const payload = (over: Record<string, unknown> = {}): ViewPayload =>
  ({
    view: "chat_message",
    surface: "inline",
    refs: [],
    data: {
      relay_id: "r1",
      to: { id: "s2", title: "Launch card" },
      words: RELAY.words,
      state: "waiting",
      sent_by: null,
      ...over,
    },
  }) as unknown as ViewPayload;

afterEach(() => vi.restoreAllMocks());

describe("jerv's message to another chat", () => {
  it("asks before it sends, and sends the owner's edit", async () => {
    let held = RELAY;
    vi.spyOn(api, "chatRelay").mockImplementation(async () => held);
    const answer = vi.spyOn(api, "answerChatRelay").mockImplementation(async (_id, a, words) => {
      held = { ...RELAY, answer: a, words: words ?? RELAY.words, sent_by: "card", state: "sent" };
      return held;
    });
    render(<ToolView payload={payload()} />);
    expect(await screen.findByText("Message another chat?")).toBeTruthy();
    expect(screen.getByText("Make a fresh launch card.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByLabelText("Message"), {
      target: { value: "Make a fresh card, dark style." },
    });
    fireEvent.click(screen.getByRole("button", { name: /Allow once/ }));
    await waitFor(() =>
      expect(answer).toHaveBeenCalledWith("r1", "once", "Make a fresh card, dark style.", [], {}),
    );
    expect(await screen.findByText("Asked another chat")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Take back" })).toBeTruthy();
  });

  it("sends no words when the owner left them alone", async () => {
    vi.spyOn(api, "chatRelay").mockResolvedValue(RELAY);
    const answer = vi
      .spyOn(api, "answerChatRelay")
      .mockResolvedValue({ ...RELAY, answer: "chat", sent_by: "card", state: "sent" });
    render(<ToolView payload={payload()} />);
    fireEvent.click(await screen.findByRole("button", { name: /Allow for rest of chat/ }));
    await waitFor(() => expect(answer).toHaveBeenCalledWith("r1", "chat", undefined, [], {}));
  });

  it("says why the server refused, and keeps the buttons", async () => {
    vi.spyOn(api, "chatRelay").mockResolvedValue(RELAY);
    vi.spyOn(api, "answerChatRelay").mockRejectedValue(
      new ApiError(409, "these chats may not message each other"),
    );
    render(<ToolView payload={payload()} />);
    fireEvent.click(await screen.findByRole("button", { name: /Allow once/ }));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "these chats may not message each other",
    );
    expect(screen.getByRole("button", { name: /Allow once/ })).toBeTruthy();
  });

  it("folds to a receipt once cancelled", async () => {
    vi.spyOn(api, "chatRelay").mockResolvedValue(RELAY);
    vi.spyOn(api, "answerChatRelay").mockResolvedValue({
      ...RELAY,
      answer: "no",
      state: "declined",
    });
    render(<ToolView payload={payload()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
    expect(await screen.findByText("Not sent")).toBeTruthy();
  });

  it("says a grant send went without a card", async () => {
    vi.spyOn(api, "chatRelay").mockResolvedValue({
      ...RELAY,
      answer: "chat",
      sent_by: "grant",
      state: "done",
    });
    render(<ToolView payload={payload({ state: "sent", sent_by: "grant" })} />);
    expect(await screen.findByText("Replied")).toBeTruthy();
    expect(screen.getByText(/without a card/)).toBeTruthy();
  });

  it("stops asking once the message is gone", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const read = vi.spyOn(api, "chatRelay").mockRejectedValue(new ApiError(404, "gone"));
      render(<ToolView payload={payload({ state: "sent", sent_by: "card" })} />);
      await waitFor(() => expect(read).toHaveBeenCalledTimes(1));
      await vi.advanceTimersByTimeAsync(10_000);
      expect(read).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("is withheld from a shared chat", () => {
    expect(SHARE_WITHHELD_VIEWS.has("chat_message")).toBe(true);
  });
});

describe("the message in the chat it went to", () => {
  const marker = {
    relay: {
      id: "r1",
      from: { id: "s1", title: "Pre-trade search" },
      words: "Make a fresh launch card.",
      sent_by: "card" as const,
    },
  };

  it("draws its own bubble that names the sender and opens it", () => {
    const open = vi.fn();
    render(
      <OpenChatContext.Provider value={{ has: () => true, open }}>
        <TurnDivider marker={marker} />
      </OpenChatContext.Provider>,
    );
    expect(screen.getByText("From another chat")).toBeTruthy();
    expect(screen.getByText(/you OK’d it/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Pre-trade search" }));
    expect(open).toHaveBeenCalledWith("s1");
  });

  it("says a grant send was not reviewed", () => {
    render(<RelayBubble marker={{ relay: { ...marker.relay, sent_by: "grant" } }} />);
    expect(screen.getByText(/not reviewed/)).toBeTruthy();
    expect(screen.getByText("Pre-trade search").tagName).toBe("SPAN");
  });
});

describe("the way back", () => {
  it("follows the other chat's steps, then shows its reply", async () => {
    let held: ChatRelay = { ...RELAY, answer: "once", sent_by: "card", state: "read" };
    held = { ...held, steps: [{ name: "web_search", ok: true }] };
    const read = vi.spyOn(api, "chatRelay").mockImplementation(async () => held);
    render(<ToolView payload={payload({ state: "sent", sent_by: "card" })} />);
    expect(await screen.findByText("Working")).toBeTruthy();
    expect(screen.getByRole("list", { name: "Its steps so far" }).textContent).toBeTruthy();
    held = { ...held, state: "done", reply: "Made the card.", reply_state: "due" };
    await waitFor(() => expect(screen.getByText("Made the card.")).toBeTruthy(), {
      timeout: 5000,
    });
    expect(screen.getByText(/comes back to this chat next/)).toBeTruthy();
    expect(read).toHaveBeenCalled();
  });

  it("draws a line where each talk on the watch began", () => {
    render(<TurnDivider marker={{ talk_began: "2026-12-24T15:00:00Z" }} />);
    expect(screen.getByText(/Talk on the watch ·/)).toBeTruthy();
  });

  it("draws a reply that started a turn as the other chat's", () => {
    render(
      <TurnDivider
        marker={{
          relay_reply: {
            id: "r1",
            from: { id: "s2", title: "Launch card" },
            words: "Make a fresh launch card.",
            reply: "Made it.",
          },
        }}
      />,
    );
    expect(screen.getByText(/Reply from/)).toBeTruthy();
    expect(screen.getByText("Made it.")).toBeTruthy();
    expect(screen.getByText(/You had asked/)).toBeTruthy();
  });

  it("draws a message read mid-reply as the other chat's, never the owner's", () => {
    const { container } = render(
      <MidTurnNotes
        notes={[
          {
            id: "relay:r1:message",
            text: "Make a fresh launch card.",
            sentAt: 1,
            readAt: 2,
            relay: {
              kind: "message",
              id: "r1",
              from: { id: "s1", title: "Pre-trade search" },
              sent_by: "grant",
            },
          },
        ]}
      />,
    );
    expect(screen.getByText(/Read at this step/)).toBeTruthy();
    expect(screen.getByText(/not reviewed/)).toBeTruthy();
    expect(container.querySelector(".bubble.me")).toBeNull();
  });
});

describe("things linked with a message", () => {
  const items = [
    {
      key: "doc:Launch notes",
      title: "Launch notes",
      kind: "document",
      mode: "read",
      why: "the times",
    },
    { key: "att:p1", title: "Pad photo", kind: "image", mode: "read", why: "" },
  ] as const;

  it("lists each read only on the card, and a dropped one stays", async () => {
    const waiting: ChatRelay = { ...RELAY, items: [...items] };
    vi.spyOn(api, "chatRelay").mockResolvedValue(waiting);
    const answer = vi
      .spyOn(api, "answerChatRelay")
      .mockResolvedValue({ ...waiting, answer: "once", sent_by: "card", state: "sent" });
    render(<ToolView payload={payload({ items: [...items] })} />);
    const list = await screen.findByRole("list", { name: "Linked with it" });
    expect(list.textContent).toContain("Launch notes");
    expect(screen.getAllByText("Read only")).toHaveLength(2);
    expect(screen.getByText(/Links, not copies/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Don't send Pad photo" }));
    expect(screen.queryByText("Pad photo")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Allow once/ }));
    await waitFor(() =>
      expect(answer).toHaveBeenCalledWith("r1", "once", undefined, ["att:p1"], {}),
    );
  });

  it("flips a document to Can edit on the card, and only a document", async () => {
    const waiting: ChatRelay = { ...RELAY, items: [...items] };
    vi.spyOn(api, "chatRelay").mockResolvedValue(waiting);
    const answer = vi
      .spyOn(api, "answerChatRelay")
      .mockResolvedValue({ ...waiting, answer: "once", sent_by: "card", state: "sent" });
    render(<ToolView payload={payload({ items: [...items] })} />);
    const flip = await screen.findByRole("button", { name: /Launch notes: Read only/ });
    expect(screen.queryByRole("button", { name: /Pad photo: Read only/ })).toBeNull();
    fireEvent.click(flip);
    expect(screen.getByRole("button", { name: /Launch notes: Can edit/ })).toBeTruthy();
    expect(screen.getByText(/write a new version, which lands here/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Allow once/ }));
    await waitFor(() =>
      expect(answer).toHaveBeenCalledWith("r1", "once", undefined, [], {
        "doc:Launch notes": "edit",
      }),
    );
  });

  it("shows what came back with the reply", async () => {
    const done: ChatRelay = {
      ...RELAY,
      answer: "once",
      sent_by: "card",
      state: "done",
      reply: "Made it.",
      reply_state: "done",
      items: [
        { ...items[0], direction: "out" },
        {
          key: "img:c1",
          title: "Flight 16 card",
          kind: "image",
          mode: "read",
          why: "",
          direction: "back",
        },
      ],
    };
    vi.spyOn(api, "chatRelay").mockResolvedValue(done);
    render(<ToolView payload={payload({ state: "sent", sent_by: "card" })} />);
    const back = await screen.findByRole("list", { name: "What it linked back" });
    expect(back.textContent).toContain("Flight 16 card");
    expect(screen.queryByRole("button", { name: /Don't send/ })).toBeNull();
  });
});

describe("a question back from the other chat", () => {
  const asked = {
    id: "q1",
    question: "16:9 or square?",
    options: ["16:9", "Square"],
    state: "waiting" as const,
    answer: null,
    passed: false,
  };
  const reading: ChatRelay = { ...RELAY, state: "read", questions: [asked] };
  const marker = {
    relay_question: {
      id: "r1",
      question_id: "q1",
      from: { id: "s2", title: "Launch card" },
      question: asked.question,
      options: asked.options,
    },
  };

  it("shows where the message was sent, and a tap answers it", async () => {
    vi.spyOn(api, "chatRelay").mockResolvedValue(reading);
    const answer = vi
      .spyOn(api, "answerChatRelayQuestion")
      .mockResolvedValue({ ...asked, state: "answered", answer: "16:9" });
    render(<TurnDivider marker={marker} />);
    expect(screen.getByText(/asks you/)).toBeTruthy();
    expect(screen.getByText("16:9 or square?")).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: "Answer: 16:9" }));
    await waitFor(() => expect(answer).toHaveBeenCalledWith("r1", "q1", "16:9"));
    expect(await screen.findByText("You answered: 16:9")).toBeTruthy();
  });

  it("takes his own words, or a pass", async () => {
    vi.spyOn(api, "chatRelay").mockResolvedValue(reading);
    const answer = vi
      .spyOn(api, "answerChatRelayQuestion")
      .mockResolvedValue({ ...asked, state: "answered", passed: true });
    render(<TurnDivider marker={marker} />);
    const box = await screen.findByLabelText("Your answer");
    const send = screen.getByRole("button", { name: "Answer" }) as HTMLButtonElement;
    expect(send.disabled).toBe(true);
    fireEvent.change(box, { target: { value: "  wide  " } });
    expect(send.disabled).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Go on without" }));
    await waitFor(() => expect(answer).toHaveBeenCalledWith("r1", "q1", null));
    expect(await screen.findByText("You let it go on without an answer.")).toBeTruthy();
  });

  it("says why it can't be answered, and shows a refusal", async () => {
    vi.spyOn(api, "chatRelay").mockResolvedValue({ ...reading, state: "failed" });
    const { unmount } = render(<TurnDivider marker={marker} />);
    expect(await screen.findByText("This can no longer be answered.")).toBeTruthy();
    unmount();
    vi.spyOn(api, "chatRelay").mockResolvedValue(reading);
    vi.spyOn(api, "answerChatRelayQuestion").mockRejectedValue(
      new ApiError(409, "this question was already answered"),
    );
    render(<TurnDivider marker={marker} />);
    fireEvent.click(await screen.findByRole("button", { name: "Answer: Square" }));
    expect((await screen.findByRole("alert")).textContent).toContain("already answered");
  });

  it("shows on the message's own card while it waits, and in the chat that asked", async () => {
    vi.spyOn(api, "chatRelay").mockResolvedValue(reading);
    render(<ToolView payload={payload({ state: "read" })} />);
    expect(await screen.findByText("Asks you something")).toBeTruthy();
    expect(await screen.findByText("16:9 or square?")).toBeTruthy();
    const step = {
      view: "chat_question",
      surface: "inline",
      refs: [],
      data: {
        relay_id: "r1",
        question_id: "q1",
        question: asked.question,
        options: asked.options,
        chat: { id: "s1", title: "Pre-trade search" },
      },
    } as unknown as ViewPayload;
    render(<ToolView payload={step} />);
    expect(await screen.findByText(/Asked you, in/)).toBeTruthy();
  });

  it("names the answer that started the turn", () => {
    render(
      <RelayBubble
        marker={{
          relay: {
            id: "r1",
            from: { id: "s1", title: "Pre-trade search" },
            words: "Make a card.",
            sent_by: "card",
            answered: { question: "16:9 or square?", answer: "16:9" },
          },
        }}
      />,
    );
    expect(screen.getByText(/You said: 16:9/)).toBeTruthy();
  });

  it("says a pass as one, and a shared chat shows neither", () => {
    const relay = {
      id: "r1",
      from: { id: "s1", title: "Pre-trade search" },
      words: "Make a card.",
      sent_by: "card" as const,
      answered: { question: "16:9 or square?", answer: "", passed: true },
    };
    const { unmount } = render(<RelayBubble marker={{ relay }} />);
    expect(screen.getByText(/You let it go on without an answer/)).toBeTruthy();
    unmount();
    render(
      <ShareModeContext.Provider value={true}>
        <RelayBubble marker={{ relay }} />
        <TurnDivider marker={marker} />
      </ShareModeContext.Provider>,
    );
    expect(screen.queryByText(/16:9 or square/)).toBeNull();
    expect(screen.getByText(/not included in shared chats/)).toBeTruthy();
  });

  it("an option named like a button still answers with its words", async () => {
    vi.spyOn(api, "chatRelay").mockResolvedValue({
      ...reading,
      questions: [{ ...asked, options: ["Go on without"] }],
    });
    const answer = vi
      .spyOn(api, "answerChatRelayQuestion")
      .mockResolvedValue({ ...asked, state: "answered", answer: "Go on without" });
    render(
      <TurnDivider
        marker={{ relay_question: { ...marker.relay_question, options: ["Go on without"] } }}
      />,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Answer: Go on without" }));
    await waitFor(() => expect(answer).toHaveBeenCalledWith("r1", "q1", "Go on without"));
  });

  it("says when it can't load", async () => {
    vi.spyOn(api, "chatRelay").mockRejectedValue(new Error("offline"));
    render(<TurnDivider marker={marker} />);
    expect(await screen.findByText(/Couldn’t load/)).toBeTruthy();
  });
});

describe("a new version another chat wrote", () => {
  it("names the chat that wrote it, above the version", () => {
    render(
      <TurnDivider
        marker={{
          relay_edit: {
            edit_id: "e1",
            from: { id: "s2", title: "Launch card" },
            title: "Launch notes",
            note: "Moved the leave time up",
          },
        }}
      />,
    );
    expect(screen.getByText(/New version of “Launch notes” from/)).toBeTruthy();
    expect(screen.getByText("Launch card")).toBeTruthy();
    expect(screen.getByText("Moved the leave time up")).toBeTruthy();
    expect(screen.getByText(/The version before it stays above/)).toBeTruthy();
  });

  it("leaves out an empty note", () => {
    const { container } = render(
      <EditBubble
        marker={{
          relay_edit: { edit_id: "e1", from: { id: "s2", title: "b" }, title: "N", note: "" },
        }}
      />,
    );
    expect(container.querySelector(".cm-incoming-body")).toBeNull();
  });
});

describe("a reminder the owner changed by hand", () => {
  const at = new Date(Date.now() + 60 * 60_000).toISOString();

  it("says it was moved, and where to", () => {
    const { container } = render(
      <TurnDivider
        marker={{ reminder_change: "moved", reminder: "Check the oven", fire_at: at, left: 1 }}
      />,
    );
    expect(container.textContent).toMatch(/^You moved a reminder · to .+ · Check the oven$/);
  });

  it("says it was stopped, how many a series lost, and how many changes the turn covers", () => {
    const { container } = render(
      <TurnDivider
        marker={{
          reminder_change: "stopped",
          reminder: "Starship launch update",
          fire_at: at,
          left: 8,
          changes: 2,
        }}
      />,
    );
    expect(container.textContent).toBe(
      "You stopped a repeating reminder · 8 left · Starship launch update · and 1 more",
    );
    // Not drawn as a reminder going off, though it carries the reminder's words.
    expect(container.textContent).not.toMatch(/went off/);
  });
});
