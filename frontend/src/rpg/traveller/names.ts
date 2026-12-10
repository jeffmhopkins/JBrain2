// Names for a new Traveller, by the culture they grew up in. Everything here is made up for
// this screen: syllable sets that sound like each people, not names from any book, so a
// generated name is the player's own. Each culture carries a short box for its ⓘ.

import type { TravellerTerm } from "../../api/client";

export type Gender = "any" | "feminine" | "masculine";

export interface Culture {
  id: string;
  name: string;
  /** What the culture is and why a player might pick it, for the ⓘ. */
  summary: string;
  /** Whether a given name differs by gender in this culture's names here. */
  gendered: boolean;
  make: (pick: Picker, gender: Gender) => string;
}

type Picker = <T>(items: readonly T[]) => T;

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

function word(
  pick: Picker,
  starts: readonly string[],
  middles: readonly string[],
  ends: readonly string[],
  parts: number,
) {
  let out = pick(starts);
  for (let i = 1; i < parts; i++) out += pick(middles);
  return cap(out + pick(ends));
}

const gendered = (pick: Picker, gender: Gender, f: readonly string[], m: readonly string[]) =>
  pick(gender === "feminine" ? f : gender === "masculine" ? m : [...f, ...m]);

// Earth-descended given and family names, from many of Earth's languages.
const SOL_F = [
  "Mara",
  "Ines",
  "Yuki",
  "Amara",
  "Leila",
  "Freya",
  "Rosa",
  "Nadia",
  "Priya",
  "Ilse",
  "Zainab",
  "Wren",
  "Tova",
  "Esme",
  "Lucia",
  "Ayla",
];
const SOL_M = [
  "Tomas",
  "Kenji",
  "Darius",
  "Emeka",
  "Rafael",
  "Soren",
  "Malik",
  "Ivan",
  "Arjun",
  "Hugo",
  "Callum",
  "Mateo",
  "Olu",
  "Pavel",
  "Jonah",
  "Idris",
];
const SOL_FAMILY = [
  "Okafor",
  "Lindqvist",
  "Moreau",
  "Tanaka",
  "Castellanos",
  "Novak",
  "Haddad",
  "Mbeki",
  "Okonkwo",
  "Reyes",
  "Kowalski",
  "Sato",
  "Fairbairn",
  "Achterberg",
  "Vasquez",
  "Kerrigan",
  "Delacroix",
  "Abara",
];

const VIL_START = [
  "ka",
  "shi",
  "ga",
  "ii",
  "uu",
  "aa",
  "lu",
  "ma",
  "ki",
  "ne",
  "ar",
  "sha",
  "di",
  "zi",
  "ur",
];
const VIL_MID = ["aa", "ii", "uu", "shu", "gaa", "kin", "lam", "mar", "ish", "ka", "da", "ru"];
const VIL_END_F = ["ia", "shii", "naa", "rii", "maa", "li"];
const VIL_END_M = ["ar", "kin", "gash", "mep", "uur", "dan"];
const VIL_END = ["iir", "kaan", "aash", "uun", "lar", "ishi", "gaar"];

const ZHO_START = ["zh", "dr", "tl", "ch", "vl", "sht", "pr", "kl", "ie", "ia"];
const ZHO_MID = ["ia", "ie", "ian", "iep", "ench", "ab", "odl", "iav", "ezh"];
const ZHO_END_F = ["ia", "iansh", "iepra", "ietl", "ianza"];
const ZHO_END_M = ["iashav", "iepr", "iavl", "ensh", "odr"];
const ZHO_END = ["iashav", "iavlsh", "ienchtia", "ozhdr", "iaprints"];

const ASL_START = ["hk", "ft", "kh", "s", "w", "ao", "ea", "hl", "y", "tl"];
const ASL_MID = ["ahy", "ea", "oi", "rl", "iy", "ao", "ua", "ekh", "oa", "hea"];
const ASL_END = ["oi", "ao", "ekh", "iyr", "uaw", "ourl", "ahk", "eakh"];

const VAR_START = ["gv", "kf", "kn", "uth", "ae", "r", "gh", "dz", "ll", "ks", "fo"];
const VAR_MID = ["ou", "oe", "ae", "rr", "gz", "ko", "ue", "ra", "khu"];
const VAR_END = ["rrgh", "oe", "zon", "kfoe", "ourr", "aegh", "uk", "ks", "nou"];

const CALLSIGNS = [
  "Ghost",
  "Rook",
  "Tinker",
  "Sparks",
  "Brick",
  "Vacuum",
  "Doc",
  "Jumper",
  "Ledger",
  "Patch",
  "Static",
  "Halo",
  "Ironside",
  "Dusty",
  "Wick",
  "Comet",
  "Sixer",
  "Long Haul",
  "Quiet",
  "Lucky",
];

