import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, type ChatSharedPads, type SharedPad, api } from "../api/client";
import {
  PadContextLines,
  SharedPadReceipt,
  SharedPadShelf,
  SharedPadsSection,
  SharedPadsSheet,
  ago,
  runs,
  writerName,
} from "./SharedPads";

function pad(over: Partial<SharedPad> = {}): SharedPad {
  return {
    id: "p1",
    name: "House projects",
    version: 16,
    size: 3100,
    lines: 20,
    top_lines: 3,
    updated_at: new Date(Date.now() - 2 * 60_000).toISOString(),
    deleted_at: null,
    task_id: null,
    last_writer: "c1",
    last_kind: "edit",
    chats: 3,
    last_writer_title: "Roof repair quotes",
    ...over,
  };
}

const SECTION: ChatSharedPads = {
  on: true,
  pads: [
    { id: "p1", name: "House projects", size: 3100, top_lines: 3, mode: "edit", top_chars: 160 },
    { id: "p2", name: "Gift ideas", size: 1400, top_lines: 0, mode: "read" },
    { id: "p3", name: "Meal plan", size: 2200, top_lines: 0, mode: "off" },
  ],
};

beforeEach(() => {
  vi.restoreAllMocks();
});

describe("runs", () => {
  it("cuts a pad into plain runs and marked spans, in order", () => {
    const got = runs("a\nb\nc\nd\ne\n", [{ from: 2, to: 3, at: "2026-12-22" }]);
    expect(got.map((r) => [r.from, r.lines, r.mark !== null])).toEqual([
      [1, ["a"], false],
      [2, ["b", "c"], true],
      [4, ["d", "e"], false],
    ]);
  });

  it("keeps a mark that runs past the last line inside the text", () => {
    const got = runs("a\nb", [{ from: 2, to: 9, at: "x" }]);
    expect(got.map((r) => r.lines)).toEqual([["a"], ["b"]]);
    expect(runs("", [])).toEqual([]);
  });
});

describe("words", () => {
  it("names who changed a pad and how long ago", () => {
    expect(writerName("owner", "")).toBe("You");
    expect(writerName("c1", "Roof repair quotes")).toBe("Roof repair quotes");
    expect(writerName("c9", "")).toBe("A deleted chat");
    const now = new Date("2026-12-22T15:00:00");
    expect(ago("2026-12-22T14:58:00", now)).toBe("2 min ago");
    expect(ago("2026-12-22T14:59:59", now)).toBe("just now");
    expect(ago("2026-12-22T09:12:00", now)).toMatch(/^Today /);
  });
});

