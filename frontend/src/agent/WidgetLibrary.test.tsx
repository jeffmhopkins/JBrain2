import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, type LibraryDetail, type LibraryItem, api } from "../api/client";
import { LibrarySheet, WidgetLibraryPage, rowLine } from "./WidgetLibrary";
import type { AgentSession } from "./types";

afterEach(() => vi.restoreAllMocks());

function item(over: Partial<LibraryItem> = {}): LibraryItem {
  return {
    id: "lib-1",
    name: "wheres-the-iss",
    title: "Where's the ISS",
    description: "The space station on a world map.",
    topic: "Space",
    domain: "general",
    hosts: ["api.wheretheiss.at"],
    sources: 1,
    files: [{ name: "land.txt", filename: "world-land.txt", size: 11_000 }],
    inputs: 0,
    buttons: 0,
    alert: false,
    has_preview: true,
    used_in: 2,
    created_at: "2026-12-27T18:00:00Z",
    updated_at: "2026-12-27T18:00:00Z",
    ...over,
  };
}

const TIDES = item({
  id: "lib-2",
  name: "buoy-waves",
  title: "Buoy waves",
  description: "Wave height at a buoy.",
  topic: "Weather",
  files: [],
  inputs: 1,
  used_in: 0,
  has_preview: false,
});

function chat(over: Partial<AgentSession> = {}): AgentSession {
  return {
    id: "s1",
    title: "Launch night",
    status: "active",
    agent: "jerv",
    domain_scopes: [],
    subject_ids: [],
    created_at: "2026-12-27T10:00:00Z",
    last_active_at: "2026-12-27T17:00:00Z",
    ...over,
  };
}

function stubList(items: LibraryItem[] = [item(), TIDES]) {
  return vi.spyOn(api, "widgetLibrary").mockImplementation(async (params = {}) => ({
    items: items.filter(
      (i) =>
        (!params.topic || i.topic === params.topic) &&
        (!params.q || i.title.toLowerCase().includes(params.q.toLowerCase())),
    ),
    topics: ["Space", "Weather"],
    max: 200,
  }));
}

describe("a library row's small print", () => {
  it("says what it fetches, what goes with it and where it is used", () => {
    expect(rowLine(item())).toBe("1 address · world-land.txt · used in 2 chats");
    expect(rowLine(TIDES)).toBe("1 address · 1 input · not in a chat now");
    expect(rowLine(item({ sources: 0, files: [], used_in: 1 }))).toBe(
      "no addresses · used in 1 chat",
    );
  });
});

