import { describe, expect, it } from "vitest";
import { CULTURES, cultureTerm, names } from "./names";

/** A fixed sequence, so a test reads the same names every run. */
function seq(...xs: number[]) {
  let i = 0;
  return () => {
    const x = xs[i % xs.length] ?? 0;
    i++;
    return x;
  };
}

describe("names", () => {
  it("offers six different names for every culture, each with its own box", () => {
    for (const c of CULTURES) {
      const got = names(c.id, "any", false, 6, seq(0.1, 0.5, 0.9, 0.3, 0.7, 0.2, 0.6));
      expect(new Set(got).size).toBe(got.length);
      expect(got.length).toBeGreaterThan(0);
      for (const n of got) expect(n.trim()).toBe(n);
      expect(cultureTerm(c).summary.length).toBeGreaterThan(40);
    }
  });

  it("puts a callsign in quotes between the given and family name", () => {
    const [n] = names("solomani", "feminine", true, 1, seq(0));
    expect(n).toBe('Mara "Ghost" Okafor');
  });

  it("reads a masculine given name when asked", () => {
    expect(names("solomani", "masculine", false, 1, seq(0))).toEqual(["Tomas Okafor"]);
  });

  it("offers American names and near-future spacer names", () => {
    expect(names("american", "feminine", false, 1, seq(0))).toEqual(["Emily Smith"]);
    const spacer = names("spacer", "any", false, 40);
    expect(spacer.length).toBe(40);
    expect(spacer.some((n) => n.includes("-"))).toBe(true);
    for (const n of spacer) expect(n).not.toMatch(/(\w+)-\1$/);
  });

  it("falls back to the first culture for an unknown one", () => {
    expect(names("nowhere", "any", false, 2).length).toBe(2);
  });

  it("has a wide pool: many draws rarely repeat, and no vowel runs three deep", () => {
    for (const c of CULTURES) {
      const got = names(c.id, "any", false, 60);
      expect(new Set(got).size).toBe(60);
      for (const n of got) expect(n).not.toMatch(/([aeiou])\1\1/i);
    }
  });

  it("never offers a name that spells a slur", () => {
    for (const c of CULTURES) {
      for (const n of names(c.id, "any", true, 2000)) {
        expect(n.replaceAll(" ", "")).not.toMatch(/nig|nazi|shit|kike|fag|cunt/i);
      }
    }
  });
});
