// Picks the stand-in icon for a meal with no photo (FoodIcon). It works from the words alone,
// in the browser, so meals logged before the icons existed get one too and nothing new is
// stored on the box. A real photo always wins; the caller checks that first.

import { FOOD_GLYPHS, type FoodIconId } from "./foodIconArt";
import type { Meal } from "./types";

/** What each icon answers to. Matching is by whole word, plurals included. */
const WORDS: Record<FoodIconId, string[]> = {
  coffee: [
    "coffee",
    "espresso",
    "latte",
    "cappuccino",
    "americano",
    "mocha",
    "macchiato",
    "cold brew",
    "frappuccino",
  ],
  tea: ["tea", "chai", "matcha"],
  soda: [
    "root beer",
    "ginger ale",
    "soda",
    "cola",
    "coke",
    "pepsi",
    "sprite",
    "lemonade",
    "juice",
    "smoothie",
    "slushie",
    "gatorade",
    "energy drink",
    "red bull",
  ],
  water: ["water", "seltzer", "la croix"],
  milk: ["hot chocolate", "cocoa", "milk", "creamer", "kefir"],
  shake: ["shake", "milkshake", "protein drink", "premier protein"],
  beer: ["beer", "ale", "lager", "ipa", "stout", "pilsner"],
  wine: ["wine", "champagne", "prosecco", "sangria"],
  cocktail: [
    "rum and coke",
    "and coke",
    "and sprite",
    "cocktail",
    "margarita",
    "martini",
    "mojito",
    "whiskey",
    "whisky",
    "vodka",
    "rum",
    "gin",
    "tequila",
    "bourbon",
  ],
  egg: ["egg", "omelet", "omelette", "frittata", "scramble"],
  toast: ["toast", "bread", "biscuit", "english muffin", "garlic bread"],
  pancakes: ["pancake", "waffle", "crepe", "flapjack"],
  cereal: [
    "corn flakes",
    "frosted flakes",
    "bran flakes",
    "krispies",
    "cheerios",
    "cereal",
    "oatmeal",
    "oats",
    "porridge",
    "granola",
    "muesli",
    "grits",
  ],
  yogurt: ["yogurt", "yoghurt", "parfait", "pudding", "cottage cheese"],
  croissant: ["croissant", "pastry", "danish", "scone"],
  cheese: ["cheese", "cheddar", "brie", "mozzarella"],
  meal: ["pot pie", "meal", "plate", "platter", "leftovers", "casserole", "dinner", "lunch"],
  burger: ["burger", "hamburger", "cheeseburger", "whopper", "big mac", "slider"],
  pizza: ["pizza", "calzone", "flatbread"],
  sandwich: ["sandwich", "sub", "hoagie", "panini", "blt", "grilled cheese", "melt"],
  taco: ["taco", "tostada", "nacho"],
  wrap: [
    "wrap",
    "burrito",
    "enchilada",
    "quesadilla",
    "fajita",
    "gyro",
    "shawarma",
    "egg roll",
    "spring roll",
    "chimichanga",
    "tamale",
  ],
  hotdog: ["chili dog", "hot dog", "hotdog", "sausage", "bratwurst", "brat", "corn dog"],
  fries: ["fries", "french fries", "tater tot", "hash brown"],
  pasta: [
    "spaghetti and meatballs",
    "pasta",
    "spaghetti",
    "lasagna",
    "macaroni",
    "mac and cheese",
    "mac & cheese",
    "mac n cheese",
    "penne",
    "fettuccine",
    "ravioli",
    "gnocchi",
    "linguine",
    "alfredo",
    "carbonara",
    "tortellini",
  ],
  bowl: [
    "bowl",
    "rice",
    "ramen",
    "noodle",
    "pho",
    "poke",
    "stir fry",
    "curry",
    "teriyaki",
    "bibimbap",
    "lo mein",
    "pad thai",
    "dumpling",
  ],
  soup: ["soup", "stew", "chili", "chowder", "broth", "bisque", "gumbo"],
  salad: ["salad", "slaw", "coleslaw"],
  steak: [
    "steak",
    "beef",
    "brisket",
    "roast",
    "rib",
    "pork",
    "pork chop",
    "meatloaf",
    "meatball",
    "ham",
    "bacon",
  ],
  chicken: ["chicken", "wing", "nugget", "tender", "turkey", "drumstick", "rotisserie"],
  fish: [
    "fish and chips",
    "fish",
    "salmon",
    "tuna",
    "cod",
    "tilapia",
    "sushi",
    "sardine",
    "halibut",
    "trout",
  ],
  shrimp: ["crab cake", "shrimp", "prawn", "lobster", "crab", "scallop", "crawfish"],
  beans: ["bean", "lentil", "chickpea", "hummus", "tofu", "edamame"],
  cookie: ["cookie", "biscotti", "shortbread", "brownie"],
  cake: ["cake", "cheesecake", "pie", "tart", "cobbler"],
  cupcake: ["cupcake", "muffin"],
  donut: ["donut", "doughnut", "bagel", "cinnamon roll"],
  icecream: [
    "ice cream sandwich",
    "ice cream",
    "gelato",
    "frozen yogurt",
    "froyo",
    "sundae",
    "popsicle",
    "sorbet",
  ],
  candy: [
    "candy",
    "chocolate",
    "gummy",
    "gummies",
    "skittles",
    "licorice",
    "fudge",
    "truffle",
    "snickers",
    "protein bar",
    "granola bar",
    "energy bar",
  ],
  chips: ["chip", "crisp", "pretzel", "cracker", "doritos", "cheetos"],
  popcorn: ["popcorn"],
  nuts: [
    "nut",
    "almond",
    "peanut",
    "cashew",
    "pistachio",
    "walnut",
    "pecan",
    "trail mix",
    "peanut butter",
  ],
  apple: ["apple", "pear", "peach", "plum", "nectarine"],
  banana: ["banana", "plantain"],
  orange: [
    "orange",
    "clementine",
    "tangerine",
    "mandarin",
    "grapefruit",
    "lemon",
    "lime",
    "melon",
    "watermelon",
    "cantaloupe",
    "pineapple",
    "mango",
    "kiwi",
  ],
  grapes: ["grape", "raisin"],
  berries: ["berry", "strawberry", "blueberry", "raspberry", "blackberry", "cherry"],
  carrot: ["carrot", "potato", "sweet potato", "corn", "celery", "veggie", "vegetable"],
  greens: [
    "lettuce",
    "spinach",
    "kale",
    "broccoli",
    "greens",
    "cucumber",
    "avocado",
    "guacamole",
    "green bean",
    "asparagus",
    "zucchini",
    "pea",
    "brussels sprout",
  ],
};

