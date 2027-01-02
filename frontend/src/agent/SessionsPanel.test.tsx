import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { SessionsPanel } from "./SessionsPanel";
import type { AgentSession, SessionCreate } from "./types";

function session(over: Partial<AgentSession>): AgentSession {
  return {
    id: "s1",
    title: "Health wiki cleanup",
    status: "active",
    agent: "curator",
    domain_scopes: ["health"],
    subject_ids: [],
    created_at: "2026-06-12T00:00:00Z",
    last_active_at: "2026-06-12T00:00:00Z",
    ...over,
  };
}

// Each test starts with no remembered scope, so the default seed is "everything".
beforeEach(() => localStorage.clear());

function swipeOpen(): void {
  const slide = document.querySelector(".session-slide") as HTMLElement;
  fireEvent.touchStart(slide, { touches: [{ clientX: 200, clientY: 50 }] });
  fireEvent.touchMove(slide, { touches: [{ clientX: 60, clientY: 52 }] });
  fireEvent.touchEnd(slide);
}

describe("SessionsPanel", () => {
  it("opens the Kept shelf from the top of the list once anything is kept", async () => {
    vi.spyOn(api, "keptArtifacts").mockResolvedValue([
      {
        id: "k1",
        key: "doc:Go-bag",
        kind: "document",
        title: "Go-bag",
        name: "",
        note: "",
        role: "",
        chat_title: "Storm prep",
        view: null,
        has_file: true,
        filename: "go-bag.txt",
        media_type: "text/plain",
        size_bytes: 3,
        kept_at: "2026-12-21T12:00:00Z",
      },
    ]);
    render(
      <SessionsPanel
        sessions={[session({})]}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    fireEvent.click(await screen.findByRole("button", { name: /Kept\s*1/ }));
    expect(screen.getByRole("region", { name: "Kept" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Go-bag · from Storm prep" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Back to chats" }));
    expect(await screen.findByText("Health wiki cleanup")).toBeInTheDocument();
    vi.restoreAllMocks();
  });

  it("marks the watch's day chat with a watch, not a scope dot", () => {
    render(
      <SessionsPanel
        sessions={[
          session({
            id: "w",
            title: "Watch - Dec 24, 2026",
            agent: "jerv_light",
            domain_scopes: [],
          }),
        ]}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    expect(screen.getByText("Watch - Dec 24, 2026")).toBeInTheDocument();
    expect(screen.getByLabelText("Watch chat")).toBeInTheDocument();
    expect(document.querySelector(".session-tap .dot")).toBeNull();
  });

  it("lists chats with their read-scope as a tinted dot (calm domain labels)", () => {
    render(
      <SessionsPanel
        sessions={[
          session({}), // health → "medical"
          session({ id: "s2", title: "Recap", domain_scopes: ["general", "finance"] }),
        ]}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    expect(screen.getByText("Health wiki cleanup")).toBeInTheDocument();
    expect(screen.getByText("Recap")).toBeInTheDocument();
    // Scope is the row's dot now — its label rides the title attribute.
    expect(screen.getByTitle("reads medical")).toBeInTheDocument();
    expect(screen.getByTitle("reads financial")).toBeInTheDocument();
  });

  it("shows an activity glyph + status on the chat with a live turn, not the others", () => {
    render(
      <SessionsPanel
        sessions={[
          session({}), // idle → scope dot
          session({ id: "s2", title: "Lighthouse image", domain_scopes: ["general"] }),
        ]}
        activeTurns={[{ sessionId: "s2", kind: "rendering" }]}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    // The live chat shows the (decorative) glyph and a "rendering…" status word that
    // rides the row button's accessible name.
    expect(document.querySelector(".turn-glyph.rendering")).toBeInTheDocument();
    expect(screen.getByText("rendering…")).toBeInTheDocument();
    // The idle chat keeps its plain scope dot — no glyph, no status word.
    expect(screen.getByTitle("reads medical")).toBeInTheDocument();
    expect(screen.queryByText("thinking…")).not.toBeInTheDocument();
  });

  it("shows the thinking glyph + word for a non-render turn", () => {
    render(
      <SessionsPanel
        sessions={[session({ id: "s2", title: "Weekly recap" })]}
        activeTurns={[{ sessionId: "s2", kind: "thinking" }]}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    expect(document.querySelector(".turn-glyph.thinking")).toBeInTheDocument();
    expect(screen.getByText("thinking…")).toBeInTheDocument();
  });

  it("opens a chat on tap", () => {
    const onOpen = vi.fn();
    render(
      <SessionsPanel
        sessions={[session({})]}
        onOpen={onOpen}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByText("Health wiki cleanup"));
    expect(onOpen).toHaveBeenCalledWith(expect.objectContaining({ id: "s1" }));
  });

  it("marks the open chat as current", () => {
    render(
      <SessionsPanel
        sessions={[session({})]}
        activeId="s1"
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    expect(screen.getByRole("button", { name: /Health wiki cleanup/ })).toHaveAttribute(
      "aria-current",
      "true",
    );
  });

  it("pins New chat at the foot of the panel, below the chat list", () => {
    const { container } = render(
      <SessionsPanel
        sessions={[]}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    const list = container.querySelector(".panel-list");
    const foot = container.querySelector(".panel-foot");
    expect(foot).toContainElement(screen.getByText("＋ New chat"));
    expect(list && foot && list.compareDocumentPosition(foot)).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
  });

  it("defaults a new chat to everything (one-tap start)", () => {
    render(
      <SessionsPanel
        sessions={[]}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByText("＋ New chat"));
    expect(screen.getByRole("button", { name: /Start/ })).toHaveTextContent("reads everything");
  });

  it("a preset narrows the scope without touching the grid", () => {
    render(
      <SessionsPanel
        sessions={[]}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByText("＋ New chat"));
    fireEvent.click(screen.getByRole("button", { name: "Medical" })); // preset pill
    expect(screen.getByRole("button", { name: /Start/ })).toHaveTextContent("reads medical");
    // The per-domain grid stays hidden until Custom is asked for.
    expect(screen.queryByRole("button", { name: /labs, meds/ })).not.toBeInTheDocument();
  });

  it("creates a chat from a preset and opens it", async () => {
    const created = session({ id: "new", title: "labs", domain_scopes: ["general", "health"] });
    const onCreate = vi.fn(async (_body: SessionCreate) => created);
    const onOpen = vi.fn();
    render(
      <SessionsPanel
        sessions={[]}
        onOpen={onOpen}
        onCreate={onCreate}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByText("＋ New chat"));
    fireEvent.click(screen.getByRole("button", { name: "Medical" }));
    fireEvent.change(screen.getByLabelText("Session title"), { target: { value: "labs" } });
    fireEvent.click(screen.getByRole("button", { name: /Start/ }));

    await waitFor(() => expect(onCreate).toHaveBeenCalled());
    expect(onCreate).toHaveBeenCalledWith({
      domain_scopes: ["general", "health"],
      title: "labs",
      agent: "curator",
    });
    await waitFor(() => expect(onOpen).toHaveBeenCalledWith(created));
  });

  it("a no-data agent (Jerv) hides the scope dial and starts with empty scopes", async () => {
    const created = session({ id: "j", title: "", domain_scopes: [], agent: "jerv" });
    const onCreate = vi.fn(async (_body: SessionCreate) => created);
    const onOpen = vi.fn();
    render(
      <SessionsPanel
        sessions={[]}
        onOpen={onOpen}
        onCreate={onCreate}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByText("＋ New chat"));
    // The default curator shows the scope dial.
    expect(screen.getByRole("button", { name: "Everything" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Jerv/ }));
    // Jerv reads no owner data: the scope dial is gone, replaced by the caveat.
    expect(screen.queryByRole("button", { name: "Everything" })).not.toBeInTheDocument();
    expect(screen.getByText(/No access to your notes/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Start/ }));
    await waitFor(() =>
      expect(onCreate).toHaveBeenCalledWith({ domain_scopes: [], title: "", agent: "jerv" }),
    );
    await waitFor(() => expect(onOpen).toHaveBeenCalledWith(created));
  });

  it("scopes the picker to the tab's agents — Research offers Jerv + Teacher, defaulting Jerv", async () => {
    const created = session({ id: "j", title: "", domain_scopes: [], agent: "jerv" });
    const onCreate = vi.fn(async (_body: SessionCreate) => created);
    render(
      <SessionsPanel
        sessions={[]}
        agentOptions={["jerv", "teacher"]}
        onOpen={vi.fn()}
        onCreate={onCreate}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByText("＋ New chat"));
    // Curator is not on offer here; Jerv and Teacher are. The seed is Jerv (no
    // scope dial), so Start fires straight away with empty scopes.
    expect(screen.queryByRole("button", { name: /Curator/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Jerv/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Teacher/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Everything" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Start/ }));
    await waitFor(() =>
      expect(onCreate).toHaveBeenCalledWith({ domain_scopes: [], title: "", agent: "jerv" }),
    );
  });

  it("offers the Archivist in Research and starts it as a no-data agent", async () => {
    const created = session({ id: "a", title: "", domain_scopes: [], agent: "archivist" });
    const onCreate = vi.fn(async (_body: SessionCreate) => created);
    const onOpen = vi.fn();
    render(
      <SessionsPanel
        sessions={[]}
        agentOptions={["jerv", "teacher", "archivist"]}
        onOpen={onOpen}
        onCreate={onCreate}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByText("＋ New chat"));
    // The Archivist is on offer in the Research picker.
    expect(screen.getByRole("button", { name: /Archivist/ })).toBeInTheDocument();

    const archivistOpt = screen.getByRole("button", { name: /Archivist/ });
    fireEvent.click(archivistOpt);
    // The selection sticks (aria-pressed + the .on class the picker styles green).
    expect(archivistOpt).toHaveAttribute("aria-pressed", "true");
    expect(archivistOpt.className).toContain("on");
    // It reads no owner data: the scope dial is gone, replaced by the Gmail-only caveat.
    expect(screen.queryByRole("button", { name: "Everything" })).not.toBeInTheDocument();
    expect(screen.getByText(/No access to your notes/i)).toBeInTheDocument();
    // The Start pill shows the Archivist's own hint, not a fallen-through Teacher caption.
    expect(screen.getByRole("button", { name: /Start/ })).toHaveTextContent(
      "your Gmail only, not your notes",
    );

    fireEvent.click(screen.getByRole("button", { name: /Start/ }));
    await waitFor(() =>
      expect(onCreate).toHaveBeenCalledWith({ domain_scopes: [], title: "", agent: "archivist" }),
    );
    await waitFor(() => expect(onOpen).toHaveBeenCalledWith(created));
  });

  it("offers Minecraft_Dave in Research as a no-data agent", async () => {
    const created = session({ id: "d", title: "", domain_scopes: [], agent: "minecraft_dave" });
    const onCreate = vi.fn(async (_body: SessionCreate) => created);
    render(
      <SessionsPanel
        sessions={[]}
        agentOptions={["jerv", "teacher", "archivist", "jmolt_observer", "minecraft_dave"]}
        onOpen={vi.fn()}
        onCreate={onCreate}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByText("＋ New chat"));
    const dave = screen.getByRole("button", { name: /Minecraft_Dave/ });
    expect(dave).toHaveTextContent(/family Minecraft server/);
    fireEvent.click(dave);
    expect(dave).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByRole("button", { name: "Everything" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Start/ })).toHaveTextContent(
      "the Minecraft server, not your notes",
    );
    fireEvent.click(screen.getByRole("button", { name: /Start/ }));
    await waitFor(() =>
      expect(onCreate).toHaveBeenCalledWith({
        domain_scopes: [],
        title: "",
        agent: "minecraft_dave",
      }),
    );
  });

  it("offers the Traveller rules companion in Research as a no-data agent", async () => {
    const created = session({ id: "t", title: "", domain_scopes: [], agent: "traveller_rules" });
    const onCreate = vi.fn(async (_body: SessionCreate) => created);
    render(
      <SessionsPanel
        sessions={[]}
        agentOptions={["jerv", "minecraft_dave", "traveller_rules"]}
        onOpen={vi.fn()}
        onCreate={onCreate}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByText("＋ New chat"));
    const rules = screen.getByRole("button", { name: /Traveller rules/ });
    expect(rules).toHaveTextContent(/rulebook/);
    fireEvent.click(rules);
    expect(screen.queryByRole("button", { name: "Everything" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Start/ }));
    await waitFor(() =>
      expect(onCreate).toHaveBeenCalledWith({
        domain_scopes: [],
        title: "",
        agent: "traveller_rules",
      }),
    );
  });

  it("a single-agent tab (Full Brain → Curator) shows the scope dial and no picker", () => {
    render(
      <SessionsPanel
        sessions={[]}
        agentOptions={["curator"]}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByText("＋ New chat"));
    // Only Curator is possible, so the agent picker is hidden; the scope dial stays.
    expect(screen.queryByRole("button", { name: /Jerv/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Teacher/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Start/ })).toHaveTextContent("reads everything");
  });

  it("the Teacher agent hides the scope dial and starts with no data", async () => {
    const created = session({ id: "t", title: "", domain_scopes: [], agent: "teacher" });
    const onCreate = vi.fn(async (_body: SessionCreate) => created);
    render(
      <SessionsPanel
        sessions={[]}
        onOpen={vi.fn()}
        onCreate={onCreate}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByText("＋ New chat"));
    fireEvent.click(screen.getByRole("button", { name: /Teacher/ }));
    expect(screen.queryByRole("button", { name: "Everything" })).not.toBeInTheDocument();
    expect(screen.getByText(/no access to your notes or data/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Start/ }));
    await waitFor(() =>
      expect(onCreate).toHaveBeenCalledWith({ domain_scopes: [], title: "", agent: "teacher" }),
    );
  });

  it("switching back to Curator restores the scope dial and its selection", () => {
    render(
      <SessionsPanel
        sessions={[]}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByText("＋ New chat"));
    // Narrow Curator to Medical, then flip to Jerv (dial hidden) and back.
    fireEvent.click(screen.getByRole("button", { name: "Medical" }));
    fireEvent.click(screen.getByRole("button", { name: /Jerv/ }));
    expect(screen.queryByRole("button", { name: "Medical" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Curator/ }));
    // The dial is back and still on Medical — the scope selection wasn't lost.
    expect(screen.getByRole("button", { name: "Medical" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: /Start/ })).toHaveTextContent("reads medical");
  });

  it("Custom… reveals the per-domain grid and Start disables when nothing is picked", () => {
    render(
      <SessionsPanel
        sessions={[]}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByText("＋ New chat"));
    fireEvent.click(screen.getByRole("button", { name: "Medical" })); // general + health
    fireEvent.click(screen.getByRole("button", { name: "Custom…" }));
    // The grid continues from Medical: general + health checked.
    const generalOpt = screen.getByRole("button", { name: /notes, lists, wiki/ });
    const medicalOpt = screen.getByRole("button", { name: /labs, meds/ });
    expect(generalOpt).toHaveAttribute("aria-pressed", "true");
    expect(medicalOpt).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: /Start/ })).toHaveTextContent("reads medical");
    // Deselect every source → Start can't fire against nothing.
    fireEvent.click(generalOpt);
    fireEvent.click(medicalOpt);
    expect(screen.getByRole("button", { name: /Start/ })).toBeDisabled();
  });

  it("shows the search field only once chats pile up", () => {
    const many = Array.from({ length: 7 }, (_, i) => session({ id: `s${i}`, title: `Chat ${i}` }));
    const { rerender } = render(
      <SessionsPanel
        sessions={many}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    expect(screen.getByLabelText("Search chats")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Search chats"), { target: { value: "Chat 3" } });
    expect(screen.getByText("Chat 3")).toBeInTheDocument();
    expect(screen.queryByText("Chat 4")).not.toBeInTheDocument();

    rerender(
      <SessionsPanel
        sessions={[session({})]}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    expect(screen.queryByLabelText("Search chats")).not.toBeInTheDocument();
  });

  it("swipe-left reveals the rail and a tap-again delete fires onDelete", () => {
    const onDelete = vi.fn();
    render(
      <SessionsPanel
        sessions={[session({})]}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={onDelete}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    swipeOpen();
    fireEvent.click(screen.getByRole("button", { name: /delete/ }));
    expect(onDelete).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /tap again/ }));
    expect(onDelete).toHaveBeenCalledWith("s1");
  });

  it("a Watch chat's rail is a tap-again clear alone, with no rename, share, scope or archive", () => {
    const onDelete = vi.fn();
    render(
      <SessionsPanel
        sessions={[session({ agent: "jerv_light", title: "Watch - Dec 24, 2026" })]}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={onDelete}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    swipeOpen();
    for (const gone of [/rename/, /share/, /scope/, /archive/, /delete/]) {
      expect(screen.queryByRole("button", { name: gone })).not.toBeInTheDocument();
    }
    fireEvent.click(screen.getByRole("button", { name: /clear/ }));
    expect(onDelete).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /tap again/ }));
    expect(onDelete).toHaveBeenCalledWith("s1");
  });

  it("an archived Watch chat swipes to unarchive too", () => {
    const onUnarchive = vi.fn();
    render(
      <SessionsPanel
        sessions={[session({ agent: "jerv_light", status: "archived" })]}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={onUnarchive}
        onRescope={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /Archived/ }));
    swipeOpen();
    fireEvent.click(screen.getByRole("button", { name: /unarchive/ }));
    expect(onUnarchive).toHaveBeenCalledWith("s1");
  });

  it("swipe-left → archive fires onArchive", () => {
    const onArchive = vi.fn();
    render(
      <SessionsPanel
        sessions={[session({})]}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={onArchive}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    swipeOpen();
    fireEvent.click(screen.getByRole("button", { name: /^archive/ }));
    expect(onArchive).toHaveBeenCalledWith("s1");
  });

  it("keeps archived chats in their own segment with an unarchive rail", () => {
    const onUnarchive = vi.fn();
    render(
      <SessionsPanel
        sessions={[
          session({ id: "live1", title: "Live chat" }),
          session({ id: "arch1", title: "Old chat", status: "archived" }),
        ]}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={onUnarchive}
        onRescope={vi.fn()}
      />,
    );
    // The archived chat lives in its own segment; the live one shows by default.
    expect(screen.getByText("Live chat")).toBeInTheDocument();
    expect(screen.queryByText("Old chat")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Archived/ }));
    expect(screen.getByText("Old chat")).toBeInTheDocument();

    // Its rail offers unarchive, not archive.
    const archivedRow = screen.getByText("Old chat").closest(".session-wrap") as HTMLElement;
    const slide = archivedRow.querySelector(".session-slide") as HTMLElement;
    fireEvent.touchStart(slide, { touches: [{ clientX: 200, clientY: 50 }] });
    fireEvent.touchMove(slide, { touches: [{ clientX: 60, clientY: 52 }] });
    fireEvent.touchEnd(slide);
    fireEvent.click(screen.getByRole("button", { name: /unarchive/ }));
    expect(onUnarchive).toHaveBeenCalledWith("arch1");
  });

  it("shows the compact row's turn count and a staged badge", () => {
    render(
      <SessionsPanel
        sessions={[session({ turn_count: 14, staged_count: 1 })]}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    expect(screen.getByText("14 turns")).toBeInTheDocument();
    expect(screen.getByText("1 staged")).toBeInTheDocument();
  });

  it("pills a chat a scheduled task started, not the owner's own or a plan", () => {
    render(
      <SessionsPanel
        sessions={[
          session({ id: "t", title: "Morning news", origin: "task", plan_status: "approved" }),
          session({ id: "o", title: "Mine", origin: "pwa", plan_status: "approved" }),
        ]}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    expect(screen.getAllByText("scheduled")).toHaveLength(1);
    expect(screen.queryByText("plan")).not.toBeInTheDocument();
  });

  it("pills a chat started from the phone's assistant, though the owner began it", () => {
    render(
      <SessionsPanel
        sessions={[
          session({ id: "a", title: "This screen", origin: "pwa", from_assistant: true }),
          session({ id: "o", title: "Mine", origin: "pwa" }),
        ]}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    expect(screen.getAllByText("assistant")).toHaveLength(1);
  });

  it("a chat with timers going shows the soonest countdown in place of its turn count", () => {
    const at = new Date(Date.now() + 56 * 60_000 + 10_000).toISOString();
    render(
      <SessionsPanel
        sessions={[
          session({ turn_count: 2, reminder_count: 5, next_reminder_at: at }),
          session({ id: "s2", title: "Weather", turn_count: 1 }),
        ]}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    expect(screen.getByRole("img", { name: "5 timers, next in 56 min" })).toBeInTheDocument();
    expect(screen.queryByText("2 turns")).not.toBeInTheDocument();
    expect(screen.getByText("1 turn")).toBeInTheDocument();
  });

  it("a chat with an open watch shows its pill beside the turn count, and none once it ends", () => {
    const now = Date.now();
    const pill = {
      count: 2,
      state: "pushed" as const,
      started_at: new Date(now - 30 * 60_000).toISOString(),
      expires_at: new Date(now + 75 * 60_000).toISOString(),
    };
    render(
      <SessionsPanel
        sessions={[
          session({ title: "ISS", turn_count: 4, watch_pill: pill }),
          session({ id: "s2", title: "Weather", turn_count: 1, watch_pill: null }),
        ]}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    expect(screen.getByRole("img", { name: "2 watches: pushed" })).toBeInTheDocument();
    expect(screen.getByText("4 turns")).toBeInTheDocument();
    expect(document.querySelectorAll(".watch-pill")).toHaveLength(1);
  });

  it("the rail's scope action re-scopes the chat (and doesn't open it)", () => {
    const onOpen = vi.fn();
    const onRescope = vi.fn();
    render(
      <SessionsPanel
        sessions={[session({ domain_scopes: ["general"] })]}
        onOpen={onOpen}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={onRescope}
      />,
    );
    // Swipe to the rail, then scope opens the sheet — not the chat.
    swipeOpen();
    fireEvent.click(screen.getByRole("button", { name: /scope/ }));
    expect(onOpen).not.toHaveBeenCalled();
    // Widen to Medical and save.
    fireEvent.click(screen.getByRole("button", { name: "Medical" }));
    fireEvent.click(screen.getByRole("button", { name: /Save scope/ }));
    expect(onRescope).toHaveBeenCalledWith("s1", ["general", "health"]);
  });

  it("swipe-left → rename edits the title inline and fires onRename", () => {
    const onRename = vi.fn();
    render(
      <SessionsPanel
        sessions={[session({})]}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={onRename}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    swipeOpen();
    fireEvent.click(screen.getByRole("button", { name: /rename/ }));
    const input = screen.getByLabelText("Session title");
    fireEvent.change(input, { target: { value: "Renamed" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(onRename).toHaveBeenCalledWith("s1", "Renamed");
  });

  // --- sub-agent nested rail (Wave S4) --------------------------------------

  const noop = {
    onCreate: vi.fn(),
    onClose: vi.fn(),
    onRename: vi.fn(),
    onDelete: vi.fn(),
    onArchive: vi.fn(),
    onUnarchive: vi.fn(),
    onRescope: vi.fn(),
  };

  it("nests children under their parent and excludes them from top-level bucketing", () => {
    const onOpen = vi.fn();
    render(
      <SessionsPanel
        sessions={[
          session({ id: "p1", title: "Acme vs Globex eval", agent: "jerv", subagent_count: 2 }),
          session({ id: "k1", title: "Pricing", agent: "research", parent_session_id: "p1" }),
          session({ id: "k2", title: "Security", agent: "research", parent_session_id: "p1" }),
        ]}
        onOpen={onOpen}
        {...noop}
      />,
    );
    // Parent is a top-level row; children appear only nested (in the tree group).
    expect(screen.getByText("Acme vs Globex eval")).toBeInTheDocument();
    const tree = screen.getByRole("tree");
    expect(tree).toContainElement(screen.getByText("Pricing"));
    expect(screen.getAllByRole("treeitem")).toHaveLength(2);
    // The group toggle is a real button with aria-expanded.
    const toggle = screen.getByRole("button", { name: /sub-agents \(2\)/ });
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    // Tapping a child opens it.
    fireEvent.click(screen.getByText("Pricing"));
    expect(onOpen).toHaveBeenCalledWith(expect.objectContaining({ id: "k1" }));
  });

  it("collapses the rail by default once the fan passes the threshold", () => {
    const kids = Array.from({ length: 4 }, (_, i) =>
      session({ id: `k${i}`, title: `Child ${i}`, agent: "research", parent_session_id: "p1" }),
    );
    render(
      <SessionsPanel
        sessions={[
          session({ id: "p1", title: "Big fan", agent: "jerv", subagent_count: 4 }),
          ...kids,
        ]}
        onOpen={vi.fn()}
        {...noop}
      />,
    );
    const toggle = screen.getByRole("button", { name: /sub-agents \(4\)/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("Child 0")).not.toBeInTheDocument();
    fireEvent.click(toggle);
    expect(screen.getByText("Child 0")).toBeInTheDocument();
  });

  it("shows a failed child rose and rolls up the failed count on the header", () => {
    render(
      <SessionsPanel
        sessions={[
          session({ id: "p1", title: "Eval", agent: "jerv", subagent_count: 2 }),
          session({
            id: "k1",
            title: "Pricing",
            agent: "research",
            parent_session_id: "p1",
            last_run_status: "done",
          }),
          session({
            id: "k2",
            title: "Security",
            agent: "research",
            parent_session_id: "p1",
            last_run_status: "error",
          }),
        ]}
        onOpen={vi.fn()}
        {...noop}
      />,
    );
    // The errored child reads "failed"; the clean one reads "done".
    expect(screen.getByText("failed")).toBeInTheDocument();
    expect(screen.getByText("done")).toBeInTheDocument();
    // The (settled) header rolls up the failed count, visible even collapsed.
    expect(screen.getByText(/done · 2 ran · 1 failed/)).toBeInTheDocument();
  });

  it("animates child rows live while the parent turn is the active turn", () => {
    render(
      <SessionsPanel
        sessions={[
          session({ id: "p1", title: "Live eval", agent: "jerv", subagent_count: 1 }),
          session({ id: "k1", title: "Pricing", agent: "research", parent_session_id: "p1" }),
        ]}
        activeTurns={[{ sessionId: "p1", kind: "thinking" }]}
        onOpen={vi.fn()}
        {...noop}
      />,
    );
    // The child shows the live glyph + "running" while the fan's parent turn runs.
    expect(document.querySelector(".sa-node .turn-glyph")).toBeInTheDocument();
    expect(screen.getByText("running")).toBeInTheDocument();
  });
});

describe("SessionsPanel share", () => {
  function panel(over: Partial<AgentSession>, onSharesChanged = vi.fn()) {
    return render(
      <SessionsPanel
        sessions={[session(over)]}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
        onSharesChanged={onSharesChanged}
      />,
    );
  }
  function swipe(): void {
    const slide = document.querySelector(".session-slide") as HTMLElement;
    fireEvent.touchStart(slide, { touches: [{ clientX: 200, clientY: 50 }] });
    fireEvent.touchMove(slide, { touches: [{ clientX: 60, clientY: 52 }] });
    fireEvent.touchEnd(slide);
  }

  it("puts share second on a five-action rail and opens the share sheet", async () => {
    vi.spyOn(api, "chatShares").mockResolvedValue([]);
    vi.spyOn(api, "chatShareSensitivity").mockResolvedValue([]);
    panel({});
    swipe();
    const rail = document.querySelector(".session-rail.rail-5") as HTMLElement;
    expect([...rail.querySelectorAll("button")].map((b) => b.textContent)).toEqual([
      "rename",
      "share",
      "scope",
      "archive",
      "delete",
    ]);
    fireEvent.click(screen.getByRole("button", { name: "share" }));
    expect(await screen.findByRole("button", { name: /Create share link/ })).toBeInTheDocument();
  });

  it("opens exactly as far as the rail is wide at the text size", () => {
    panel({});
    swipe();
    const slide = document.querySelector(".session-slide") as HTMLElement;
    // Five 48px actions at the default 75% text size.
    expect(slide.style.transform).toBe("translateX(-180px)");
  });

  it("marks a shared chat with a link glyph", () => {
    panel({ shared: true });
    expect(document.querySelector(".r-shared")).not.toBeNull();
  });
});

describe("which chats later ones can search", () => {
  const jerv = (over: Partial<AgentSession>) =>
    session({ agent: "jerv", domain_scopes: [], search_eligible: true, searchable: true, ...over });
  const panel = (sessions: AgentSession[], over: Record<string, unknown> = {}) => (
    <SessionsPanel
      sessions={sessions}
      agentOptions={["jerv", "teacher"]}
      onOpen={vi.fn()}
      onCreate={vi.fn()}
      onClose={vi.fn()}
      onRename={vi.fn()}
      onDelete={vi.fn()}
      onArchive={vi.fn()}
      onUnarchive={vi.fn()}
      onRescope={vi.fn()}
      {...over}
    />
  );

  it("marks a barred chat, and never one no chat could search", () => {
    render(
      panel([
        jerv({ id: "a", title: "Open" }),
        jerv({ id: "b", title: "Barred", searchable: false }),
        session({ id: "c", title: "Curator", searchable: false, search_eligible: false }),
      ]),
    );
    expect(screen.getAllByText("barred from search")).toHaveLength(1);
    expect(screen.getByText("barred from search").closest("button")).toHaveTextContent("Barred");
  });

  it("changes the switch from the row's scope sheet at once", () => {
    const onSearchable = vi.fn();
    render(panel([jerv({ searchable: false })], { onSearchable }));
    swipeOpen();
    fireEvent.click(screen.getByRole("button", { name: /scope/ }));
    const sw = screen.getByRole("switch", { name: "Future chats can search this one" });
    expect(sw).toHaveAttribute("aria-checked", "false");
    fireEvent.click(sw);
    expect(onSearchable).toHaveBeenCalledWith("s1", true);
  });

  it("offers it for a new jerv chat only, and sends a no", async () => {
    const onCreate = vi.fn(async (body: SessionCreate) => session({ agent: body.agent ?? "" }));
    render(panel([], { onCreate }));
    fireEvent.click(screen.getByRole("button", { name: /New chat/ }));
    fireEvent.click(screen.getByRole("switch", { name: "Future chats can search this one" }));
    fireEvent.click(screen.getByRole("button", { name: /Teacher/ }));
    expect(screen.queryByRole("switch")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Jerv/ }));
    fireEvent.click(screen.getByRole("button", { name: /^Start/ }));
    await waitFor(() => expect(onCreate).toHaveBeenCalled());
    expect(onCreate.mock.calls[0]?.[0]).toMatchObject({ agent: "jerv", searchable: false });
  });
});

describe("favorite chats", () => {
  const today = new Date().toISOString();
  function panel(sessions: AgentSession[], onFavorite = vi.fn()) {
    return render(
      <SessionsPanel
        sessions={sessions}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
        onFavorite={onFavorite}
      />,
    );
  }

  it("puts favorite first on a six-action rail and stars the chat", () => {
    const onFavorite = vi.fn();
    panel([session({ last_active_at: today })], onFavorite);
    swipeOpen();
    const rail = document.querySelector(".session-rail.rail-6") as HTMLElement;
    expect([...rail.querySelectorAll("button")].map((b) => b.textContent)).toEqual([
      "favorite",
      "rename",
      "share",
      "scope",
      "archive",
      "delete",
    ]);
    const slide = document.querySelector(".session-slide") as HTMLElement;
    // Six 48px actions at the default 75% text size.
    expect(slide.style.transform).toBe("translateX(-216px)");
    fireEvent.click(screen.getByRole("button", { name: "favorite" }));
    expect(onFavorite).toHaveBeenCalledWith("s1", true);
  });

  it("offers unfavorite on a starred chat", () => {
    const onFavorite = vi.fn();
    panel([session({ last_active_at: today, favorite: true })], onFavorite);
    swipeOpen();
    fireEvent.click(screen.getByRole("button", { name: "unfavorite" }));
    expect(onFavorite).toHaveBeenCalledWith("s1", false);
  });

  it("has no star on an archived chat's rail, where a star would change nothing seen", () => {
    panel([session({ status: "archived" })]);
    swipeOpen();
    expect(document.querySelector(".session-rail.rail-5")).not.toBeNull();
    expect(screen.queryByRole("button", { name: "favorite" })).not.toBeInTheDocument();
  });

  it("lists a starred chat under Favorites and still under Today, with its star", () => {
    panel([
      session({ id: "a", title: "Road trip", last_active_at: today, favorite: true }),
      session({ id: "b", title: "Pool hours", last_active_at: today }),
      session({ id: "c", title: "Old star", status: "archived", favorite: true }),
    ]);
    // The list still opens on Today, where the starred one wears its star.
    expect(screen.getByRole("button", { name: /Today\s*2/ })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(document.querySelectorAll(".r-favorite")).toHaveLength(1);
    // An archived favorite is only under Archived.
    fireEvent.click(screen.getByRole("button", { name: "Favorites 1" }));
    expect(screen.getByText("Road trip")).toBeInTheDocument();
    expect(screen.queryByText("Pool hours")).not.toBeInTheDocument();
    expect(screen.queryByText("Old star")).not.toBeInTheDocument();
  });

  it("says how to add one when there are none", () => {
    panel([session({ last_active_at: today })]);
    fireEvent.click(screen.getByRole("button", { name: "Favorites 0" }));
    expect(screen.getByText(/No favorites yet/)).toBeInTheDocument();
  });

  it("has no star or Favorites tab without a way to save one", () => {
    render(
      <SessionsPanel
        sessions={[session({ last_active_at: today })]}
        onOpen={vi.fn()}
        onCreate={vi.fn()}
        onClose={vi.fn()}
        onRename={vi.fn()}
        onDelete={vi.fn()}
        onArchive={vi.fn()}
        onUnarchive={vi.fn()}
        onRescope={vi.fn()}
      />,
    );
    expect(screen.queryByRole("button", { name: /Favorites/ })).not.toBeInTheDocument();
    swipeOpen();
    expect(document.querySelector(".session-rail.rail-5")).not.toBeNull();
  });
});
