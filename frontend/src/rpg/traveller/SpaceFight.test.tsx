import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { RpgGame, RpgSeat, TravellerSpaceFight, TravellerSpaceShip } from "../../api/client";
import { ShipCombat, ShipSheet, shipTiles } from "./ShipWorld";
import { SpaceTracker, closeIn, gunText, shipNow, stationText } from "./SpaceFight";
import { termsOf } from "./TravellerPlay";

// Invented fixtures: no rulebook text, names or numbers from any book.
const LASER = { name: "Pulse laser", damage: "2D", range: "short", mount: "turret" };

function ship(over: Partial<TravellerSpaceShip>): TravellerSpaceShip {
  return {
    id: "ship",
    name: "Kettle",
    side: "crew",
    initiative: 9,
    thrust: 2,
    thrust_left: 2,
    evade: 0,
    hull: 80,
    hull_now: 80,
    armour: 2,
    sensors: "civilian",
    weapons: [],
    crits: {},
    locks: [],
    ...over,
  };
}

const FIGHT: TravellerSpaceFight = {
  round: 2,
  why: "A corsair.",
  order: ["corsair", "ship"],
  ships: [
    ship({
      weapons: [
        { ...LASER, fired: true },
        { ...LASER, name: "Beam laser", state: "disabled" },
      ],
      crits: { "m-drive": 2, sensors: 1 },
      repaired: ["sensors"],
      locks: ["corsair"],
      thrust_lost: 1,
      thrust_left: 0,
      evade: 1,
      hull_now: 60,
    }),
    ship({
      id: "corsair",
      name: "Corsair",
      side: "them",
      initiative: 11,
      band: "medium",
      hull: 40,
      hull_now: 0,
      out: "destroyed",
    }),
  ],
  stations: { s1: { station: "pilot" }, s2: { station: "gunner", weapon: 0 } },
};

function game(space: TravellerSpaceFight | null): RpgGame {
  const seats: RpgSeat[] = [
    { seat: "gm", kind: "persona", persona: "vesper" },
    { seat: "s1", kind: "owner", sheet: { name: "Quorra" } as never },
    { seat: "s2", kind: "persona", persona: "crew", sheet: { name: "Tamsin" } as never },
  ];
  return {
    id: 1,
    campaign_id: 1,
    kind: "starter",
    title: "Drift",
    status: "playing",
    sessions: 1,
    updated_at: "",
    state: { seats, space } as unknown as RpgGame["state"],
  } as RpgGame;
}

