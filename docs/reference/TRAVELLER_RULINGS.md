# Traveller rulings: where the code reads the book a particular way

> **Status:** Living · **Last verified:** 2026-12-13 — first written from the 2026-12-12 rulebook audit; re-checked against the page images the same day (range band edges, care-bill rounding, JoaT on armor's skill penalty, Industrial's atmospheres, docking's difficulty, the capital-ship line, a good's codes by name)

The 2026-12-12 audit checked every Traveller mechanic against the *Core Rulebook* (2020
printing, errata applied). Where the book contradicts itself, leaves a gap, or where the
engine deliberately plays a rule more simply, the choice is recorded here with its page, so
the next audit can tell a ruling from a bug. Fixed bugs are not listed; only standing
choices are. The plan's own simplifications stay in `../plans/TRAVELLER_PLAN.md`.

## Character creation (p7-55)

- **Commission and advancement (p16).** "If you gain a commission, you may not roll for
  advancement in the same term" wins over the next sentence, read as "a *failed* commission
  never bars advancement". A commission gained in the term (rolled, or an event's promotion
  spent on it) ends the term's rolls: no advancement, no must-leave check, no extra skill
  roll. An event's advancement DM is for one roll ("your next Advancement roll"): the
  commission roll uses it up, whether or not the commission is gained.
  The early commission a graduate rolls before the first term (p14-15) is not "in the same
  term" and does not bar that term's advancement.
  The errata adds "Travellers can always roll for advancement, whatever the outcome of a
  commission roll" at the foot of the section, which the 2020 printing prints right under the
  bar. Read on its own it lifts the bar; the engine keeps the bar until the owner rules
  otherwise, since the printing carries both sentences.
- **Academy graduates' early commission (p15), A1.** Allowed only into the academy's own
  service. p15 repeats the university wording ("the first career chosen after university"),
  read as the academy's career, the only one it opens.
- **Ageing's mental characteristic (p47), A2.** INT and EDU only. p8 lists SOC among the
  mental characteristics, but ageing is the body and mind wearing out, not standing.
- **Previous-career DM (p16, p18), A3.** DM-1 per *distinct* career entered, not counting the
  one applied to. A return to an earlier career, or a new assignment of Agent, Citizen,
  Entertainer or Merchant (p18 "considered to be new careers"), takes no DM for the earlier
  stint in that same career.
- **Academy auto-entry after a failed graduation (p15), A4.** "Did not roll 2-" is read as the
  natural roll, as the book's other "roll 2" bars are.
- **SOC above 15 (p45), A5.** Every SOC gain past 15 becomes ship shares, from events and rank
  bonuses as well as the Characteristic Increase benefit the rule is written under.
- **Worded entry DMs (p14-15, p22, p30, p34).** The engine decides those whose words name the
  term ("in Term Two"), the age ("aged 30 or more", read at the start of the term) or a
  characteristic ("SOC 9+"); the player can no longer name them. Any other worded DM is still
  named by the player.
- **Education event 11, the war (p15).** The escape roll (SOC 9+, written last) is offered
  first, since it decides the rest. The draft rolls the event's own 1D list (Army, Marine,
  Navy), not the Draft table, and is not the once-in-a-life Draft (p18): the errata lets it
  draft a Traveller more than once.
- **Next career during education (p15 errata).** Any event that sends a student to a career
  next term (the draft, Drifter, a Prisoner sentence) ends the course without graduation:
  the errata's "if drafted, enter the new career next term, but do not graduate" is read for
  every such event.
- **Rank 0 bonus (p17, p22, p30, p54).** Granted at the end of basic training in every new
  career that has one (the career's rank-0 bonus skill at level 1), after training's level 0,
  so it raises that skill to 1. A Prisoner's new assignment within the career does not grant
  it again.
- **"Lose all Benefit rolls" (p33, p41, p55).** Takes every roll of that career, the rank's
  extra rolls included.
- **Prisoner gang DM (p55).** "DM+1 to all Survival rolls in this career" is kept on the
  career and never spent; it is the only lasting DM an event gives.
- **Parole Threshold (p53, p55).** Never above 12 and never below 0; at 0 any advancement total
  beats it. A re-roll takes 1D+4 again.
- **Repeated benefit items (p45-46).** TAS Membership gives two ship shares; Ship's Boat gives
  Pilot (small craft); Personal Vehicle gives Drive or Flyer; Scout Ship is re-rolled (the
  benefit roll is not spent); a repeated Free Trader, Lab Ship or Yacht is noted as a further
  25% of its mortgage paid. Not built: Armour's trade-in for one up to Cr25000, and Scientific
  Equipment's Electronics or Science level (the pack gives neither entry `repeat_skills`, so a
  repeat is a second piece of gear); the Far Trader and Safari Ship alternatives.