export const CULTURES: readonly Culture[] = [
  {
    id: "imperial",
    gendered: true,
    name: "Imperial (mixed)",
    summary:
      "The everyday citizen of the Third Imperium: centuries of mixing between its founding peoples. A given name from one heritage, a family name from another. A safe, ordinary choice for a Traveller from almost any world in the Imperium.",
    make: (pick, gender) =>
      `${pick([0, 1]) ? gendered(pick, gender, SOL_F, SOL_M) : word(pick, VIL_START, VIL_MID, gender === "masculine" ? VIL_END_M : VIL_END_F, 2)} ${pick([0, 1]) ? pick(SOL_FAMILY) : word(pick, VIL_START, VIL_MID, VIL_END, 2)}`,
  },
  {
    id: "solomani",
    gendered: true,
    name: "Solomani",
    summary:
      "Humans descended from Terra, Old Earth, whose names still come from Earth's many languages. Fits a Traveller from the Solomani Rim or a world settled from Terra, or one whose family keeps the old ways. Names read familiar to players.",
    make: (pick, gender) => `${gendered(pick, gender, SOL_F, SOL_M)} ${pick(SOL_FAMILY)}`,
  },
  {
    id: "vilani",
    gendered: true,
    name: "Vilani",
    summary:
      "The humans of Vland, who built the first great interstellar empire and still shape the Imperium's bureaucracy and trade houses. Long, flowing names with doubled vowels. Fits a Traveller from the old core worlds, a merchant line or a family proud of its long history.",
    make: (pick, gender) =>
      `${word(pick, VIL_START, VIL_MID, gender === "masculine" ? VIL_END_M : gender === "feminine" ? VIL_END_F : VIL_END, 2)} ${word(pick, VIL_START, VIL_MID, VIL_END, 3)}`,
  },
  {
    id: "zhodani",
    gendered: true,
    name: "Zhodani",
    summary:
      "Humans of the Zhodani Consulate, a rival state where psionics are an accepted part of life and the nobility rule. Names cluster consonants (zh, dr, tl) and end in sounds like -iashav. Fits an exile, a defector or a Traveller from the borderlands with something to hide.",
    make: (pick, gender) =>
      `${word(pick, ZHO_START, ZHO_MID, gender === "masculine" ? ZHO_END_M : gender === "feminine" ? ZHO_END_F : [...ZHO_END_F, ...ZHO_END_M], 2)} ${word(pick, ZHO_START, ZHO_MID, ZHO_END, 2)}`,
  },
  {
    id: "aslan",
    gendered: false,
    name: "Aslan",
    summary:
      "A proud, clan-bound people descended from great cats, for whom honour and land mean everything. Their names are long breaths of vowels with h, kh and apostrophes. Fits an Aslan Traveller far from their clan, or a human raised among them.",
    make: (pick) =>
      `${word(pick, ASL_START, ASL_MID, ASL_END, 3)}'${word(pick, ASL_START, ASL_MID, ASL_END, 1).toLowerCase()}`,
  },
  {
    id: "vargr",
    gendered: false,
    name: "Vargr",
    summary:
      "Uplifted from Terran wolves long ago, the Vargr are charismatic, restless and loyal to leaders rather than to states. Short, growling names full of rr, gh and kf. Fits a Vargr Traveller, a corsair or anyone raised on the Imperium's spinward edge.",
    make: (pick) => word(pick, VAR_START, VAR_MID, VAR_END, 2),
  },
];

export function cultureTerm(c: Culture): TravellerTerm {
  return { id: `culture_${c.id}`, term: c.name, kind: "rule", summary: c.summary, pages: "" };
}

export const CALLSIGN_TERM: TravellerTerm = {
  id: "callsign",
  term: "Nickname or callsign",
  kind: "rule",
  summary:
    "A name the crew uses instead of the one on the papers: a service callsign, a ship's nickname or a street name. It sits between the given and family name, in quotes.",
  pages: "",
};

/** `count` different names for this culture; `random` is injectable so a test is exact. */
export function names(
  cultureId: string,
  gender: Gender,
  callsign: boolean,
  count = 6,
  random: () => number = Math.random,
): string[] {
  const culture = CULTURES.find((c) => c.id === cultureId) ?? CULTURES[0];
  if (!culture) return [];
  const pick: Picker = (items) =>
    items[Math.floor(random() * items.length)] as (typeof items)[number];
  const out = new Set<string>();
  for (let tries = 0; out.size < count && tries < count * 20; tries++) {
    let made = culture.make(pick, gender);
    if (callsign) {
      const at = made.indexOf(" ");
      const nick = `"${pick(CALLSIGNS)}"`;
      made = at > 0 ? `${made.slice(0, at)} ${nick}${made.slice(at)}` : `${made} ${nick}`;
    }
    out.add(made);
  }
  return [...out];
}
