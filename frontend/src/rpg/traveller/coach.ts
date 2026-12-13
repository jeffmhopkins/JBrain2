// What each lifepath step is, in our own words, for the coach card at the top of the step
// (docs/mocks/traveller/b-coach.html, picked 2026-12-09). The rules' own wording, with pages,
// is the rules pack's glossary, opened by the ⓘ beside each term; these lines only say what
// happens now and what comes next.

import type { Rule } from "../rules";

export interface Coach {
  title: string;
  body?: string;
  steps?: string[];
}

/** The six stages the progress bar shows, and the steps in each. */
export const STAGES: { name: string; steps: string[] }[] = [
  { name: "Characteristics", steps: ["characteristics", "assign"] },
  { name: "Background", steps: ["background"] },
  {
    name: "Education",
    steps: ["education skills", "education event", "graduation"],
  },
  {
    name: "Careers",
    steps: [
      "term",
      "basic training",
      "academy skills",
      "early commission",
      "skill roll",
      "survival",
      "mishap",
      "event",
      "commission",
      "advancement",
      "ageing",
      "term end",
    ],
  },
  { name: "Mustering out", steps: ["muster out"] },
  { name: "Finish", steps: ["done", "dead"] },
];

export function stageOf(step: string): number {
  const i = STAGES.findIndex((s) => s.steps.includes(step));
  return i < 0 ? 0 : i;
}

const TERM_STEPS = [
  "Basic training (a first term) or a skill roll",
  "Roll survival",
  "An event, or a mishap if survival failed",
  "Commission, if the career has one and it's open",
  "Try to advance",
  "Aging, from the fourth term",
  "Stay or leave",
];

export const COACH: Record<string, Coach> = {
  characteristics: {
    title: "Characteristics",
    body: "Roll 2D six times. The six totals are yours to place next; nothing is assigned yet.",
  },
  assign: {
    title: "Characteristics",
    body: "Place each total on the characteristic you want it on: high numbers where your Traveller is strong. Each one gives a DM, shown as you place it.",
  },
  background: {
    title: "Background skills",
    body: "Skills from growing up, all at level 0. How many you take depends on your EDU.",
  },
  term: {
    title: "A new term",
    body: "A Traveller's past is built four years at a time. Each term you join something, train, try to survive it, have one event, and try for promotion; the tracker above shows where you are. Answer the question below to start this one.",
  },
  "education skills": {
    title: "University",
    body: "Pick one listed skill at level 0 and another at level 1. Then an education event, then graduation.",
  },
  "education event": {
    title: "Education event",
    body: "Roll 2D on the events of student life.",
  },
  graduation: {
    title: "Graduation",
    body: "Roll to graduate. Graduating well (honors) gives more.",
  },
  "basic training": {
    title: "Basic training",
    body: "A first career trains you in every service skill at level 0. A later career trains you in one of them.",
  },
  "academy skills": {
    title: "Academy graduate",
    body: "Pick three different service skills; each goes to level 1.",
  },
  "early commission": {
    title: "Commission",
    body: "A graduate may try for a commission before the first term starts, or skip it.",
  },
  "skill roll": {
    title: "Skill roll",
    body: "Choose a skill table, then roll 1D on it.",
  },
  survival: { title: "Survival", steps: TERM_STEPS },
  mishap: {
    title: "Mishap",
    body: "Survival failed. Roll 1D for what went wrong; usually the career ends with this term.",
  },
  event: { title: "Event", body: "Roll 2D on the career's events for this term." },
  commission: {
    title: "Commission",
    body: "Roll to become an officer, or skip it. Officers rank separately.",
  },
  advancement: {
    title: "Advancement",
    body: "Roll to rise a rank. Success also gives another skill roll. A low total can end the career; a natural 12 keeps you in.",
  },
  ageing: {
    title: "Aging",
    body: "From the fourth term, roll 2D minus the terms served; a low total costs characteristics.",
  },
  "term end": {
    title: "End of the term",
    body: "Stay for another term, or leave the career and muster out.",
  },
  "muster out": {
    title: "Mustering out",
    body: "One roll per benefit you earned: on Cash (at most three in a life) or on Benefits.",
  },
  done: {
    title: "Finishing",
    body: "Your Traveller is made. Tap Done to see the finished sheet. Injuries can be paid for here first; the two group extras below matter only if you play with others.",
  },
  dead: {
    title: "Your Traveller died",
    body: "It happens in Traveller creation. Start another.",
  },
};

/** What each roll is called on its button and its dice sheet. */
export const ROLL_NAMES: Record<string, string> = {
  roll_characteristics: "Roll characteristics",
  enter_education: "Roll for entry",
  education_event: "Roll the event",
  graduate: "Roll to graduate",
  qualify: "Roll to qualify",
  draft: "Roll the draft",
  roll_parole: "Roll parole",
  early_commission: "Roll for commission",
  skill_roll: "Roll on the table",
  survival: "Roll survival",
  mishap: "Roll the mishap",
  event: "Roll the event",
  event_roll: "Roll it",
  event_check: "Roll the check",
  commission: "Roll for commission",
  advancement: "Roll to advance",
  age_roll: "Roll aging",
  ageing_crisis: "Pay for care",
  muster_roll: "Roll the benefit",
  medical_care: "Roll for medical care",
  roll_shares: "Roll ship shares",
  study_check: "Roll the study check",
};

/** How a Traveller roll reads, in our own words: the dice sheet's ⓘ, not the dice-pool rule. */
export const CHECK_RULE: Rule = {
  title: "Two dice against a target",
  body: [
    "Most rolls here are 2D: add two six-sided dice together.",
    "Add the DM the roll names (a characteristic's DM, and any DM an event gave you), then compare with the target. Meeting or beating it succeeds.",
    "Rolls on a table read the 1D or 2D total as the row to take instead.",
  ],
};

/** A task check in play (Core p56-59): the creation wording above leaves out skill and Effect,
 *  which decide nearly every roll at the table. */
export const PLAY_CHECK_RULE: Rule = {
  title: "A Traveller check",
  body: [
    "Roll 2D and add the characteristic's DM and your level in the skill. With no level in the skill at all it's DM-3; level 0 adds nothing but spares you that. Add any other DM the rules name, such as range, aiming or cover.",
    "Meet or beat the target to succeed: Average is 8+. A boon rolls three dice and keeps the best two; a bane keeps the worst two.",
    "Effect is how far over or under the target you land. 0 or more succeeds and 6 or more is exceptional; -1 just misses and -6 or worse is an exceptional failure. In a fight, Effect adds to the damage.",
  ],
};
