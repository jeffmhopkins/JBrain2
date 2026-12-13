import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { StrictMode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { type TravellerPending, type TravellerView, api } from "../../api/client";
import { closeTopModalLayer } from "../../backLayers";
import { TravellerCreate } from "./TravellerCreate";
import { TravellerSheet } from "./TravellerSheet";

/** Tap one card of a pick (they replaced dropdowns): the group by its label, the card by name. */
function pick(group: string, option: string) {
  const cards = within(screen.getByRole("group", { name: group }));
  fireEvent.click(cards.getByRole("button", { name: new RegExp(`^${option}`, "i") }));
}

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

// jsdom has no blob URLs; a preview only needs one to show. Undone after each test.
let blobUrls = 0;
function stubBlobUrls(): void {
  Object.defineProperty(URL, "createObjectURL", {
    configurable: true,
    value: () => `blob:preview-${++blobUrls}`,
  });
  Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: () => {} });
}
afterEach(() => {
  // Unmount first: a preview revokes its URL as it goes.
  cleanup();
  Reflect.deleteProperty(URL, "createObjectURL");
  Reflect.deleteProperty(URL, "revokeObjectURL");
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

  it("turns an event's words into steps to tap, and shows the check's result", async () => {
    const event = view({
      step: "event",
      pending: [
        {
          kind: "event",
          source: "spacers event 8",
          text: "Roll Gambler 8+. If you succeed, gain Pilot 1 or one level in any skill you have.",
          hints: [
            {
              sentence: "Roll Gambler 8+.",
              actions: [
                {
                  label: "Roll Gambler 8+",
                  action: "event_check",
                  args: { target: 8, skill: "Gambler" },
                  dice: true,
                },
              ],
            },
            {
              sentence: "If you succeed, gain Pilot 1 or one level in any skill you have.",
              actions: [
                {
                  label: "Gain Pilot 1",
                  action: "adjust",
                  args: { kind: "skill", args: { skill: "Pilot", level: 1 } },
                  specialities: ["small craft", "spacecraft"],
                },
                { label: "Raise one of your skills by one level", pick: "own_skill" },
              ],
            },
          ],
          own_skills: [{ label: "Admin 1 → 2", skill: "Admin", specialities: null }],
        },
      ],
    });
    const after = structuredClone(event);
    const held = after.pending[0] as TravellerPending;
    held.steps = { "0": { check: "success", total: 9, target: 8 } };
    held.outcome = "success";
    after.lifepath.log = [
      { term: 1, what: "check for spacers event 8", total: 9, target: 8, outcome: "success" },
    ];
    vi.spyOn(api, "traveller").mockResolvedValue(event);
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(after);
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(await screen.findByText(/step 1 of 2/)).toBeInTheDocument();
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.queryByRole("button", { name: "Gain Pilot 1" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Roll Gambler 8\+ · pick/ }));
    expect(step).toHaveBeenCalledWith(
      7,
      "event_check",
      { target: 8, skill: "Gambler", step: 0 },
      "mine",
    );
    expect(await screen.findByText("You rolled 9 against 8+: success.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Next step" }));
    expect(screen.getByText(/step 2 of 2/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Gain Pilot 1/ }));
    const pilot = screen.getByRole("button", { name: "Gain Pilot (pick one)" });
    expect(pilot).toBeDisabled();
    pick("Which Pilot?", "spacecraft");
    fireEvent.click(await screen.findByRole("button", { name: "Gain Pilot (spacecraft)" }));
    await waitFor(() =>
      expect(step).toHaveBeenCalledWith(
        7,
        "adjust",
        { kind: "skill", step: 1, args: { skill: "Pilot", level: 1, speciality: "spacecraft" } },
        "mine",
      ),
    );
    pick("Which of your skills", "Admin");
    fireEvent.click(await screen.findByRole("button", { name: "Raise Admin 1 → 2" }));
    await waitFor(() =>
      expect(step).toHaveBeenCalledWith(
        7,
        "adjust",
        { kind: "skill", step: 1, args: { skill: "Admin" } },
        "mine",
      ),
    );
  });

  it("waits for every change a step gives, then turns an associate the Traveller has", async () => {
    const event = view({
      step: "event",
      pending: [
        {
          kind: "event",
          source: "rogue event 3",
          text: "Gain an Ally but gain an Enemy. That Ally becomes a Rival or Enemy.",
          hints: [
            {
              sentence: "Gain an Ally but gain an Enemy.",
              actions: [
                { label: "Add an Ally", action: "adjust", args: { kind: "ally", args: {} } },
                { label: "Add an Enemy", action: "adjust", args: { kind: "enemy", args: {} } },
              ],
            },
            {
              sentence: "That Ally becomes a Rival or Enemy.",
              actions: [
                {
                  label: "Turn your Ally into a Rival or Enemy",
                  pick: "convert",
                  from: ["ally"],
                  to: ["rival", "enemy"],
                },
              ],
            },
          ],
          associates: [{ index: 0, kind: "ally", note: "school" }],
        },
      ],
    });
    const half = structuredClone(event);
    (half.pending[0] as TravellerPending).steps = {
      "0": { applied: [{ kind: "ally", args: {} }] },
    };
    const both = structuredClone(event);
    (both.pending[0] as TravellerPending).steps = {
      "0": {
        applied: [
          { kind: "ally", args: {} },
          { kind: "enemy", args: {} },
        ],
      },
    };
    vi.spyOn(api, "traveller").mockResolvedValue(event);
    const step = vi
      .spyOn(api, "travellerStep")
      .mockResolvedValueOnce(half)
      .mockResolvedValueOnce(both)
      .mockResolvedValue(both);
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(
      await screen.findByText("You get all 2 of these: tap each one. 0 of 2 taken."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Next step" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Add an Ally" }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "✓ Add an Ally" })).toBeInTheDocument(),
    );
    expect(screen.getByText(/1 of 2 taken\./)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Next step" })).toBeNull();
    // The last claim moves on to the next step by itself.
    fireEvent.click(screen.getByRole("button", { name: "Add an Enemy" }));
    expect(await screen.findByText("Your Ally (school) turns on you.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "They become a Rival" }));
    await waitFor(() =>
      expect(step).toHaveBeenLastCalledWith(
        7,
        "adjust",
        { kind: "convert_associate", step: 1, args: { index: 0, to: "rival" } },
        "mine",
      ),
    );
  });

  it("asks what a budget benefit actually is, one question at a time", async () => {
    const gear = (id: string, name: string, category: string, cost: number) => ({
      id: `weapons:${id}`,
      name,
      section: "weapons",
      category,
      cost,
      tl: 8,
      summary: `A ${name.toLowerCase()}.`,
      stats: { damage: "2D" },
    });
    const muster = view({
      step: "muster out",
      pending: [
        {
          kind: "item",
          source: "navy benefit",
          benefit: "Weapon",
          budget: 1000,
          tl: 12,
          gear: [gear("club", "Club", "melee", 10), gear("rifle", "Rifle", "slug", 400)],
          repeat_skills: [{ skill: "Gun Combat", specialities: ["slug", "energy"] }],
        },
      ],
    });
    vi.spyOn(api, "traveller").mockResolvedValue(muster);
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(muster);
    const close = vi.fn();
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={close} />);
    expect(await screen.findByText(/anything up to Cr1,000, TL12 or lower/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /A skill level instead/ }));
    pick("Specialty", "slug");
    fireEvent.click(screen.getByRole("button", { name: "Raise Gun Combat (slug)" }));
    await waitFor(() =>
      expect(step).toHaveBeenLastCalledWith(
        7,
        "pick_item",
        { skill: "Gun Combat", speciality: "slug" },
        "mine",
      ),
    );
    // The back gesture (and the RPG's chevron) takes the step back, not the whole lifepath.
    act(() => {
      closeTopModalLayer();
    });
    expect(close).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /Another Weapon/ }));
    expect(screen.queryByRole("button", { name: /Rifle/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Slug/ }));
    expect(screen.getByRole("button", { name: "About Rifle" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^Rifle/ }));
    fireEvent.click(screen.getByRole("button", { name: "Take the Rifle" }));
    await waitFor(() =>
      expect(step).toHaveBeenLastCalledWith(7, "pick_item", { gear: "weapons:rifle" }, "mine"),
    );
  });

  it("asks who a new associate is, in a sentence or two, before going on", async () => {
    const base = view({ step: "term" });
    const asked = structuredClone(base);
    asked.lifepath.associates = [{ kind: "ally", note: "navy event 5" }];
    const told = structuredClone(asked);
    told.lifepath.associates = [{ kind: "ally", note: "navy event 5", about: "Mara, my CO." }];
    vi.spyOn(api, "traveller").mockResolvedValue(asked);
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(told);
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(await screen.findByText("Who is your new Ally?")).toBeInTheDocument();
    const save = screen.getByRole("button", { name: "Save" });
    expect(save).toBeDisabled();
    const drafted = vi
      .spyOn(api, "travellerAssociateDraft")
      .mockResolvedValueOnce("Mara Venn, a quartermaster: owes me a favor.")
      .mockResolvedValueOnce("Mara Venn, my old CO: she covered for me once.");
    fireEvent.click(screen.getByRole("button", { name: "Write it for me: your Ally" }));
    const box = screen.getByRole("textbox", { name: "About your Ally" });
    await waitFor(() => expect(box).toHaveValue("Mara Venn, a quartermaster: owes me a favor."));
    expect(drafted).toHaveBeenLastCalledWith(7, 0, "");
    fireEvent.change(box, { target: { value: "my CO" } });
    fireEvent.click(screen.getByRole("button", { name: "Expand my idea: your Ally" }));
    await waitFor(() => expect(box).toHaveValue("Mara Venn, my old CO: she covered for me once."));
    expect(drafted).toHaveBeenLastCalledWith(7, 0, "my CO");
    fireEvent.change(box, {
      target: { value: "Mara, my CO." },
    });
    fireEvent.click(save);
    await waitFor(() =>
      expect(step).toHaveBeenCalledWith(
        7,
        "describe_associate",
        { index: 0, about: "Mara, my CO." },
        "mine",
      ),
    );
    await waitFor(() => expect(screen.queryByText("Who is your new Ally?")).toBeNull());
  });

  it("never takes a step back on a card hidden behind a new associate's question", async () => {
    const muster = view({
      step: "muster out",
      pending: [
        {
          kind: "item",
          source: "navy benefit",
          benefit: "Weapon",
          budget: 1000,
          tl: 12,
          gear: [],
          repeat_skills: [{ skill: "Gun Combat", specialities: ["slug", "energy"] }],
        },
      ],
    });
    const asking = structuredClone(muster);
    asking.lifepath.associates = [{ kind: "ally", note: "navy benefit" }];
    vi.spyOn(api, "traveller").mockResolvedValue(muster);
    vi.spyOn(api, "travellerStep").mockResolvedValue(asking);
    const close = vi.fn();
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={close} />);
    fireEvent.click(await screen.findByRole("button", { name: /A skill level instead/ }));
    pick("Specialty", "slug");
    fireEvent.click(screen.getByRole("button", { name: "Raise Gun Combat (slug)" }));
    expect(await screen.findByText("Who is your new Ally?")).toBeInTheDocument();
    // The step's Back is still mounted (hidden), but back leaves the question's screen.
    act(() => {
      closeTopModalLayer();
    });
    expect(close).toHaveBeenCalledTimes(1);
  });

  it("marks done only what this event's own step applied, not an earlier term's", async () => {
    const event = view({
      step: "event",
      pending: [
        {
          kind: "event",
          source: "spacers event 9",
          text: "Gain an Enemy.",
          hints: [
            {
              sentence: "Gain an Enemy.",
              actions: [
                { label: "Add an Enemy", action: "adjust", args: { kind: "enemy", args: {} } },
              ],
            },
          ],
        },
      ],
    });
    // The same event in an earlier term: its log line must not mark this one done.
    event.lifepath.log = [
      { term: 1, what: "adjusted", kind: "enemy", args: {}, why: "spacers event 9" },
    ];
    vi.spyOn(api, "traveller").mockResolvedValue(event);
    const { unmount } = render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(await screen.findByRole("button", { name: "Add an Enemy" })).toBeEnabled();
    unmount();
    (event.pending[0] as TravellerPending).steps = {
      "0": { applied: [{ kind: "enemy", args: {} }] },
    };
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(await screen.findByRole("button", { name: "✓ Add an Enemy" })).toBeDisabled();
  });

  it("asks which skill to roll when the words give a choice, then shows just that roll", async () => {
    const tests = ["Melee", "Stealth"].map((k) => ({
      label: `Roll ${k} 8+`,
      action: "event_check" as const,
      args: { target: 8, skill: k },
      dice: true,
    }));
    vi.spyOn(api, "traveller").mockResolvedValue(
      view({
        step: "event",
        pending: [
          {
            kind: "event",
            source: "drifter event 8",
            text: "Roll Melee 8+ or Stealth 8+.",
            hints: [{ sentence: "Roll Melee 8+ or Stealth 8+.", actions: tests }],
          },
        ],
      }),
    );
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(await screen.findByText(/Which do you roll/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /· pick/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Stealth 8+" }));
    expect(screen.getAllByRole("button", { name: /· pick/ })).toHaveLength(1);
    expect(screen.getByRole("button", { name: /Roll Stealth 8\+ · pick/ })).toBeInTheDocument();
  });

  it("sends an event's table roll first, alone", async () => {
    vi.spyOn(api, "traveller").mockResolvedValue(
      view({
        step: "event",
        pending: [
          {
            kind: "event",
            source: "spacers event 3",
            text: "Roll on the Injury table.",
            rolls: [{ table: "injury" }],
            hints: [{ sentence: "Roll on the Injury table.", actions: [] }],
          },
        ],
      }),
    );
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(
      await screen.findByRole("button", { name: /Roll on the injury table · pick/ }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Done with this event" })).toBeNull();
  });

  it("gives each basic-training skill its own box", async () => {
    vi.spyOn(api, "traveller").mockResolvedValue(
      view({
        step: "basic training",
        options: {
          table: ["Pilot", "Vacc Suit", "Mystery Skill"],
          choices: [[], [], []],
          every_skill: false,
        },
        skills: {
          pilot: { id: "pilot", term: "Pilot", kind: "skill", summary: "Flying.", pages: "1" },
          "vacc suit": {
            id: "vacc_suit",
            term: "Vacc Suit",
            kind: "skill",
            summary: "Space suits.",
            pages: "1",
          },
        },
      }),
    );
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(view());
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(await screen.findByRole("button", { name: "About Pilot" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "About Vacc Suit" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "About Mystery Skill" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /^Vacc Suit/ }));
    await waitFor(() =>
      expect(step).toHaveBeenCalledWith(7, "basic_training", { pick: 1 }, "mine"),
    );
  });

  it("offers both ways a mishap's words allow, and no plain roll", async () => {
    vi.spyOn(api, "traveller").mockResolvedValue(
      view({
        step: "mishap",
        pending: [
          {
            kind: "event",
            source: "noble mishap 1",
            text: "Severely injured. Alternatively, roll twice and take the lower result.",
            rolls: [
              {
                table: "injury",
                ways: ["result", "lowest"],
                result: 2,
                result_text: "Severely injured.",
                lowest_of: 2,
              },
            ],
          },
        ],
      }),
    );
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(view());
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(
      await screen.findByRole("button", {
        name: /Roll twice on the injury table, keep the lower · pick/,
      }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Roll on the injury table/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Take result 2 on the injury table/ }));
    await waitFor(() =>
      expect(step).toHaveBeenCalledWith(7, "event_roll", { how: "result" }, "mine"),
    );
  });

  it("shows each option as a card with what the Traveller already has and its ⓘ", async () => {
    const event = view({
      step: "event",
      pending: [
        {
          kind: "event",
          source: "army event 3",
          text: "Gain one of Pilot 1 or Admin 1.",
          hints: [
            {
              sentence: "Gain one of Pilot 1 or Admin 1.",
              actions: [
                {
                  label: "Gain Pilot 1",
                  action: "adjust",
                  args: { kind: "skill", args: { skill: "Pilot", level: 1 } },
                  specialities: ["small craft", "spacecraft"],
                },
                {
                  label: "Gain Admin 1",
                  action: "adjust",
                  args: { kind: "skill", args: { skill: "Admin", level: 1 } },
                },
              ],
            },
          ],
        },
      ],
    });
    event.lifepath.skills = { base: { admin: 0 }, specialities: { pilot: { "small craft": 1 } } };
    event.skills = {
      pilot: {
        id: "pilot",
        term: "Pilot",
        kind: "skill",
        summary: "Flying things.",
        pages: "1",
        speciality_info: { "Small Craft": "Shuttles and boats." },
      },
    };
    vi.spyOn(api, "traveller").mockResolvedValue(event);
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(await screen.findByText("You have 0")).toBeInTheDocument();
    expect(screen.getByText("You have small craft 1")).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Which Pilot?" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Gain Pilot 1/ }));
    const cards = within(screen.getByRole("group", { name: "Which Pilot?" }));
    expect(cards.getByText("You have 1")).toBeInTheDocument();
    expect(cards.getAllByRole("button", { name: /Pilot \(Small Craft\)/ }).length).toBe(1);
  });

  it("lets a finished sheet choose a benefit kept only by its name", async () => {
    const done = view({ step: "done" });
    done.lifepath.items = ["Weapon"];
    done.unchosen_items = [0];
    vi.spyOn(api, "traveller").mockResolvedValue(done);
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(done);
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Choose what your Weapon is" }));
    expect(step).toHaveBeenCalledWith(7, "reopen_item", { index: 0 }, "mine");
  });

  const COURSE = {
    skill: "admin",
    level: 1,
    weeks: 5,
    period_weeks: 8,
    periods: 0,
    needed: 1,
    due: false,
    characteristic: "EDU",
    target: 8,
    dm: 1,
    room: 20,
  };
  const SKILL_TERM = { kind: "skill", summary: "A skill.", pages: "60" };

  it("starts training a skill, specialty and all, on a finished Traveller", async () => {
    const done = view({
      step: "done",
      skills: {
        admin: { id: "admin", term: "Admin", ...SKILL_TERM },
        pilot: { id: "pilot", term: "Pilot", ...SKILL_TERM, specialities: ["Small Craft"] },
      },
    });
    vi.spyOn(api, "traveller").mockResolvedValue(done);
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(done);
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(await screen.findByText(/study one skill, eight weeks at a time/)).toBeInTheDocument();
    pick("Skill to study", "Pilot");
    pick("Specialty of Pilot (needed past level 0)", "Small Craft");
    fireEvent.click(screen.getByRole("button", { name: "Start studying Pilot (Small Craft)" }));
    expect(step).toHaveBeenCalledWith(
      7,
      "train",
      { skill: "Pilot", speciality: "Small Craft" },
      "mine",
    );
  });

  it("counts weeks of study, tapped, and can stop", async () => {
    const done = view({ step: "done", training: COURSE });
    vi.spyOn(api, "traveller").mockResolvedValue(done);
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(done);
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(await screen.findByText(/5 of 8 weeks into this study period/)).toBeInTheDocument();
    // Three weeks are left in the period: the steps never pass its end.
    expect(screen.queryByRole("button", { name: "+4 weeks" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "+3 weeks" }));
    expect(step).toHaveBeenCalledWith(7, "study", { weeks: 3 }, "mine");
    const stop = screen.getByRole("button", { name: "Stop studying admin" });
    await waitFor(() => expect(stop).toBeEnabled());
    fireEvent.click(stop);
    expect(step).toHaveBeenCalledWith(7, "stop_training", {}, "mine");
    expect(screen.getByText(/drops this one's weeks and periods/)).toBeInTheDocument();
  });

  it("rolls a finished study period's EDU check with the owner's dice", async () => {
    const done = view({ step: "done", training: { ...COURSE, weeks: 8, due: true } });
    vi.spyOn(api, "traveller").mockResolvedValue(done);
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(done);
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(await screen.findByText(/Roll EDU 8\+ \(DM \+1\)/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Roll the study check · pick your dice" }));
    expect(step).toHaveBeenCalledWith(7, "study_check", {}, "mine");
  });

  it("offers medical care for each injury once the lifepath is done", async () => {
    const done = view({ step: "done" });
    done.lifepath.injuries = [{ characteristic: "STR", points: 2, career: "navy", rank: 1 }];
    vi.spyOn(api, "traveller").mockResolvedValue(done);
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(view());
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(await screen.findByText(/Medical care: STR −2/)).toBeInTheDocument();
    expect(screen.getByText(/costs Cr10,000/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Get medical care for .* · pick/ }));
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

  it("asks one thing at a time: career, then assignment, then the one roll", async () => {
    vi.spyOn(api, "traveller").mockResolvedValue(
      view(TERM_VIEW as unknown as Partial<TravellerView>),
    );
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(view());
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(await screen.findByText("Which career?")).toBeInTheDocument();
    const scout = screen.getByRole("button", { name: /^Scout/ });
    expect(scout).toHaveTextContent("92%");
    // Each career opens its own box, from what the guide says of it.
    expect(screen.getByRole("button", { name: "About Scout" })).toBeInTheDocument();
    expect(screen.queryByText("Courier")).toBeNull();
    expect(screen.queryByRole("button", { name: /Roll to join/ })).toBeNull();
    fireEvent.click(scout);
    expect(screen.getByText("Which part of Scout?")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Drifter/ })).toBeNull();
    expect(screen.getByRole("button", { name: "About Courier" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "About Survey" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /^Survey/ }));
    expect(screen.getByText("Apply to Scout")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Roll to join · pick/ }));
    expect(step).toHaveBeenCalledWith(
      7,
      "qualify",
      { career: "scout", assignment: "survey" },
      "mine",
    );
    fireEvent.click(screen.getByRole("button", { name: "← Back" }));
    expect(screen.getByText("Which part of Scout?")).toBeInTheDocument();
  });

  it("after a failed qualification asks one question: the draft or Drifter", async () => {
    const failed = view(TERM_VIEW as unknown as Partial<TravellerView>);
    failed.lifepath.term = { failed_qualification: true };
    vi.spyOn(api, "traveller").mockResolvedValue(failed);
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(view());
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(await screen.findByText("You didn't get in. What now?")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Scout/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /· pick/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Take the draft/ }));
    expect(screen.getByRole("button", { name: /Roll the draft · pick/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "← Back" }));
    fireEvent.click(screen.getByRole("button", { name: /Become a Drifter/ }));
    fireEvent.click(screen.getByRole("button", { name: /Wanderer/ }));
    expect(step).toHaveBeenCalledWith(
      7,
      "qualify",
      { career: "drifter", assignment: "wanderer" },
      "mine",
    );
  });

  it("offers an event's automatic commission without a roll, and keeps it as a promotion", async () => {
    const at = view({ step: "commission" });
    at.lifepath.term = { promoted: true };
    vi.spyOn(api, "traveller").mockResolvedValue(at);
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(at);
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Take the commission" }));
    expect(step).toHaveBeenCalledWith(7, "commission", {}, "mine");
    expect(screen.queryByRole("button", { name: /· pick/ })).toBeNull();
    const keep = screen.getByRole("button", { name: "Keep it as the promotion" });
    await waitFor(() => expect(keep).toBeEnabled());
    fireEvent.click(keep);
    expect(step).toHaveBeenCalledWith(7, "skip_commission", {}, "mine");
  });

  it("takes an event's automatic promotion instead of rolling advancement", async () => {
    const at = view({ step: "advancement" });
    at.lifepath.term = { promoted: true };
    vi.spyOn(api, "traveller").mockResolvedValue(at);
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(at);
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Take the promotion" }));
    expect(step).toHaveBeenCalledWith(7, "advancement", {}, "mine");
    expect(screen.queryByRole("button", { name: /· pick/ })).toBeNull();
  });

  it("says what a step just did, in words", async () => {
    const before = view({ step: "survival" });
    const after = view({ step: "event" });
    after.lifepath.log = [
      { term: 1, what: "survival", total: 9, target: 6, outcome: "success" },
      { term: 1, what: "gained", entry: "Vacc Suit 1", source: "service_skills table" },
    ];
    vi.spyOn(api, "traveller").mockResolvedValue(before);
    vi.spyOn(api, "travellerStep").mockResolvedValue(after);
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Roll for me" }));
    const fresh = await screen.findByRole("region", { name: "What just happened" });
    expect(fresh).toHaveTextContent("Survival roll: rolled 9 against 6+, success.");
    expect(fresh).toHaveTextContent("Gained Vacc Suit 1 (service skills table).");
  });

  it("says the aging roll and what it took once the losses are picked", async () => {
    const roll = {
      term: 4,
      what: "ageing",
      total: -1,
      kept: [2, 1],
      dms: [{ source: "terms served", value: -4 }],
    };
    const before = view({ step: "survival" });
    before.lifepath.log = [roll];
    const after = view({ step: "term end" });
    after.lifepath.log = [roll, { term: 4, what: "aged", by_two: [], by_one: ["STR"], mental: [] }];
    vi.spyOn(api, "traveller").mockResolvedValue(before);
    vi.spyOn(api, "travellerStep").mockResolvedValue(after);
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Roll for me" }));
    const fresh = await screen.findByRole("region", { name: "What just happened" });
    expect(fresh).toHaveTextContent("Aging roll: -1 (2+1 −4 terms served).");
    expect(fresh).toHaveTextContent("Aging took STR −1.");
  });

  it("asks stay or leave once, and staying starts the next term", async () => {
    const end = view({ step: "term end" });
    end.lifepath.terms = 1;
    const term = view({ step: "term" });
    term.lifepath.careers = [
      { career: "scout", assignment: "courier", terms: 1, rank: 0, mustered: false } as never,
    ];
    term.lifepath.current = 0;
    vi.spyOn(api, "traveller").mockResolvedValue(end);
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(term);
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(await screen.findByText("Term 1 is over. Stay or leave?")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Stay for another term/ }));
    await waitFor(() => expect(step).toHaveBeenCalledWith(7, "continue_career", {}, "mine"));
  });

  it("saves the term's note before staying or leaving", async () => {
    const end = view({ step: "term end" });
    end.lifepath.terms = 2;
    end.lifepath.notes = { "1": "Signed on." };
    vi.spyOn(api, "traveller").mockResolvedValue(end);
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(end);
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    const box = await screen.findByRole("textbox", { name: /Your notes on term 2/ });
    expect(box).toHaveValue("");
    fireEvent.change(box, { target: { value: "Lost a ship off Quorra's world." } });
    fireEvent.click(screen.getByRole("button", { name: /Leave and muster out/ }));
    await waitFor(() => expect(step).toHaveBeenCalledWith(7, "leave", {}, "mine"));
    expect(step.mock.calls[0]).toEqual([
      7,
      "term_note",
      { term: 2, text: "Lost a ship off Quorra's world." },
      "mine",
    ]);
  });

  it("leaves without a note call when the note is unchanged", async () => {
    const end = view({ step: "term end" });
    end.lifepath.terms = 1;
    vi.spyOn(api, "traveller").mockResolvedValue(end);
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(end);
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: /Leave and muster out/ }));
    await waitFor(() => expect(step).toHaveBeenCalledTimes(1));
    expect(step).toHaveBeenCalledWith(7, "leave", {}, "mine");
  });

  it("drafts the history at the end, and saves it edited", async () => {
    const done = view({ step: "done" });
    vi.spyOn(api, "traveller").mockResolvedValue(done);
    const draft = vi
      .spyOn(api, "travellerHistoryDraft")
      .mockResolvedValue("Ash flew couriers for the Scouts.");
    const save = vi
      .spyOn(api, "travellerSaveHistory")
      .mockResolvedValue({ ...done, history: "Ash flew couriers. Edited." });
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Write it for me: character history" }),
    );
    const box = await screen.findByRole("textbox", { name: "Character history" });
    expect(box).toHaveValue("Ash flew couriers for the Scouts.");
    expect(draft).toHaveBeenCalledWith(7, "");
    fireEvent.change(box, { target: { value: "Ash flew couriers. Edited." } });
    fireEvent.click(screen.getByRole("button", { name: "Save this history" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith(7, "Ash flew couriers. Edited."));
    expect(await screen.findByText(/Who they are \(saved\)/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save this history" })).toBeNull();
    expect(
      screen.getByRole("button", { name: "Write it all for me: character history" }),
    ).toBeInTheDocument();
  });

  it("lets a finished sheet note any term, even one that skipped stay or leave", async () => {
    const done = view({ step: "done" });
    done.lifepath.terms = 2;
    done.lifepath.notes = { "1": "Signed on." };
    vi.spyOn(api, "traveller").mockResolvedValue(done);
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(done);
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(await screen.findByRole("textbox", { name: "Your notes on term 1" })).toHaveValue(
      "Signed on.",
    );
    fireEvent.change(screen.getByRole("textbox", { name: "Your notes on term 2" }), {
      target: { value: "Thrown out after the wreck." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save the note on term 2" }));
    expect(step).toHaveBeenCalledWith(
      7,
      "term_note",
      { term: 2, text: "Thrown out after the wreck." },
      "mine",
    );
  });

  it("drafts a term's note to edit, and saves the edit before leaving", async () => {
    const end = view({ step: "term end" });
    end.lifepath.terms = 1;
    vi.spyOn(api, "traveller").mockResolvedValue(end);
    const draft = vi.spyOn(api, "travellerTermNoteDraft").mockResolvedValue("A hard first term.");
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(end);
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Write it for me" }));
    const box = screen.getByRole("textbox", { name: "Your notes on term 1" });
    await waitFor(() => expect(box).toHaveValue("A hard first term."));
    expect(draft).toHaveBeenCalledWith(7, 1, "");
    expect(screen.getByRole("button", { name: "Expand my idea" })).toBeVisible();
    fireEvent.change(box, { target: { value: "A hard first term. Edited." } });
    fireEvent.click(screen.getByRole("button", { name: /Leave and muster out/ }));
    await waitFor(() => expect(step).toHaveBeenCalledWith(7, "leave", {}, "mine"));
    expect(step.mock.calls[0]).toEqual([
      7,
      "term_note",
      { term: 1, text: "A hard first term. Edited." },
      "mine",
    ]);
  });

  it("drafts any term's note on the finished sheet", async () => {
    const done = view({ step: "done" });
    done.lifepath.terms = 2;
    vi.spyOn(api, "traveller").mockResolvedValue(done);
    const draft = vi.spyOn(api, "travellerTermNoteDraft").mockResolvedValue("Thrown out.");
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Write it for me: the note on term 2" }),
    );
    await waitFor(() =>
      expect(screen.getByRole("textbox", { name: "Your notes on term 2" })).toHaveValue(
        "Thrown out.",
      ),
    );
    expect(draft).toHaveBeenCalledWith(7, 2, "");
    expect(screen.getByRole("button", { name: "Save the note on term 2" })).toBeInTheDocument();
  });

  it("holds the box and stay or leave while a note is being written", async () => {
    const end = view({ step: "term end" });
    end.lifepath.terms = 1;
    vi.spyOn(api, "traveller").mockResolvedValue(end);
    let finish: (text: string) => void = () => {};
    vi.spyOn(api, "travellerTermNoteDraft").mockReturnValue(
      new Promise((done) => {
        finish = done;
      }),
    );
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Write it for me" }));
    expect(await screen.findByRole("button", { name: "Writing…" })).toBeDisabled();
    expect(screen.getByRole("textbox", { name: "Your notes on term 1" })).toBeDisabled();
    expect(screen.getByRole("button", { name: /Leave and muster out/ })).toBeDisabled();
    finish("Done.");
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /Leave and muster out/ })).toBeEnabled(),
    );
  });

  it("drafts the appearance at the end, to edit and save", async () => {
    const done = view({ step: "done" });
    vi.spyOn(api, "traveller").mockResolvedValue(done);
    const draft = vi.spyOn(api, "travellerAppearanceDraft").mockResolvedValue("Lean, scarred.");
    const save = vi
      .spyOn(api, "travellerSaveAppearance")
      .mockResolvedValue({ ...done, appearance: "Lean, scarred, gray coat." });
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Write it for me: current appearance" }),
    );
    const card = within(screen.getByRole("region", { name: "Current appearance" }));
    const box = card.getByRole("textbox");
    await waitFor(() => expect(box).toHaveValue("Lean, scarred."));
    expect(draft).toHaveBeenCalledWith(7, "");
    fireEvent.change(box, { target: { value: "Lean, scarred, gray coat." } });
    fireEvent.click(card.getByRole("button", { name: "Save appearance" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith(7, "Lean, scarred, gray coat."));
  });

  it("holds the appearance while a step's dice wait", async () => {
    const done = view({
      step: "done",
      roll: { action: "medical_care", args: { injury: 0 }, dice: 2, sides: 6, picked: [] },
    });
    vi.spyOn(api, "traveller").mockResolvedValue(done);
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(
      await screen.findByRole("button", { name: "Write it for me: current appearance" }),
    ).toBeDisabled();
  });

  it("expands the words in the box into a fuller rewrite", async () => {
    const end = view({ step: "term end" });
    end.lifepath.terms = 1;
    vi.spyOn(api, "traveller").mockResolvedValue(end);
    const draft = vi
      .spyOn(api, "travellerTermNoteDraft")
      .mockResolvedValue("Ash fled the farm at dawn and signed on with the first ship out.");
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    const box = await screen.findByRole("textbox", { name: "Your notes on term 1" });
    fireEvent.change(box, { target: { value: "ran from the farm" } });
    fireEvent.click(screen.getByRole("button", { name: "Expand my idea" }));
    await waitFor(() =>
      expect(box).toHaveValue("Ash fled the farm at dawn and signed on with the first ship out."),
    );
    expect(draft).toHaveBeenCalledWith(7, 1, "ran from the farm");
    fireEvent.click(screen.getByRole("button", { name: "Write it all for me" }));
    await waitFor(() => expect(draft).toHaveBeenLastCalledWith(7, 1, ""));
  });

  it("generates a name by culture, with a box for each, and fills it in", async () => {
    vi.spyOn(api, "travellerPacks").mockResolvedValue([]);
    render(<TravellerCreate id={null} onStarted={() => {}} onClose={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "Generate a name" }));
    const sheet = within(await screen.findByRole("dialog"));
    fireEvent.click(sheet.getByRole("button", { name: /^Vargr/ }));
    expect(sheet.queryByRole("button", { name: /^Feminine/ })).toBeNull();
    fireEvent.click(sheet.getByRole("button", { name: /^Solomani/ }));
    fireEvent.click(sheet.getByRole("button", { name: /^Add a nickname or callsign/ }));
    const before = sheet.getAllByRole("button").map((b) => b.textContent);
    fireEvent.click(sheet.getByRole("button", { name: "Roll again" }));
    const offered = sheet.getAllByRole("button").filter((b) => /"/.test(b.textContent ?? ""));
    expect(offered.length).toBeGreaterThan(0);
    expect(sheet.getAllByRole("button").map((b) => b.textContent)).not.toEqual(before);
    const pickedName = offered[0]?.textContent ?? "";
    fireEvent.click(offered[0] as HTMLElement);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("textbox")).toHaveValue(pickedName);
  });

  it("says why a draft failed", async () => {
    vi.spyOn(api, "traveller").mockResolvedValue(view({ step: "done" }));
    vi.spyOn(api, "travellerHistoryDraft").mockRejectedValue(new Error("The model is down."));
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Write it for me: character history" }),
    );
    expect(await screen.findByText(/The model is down/)).toBeInTheDocument();
  });

  it("after a career ends asks: another career, or finish", async () => {
    const term = view({ step: "term" });
    term.lifepath.careers = [
      { career: "scout", assignment: "courier", terms: 2, rank: 1, mustered: true } as never,
    ];
    vi.spyOn(api, "traveller").mockResolvedValue(term);
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(view());
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(await screen.findByText("Your career is over. What next?")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Finish this Traveller/ }));
    expect(step).toHaveBeenCalledWith(7, "finish", {}, "mine");
  });

  it("offers a note on a term that ended without the stay-or-leave step", async () => {
    // Failed schooling: the term ends at graduation and the next term's choice comes straight on.
    const term = view({ step: "term" });
    term.lifepath.careers = [
      { career: "scout", assignment: "courier", terms: 1, rank: 0, mustered: true } as never,
    ];
    term.lifepath.terms = 1;
    term.lifepath.between = true;
    // An id of its own: a note offered on another test's Traveller 7 stays offered.
    term.id = 71;
    const noted = structuredClone(term);
    noted.lifepath.notes = { "1": "Flunked out of the academy." };
    vi.spyOn(api, "traveller").mockResolvedValue(term);
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(noted);
    render(<TravellerCreate id={71} onStarted={() => {}} onClose={() => {}} />);
    expect(await screen.findByText("Term 1 is over")).toBeInTheDocument();
    expect(screen.queryByText("Your career is over. What next?")).toBeNull();
    fireEvent.change(screen.getByRole("textbox", { name: "Your notes on term 1" }), {
      target: { value: "Flunked out of the academy." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save and go on" }));
    await waitFor(() =>
      expect(step).toHaveBeenCalledWith(
        71,
        "term_note",
        { term: 1, text: "Flunked out of the academy." },
        "mine",
      ),
    );
    expect(await screen.findByText("Your career is over. What next?")).toBeInTheDocument();
  });

  it("goes straight on when the note is left blank", async () => {
    const term = view({ step: "term" });
    term.lifepath.careers = [
      { career: "scout", assignment: "courier", terms: 1, rank: 0, mustered: true } as never,
    ];
    term.lifepath.terms = 2;
    term.lifepath.between = true;
    term.id = 72;
    vi.spyOn(api, "traveller").mockResolvedValue(term);
    const step = vi.spyOn(api, "travellerStep");
    render(<TravellerCreate id={72} onStarted={() => {}} onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Go on to term 3" }));
    expect(await screen.findByText("Your career is over. What next?")).toBeInTheDocument();
    expect(step).not.toHaveBeenCalled();
  });

  it("musters out one roll at a time: benefit or cash, then the roll", async () => {
    vi.spyOn(api, "traveller").mockResolvedValue(
      view({ step: "muster out", options: { rolls: 3, cash_rolls_left: 3 } }),
    );
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(view());
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(await screen.findByText("Mustering out: 3 rolls left")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /· pick/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /^Cash/ }));
    fireEvent.click(screen.getByRole("button", { name: /Roll 1D · pick/ }));
    expect(step).toHaveBeenCalledWith(7, "muster_roll", { column: "cash" }, "mine");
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

  it("explains each thing an option names, not just one of them", async () => {
    const term = (id: string, name: string, summary: string) => ({
      id,
      term: name,
      kind: "skill",
      summary,
      pages: "1",
    });
    vi.spyOn(api, "traveller").mockResolvedValue(
      view({
        step: "skill roll",
        skills: { "vacc suit": term("vacc_suit", "Vacc Suit", "Space suits.") },
        characteristics: { DEX: term("dex", "Dexterity (DEX)", "Nimbleness.") },
        pending: [
          {
            kind: "choice",
            source: "Spacers personal development 3",
            entry: "Vacc Suit 1, DEX +1 or DEX +1",
            options: [
              { label: "Vacc Suit 1, DEX +1", specialities: null },
              { label: "DEX +1", specialities: null },
            ],
          },
        ],
      }),
    );
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "About Vacc Suit 1, DEX +1" }));
    expect(
      await screen.findByText(/Vacc Suit: Space suits\. Dexterity \(DEX\): Nimbleness\./),
    ).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "About Dexterity (DEX)" }).length).toBeGreaterThan(
      0,
    );
  });

  it("settles a choice with its specialty", async () => {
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
    pick("Which electronics specialty", "sensors");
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

describe("TravellerCreate after the rules audit", () => {
  it("offers the by-hand panel even when an event was typed in full", async () => {
    const typed = view({
      step: "event",
      pending: [
        {
          kind: "event",
          source: "spacers event 6",
          text: "Gain an Ally.",
          hints: [],
          done: ["Gained an Ally"],
        },
      ],
    });
    vi.spyOn(api, "traveller").mockResolvedValue(typed);
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(await screen.findByText(/Already done for you: Gained an Ally/)).toBeInTheDocument();
    expect(screen.getByText(/Fix something by hand/)).toBeInTheDocument();
  });

  it("rolls a parole die from an event step", async () => {
    const lawyer = view({
      step: "event",
      pending: [
        {
          kind: "event",
          source: "prisoner event 9",
          text: "Reduce your Parole Threshold by 1D.",
          hints: [
            {
              sentence: "Reduce your Parole Threshold by 1D.",
              actions: [
                {
                  label: "Parole threshold -1D",
                  action: "parole_roll",
                  args: { how: "reduce" },
                  dice: true,
                },
              ],
            },
          ],
        },
      ],
    });
    vi.spyOn(api, "traveller").mockResolvedValue(lawyer);
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(lawyer);
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: /Parole threshold -1D · pick/ }));
    expect(step).toHaveBeenCalledWith(7, "parole_roll", { how: "reduce", step: 0 }, "mine");
  });

  it("offers a roll twice keeping the higher", async () => {
    const hurt = view({
      step: "mishap",
      pending: [
        {
          kind: "event",
          source: "scholar mishap 2",
          text: "Roll on the Injury Table twice, taking the higher result.",
          rolls: [{ table: "injury", ways: ["highest"], highest_of: 2 }],
        },
      ],
    });
    vi.spyOn(api, "traveller").mockResolvedValue(hurt);
    render(<TravellerCreate id={7} onStarted={() => {}} onClose={() => {}} />);
    expect(
      await screen.findByRole("button", {
        name: /Roll twice on the injury table, keep the higher · pick/,
      }),
    ).toBeInTheDocument();
  });
});

