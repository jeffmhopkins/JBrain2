// The rules in plain words, for the ⓘ boxes (owner, 2026-12-09: "I have no idea what they
// actually do"). One source, so the intake, the sheet, the table and downtime never explain
// the same rule two ways. Every number here is the engine's (backend/src/jbrain/rpg/engine.py,
// campaign.py); when a rule there changes, this is the page that has to follow it.

import type { RpgOutcome } from "../api/client";

export interface Rule {
  title: string;
  body: string[];
  /** Terms and what each means, shown as a short glossary under the body. */
  list?: [string, string][];
}

export const ACTION_INFO: Record<string, string> = {
  scan: "Study and search: read sensors, records, a room or a person's tells.",
  hack: "Get into computers, locks and networks, and make systems do what you want.",
  patch: "Treat wounds and sickness, and steady someone who is falling apart.",
  fix: "Repair, rig and build machines, from a jammed door to the ship's drive.",
  fly: "Pilot ships and vehicles: chases, hard landings, threading a debris field.",
  sneak: "Move unseen, slip past guards and sensors, lift something unnoticed.",
  fight: "Fight up close or with guns: shoot, brawl, hold a doorway.",
  wreck: "Break things on purpose: smash, blast, tear down, overpower.",
  sense: "Notice what others miss: danger coming, a lie, something wrong in the dark.",
  lead: "Give orders and be followed: rally the crew, command, intimidate.",
  bargain: "Make deals: trade, haggle, bribe, call in a favor.",
  charm: "Win people over: persuade, deceive, put someone at ease.",
};

const ATTRIBUTE_ACTIONS: Record<string, string[]> = {
  insight: ["scan", "hack", "patch", "fix"],
  prowess: ["fly", "sneak", "fight", "wreck"],
  resolve: ["sense", "lead", "bargain", "charm"],
};

const ATTRIBUTE_GIST: Record<string, string> = {
  insight: "Insight is the thinking, technical side of your character.",
  prowess: "Prowess is the physical side of your character.",
  resolve: "Resolve is willpower and the way your character handles people.",
};

const RESIST_WITH: Record<string, string> = {
  insight: "confusion, deception or a technical mishap",
  prowess: "physical harm: a hit, a fall, a blast",
  resolve: "fear, pressure, persuasion or mental strain",
};

function titled(word: string): string {
  return word.charAt(0).toUpperCase() + word.slice(1);
}

function attributeRule(attr: string): Rule {
  const acts = ATTRIBUTE_ACTIONS[attr] ?? [];
  return {
    title: titled(attr),
    body: [
      `${ATTRIBUTE_GIST[attr]} It groups four actions: ${acts.map(titled).join(", ")}.`,
      `You don't roll ${titled(attr)} on its own. Its rating is how many of those four actions have at least one dot (0 to 4), and you roll that many dice to resist ${RESIST_WITH[attr]} (at 0, two dice and keep the lower).`,
      `${titled(attr)} has its own xp track. When it fills, you add a dot to one of these four actions.`,
    ],
    list: acts.map((a) => [titled(a), ACTION_INFO[a] ?? ""]),
  };
}

