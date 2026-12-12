import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, type RpgSnapshot, type RpgSnapshotDetail, api } from "../api/client";
import { SavePoints } from "./SavePoints";

const at = "2026-12-12T10:00:00+00:00";
const before: RpgSnapshot = {
  id: 3,
  kind: "game_start",
  kind_words: "Before a game",
  label: "Before The Lantern job",
  pinned: false,
  campaign_id: 7,
  game_id: 4,
  created_at: at,
  summary: { name: "Quorra", credits: 12000, upp: "789A76", condition: "wounded" },
};
const mine: RpgSnapshot = {
  ...before,
  id: 5,
  kind: "manual",
  kind_words: "Saved by you",
  label: "Before the shop",
  pinned: true,
  summary: { name: "Quorra", credits: 4000, upp: "789A76", condition: "fit" },
};
const detail: RpgSnapshotDetail = {
  ...before,
  changes: ["Credits: Cr4,000 → Cr12,000", "Gear lost: Medkit"],
  sheet_md: "# Quorra\n\nCr12,000",
};

afterEach(() => vi.restoreAllMocks());

describe("SavePoints", () => {
  it("lists save points newest first and takes one by name", async () => {
    vi.spyOn(api, "rpgSnapshots").mockResolvedValueOnce([before]).mockResolvedValue([mine, before]);
    const take = vi.spyOn(api, "rpgTakeSnapshot").mockResolvedValue(mine);
    render(<SavePoints characterId={2} name="Quorra" onReverted={() => {}} />);
    const first = await screen.findByRole("button", { name: /Before The Lantern job/ });
    expect(first).toHaveTextContent("Before a game");
    expect(first).toHaveTextContent("Cr12,000 · 789A76 · wounded");
    fireEvent.change(screen.getByLabelText("Name this save point"), {
      target: { value: "  Before the shop " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save now" }));
    await screen.findByText("Saved “Before the shop”.");
    expect(take).toHaveBeenCalledWith(2, "Before the shop");
    const rows = screen.getAllByRole("listitem");
    expect(rows[0]).toHaveTextContent("Before the shop");
    expect(rows[0]).not.toHaveTextContent("fit");
    expect(screen.getByLabelText("Name this save point")).toHaveValue("");
  });

  it("opens one to say what going back would change, and goes back after a second tap", async () => {
    vi.spyOn(api, "rpgSnapshots").mockResolvedValue([before]);
    vi.spyOn(api, "rpgSnapshot").mockResolvedValue(detail);
    const revert = vi
      .spyOn(api, "rpgRevertSnapshot")
      .mockResolvedValue({ character: {} as never, saved_as: 9 });
    const reverted = vi.fn();
    render(<SavePoints characterId={2} name="Quorra" onReverted={reverted} />);
    fireEvent.click(await screen.findByRole("button", { name: /Before The Lantern job/ }));
    await screen.findByText("Credits: Cr4,000 → Cr12,000");
    expect(screen.getByText("Gear lost: Medkit")).toBeInTheDocument();
    expect(screen.getByText(/Cr12,000$/, { selector: "pre" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Go back to this" }));
    expect(revert).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Yes, put Quorra back" }));
    await screen.findByText(/Quorra is back as “Before The Lantern job” left them/);
    expect(revert).toHaveBeenCalledWith(2, 3);
    expect(reverted).toHaveBeenCalled();
  });

  it("says when nothing differs, and cancels or deletes", async () => {
    vi.spyOn(api, "rpgSnapshots").mockResolvedValueOnce([before]).mockResolvedValue([]);
    vi.spyOn(api, "rpgSnapshot").mockResolvedValue({ ...detail, changes: [] });
    const del = vi.spyOn(api, "rpgDeleteSnapshot").mockResolvedValue();
    render(<SavePoints characterId={2} name="Quorra" onReverted={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: /Before The Lantern job/ }));
    await screen.findByText("Nothing differs from Quorra now.");
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("button", { name: "Go back to this" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    fireEvent.click(screen.getByRole("button", { name: "Yes, delete it" }));
    await screen.findByText("No save points yet.");
    expect(del).toHaveBeenCalledWith(2, 3);
  });

  it("shows the box's reason when a game still holds the character, and closes a row", async () => {
    vi.spyOn(api, "rpgSnapshots").mockResolvedValue([before]);
    vi.spyOn(api, "rpgSnapshot").mockResolvedValue(detail);
    vi.spyOn(api, "rpgRevertSnapshot").mockRejectedValue(
      new ApiError(409, "That character is in a game that is still going."),
    );
    render(<SavePoints characterId={2} name="Quorra" onReverted={() => {}} />);
    const row = await screen.findByRole("button", { name: /Before The Lantern job/ });
    fireEvent.click(row);
    fireEvent.click(await screen.findByRole("button", { name: "Go back to this" }));
    fireEvent.click(screen.getByRole("button", { name: "Yes, put Quorra back" }));
    await screen.findByText(/still going/);
    fireEvent.click(row);
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Go back to this" })).not.toBeInTheDocument(),
    );
  });

  it("shows a load failure", async () => {
    vi.spyOn(api, "rpgSnapshots").mockRejectedValue(new ApiError(503, "The RPG isn't here."));
    render(<SavePoints characterId={2} name="Quorra" onReverted={() => {}} />);
    await screen.findByText(/isn't here/);
  });
});