describe("TravellerSheet", () => {
  it("reads each DM from the characteristic as it stands, damage and all", async () => {
    const hurt = view({
      step: "done",
      lifepath: {
        ...view().lifepath,
        upp: "788997",
        chars: {
          full: { STR: 7, DEX: 8, END: 8, INT: 9, EDU: 9, SOC: 7 },
          lost: { STR: 3 },
        },
      },
    });
    vi.spyOn(api, "traveller").mockResolvedValue(hurt);
    const { container } = render(
      <TravellerSheet id={7} onLifepath={() => {}} onClose={() => {}} />,
    );
    expect(await screen.findByText("4/7")).toBeInTheDocument();
    const str = container.querySelector(".tv-ch") as HTMLElement;
    expect(within(str).getByText("-1")).toBeInTheDocument(); // STR 4: DM-1, not 7's +0
  });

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
        items: ["Survey Ship", "Survey Ship", "Mystery Box"],
      },
      item_terms: {
        "Survey Ship": {
          id: "item_survey_ship",
          term: "Survey Ship",
          kind: "item",
          summary: "A small survey hull. As a benefit: use of a survey ship.",
          pages: "70",
          aka: [],
          see: [],
        },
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
    // Each item opens its own box; one the pack says nothing of has none.
    expect(screen.getAllByRole("button", { name: "About Survey Ship" })).toHaveLength(2);
    expect(screen.queryByRole("button", { name: "About Mystery Box" })).toBeNull();
    fireEvent.click(screen.getAllByRole("button", { name: "About Survey Ship" })[0] as HTMLElement);
    expect(await screen.findByText(/A small survey hull/)).toBeInTheDocument();
  });

  it("says what the Traveller is studying and leads to training", async () => {
    const made = view({
      step: "done",
      training: {
        skill: "admin",
        level: 1,
        weeks: 8,
        period_weeks: 8,
        periods: 0,
        needed: 1,
        due: true,
        characteristic: "EDU",
        target: 8,
        dm: 0,
        room: 10,
      },
    });
    vi.spyOn(api, "traveller").mockResolvedValue(made);
    const go = vi.fn();
    render(<TravellerSheet id={7} onLifepath={go} onClose={() => {}} />);
    expect(await screen.findByLabelText("Training")).toHaveTextContent(
      "Studying admin toward level 1: 8 of 8 weeks, 0 of 1 periods passed; the study check is due.",
    );
    fireEvent.click(screen.getByRole("button", { name: "Training, group steps and history" }));
    expect(go).toHaveBeenCalled();
  });

  it("shows the saved history and each term's notes", async () => {
    const made = view({ step: "done", history: "Born on a station.\n\nFlew for the Scouts." });
    made.lifepath.terms = 1;
    made.lifepath.notes = { "1": "Met Tamsin." };
    made.lifepath.log = [{ term: 1, what: "survival", outcome: "success" } as never];
    vi.spyOn(api, "traveller").mockResolvedValue(made);
    render(<TravellerSheet id={7} onLifepath={() => {}} onClose={() => {}} />);
    expect(await screen.findByRole("textbox", { name: "Character history" })).toHaveValue(
      "Born on a station.\n\nFlew for the Scouts.",
    );
    expect(screen.getByRole("textbox", { name: "Your notes on term 1" })).toHaveValue(
      "Met Tamsin.",
    );
  });

  it("opens each term with what happened, and edits its note with a draft", async () => {
    const made = view({ step: "done", term_heads: { "1": "Joined the Army (Infantry)." } });
    made.lifepath.terms = 1;
    made.lifepath.log = [{ term: 1, what: "survival", outcome: "success" } as never];
    vi.spyOn(api, "traveller").mockResolvedValue(made);
    vi.spyOn(api, "travellerTermNoteDraft").mockResolvedValue("Held the line.");
    const saved = view({ step: "done" });
    saved.lifepath.terms = 1;
    saved.lifepath.notes = { "1": "Held the line." };
    const step = vi.spyOn(api, "travellerStep").mockResolvedValue(saved);
    render(<TravellerSheet id={7} onLifepath={() => {}} onClose={() => {}} />);
    const card = within(await screen.findByRole("region", { name: "Term 1" }));
    expect(card.getByText("Joined the Army (Infantry).")).toBeInTheDocument();
    fireEvent.click(card.getByRole("button", { name: "Write it for me: the note on term 1" }));
    await waitFor(() => expect(card.getByRole("textbox")).toHaveValue("Held the line."));
    fireEvent.click(card.getByRole("button", { name: "Save the note on term 1" }));
    await waitFor(() =>
      expect(step).toHaveBeenCalledWith(7, "term_note", { term: 1, text: "Held the line." }),
    );
  });

  it("keeps an editable current appearance", async () => {
    vi.spyOn(api, "traveller").mockResolvedValue(
      view({ step: "done", appearance: "Tall.", marks: "Left sleeve torn off." }),
    );
    const saved = vi
      .spyOn(api, "travellerSaveAppearance")
      .mockResolvedValue(view({ step: "done", appearance: "Tall, burn scar on the jaw." }));
    render(<TravellerSheet id={7} onLifepath={() => {}} onClose={() => {}} />);
    const box = await screen.findByRole("textbox", { name: /Current appearance \(saved\)/ });
    expect(box).toHaveValue("Tall.");
    expect(screen.getByText(/Left sleeve torn off\./)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save appearance" })).toBeNull();
    fireEvent.change(box, { target: { value: "Tall, burn scar on the jaw." } });
    fireEvent.click(screen.getByRole("button", { name: "Save appearance" }));
    await waitFor(() => expect(saved).toHaveBeenCalledWith(7, "Tall, burn scar on the jaw."));
    expect(
      await screen.findByRole("textbox", { name: /Current appearance \(saved\)/ }),
    ).toHaveValue("Tall, burn scar on the jaw.");
  });
  it("lets a finished Traveller's history be rewritten on the sheet", async () => {
    vi.spyOn(api, "traveller").mockResolvedValue(
      view({ step: "done", history: "Grew up on a dusty world." }),
    );
    const saved = vi
      .spyOn(api, "travellerSaveHistory")
      .mockResolvedValue(view({ step: "done", history: "Grew up on a dusty world. Flew." }));
    render(<TravellerSheet id={7} onLifepath={() => {}} onClose={() => {}} />);
    const box = await screen.findByRole("textbox", { name: "Character history" });
    expect(box).toHaveValue("Grew up on a dusty world.");
    expect(screen.getByText(/Who they are \(saved\)/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Expand my idea/ })).toBeInTheDocument();
    fireEvent.change(box, { target: { value: "Grew up on a dusty world. Flew." } });
    fireEvent.click(screen.getByRole("button", { name: "Save this history" }));
    await waitFor(() => expect(saved).toHaveBeenCalledWith(7, "Grew up on a dusty world. Flew."));
    expect(await screen.findByRole("textbox", { name: "Character history" })).toHaveValue(
      "Grew up on a dusty world. Flew.",
    );
  });
  it("shows the face as an avatar beside the name, with no buttons in the header", async () => {
    vi.spyOn(api, "traveller").mockResolvedValue(
      view({ step: "done", portrait_url: "/p/7.webp?v=1" }),
    );
    render(<TravellerSheet id={7} onLifepath={() => {}} onClose={() => {}} />);
    const avatar = await screen.findByRole("button", { name: /Open .*'s portrait/ });
    expect(avatar.querySelector("img")).toHaveAttribute("src", "/p/7.webp?v=1");
    expect(screen.queryByRole("button", { name: /Paint/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Change portrait/ })).toBeNull();
    fireEvent.click(avatar);
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Paint a new one" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Choose a picture" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Change something" })).toBeInTheDocument();
  });
  it("keeps a chosen picture only when the owner says so", async () => {
    stubBlobUrls();
    vi.spyOn(api, "traveller").mockResolvedValue(view({ step: "done" }));
    const up = vi.spyOn(api, "rpgUploadPortrait").mockResolvedValue("/p/7.webp?v=1");
    render(<TravellerSheet id={7} onLifepath={() => {}} onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Add a portrait" }));
    const file = new File(["x"], "face.png", { type: "image/png" });
    fireEvent.change(screen.getByLabelText("Portrait file"), { target: { files: [file] } });
    expect(await screen.findByRole("img", { name: /not kept yet/ })).toBeInTheDocument();
    expect(up).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Keep this portrait" }));
    await waitFor(() => expect(up).toHaveBeenCalledWith(7, file));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(
      screen.getByRole("button", { name: /Open .*'s portrait/ }).querySelector("img"),
    ).toHaveAttribute("src", "/p/7.webp?v=1");
  });
  it("paints a preview, says why when it cannot, and closing keeps the old face", async () => {
    stubBlobUrls();
    vi.spyOn(api, "traveller").mockResolvedValue(
      view({ step: "done", portrait_url: "/p/7.webp?v=1" }),
    );
    const painted = new Blob(["png"], { type: "image/webp" });
    const paint = vi
      .spyOn(api, "rpgPaintPortrait")
      .mockRejectedValueOnce(new Error("Not enough memory beside the language model."))
      .mockResolvedValueOnce(painted);
    const up = vi.spyOn(api, "rpgUploadPortrait");
    render(<TravellerSheet id={7} onLifepath={() => {}} onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: /Open .*'s portrait/ }));
    fireEvent.click(screen.getByRole("button", { name: "Paint a new one" }));
    expect(await screen.findByText(/Not enough memory/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Paint a new one" }));
    await waitFor(() => expect(paint).toHaveBeenCalledTimes(2));
    expect(paint).toHaveBeenCalledWith(7);
    expect(await screen.findByRole("img", { name: /not kept yet/ })).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(up).not.toHaveBeenCalled();
    expect(
      screen.getByRole("button", { name: /Open .*'s portrait/ }).querySelector("img"),
    ).toHaveAttribute("src", "/p/7.webp?v=1");
  });
  it("drops a paint that lands while closed, and shows one that lands after a reopen", async () => {
    stubBlobUrls();
    vi.spyOn(api, "traveller").mockResolvedValue(
      view({ step: "done", portrait_url: "/p/7.webp?v=1" }),
    );
    let finish: (b: Blob) => void = () => {};
    const paint = vi.spyOn(api, "rpgPaintPortrait").mockImplementation(
      () =>
        new Promise<Blob>((r) => {
          finish = r;
        }),
    );
    // StrictMode's rehearsal unmount must not leave the sheet thinking it is closed.
    render(
      <StrictMode>
        <TravellerSheet id={7} onLifepath={() => {}} onClose={() => {}} />
      </StrictMode>,
    );
    fireEvent.click(await screen.findByRole("button", { name: /Open .*'s portrait/ }));
    fireEvent.click(screen.getByRole("button", { name: "Paint a new one" }));
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await act(async () => finish(new Blob(["late"], { type: "image/webp" })));
    fireEvent.click(screen.getByRole("button", { name: /Open .*'s portrait/ }));
    expect(screen.queryByRole("img", { name: /not kept yet/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Paint a new one" }));
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    // Reopened mid-render: the sheet waits on it (no second render) and shows it when done.
    fireEvent.click(screen.getByRole("button", { name: /Open .*'s portrait/ }));
    expect(screen.getByRole("button", { name: "Painting…" })).toBeDisabled();
    await act(async () => finish(new Blob(["fresh"], { type: "image/webp" })));
    expect(await screen.findByRole("img", { name: /not kept yet/ })).toBeInTheDocument();
    expect(paint).toHaveBeenCalledTimes(2);
  });
  it("asks for a second tap before discarding an unkept render", async () => {
    stubBlobUrls();
    vi.spyOn(api, "traveller").mockResolvedValue(
      view({ step: "done", portrait_url: "/p/7.webp?v=1" }),
    );
    vi.spyOn(api, "rpgPaintPortrait").mockResolvedValue(new Blob(["p"], { type: "image/webp" }));
    render(<TravellerSheet id={7} onLifepath={() => {}} onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: /Open .*'s portrait/ }));
    fireEvent.click(screen.getByRole("button", { name: "Paint a new one" }));
    fireEvent.click(await screen.findByRole("button", { name: "Discard" }));
    expect(screen.getByRole("img", { name: /not kept yet/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Tap again to discard" }));
    expect(within(screen.getByRole("dialog")).getByRole("img")).toHaveAttribute(
      "src",
      "/p/7.webp?v=1",
    );
  });
  it("edits the stored face, then stacks a second edit on the unkept preview", async () => {
    stubBlobUrls();
    vi.spyOn(api, "traveller").mockResolvedValue(
      view({ step: "done", portrait_url: "/p/7.webp?v=1" }),
    );
    const first = new Blob(["a"], { type: "image/webp" });
    const second = new Blob(["b"], { type: "image/webp" });
    const edit = vi
      .spyOn(api, "rpgEditPortrait")
      .mockResolvedValueOnce(first)
      .mockResolvedValueOnce(second);
    const up = vi.spyOn(api, "rpgUploadPortrait").mockResolvedValue("/p/7.webp?v=9");
    render(<TravellerSheet id={7} onLifepath={() => {}} onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: /Open .*'s portrait/ }));
    const box = screen.getByRole("textbox", { name: "Change something" });
    expect(screen.getByRole("button", { name: "Edit the picture" })).toBeDisabled();
    fireEvent.change(box, { target: { value: "give her a scar" } });
    fireEvent.click(screen.getByRole("button", { name: "Edit the picture" }));
    await waitFor(() => expect(edit).toHaveBeenCalledWith(7, "give her a scar", undefined));
    expect(await screen.findByRole("img", { name: /not kept yet/ })).toBeInTheDocument();
    fireEvent.change(box, { target: { value: "make the parrot green" } });
    fireEvent.click(screen.getByRole("button", { name: "Edit the picture" }));
    await waitFor(() => expect(edit).toHaveBeenCalledWith(7, "make the parrot green", first));
    fireEvent.click(await screen.findByRole("button", { name: "Keep this portrait" }));
    await waitFor(() => expect(up).toHaveBeenCalledWith(7, second));
  });
  it("drafts and saves a finished Traveller's personality on the sheet", async () => {
    vi.spyOn(api, "traveller").mockResolvedValue(view({ step: "done" }));
    const draft = vi.spyOn(api, "travellerPersonalityDraft").mockResolvedValue("Wry and wary.");
    const saved = vi
      .spyOn(api, "travellerSavePersonality")
      .mockResolvedValue(view({ step: "done", personality: "Wry." }));
    render(<TravellerSheet id={7} onLifepath={() => {}} onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Write it for me: personality" }));
    const box = await screen.findByRole("textbox", { name: "Personality" });
    expect(box).toHaveValue("Wry and wary.");
    expect(draft).toHaveBeenCalledWith(7, "");
    fireEvent.change(box, { target: { value: "Wry." } });
    fireEvent.click(screen.getByRole("button", { name: "Save personality" }));
    await waitFor(() => expect(saved).toHaveBeenCalledWith(7, "Wry."));
    expect(await screen.findByText(/Personality \(saved\)/)).toBeInTheDocument();
  });
});
