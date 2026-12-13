import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type {
  RpgCampaign,
  RpgCharacter,
  RpgEntry,
  RpgGame,
  RpgSeat,
  TravellerCheckPending,
  TravellerRollEntry,
  TravellerTerm,
} from "../../api/client";
import { readyTraveller } from "../CampaignView";
import {
  Line,
  PendingCard,
  SeatChip,
  TravellerShipStrip,
  playedTime,
  rollNote,
  rollTitle,
} from "../GameView";
import { seatLine } from "../game";
import {
  CombatTracker,
  chance,
  diceTotal,
  takenText,
  termsOf,
  travellerChangeText,
} from "./TravellerPlay";
import { bodyState } from "./body";

// Invented fixtures: no rulebook text, names or numbers from any book.
const TERMS: TravellerTerm[] = [
  {
    id: "effect",
    term: "Effect",
    kind: "rule",
    summary: "How far a roll beat its target.",
    pages: "1",
  },
  {
    id: "difficulty",
    term: "Difficulty",
    kind: "rule",
    summary: "How hard a task is.",
    pages: "1",
  },
  {
    id: "dm",
    term: "DM",
    kind: "rule",
    summary: "A dice modifier.",
    pages: "2",
  },
  {
    id: "bane",
    term: "Bane",
    kind: "rule",
    summary: "Three dice, keep the worst two.",
    pages: "3",
  },
  {
    id: "hull_welding",
    term: "Hull Welding",
    kind: "skill",
    summary: "Patching.",
    pages: "4",
  },
];

function traveller(name: string, lost: Record<string, number> = {}, dead = false) {
  return {
    name,
    pack: "starwright_rules",
    dead,
    lifepath: {
      step: "done",
      chars: {
        full: { STR: 7, DEX: 9, END: 6, INT: 8, EDU: 7, SOC: 5 },
        lost,
        stunned: 0,
      },
      skills: { base: { "hull welding": 2, "vacc suit": 0 }, specialities: {} },
      credits: 500,
    },
  } as unknown as NonNullable<RpgSeat["sheet"]>;
}

function game(over: Partial<RpgGame["state"]> = {}, seats?: RpgSeat[]): RpgGame {
  return {
    id: 1,
    campaign_id: 1,
    kind: "starter",
    title: "Drift station",
    status: "playing",
    sessions: 1,
    updated_at: "",
    state: {
      version: 1,
      scene: { title: "", number: 1, summary_so_far: "" },
      spotlight: { seat: "s1", since: "" },
      seats: seats ?? [
        { seat: "gm", kind: "persona", persona: "vesper" },
        { seat: "s1", kind: "owner", sheet: traveller("Quorra") },
        {
          seat: "s2",
          kind: "persona",
          persona: "crew",
          sheet: traveller("Tamsin", { END: 6 }),
        },
      ],
      clocks: [],
      ship: { name: "Kettle" } as RpgGame["state"]["ship"],
      pending: null,
      queued: false,
      budget: { turns: 0, turn_cap: 120, started_at: "" },
      ruleset: "traveller",
      combat: null,
      time: { seconds: 0 },
      ...over,
    },
  };
}

const CHECK: TravellerRollEntry = {
  t: "roll",
  seat: "s1",
  roll: "check",
  skill: "Hull Welding",
  characteristic: "DEX",
  difficulty: "Average",
  dice: [4, 5],
  kept: [4, 5],
  dms: [
    { source: "DEX 9", value: 1 },
    { source: "Hull Welding 2", value: 2 },
  ],
  boon: false,
  bane: false,
  total: 12,
  target: 8,
  effect: 4,
  outcome: "success",
  why: "Patch the breach.",
  picked_by: "owner",
  at: "",
};

const PENDING: TravellerCheckPending = {
  id: "p1",
  seat: "s1",
  type: "roll",
  roll: "check",
  skill: "Hull Welding",
  characteristic: "DEX",
  difficulty: "Difficult",
  target: 10,
  dms: [{ source: "DEX 9", value: 1 }],
  boon: false,
  bane: true,
  why: "Weld it in the dark.",
  stage: "pick",
  pool: 3,
  sides: 6,
  picks: 3,
  picked: 0,
};