const RULES = {
  actions: {
    title: "Actions and dots",
    body: [
      "Each action is something your character does, rated 0 to 3 dots. When you try something risky, the GM picks the action that fits and you roll one six-sided die per dot. More dots, more dice, better odds of a 6.",
      "A new character spreads 7 dots, no more than 2 in any one action. Advancing can raise an action to 3.",
      "An action with no dots can still be tried: you roll two dice and keep the lower one, which rarely goes well.",
    ],
    list: Object.entries(ACTION_INFO).map(([a, t]) => [titled(a), t]),
  },
  attributes: {
    title: "Attributes",
    body: [
      "The twelve actions sit under three attributes: Insight (thinking and tech), Prowess (physical) and Resolve (will and people).",
      "An attribute's rating is how many of its four actions have a dot. You roll it to resist a consequence of its kind, and each attribute has an xp track that buys dots in its actions.",
      "So spreading dots across an attribute's actions makes you tougher in that area, while stacking dots on one action makes you better at that one thing.",
    ],
  },
  insight: attributeRule("insight"),
  prowess: attributeRule("prowess"),
  resolve: attributeRule("resolve"),
  playbook: {
    title: "Playbook",
    body: [
      "Your playbook is your role on the crew, from the setting's list (a Pilot, say, or a Medic). It decides which special abilities you can take.",
      "It doesn't limit what you can roll. A Pilot can still Fight.",
    ],
  },
  ability: {
    title: "Special abilities",
    body: [
      "A special ability is something your character is unusually good at, from your playbook's list. You start with one and can buy more by filling the playbook xp track.",
      "It doesn't change the dice on its own. It tells the GM what your character can pull off, so lean on it in the story.",
    ],
  },
  roll: {
    title: "How a roll works",
    body: [
      "You roll one die per dot in the action, plus any you add (minus one if you carry moderate harm), and only the highest die counts.",
      "With no dice in the pool you roll two and keep the lower, and you can't get a critical.",
      "Position says how bad it gets if it goes wrong; effect says how much you get done if it goes right.",
    ],
    list: [
      ["Two or more 6s", "Critical: it works, with something extra."],
      ["Highest is 6", "Success: it works."],
      ["Highest is 4 or 5", "Success with a cost: it works, but trouble comes with it."],
      ["Highest is 1 to 3", "Bad outcome: it goes wrong and the trouble lands."],
    ],
  },
  position: {
    title: "Position",
    body: [
      "Position is how dangerous the situation is. The GM sets it when calling for the roll, and on a 1 to 5 it caps how bad the consequences can be in all: harm levels and clock ticks together.",
      "A consequence is harm, a danger clock ticking, or the situation getting worse.",
    ],
    list: [
      ["Controlled", "You have the upper hand. At worst: lesser harm, or 1 tick on a clock."],
      ["Risky", "The usual. At worst: moderate harm, or 2 ticks."],
      [
        "Desperate",
        "You're in over your head. At worst: severe harm, or 3 ticks. Rolling from desperate marks xp on that action's attribute.",
      ],
    ],
  },
  effect: {
    title: "Effect",
    body: [
      "Effect is how much a success achieves. The GM sets it from your approach, your tools and what you're up against.",
      "When a roll moves one of the crew's own clocks in a scene (cracking the vault, say), a critical fills 5, a 6 fills 3, a 4 or 5 fills 2 and a 1 to 3 fills 1; limited effect fills one less and great effect one more. Downtime clocks always tick at standard.",
    ],
    list: [
      ["Zero", "Nothing gets done this way; you need a better angle."],
      ["Limited", "Partway: less than you hoped."],
      ["Standard", "What you'd expect."],
      ["Great", "More than you'd expect."],
    ],
  },
  bestFits: {
    title: "Your move",
    body: [
      "Say what your character does, in your own words. The GM decides whether it needs a roll and which action fits.",
      "Best fits are your highest-rated actions, so describing something that uses them gives you the most dice. Nothing stops you trying anything else.",
      "Once you've said what you do, the GM sets the position (how risky) and the effect (how much you'll get done) before you roll.",
    ],
  },
  addDie: {
    title: "Adding a die",
    body: [
      "Each extra die is another chance at a 6. You can take one push or one bargain, not both, plus help from a crewmate.",
    ],
    list: [
      ["Push", "You dig deep: +1 die for 2 stress."],
      [
        "Bargain",
        "+1 die, free of stress, but the GM names a cost (shown when you pick it) that happens whatever you roll.",
      ],
      ["Help", "A crewmate pitches in: +1 die, and they take 1 stress."],
    ],
  },
  trade: {
    title: "Trading position for effect",
    body: ["You can shift the odds before rolling. Each trade moves both dials one step."],
    list: [
      [
        "More risk, more effect",
        "Position one step worse, effect one step better: bigger win, bigger fall.",
      ],
      ["Less risk, less effect", "Position one step safer, effect one step less: play it safe."],
    ],
  },
  help: {
    title: "Helping",
    body: [
      "Helping a crewmate adds a die to their roll and costs you 1 stress.",
      "Stress is limited, so help when the roll matters.",
    ],
  },
  resist: {
    title: "Resisting",
    body: [
      "When harm is coming, you can resist it. It always works: the harm drops one level (lesser harm is gone), and on two 6s it's gone entirely. The GM picks the attribute that fits: Insight for the mind and tech, Prowess for the body, Resolve for will.",
      "You roll one die per action under that attribute with a dot (none: two dice, keep the lower). The dice only decide what it costs: 6 minus your highest die in stress (a 6 costs nothing, a 1 costs 5). Two 6s clears 1 stress instead.",
      "Or take it: no stress, but the full harm.",
    ],
  },
  stress: {
    title: "Stress",
    body: [
      "Stress is what your character spends to push past their limits: 2 to push a roll, 1 to help a crewmate, and the cost of resisting a consequence. It runs from 0 to 9.",
      "When it hits 9 your character breaks: they mark a trauma and stress clears to 0.",
      "Indulging a vice in downtime clears stress.",
    ],
  },
  trauma: {
    title: "Trauma",
    body: [
      "A trauma is a lasting scar, marked each time stress fills. It stays for good and is part of who the character is now.",
      "At 4 trauma a character retires: they leave the crew's life and are out of play.",
    ],
  },
  harm: {
    title: "Harm",
    body: [
      "Harm is injury, from a consequence the GM applies. Each level has slots: two lesser, two moderate, one severe. When a level is full, new harm moves up to the next.",
      "Recover in downtime heals it: each full healing clock steps every harm down one level.",
    ],
    list: [
      ["Lesser (1)", "Your rolls get one step less effect."],
      ["Moderate (2)", "You roll one die fewer."],
      ["Severe (3)", "You can't act without a crewmate's help."],
      ["Fatal (4)", "Harm past severe kills."],
    ],
  },
  xp: {
    title: "XP and advancing",
    body: [
      "Each attribute has a 6-box xp track and the playbook an 8-box one. Rolling from a desperate position marks 1 xp on that action's attribute, and Train in downtime marks 1 on any track.",
      "A full attribute track buys one dot in one of its actions (up to 3). A full playbook track buys a new special ability. Spending it empties the track.",
    ],
  },
  clocks: {
    title: "Clocks",
    body: [
      "A clock is a circle of 4, 6, 8 or 12 segments that tracks something unfolding: guards closing in, a reactor overloading, the crew cracking a vault.",
      "Bad rolls tick danger clocks; successes tick the crew's own. When a clock fills, the thing happens. If the GM mentions a threat that isn't a clock, it isn't on a timer yet.",
    ],
  },
  seats: {
    title: "The table",
    body: [
      "Each seat is a crew member. The GM runs the world and never rolls for the crew (the engine rolls a job's opening, shown under the GM). An AI persona plays any seat you haven't taken, and you can take a seat or give it back any time.",
      "The ringed seat has the spotlight: it's their turn to act. Under each AI player's character is its stress out of 9.",
    ],
  },
  // A Traveller table has no stress and no jobs: its seats say only what is true there.
  travellerSeats: {
    title: "The table",
    body: [
      "Each seat is a Traveller. The referee runs the world and the adventure and never rolls for the crew: every check, attack and damage roll is the engine's, on dice you see. An AI persona plays any seat you haven't taken, and you can take a seat or give it back any time.",
      "The ringed seat has the spotlight: it's their turn to act.",
    ],
  },
  threads: {
    title: "Threads",
    body: [
      "Threads are the campaign's long stories, each on a 12-segment clock that jobs move on.",
      "The GM proposes new ones as the story turns; choose one to make it part of the campaign. The end stage closes one open thread as the final arc.",
    ],
  },
  stage: {
    title: "Stage",
    body: [
      "A campaign moves through three stages, and only forward.",
      "The stage decides what jobs come up.",
    ],
    list: [
      ["Early", "One-session starter jobs to meet the crew."],
      ["Mid", "Bigger jobs of two or three sessions, or a one-session one-off."],
      ["End", "A final arc of three to five sessions that closes one thread, or a one-off."],
    ],
  },
  ship: {
    title: "Credits and heat",
    body: [
      "Credits are the crew's money. Jobs earn them and Acquire an asset in downtime spends them.",
      "Heat (0 to 9) is how much attention the crew has drawn. The GM sees it and can bring trouble to match. Reduce heat in downtime brings it down.",
    ],
  },
  downtime: {
    title: "Downtime",
    body: [
      "Between jobs each character gets two downtime actions. Some roll an action of your choice, and the result decides how much it does.",
    ],
    list: [
      [
        "Recover",
        "The crew's best medic rolls Patch to tick a 4-segment healing clock. When it fills, every harm steps down a level.",
      ],
      ["Train", "Mark 1 xp on an attribute or the playbook."],
      [
        "Indulge a vice",
        "Roll your lowest attribute (at 0, two dice, keep the lower) and clear stress equal to the die that counts. Rolling more than you have is overindulging, and the GM makes trouble of it.",
      ],
      [
        "Long-term project",
        "Name a goal on an 8-segment clock; each go rolls an action and ticks it.",
      ],
      ["Acquire an asset", "Spend credits on gear, a contact or a favor."],
      [
        "Reduce heat",
        "Lie low and roll an action: a 1 to 3 takes 1 off the heat, a 4 or 5 takes 2, a 6 takes 3, a critical 5.",
      ],
    ],
  },
} satisfies Record<string, Rule>;

