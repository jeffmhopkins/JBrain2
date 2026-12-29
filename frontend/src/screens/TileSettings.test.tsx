import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, type TileSettings, type TileTracker, api } from "../api/client";
import { SettingsCategory } from "../components/SettingsList";
import { type PhoneTiles, TileLines, tilesSummary, useTiles } from "./TileSettings";

const NOW = Date.parse("2026-12-29T12:00:00Z");
const EMPTY: TileSettings = { email: "", password_present: false, linked: false, tiles: [] };
const LINKED: TileSettings = {
  email: "you@example.com",
  password_present: true,
  linked: true,
  tiles: [
    { id: "k", name: "Keys", archetype: "KEYS" },
    { id: "b", name: "Backpack", archetype: "BACKPACK" },
    // A box older than the Ring button sends no id.
    { name: "Wallet", archetype: "WALLET" },
  ],
};
const minutesAgo = (m: number) => new Date(NOW - m * 60_000).toISOString();
const HEARD: TileTracker[] = [
  {
    id: "k",
    name: "Keys",
    last_heard: {
      at: minutesAgo(1),
      lat: null,
      lon: null,
      accuracy_m: null,
      by: "box",
      place_name: "Home",
    },
    signal: { rssi: -58, at: minutesAgo(1), by: "box" },
    recent: [],
  },
  {
    id: "b",
    name: "Backpack",
    last_heard: {
      at: minutesAgo(40),
      lat: 1,
      lon: 2,
      accuracy_m: 10,
      by: "phone",
      place_name: "the Office",
    },
    signal: null,
    recent: [],
  },
];

function Harness() {
  const t = useTiles();
  return (
    <SettingsCategory title="Tiles" value={tilesSummary(t, NOW)} open onToggle={() => {}}>
      <TileLines t={t} now={NOW} />
    </SettingsCategory>
  );
}

function openAccount(): void {
  fireEvent.click(screen.getByRole("button", { name: /^(Linked|Tile account)/ }));
}

beforeEach(() => {
  vi.spyOn(api, "listTiles").mockResolvedValue(HEARD);
  vi.spyOn(api, "listLocationPlaces").mockResolvedValue([]);
});

afterEach(() => {
  vi.restoreAllMocks();
  window.__jbrainTiles = undefined;
  window.__jbrainListenTiles = undefined;
  window.__jbrainTileRang = undefined;
});