describe("reading a Traveller's dice", () => {
  it("works out the chance of 2D, and 3D keeping the best or worst two", () => {
    expect(chance(7, false, false)).toBe(58);
    expect(chance(2, false, false)).toBe(100);
    expect(chance(13, false, false)).toBe(0);
    expect(chance(7, true, false)).toBeGreaterThan(58);
    expect(chance(7, false, true)).toBeLessThan(58);
    expect(chance(7, true, true)).toBe(58);
  });

  it("names the dice sheet's roll and what the dice need", () => {
    expect(rollTitle(PENDING)).toBe("Hull Welding");
    expect(rollNote(PENDING)).toBe("3D, worst 2 + 1 · Difficult 10+ · 9+ on the dice");
    expect(rollNote({ ...PENDING, bane: false, dms: [{ source: "x", value: -2 }] })).toBe(
      "2D − 2 · Difficult 10+ · 12+ on the dice",
    );
    expect(rollNote({ ...PENDING, bane: false, dms: [{ source: "x", value: -4 }] })).toMatch(
      /no roll reaches it$/,
    );
    expect(rollNote({ ...PENDING, bane: false, dms: [{ source: "x", value: 9 }] })).toMatch(
      /any roll succeeds$/,
    );
  });

  it("says where damage went, in order", () => {
    expect(takenText({ END: 6, STR: 3 })).toBe("6 off END, then 3 off STR");
    expect(takenText({})).toBe("No harm done");
  });

  it("reads a body's state as the engine does", () => {
    const full = { STR: 7, DEX: 9, END: 6 };
    expect(bodyState({ full })).toBe("fit");
    expect(bodyState({ full, lost: { END: 2 } })).toBe("wounded");
    expect(bodyState({ full, lost: { END: 6, STR: 7 } })).toBe("unconscious");
    // STR alone at 0 is out cold, END to spare or not.
    expect(bodyState({ full, lost: { STR: 7 } })).toBe("unconscious");
    expect(bodyState({ full, lost: { END: 6, STR: 7, DEX: 9 } })).toBe("dead");
    // Stun never kills: END lost to stun leaves the body unconscious, not dead.
    expect(bodyState({ full, lost: { END: 6, STR: 7, DEX: 9 }, stunned: 2 })).toBe("unconscious");
    expect(bodyState({ full, lost: { END: 6 }, stunned: 6 })).toBe("stunned");
    expect(bodyState({ full }, true)).toBe("dead");
    // Came round (p79): conscious though STR is still 0.
    expect(bodyState({ full, lost: { STR: 7 } }, false, true)).toBe("awake, badly hurt");
  });

  it("reads the damage dice from the engine, or the points as set without dice", () => {
    expect(diceTotal({ dice: [4, 2, 5], raw: 13, dice_total: 11 })).toBe(11);
    // A D3 halves its faces: the engine's total stands, not the faces summed.
    expect(diceTotal({ dice: [6, 5], raw: 0, dice_total: 6 })).toBe(6);
    expect(diceTotal({ dice: [], raw: 8, dice_total: null })).toBe(8);
    expect(diceTotal({ dice: [1, 1], raw: 4, expr: "2D+2" })).toBe(4);
  });

  it("shows a Traveller's condition in the seat strip, not stress", () => {
    const g = game();
    expect(seatLine(g.state.seats[1] as RpgSeat)).toBe("fit");
    expect(seatLine(g.state.seats[2] as RpgSeat)).toBe("wounded");
  });
});

