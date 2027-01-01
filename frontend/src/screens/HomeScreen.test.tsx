import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ChatRequest } from "../agent/types";
import type { FullBrainDeps } from "../agent/useFullBrain";
import { api } from "../api/client";
import { closeHomeBackLayer } from "../homeBack";
import type { NoteActions } from "../notes/useNoteActions";
import type { NotesController } from "../notes/useNotes";
import { setOwnThemes, setThemePref } from "../theme";
import { BUILTIN_THEMES, type Colors } from "../themeColors";
import { HomeScreen } from "./HomeScreen";

// useReadAloud reads the read-aloud setting + the box's piper voices from the live client;
// keep the rest of the api real and stub those reads so the read-aloud control is offered
// with the native engine (engine "native" + no box voices), which these tests exercise.
vi.mock("../api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api/client")>();
  return {
    ...actual,
    api: {
      ...actual.api,
      getSettings: vi.fn(async () => ({
        brain_read_aloud: true,
        brain_answer_voice: "en_US-amy-medium",
        brain_read_aloud_engine: "native",
      })),
      brainVoices: vi.fn(async () => [] as string[]),
      // The composer's plan pop-up resolves the open chat's plan from here.
      getActivePlan: vi.fn(async () => null),
      brainTts: vi.fn(async () => new Blob(["wav"], { type: "audio/wav" })),
      // The chat panel's Reasoning pills (the omnibox long-press opens them) read the route here.
      getLlmSettings: vi.fn(async () => ({
        local_models: [{ id: "gpt-oss-120b", label: "GPT-OSS 120B", loaded: true }],
        tasks: [{ id: "agent.turn", reasoning_effort: "medium" }],
      })),
    },
  };
});

function fbDeps(): FullBrainDeps {
  return {
    listSessions: vi.fn(async () => [
      {
        id: "s1",
        title: "Recap",
        status: "active",
        agent: "curator",
        domain_scopes: ["general"],
        subject_ids: [],
        created_at: "2026-06-12T00:00:00Z",
        last_active_at: "2026-06-12T00:00:00Z",
        turn_count: 3,
      },
    ]),
    createSession: vi.fn(async (body) => ({
      id: "new",
      title: "",
      status: "active",
      agent: body.agent ?? "curator",
      domain_scopes: body.domain_scopes,
      subject_ids: [],
      created_at: "2026-06-13T00:00:00Z",
      last_active_at: "2026-06-13T00:00:00Z",
    })),
    chat: async function* () {},
    chatResume: async function* () {},
    sessionLiveRun: vi.fn(async () => null),
    cancelChatRun: vi.fn(async () => {}),
    stopChatHelper: vi.fn(async () => {}),
    getTranscript: vi.fn(async () => []),
    renameSession: vi.fn(async () => {}),
    deleteSession: vi.fn(async () => {}),
    archiveSession: vi.fn(async () => {}),
    unarchiveSession: vi.fn(async () => {}),
    rescopeSession: vi.fn(async () => {}),
    uploadChatAttachment: vi.fn(async (_sid: string, file: File) => ({
      id: `att-${file.name}`,
      filename: file.name,
      media_type: file.type,
      size_bytes: file.size,
    })),
    getChatCapabilities: vi.fn(async () => ({
      supports_vision: true,
      can_analyze_images: false,
      context_window: 262144,
    })),
  };
}

function fakeController(): NotesController {
  return {
    items: [],
    syncStatus: "synced",
    refresh: vi.fn(async () => {}),
    send: vi.fn(async () => {}),
    update: vi.fn(async () => {}),
    remove: vi.fn(async () => {}),
    setHidden: vi.fn(async () => {}),
    byId: vi.fn(() => undefined),
    addAttachment: vi.fn(async () => ({
      id: "a1",
      filename: "f.txt",
      mediaType: "text/plain",
      sizeBytes: 1,
      hasExtracts: false,
      hasDescription: false,
    })),
    removeAttachment: vi.fn(async () => undefined),
    fetchById: vi.fn(async () => null),
  };
}

function fakeActions(): NoteActions {
  return {
    editing: null,
    startEdit: vi.fn(),
    cancelEdit: vi.fn(),
    submitEdit: vi.fn(async () => {}),
    moveTarget: null,
    startMove: vi.fn(),
    cancelMove: vi.fn(),
    submitMove: vi.fn(async () => {}),
    remove: vi.fn(async () => {}),
  };
}

function setup(notes: NotesController = fakeController()) {
  render(
    <HomeScreen
      notes={notes}
      actions={fakeActions()}
      onOpenNote={vi.fn()}
      onOpenSearch={vi.fn()}
      onOpenLauncher={vi.fn()}
      onOpenRadio={vi.fn()}
      onOpenVitals={vi.fn()}
      fbDeps={fbDeps()}
    />,
  );
}