describe("Tiles in Device settings", () => {
  it("lists each Tile with where and when it was last heard, and by what", async () => {
    vi.spyOn(api, "getTileSettings").mockResolvedValue(LINKED);
    render(<Harness />);
    const list = await screen.findByRole("list", { name: "Your Tiles" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows).toHaveLength(3);
    await waitFor(() => expect(rows[0]).toHaveTextContent("Home · 1 min ago · the box"));
    expect(rows[1]).toHaveTextContent("Left at the Office · 40 min ago · your phone");
    expect(rows[2]).toHaveTextContent("Not heard yet");
    expect(screen.getByRole("button", { name: /^Tiles/ })).toHaveTextContent("3 · 1 left behind");
  });

  it("folds a linked account to one line, with no sign-in fields", async () => {
    vi.spyOn(api, "getTileSettings").mockResolvedValue(LINKED);
    render(<Harness />);
    await waitFor(() =>
      expect(screen.getByLabelText("Tile status")).toHaveTextContent("you@example.com · 3 Tiles"),
    );
    openAccount();
    expect(screen.getByRole("button", { name: "Refresh Tiles" })).toBeEnabled();
    expect(screen.queryByLabelText("Password")).toBeNull();
  });

  it("links with the typed email and password", async () => {
    // Linking reads the Tiles again, which by then finds them linked.
    vi.spyOn(api, "getTileSettings").mockResolvedValueOnce(EMPTY).mockResolvedValue(LINKED);
    const link = vi.spyOn(api, "linkTiles").mockResolvedValue(LINKED);
    render(<Harness />);
    await waitFor(() =>
      expect(screen.getByLabelText("Tile status")).toHaveTextContent("Not linked"),
    );
    expect(screen.getByRole("button", { name: /^Tiles/ })).toHaveTextContent("Not linked");
    openAccount();
    const button = screen.getByRole("button", { name: "Link Tiles" });
    expect(screen.getByLabelText("Password")).toHaveAttribute("autocomplete", "new-password");
    expect(button).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: " me@example.com " } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "pw" } });
    fireEvent.click(button);
    expect(link).toHaveBeenCalledWith({ email: "me@example.com", password: "pw" });
    expect(await screen.findByRole("list", { name: "Your Tiles" })).toBeInTheDocument();
  });

  it("offers the sign-in again when a refresh is refused", async () => {
    vi.spyOn(api, "getTileSettings").mockResolvedValue(LINKED);
    const link = vi
      .spyOn(api, "linkTiles")
      .mockRejectedValue(new ApiError(400, "Tile didn't accept that email and password"));
    render(<Harness />);
    await screen.findByRole("list", { name: "Your Tiles" });
    openAccount();
    fireEvent.click(screen.getByRole("button", { name: "Refresh Tiles" }));
    expect(link).toHaveBeenCalledWith({});
    expect(await screen.findByRole("alert")).toHaveTextContent("didn't accept");
    expect(screen.getByLabelText("Password")).toBeInTheDocument();
    // A retry keeps the fields while it signs in.
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "new" } });
    link.mockReturnValue(new Promise(() => {}));
    fireEvent.click(screen.getByRole("button", { name: "Link Tiles" }));
    expect(screen.getByLabelText("Password")).toBeInTheDocument();
  });

  it("unlinks", async () => {
    vi.spyOn(api, "getTileSettings").mockResolvedValue(LINKED);
    const unlink = vi.spyOn(api, "unlinkTiles").mockResolvedValue(EMPTY);
    render(<Harness />);
    await screen.findByRole("list", { name: "Your Tiles" });
    openAccount();
    fireEvent.click(screen.getByRole("button", { name: "Unlink Tiles" }));
    expect(unlink).toHaveBeenCalled();
    await waitFor(() =>
      expect(screen.getByLabelText("Tile status")).toHaveTextContent("Not linked"),
    );
  });

  it("reads as not linked when the box can't be reached", async () => {
    vi.spyOn(api, "getTileSettings").mockRejectedValue(new Error("offline"));
    render(<Harness />);
    await waitFor(() =>
      expect(screen.getByLabelText("Tile status")).toHaveTextContent("Not linked"),
    );
  });

  it("rings a Tile from the box and says how it went on its own row", async () => {
    vi.spyOn(api, "getTileSettings").mockResolvedValue(LINKED);
    let done: (r: { status: "rang"; message: string }) => void = () => {};
    const ring = vi.spyOn(api, "ringTile").mockReturnValue(
      new Promise((resolve) => {
        done = resolve;
      }),
    );
    render(<Harness />);
    const button = await screen.findByRole("button", { name: "Ring Keys" });
    expect(screen.queryByRole("button", { name: "Ring Wallet" })).toBeNull();
    // Until the phone can ring, the help says only the box does.
    expect(screen.getByText(/song from the box/)).toBeInTheDocument();
    fireEvent.click(button);
    expect(ring).toHaveBeenCalledWith("k");
    expect(button).toHaveTextContent("Ringing…");
    expect(screen.getByRole("button", { name: "Ring Backpack" })).toBeDisabled();
    await act(async () => done({ status: "rang", message: "Keys is ringing now." }));
    const rows = within(screen.getByRole("list", { name: "Your Tiles" })).getAllByRole("listitem");
    expect(rows[0]).toHaveTextContent("Keys is ringing now.");
    expect(button).toHaveTextContent("Ring");
  });

  it("rings from the phone when the box can't hear the Tile", async () => {
    vi.spyOn(api, "getTileSettings").mockResolvedValue(LINKED);
    vi.spyOn(api, "ringTile").mockResolvedValue({
      status: "not_heard",
      message: "The box can't hear Backpack right now.",
    });
    const ringOnPhone = vi.fn();
    window.__jbrainTiles = { state: vi.fn(), on: vi.fn(), off: vi.fn(), ring: ringOnPhone };
    render(<Harness />);
    expect(await screen.findByText(/rings from this phone/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Ring Backpack" }));
    await waitFor(() => expect(ringOnPhone).toHaveBeenCalledWith("b"));
    // Another Tile's news is not this ring's.
    act(() => window.__jbrainTileRang?.({ id: "k", done: true, ok: true, message: "no" }));
    act(() => window.__jbrainTileRang?.({ id: "b", step: "connecting" }));
    const row = () =>
      within(screen.getByRole("list", { name: "Your Tiles" })).getAllByRole("listitem")[1];
    expect(row()).toHaveTextContent("From this phone: connecting…");
    await act(async () =>
      window.__jbrainTileRang?.({
        id: "b",
        done: true,
        ok: true,
        message: "Backpack is ringing from this phone.",
      }),
    );
    expect(row()).toHaveTextContent("Backpack is ringing from this phone.");
    expect(screen.getByRole("button", { name: "Ring Backpack" })).toHaveTextContent("Ring");
  });

  it("says why the phone couldn't ring it", async () => {
    vi.spyOn(api, "getTileSettings").mockResolvedValue(LINKED);
    vi.spyOn(api, "ringTile").mockResolvedValue({ status: "not_heard", message: "not heard" });
    window.__jbrainTiles = { state: vi.fn(), on: vi.fn(), off: vi.fn(), ring: vi.fn() };
    render(<Harness />);
    fireEvent.click(await screen.findByRole("button", { name: "Ring Keys" }));
    await waitFor(() => expect(window.__jbrainTileRang).toBeDefined());
    await act(async () =>
      window.__jbrainTileRang?.({
        id: "k",
        done: true,
        ok: false,
        message: "Couldn't ring it from this phone: this phone can't hear it.",
      }),
    );
    expect(screen.getByText(/this phone can't hear it/)).toBeInTheDocument();
  });

  it("says why a ring failed", async () => {
    vi.spyOn(api, "getTileSettings").mockResolvedValue(LINKED);
    vi.spyOn(api, "ringTile").mockRejectedValue(new ApiError(503, "Ringing isn't available"));
    render(<Harness />);
    fireEvent.click(await screen.findByRole("button", { name: "Ring Keys" }));
    expect(await screen.findByText("Ringing isn't available")).toBeInTheDocument();
  });
});

describe("tilesSummary", () => {
  const read = () => {};
  const base = { setSettings: read, places: [], read };
  it("counts the Tiles, and only this account's left behind", () => {
    expect(tilesSummary({ ...base, settings: null, heard: [] }, NOW)).toBe("");
    expect(tilesSummary({ ...base, settings: EMPTY, heard: HEARD }, NOW)).toBe("Not linked");
    expect(tilesSummary({ ...base, settings: LINKED, heard: [] }, NOW)).toBe("3");
    expect(tilesSummary({ ...base, settings: LINKED, heard: HEARD }, NOW)).toBe(
      "3 · 1 left behind",
    );
    const other = { ...LINKED, tiles: LINKED.tiles.filter((x) => x.id !== "b") };
    expect(tilesSummary({ ...base, settings: other, heard: HEARD }, NOW)).toBe("2");
  });
});

describe("Listen with this phone", () => {
  function app() {
    const hooks = { state: vi.fn(), on: vi.fn(), off: vi.fn() };
    window.__jbrainTiles = hooks;
    const answer = (s: PhoneTiles) => act(() => window.__jbrainTilesState?.(s));
    return { hooks, answer };
  }

  it("shows no phone switch in a browser", async () => {
    vi.spyOn(api, "getTileSettings").mockResolvedValue(LINKED);
    render(<Harness />);
    await screen.findByRole("list", { name: "Your Tiles" });
    expect(screen.queryByRole("switch")).toBeNull();
    expect(screen.queryByText("Listen with this phone")).toBeNull();
  });

  it("shows the app's own state, and turns it on and off", async () => {
    vi.spyOn(api, "getTileSettings").mockResolvedValue(LINKED);
    const { hooks, answer } = app();
    render(<Harness />);
    const sw = await screen.findByRole("switch", { name: "Listen with this phone" });
    expect(hooks.state).toHaveBeenCalled();
    // Not known until the app answers, so it claims nothing.
    expect(sw).toBeDisabled();
    answer({ on: false, why: null });
    expect(sw).toHaveAttribute("aria-checked", "false");
    fireEvent.click(sw);
    expect(hooks.on).toHaveBeenCalledOnce();
    answer({ on: true, why: null });
    expect(sw).toHaveAttribute("aria-checked", "true");
    await waitFor(() => expect(sw).toHaveTextContent("heard 1 Tile in the last hour"));
    fireEvent.click(sw);
    expect(hooks.off).toHaveBeenCalledOnce();
  });

  it("says why it can't listen", async () => {
    vi.spyOn(api, "getTileSettings").mockResolvedValue(LINKED);
    const { answer } = app();
    render(<Harness />);
    const sw = await screen.findByRole("switch", { name: "Listen with this phone" });
    answer({ on: false, why: "nearby" });
    expect(sw).toHaveTextContent("Off · allow Nearby devices for JBrain first");
    answer({ on: true, why: "sharing" });
    expect(sw).toHaveAttribute("aria-checked", "true");
    expect(sw).toHaveTextContent("Not listening · waiting for location sharing to be on");
    answer({ on: true, why: "bluetooth" });
    expect(sw).toHaveTextContent("turn on Bluetooth");
  });

  it("stays after an unlink only while the phone still listens, so it can be stopped", async () => {
    vi.spyOn(api, "getTileSettings").mockResolvedValue(EMPTY);
    const { hooks, answer } = app();
    render(<Harness />);
    await waitFor(() => expect(hooks.state).toHaveBeenCalled());
    await waitFor(() =>
      expect(screen.getByLabelText("Tile status")).toHaveTextContent("Not linked"),
    );
    answer({ on: false, why: null });
    expect(screen.queryByRole("switch")).toBeNull();
    answer({ on: true, why: null });
    fireEvent.click(screen.getByRole("switch", { name: "Listen with this phone" }));
    expect(hooks.off).toHaveBeenCalledOnce();
  });

  it("keeps an older app's one-way button, and says it asked", async () => {
    vi.spyOn(api, "getTileSettings").mockResolvedValue(LINKED);
    const listen = vi.fn();
    window.__jbrainListenTiles = listen;
    render(<Harness />);
    fireEvent.click(await screen.findByRole("button", { name: /^Listen with this phone/ }));
    fireEvent.click(screen.getByRole("button", { name: "Listen with this phone" }));
    expect(listen).toHaveBeenCalledOnce();
    expect(screen.getAllByText("Asked").length).toBeGreaterThan(0);
  });
});
