import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { api } from "../api/client";
import type { RpgSeat } from "../api/client";
import { SeatCharacter } from "./SeatCharacter";

function traveller(name: string, lost: Record<string, number> = {}) {
  return {
    name,
    pack: "starwright_rules",
    lifepath: {
      step: "done",
      chars: { full: { STR: 7, DEX: 9, END: 6, INT: 8, EDU: 7, SOC: 5 }, lost, stunned: 0 },
      skills: { base: { "hull welding": 2 }, specialities: {} },
      items: ["Vacc suit", "Toolkit"],
      credits: 500,
      debt: 0,
      pension: 0,
      ship_shares: 0,
      age: 34,
      terms: 4,
      careers: [],
      associates: [],
      injuries: [],
      log: [],
    },
  } as unknown as NonNullable<RpgSeat["sheet"]>;
}

describe("SeatCharacter", () => {
  it("shows a Traveller's name, condition and sheet, and closes", () => {
    const close = vi.fn();
    const seat: RpgSeat = { seat: "s2", kind: "persona", sheet: traveller("Tamsin", { STR: 2 }) };
    render(<SeatCharacter seat={seat} portraitUrl={null} onClose={close} />);
    expect(screen.getByText("Tamsin · Traveller")).toBeInTheDocument();
    expect(screen.getByText("Wounded")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: /gear/i }));
    expect(screen.getByText("Toolkit")).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "Close" })[0] as HTMLElement);
    expect(close).toHaveBeenCalled();
  });

  it("adds the campaign log only on the owner's view of an enrolled character", async () => {
    const read = vi.spyOn(api, "rpgCampaignLog").mockResolvedValue([]);
    const seat: RpgSeat = {
      seat: "s1",
      kind: "owner",
      character_id: 3,
      sheet: traveller("Quorra"),
    };
    const { unmount } = render(<SeatCharacter seat={seat} portraitUrl={null} onClose={vi.fn()} />);
    expect(screen.queryByRole("region", { name: "Campaign log" })).not.toBeInTheDocument();
    unmount();
    render(<SeatCharacter seat={seat} portraitUrl={null} campaignId={7} onClose={vi.fn()} />);
    await screen.findByText("Nothing noted yet.");
    expect(read).toHaveBeenCalledWith(7, 3);
    read.mockRestore();
  });
});