describe("HomeScreen compose handoff", () => {
  it("flips to Full Brain and seeds the composer from a compose prompt", async () => {
    const onComposeConsumed = vi.fn();
    render(
      <HomeScreen
        notes={fakeController()}
        actions={fakeActions()}
        onOpenNote={vi.fn()}
        onOpenSearch={vi.fn()}
        onOpenLauncher={vi.fn()}
        onOpenRadio={vi.fn()}
        onOpenVitals={vi.fn()}
        fbDeps={fbDeps()}
        compose={{ text: 'Reschedule my "Dentist" appointment to ' }}
        onComposeConsumed={onComposeConsumed}
      />,
    );
    await waitFor(() =>
      expect(screen.getByDisplayValue(/Reschedule my "Dentist"/)).toBeInTheDocument(),
    );
    expect(onComposeConsumed).toHaveBeenCalled();
  });

  it("attaches the appointment pill and sends its id with the turn", async () => {
    const calls: ChatRequest[] = [];
    const deps = fbDeps();
    deps.chat = async function* (body) {
      calls.push(body);
      yield { type: "done", stop_reason: "end_turn" };
    };
    render(
      <HomeScreen
        notes={fakeController()}
        actions={fakeActions()}
        onOpenNote={vi.fn()}
        onOpenSearch={vi.fn()}
        onOpenLauncher={vi.fn()}
        onOpenRadio={vi.fn()}
        onOpenVitals={vi.fn()}
        fbDeps={deps}
        compose={{
          text: 'About my "Dentist" appointment: ',
          appt: { id: "A1", title: "Dentist" },
        }}
        onComposeConsumed={vi.fn()}
      />,
    );
    // The pill names the appointment in the composer's attach row.
    await screen.findByRole("button", { name: /Remove appointment Dentist/ });

    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "is it confirmed?" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]?.appointment_id).toBe("A1");
  });

  it("starts a full-domain Curator session when the handoff finds none", async () => {
    const createSession = vi.fn(async () => ({
      id: "new",
      title: "",
      status: "active",
      agent: "curator",
      domain_scopes: ["general", "health", "finance", "location"],
      subject_ids: [],
      created_at: "2026-06-13T00:00:00Z",
      last_active_at: "2026-06-13T00:00:00Z",
    }));
    const deps = { ...fbDeps(), listSessions: vi.fn(async () => []), createSession };
    render(
      <HomeScreen
        notes={fakeController()}
        actions={fakeActions()}
        onOpenNote={vi.fn()}
        onOpenSearch={vi.fn()}
        onOpenLauncher={vi.fn()}
        onOpenRadio={vi.fn()}
        onOpenVitals={vi.fn()}
        fbDeps={deps}
        compose={{ text: 'Cancel my "Dentist" appointment.' }}
        onComposeConsumed={vi.fn()}
      />,
    );
    // No Curator chat existed, so Full Brain auto-starts one with full domain access.
    await waitFor(() =>
      expect(createSession).toHaveBeenCalledWith({
        domain_scopes: ["general", "health", "finance", "location"],
        agent: "curator",
      }),
    );
  });
});

function streamItem() {
  return {
    key: "k1",
    id: "n1",
    domain: "general",
    destination: null,
    body: "hide me",
    createdAt: new Date(),
    ingestState: "indexed",
    analyzed: true,
    provenance: "human",
    attachments: [],
    pending: false,
    hidden: false,
  };
}