- **Ship-benefit pensions (p46), not built.** The Cr25000 a year per ship rolled for a
  Traveller who does not keep it, and Cr1000 a year for unused ship shares, are decided by
  the group at the table, so the engine records neither.
- **Survival chance (p16).** The odds shown for survival never pass 97% (35 in 36): a natural
  2 always fails.
- **Psionics and anagathics.** Psionics is off, so education event 2 and Unusual Event 1 are
  inert; anagathics during creation (p47) are not built. Both are the plan's simplifications.



## Skills, tasks, training and healing (p56-69, p78, p108)

- **Vacc Suit and armor skill (p94 over p69).** p94 makes armor that needs a skill DM-1 per
  missing level; p69's Vacc Suit entry says DM-2. The engine follows p94, the armor rule.
  With no skill at all p94 gives "the usual" unskilled DM-3, so Jack-of-all-Trades cuts it as
  it cuts any unskilled penalty (p66).
- **Medical care has no Medic check (p78 over p67, p99).** p78 gives care as a daily formula
  (3 + END DM + the doctor's Medic) with no roll, though p67 lists a Long-term Care check and
  p78-79 and p99 speak of care "checks". The formula is played, so the implant TL DM applies
  to surgery only.
- **Failed surgery costs 3 + the size of the failure (p78).** "3+ the Effect" read literally
  with a negative Effect would make a worse failure cost less.
- **First aid once per injury (p78).** The book gives no limit; the engine allows one first
  aid until new damage. Its "within one minute of the injury" is the referee's call in the
  story; the engine does not time it.
- **Medical bills (p108).** Care's "about Cr100 per month per TL" is charged by the day
  (a thirtieth a day, rounded down as p5 rounds every division). A bill the patient cannot cover takes what they have and is reported as
  owed, rather than refusing treatment. The crew's own sickbay never bills.
- **A skill check always has a characteristic (p57).** p57 allows a skill on its own
  (carousing at a party); the tools always take one, the closest fit.
- **Ageing in play is not rolled (p47).** The book has a long campaign roll ageing every four
  years. Nothing at the table rolls it: the clock moves at most about three months a call and
  there is no hook on a Traveller's age passing a term boundary. Anagathics in play (p109,
  p223) are deferred with it.
- **Training drops a course on switching skills (p52).** The book never says progress is lost
  or that only one skill is studied; the engine keeps one course, and starting another drops
  its weeks and won periods.
- **Profession 0 (p68).** A Profession specialty gives no other at level 0; Profession 0
  itself, held as the general skill, lets any Profession be checked at 0.
- **Timeframe die is the engine's.** When a hasted or timed check is the owner's, he picks
  the check's dice; the 1D for the time taken is rolled by the engine.



## Personal combat, armor and gear (p70-75, p91-128)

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
- Range bands (p73) keep the book's "less than": a target at exactly twice the weapon's Range
  is at Extreme range, and one at exactly four times is out of range.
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

- **D66 DMs move the first die only** (p145, p5): every D66 table's DMs, space encounters and a
  pack's D66 reaction table alike, are added to the tens die before the dice are read. The only
  D66 DMs the book gives are p145's, and it says so of them; we apply the rule to every D66 table.
- **A D66 roll past every row is nothing met** (p145): Empty Space's DM-4 can take the first die
  below 0, a range the table has no rows for. That reads as no encounter, not as row 01. A 2D or
  1D table still reads its nearest row past its ends ("12+", "2-").
- **The space location DM is named by the referee** (p145): `encounter` takes it as a DM from the
  book's list (Highport +3 to Empty -4) rather than a location keyword, since the pack holds the
  numbers and the referee judges where the ship is.
