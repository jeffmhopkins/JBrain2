import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { type TravellerView, api } from "../../api/client";
import { TravellerCreate } from "./TravellerCreate";
import { TravellerSheet } from "./TravellerSheet";

// Invented data only: the rules pack's real glossary never enters the repo.
const TERM = {
  id: "characteristics",
  term: "Characteristics",
  kind: "rule",
  summary: "Six numbers for body and mind.",
  pages: "8",
};

function view(over: Partial<TravellerView> = {}): TravellerView {
  return {
    id: 7,
    name: "Ash",
    pack: "invented_rules",
    step: "characteristics",
    lifepath: {
      name: "Ash",
      step: "characteristics",
      upp: null,
      rolled: null,
      chars: null,
      skills: { base: {}, specialities: {} },
      age: 18,
      terms: 0,
      careers: [],
      current: null,
      education: {},
      associates: [],
      items: [],
      credits: 0,
      debt: 0,
      pension: 0,
      ship_shares: 0,
      cash_rolls: 0,
      dms: {},
      injuries: [],
      forced_next: null,
      term: {},
      muster: {},
      log: [],
    },
    options: {},
    pending: [],
    check: null,
    help: [TERM],
    glossary: [],
    characteristics: {},
    skills: {},
    roll: null,
    held: null,
    rolls: ["roll_characteristics", "survival"],
    ...over,
  };
}

afterEach(() => {
  vi.restoreAllMocks();
  localStorage.clear();
});