describe("the space fight", () => {
  it("shows each ship in initiative order with its range, hull and damage", () => {
    render(<SpaceTracker game={game(FIGHT)} personas={[]} terms={termsOf([])} />);
    expect(screen.getByText("Round 2", { selector: ".rpg-badge" })).toBeInTheDocument();
    expect(screen.getByText(/Pilots spend Thrust/)).toBeInTheDocument();
    const rows = document.querySelectorAll(".tv-fighter");
    expect(rows[0]).toHaveTextContent("Corsair");
    expect(rows[0]).toHaveTextContent("Destroyed");
    expect(rows[0]).toHaveClass("out");
    expect(screen.getByRole("img", { name: "Medium range" })).toBeInTheDocument();
    expect(rows[1]).toHaveTextContent("Kettle · your ship");
    expect(rows[1]).toHaveTextContent("60/80");
    expect(rows[1]).toHaveTextContent("Thrust 0/1");
    expect(screen.getByText("Evading 1")).toBeInTheDocument();
    expect(screen.getByText("Locked on Corsair")).toBeInTheDocument();
    expect(screen.getByText("M-drive 2")).toBeInTheDocument();
    expect(screen.getByText("Sensors 1 · jury-rigged")).toHaveClass("dim");
    expect(screen.getByText("Pulse laser 2D · Short · used")).toHaveClass("dim");
    expect(screen.getByText("Beam laser 2D · Short · disabled")).toHaveClass("amber");
    expect(screen.getByText("Quorra · you")).toBeInTheDocument();
    expect(screen.getByText("Gunner · Pulse laser")).toBeInTheDocument();
  });

  it("shows missiles in flight, boarders, sand, jamming and what each turret has left", () => {
    const fight: TravellerSpaceFight = {
      ...FIGHT,
      ships: [
        ship({
          weapons: [
            {
              name: "Missile rack",
              damage: "4D",
              range: "any",
              mount: "turret",
              ammo: 11,
            },
            {
              name: "Sandcaster",
              damage: "",
              range: "any",
              mount: "turret",
              ammo: 20,
            },
          ],
          sand: { against: "", armour: 5 },
        }),
        ship({
          id: "corsair",
          name: "Corsair",
          side: "them",
          band: "long",
          jammed: true,
        }),
      ],
      salvos: [
        {
          id: "m1",
          ship: "corsair",
          target: "ship",
          missiles: 3,
          rounds: 1,
          launched: "long",
        },
        {
          id: "m2",
          ship: "ship",
          target: "corsair",
          missiles: 1,
          rounds: 0,
          launched: "long",
        },
      ],
      boardings: [
        {
          id: "b3",
          ship: "corsair",
          target: "ship",
          rounds: 4,
          stage: "pacify",
        },
      ],
    };
    render(<SpaceTracker game={game(fight)} personas={[]} terms={termsOf([])} />);
    expect(screen.getByText("Missile rack 4D · Any · 11 missiles left")).toBeInTheDocument();
    expect(screen.getByText("Sandcaster sand · Any · 20 sand left")).toBeInTheDocument();
    expect(screen.getByText("Sand +5")).toBeInTheDocument();
    expect(screen.getByText("Comms jammed")).toBeInTheDocument();
    expect(screen.getByText(/3 from Corsair at Kettle · 1 round$/)).toHaveClass("steel");
    expect(screen.getByText(/1 from Kettle at Corsair · striking now/)).toHaveClass("amber");
    expect(screen.getByText(/Corsair pacifying Kettle · 4 rounds/)).toBeInTheDocument();
  });

  it("shows docking, dogfights, a rallied initiative and an overloaded drive", () => {
    const kettle = ship({ initiative_dm: -1, boost: 1 });
    const corsair = ship({
      id: "corsair",
      name: "Corsair",
      side: "them",
      band: "adjacent",
      initiative_dm: 2,
    });
    const fight: TravellerSpaceFight = {
      ...FIGHT,
      ships: [kettle, corsair],
      docked: ["corsair|ship"],
      dogfights: [
        { pair: "corsair|ship", round: 2, winner: "ship", margin: 3 },
        { pair: "corsair|ship", round: 1, winner: "corsair", margin: 1 },
      ],
    };
    expect(closeIn(fight, kettle)).toEqual(["Docked with Corsair", "Won dogfight vs Corsair"]);
    expect(closeIn(fight, corsair)).toEqual(["Docked with Kettle", "Lost dogfight vs Kettle"]);
    expect(
      closeIn(
        {
          ...fight,
          docked: [],
          dogfights: [{ pair: "corsair|ship", round: 2, winner: "", margin: 0 }],
        },
        kettle,
      ),
    ).toEqual(["Dogfight drawn with Corsair"]);
    expect(
      closeIn(
        {
          ...fight,
          docked: ["a|b"],
          dogfights: [{ pair: "a|b", round: 2, winner: "", margin: 0 }],
        },
        kettle,
      ),
    ).toEqual([]);
    const aided = { ...kettle, aid: { round: 2, dm: 1 }, offline: ["Beam laser"] };
    expect(closeIn({ ...fight, docked: [], dogfights: [] }, aided)).toEqual([
      "Pilot aiding gunners +1",
    ]);
    expect(closeIn({ ...fight, docked: [], dogfights: [], round: 3 }, aided)).toEqual([]);
    render(
      <SpaceTracker
        game={game({ ...fight, ships: [aided, corsair] })}
        personas={[]}
        terms={termsOf([])}
      />,
    );
    expect(screen.getByText("Offline: Beam laser")).toBeInTheDocument();
    expect(screen.getByText("Initiative -1")).toBeInTheDocument();
    expect(screen.getByText("Initiative +2")).toBeInTheDocument();
    expect(screen.getByText("Drive overloaded")).toBeInTheDocument();
    expect(screen.getByText("Lost dogfight vs Kettle")).toHaveClass("amber");
  });

  it("reads a gun's line", () => {
    expect(gunText({ ...LASER, state: "bane", fired: true })).toBe("Pulse laser 2D · Short · bane");
    expect(gunText({ ...LASER })).toBe("Pulse laser 2D · Short");
    expect(gunText({ ...LASER, count: 3 })).toBe("Pulse laser ×3 2D · Short");
    expect(gunText({ ...LASER, state: "disabled" }, true)).toBe(
      "Pulse laser 2D · Short · disabled, jury-rigged",
    );
    expect(gunText({ ...LASER, state: "destroyed" }, true)).toBe(
      "Pulse laser 2D · Short · destroyed",
    );
  });

  it("gives back a jury-rigged location's Thrust and says a ship was surprised", () => {
    const hurt = ship({
      thrust: 3,
      thrust_lost: 2,
      thrust_from: { "m-drive": 1, "power plant": 1 },
    });
    expect(shipNow(hurt).thrust).toBe(1);
    expect(shipNow({ ...hurt, repaired: ["m-drive"] }).thrust).toBe(2);
    const caught = { ...FIGHT, round: 1 };
    expect(closeIn(caught, ship({ surprised: true }))).toContain(
      "Surprised: no actions this round",
    );
    expect(closeIn({ ...FIGHT, round: 2 }, ship({ surprised: true }))).not.toContain(
      "Surprised: no actions this round",
    );
  });

  it("is not there outside a space fight", () => {
    const { container } = render(
      <SpaceTracker game={game(null)} personas={[]} terms={termsOf([])} />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("reads a ship's Thrust and armor after its losses, and a station", () => {
    expect(shipNow(ship({ thrust_lost: 5, armour_lost: 1 }))).toEqual({ thrust: 0, armour: 1 });
    expect(stationText(FIGHT, "s1")).toBe("Pilot");
    expect(stationText(FIGHT, "s9")).toBe("");
  });

  it("puts the ship's combat numbers and damage on the ship sheet", () => {
    const sheet = {
      name: "Kettle",
      armour: 3,
      sensors: "civilian",
      weapons: [LASER],
      crits: { "j-drive": 2 },
      damage: { armour_lost: 1, thrust_lost: 1, guns: { "Pulse laser": "disabled" } },
    };
    expect(shipTiles(sheet)).toEqual([{ key: "armour", value: "2", label: "Armor" }]);
    render(<ShipSheet ship={sheet} crew={[]} terms={termsOf([])} onClose={vi.fn()} />);
    expect(screen.getByText("Civilian")).toBeInTheDocument();
    expect(screen.getByText("2D · Short · disabled")).toBeInTheDocument();
    expect(screen.getByText("−1")).toBeInTheDocument();
    expect(screen.getByText("J-drive 2")).toBeInTheDocument();
  });

  it("leaves the combat card off a ship with none of it", () => {
    const { container } = render(<ShipCombat ship={{ name: "Bare" }} terms={termsOf([])} />);
    expect(container).toBeEmptyDOMElement();
  });
});