- **The daily space check is the referee's to call** (p145): `daily_check` rolls the 1D and only a
  6 goes on, but the engine does not roll it by itself each day, because the book limits space
  encounters to busy regions ("outside of these regions, the chance of an encounter is
  negligible").
- **Encounter cadence is guidance, not a timer** (p86, p145): the `encounter` and `pass_time`
  tool texts carry the six-hour average and the daily space check. `pass_time` does not trigger a
  roll, since scripted scenes and quiet stretches are the referee's judgment.
- **Encounter Distance is rolled on request** (p79, p146): `encounter` rolls the p79 table when
  asked, with the referee's terrain and Recon DMs. In space the tool points to p146's Electronics
  (sensors) check instead, the more specific rule, and leaves p79's "In Space DM+4" to the
  referee.
- **"Roll on the ... table" rows are followed up to three links deep** (p88): a row naming another
  rollable table rolls it, and a table already in the chain is never rolled twice.
- **No roll settles how a person reacts** (p85-86): the book gives a Fight or Flight table for
  animals only. Without a pack reaction table, `reaction` says it is the referee's call, with a
  social check when a Traveller tries to sway the person.
- **The quick-generation tables are found by the book's headings** (p86-88): in a pack that marks
  no `use: generator`, the tables named Allies and Enemies, Character Quirks, Random Opposition,
  Random Patrons, Random Mission and Random Targets are rollable through `encounter`.



## Jump, travel, ship running costs and trade (p142-153, p206-228)

- **Trade codes (p228).** De, Lo, Lt, Ni and Wa use the 2022 update's thresholds (De Atm 2-9 Hyd
  0; Lo Pop 1-3; Lt Pop 1+ TL5-; Ni Pop 4-6; Wa Atm 3-9 or D+ Hyd A), not the 2020 printing's
  table, which read literally makes an empty world Lo, Lt and Ni. Every other code is p228's as
  printed (Industrial is Atm 0-2, 4, 7 or 9, Pop 9+). A book's printed codes still override the
  derived ones (`world codes`). A good's availability and DMs may name codes as p212-213 do
  ("High Tech", "Non-Industrial"); they are read as the codes those names stand for.
- **The jump's chained plot (p148).** "Modified by the Effect of the original Astrogation check"
  is read through p60's Task Chain table, since p148 calls the plot and the firing a task chain:
  a plot at Effect 1-5 gives the engineer DM+1, 6+ DM+2, 0 nothing.
- **Repeat searches (p210-211).** Supplier and buyer searches may be repeated, each at DM-1 per
  earlier search for one on that world in the last 28 days, failed ones included; supplier and
  buyer searches count separately. The starport's supplier DM (A +6, B +4, C +2) also applies to a
  buyer search ("the same rules apply"). A new search is a new supplier, so the p211 month's
  refusal of a turned-down supplier needs no record. Passenger and freight traffic keeps its
  one look per route per week: the book gives no repeat rule, and a re-look would re-roll the
  same week's traffic.
- **Locally illegal goods (p211, p224).** The law table bans only weapons and armor, so only a
  weapons good gets the law-level Sale DM, banned at the Military weapons row's level (p211's
  own example reads "any weapons" against it). Other goods' local bans are the referee's.
- **Passenger berthing (p149, p206).** A middle passenger's 100 kg and a basic or low one's 10 kg
  of baggage are not reserved in the hold; only the high passenger's whole ton is. Basic
  passengers fill staterooms left after high and middle ones, four to a room, before bunking in
  the hold. Steward levels add up across the crew; a hired hand with no level given counts as
  level 1. Working passage is not offered.
- **Fuel (p147, p226).** Unrefined tons are tracked and burned first, so the jump that burns them
  takes the DM-2. Fuel scoops and fuel processors are not on the ship sheet: skimming and water
  are allowed to any ship, and skimmed fuel stays unrefined. Free fuel from the `ship` tool
  counts as refined.
- **Berthing (p226).** The fee is rolled the first time the ship pays it at a world and kept on
  the world card while its UWP stands; the referee charges it (`upkeep berth`) on each landing.
- **Poor Maintenance (p145).** Paying a month's maintenance doesn't clear earlier skipped months;
  `upkeep maintain` pays them all and ends the rolls and the jump DM. Results land as the nearest
  critical the sheet keeps: Drive Damaged is M-drive Severity 1 plus Thrust -1 (its DM-1 stands
  for the book's Pilot bane) or J-drive Severity 2 (disabled); Weapon Faulty a bane on one gun;
  Power Plant is a power plant Severity 1 critical whose Power cut is the book's quarter (not
  the fight table's tenth; a fight's worse plant critical stands in its place), plus its 1D
  hull damage; the crew's rads are told to the referee.