describe("HomeScreen mode scoping", () => {
  it("Entry shows the note stream", () => {
    setup();
    // Research is the landing mode now, so step left to Entry for the note stream.
    fireEvent.click(screen.getByRole("tab", { name: "Entry" }));
    expect(
      screen.getByText("Nothing captured yet — write your first entry below."),
    ).toBeInTheDocument();
  });

  it("Entry's note stream wears the theme's picture, and a long-press shuffles it", async () => {
    const pic = (n: number) => `00000000-0000-0000-0000-${String(n).padStart(12, "0")}`;
    const asked: string[] = [];
    vi.spyOn(api, "pickThemePicture").mockImplementation(async (_id, session, view) => {
      asked.push(`pick ${session} ${view}`);
      return pic(1);
    });
    vi.spyOn(api, "shuffleThemePicture").mockImplementation(
      async (_id, session, _showing, view) => {
        asked.push(`shuffle ${session} ${view}`);
        return pic(2);
      },
    );
    const theme = {
      id: "mine-a",
      name: "Night",
      colors: { ...(BUILTIN_THEMES[0]?.colors as Colors) },
      background: { dim: 40, idea: "", count: 2, nightly: false, images: [pic(1), pic(2)] },
    };
    // A first pick reads the themes back from the box; it still holds this one.
    vi.spyOn(api, "getThemes").mockResolvedValue([theme] as never);
    setOwnThemes([theme]);
    setThemePref("mine-a");
    try {
      setup();
      fireEvent.click(screen.getByRole("tab", { name: "Entry" }));
      const shell = document.querySelector(".bg-shell") as HTMLElement;
      expect(shell).toHaveClass("has-bg");
      await waitFor(() => expect(asked).toEqual(["pick notes-list notes"]));
      vi.useFakeTimers();
      // The empty line is text to select, not the picture.
      const empty = screen.getByText("Nothing captured yet — write your first entry below.");
      fireEvent.pointerDown(empty, { clientX: 5, clientY: 5 });
      act(() => vi.advanceTimersByTime(600));
      fireEvent.pointerUp(empty);
      expect(asked).toEqual(["pick notes-list notes"]);
      fireEvent.pointerDown(shell.querySelector(".stream") as HTMLElement, {
        clientX: 5,
        clientY: 5,
      });
      act(() => vi.advanceTimersByTime(600));
      vi.useRealTimers();
      expect(asked).toEqual(["pick notes-list notes", "shuffle notes-list notes"]);
      // Kept as the list's own, so it holds the next time Entry opens.
      await waitFor(() =>
        expect(JSON.parse(localStorage.getItem("jbrain.theme.picks") ?? "{}")).toMatchObject({
          "mine-a/notes-list": pic(2),
        }),
      );
    } finally {
      vi.useRealTimers();
      setThemePref("dark");
      setOwnThemes([]);
    }
  });

  it("Research is the default surface — the live conversation, not the Phase 4 stub", async () => {
    setup();
    await waitFor(() => expect(screen.getByLabelText("Conversation")).toBeInTheDocument());
    expect(
      screen.queryByText("conversations arrive in Phase 4 — typing starts one then"),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByText("Nothing captured yet — write your first entry below."),
    ).not.toBeInTheDocument();
  });

  it("Research with no prior chat auto-starts a Jerv session", async () => {
    // Only a Curator chat exists (Full Brain's), so Research has none of its own.
    const deps = fbDeps();
    render(
      <HomeScreen
        notes={fakeController()}
        actions={fakeActions()}
        onOpenNote={vi.fn()}
        onOpenSearch={vi.fn()}
        onOpenLauncher={vi.fn()}
        onOpenRadio={vi.fn()}
        onOpenVitals={vi.fn()}
        fbDeps={deps}
      />,
    );
    fireEvent.click(screen.getByRole("tab", { name: "Research" }));
    await waitFor(() =>
      expect(deps.createSession).toHaveBeenCalledWith({ domain_scopes: [], agent: "jerv" }),
    );
  });

  it("Full Brain reopens the last Curator chat; re-clicking it starts a fresh one", async () => {
    const deps = fbDeps();
    render(
      <HomeScreen
        notes={fakeController()}
        actions={fakeActions()}
        onOpenNote={vi.fn()}
        onOpenSearch={vi.fn()}
        onOpenLauncher={vi.fn()}
        onOpenRadio={vi.fn()}
        onOpenVitals={vi.fn()}
        fbDeps={deps}
      />,
    );
    // First entry reopens the existing Curator chat — no new session.
    fireEvent.click(screen.getByRole("tab", { name: "Brain" }));
    await waitFor(() =>
      expect(document.querySelector(".session-title")?.textContent).toBe("Recap"),
    );
    expect(deps.createSession).not.toHaveBeenCalled();

    // Re-clicking Full Brain starts a fresh full-domain Curator chat.
    fireEvent.click(screen.getByRole("tab", { name: "Brain" }));
    await waitFor(() =>
      expect(deps.createSession).toHaveBeenCalledWith({
        domain_scopes: ["general", "health", "finance", "location"],
        agent: "curator",
      }),
    );
  });

  it("long-pressing Research opens the chat's settings to pick its reasoning", async () => {
    const deps = fbDeps();
    render(
      <HomeScreen
        notes={fakeController()}
        actions={fakeActions()}
        onOpenNote={vi.fn()}
        onOpenSearch={vi.fn()}
        onOpenLauncher={vi.fn()}
        onOpenRadio={vi.fn()}
        onOpenVitals={vi.fn()}
        fbDeps={deps}
      />,
    );
    fireEvent.click(screen.getByRole("tab", { name: "Brain" }));
    await waitFor(() =>
      expect(document.querySelector(".session-title")?.textContent).toBe("Recap"),
    );
    // Right-click (desktop long-press analog) Research → the chat panel opens on Settings,
    // not a sheet of its own.
    fireEvent.contextMenu(screen.getByRole("tab", { name: "Research" }));
    await waitFor(() =>
      expect(screen.getByRole("tab", { name: "Settings" })).toHaveAttribute(
        "aria-selected",
        "true",
      ),
    );
    expect(screen.queryByRole("dialog", { name: "Conversation model" })).not.toBeInTheDocument();
    // No model list; a level picked in the Reasoning row's sheet shows in the composer.
    fireEvent.click(await screen.findByRole("button", { name: /^Reasoning/ }));
    fireEvent.click(await screen.findByRole("button", { name: "High" }));
    expect(screen.queryByText("GPT-OSS 120B")).not.toBeInTheDocument();
    await waitFor(() =>
      expect(document.querySelector(".model-pill")?.textContent).toContain("high"),
    );
  });

  it("long-pressing Brain opens the chat's sub agents, and Entry its artifacts", async () => {
    render(
      <HomeScreen
        notes={fakeController()}
        actions={fakeActions()}
        onOpenNote={vi.fn()}
        onOpenSearch={vi.fn()}
        onOpenLauncher={vi.fn()}
        onOpenRadio={vi.fn()}
        onOpenVitals={vi.fn()}
        fbDeps={fbDeps()}
      />,
    );
    fireEvent.click(screen.getByRole("tab", { name: "Brain" }));
    await waitFor(() =>
      expect(document.querySelector(".session-title")?.textContent).toBe("Recap"),
    );
    fireEvent.contextMenu(screen.getByRole("tab", { name: "Brain" }));
    await waitFor(() =>
      expect(screen.getByRole("tab", { name: /^Sub agents/ })).toHaveAttribute(
        "aria-selected",
        "true",
      ),
    );
    fireEvent.contextMenu(screen.getByRole("tab", { name: "Entry" }));
    await waitFor(() =>
      expect(screen.getByRole("tab", { name: /^Artifacts/ })).toHaveAttribute(
        "aria-selected",
        "true",
      ),
    );
  });

  it("renames the Research tab to Teacher while a Teacher chat is open", async () => {
    const deps = fbDeps();
    deps.listSessions = vi.fn(async () => [
      {
        id: "t1",
        title: "",
        status: "active",
        agent: "teacher",
        domain_scopes: [],
        subject_ids: [],
        created_at: "2026-06-12T00:00:00Z",
        last_active_at: "2026-06-12T00:00:00Z",
      },
    ]);
    render(
      <HomeScreen
        notes={fakeController()}
        actions={fakeActions()}
        onOpenNote={vi.fn()}
        onOpenSearch={vi.fn()}
        onOpenLauncher={vi.fn()}
        onOpenRadio={vi.fn()}
        onOpenVitals={vi.fn()}
        fbDeps={deps}
      />,
    );
    // Research is the landing mode, so the surface auto-opens the Teacher chat on
    // mount and the research slot reads "Teacher" — no plain "Research" tab remains.
    await waitFor(() => expect(screen.getByRole("tab", { name: "Teacher" })).toBeInTheDocument());
    expect(screen.queryByRole("tab", { name: "Research" })).not.toBeInTheDocument();
  });

  it("swipe-Hide hides the note and an undo toast restores it", () => {
    const notes = { ...fakeController(), items: [streamItem()] };
    setup(notes);
    // Research is the landing mode; step to Entry for the note stream.
    fireEvent.click(screen.getByRole("tab", { name: "Entry" }));
    const bubble = screen.getByRole("button", { name: /hide me/ });
    fireEvent.touchStart(bubble, { touches: [{ clientX: 250, clientY: 50 }] });
    fireEvent.touchMove(bubble, { touches: [{ clientX: 60, clientY: 52 }] });
    fireEvent.touchEnd(bubble);

    fireEvent.click(screen.getByRole("button", { name: "hide" }));
    expect(notes.setHidden).toHaveBeenCalledWith("n1", true);
    expect(screen.getByText("note hidden")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "undo" }));
    expect(notes.setHidden).toHaveBeenCalledWith("n1", false);
  });

  it("Full Brain renders the live conversation surface inline; Entry sub-modes keep the stream", async () => {
    setup();
    // Research is the landing mode; step to Entry for the wordmark baseline (no session
    // has taken the top bar in a capture mode).
    fireEvent.click(screen.getByRole("tab", { name: "Entry" }));
    expect(document.querySelector(".session-title")).not.toBeInTheDocument();
    expect(document.querySelector(".wordmark")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Brain" }));
    // The real surface, not a placeholder: the transcript, with the session name
    // standing in for the wordmark up in the top bar (no extra title row).
    await waitFor(() => expect(screen.getByLabelText("Conversation")).toBeInTheDocument());
    expect(document.querySelector(".session-title")?.textContent).toBe("Recap");
    expect(document.querySelector(".wordmark")).not.toBeInTheDocument();

    // Back to Entry, then into the Medical sub-mode: still the note stream.
    fireEvent.click(screen.getByRole("tab", { name: "Entry" }));
    fireEvent.click(screen.getByRole("tab", { name: "Entry" }));
    fireEvent.click(screen.getByRole("tab", { name: "Medical" }));
    expect(
      screen.getByText("Nothing captured yet — write your first entry below."),
    ).toBeInTheDocument();
  });

  it("tapping the session name in the top bar reopens the Sessions panel", async () => {
    setup();
    fireEvent.click(screen.getByRole("tab", { name: "Brain" }));
    await waitFor(() => screen.getByLabelText("Conversation"));
    expect(document.querySelector(".panel.left.open")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Recap" }));
    expect(document.querySelector(".panel.left.open")).toBeInTheDocument();
  });

  it("opens the panels on an omnibox swipe, not a chat-window swipe, and no swipe closes them", async () => {
    setup();
    fireEvent.click(screen.getByRole("tab", { name: "Brain" }));
    await waitFor(() => screen.getByLabelText("Conversation"));

    // A swipe across the transcript itself is inert — it never opens a panel.
    const shell = document.querySelector(".fb-shell") as Element;
    fireEvent.touchStart(shell, { touches: [{ clientX: 20, clientY: 200 }] });
    fireEvent.touchMove(shell, { touches: [{ clientX: 140, clientY: 205 }] });
    fireEvent.touchEnd(shell, { changedTouches: [{ clientX: 140, clientY: 205 }] });
    expect(document.querySelector(".panel.left.open")).not.toBeInTheDocument();

    // The same rightward swipe on the omnibox's segment row pulls the Sessions
    // panel in (gestures initiate from that row only, not the composer body).
    // A focused composer lets go as the panel covers it, so the keyboard drops.
    const composer = document.querySelector(".omnibox textarea") as HTMLElement;
    composer.focus();
    expect(document.activeElement).toBe(composer);
    const box = document.querySelector(".omnibox .seg-row") as Element;
    fireEvent.touchStart(box, { touches: [{ clientX: 20, clientY: 40 }] });
    fireEvent.touchEnd(box, { changedTouches: [{ clientX: 140, clientY: 44 }] });
    expect(document.querySelector(".panel.left.open")).toBeInTheDocument();
    expect(document.activeElement).not.toBe(composer);

    // The opposite (leftward) swipe no longer sends it back: the panel is full height
    // and only back closes it — here its chevron.
    fireEvent.touchStart(box, { touches: [{ clientX: 200, clientY: 40 }] });
    fireEvent.touchEnd(box, { changedTouches: [{ clientX: 80, clientY: 44 }] });
    expect(document.querySelector(".panel.left.open")).toBeInTheDocument();
    expect(document.querySelector(".panel.right.open")).not.toBeInTheDocument();
    const back = document.querySelector(".panel.left.open .panel-bar .back") as HTMLElement;
    fireEvent.click(back);
    expect(document.querySelector(".panel.left.open")).not.toBeInTheDocument();

    // A leftward swipe from rest pulls the chat's Artifacts panel in from the right.
    fireEvent.touchStart(box, { touches: [{ clientX: 200, clientY: 40 }] });
    fireEvent.touchEnd(box, { changedTouches: [{ clientX: 80, clientY: 44 }] });
    expect(document.querySelector(".panel.right.open")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Artifacts" })).toHaveAttribute("aria-selected", "true");
  });

  it("gates the chat paperclip on the model's vision capability", async () => {
    // Vision off: the conversation composer hides the paperclip (no stand-in hint).
    const offDeps = {
      ...fbDeps(),
      getChatCapabilities: vi.fn(async () => ({
        supports_vision: false,
        can_analyze_images: false,
        context_window: 262144,
      })),
    };
    const { unmount } = render(
      <HomeScreen
        notes={fakeController()}
        actions={fakeActions()}
        onOpenNote={vi.fn()}
        onOpenSearch={vi.fn()}
        onOpenLauncher={vi.fn()}
        onOpenRadio={vi.fn()}
        onOpenVitals={vi.fn()}
        fbDeps={offDeps}
      />,
    );
    fireEvent.click(screen.getByRole("tab", { name: "Brain" }));
    await waitFor(() => screen.getByLabelText("Conversation"));
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Attach files" })).not.toBeInTheDocument(),
    );
    expect(screen.queryByText(/This model can't read images/)).not.toBeInTheDocument();
    unmount();

    // Vision on: the paperclip is offered.
    const onDeps = {
      ...fbDeps(),
      getChatCapabilities: vi.fn(async () => ({
        supports_vision: true,
        can_analyze_images: false,
        context_window: 262144,
      })),
    };
    render(
      <HomeScreen
        notes={fakeController()}
        actions={fakeActions()}
        onOpenNote={vi.fn()}
        onOpenSearch={vi.fn()}
        onOpenLauncher={vi.fn()}
        onOpenRadio={vi.fn()}
        onOpenVitals={vi.fn()}
        fbDeps={onDeps}
      />,
    );
    fireEvent.click(screen.getByRole("tab", { name: "Brain" }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Attach files" })).toBeInTheDocument(),
    );
    expect(screen.queryByText(/This model can't read images/)).not.toBeInTheDocument();
  });

  it("keeps the Research paperclip when image tools exist even if the model can't see", async () => {
    // jerv's mode: a blind agent model, but analyze_image is wired — attach stays
    // offered because jerv can read an attachment by id (the look is delegated to a
    // vision model). THE regression pin: can_edit_images' hardcoded False silently
    // hid this paperclip when the edit tools moved to the Images launcher (2026-08-24).
    const deps = {
      ...fbDeps(),
      getChatCapabilities: vi.fn(async () => ({
        supports_vision: false,
        can_analyze_images: true,
        context_window: 262144,
      })),
    };
    render(
      <HomeScreen
        notes={fakeController()}
        actions={fakeActions()}
        onOpenNote={vi.fn()}
        onOpenSearch={vi.fn()}
        onOpenLauncher={vi.fn()}
        onOpenRadio={vi.fn()}
        onOpenVitals={vi.fn()}
        fbDeps={deps}
      />,
    );
    fireEvent.click(screen.getByRole("tab", { name: "Research" }));
    await waitFor(() => screen.getByLabelText("Conversation"));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Attach files" })).toBeInTheDocument(),
    );
    expect(screen.queryByText(/This model can't read images/)).not.toBeInTheDocument();
  });

  it("a Full Brain send from the omnibox streams into the inline transcript", async () => {
    const deps = fbDeps();
    deps.chat = async function* () {
      yield { type: "text_delta", text: "on it" };
      yield { type: "done", stop_reason: "end_turn" };
    };
    render(
      <HomeScreen
        notes={fakeController()}
        actions={fakeActions()}
        onOpenNote={vi.fn()}
        onOpenSearch={vi.fn()}
        onOpenLauncher={vi.fn()}
        onOpenRadio={vi.fn()}
        onOpenVitals={vi.fn()}
        fbDeps={deps}
      />,
    );
    fireEvent.click(screen.getByRole("tab", { name: "Brain" }));
    await waitFor(() => screen.getByLabelText("Conversation"));

    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "summarize my week" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    await waitFor(() => expect(screen.getByText("on it")).toBeInTheDocument());
    expect(screen.getByText("summarize my week")).toBeInTheDocument();
  });
});

describe("HomeScreen read-aloud", () => {
  const synth = { speak: vi.fn(), cancel: vi.fn() };
  beforeEach(() => {
    synth.speak.mockClear();
    synth.cancel.mockClear();
    Object.defineProperty(window, "speechSynthesis", { configurable: true, value: synth });
    Object.defineProperty(window, "SpeechSynthesisUtterance", {
      configurable: true,
      value: class {
        text: string;
        constructor(t: string) {
          this.text = t;
        }
      },
    });
    localStorage.clear();
  });
  afterEach(() => {
    // Clear the stubbed engine so tests without it (elsewhere) see no speech support.
    Object.defineProperty(window, "speechSynthesis", { configurable: true, value: undefined });
  });

  function streamingDeps(answer: string): FullBrainDeps {
    const deps = fbDeps();
    deps.chat = async function* () {
      yield { type: "text_delta", text: answer };
      yield { type: "done", stop_reason: "end_turn" };
    };
    return deps;
  }

  function renderHome(deps: FullBrainDeps) {
    render(
      <HomeScreen
        notes={fakeController()}
        actions={fakeActions()}
        onOpenNote={vi.fn()}
        onOpenSearch={vi.fn()}
        onOpenLauncher={vi.fn()}
        onOpenRadio={vi.fn()}
        onOpenVitals={vi.fn()}
        fbDeps={deps}
      />,
    );
  }

  it("plays a settled turn from its bubble control and flips it to pause", async () => {
    renderHome(streamingDeps("The answer is forty two."));
    fireEvent.click(screen.getByRole("tab", { name: "Brain" }));
    await waitFor(() => screen.getByLabelText("Conversation"));

    fireEvent.change(screen.getByLabelText("Composer"), {
      target: { value: "the meaning of life?" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    // Nothing speaks on its own (auto-play off) — the turn settles silent, offering play.
    const play = await screen.findByRole("button", { name: /Read response aloud/ });
    expect(synth.speak).not.toHaveBeenCalled();

    // Tapping play speaks the turn and flips the control to pause.
    fireEvent.click(play);
    await waitFor(() => expect(synth.speak).toHaveBeenCalledTimes(1));
    expect(synth.speak.mock.calls[0]?.[0].text).toBe("The answer is forty two.");
    const pause = await screen.findByRole("button", { name: "Pause reading aloud" });

    // Tapping pause cancels the speech and restores the play control.
    fireEvent.click(pause);
    expect(synth.cancel).toHaveBeenCalled();
    await screen.findByRole("button", { name: /Read response aloud/ });
  });

  it("stops speaking when the owner moves to another chat", async () => {
    // Turn keys are positions, so both chats' answers are turn "1": speech must not carry over.
    const deps = fbDeps();
    const [chat] = await deps.listSessions();
    if (!chat) throw new Error("no chat");
    const jerv = { ...chat, agent: "jerv", domain_scopes: [] };
    deps.listSessions = vi.fn(async () => [
      { ...jerv, id: "news", title: "News" },
      { ...jerv, id: "pigs", title: "Pig video" },
    ]);
    deps.getTranscript = vi.fn(async (id: string) => [
      { role: "user" as const, content: "hi", tools: [] },
      {
        role: "assistant" as const,
        content: id === "news" ? "It was [Pig video](chat:pigs)." : "Pigs in mud.",
        tools: [],
      },
    ]);
    renderHome(deps);
    await screen.findByText(/It was/);
    fireEvent.click(await screen.findByRole("button", { name: /Read response aloud/ }));
    await screen.findByRole("button", { name: "Pause reading aloud" });
    synth.cancel.mockClear();

    fireEvent.click(await screen.findByRole("link", { name: /Pig video/ }));
    await screen.findByText("Pigs in mud.");
    await waitFor(() => expect(synth.cancel).toHaveBeenCalled());
    expect(screen.queryByRole("button", { name: "Pause reading aloud" })).toBeNull();
  });

  it("a tap on play mid-stream reads what is written and follows the rest", async () => {
    // Auto-play off: nothing speaks until the owner taps play on the live turn.
    let release: () => void = () => {};
    const gate = new Promise<void>((r) => {
      release = r;
    });
    const deps = fbDeps();
    deps.chat = async function* () {
      yield { type: "text_delta", text: "The sky is blue. " };
      await gate;
      yield { type: "text_delta", text: "Grass is green." };
      yield { type: "done", stop_reason: "end_turn" };
    };
    renderHome(deps);
    fireEvent.click(screen.getByRole("tab", { name: "Brain" }));
    await waitFor(() => screen.getByLabelText("Conversation"));
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "describe outside" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    const play = await screen.findByRole("button", { name: /Read response aloud/ });
    expect(synth.speak).not.toHaveBeenCalled();
    fireEvent.click(play);
    await waitFor(() =>
      expect(synth.speak.mock.calls.map((c) => c[0].text)).toContain("The sky is blue."),
    );
    await screen.findByRole("button", { name: "Pause reading aloud" });

    act(() => release());
    await waitFor(() =>
      expect(synth.speak.mock.calls.map((c) => c[0].text)).toContain("Grass is green."),
    );
  });

  it("auto-play speaks the turn as it streams, chunk by chunk", async () => {
    // Auto-play armed before entry (persisted preference).
    localStorage.setItem("readAloudAutoPlay", "1");
    let release: () => void = () => {};
    const gate = new Promise<void>((r) => {
      release = r;
    });
    const deps = fbDeps();
    deps.chat = async function* () {
      yield { type: "text_delta", text: "The sky is blue. " };
      yield { type: "text_delta", text: "Grass is green." };
      await gate; // hold the stream open so we observe speech BEFORE the turn settles
      yield { type: "done", stop_reason: "end_turn" };
    };
    renderHome(deps);
    fireEvent.click(screen.getByRole("tab", { name: "Brain" }));
    await waitFor(() => screen.getByLabelText("Conversation"));

    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "describe outside" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    // The first complete sentence speaks while the turn is still streaming (not settled).
    await waitFor(() =>
      expect(synth.speak.mock.calls.map((c) => c[0].text)).toContain("The sky is blue."),
    );

    act(() => release());
    await waitFor(() =>
      expect(synth.speak.mock.calls.map((c) => c[0].text)).toContain("Grass is green."),
    );
  });

  it("auto-play cuts off a still-speaking turn when the next turn starts", async () => {
    localStorage.setItem("readAloudAutoPlay", "1");
    const answers = ["First answer here.", "Second answer here."];
    let call = 0;
    const deps = fbDeps();
    deps.chat = async function* () {
      yield { type: "text_delta", text: answers[call++] ?? "" };
      yield { type: "done", stop_reason: "end_turn" };
    };
    renderHome(deps);
    fireEvent.click(screen.getByRole("tab", { name: "Brain" }));
    await waitFor(() => screen.getByLabelText("Conversation"));

    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "one" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() =>
      expect(synth.speak.mock.calls.map((c) => c[0].text)).toContain("First answer here."),
    );

    // The first turn's speech is still queued (jsdom never fires 'end'); starting the
    // next turn cancels it and takes over.
    synth.cancel.mockClear();
    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "two" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() =>
      expect(synth.speak.mock.calls.map((c) => c[0].text)).toContain("Second answer here."),
    );
    expect(synth.cancel).toHaveBeenCalled();
  });

  it("offers no play control when read-aloud is unavailable (no speech engine)", async () => {
    // A browser with no Web Speech at all — the key is absent, not just undefined,
    // so `"speechSynthesis" in window` is false and read-aloud stays unavailable.
    Reflect.deleteProperty(window, "speechSynthesis");
    renderHome(streamingDeps("hush now"));
    fireEvent.click(screen.getByRole("tab", { name: "Brain" }));
    await waitFor(() => screen.getByLabelText("Conversation"));

    fireEvent.change(screen.getByLabelText("Composer"), { target: { value: "quietly" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    await waitFor(() => expect(screen.getByText("hush now")).toBeInTheDocument());
    // The copy affordance is there (settled answer), but no read-aloud play control.
    await screen.findByRole("button", { name: "Copy response" });
    expect(screen.queryByRole("button", { name: /Read response aloud/ })).toBeNull();
  });
});

describe("HomeScreen plan approval", () => {
  it("opens the plan pop-up by itself for a draft awaiting approval", async () => {
    localStorage.clear();
    vi.mocked(api.getActivePlan).mockResolvedValue({
      plan_id: "p1",
      session_id: "s1",
      title: "Trip",
      tasks: [{ id: "t1", title: "Book the flights", status: "todo" }],
      body: "# Trip\n- [ ] Book the flights",
      status: "not_approved",
      updated_at: "2026-12-15T21:00:00Z",
      results: [],
      continuation_due_at: null,
      awaiting_owner: false,
      continuations_used: 0,
      max_continuations: 20,
    });
    const deps = fbDeps();
    deps.listSessions = vi.fn(async () => [
      {
        id: "s1",
        title: "Recap",
        status: "active",
        agent: "jerv",
        domain_scopes: [],
        subject_ids: [],
        created_at: "2026-06-12T00:00:00Z",
        last_active_at: "2026-06-12T00:00:00Z",
        turn_count: 3,
        plan_status: "not_approved",
      },
    ]);
    render(
      <HomeScreen
        notes={fakeController()}
        actions={fakeActions()}
        onOpenNote={vi.fn()}
        onOpenSearch={vi.fn()}
        onOpenLauncher={vi.fn()}
        onOpenRadio={vi.fn()}
        onOpenVitals={vi.fn()}
        fbDeps={deps}
        compose={{ text: "", mode: "research" }}
        onComposeConsumed={vi.fn()}
      />,
    );
    // The draft is shown in the pop-up with its Approve, not inline in the chat.
    expect(await screen.findByText("Book the flights")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Approve" })).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    // Remembered, so a reload or a return to the chat doesn't pop the same draft again.
    expect(localStorage.getItem("jbrain.planDraftsSeen")).toContain("s1:2026-12-15T21:00:00Z");
  });

  it("closes the plan pop-up once the owner approves the draft", async () => {
    localStorage.clear();
    const draft = {
      plan_id: "p1",
      session_id: "s1",
      title: "Trip",
      tasks: [{ id: "t1", title: "Book the flights", status: "todo" as const }],
      body: "# Trip\n- [ ] Book the flights",
      status: "not_approved",
      updated_at: "2026-12-15T22:00:00Z",
      results: [],
      continuation_due_at: null,
      awaiting_owner: false,
      continuations_used: 0,
      max_continuations: 20,
    };
    vi.mocked(api.getActivePlan).mockResolvedValue(draft);
    const approved = { ...draft, status: "in_work", updated_at: "2026-12-15T22:01:00Z" };
    const approvePlan = vi.spyOn(api, "approvePlan").mockImplementation(async () => {
      vi.mocked(api.getActivePlan).mockResolvedValue(approved);
      return approved;
    });
    const deps = fbDeps();
    deps.listSessions = vi.fn(async () => [
      {
        id: "s1",
        title: "Recap",
        status: "active",
        agent: "jerv",
        domain_scopes: [],
        subject_ids: [],
        created_at: "2026-06-12T00:00:00Z",
        last_active_at: "2026-06-12T00:00:00Z",
        turn_count: 3,
        plan_status: "not_approved",
      },
    ]);
    render(
      <HomeScreen
        notes={fakeController()}
        actions={fakeActions()}
        onOpenNote={vi.fn()}
        onOpenSearch={vi.fn()}
        onOpenLauncher={vi.fn()}
        onOpenRadio={vi.fn()}
        onOpenVitals={vi.fn()}
        fbDeps={deps}
        compose={{ text: "", mode: "research" }}
        onComposeConsumed={vi.fn()}
      />,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Approve" }));
    await waitFor(() => expect(approvePlan).toHaveBeenCalled());
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});

describe("HomeScreen — a chat opened from a link in another", () => {
  it("goes back to the chat the link was in", async () => {
    const deps = fbDeps();
    const [chat] = await deps.listSessions();
    if (!chat) throw new Error("no chat");
    const jerv = { ...chat, agent: "jerv", domain_scopes: [] };
    const news = { ...jerv, id: "news", title: "News" };
    deps.listSessions = vi.fn(async () => [news, { ...jerv, id: "pigs", title: "Pig video" }]);
    deps.getTranscript = vi.fn(async (id: string) => [
      { role: "user" as const, content: "hi", tools: [] },
      {
        role: "assistant" as const,
        content: id === "news" ? "It was [Pig video](chat:pigs)." : "Pigs in mud.",
        tools: [],
      },
    ]);
    render(
      <HomeScreen
        notes={fakeController()}
        actions={fakeActions()}
        onOpenNote={vi.fn()}
        onOpenSearch={vi.fn()}
        onOpenLauncher={vi.fn()}
        onOpenRadio={vi.fn()}
        onOpenVitals={vi.fn()}
        fbDeps={deps}
      />,
    );
    await screen.findByText(/It was/);
    fireEvent.click(await screen.findByRole("link", { name: /Pig video/ }));
    await screen.findByText("Pigs in mud.");
    act(() => {
      expect(closeHomeBackLayer()).toBe(true);
    });
    await screen.findByText(/It was/);
  });
});
