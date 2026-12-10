// Names for a new Traveller, by the culture they grew up in: everyday Earth and American names,
// and for the other peoples syllable sets made up for this screen that sound like each, never
// names from any book, so a generated name is the player's own. Each culture carries a short box for its ⓘ.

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
  "Anika",
  "Chiara",
  "Folake",
  "Hana",
  "Ingrid",
  "Mei",
  "Noor",
  "Sunita",
  "Thandiwe",
  "Valentina",
  "Yara",
  "Zofia",
  "Aiko",
  "Beatriz",
  "Dagny",
  "Elif",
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
  "Anders",
  "Bao",
  "Cyrus",
  "Diego",
  "Farid",
  "Goran",
  "Hiroshi",
  "Jun",
  "Kwame",
  "Lars",
  "Nikolai",
  "Omar",
  "Ravi",
  "Santiago",
  "Tariq",
  "Wei",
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
  "Adeyemi",
  "Bergstrom",
  "Chandra",
  "Dubois",
  "Esposito",
  "Fonseca",
  "Gupta",
  "Halvorsen",
  "Ishikawa",
  "Jovanovic",
  "Kaplan",
  "Lindgren",
  "Mendoza",
  "Nakamura",
  "Oyelaran",
  "Petrov",
  "Quintero",
  "Rahman",
  "Szabo",
  "Takahashi",
];

// American names as the box's own era has them, for a Traveller who reads as from here and now.
const AM_F = [
  "Emily",
  "Jessica",
  "Ashley",
  "Sarah",
  "Megan",
  "Brittany",
  "Kayla",
  "Lauren",
  "Madison",
  "Hannah",
  "Taylor",
  "Morgan",
  "Jasmine",
  "Destiny",
  "Maria",
  "Gabriela",
  "Michelle",
  "Kimberly",
  "Amber",
  "Heather",
  "Danielle",
  "Shannon",
  "Tiffany",
  "Courtney",
  "Brooke",
  "Savannah",
  "Paige",
  "Kelsey",
  "Riley",
  "Jordan",
];
const AM_M = [
  "Michael",
  "Christopher",
  "Matthew",
  "Joshua",
  "Tyler",
  "Brandon",
  "Justin",
  "Ryan",
  "Kyle",
  "Cody",
  "Austin",
  "Dylan",
  "Travis",
  "Derek",
  "Marcus",
  "Andre",
  "Jamal",
  "Carlos",
  "Luis",
  "Kevin",
  "Jason",
  "Eric",
  "Brian",
  "Scott",
  "Wyatt",
  "Hunter",
  "Garrett",
  "Chase",
  "Dale",
  "Russell",
];
const AM_FAMILY = [
  "Smith",
  "Johnson",
  "Williams",
  "Brown",
  "Jones",
  "Miller",
  "Davis",
  "Garcia",
  "Rodriguez",
  "Wilson",
  "Martinez",
  "Anderson",
  "Thomas",
  "Moore",
  "Jackson",
  "Martin",
  "Lee",
  "Thompson",
  "White",
  "Harris",
  "Clark",
  "Lewis",
  "Walker",
  "Hall",
  "Young",
  "King",
  "Wright",
  "Hill",
  "Green",
  "Baker",
  "Nelson",
  "Carter",
  "Mitchell",
  "Turner",
  "Parker",
  "Collins",
  "Edwards",
  "Stewart",
  "Morris",
  "Murphy",
  "Cooper",
  "Reed",
  "Bailey",
  "Kelly",
  "Howard",
  "Ward",
  "Brooks",
  "Price",
  "Bennett",
  "Wood",
  "Barnes",
  "Ross",
  "Henderson",
  "Coleman",
  "Jenkins",
  "Perry",
  "Powell",
  "Sullivan",
  "Ortiz",
  "Nguyen",
  "Kim",
  "Patel",
  "Washington",
  "Hayes",
  "Bryant",
  "Griffin",
  "Diaz",
  "Myers",
];

// The near-future hard-SF crew: names from everywhere at once, a double-barrelled family name
// where two lines married, or a family that took its habitat's name as its own.
const SP_F = [
  "Ilya",
  "Sable",
  "Kestrel",
  "Nova",
  "Juno",
  "Vesna",
  "Halley",
  "Lyra",
  "Mira",
  "Corin",
  "Thessaly",
  "Oriel",
  "Senna",
  "Teagan",
  "Vela",
  "Wynn",
  "Ashby",
  "Pell",
  "Reyna",
  "Saoirse",
];
const SP_M = [
  "Teo",
  "Ansel",
  "Bram",
  "Caspian",
  "Dov",
  "Ezra",
  "Galen",
  "Hollis",
  "Ivo",
  "Joss",
  "Kael",
  "Lennart",
  "Mattias",
  "Niko",
  "Orrin",
  "Quill",
  "Rasmus",
  "Silas",
  "Tobin",
  "Yusuf",
];
const SP_ANY = ["Ren", "Sasha", "Kai", "Ari", "Cass", "Jules", "Remy", "Sol", "Tam", "Vale"];
const SP_FAMILY = [
  "Okafor",
  "Lindqvist",
  "Tanaka",
  "Reyes",
  "Haddad",
  "Novak",
  "Mbeki",
  "Sato",
  "Chandra",
  "Petrov",
  "Nakamura",
  "Abara",
  "Vasquez",
  "Halvorsen",
  "Adeyemi",
  "Ishikawa",
  "Moreau",
  "Kowalski",
  "Rahman",
  "Szabo",
];
const SP_HABITAT = [
  "Ceres",
  "Tycho",
  "Vesta",
  "Pallas",
  "Hygiea",
  "Lagrange",
  "Halo",
  "Kepler",
  "Ganymede",
  "Callisto",
  "Titan",
  "Enceladus",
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
  "Slate",
  "Tug",
  "Flatline",
  "Burn",
  "Delta-V",
  "Apogee",
  "Perigee",
  "Ballast",
  "Coldstart",
  "Tether",
  "Gimbal",
  "Redline",
  "Bingo",
  "Spindle",
  "Lowball",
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
    id: "american",
    gendered: true,
    name: "American",
    summary:
      "Names as people in the United States have them today: a common given name and a family name from every heritage that settled there. Fits a near-future Traveller from Earth, or a colony whose founders came from North America.",
    make: (pick, gender) => `${gendered(pick, gender, AM_F, AM_M)} ${pick(AM_FAMILY)}`,
  },
  {
    id: "spacer",
    gendered: true,
    name: "Spacer (hard SF)",
    summary:
      "Names from near-future hard science fiction: a crew born on stations and ships, with given names from everywhere, double family names where two lines married, and families who took their habitat's name. Fits a belt miner, a station kid or a long-haul crew member.",
    make: (pick, gender) => {
      const given = pick([0, 1, 2])
        ? gendered(pick, gender, SP_F, SP_M)
        : pick([
            ...SP_ANY,
            ...(gender === "masculine" ? SOL_M : gender === "feminine" ? SOL_F : SP_ANY),
          ]);
      const kind = pick([0, 1, 2]);
      const [one, two] = [pick(SP_FAMILY), pick(SP_FAMILY)];
      const family =
        kind === 0 && one !== two ? `${one}-${two}` : kind === 1 ? pick(SP_HABITAT) : one;
      return `${given} ${family}`;
    },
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