describe("a Traveller game's transcript", () => {
  it("reads a check: dice, DMs, total against the target, and the Effect with its ⓘ", () => {
    render(<Line entry={CHECK} game={game()} personas={[]} terms={termsOf(TERMS)} />);
    expect(screen.getByText("Quorra · Hull Welding")).toBeInTheDocument();
    expect(screen.getByText("Average 8+")).toBeInTheDocument();
    expect(screen.getByText("Total vs 8")).toBeInTheDocument();
    expect(screen.getByText("+4")).toBeInTheDocument();
    expect(screen.getByText("Success")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "About Effect" }));
    expect(screen.getByRole("dialog", { name: "Effect" })).toHaveTextContent(
      "Yours: 12 − 8 = +4, success.",
    );
  });

  it("reads an attack as a hit or a miss on its target", () => {
    const miss = {
      ...CHECK,
      roll: "attack",
      target_name: "Dock guard",
      effect: -1,
    };
    render(
      <Line
        entry={{ ...miss, outcome: "marginal failure" } as RpgEntry}
        game={game()}
        personas={[]}
      />,
    );
    expect(screen.getByText("Quorra attacks Dock guard")).toBeInTheDocument();
    expect(screen.getByText("Miss")).toBeInTheDocument();
  });

  it("names an NPC as the attacker, not the referee whose seat it sits on", () => {
    const npc = {
      ...CHECK,
      seat: "gm",
      roll: "attack",
      who: "Dock guard",
      target_name: "Quorra",
    };
    render(<Line entry={npc as RpgEntry} game={game()} personas={[]} />);
    expect(screen.getByText("Dock guard attacks Quorra")).toBeInTheDocument();
  });

  it("shows damage: the dice, the Effect, armor, and where the points went", () => {
    const hit: TravellerRollEntry = {
      t: "roll",
      seat: "s1",
      roll: "damage",
      target_id: "guard",
      target_name: "Dock guard",
      dice: [4, 2, 5],
      expr: "3D",
      bonuses: [{ source: "attack Effect", value: 2 }],
      raw: 13,
      armour: 2,
      ap: 0,
      points: 11,
      stun: false,
      taken: { END: 7, STR: 4 },
      upp: "474777",
      unconscious: false,
      dead: false,
      picked_by: "engine",
      at: "",
    };
    render(<Line entry={hit} game={game()} personas={[]} />);
    expect(screen.getByText("Dock guard takes 11 damage")).toBeInTheDocument();
    expect(screen.getByText(/Damage 3D \(4, 2, 5\)/)).toBeInTheDocument();
    expect(screen.getByText("−2")).toBeInTheDocument();
    expect(screen.getByText(/7 off END, then 4 off STR/)).toBeInTheDocument();
  });

  it("shows a reaction: who, to whom, the dice, the DMs and the pack's row", () => {
    const met: TravellerRollEntry = {
      t: "roll",
      seat: "s1",
      roll: "reaction",
      npc: "Dock boss",
      table: "reaction",
      table_name: "Reaction Table",
      pages: "132",
      expr: "2D",
      dice: [3, 4],
      natural: 7,
      dms: [{ source: "a friend's word", value: 2 }],
      total: 9,
      row: "9-12",
      result: "Friendly.",
      why: "The crew walks in unannounced.",
      picked_by: "engine",
      at: "",
    };
    render(<Line entry={met} game={game()} personas={[]} terms={termsOf(TERMS)} />);
    expect(screen.getByText("Dock boss reacts to Quorra")).toBeInTheDocument();
    expect(screen.getByText("2D = 7")).toBeInTheDocument();
    expect(screen.getByText("Friendly.")).toBeInTheDocument();
    expect(screen.getByText("The crew walks in unannounced.")).toBeInTheDocument();
  });

  it("puts study in words: weeks, a period passed or lost, a level reached", () => {
    const g = (detail: Record<string, unknown>) =>
      travellerChangeText({ t: "change", kind: "training", detail, at: "" } as never, "Quorra");
    const course = { skill: "admin", level: 1, weeks: 3, periods: 0, needed: 1 };
    expect(g({ ...course, why: "a course" })).toBe("Quorra studies admin: 3 of 8 weeks (a course)");
    expect(g({ ...course, period: "lost" })).toBe(
      "Quorra learns nothing this study period in admin",
    );
    expect(g({ ...course, level: 2, needed: 2, periods: 1, period: "won" })).toBe(
      "Quorra passes a study period in admin (1 of 2)",
    );
    expect(g({ ...course, periods: 1, period: "won", raised: false })).toBe(
      "Quorra finishes studying admin, but the skill limits leave no room for it",
    );
    expect(g({ ...course, periods: 1, period: "won", raised: true })).toBe(
      "Quorra reaches admin 1 by study",
    );
  });

  it("puts credits, healing, the fight and time passing in words", () => {
    const g = (kind: string, detail: Record<string, unknown>) =>
      travellerChangeText({ t: "change", kind, detail, at: "" } as never, "Quorra");
    expect(g("credits", { credits: 1500, by: 1000, why: "salvage" })).toBe(
      "Quorra gains Cr1,000 (salvage); now Cr1,500",
    );
    expect(g("credits", { credits: 0, by: -500 })).toBe("Quorra spends Cr500; now Cr0");
    expect(g("gear", { change: "wear", item: "Weave", why: "suits up" })).toBe(
      "Quorra puts on Weave (suits up)",
    );
    expect(g("rads", { rads: 60, total: 160, end_lost: 1, why: "a leak" })).toBe(
      "Quorra takes 60 rads, 160 in all, losing 1 END for good (a leak)",
    );
    expect(g("heal", { healed: { END: 2 } })).toBe("Quorra recovers 2 END");
    expect(g("heal", { method: "first aid", by: "Tamsin", healed: { STR: 2, END: 1 } })).toBe(
      "First aid by Tamsin: Quorra recovers 2 STR, 1 END",
    );
    expect(g("heal", { method: "surgery", by: "Tamsin", healed: { END: -6 }, dead: true })).toBe(
      "Surgery by Tamsin: Quorra loses 6 END. Quorra has died",
    );
    expect(g("heal", { method: "medical care", by: "the doctor", days: 1, healed: {} })).toBe(
      "Medical care by the doctor, 1 day: Quorra recovers nothing",
    );
    expect(g("heal", { method: "rest", days: 3, healed: { END: 4, STR: -1 } })).toBe(
      "Rest, 3 days: Quorra recovers 4 END and loses 1 STR",
    );
    expect(g("heal", { method: "wake", woke: true, minutes: 1 })).toBe(
      "Quorra comes round after 1 minute",
    );
    expect(
      g("opposed", { a: "Quorra", a_effect: 2, b: "Guard", b_effect: -1, winner: "Quorra" }),
    ).toBe("Opposed: Quorra (Effect +2) beats Guard (Effect −1)");
    expect(
      g("opposed", { a: "Quorra", a_effect: 0, b: "Guard", b_effect: 3, winner: "Guard" }),
    ).toBe("Opposed: Guard (Effect +3) beats Quorra (Effect +0)");
    expect(g("opposed", { a: "Quorra", a_effect: 1, b: "Tamsin", b_effect: 1, winner: null })).toBe(
      "Opposed: Quorra (Effect +1) and Tamsin (Effect +1) tie",
    );
    expect(g("heal", { method: "wake", woke: false, minutes: 60 })).toBe(
      "Quorra is still out after 60 minutes",
    );
    expect(g("combat", { started: true, round: 1 })).toBe("The fight begins: round 1");
    expect(g("combat", { round: 3 })).toBe("Round 3");
    expect(g("combat", { ended: "They ran." })).toBe("The fight is over: They ran.");
    expect(g("time", { passed: "4 hours", why: "the climb" })).toBe("4 hours pass (the climb)");
    expect(g("time", { passed: "1 hours" })).toBe("1 hour passes");
    expect(g("fact", { key: "lab door", value: "sealed" })).toBe("Now stands: lab door, sealed");
    expect(g("fact", { key: "lab door", value: "(retired)" })).toBe("No longer stands: lab door");
    expect(g("harm", {})).toBeNull();
  });

  it("puts a space fight in words", () => {
    const g = (detail: Record<string, unknown>) =>
      travellerChangeText({ t: "change", kind: "space", detail, at: "" } as never, "");
    expect(g({ event: "start", text: "A corsair." })).toBe("Space combat begins: A corsair.");
    expect(g({ event: "start" })).toBe("Space combat begins");
    expect(g({ event: "round", round: 2 })).toBe("Space combat: round 2");
    expect(g({ event: "end", text: "" })).toBe("Space combat is over");
    expect(g({ event: "evade", ship_name: "Kettle", thrust: 1 })).toBe(
      "Kettle holds 1 Thrust to evade",
    );
    expect(
      g({
        event: "move",
        ship_name: "Kettle",
        other_name: "Corsair",
        thrust: 2,
        band: "short",
      }),
    ).toBe("Kettle spends 2 Thrust: Corsair now at short range");
    expect(
      g({
        event: "hit",
        weapon: "Pulse laser",
        target_name: "Corsair",
        points: 5,
      }),
    ).toBe("Pulse laser hits Corsair: 5 hull damage");
    expect(
      g({
        event: "critical",
        ship_name: "Kettle",
        location: "m-drive",
        severity: 2,
        text: "x",
      }),
    ).toBe("Critical hit on Kettle, m-drive (Severity 2): x");
    expect(g({ event: "wrecked", ship: "corsair" })).toBe("corsair is wrecked");
    expect(g({ event: "lock", ship_name: "Kettle", target_name: "Corsair" })).toBe(
      "Kettle has a sensor lock on Corsair",
    );
    expect(g({ event: "repair", ship_name: "Kettle", location: "sensors" })).toBe(
      "Kettle jury-rigs its sensors",
    );
    expect(
      g({
        event: "launch",
        ship_name: "Corsair",
        target_name: "Kettle",
        rounds: 4,
      }),
    ).toBe("Corsair launches a missile at Kettle: 4 rounds out");
    expect(
      g({
        event: "launch",
        ship_name: "Corsair",
        target_name: "Kettle",
        rounds: 0,
      }),
    ).toBe("Corsair launches a missile at Kettle");
    expect(g({ event: "impact", target_name: "Kettle", points: 12 })).toBe(
      "Missiles strike Kettle: 12 hull damage",
    );
    expect(g({ event: "impact", target_name: "Kettle", points: 0 })).toBe("Missiles miss Kettle");
    expect(g({ event: "impact", target_name: "Kettle", points: 0, hit: true })).toBe(
      "Missiles strike Kettle but don't get through",
    );
    expect(g({ event: "point_defence", lost: 1 })).toBe("Point defense downs 1 missile");
    expect(g({ event: "jam", lost: 2 })).toBe("Jamming sends 2 missiles astray");
    expect(g({ event: "inert" })).toBe("A missile salvo goes inert");
    expect(g({ event: "sand", ship_name: "Kettle", armour: 5 })).toBe(
      "Kettle puts up sand: armor +5 against a laser",
    );
    expect(g({ event: "sand", ship_name: "Kettle", armour: 0 })).toBe("Kettle's sand misses");
    expect(g({ event: "reload", ship_name: "Kettle", weapon: "Missile rack" })).toBe(
      "Kettle reloads its Missile rack",
    );
    expect(
      g({
        event: "break_lock",
        ship_name: "Kettle",
        target_name: "Corsair",
        won: true,
      }),
    ).toBe("Kettle breaks Corsair's sensor lock");
    expect(g({ event: "break_lock", ship_name: "Kettle", won: false })).toBe(
      "Kettle fails to break the lock",
    );
    expect(
      g({
        event: "jam_comms",
        ship_name: "Kettle",
        target_name: "Corsair",
        won: true,
      }),
    ).toBe("Kettle jams Corsair's comms");
    expect(
      g({
        event: "jam_comms",
        ship_name: "Kettle",
        target_name: "Corsair",
        won: false,
      }),
    ).toBe("Kettle fails to jam Corsair's comms");
    expect(g({ event: "board", ship_name: "Kettle", target_name: "Corsair" })).toBe(
      "Kettle sends boarders across to Corsair",
    );
    expect(
      g({
        event: "boarding",
        target_name: "Corsair",
        text: "Fighting goes on.",
      }),
    ).toBe("Boarding of Corsair: Fighting goes on.");
    expect(g({ event: "captured", ship_name: "Corsair" })).toBe("Corsair is taken by boarders");
    const pair = { ship: "ship", ship_name: "Kettle", target: "corsair", target_name: "Corsair" };
    expect(g({ event: "dogfight", ...pair, winner: "corsair" })).toBe("Corsair wins the dogfight");
    expect(g({ event: "dogfight", ...pair, winner: "ship" })).toBe("Kettle wins the dogfight");
    expect(g({ event: "dogfight", ...pair, winner: "" })).toBe(
      "Kettle and Corsair fight to a draw",
    );
    expect(g({ event: "dock", ...pair, done: true })).toBe("Kettle docks with Corsair");
    expect(g({ event: "dock", ...pair, done: false })).toBe("Kettle fails to dock with Corsair");
    expect(g({ event: "undock", ...pair })).toBe("Kettle breaks away from Corsair");
    expect(g({ event: "overload", ...pair, location: "m-drive", done: true })).toBe(
      "Kettle overloads its m-drive",
    );
    expect(g({ event: "overload", ...pair, location: "m-drive", done: false })).toBe(
      "Kettle's m-drive overload fails",
    );
    expect(g({ event: "offline", ...pair, systems: ["Beam laser"], done: true })).toBe(
      "Kettle takes Beam laser offline",
    );
    expect(g({ event: "offline", ...pair, systems: [], done: false })).toBe(
      "Kettle fails to take systems offline",
    );
    expect(g({ event: "online", ...pair, systems: ["non-essentials"] })).toBe(
      "Kettle brings non-essentials back online",
    );
    expect(g({ event: "aid", ...pair, dm: 2 })).toBe("Kettle's pilot aids the gunners: DM+2");
    expect(g({ event: "sand_boarders", ...pair, hit: true })).toBe(
      "Kettle's sand tears into the boarders",
    );
    expect(g({ event: "sand_boarders", ...pair, hit: false })).toBe(
      "Kettle's sand misses the boarders",
    );
    expect(g({ event: "leadership", ...pair, effect: -1 })).toBe(
      "Kettle's captain: initiative -1 next round",
    );
    expect(g({ event: "leadership", ...pair, effect: 2 })).toBe(
      "Kettle's captain: initiative +2 next round",
    );
    expect(g({ event: "odd" })).toBe("Space combat");
    expect(
      travellerChangeText(
        {
          t: "change",
          kind: "ship",
          detail: { repaired: ["cargo"] },
          at: "",
        } as never,
        "",
      ),
    ).toBe("The ship repairs its cargo");
  });
});