describe("Library B, the library page", () => {
  it("lists every saved widget, filters by topic and search, and adds one to a picked chat", async () => {
    const list = stubList();
    vi.spyOn(api, "listSessions").mockResolvedValue([
      chat(),
      chat({ id: "s2", title: "A coder chat", agent: "coder" }),
      chat({ id: "s3", title: "A helper", parent_session_id: "s1" }),
    ]);
    const add = vi.spyOn(api, "addFromLibrary").mockResolvedValue({
      widget_id: "w9",
      session_id: "s1",
      name: "wheres-the-iss",
      title: "Where's the ISS",
      ran: true,
      error: null,
    });
    const onOpenChat = vi.fn();
    render(<WidgetLibraryPage onClose={() => undefined} onOpenChat={onOpenChat} />);
    expect(await screen.findByText("Where's the ISS")).toBeTruthy();
    expect(screen.getByText("2 saved")).toBeTruthy();
    expect(screen.getByText("Buoy waves")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Weather" }));
    await waitFor(() => expect(screen.queryByText("Where's the ISS")).toBeNull());
    expect(list).toHaveBeenLastCalledWith({ q: "", topic: "Weather" });
    fireEvent.click(screen.getByRole("tab", { name: "All" }));
    fireEvent.change(screen.getByRole("searchbox", { name: "Search widgets" }), {
      target: { value: "iss" },
    });
    await waitFor(() => expect(screen.queryByText("Buoy waves")).toBeNull());

    fireEvent.click(screen.getByRole("button", { name: "Add Where's the ISS" }));
    // Only the owner's own Dave chats, never a helper's or another agent's.
    const sheet = await screen.findByRole("dialog");
    expect(await within(sheet).findByText("Launch night")).toBeTruthy();
    expect(within(sheet).queryByText("A coder chat")).toBeNull();
    expect(within(sheet).queryByText("A helper")).toBeNull();
    fireEvent.click(within(sheet).getByRole("button", { name: /Launch night/ }));
    await waitFor(() => expect(add).toHaveBeenCalledWith("lib-1", "s1"));
    expect(await screen.findByText("Added to “Launch night”")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Open chat" }));
    expect(onOpenChat).toHaveBeenCalledWith("s1");
  });

  it("says why an add was refused, in the box's words", async () => {
    stubList();
    vi.spyOn(api, "listSessions").mockResolvedValue([chat()]);
    vi.spyOn(api, "addFromLibrary").mockRejectedValue(
      new ApiError(
        409,
        "It was saved from a health chat, so it goes only in a chat that sees health.",
      ),
    );
    render(<WidgetLibraryPage onClose={() => undefined} />);
    fireEvent.click(await screen.findByRole("button", { name: "Add Where's the ISS" }));
    fireEvent.click(await screen.findByRole("button", { name: /Launch night/ }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/health chat/);
  });

  it("says when nothing is saved yet", async () => {
    stubList([]);
    render(<WidgetLibraryPage onClose={() => undefined} />);
    expect(await screen.findByText(/Nothing saved yet/)).toBeTruthy();
  });
});

describe("a widget's page", () => {
  const DETAIL: LibraryDetail = {
    ...item(),
    chats: [
      { id: "s1", title: "ISS Position Tracking" },
      { id: "s2", title: "Space night" },
    ],
    saved_from: { id: "s1", title: "ISS Position Tracking" },
    input_labels: [],
  };

  it("shows what it fetches, its files and its chats, and Remove takes a second tap", async () => {
    stubList();
    vi.spyOn(api, "widgetLibraryItem").mockResolvedValue(DETAIL);
    const remove = vi.spyOn(api, "removeFromLibrary").mockResolvedValue(undefined);
    render(<WidgetLibraryPage onClose={() => undefined} />);
    fireEvent.click(await screen.findByRole("button", { name: "Open Where's the ISS" }));
    expect(await screen.findByText(/from “ISS Position Tracking”/)).toBeTruthy();
    expect(screen.getByText("api.wheretheiss.at")).toBeTruthy();
    expect(screen.getByText("world-land.txt (11 kB)")).toBeTruthy();
    expect(screen.getByText("ISS Position Tracking · Space night")).toBeTruthy();
    expect(screen.getByText(/leaves the copies already in chats/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Remove Where's the ISS" }));
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Tap again to remove Where's the ISS" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("lib-1"));
    // Back on the list, read again.
    expect(await screen.findByText("2 saved")).toBeTruthy();
  });

  it("opens the chat picker from Add to a chat…", async () => {
    stubList();
    vi.spyOn(api, "widgetLibraryItem").mockResolvedValue(DETAIL);
    vi.spyOn(api, "listSessions").mockResolvedValue([chat()]);
    render(<WidgetLibraryPage onClose={() => undefined} />);
    fireEvent.click(await screen.findByRole("button", { name: "Open Where's the ISS" }));
    fireEvent.click(await screen.findByRole("button", { name: "Add to a chat…" }));
    expect(await screen.findByText("Add “Where's the ISS” to a chat")).toBeTruthy();
  });
});

describe("the C sheet in a chat", () => {
  it("lists only what this chat may hold and adds one to it", async () => {
    const list = stubList();
    const add = vi.spyOn(api, "addFromLibrary").mockResolvedValue({
      widget_id: "w9",
      session_id: "s1",
      name: "wheres-the-iss-2",
      title: "Where's the ISS",
      ran: true,
      error: null,
    });
    const onAdded = vi.fn();
    render(<LibrarySheet chatId="s1" onClose={() => undefined} onAdded={onAdded} />);
    expect(await screen.findByText("Add a widget to this chat")).toBeTruthy();
    expect(list).toHaveBeenCalledWith({ sessionId: "s1", q: "" });
    // The sheet's rows are compact: no topic tag or small print.
    expect(screen.queryByText("Space")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Add Where's the ISS" }));
    await waitFor(() => expect(add).toHaveBeenCalledWith("lib-1", "s1"));
    expect(onAdded).toHaveBeenCalledWith("Where's the ISS");
    expect(screen.getByText(/Dave can also find one/)).toBeTruthy();
  });

  it("says the cap when the chat is full", async () => {
    stubList();
    vi.spyOn(api, "addFromLibrary").mockRejectedValue(
      new ApiError(409, "this chat already holds 5 widgets; delete one first."),
    );
    render(<LibrarySheet chatId="s1" onClose={() => undefined} onAdded={() => undefined} />);
    fireEvent.click(await screen.findByRole("button", { name: "Add Where's the ISS" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/already holds 5/);
  });
});