describe("TravellerCreate", () => {
  it("opens a step with its coach card and the pack's own ⓘ, which folds away", async () => {
    vi.spyOn(api, "traveller").mockResolvedValue(view());
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    const coach = await screen.findByRole("region", { name: "What now" });
    expect(coach).toHaveTextContent("Roll 2D six times");
    fireEvent.click(screen.getByRole("button", { name: "About Characteristics" }));
    expect(screen.getByRole("dialog", { name: "Characteristics" })).toHaveTextContent(
      "Rulebook, p8",
    );
    fireEvent.click(screen.getAllByRole("button", { name: "Close" })[1] as HTMLElement);
    fireEvent.click(screen.getByRole("button", { name: "Hide" }));
    expect(coach).not.toHaveTextContent("Roll 2D six times");
    expect(localStorage.getItem("traveller.coach.hidden")).toContain("characteristics");
  });

  it("deals the owner's dice for a step and picks them on the boards", async () => {
    vi.spyOn(api, "traveller").mockResolvedValue(view());
    const dealt = view({
      roll: { action: "roll_characteristics", args: {}, dice: 1, sides: 6, picked: [] },
    });
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(dealt);
    const pick = vi
      .spyOn(api, "travellerPick")
      .mockResolvedValue(view({ step: "assign", face: 4, faces: [6, 4, 1, 2, 3, 5], done: true }));
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: /Roll 2D six times · pick/ }));
    expect(step).toHaveBeenCalledWith(7, "roll_characteristics", {}, "mine");
    const sections = await screen.findAllByRole("button", { name: /Section 1/ });
    fireEvent.click(sections[0] as HTMLElement);
    await waitFor(() => expect(pick).toHaveBeenCalledWith(7, 0));
  });

  it("closing the dice leaves them dealt, to pick later or take back", async () => {
    const dealt = view({
      roll: { action: "survival", args: {}, dice: 2, sides: 6, picked: [] },
    });
    vi.spyOn(api, "traveller").mockResolvedValue(dealt);
    const cancel = vi.spyOn(api, "travellerCancel").mockResolvedValue(view());
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    await screen.findAllByRole("button", { name: /Section 1/ });
    const closes = screen.getAllByRole("button", { name: "Close" });
    fireEvent.click(closes[closes.length - 1] as HTMLElement);
    const back = await screen.findByRole("button", { name: "Take them back" });
    expect(screen.queryByRole("button", { name: /Section 1/ })).toBeNull();
    fireEvent.click(back);
    await waitFor(() => expect(cancel).toHaveBeenCalledWith(7));
  });

  it("closes the dice and shows the refusal when the last die's step is refused", async () => {
    const dealt = view({
      roll: { action: "survival", args: {}, dice: 1, sides: 6, picked: [] },
    });
    const traveller = vi.spyOn(api, "traveller").mockResolvedValue(dealt);
    vi.spyOn(api, "travellerPick").mockRejectedValue(new Error("The rules refuse that."));
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    const sections = await screen.findAllByRole("button", { name: /Section 1/ });
    traveller.mockResolvedValue(view({ held: { action: "survival", faces: [2] } }));
    fireEvent.click(sections[0] as HTMLElement);
    expect(await screen.findByText(/Dice already seen for/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Section 1/ })).toBeNull();
  });

  it("rolls a check an event names in words", async () => {
    vi.spyOn(api, "traveller").mockResolvedValue(
      view({
        step: "event",
        pending: [{ kind: "event", source: "Spacers event 8", text: "Roll Gambler 8+." }],
      }),
    );
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(view());
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    fireEvent.change(await screen.findByRole("textbox", { name: "Skill DM" }), {
      target: { value: "Gambler" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Roll 8\+ · pick/ }));
    expect(step).toHaveBeenCalledWith(7, "event_check", { target: 8, skill: "Gambler" }, "mine");
  });

  it("offers medical care for each injury once the lifepath is done", async () => {
    const done = view({ step: "done" });
    done.lifepath.injuries = [{ characteristic: "STR", points: 2, career: "navy", rank: 1 }];
    vi.spyOn(api, "traveller").mockResolvedValue(done);
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(view());
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(await screen.findByText(/Injury: STR −2/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Pay to restore it · pick/ }));
    expect(step).toHaveBeenCalledWith(7, "medical_care", { injury: 0 }, "mine");
  });

  const TERM_VIEW = {
    step: "term",
    options: {
      careers: [
        {
          id: "scout",
          name: "Scout",
          assignments: [
            { id: "courier", name: "Courier" },
            { id: "survey", name: "Survey" },
          ],
          drafted_only: false,
        },
        {
          id: "drifter",
          name: "Drifter",
          assignments: [{ id: "wanderer", name: "Wanderer" }],
          drafted_only: false,
        },
      ],
      education: [],
      forced: null,
    },
    guide: {
      careers: [
        {
          id: "scout",
          summary: "Invented explorers.",
          pages: "1",
          qualify: { label: "INT 5+", characteristic: "INT", dm: 1, chance: 92 },
          qualify_dms: [],
          military: false,
          assignments: [
            {
              id: "courier",
              summary: "Invented couriers.",
              survival: { label: "END 5+", chance: 83 },
              advancement: { label: "EDU 9+", chance: 28 },
            },
            { id: "survey", summary: "", survival: null, advancement: null },
          ],
        },
      ],
      education: [],
    },
  } as const;

  it("shows each career with the odds, and its assignments once opened", async () => {
    vi.spyOn(api, "traveller").mockResolvedValue(
      view(TERM_VIEW as unknown as Partial<TravellerView>),
    );
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(view());
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    const scout = await screen.findByRole("button", { name: /Scout/ });
    expect(scout).toHaveTextContent("92%");
    expect(screen.queryByText("Courier")).toBeNull();
    fireEvent.click(scout);
    fireEvent.click(screen.getByRole("button", { name: /Survey/ }));
    fireEvent.click(screen.getByRole("button", { name: /Roll to join Scout · pick/ }));
    expect(step).toHaveBeenCalledWith(
      7,
      "qualify",
      { career: "scout", assignment: "survey" },
      "mine",
    );
  });

  it("after a failed qualification offers only the draft and Drifter", async () => {
    const failed = view(TERM_VIEW as unknown as Partial<TravellerView>);
    failed.lifepath.term = { failed_qualification: true };
    vi.spyOn(api, "traveller").mockResolvedValue(failed);
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(view());
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(await screen.findByText("You didn't get in.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Scout/ })).toBeNull();
    expect(screen.getByRole("button", { name: /Roll the draft · pick/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Become a Drifter" }));
    expect(step).toHaveBeenCalledWith(
      7,
      "qualify",
      { career: "drifter", assignment: "wanderer" },
      "mine",
    );
  });

  it("lets the box roll instead", async () => {
    vi.spyOn(api, "traveller").mockResolvedValue(view());
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(view({ step: "assign" }));
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Roll for me" }));
    expect(step).toHaveBeenCalledWith(7, "roll_characteristics", {}, "engine");
  });

  it("places the six rolls and shows each one's DM", async () => {
    const assign = view({
      step: "assign",
      lifepath: { ...view().lifepath, rolled: [7, 8, 8, 9, 12, 4] },
    });
    vi.spyOn(api, "traveller").mockResolvedValue(assign);
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(view({ step: "background" }));
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    const chars = ["STR", "DEX", "END", "INT", "EDU", "SOC"];
    for (const [i, total] of ["7", "8", "8", "9", "12", "4"].entries()) {
      const chips = await screen.findAllByRole("button", { name: total });
      fireEvent.click(chips.find((c) => !(c as HTMLButtonElement).disabled) as HTMLElement);
      fireEvent.click(screen.getByRole("button", { name: new RegExp(`^${chars[i]}`) }));
    }
    expect(screen.getByRole("button", { name: /^EDU/ })).toHaveTextContent("+2");
    fireEvent.click(screen.getByRole("button", { name: "Keep these" }));
    expect(step).toHaveBeenCalledWith(
      7,
      "assign",
      { order: { STR: 0, DEX: 1, END: 2, INT: 3, EDU: 4, SOC: 5 } },
      "mine",
    );
  });

  it("shows a roll's target and DMs before it is made", async () => {
    vi.spyOn(api, "traveller").mockResolvedValue(
      view({
        step: "survival",
        check: {
          roll: "survival",
          target: 7,
          characteristics: [{ name: "END", value: 9, dm: 1 }],
          dms: [{ label: "survival DM from an event", value: -1 }],
        },
      }),
    );
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(await screen.findByText(/END 7\+/)).toBeInTheDocument();
    expect(screen.getByText("Survival DM from an event").nextSibling).toHaveTextContent("-1");
  });

  it("settles a choice with its speciality", async () => {
    vi.spyOn(api, "traveller").mockResolvedValue(
      view({
        step: "skill roll",
        pending: [
          {
            kind: "choice",
            source: "Spacers service skills 1",
            entry: "Electronics or Gambler",
            options: [
              { label: "electronics", specialities: ["comms", "sensors"] },
              { label: "gambler", specialities: null },
            ],
          },
        ],
      }),
    );
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(view());
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    const electronics = await screen.findByRole("button", { name: "electronics" });
    expect(electronics).toBeDisabled();
    fireEvent.change(screen.getByRole("combobox", { name: "Speciality of electronics" }), {
      target: { value: "sensors" },
    });
    fireEvent.click(electronics);
    expect(step).toHaveBeenCalledWith(7, "choose", { option: 0, speciality: "sensors" }, "mine");
  });

  it("says when dice already seen are held for a refused step", async () => {
    vi.spyOn(api, "traveller").mockResolvedValue(
      view({ step: "muster out", held: { action: "muster_roll", faces: [1] } }),
    );
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(
      await screen.findByText(/Dice already seen for roll the benefit: 1/),
    ).toBeInTheDocument();
  });
});

describe("TravellerSheet", () => {
  it("shows the UPP and the four tabs", async () => {
    const made = view({
      step: "done",
      lifepath: {
        ...view().lifepath,
        upp: "788997",
        chars: { full: { STR: 7, DEX: 8, END: 8, INT: 9, EDU: 9, SOC: 7 } },
        skills: { base: { pilot: 0, admin: 1 }, specialities: { pilot: { "small craft": 1 } } },
        careers: [
          {
            career: "navy",
            assignment: "long_haul",
            terms: 2,
            rank: 1,
            officer_rank: null,
            mustered: true,
          },
        ],
        credits: 12400,
      },
    });
    vi.spyOn(api, "traveller").mockResolvedValue(made);
    render(<TravellerSheet id={7} onLifepath={() => {}} onClose={() => {}} />);
    expect(await screen.findByText("788997")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Skills" }));
    expect(screen.getByText("pilot (small craft)")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Career" }));
    expect(screen.getByText(/Navy · Long Haul/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Gear" }));
    expect(screen.getByText("Cr12,400")).toBeInTheDocument();
  });
});