- **Local broker (p210-211).** Modelled as the broker who negotiates the price: Broker 1D-2
  (floored at 0) replaces the trader's Broker DM, with DM+1 per 5% of the deal (10% black
  market), capped at +4, and the cut is paid at buy or sell. With no cut the broker's flat fee is
  the referee's. The local guide who helps find a supplier is not modelled.
- **Late freight (p208).** The referee says a delivery is late (`cargo deliver late`); no due
  date is tracked. The 1D+4 x 10% cut applies to freight lots, not to mail.
- **Left out.** The low passage revival Medic check (p149) stays the referee's; ship shares and
  ship-benefit mortgage reductions (p142-143) don't reduce the setting's `payment`; a black
  market supplier also has the legal goods (p211 lists only the illegal ones); the p207 5- and
  6-parsec fares are paid as printed despite the misprint.
- **Broker unskilled (p211).** An unskilled trader adds DM-3 (or Jack-of-all-Trades) to the price
  roll, the book's general unskilled rule, since p211 says only "+the Traveller's Broker skill".
- **Traffic DMs (p207-208).** Passenger and freight DMs read the world the ship is at, not the
  destination; the book does not say which.



## Space combat (p154-163)

- Critical effects on one hit (p158 "All effects are cumulative"): a critical's one-off effects
  (Thrust lost, armor lost, a weapon hit, hull damage, injuries, the hull's own Severity rising)
  are those of the row its new Severity reaches, so a direct Severity 4 M-drive hit costs 1
  Thrust and stepping 2→3→4 over three hits costs 3. "Cumulative" is read as effects adding up
  across hits, not as every row below the one reached landing at once. Lasting effects (pilot,
  sensor and computer DMs, sensor reach, the plant's output) read the Severity the location
  stands at now.
- Power plant output (p159 "Power reduced by 10% / 10% / 50% / to 0"): read as cumulative cuts
  of the plant's starting output, so 90% at Severity 1, 80% at 2, 30% at 3 and nothing from 4.
  It is a lasting effect, so it reads the Severity the plant stands at, even after a single
  direct hit (a direct Severity 3 hit leaves 30% while costing only 1 Thrust, per the bullet
  above). "50%" is taken as 50% of the starting output, not of what was left (which would leave
  40%).
- Power order (p143-144): the book gives no order for feeding a short plant and leaves it to the
  crew to shut systems down. The engine feeds basic systems first, then every weapon still
  online, then Thrust. A crew that would rather keep Thrust than guns takes weapons offline
  (Offline System, p160, an Engineer (power) check that takes effect next round).
- Jumping out on a short plant (p144): a jump needs basic systems, every weapon still online and
  the J-drive's draw (10% of tonnage per jump number). The M-drive draws nothing for it, since
  p144 lets it be "throttled back or shut off altogether" with no check.
- Sand thrown at boarders (p160) deals 8D to each of the crew's boarders with no armor taken
  off, because crew armor isn't on the seat sheets (the same rule as other damage that isn't
  from an attack roll). The referee's boarders are a party the engine doesn't track, so the
  referee applies the roll to them.
- Repair System (p161) is an "Engineer check" with no specialty named. The engine takes the
  Traveller's best Engineer specialty, on the better of INT and EDU. The cumulative DM+1 is kept
  per ship and location, not per Traveller, so a second engineer who takes over the same
  critical carries on the count. Only one try a round on each location.
- What a jury-rig can't mend (p161: "Hull damage and destroyed equipment and weapons"): the hull
  location, armor lost (taken as plating destroyed), cargo destroyed, a jump drive at Severity
  3+, a fuel tank at Severity 4+, a computer at Severity 6, and a destroyed weapon. Everything
  else comes back: Thrust lost, a disabled or baned weapon, the pilot, sensor and computer DMs,
  sensor reach, a fuel leak, the plant's power, and a disabled jump drive (Severity 2), which
  then lets the ship jump out.
- Jury-rig duration (p161, 1D hours): rolled when it takes and counted as ten six-minute rounds
  an hour. When the fight ends, the hours it has left go on the ship sheet as the game-clock
  time it gives out (the fight's rounds don't move the clock), so a jury-rigged jump drive can
  still jump, and a later fight takes the jury-rig back, until then. The `ship` tool's repair
  mends the critical and drops the jury-rig. A new game reads the ship without it.
- A weapon critical in a double or triple turret hits the whole turret entry (bane, disabled or
  destroyed), not one weapon in it. The book's Weapon row says "random weapon" (p159).
- Mixed turrets (p158: different weapons in one turret, only one type fires a round) are not
  modelled. A turret entry is one weapon type with a count of 2 or 3. A multi-rack missile
  turret launches one missile from each rack (up to what is left) from the turret's single
  magazine of 12.
- Pursuit (p156): range is one count per ship pair. Each round's Thrust both ways nets from where
  the pair stood at the start of the round, so initiative order doesn't change the result. A ship
  that opens past Distant can still be held by a pursuer later in that round's order, so the
  salvos aimed at it stay in flight until the round ends with it still out.
- Evasive action (p160) uses only Thrust held with `evade`, not unspent Thrust left after
  movement. The referee and the players say how much they hold. (Audit F9, kept.)
- Damage scale between ground and spacecraft weapons (p157: ×10, ÷10, DM+2/-2) is not
  modelled. Ship weapons hit only ships, and personal weapons only people. (Audit F15, left out.)
- A missile salvo hit at Effect 0 deals its damage once (p162, "multiplied by the Effect").
  (Audit F5 note: the jury-rig duration is now modelled; see above.)
- A negative Tactics (naval) Effect lowers initiative (p155 is silent; Leadership on p160 says
  "even if it is negative"). The captain's check adds INT's DM. A referee ship rolls one only
  when its `tactics` DM is given.
- Jamming a salvo aimed at another ship (p161-162, "another ship within Close range"): range is
  kept only from the crew's ship, so the engine allows it only for two of the referee's ships
  that are both Adjacent to the crew's ship (within 2 km of each other). The crew's side has only
  one ship.
- Critical re-roll for a location the ship lacks (p158): weapons when it has none; the jump drive
  when the sheet (or the referee's ship) gives `jump: 0`; cargo when the crew's sheet gives
  `cargo: 0`. When the jump rating isn't known, the j-drive counts as present.
- Big ships at Close (p162): DM-6 lands on every attack by a ship of 100 tons or more at Close or
  Adjacent, whether or not a dogfight was rolled. The winner's DM+2 and the loser's DM-2 still
  need a dogfight roll.
- Docking (p156, p143): p156's combat docking asks only for "a successful Pilot check"; the
  engine uses p143's Routine (6+) docking check, for the willing dock and for both sides of an
  opposed one.
- Small craft and capital ships (p142): under 100 tons flies on Pilot (small craft), more than
  5,000 tons on Pilot (capital ships); a 5,000-ton hull is still a spacecraft.
- Duties (p154, p161): a Traveller acts only from their station (a pilot may fire a fixed mount,
  and anyone with Gunner may reload). Reassignment refuses any action by that Traveller for the
  rest of the round, but does not check what they already did earlier in it.
- Surprise (p155): the referee marks a surprised ship (`surprised` on a ship, or on `our_ship`).
  It takes no maneuver, attack, reaction or action in round 1, and puts up no sand by itself.



## Rules text shown to the referee and the player

- **How often the referee calls checks** (p56, p58). The referee prompt gives the book's rule
  (most actions need no check; call one for danger, a hard or hazardous task, time pressure, or
  an outcome that matters) and keeps the owner's pacing from the actual-play games he watches:
  in a tense scene about one check for every two or three moves. Both stand; the book's
  conditions decide whether a moment gets a check.
- **Circumstances are a boon or bane, never a referee's DM** (p59, p61). The referee is told to
  add a DM only where a rule names one, and an NPC's memory of the crew becomes a boon or a bane
  on social checks against them, not a numeric DM.
- **Dogfight rounds are narrated as six seconds, but the engine keeps one round sequence**
  (p162). At Close or Adjacent range the referee narrates six-second rounds, while the engine
  still runs the space fight's maneuver, attack and actions steps each round, which p162 says
  dogfights do not use. The clock does not advance per space round, so no game time is lost.
- **Encounter cadence is the referee's guidance, not an engine gate** (p86, p145). The prompt
  states the book's rhythm (planetside about every six hours; in space a daily 1D, a 6 brings
  one, only where ships gather). Nothing prompts the check from `pass_time`.
- **Ask the referee answers from a summary, not the book** (p56-79). The Traveller ask prompt
  carries checks, Effect, boon and bane, task chains, the round and damage; for anything else
  it says it is unsure and leaves the exact rule to the referee's lookup in play, since the ask
  call has no rules-lookup tool.