export type RuleTopic = keyof typeof RULES;

export function rule(topic: RuleTopic): Rule {
  return RULES[topic];
}

/** The attribute topic, for an attribute named by the engine. */
export function attributeTopic(attr: string): RuleTopic {
  return attr === "insight" || attr === "prowess" || attr === "resolve" ? attr : "attributes";
}

const OUTCOME_MEANS: Record<RpgOutcome, string> = {
  critical: "a critical: it works, with something extra",
  success: "a success: it works",
  partial: "success with a cost: it works, but trouble comes with it",
  bad: "a bad outcome: it goes wrong",
};

/** A roll's numbers in a sentence: which die counted and why that is the result. */
export function rollReading(r: {
  roll: string;
  dice: number[];
  kept: number;
  outcome: RpgOutcome;
  pool?: number;
}): string {
  // Resist and engagement entries carry no pool: two dice with the lower kept is a zero pool,
  // since a real pool keeps the highest.
  const zero =
    r.pool !== undefined ? r.pool <= 0 : r.dice.length === 2 && r.kept < Math.max(...r.dice);
  const thrown = r.dice.join(", ");
  const counted = zero
    ? `With no dice in the pool you rolled two (${thrown}) and kept the lower, ${r.kept}.`
    : r.dice.length === 1
      ? `You rolled one die: ${r.kept}.`
      : `You rolled ${r.dice.length} dice (${thrown}) and the highest, ${r.kept}, counts.`;
  if (r.roll === "resist") {
    const cost =
      r.outcome === "critical"
        ? "Two 6s: the harm is gone, and resisting cleared 1 stress instead of costing any."
        : `Resisting costs 6 minus ${r.kept}: ${6 - r.kept} stress.`;
    return `${counted} ${cost}`;
  }
  if (r.roll === "vice") return `${counted} Indulging clears that much stress, if you have it.`;
  if (r.roll === "engagement")
    return `${counted} A 6 opens the job controlled, a 4 or 5 risky, and 1 to 3 desperate.`;
  if (r.outcome === "critical") return `${counted} Two or more 6s make ${OUTCOME_MEANS.critical}.`;
  return `${counted} A ${r.kept} is ${OUTCOME_MEANS[r.outcome]}.`;
}

const POSITION_LINE: Record<string, string> = {
  controlled: "Controlled: if it goes wrong, the worst is lesser harm or 1 tick on a clock.",
  risky: "Risky: if it goes wrong, the worst is moderate harm or 2 ticks on a clock.",
  desperate:
    "Desperate: if it goes wrong, the worst is severe harm or 3 ticks on a clock. It marks xp either way.",
};

const EFFECT_LINE: Record<string, string> = {
  zero: "Zero effect: even a success gets nothing done this way.",
  limited: "Limited effect: a success gets you partway.",
  standard: "Standard effect: a success does what you'd expect.",
  great: "Great effect: a success does more than you'd expect.",
};

/** What a roll's position and effect mean for it, in a line each. */
export function stakesReading(position?: string, effect?: string): string {
  return [position && POSITION_LINE[position], effect && EFFECT_LINE[effect]]
    .filter(Boolean)
    .join(" ");
}