const literal = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** Every word as one alternation, longest first so "ice cream" is tried before "cream". */
const TABLE: { word: string; id: FoodIconId }[] = (
  Object.entries(WORDS) as [FoodIconId, string[]][]
)
  .flatMap(([id, words]) => words.map((word) => ({ word, id })))
  .sort((a, b) => b.word.length - a.word.length);

const forms = (w: string) => {
  const e = literal(w);
  return w.endsWith("y") ? `${e}|${literal(w.slice(0, -1))}ies|${e}s` : `${e}(?:es|s)?`;
};

const PATTERN = new RegExp(
  `(?<![\\p{L}\\p{N}])(${TABLE.map((t) => forms(t.word)).join("|")})(?![\\p{L}\\p{N}])`,
  "giu",
);

function idOf(found: string): FoodIconId | undefined {
  const f = found.toLowerCase();
  return TABLE.find(
    ({ word }) =>
      f === word ||
      f === `${word}s` ||
      f === `${word}es` ||
      (word.endsWith("y") && f === `${word.slice(0, -1)}ies`),
  )?.id;
}

// What a name is about comes before its first "with", comma or bracket: "shrimp enchiladas with
// cheese sauce" is enchiladas, not cheese. "And" is not a cut: it joins the name of one food
// as often as two ("salt and vinegar chips", "sweet and sour chicken").
const TRIMMINGS = /\s(?:with|on|in|over|topped|plus|w\/)\s|[,;(+]/i;

/** The icon one food name calls for, or null when no word in it is known. English puts the
 *  thing last ("chicken sandwich", "apple juice"), so the last word that matches in the head of
 *  the name wins. A match may start in the head and run past it ("chicken in a biscuit"); a
 *  name whose head knows no word is searched whole. */
export function iconForName(name: string): FoodIconId | null {
  const cut = name.search(TRIMMINGS);
  return (
    lastMatch(name, cut < 0 ? name.length : cut) ?? (cut < 0 ? null : lastMatch(name, name.length))
  );
}

function lastMatch(name: string, head: number): FoodIconId | null {
  let best: { end: number; len: number; id: FoodIconId } | null = null;
  for (const m of name.matchAll(PATTERN)) {
    const at = m.index ?? 0;
    if (at >= head) break;
    const id = idOf(m[0]);
    if (!id) continue;
    const end = at + m[0].length;
    if (!best || end > best.end || (end === best.end && m[0].length > best.len)) {
      best = { end, len: m[0].length, id };
    }
  }
  return best?.id ?? null;
}

/** A meal's icon: from its first item that names a known food (the one its title leads with),
 *  else from what was typed, else the plain plate. */
export function iconForMeal(meal: Pick<Meal, "items" | "note_text">): FoodIconId {
  for (const item of [...meal.items].sort((a, b) => a.position - b.position)) {
    const id = iconForName(item.name);
    if (id) return id;
  }
  return (meal.note_text && iconForName(meal.note_text)) || "meal";
}

export const FOOD_ICON_IDS = Object.keys(FOOD_GLYPHS) as FoodIconId[];
