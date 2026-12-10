import { describe, expect, it } from "vitest";
import { type CardNav, climb, openFrom, pickTile } from "./cardNav";

const home: CardNav<string> = { card: null, trail: [], launcher: false };
const launcher: CardNav<string> = { ...home, launcher: true };

describe("cardNav", () => {
  it("a card picked from the launcher goes back to the launcher, then home", () => {
    const rpg = pickTile(launcher, "rpg");
    expect(rpg).toEqual({ card: "rpg", trail: [], launcher: true });
    const back = climb(rpg);
    expect(back).toEqual(launcher);
    expect(climb(back)).toEqual(home);
  });

  it("a card opened from home goes back to home", () => {
    expect(climb(openFrom(home, "search"))).toEqual(home);
  });

  it("a card opened from another card walks back through it", () => {
    const ops = pickTile(launcher, "ops");
    const minecraft = openFrom(ops, "minecraft");
    const vitals = openFrom(minecraft, "vitals");
    expect(vitals.trail).toEqual(["ops", "minecraft"]);
    expect(climb(vitals)).toEqual(minecraft);
    expect(climb(climb(vitals))).toEqual(ops);
    expect(climb(climb(climb(vitals)))).toEqual(launcher);
  });

  it("a card opened from home never inherits a stale trail", () => {
    const stale: CardNav<string> = { card: null, trail: ["ops"], launcher: false };
    expect(openFrom(stale, "search")).toEqual({ card: "search", trail: [], launcher: false });
  });

  it("opening the card already on screen adds nothing to the trail", () => {
    const ops = pickTile(launcher, "ops");
    expect(openFrom(ops, "ops")).toEqual(ops);
  });

  it("picking a tile drops the trail of the card before it", () => {
    const deep = openFrom(pickTile(launcher, "ops"), "minecraft");
    expect(pickTile(deep, "rpg")).toEqual({ card: "rpg", trail: [], launcher: true });
  });
});
