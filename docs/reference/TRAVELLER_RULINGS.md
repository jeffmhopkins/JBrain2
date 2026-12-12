# Traveller rulings: where the code reads the book a particular way

> **Status:** Living · **Last verified:** 2026-12-12 — first written from the 2026-12-12 rulebook audit

The 2026-12-12 audit checked every Traveller mechanic against the *Core Rulebook* (2020
printing, errata applied). Where the book contradicts itself, leaves a gap, or where the
engine deliberately plays a rule more simply, the choice is recorded here with its page, so
the next audit can tell a ruling from a bug. Fixed bugs are not listed; only standing
choices are. The plan's own simplifications stay in `../plans/TRAVELLER_PLAN.md`.

## Character creation (p7-55)

<!-- creation: rulings go here -->

None recorded yet.



## Skills, tasks, training and healing (p56-69, p78, p108)

<!-- checks: rulings go here -->

None recorded yet.



## Personal combat, armor and gear (p70-75, p91-128)

<!-- combat: rulings go here -->

- Stun (p75): a target taken to END 0 can do nothing through the round of the hit and the next
  N whole rounds, N being the damage past END; `next_round` lifts it. The book does not say
  whether the round of the hit counts.
- An animal has no END, so a Stun weapon is refused against one (p75, p80); the referee runs
  it as Hits damage or as the animal driven off.
- Worn armor is what the `gear` tool marked worn, not everything carried: one suit counts, plus
  any suit made to go over another (Reflec, p95). An NPC's armor stays one number the referee
  overrides for a laser.
- Ablat losing a point of armor per laser hit (p94) and Reflec's Bane on Stealth (p95) are not
  tracked; the referee applies them.
- The armor-skill penalty (p94) is the worst one among the suits worn, on every check the
  Traveller makes in them, attacks included.
- Laser sight is +1 only while aiming, as p71's table has it; p128's "DM+1 under 50 meters"
  contradicts it.
- Diving for cover (p73): it replaces the cover DM rather than adding to it, and its armor is
  the named cover's (the best cover counts). "Forgo his next actions" is the rest of the round
  if the diver had not acted, else the whole next round. A Blast's one roll takes the main
  target's dive DM; others caught in it get only their own dive's armor.
- A Blast's damage uses the main target's choice of STR or DEX; the others caught take STR.
- Tactics (p70) is an Average Tactics (military) check with INT, rolled on the engine's dice
  like initiative, and holds for the whole fight (the ambush DM is first round only).
- An NPC's wound DM (p74 errata) is the change in the DM of the attack's characteristic (DEX
  by default) since unhurt; an animal's attack does not change with its Hits.
- A grapple (p75) is an `opposed_check` of Melee (unarmed); `apply_damage grapple_effect` then
  deals 2 plus the winner's Effect, ignoring armor.
- Reactions cost DM-1 on the next single action, not the next set of actions (p72), as the
  plan already records.
- Full auto fires every attack at one target, and ammunition is not tracked (p75).
- Encumbrance (p92) is not tracked: the book allows a "reasonable" load without counting it.
- Law Level (World chapter) is not enforced in the shop: the pack's gear carries no law
  category, so what a world forbids is the referee's call in the story.
- A sale through `gear` and through the shop both halve the whole sale's price, rounded down
  (p91 gives no rounding).
- Hazard damage (encounters audit): the referee names the dice (a fall's count is 1D per two
  meters, less the Athletics Effect in meters, p76), and the engine rolls them; armor counts in
  `apply_damage` only when the referee gives it.
- Radiation (p77): a dose is given after armor's Rad value (p94); the engine rolls the
  immediate damage by the dose's band and takes END for good as the lifetime total passes each
  band. Nausea (51-150 rads in one dose) is reported, and its DM-1 is the referee's to add
  until treatment. Only the crew's rads are kept.
- Animals (p80): an animal's Hits heal 1D a day of rest, a Traveller's natural rate with no
  END DM, since the book gives none. "Driven off" is shown, not enforced (the book makes it the
  referee's option). The Fight or Flight roll and the Large, Small and Metabolism traits are
  not modeled.
- Battle dress's STR and DEX +4 (p96), shields and rapiers on a parry (p117), and "only
  pistols in close combat" (p73) are left to the referee's `dms`.



## Encounters and dangers (p76-90, p145)

<!-- encounters: rulings go here -->

None recorded yet.



## Jump, travel, ship running costs and trade (p142-153, p206-228)

<!-- travel: rulings go here -->

None recorded yet.



## Space combat (p154-163)

<!-- space: rulings go here -->

None recorded yet.



## Rules text shown to the referee and the player

<!-- text: rulings go here -->

None recorded yet.
