import { describe, expect, it } from "vitest";
import type { RpgGame, RpgPersona, RpgSeat } from "../api/client";
import {
  clockPie,
  crewSeats,
  gameBadge,
  moveText,
  ownerPending,
  personaName,
  pickPending,
  playsOn,
  seatLine,
  seatName,
  speaker,
  thinkingSeat,
  title,
} from "./game";

const PERSONAS: RpgPersona[] = [
  { name: "jerv", label: "Jerv", roles: ["player"] },
  { name: "minecraft_dave", label: "Minecraft_Dave", roles: ["player"] },
];

function sheet(name: string, stress = 0) {
  return {
    name,
    playbook: "Pilot",
    actions: { fly: 2 },
    stress,
    trauma: [],
    harm: {},
    xp: {},
    abilities: [],
    dead: false,
  };
}

function game(over: Partial<RpgGame> = {}, seats?: RpgSeat[]): RpgGame {
  return {
    id: 1,
    campaign_id: 1,
    kind: "starter",
    title: "The Lantern job",
    status: "playing",
    sessions: 1,
    updated_at: "",
    state: {
      version: 1,
      scene: { title: "", number: 1, summary_so_far: "" },
      spotlight: { seat: "s2", since: "" },
      seats: seats ?? [
        { seat: "gm", kind: "persona", persona: "jerv" },
        { seat: "s1", kind: "owner", sheet: sheet("Rook", 2) },
        { seat: "s2", kind: "persona", persona: "minecraft_dave", sheet: sheet("Dave", 5) },
        { seat: "s3", kind: "empty" },
      ],
      clocks: [],
      ship: {
        name: "",
        hull: { name: "", segments: 6, filled: 0 },
        systems: {},
        credits: 0,
        heat: 0,
      },
      pending: null,
      queued: false,
      budget: { turns: 0, turn_cap: 120, started_at: "" },
    },
    ...over,
  };
}

describe("seats", () => {
  it("lists the crew without the GM or empty seats", () => {
    expect(crewSeats(game()).map((s) => s.seat)).toEqual(["s1", "s2"]);
  });

  it("names a seat by its character, and the GM by its persona", () => {
    const g = game();
    expect(seatName(g.state.seats[0], PERSONAS)).toBe("Jerv");
    expect(seatName(g.state.seats[2], PERSONAS)).toBe("Dave");
    expect(seatName(undefined, PERSONAS)).toBe("");
    expect(personaName("crew", PERSONAS)).toBe("crew");
  });

  it("shows stress out of nine, or GM, or dead", () => {
    const g = game();
    expect(seatLine(g.state.seats[0] as RpgSeat)).toBe("GM");
    expect(seatLine(g.state.seats[2] as RpgSeat)).toBe("stress 5/9");
    expect(seatLine({ seat: "s4", kind: "persona", sheet: { ...sheet("X"), dead: true } })).toBe(
      "dead",
    );
  });

  it("says who wrote a line", () => {
    const g = game();
    expect(speaker("gm", g, PERSONAS)).toBe("Jerv · GM");
    expect(speaker("s1", g, PERSONAS)).toBe("Rook · you");
    expect(speaker("s2", g, PERSONAS)).toBe("Dave · Minecraft_Dave");
    expect(speaker("s9", g, PERSONAS)).toBe("s9");
    const s2 = g.state.seats.find((s) => s.seat === "s2") as RpgSeat;
    s2.kind = "guest";
    expect(speaker("s2", g, PERSONAS)).toBe("Dave · guest");
  });
});

describe("gameBadge", () => {
  it("names the owner's character while they hold a seat", () => {
    expect(gameBadge(game(), PERSONAS)).toEqual({ text: "You: Rook", tone: "steel" });
  });

  it("marks an AI-only table, a paused one, a queued one and an ended one", () => {
    const ai = game({}, [{ seat: "s1", kind: "persona", sheet: sheet("Vex") }]);
    expect(gameBadge(ai, PERSONAS).text).toBe("AI only");
    expect(gameBadge(game({ status: "paused" }), PERSONAS).text).toBe("Paused");
    expect(gameBadge(game({ status: "done" }), PERSONAS).text).toBe("Ended");
    expect(gameBadge(game({ status: "setup" }), PERSONAS).text).toBe("Not started");
    const queued = game();
    queued.state.queued = true;
    expect(gameBadge(queued, PERSONAS).tone).toBe("amber");
  });
});

describe("pending", () => {
  it("is the owner's only when it is on their seat", () => {
    const g = game();
    g.state.pending = { id: "p1", seat: "s2", type: "move" };
    expect(ownerPending(g)).toBeNull();
    g.state.pending = { id: "p2", seat: "s1", type: "move" };
    expect(ownerPending(g)?.id).toBe("p2");
    expect(pickPending(g)).toBeNull();
  });

  it("opens the dice only at the pick stage with boards to pick", () => {
    const g = game();
    g.state.pending = {
      id: "p3",
      seat: "s1",
      type: "roll",
      roll: "action",
      action: "fly",
      position: "risky",
      effect: "standard",
      why: "",
      stage: "pick",
      options: { push: true, bargain: null, trade: [], help_offers: [] },
      pool: 2,
      sides: 6,
      picks: 2,
      picked: 0,
    };
    expect(pickPending(g)?.id).toBe("p3");
  });

  it("shows an AI seat thinking on its own decision, and the GM while nothing is pending", () => {
    const g = game();
    g.state.pending = { id: "p0", seat: "s2", type: "move" };
    expect(thinkingSeat(g)?.seat).toBe("s2");
    expect(thinkingSeat({ ...g, status: "paused" })).toBeNull();
    g.state.pending = { id: "p1", seat: "s1", type: "move" };
    expect(thinkingSeat(g)).toBeNull();
    // s2 has moved and still holds the spotlight: the GM is the one answering.
    g.state.pending = null;
    expect(thinkingSeat(g)?.seat).toBe("gm");
    const q = game();
    q.state.queued = true;
    expect(thinkingSeat(q)).toBeNull();
  });
});

describe("helpers", () => {
  it("quotes speech once and leaves an act as typed", () => {
    expect(moveText("do", "  I punch it. ")).toBe("I punch it.");
    expect(moveText("say", "Hold on")).toBe("“Hold on”");
    expect(moveText("say", '"Hold on"')).toBe("“Hold on”");
  });

  it("draws an empty, partial and full clock", () => {
    expect(clockPie(0, 6)).toBe("");
    expect(clockPie(6, 6)).toContain("a7 7");
    expect(clockPie(3, 6)).toBe("M8 8L8 1A7 7 0 0 1 8.00 15.00Z");
    expect(clockPie(5, 6)).toContain("A7 7 0 1 1");
  });

  it("capitalises a word", () => {
    expect(title("fly")).toBe("Fly");
  });
});

describe("playsOn", () => {
  it("hands a seat back to its persona, or to the character when that one may not play", () => {
    expect(playsOn("jerv", PERSONAS)).toBe("jerv");
    expect(playsOn("archivist", PERSONAS)).toBe("crew");
    expect(playsOn(undefined, PERSONAS)).toBe("crew");
  });
});