describe("the owner's Traveller roll", () => {
  it("reads the target, the DMs and the bane before the dice, and opens them", () => {
    const open = vi.fn();
    const g = game({ pending: PENDING });
    render(
      <PendingCard
        game={g}
        pending={PENDING}
        busy={false}
        personas={[]}
        terms={termsOf(TERMS)}
        onChoose={vi.fn()}
        onHelp={vi.fn()}
        onReopenDice={open}
      />,
    );
    expect(screen.getByText("Your roll, before you make it")).toBeInTheDocument();
    expect(screen.getByText("Difficult 10+")).toBeInTheDocument();
    expect(screen.getByText("9+")).toBeInTheDocument();
    expect(screen.getByText(/Effect 0 or better succeeds/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Pick your dice (3)" }));
    expect(open).toHaveBeenCalled();
  });

  it("asks for a move with the Traveller's best skills, not a playbook", () => {
    const g = game({ pending: { id: "m", seat: "s1", type: "move" } });
    render(
      <PendingCard
        game={g}
        pending={{ id: "m", seat: "s1", type: "move" }}
        busy={false}
        personas={[{ name: "vesper", label: "Vesper", roles: ["gm"] }]}
        onChoose={vi.fn()}
        onHelp={vi.fn()}
        onReopenDice={vi.fn()}
      />,
    );
    expect(screen.getByText("Your move, Quorra")).toBeInTheDocument();
    expect(screen.getByText(/Hull welding 2/)).toBeInTheDocument();
    expect(screen.getByText(/Vesper calls for a check/)).toBeInTheDocument();
    expect(screen.queryByText(/undefined/)).toBeNull();
  });
});

describe("the fight", () => {
  it("lists everyone in initiative order with what STR, DEX and END they have left", () => {
    const g = game({
      combat: {
        round: 2,
        why: "",
        order: [
          { id: "s1", name: "Quorra", initiative: 3, dex: 9 },
          { id: "guard", name: "Dock guard", initiative: 1, dex: 7 },
        ],
        npcs: [
          {
            id: "guard",
            name: "Dock guard",
            chars: {
              full: { STR: 8, DEX: 7, END: 7 },
              lost: { END: 7, STR: 8 },
            },
            armour: 2,
            attack_dm: 0,
            weapon: "",
            out: true,
          },
        ],
      },
    });
    render(<CombatTracker game={g} personas={[]} terms={termsOf(TERMS)} />);
    expect(screen.getByText("Round 2", { selector: ".rpg-badge" })).toBeInTheDocument();
    expect(screen.getByText(/one significant action/)).toBeInTheDocument();
    expect(document.querySelector(".tv-fighter.now")).toHaveTextContent("Quorra");
    const rows = document.querySelectorAll(".tv-fighter");
    expect(rows[0]).toHaveTextContent("Quorra · you");
    expect(rows[1]).toHaveTextContent("Dock guard");
    expect(rows[1]).toHaveTextContent("Unconscious");
  });

  it("shows an animal's Hits and who is stunned", () => {
    const g = game({
      combat: {
        round: 2,
        why: "",
        stunned: { s1: 3 },
        order: [
          { id: "s1", name: "Quorra", initiative: 3, dex: 9 },
          { id: "howler", name: "Howler", initiative: 1, dex: 7 },
        ],
        npcs: [
          {
            id: "howler",
            name: "Howler",
            chars: { full: { STR: 7, DEX: 7, END: 7 } },
            armour: 1,
            attack_dm: 0,
            weapon: "",
            hits: 20,
            hits_now: 8,
            driven_off: true,
          },
        ],
      },
    });
    render(<CombatTracker game={g} personas={[]} terms={termsOf(TERMS)} />);
    const rows = document.querySelectorAll(".tv-fighter");
    expect(rows[0]).toHaveTextContent("Stunned");
    expect(rows[1]).toHaveTextContent("Hits8");
    expect(rows[1]).toHaveTextContent("Driven off?");
    expect(rows[1]).not.toHaveTextContent("STR");
  });

  it("is not there outside a fight", () => {
    const { container } = render(<CombatTracker game={game()} personas={[]} terms={termsOf([])} />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe("a Traveller campaign's roster", () => {
  const camp = { rules_pack: "starwright_rules" } as RpgCampaign;
  const ch = (sheet: unknown, ruleset = "traveller") =>
    ({ id: 1, name: "Q", ruleset, sheet }) as unknown as RpgCharacter;

  it("enrolls only finished, living Travellers made on the campaign's pack", () => {
    const done = { pack: "starwright_rules", lifepath: { step: "done" } };
    expect(readyTraveller(ch(done), camp)).toBe(true);
    expect(readyTraveller(ch({ ...done, dead: true }), camp)).toBe(false);
    expect(readyTraveller(ch({ ...done, lifepath: { step: "term" } }), camp)).toBe(false);
    expect(readyTraveller(ch({ ...done, pack: "other" }), camp)).toBe(false);
    expect(readyTraveller(ch(done, "fitd"), camp)).toBe(false);
  });
  it("shows a seat's uploaded portrait, and the initial without one", () => {
    const seat = { seat: "crew1", kind: "persona", character_id: 3 } as RpgSeat;
    const { container, rerender } = render(
      <SeatChip seat={seat} name="Ash" src="/p/3.webp" spot={false} />,
    );
    expect(container.querySelector("img")).toHaveAttribute("src", "/p/3.webp");
    rerender(<SeatChip seat={seat} name="Ash" src={null} spot={false} />);
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByText("A")).toBeInTheDocument();
  });

  it("shows where the game stands, and no empty Worlds chip", () => {
    const bare = game({
      ship: {} as RpgGame["state"]["ship"],
      scene: { title: "Drift station", number: 0, summary_so_far: "" },
    });
    const { container, rerender } = render(
      <TravellerShipStrip game={bare} personas={[]} terms={termsOf([])} pack={undefined} />,
    );
    expect(container).toBeEmptyDOMElement();
    const played = game({
      ship: {} as RpgGame["state"]["ship"],
      scene: { title: "The dark curve", number: 3, summary_so_far: "" },
      time: { seconds: 15_600 },
    });
    rerender(
      <TravellerShipStrip game={played} personas={[]} terms={termsOf([])} pack={undefined} />,
    );
    expect(screen.getByText("Scene 3 · The dark curve · 4h 20m in play")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Worlds/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Facts/ })).toBeNull();
    rerender(
      <TravellerShipStrip
        game={{ ...played, state: { ...played.state, facts: [{ key: "hatch", value: "open" }] } }}
        personas={[]}
        terms={termsOf([])}
        pack={undefined}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Facts (1)" }));
    expect(screen.getByText("hatch")).toBeInTheDocument();
    expect(screen.getByText(/: open/)).toBeInTheDocument();
    expect(playedTime(30)).toBe("");
    expect(playedTime(90_060)).toBe("1d 1h 1m");
  });

  it("shows the referee's open shop, even on a bare strip", () => {
    const shopping = game({
      ship: {} as RpgGame["state"]["ship"],
      scene: { title: "Drift station", number: 0, summary_so_far: "" },
      shop: { tl: 8, place: "Highport", opened: "" },
    });
    render(
      <TravellerShipStrip game={shopping} personas={[]} terms={termsOf([])} pack={undefined} />,
    );
    expect(screen.getByRole("button", { name: "Shop open · TL8" })).toBeInTheDocument();
  });
});
