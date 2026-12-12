import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { type RpgCampaign, api } from "../../api/client";
import { CampaignView } from "../CampaignView";
import { SeatSetup } from "../SeatSetup";
import { rule } from "../rules";
import { PLAY_CHECK_RULE } from "./coach";

// Invented campaign: Traveller screens must not carry the dice-pool game's words.
function campaign(ruleset: string | undefined): RpgCampaign {
  return {
    id: 3,
    title: "Far Lanes",
    setting: "far_lanes",
    setting_name: "Far Lanes",
    ...(ruleset ? { ruleset, rules_pack: "starwright_rules" } : {}),
    stage: "early",
    kinds: ["starter"],
    characters: [{ id: 1, name: "Quorra", playbook: null, out: false, downtime_left: 0 }],
    threads: [],
    arc: { thread_note_id: null },
    ship: null,
    factions: {},
    downtime_open: false,
    projects: {},
    healing: {},
    assets: [],
    plots: [],
  };
}

afterEach(() => vi.restoreAllMocks());

describe("Traveller wording", () => {
  it("explains a check in play with skill, the unskilled DM and Effect", () => {
    const text = PLAY_CHECK_RULE.body.join(" ");
    expect(text).toContain("level in the skill");
    expect(text).toContain("DM-3");
    expect(text).toContain("Effect");
    expect(text).toContain("8+");
  });

  it("gives a Traveller table its own seats rule, with no stress", () => {
    const text = rule("travellerSeats").body.join(" ");
    expect(text).not.toMatch(/stress|job/i);
    expect(text).toContain("referee");
  });

  it("sets a Traveller table with a referee and the Traveller seats rule", () => {
    vi.spyOn(api, "rpgPersonas").mockResolvedValue([]);
    render(
      <SeatSetup
        campaign={campaign("traveller")}
        plot={null}
        onStarted={() => {}}
        onClose={() => {}}
      />,
    );
    expect(screen.getByText("Adventure")).toBeInTheDocument();
    expect(screen.getByText(/^Referee:/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "About the table" }));
    expect(screen.getByRole("dialog", { name: "The table" })).not.toHaveTextContent("stress");
  });

  it("keeps the dice-pool table's words for its own games", () => {
    vi.spyOn(api, "rpgPersonas").mockResolvedValue([]);
    render(
      <SeatSetup
        campaign={campaign(undefined)}
        plot={null}
        onStarted={() => {}}
        onClose={() => {}}
      />,
    );
    expect(screen.getByText("Job")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "About the table" }));
    expect(screen.getByRole("dialog", { name: "The table" })).toHaveTextContent("stress out of 9");
  });

  it("shows no Stage row in a Traveller campaign", async () => {
    vi.spyOn(api, "rpgCampaign").mockResolvedValue(campaign("traveller"));
    vi.spyOn(api, "rpgCharacters").mockResolvedValue([]);
    vi.spyOn(api, "travellerGlossary").mockResolvedValue([]);
    render(
      <CampaignView id={3} onOpenCharacter={() => {}} onSetTable={() => {}} onClose={() => {}} />,
    );
    await screen.findByText("Far Lanes", { selector: ".rpg-head-t" });
    expect(screen.queryByRole("radiogroup", { name: "Stage" })).toBeNull();
  });

  it("keeps the Stage row in a dice-pool campaign", async () => {
    vi.spyOn(api, "rpgCampaign").mockResolvedValue(campaign(undefined));
    vi.spyOn(api, "rpgCharacters").mockResolvedValue([]);
    render(
      <CampaignView id={3} onOpenCharacter={() => {}} onSetTable={() => {}} onClose={() => {}} />,
    );
    await screen.findByText("Far Lanes", { selector: ".rpg-head-t" });
    expect(screen.getByRole("radiogroup", { name: "Stage" })).toBeInTheDocument();
  });
});