describe("SharedPadsSection", () => {
  /** The section is one row; its switch and pads sit in the sheet the row opens. */
  async function openRow() {
    fireEvent.click(await screen.findByRole("button", { name: /^Shared pads/ }));
  }

  it("reads Off on its row, and On with how many pads it uses", async () => {
    const load = vi.fn().mockResolvedValue({ on: false, pads: SECTION.pads });
    const { unmount } = render(<SharedPadsSection sessionId="s1" publicLink={false} load={load} />);
    expect(await screen.findByRole("button", { name: /^Shared pads/ })).toHaveTextContent("Off");
    unmount();
    render(<SharedPadsSection sessionId="s1" publicLink={false} load={async () => SECTION} />);
    expect(await screen.findByRole("button", { name: /^Shared pads/ })).toHaveTextContent(
      /On · \d in use/,
    );
  });

  it("is off by default and says what the chat can't do", async () => {
    const load = vi.fn().mockResolvedValue({ on: false, pads: SECTION.pads });
    render(<SharedPadsSection sessionId="s1" publicLink={false} load={load} />);
    await openRow();
    expect(await screen.findByText(/can't see or change any of your 3 pads/)).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Gift ideas in this chat" })).toBeNull();
  });

  it("switches on and sets one pad's mode", async () => {
    const load = vi.fn().mockResolvedValue({ on: false, pads: SECTION.pads });
    const sw = vi.spyOn(api, "switchChatSharedPads").mockResolvedValue(SECTION);
    const set = vi.spyOn(api, "setChatSharedPad").mockResolvedValue(SECTION);
    render(<SharedPadsSection sessionId="s1" publicLink={false} load={load} />);
    await openRow();
    fireEvent.click(await screen.findByRole("switch", { name: "Use shared pads in this chat" }));
    expect(sw).toHaveBeenCalledWith("s1", true);
    const meal = await screen.findByRole("group", { name: "Meal plan in this chat" });
    expect(within(meal).getByRole("button", { name: "Off" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    fireEvent.click(within(meal).getByRole("button", { name: "Read" }));
    expect(set).toHaveBeenCalledWith("s1", "p3", "read");
    // Tapping the mode it already has sends nothing.
    fireEvent.click(within(meal).getByRole("button", { name: "Off" }));
    expect(set).toHaveBeenCalledTimes(1);
  });

  it("can't be switched on in a chat with a public link, and shows a refusal", async () => {
    const load = vi.fn().mockResolvedValue({ on: false, pads: [] });
    render(<SharedPadsSection sessionId="s1" publicLink load={load} />);
    await openRow();
    expect(await screen.findByText(/public link can't use pads/)).toBeInTheDocument();
    expect(screen.getByRole("switch", { name: "Use shared pads in this chat" })).toBeDisabled();
  });

  it("shows the server's refusal", async () => {
    const load = vi.fn().mockResolvedValue({ on: false, pads: [] });
    vi.spyOn(api, "switchChatSharedPads").mockRejectedValue(
      new ApiError(409, "This chat may not use shared pads."),
    );
    render(<SharedPadsSection sessionId="s1" publicLink={false} load={load} />);
    await openRow();
    fireEvent.click(await screen.findByRole("switch", { name: "Use shared pads in this chat" }));
    expect(await screen.findByText("This chat may not use shared pads.")).toBeInTheDocument();
  });

  it("draws nothing when the box has no pads route", async () => {
    const load = vi.fn().mockRejectedValue(new Error("404"));
    const { container } = render(
      <SharedPadsSection sessionId="s1" publicLink={false} load={load} />,
    );
    await waitFor(() => expect(load).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });
});

describe("SharedPadsSheet", () => {
  function stubPad() {
    vi.spyOn(api, "sharedPads").mockResolvedValue([pad()]);
    vi.spyOn(api, "sharedPadVersions").mockResolvedValue([
      {
        version: 16,
        writer: "c1",
        kind: "edit",
        note: "",
        size: 3100,
        created_at: new Date().toISOString(),
        marked: true,
        writer_title: "Roof repair quotes",
      },
      {
        version: 15,
        writer: "owner",
        kind: "edit",
        note: "",
        size: 3000,
        created_at: new Date().toISOString(),
        marked: false,
      },
    ]);
    vi.spyOn(api, "sharedPadChats").mockResolvedValue([
      { id: "c1", title: "Roof repair quotes", mode: "edit", on: true },
      { id: "c2", title: "Kitchen remodel", mode: "read", on: false },
    ]);
    vi.spyOn(api, "readSharedPad").mockResolvedValue({
      id: "p1",
      version: 16,
      content: "# House projects\nRoof first.\nBudget.\n## Gutters\nGuards: $7 to $12\n",
      marks: [{ from: 5, to: 5, at: "2026-12-22T10:44:00Z" }],
    });
  }

  it("lists every pad with its size, chats and last change", async () => {
    vi.spyOn(api, "sharedPads").mockResolvedValue([
      pad(),
      pad({ id: "p2", name: "Trip", chats: 0, last_writer: "owner", top_lines: 0 }),
    ]);
    render(<SharedPadsSheet onClose={vi.fn()} />);
    expect(await screen.findByText("2 of 12")).toBeInTheDocument();
    expect(screen.getByText("3.1 KB · 3 chats · loads its top")).toBeInTheDocument();
    expect(screen.getByText(/in Roof repair quotes$/)).toBeInTheDocument();
    expect(screen.getByText(/no chats/)).toBeInTheDocument();
    expect(screen.getByText(/by you$/)).toBeInTheDocument();
  });

  it("makes a new pad and opens it", async () => {
    vi.spyOn(api, "sharedPads").mockResolvedValueOnce([]);
    const make = vi.spyOn(api, "createSharedPad").mockResolvedValue(pad({ id: "p9" }));
    stubPad();
    vi.mocked(api.sharedPads).mockResolvedValueOnce([]);
    render(<SharedPadsSheet onClose={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "+ New pad" }));
    fireEvent.change(screen.getByLabelText("New pad name"), { target: { value: "Garden 2027" } });
    fireEvent.click(screen.getByRole("button", { name: "Make" }));
    expect(make).toHaveBeenCalledWith("Garden 2027");
  });

  it("shows recently deleted pads and brings one back", async () => {
    vi.spyOn(api, "sharedPads").mockImplementation(async (deleted) =>
      deleted ? [pad({ id: "g1", name: "Old list", deleted_at: new Date().toISOString() })] : [],
    );
    const back = vi.spyOn(api, "undeleteSharedPad").mockResolvedValue(pad({ id: "g1" }));
    render(<SharedPadsSheet onClose={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Recently deleted" }));
    expect(await screen.findByText("Old list")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Bring back" }));
    await waitFor(() => expect(back).toHaveBeenCalledWith("g1"));
    await waitFor(() => expect(screen.queryByText("Old list")).toBeNull());
  });

  it("opens a pad's text with its top and its marked block, and clears a mark", async () => {
    stubPad();
    const clear = vi.spyOn(api, "clearSharedPadMark").mockResolvedValue(pad({ version: 17 }));
    render(<SharedPadsSheet padId="p1" onClose={vi.fn()} />);
    const marked = await screen.findByLabelText("From outside the chat");
    expect(within(marked).getByText("Guards: $7 to $12")).toBeInTheDocument();
    expect(screen.getByText("Roof first.")).toHaveClass("top");
    expect(screen.getByText(/about \d+ tokens in every chat/)).toBeInTheDocument();
    expect(screen.getByText("## Gutters")).not.toHaveClass("top");
    fireEvent.click(within(marked).getByRole("button", { name: "Clear mark" }));
    expect(clear).toHaveBeenCalledWith("p1", 5, 16);
  });

  it("saves the owner's edit against the version he read", async () => {
    stubPad();
    const write = vi.spyOn(api, "writeSharedPad").mockResolvedValue(pad({ version: 17 }));
    render(<SharedPadsSheet padId="p1" onClose={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByLabelText("Edit House projects"), { target: { value: "new\n" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(write).toHaveBeenCalledWith("p1", "new\n", 16);
  });

  it("turns the top off and grows it a line", async () => {
    stubPad();
    const change = vi.spyOn(api, "changeSharedPad").mockResolvedValue(pad());
    render(<SharedPadsSheet padId="p1" onClose={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "One line more" }));
    expect(change).toHaveBeenCalledWith("p1", { top_lines: 4 });
    fireEvent.click(screen.getByRole("switch", { name: "Load the top into chats" }));
    expect(change).toHaveBeenCalledWith("p1", { top_lines: 0 });
  });

  it("takes two taps to delete, then closes a pad opened from a receipt", async () => {
    stubPad();
    const del = vi.spyOn(api, "deleteSharedPad").mockResolvedValue();
    const onClose = vi.fn();
    render(<SharedPadsSheet padId="p1" onClose={onClose} />);
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    expect(del).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Delete pad?" }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());
  });

  it("lists history by chat, shows a version's changes and restores it", async () => {
    stubPad();
    const restore = vi.spyOn(api, "restoreSharedPad").mockResolvedValue(pad({ version: 17 }));
    render(<SharedPadsSheet padId="p1" onClose={vi.fn()} />);
    fireEvent.click(await screen.findByRole("tab", { name: /History/ }));
    expect(screen.getByText("Roof repair quotes")).toBeInTheDocument();
    expect(screen.getByText(/marked from outside/)).toBeInTheDocument();
    vi.mocked(api.readSharedPad).mockResolvedValue({
      id: "p1",
      version: 15,
      content: "--- version 14\n+++ version 15\n-a\n+b\n",
      diff_from: 14,
      marks: [],
    });
    fireEvent.click(screen.getByText("You"));
    await waitFor(() => expect(api.readSharedPad).toHaveBeenCalledWith("p1", 15));
    fireEvent.click(screen.getByRole("button", { name: "Restore" }));
    expect(restore).toHaveBeenCalledWith("p1", 15);
  });

  it("shows the first kept version's text, having none before it to compare", async () => {
    stubPad();
    render(<SharedPadsSheet padId="p1" onClose={vi.fn()} />);
    fireEvent.click(await screen.findByRole("tab", { name: /History/ }));
    vi.mocked(api.readSharedPad).mockResolvedValue({
      id: "p1",
      version: 16,
      content: "kept text\n",
      marks: [],
    });
    fireEvent.click(screen.getByText("Roof repair quotes"));
    // v16's predecessor v15 is kept, so a diff; then v15, whose v14 is not.
    await waitFor(() => expect(api.readSharedPad).toHaveBeenCalledWith("p1", 16, 15));
    fireEvent.click(screen.getByText("You"));
    await waitFor(() => expect(api.readSharedPad).toHaveBeenCalledWith("p1", 15));
    expect(await screen.findByText("kept text")).toBeInTheDocument();
  });

  it("lists the chats that may use the pad", async () => {
    stubPad();
    render(<SharedPadsSheet padId="p1" onClose={vi.fn()} />);
    fireEvent.click(await screen.findByRole("tab", { name: /Chats/ }));
    expect(screen.getByText("Kitchen remodel")).toBeInTheDocument();
    expect(screen.getByText("Read · shared pads off in that chat")).toBeInTheDocument();
  });
});

describe("SharedPadReceipt", () => {
  const data = {
    pad_id: "p1",
    name: "House projects",
    version: 16,
    what: "Updated",
    detail: "2 lines",
    marked: true,
    undo: true,
  };

  it("names the change and undoes just that version", async () => {
    const undo = vi.spyOn(api, "undoSharedPad").mockResolvedValue(pad({ version: 17 }));
    render(<SharedPadReceipt data={data} />);
    expect(screen.getByText("2 lines · marked as from outside · v16")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(undo).toHaveBeenCalledWith("p1", 16);
    expect(await screen.findByText("Undone as v17")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });

  it("offers no Undo where the tool said none, and shows a refused one", async () => {
    const { unmount } = render(<SharedPadReceipt data={{ ...data, undo: false }} />);
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
    unmount();
    vi.spyOn(api, "undoSharedPad").mockRejectedValue(
      new ApiError(409, "A later change touched those lines."),
    );
    render(<SharedPadReceipt data={data} />);
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(await screen.findByText("A later change touched those lines.")).toBeInTheDocument();
  });

  it("lets a pad Jerv just made be renamed, and its Undo deletes it", async () => {
    stubPadLight();
    const del = vi.spyOn(api, "deleteSharedPad").mockResolvedValue();
    render(<SharedPadReceipt data={{ ...data, what: "Made", version: 1, detail: "" }} />);
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(del).toHaveBeenCalledWith("p1");
    expect(await screen.findByText(/Recently deleted keeps it/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open" })).toBeNull();
  });

  it("opens a made pad from Open", async () => {
    stubPadLight();
    render(<SharedPadReceipt data={{ ...data, what: "Made", version: 1 }} />);
    fireEvent.click(screen.getByRole("button", { name: "Open" }));
    expect(await screen.findByRole("tab", { name: /Text/ })).toBeInTheDocument();
  });

  it("opens the pad from Open", async () => {
    stubPadLight();
    render(<SharedPadReceipt data={data} />);
    fireEvent.click(screen.getByRole("button", { name: "Open" }));
    expect(await screen.findByRole("tab", { name: /Text/ })).toBeInTheDocument();
  });
});

describe("SharedPadShelf", () => {
  beforeEach(() => vi.restoreAllMocks());

  it("lists the pads this chat may use and opens one", async () => {
    stubPadLight();
    const load = vi.fn().mockResolvedValue(SECTION);
    const counts: number[] = [];
    render(
      <SharedPadShelf sessionId="c1" shown stamp={0} load={load} onCount={(n) => counts.push(n)} />,
    );
    expect(await screen.findByText("Shared pads · 2")).toBeInTheDocument();
    expect(screen.getByText("Edit · 3.1 KB")).toBeInTheDocument();
    expect(screen.getByText("Read · 1.4 KB")).toBeInTheDocument();
    expect(screen.queryByText("Meal plan")).toBeNull();
    expect(counts.at(-1)).toBe(2);
    fireEvent.click(screen.getByRole("button", { name: /House projects/ }));
    expect(await screen.findByRole("tab", { name: /Text/ })).toBeInTheDocument();
  });

  it("shows nothing while the chat's pads are off", async () => {
    const load = vi.fn().mockResolvedValue({ ...SECTION, on: false });
    const { container } = render(<SharedPadShelf sessionId="c1" shown stamp={0} load={load} />);
    await waitFor(() => expect(load).toHaveBeenCalledWith("c1"));
    expect(container).toBeEmptyDOMElement();
  });

  it("doesn't read while the panel is hidden", () => {
    const load = vi.fn().mockResolvedValue(SECTION);
    render(<SharedPadShelf sessionId="c1" shown={false} stamp={0} load={load} />);
    expect(load).not.toHaveBeenCalled();
  });
});

function stubPadLight() {
  vi.spyOn(api, "sharedPads").mockResolvedValue([pad()]);
  vi.spyOn(api, "sharedPadVersions").mockResolvedValue([]);
  vi.spyOn(api, "sharedPadChats").mockResolvedValue([]);
  vi.spyOn(api, "readSharedPad").mockResolvedValue({
    id: "p1",
    version: 16,
    content: "",
    marks: [],
  });
}

describe("PadContextLines", () => {
  it("lists the pad list and each loaded top with what it costs", async () => {
    render(<PadContextLines sessionId="s1" load={vi.fn().mockResolvedValue(SECTION)} />);
    expect(await screen.findByText("Pad list")).toBeInTheDocument();
    expect(screen.getByText(/2 pads this chat may use/)).toBeInTheDocument();
    expect(screen.getByText("House projects, top")).toBeInTheDocument();
    expect(screen.getByText("about 40 tokens")).toBeInTheDocument();
  });

  it("shows nothing in a chat with pads off", async () => {
    const load = vi.fn().mockResolvedValue({ ...SECTION, on: false });
    const { container } = render(<PadContextLines sessionId="s1" load={load} />);
    await waitFor(() => expect(load).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });
});
