import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, type RpgLogEntry, api } from "../api/client";
import { CampaignLog } from "./CampaignLog";

const at = "2026-12-12T10:00:00+00:00";
const mine: RpgLogEntry = { at, by: "owner", text: "Owes Marr 200 Cr." };
const seats: RpgLogEntry = { at, by: "seat", game: 4, text: "Met Ivo at the dock." };

afterEach(() => vi.restoreAllMocks());

describe("CampaignLog", () => {
  it("lists the log newest first and adds an entry", async () => {
    vi.spyOn(api, "rpgCampaignLog").mockResolvedValue([mine, seats]);
    const add = vi
      .spyOn(api, "rpgAddCampaignLog")
      .mockResolvedValue([mine, seats, { at, by: "owner", text: "Paid Marr." }]);
    render(<CampaignLog campaignId={7} characterId={2} name="Quorra" />);
    const items = await screen.findAllByRole("listitem");
    expect(items[0]).toHaveTextContent("Met Ivo at the dock.");
    expect(items[0]).toHaveTextContent("Their AI player");
    expect(items[1]).toHaveTextContent("You");
    fireEvent.change(screen.getByLabelText("New log entry"), {
      target: { value: "  Paid Marr. " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add to log" }));
    await screen.findByText("Paid Marr.");
    expect(add).toHaveBeenCalledWith(7, 2, "Paid Marr.");
    expect(screen.getByLabelText("New log entry")).toHaveValue("");
  });

  it("edits and deletes an entry by its place in the stored log", async () => {
    vi.spyOn(api, "rpgCampaignLog").mockResolvedValue([mine, seats]);
    const edit = vi
      .spyOn(api, "rpgEditCampaignLog")
      .mockResolvedValueOnce([{ ...mine, text: "Owes Marr 100 Cr." }, seats])
      .mockResolvedValueOnce([seats]);
    render(<CampaignLog campaignId={7} characterId={2} name="Quorra" />);
    const edits = await screen.findAllByRole("button", { name: "Edit" });
    fireEvent.click(edits[1] as HTMLElement); // the older entry, shown second
    fireEvent.change(screen.getByLabelText("Rewrite this entry"), {
      target: { value: "Owes Marr 100 Cr." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByText("Owes Marr 100 Cr.");
    expect(edit).toHaveBeenCalledWith(7, 2, 0, "Owes Marr 200 Cr.", "Owes Marr 100 Cr.");
    fireEvent.click(screen.getAllByRole("button", { name: "Delete" })[1] as HTMLElement);
    await waitFor(() => expect(screen.queryByText("Owes Marr 100 Cr.")).not.toBeInTheDocument());
    expect(edit).toHaveBeenLastCalledWith(7, 2, 0, "Owes Marr 100 Cr.", null);
  });

  it("reloads the log when it changed underneath an edit", async () => {
    vi.spyOn(api, "rpgCampaignLog")
      .mockResolvedValueOnce([mine])
      .mockResolvedValueOnce([seats, mine]);
    vi.spyOn(api, "rpgEditCampaignLog").mockRejectedValue(new ApiError(409, "changed"));
    render(<CampaignLog campaignId={7} characterId={2} name="Quorra" />);
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    await screen.findByText(/The log changed while you had it open/);
    expect(screen.getByText("Met Ivo at the dock.")).toBeInTheDocument();
  });

  it("says when there is nothing yet", async () => {
    vi.spyOn(api, "rpgCampaignLog").mockResolvedValue([]);
    render(<CampaignLog campaignId={7} characterId={2} name="Quorra" />);
    await screen.findByText("Nothing noted yet.");
  });
});
