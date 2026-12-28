import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, type TileSettings, api } from "../api/client";
import { TileLine, useTiles } from "./TileSettings";

const EMPTY: TileSettings = { email: "", password_present: false, linked: false, tiles: [] };
const LINKED: TileSettings = {
  email: "me@example.com",
  password_present: true,
  linked: true,
  tiles: [
    { name: "Keys", archetype: "KEYS" },
    { name: "Keys", archetype: "WALLET" },
  ],
};

function Harness() {
  return <TileLine t={useTiles()} />;
}

function openLine(): void {
  render(<Harness />);
  fireEvent.click(screen.getByRole("button", { name: /^Tile/ }));
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("TileLine", () => {
  it("links with the typed email and password and lists the Tiles", async () => {
    vi.spyOn(api, "getTileSettings").mockResolvedValue(EMPTY);
    const link = vi.spyOn(api, "linkTiles").mockResolvedValue(LINKED);
    openLine();
    await waitFor(() =>
      expect(screen.getByLabelText("Tile status")).toHaveTextContent("Not linked"),
    );
    const button = screen.getByRole("button", { name: "Link Tiles" });
    expect(screen.getByLabelText("Password")).toHaveAttribute("autocomplete", "new-password");
    expect(button).toBeDisabled();

    fireEvent.change(screen.getByLabelText("Email"), { target: { value: " me@example.com " } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "pw" } });
    fireEvent.click(button);

    expect(link).toHaveBeenCalledWith({ email: "me@example.com", password: "pw" });
    const list = await screen.findByRole("list", { name: "Linked Tiles" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(2);
    expect(screen.getByLabelText("Tile status")).toHaveTextContent("2 Tiles");
    expect(screen.getByLabelText("Password")).toHaveValue("");
  });

  it("refreshes with the saved sign-in, and says why a sign-in failed", async () => {
    vi.spyOn(api, "getTileSettings").mockResolvedValue(LINKED);
    const link = vi
      .spyOn(api, "linkTiles")
      .mockRejectedValue(new ApiError(400, "Tile didn't accept that email and password"));
    openLine();
    const button = await screen.findByRole("button", { name: "Refresh Tiles" });
    fireEvent.click(button);
    expect(link).toHaveBeenCalledWith({});
    expect(await screen.findByRole("alert")).toHaveTextContent("didn't accept");
  });

  it("unlinks", async () => {
    vi.spyOn(api, "getTileSettings").mockResolvedValue(LINKED);
    const unlink = vi.spyOn(api, "unlinkTiles").mockResolvedValue(EMPTY);
    openLine();
    const button = await screen.findByRole("button", { name: "Unlink Tiles" });
    await waitFor(() => expect(button).toBeEnabled());
    fireEvent.click(button);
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

  it("offers the phone's listening only inside the app, once Tiles are linked", async () => {
    vi.spyOn(api, "getTileSettings").mockResolvedValue(LINKED);
    const listen = vi.fn();
    window.__jbrainListenTiles = listen;
    try {
      openLine();
      fireEvent.click(await screen.findByRole("button", { name: "Listen with this phone too" }));
      expect(listen).toHaveBeenCalledOnce();
    } finally {
      window.__jbrainListenTiles = undefined;
    }
  });

  it("shows no phone button in a browser", async () => {
    vi.spyOn(api, "getTileSettings").mockResolvedValue(LINKED);
    openLine();
    await screen.findByLabelText("Linked Tiles");
    expect(screen.queryByRole("button", { name: "Listen with this phone too" })).toBeNull();
  });

  it("rings a Tile from the box and says how it went", async () => {
    vi.spyOn(api, "getTileSettings").mockResolvedValue({
      ...LINKED,
      tiles: [
        { id: "t1", name: "Keys", archetype: "KEYS" },
        { name: "Wallet", archetype: "WALLET" },
      ],
    });
    let done: (r: { status: "rang"; message: string }) => void = () => {};
    const ring = vi.spyOn(api, "ringTile").mockReturnValue(
      new Promise((resolve) => {
        done = resolve;
      }),
    );
    openLine();
    const button = await screen.findByRole("button", { name: "Ring Keys" });
    // A box older than the button sends no id, so that Tile gets none.
    expect(screen.queryByRole("button", { name: "Ring Wallet" })).toBeNull();
    fireEvent.click(button);
    expect(ring).toHaveBeenCalledWith("t1");
    expect(button).toHaveTextContent("Ringing…");
    expect(button).toBeDisabled();
    done({ status: "rang", message: "Keys is ringing now (for about 8 seconds)." });
    expect(await screen.findByText(/Keys is ringing now/)).toBeInTheDocument();
    expect(button).toHaveTextContent("Ring");
  });

  it("says why a ring failed", async () => {
    vi.spyOn(api, "getTileSettings").mockResolvedValue({
      ...LINKED,
      tiles: [{ id: "t1", name: "Keys", archetype: "KEYS" }],
    });
    vi.spyOn(api, "ringTile").mockRejectedValue(new ApiError(503, "Ringing isn't available"));
    openLine();
    fireEvent.click(await screen.findByRole("button", { name: "Ring Keys" }));
    expect(await screen.findByText("Ringing isn't available")).toBeInTheDocument();
  });
});
