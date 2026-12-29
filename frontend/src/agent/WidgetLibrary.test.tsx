import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, type LibraryDetail, type LibraryItem, api } from "../api/client";
import { WidgetLibraryPage, rowLine } from "./WidgetLibrary";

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
    preview_at: null,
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
  it("lists every saved widget, filters by topic and search, and leaves adding to Dave", async () => {
    const list = stubList();
    render(<WidgetLibraryPage onClose={() => undefined} />);
    expect(await screen.findByText("Where's the ISS")).toBeTruthy();
    expect(screen.getByText("2 saved")).toBeTruthy();
    expect(screen.getByText("Buoy waves")).toBeTruthy();
    // No Add anywhere: Dave adds one when the owner asks (owner, 2026-12-27).
    expect(screen.queryByRole("button", { name: /^Add/ })).toBeNull();
    expect(screen.getByText(/Ask Dave to add one to a chat/)).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Weather" }));
    await waitFor(() => expect(screen.queryByText("Where's the ISS")).toBeNull());
    expect(list).toHaveBeenLastCalledWith({ q: "", topic: "Weather" });
    fireEvent.click(screen.getByRole("tab", { name: "All" }));
    fireEvent.change(screen.getByRole("searchbox", { name: "Search widgets" }), {
      target: { value: "iss" },
    });
    await waitFor(() => expect(screen.queryByText("Buoy waves")).toBeNull());
    expect(list).toHaveBeenLastCalledWith({ q: "iss" });
  });

  it("says when nothing is saved yet, and why a read failed", async () => {
    stubList([]);
    const { unmount } = render(<WidgetLibraryPage onClose={() => undefined} />);
    expect(await screen.findByText(/Nothing saved yet/)).toBeTruthy();
    unmount();
    vi.spyOn(api, "widgetLibrary").mockRejectedValue(
      new ApiError(503, "The widget library isn't on this box."),
    );
    render(<WidgetLibraryPage onClose={() => undefined} />);
    expect((await screen.findByRole("alert")).textContent).toMatch(/isn't on this box/);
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
    expect(screen.getByText(/Ask Dave to add it to a chat/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Add to a chat/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Remove Where's the ISS" }));
    expect(remove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Tap again to remove Where's the ISS" }));
    await waitFor(() => expect(remove).toHaveBeenCalledWith("lib-1"));
    // Back on the list, read again.
    expect(await screen.findByText("2 saved")).toBeTruthy();
  });

  it("opens its picture full screen and says how old it is", async () => {
    stubList();
    vi.spyOn(api, "widgetLibraryItem").mockResolvedValue(DETAIL);
    render(<WidgetLibraryPage onClose={() => undefined} />);
    fireEvent.click(await screen.findByRole("button", { name: "Open Where's the ISS" }));
    expect(await screen.findByText(/^Picture from when it was saved, Dec 27/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Open Where's the ISS full screen" }));
    const shown = await screen.findAllByRole("img", { name: /Where's the ISS, picture from/ });
    expect(shown.length).toBe(2);
    fireEvent.click(screen.getByRole("button", { name: "Close image" }));
    await waitFor(() =>
      expect(screen.getAllByRole("img", { name: /Where's the ISS, picture from/ }).length).toBe(1),
    );
  });

  it("refreshes the picture, and keeps the old one when the run fails", async () => {
    stubList();
    vi.spyOn(api, "widgetLibraryItem").mockResolvedValue(DETAIL);
    const fresh = { ...DETAIL, preview_at: "2026-12-28T22:15:00Z" };
    const refresh = vi
      .spyOn(api, "refreshLibraryItem")
      .mockResolvedValueOnce({ item: fresh, error: null })
      .mockResolvedValueOnce({ item: fresh, error: "the code failed: KeyError: 'net'" });
    render(<WidgetLibraryPage onClose={() => undefined} />);
    fireEvent.click(await screen.findByRole("button", { name: "Open Where's the ISS" }));
    fireEvent.click(await screen.findByRole("button", { name: "Refresh Where's the ISS" }));
    await waitFor(() => expect(refresh).toHaveBeenCalledWith("lib-1"));
    expect(await screen.findByText(/^Picture from Dec 28/)).toBeTruthy();
    const pic = screen.getByRole("img", { name: /Where's the ISS, picture from/ });
    expect(pic.getAttribute("src")).toContain("?v=2026-12-28T22%3A15%3A00Z");
    fireEvent.click(screen.getByRole("button", { name: "Refresh Where's the ISS" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/didn’t refresh/);
    expect(screen.queryByText(/KeyError/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Details" }));
    expect(screen.getByText(/KeyError: 'net'/)).toBeTruthy();
  });

  it("offers Refresh for a widget with no picture yet", async () => {
    stubList();
    vi.spyOn(api, "widgetLibraryItem").mockResolvedValue({ ...DETAIL, has_preview: false });
    vi.spyOn(api, "refreshLibraryItem").mockRejectedValue(
      new ApiError(409, "Where's the ISS is already refreshing."),
    );
    render(<WidgetLibraryPage onClose={() => undefined} />);
    fireEvent.click(await screen.findByRole("button", { name: "Open Where's the ISS" }));
    expect(await screen.findByText("No picture yet")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /full screen/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Refresh Where's the ISS" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/already refreshing/);
  });

  it("turns only the arrow while it refreshes, never the app's tiny spinner on the chip", async () => {
    stubList();
    vi.spyOn(api, "widgetLibraryItem").mockResolvedValue(DETAIL);
    let done: (v: { item: LibraryDetail; error: string | null }) => void = () => undefined;
    vi.spyOn(api, "refreshLibraryItem").mockReturnValue(
      new Promise((resolve) => {
        done = resolve;
      }),
    );
    render(<WidgetLibraryPage onClose={() => undefined} />);
    fireEvent.click(await screen.findByRole("button", { name: "Open Where's the ISS" }));
    fireEvent.click(await screen.findByRole("button", { name: "Refresh Where's the ISS" }));
    const chip = await screen.findByRole("button", { name: "Refreshing Where's the ISS" });
    // `.spin` is the app's 9px amber spinner: on the chip it shrank and spun the whole button.
    expect(chip.classList.contains("spin")).toBe(false);
    expect(chip.classList.contains("wg-busy")).toBe(true);
    expect(chip.querySelector("svg")).toBeTruthy();
    done({ item: DETAIL, error: null });
    expect(await screen.findByRole("button", { name: "Refresh Where's the ISS" })).toBeTruthy();
  });

  it("shares a general widget from a sheet, and says why a firewalled one can't be", async () => {
    stubList();
    vi.spyOn(api, "widgetLibraryItem").mockResolvedValue(DETAIL);
    vi.spyOn(api, "widgetShares").mockResolvedValue([]);
    render(<WidgetLibraryPage onClose={() => undefined} />);
    fireEvent.click(await screen.findByRole("button", { name: "Open Where's the ISS" }));
    fireEvent.click(await screen.findByRole("button", { name: "Share Where's the ISS" }));
    expect(await screen.findByRole("button", { name: /Create share link/ })).toBeTruthy();
    expect(screen.getByText(/turns off its share links/)).toBeTruthy();
  });

  it("offers no Share for a widget saved from a health chat", async () => {
    stubList();
    vi.spyOn(api, "widgetLibraryItem").mockResolvedValue({ ...DETAIL, domain: "health" });
    render(<WidgetLibraryPage onClose={() => undefined} />);
    fireEvent.click(await screen.findByRole("button", { name: "Open Where's the ISS" }));
    expect(await screen.findByText(/saved from a health chat, so it can't be shared/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Share Where's the ISS" })).toBeNull();
  });
});
