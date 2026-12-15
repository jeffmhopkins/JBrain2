# Traveller: the owner plays a published campaign by its own rules

> **Status:** In progress · **Last verified:** 2026-12-15 · rulebook audit applied (rulings in `../reference/TRAVELLER_RULINGS.md`) · **Waves:** T0✅ T1✅ T2✅ T3✅ T4✅ T5✅ T6◐(rules pack, Death Station and Singularity packs loaded)

The owner bought Mongoose's *Singularity* campaign (a sourcebook and three acts) and the
*Traveller Core Rulebook* (2020 printing, with the 2022 update's errata) on 2026-12-09, and wants to **play it as written**:
"How it's intended with its rule set and character generation and all that. Not a bastardized
shortened version." He wants to be able to say he plays Traveller and understands it. So this
is not a conversion onto the dice-pool game of `SCIFI_RPG_PLAN.md`. It is a second ruleset
beside that one, on the same table, seats, personas, campaigns and PWA.

His other requirements (all 2026-12-09):

- **The game teaches itself.** Character creation and play explain each step and each term
  in short info boxes, "on everything as we do things".
- **Hard science fiction, in Traveller's own terms.** The narration stays plain and
  physical (the R3 tuning he liked). Every piece of technology, place or term the GM names
  must come from the books and mean what the books say: no invented science, no buzzwords.
  Jump drives, gravitics and the rest work exactly as the rulebook bounds them.
- **No spoilers.** He is a player. Nothing he sees, in the PWA or in any thread, may show
  adventure content before play reaches it.

## 1. What stays private

The books are paid, copyrighted material for the owner's own use. **No book text, table or
extracted content is ever committed here.** That covers careers, skill descriptions, equipment
and ship lists, and the campaign's plot. The repo gets code that runs a ruleset and a campaign
from data. The data lives only on the owner's box, loaded through the private-pack path
(`campaign.SettingLibrary`, the debug routes), and in the owner's private `rpg-sources` repo
beside his PDFs. Tests use small invented fixtures.

The mechanics themselves (2D plus modifiers against a target, the characteristic modifier
bands, how Effect is read) are game rules, not text, and live in code so that code owns every
number, as the R1 engine does. Where the rulebook's wording is needed to apply a rule (a
career's event table, an item's traits), it comes from the private pack.

## 2. Three private packs

| Pack | Holds | Who reads it |
|---|---|---|
| **Rules pack** (`traveller_core`) | Careers, assignments and their tables; the skill list with specialties; pre-career education; equipment, weapons, armor; vehicles and common spacecraft; trade tables; and the **glossary**: a short explanation in our own words for each term and rule, with its page. | The engine, the GM, the owner's *Ask*, and the info boxes. Rules are not spoilers. |
| **Book corpus** | The books' text, split by section, page-tagged, searchable. The core rulebook is one corpus and each campaign book another. | The GM through lookup tools. The rulebook corpus also answers the owner's rules questions. Campaign corpora are GM-only: never the table, the owner's *Ask*, a seat or a guest. |
| **Campaign packs** (`death_station`, `singularity`) | Each adventure as a setting pack (#2056): chapters as hooks and plots in play order, each with its hidden notes, its book sections and its recurring cast; the starting ship and world data. | The GM, chapter by chapter (#2056's per-plot secrets). The table sees only what play reveals. |

**Play order (owner, 2026-12-09).** The group's first adventure is Mongoose's *Death Station*, a
short standalone, before *Singularity* Act 1. Its pack loads on its own as `death_station` for a
one-off, and the `singularity` pack opens with the same adventure as its first starter hook, so
one campaign runs from the first session through the finale with the same Travellers.

A pack directory (its files and a `pack.json` naming them) goes onto the box with
`scripts/debug-connect.sh rpg-pack <dir>`, which loads rules packs, then books, then settings.

The corpus is a new owner-only table, `app.rpg_book_sections (book, section, pages, text,
tsv)`, with Postgres full-text search, an RLS isolation test, and a per-book visibility of
`rules` (players may read) or `gm`. It goes in through the debug API as owner data, never
from a request a guest can reach.

## 3. The engine (`rpg/traveller/`)

Pure Python with no model, as `rpg/engine.py` is, with the same rule: **the model never rolls,
and narration never changes state.** It is checked line by line against the rulebook before
each wave merges, and every rule cites its page in a comment, never the rulebook's wording.

- **Characteristics:** STR, DEX, END, INT, EDU and SOC, with their modifier bands, the human
  maximum, damage and recovery, and the UPP string.
- **Skills:** levels, specialties, level 0, the unskilled penalty and Jack-of-all-Trades.
- **Checks:** 2D plus a characteristic DM, the skill level and other DMs, against the
  difficulty ladder. Also Effect and what it means, boon and bane, timeframes, task chains,
  and opposed checks.
- **Combat:** initiative, rounds and actions, ranges, attacks and damage, armor, the order
  damage is applied in, unconsciousness and death, and healing (first aid, surgery, natural
  recovery).
- **Time and money:** aging, credits, debts and pensions.
- **Dice:** the engine's seeded RNG for persona seats and NPCs. The owner picks his own dice
  as he does now (`engine.HiddenRoll`, one board per die), so his rolls are his and stay fair.

**T1 as built** (`dice.py`, `characteristics.py`, `skills.py`, `checks.py`, `combat.py`,
`healing.py`, `aging.py`). Places where the book leaves room, and the reading taken:

- A failed surgery costs "3 + the Effect" (p78). Read as 3 plus the size of the failure, since
  adding a negative Effect would make a worse failure hurt less. The referee says where the
  lost points go, among the physical characteristics.
- A patient who needs surgery and rests with a negative END DM gets worse (p79). The loss
  goes to the most hurt characteristic that still has points.
- Jack-of-all-Trades above 3 gives nothing further (p66); it never turns into a bonus.
- Where healing is "divided evenly" (medical care), and where the book does not say (natural
  healing), points go round the damaged characteristics a point at a time, most hurt first.
  First aid's split is the player's.
- Stun damage is tracked apart from wounds: it lowers END and its DM, but healing does not
  count it, and `recover_stun` clears it after an hour's rest (p75).

Every roll's record shows its parts (dice, each DM with its source, the total, the target,
the Effect), and the PWA renders each part with an info box.

## 4. Character creation, the whole lifepath

A state machine over the rules pack, one step per screen, played as the rulebook asks: as a
group, at the table, with the personas creating beside the owner.

1. Roll characteristics and assign them. Then pick background skills.
2. Optionally, pre-career education (university or military academy): entry, skills, events
   and graduation.
3. Career terms. Each term covers qualification (or the draft, or the drifter career),
   assignment, basic training, the skill table choice, survival, mishap (then the event, if
   still in the career, p16) or event, commission and advancement, rank bonuses, and aging from the term that calls for it. Then the choice
   to continue.
4. Mustering out: benefits and cash, pensions, medical debt.
5. The Connections Rule between seats, then the group's skill package.

Every roll goes through §3. The owner sees why it is rolled, its target and what each result
means before he rolls. The result is a roster character with `ruleset: traveller`, kept and
reused across games as R1's characters are.

**T2 engine as built** (`careers.py`, `lifepath.py`). `careers.py` types the rules pack's
careers, education and dice tables, and reads its table entries ("Pilot 1 or Gunner 1",
"+1 DEX", "SOC +1 and EDU +1", "2D Ship Shares") into effects. `lifepath.py` is the state
machine: one method per thing a player does, refusing anything out of turn, logging every roll
with its parts. What a career event says only in words, the player applies with `adjust`, each
change logged against the event, as on a paper sheet. Readings taken where the book leaves room:

- Advancement ends a career when the roll's total (not the natural roll) is no more than the
  terms served in it. A natural 12 keeps the Traveller in, an event's automatic promotion
  skips the roll, and rank 6 is the top: success there still earns the extra skill roll.
- A term cut short by a mishap counts as a full term served; only its benefit roll is lost.
- A pension is earned for each career of five or more terms, and pensions add up.
- A graduate who fails the early commission may still try the first term's commission.
- Advancement is rolled after a commission roll whatever its outcome, a commission gained
  included (the errata's p16 line). The early commission before a first term does not bar that
  term's advancement either.
- University's level-0 skill names its specialty when chosen, since graduating raises it to 1.
- Gambler at any level, 0 included, gives the cash DM.
- A roll on "X or Y" uses whichever the player names; unnamed, it takes the better DM.
- Basic training gives every skill named in an entry at 0, so "Drive or Flyer" trains both.
- Medical bills (p50) list no cover for Prisoner or Psion, so those pay in full.
- A career's first term trains in place of the skill roll: the p10 flowchart sends a first
  term to basic training and "otherwise" to a skill table, so the term's one roll is spent on
  training. Advancement's extra roll still comes on top.
- Changing assignment in a career that does not allow it within means leaving and qualifying
  again; the career just left by choice may be re-entered at once only in a different
  assignment.
- A specialty named for an option goes to the skill in it that takes specialties.
- A group takes its skills from one package, and each entry goes to one Traveller, so a
  lifepath takes an entry once. Taking turns across the group is the creation screen's job.
- A later career's basic training in an "A or B" entry trains the one picked; the first
  career trains every skill named.
- A career left by a mishap or a failed advancement cannot be re-entered the next term, in any
  assignment.
- An event that names the Traveller's current career as the next one keeps them in it for
  another term.
- Bad dice, an unknown specialty or a missing argument change nothing: event DMs, pending
  choices and rolls stay as they were, so the step can be retried.
- A rules pack whose events or tables name a career or table it does not have is refused at
  load.

Not in this wave: anagathics, alien Travellers, and psionics (an optional rule, off). A campaign
pack may bring its own skill package beside the book's.

**T2 API as built** (`creation.py`, `api/rpg_traveller_creation.py`; routes in
`../reference/TRAVELLER_RULES_PACK.md`). A Traveller in the making is a roster row with
`ruleset: traveller`; its sheet holds the pack id and the lifepath JSON, so creation stops and
resumes between visits. Every roll is the owner's hidden-board picks or the box's own RNG,
never a client's number. A picked roll is bound to its step and arguments before any die
shows and runs on the last pick, so dice cannot be moved to another choice once seen. The
screens are T4.

**Guided creation (T4, 2026-12-09).** The owner played the wizard cold and was guessing, so it
was rebuilt to ask one thing at a time and checked by two newcomer playtests (an agent that
knew nothing of Traveller, driving the real screens):

- Every term opens a tracker (join, train, survive, event, promote, age, next) with the term,
  age, career and rank. Each screen holds one question: career or study, which career (with
  the chance to get in), which assignment (chance to survive and be promoted), then the one
  roll. A failed application asks draft or Drifter; a finished career asks another career or
  finish; the term's end asks stay or leave, and staying starts the next term.
- After every step a "What just happened" card says the roll in words: the dice, each DM by
  name (an unskilled DM says so), the target and the result; what was gained; why a career
  ended.
- An event the pack left in words is read sentence by sentence (`hints.py`) into ready
  actions: checks (with this Traveller's chance for each skill or characteristic), skill
  gains and raises (a specialty picked from the pack's list), associates, DMs, benefit
  rolls, characteristic and Parole Threshold changes, table rolls (the career's own mishaps
  included), leaving and the next term's career. A sentence after a check carries which
  result it follows, and the screen passes over the other's. The words the pack typed in part
  are read too, less what was typed (`untyped` on the held event, with what it `covered`), so
  nothing is applied twice and nothing is lost. An injury row offers
  its losses as injuries, and "by 1D" rolls once the characteristic is named
  (`injury_roll`). Nothing in creation is typed by hand except the optional connection's
  other Traveller.
- Mustering out asks Benefit or Cash for each roll; a skill roll shows each table's six
  results before the pick.

## 5. Play

- **Ruleset on the setting.** A pack with `ruleset: traveller` gets the Traveller engine, sheet,
  GM prompt and tools. The dice-pool games keep theirs.
- **The referee.** Vesper keeps its voice but plays the role the rulebook calls the Referee:
  its own `referee.prompt`, with the hard-SF rules of R3 and a **term bound**. A
  technology or term it names must be in the rules glossary or the campaign's own pages. A
  narration naming one that is in neither is flagged in the run log for the owner, and the
  prompt says so.
- **Referee tools.** `call_for_check` (skill, characteristic, difficulty, DMs, boon or bane,
  chain, tasks done at once, timeframe and haste, why),
  `opposed_check`, the combat tools (start, act, attack, apply damage, end), `heal`,
  `pass_time`, `credits`, the NPC roster tools, and two lookups: `look_up_rules` and
  `read_book` (this chapter's sections, by name, under a size cap). Clocks are a Forged in the
  Dark rule, not a Traveller one, so a Traveller game has none.
- **The chapter in play.** The brief carries the chapter's hidden notes and its section list.
  The referee reads the section for the scene at hand rather than holding the whole book.
- **Ask the referee.** It answers rules questions from the rulebook corpus with page
  references. A Traveller game's ask uses its own prompt (`rpg/traveller_ask.prompt`, tuned
  live as `traveller_ask`), never the dice-pool game's `ask.prompt`. It answers world questions from what the table has seen, never from the
  campaign's pages.

**T3 as built** (`rpg/traveller/play.py`, `rpg/traveller/referee.py`, `rpg/referee.prompt`,
`rpg/traveller_player.prompt`, the referee's tools in `rpg/tools/`). A campaign on a Traveller
setting is created (it needs a starter hook, the adventure's opening), enrolls finished Travellers
made on the setting's rules pack, and its games run on `TravellerTable`, the dice-pool `Table`
with Traveller's rules in place of Forged in the Dark's: shared transcript, seats, scenes,
spotlight and owner moves; no clocks, no downtime, no advances. The referee (Vesper's voice on
`referee.prompt`, tunable live as `referee`) has `call_for_check`, `start_combat`, `attack`,
`apply_damage`, `next_round`, `end_combat`, `heal`, `credits`, `pass_time`, `look_up_rules`,
`read_book` and the shared scene, NPC and note tools. A check names its skill and
characteristic; the engine adds the characteristic DM as it stands (damage lowers it), the
skill's level or the unskilled DM, and the referee's own DMs (at most four), each named on the
roll. A persona seat only declares (`traveller_player.prompt`, tunable as `traveller`) and the
engine rolls its checks; the owner's or a guest's check waits on their picks, two boards or three
with a boon or bane. Play changes the seat's lifepath (characteristics' damage, credits), and the
game's end writes it back to the roster, so a Traveller carries wounds and money to the next
adventure. Readings taken:

- Initiative is the engine's for everyone (2D plus the better of DEX or INT DM against 8, the
  Effect is the initiative, p70): one roll before anyone has a turn. Damage dice are the engine's
  too; the owner picks the attack's dice.
- An NPC in a fight has the six characteristics (unnamed ones 7) and one attack DM the referee
  sets: its skill and characteristic together.
- `read_book` reads only the setting's `books` (a setting naming none reads the book of its own
  id), and where the hook or plot names `sections`, only those: an Act One game cannot read Act
  Two. Text comes back fenced as `<book>`. A section name two of the setting's
  books share is refused unless the call names its `book`, so a shared "Introduction" never
  reads the wrong one. A chapter-scoped game may not name a `book`, refuses a shared name
  outright and drops search hits under a shared name, deciding "shared" by the chapter list's
  own case folding rather than the database's, so it never reaches another book's section of
  the same name. `look_up_rules` reads the glossary and `rules`
  books only; given a `section` (and a `book` when two rules books share the name) it reads that
  rulebook section whole, to the same 12,000 characters. That is the referee's way to "ask the
  rulebook": the owner asked whether Vesper should consult the rules persona, and a persona call
  would be a second model turn inside every GM turn that used it, where a section read is one
  tool round (2026-12-12).
- Each Traveller's past reaches both the referee (a *Their past* line under each crew member)
  and the Traveller's own seat: the history the owner saved, or else what the lifepath made of
  them, their careers, how each ended and what happened in them, in the tables' own words without
  the rules they set (`referee.past`). The owner's first game played an AI Traveller with no
  saved history as nothing but a soldier, and the referee introduced her by her numbers
  (2026-12-10). The referee is told not to rush (answer a player's question first, let every
  Traveller answer a new situation, never pick for a Traveller, end a scene only once it is
  settled, keep a stated price) and the seat to play a person from that past.
- A Traveller's sheet keeps a **current appearance** the owner writes and edits
  (`PUT /rpg/traveller/characters/{id}/appearance`, the `look` story field, 400 characters).
  Unlike the history it may change mid-game, as a character does; the referee reads it as *How
  they look now* under each crew member, and the Traveller's own seat on its sheet, from the
  game's next run (the owner's next move starts one) (owner, 2026-12-10).
  Beside it the referee keeps what play changed (`appearance` tool: a torn shirt, a bandage,
  soot), as `marks` on the seat's sheet: every player sees it, on the crew lists and as a
  transcript line, and the game's write-back carries it home on the sheet, where the Traveller
  sheet shows it under the appearance.
- A declared action lands before anyone else acts: the referee's spotlight on another
  Traveller, right after a player's move and before any narration, check or attack, is refused
  with "Resolve X's action first" (the runner's own fallback excepted). The owner's pistol-whip
  was handed to the AI crew member, who blocked it before the referee said a word (2026-12-10).
- Play like a real referee, measured against an actual-play Traveller series (the owner's
  reference transcripts, 2026-12-12; that GM called a check every two or three moves, across
  every skill, with group rolls and failures that move the story on). The referee prompt asks
  for the same. It says to cut between a split crew with one line and skip empty time, to let
  NPCs and the adventure's events act on their own, and never to reuse an image. In code, a
  scene framed under the title the crew is already in is refused. The table drops the model's
  own notes ("I'll read the adventure section…", "placeholder") and a long narration said twice
  in a row. Before this, the Death Station game framed the same room twice and leaked the
  model's planning to the table. Its checks were nearly all Recon and mostly came back
  "nothing".
- Task chains and help (p60), as that same GM ran them: `call_for_check` takes `chain`, and
  the engine adds the DM from the Effect of the last check the crew rolled in the scene (never
  an opposed check's other side). A crewmate helping rolls first, and then the main check
  chains from theirs. Until then the engine had the chain table and nothing called it.
  `also_doing` makes a check a step harder for each other task done at once (p59);
  `timeframe` with the player's `haste` moves the task up or down the Timeframes Table at
  DM-2 or DM+2 a step, and the engine rolls the time taken and moves the clock outside a fight
  (p60).
- Story, the way the reference tables tell it (2026-12-12). The referee prompt (v11) asks for:
  - NPCs who talk in their own manner and want something now;
  - knowledge checks that pay out in history and politics;
  - one-line cuts to crew members who are elsewhere;
  - a player's small invention about their own Traveller taken as true;
  - callbacks to earlier scenes.

  The Traveller seat prompt (v5) lets a seat say up to two lines in 40 words, talk to a
  crewmate by name and invent small things about its own Traveller. A crewmate who is spoken
  to answers before the referee goes on (see `SCIFI_RPG_PLAN.md` §4).
- A referee that calls checks like the real one (2026-12-15), after the first all-AI Death
  Station run rolled nine checks in 67 crew moves, five of them unskilled Recon, and ended
  41 of its 72 turns on an either-or choice:
  - the referee prompt (v18) lists the calls the real referee makes that are easy to miss:
    Education (or a Science, or Streetwise) to know a new name, place or piece of tech,
    Persuade or Deception before someone gives what they don't want to, a check per step of
    a theft or escape, a choice of two skills, and the skill the Traveller has;
  - `referee.pacing` adds Pacing lines to the referee's sheet outside a fight: no check in
    the crew's last four moves (`CHECK_GAP`), the last three checks all one skill or all
    unskilled, the last three turns all ending on an either-or;
  - a spotlight ask that opens by speaking to someone on the NPC roster ("Haris, the spot's
    yours") is refused; a title, a place or a nickname opens one as before;
  - the referee's note to itself about its book is cut from the narration with a short
    lead-in before it, unless the paragraph quotes someone;
  - on a Traveller table an NPC's `faction` stays on the referee's row, and someone added
    with `met` false (or, with no `met`, an empty `known` or one that is only "unmet"),
    gets no crew row until `npc_update` gives what the crew learns, their `look` kept for
    it (`npc_add` v5). The crew's view of an older campaign drops the faction and the
    unmet rows too (`_table_notes`).
- An AI crew that plays like players (2026-12-15), after the first all-AI Death Station run
  read as tactics alone (34 of 67 crew lines about guns, cover or position; no jokes):
  - an AI-played Traveller with no saved personality gets one drafted before play
    (`_give_personalities`, the creation screen's own draft) and saved to the character,
    where the owner can change it (tried once a game, all seats at once); the personality prompt (v3) writes five labeled lines:
    what they want, how they talk with a sample line, a habit, a flaw, how they treat others;
  - the seat prompt (v8) plays a beat of about 60 words: a crewmate line most turns, a
    question, an action, up to three quoted lines, offered choices taken or not;
  - session zero ends with connections (`referee.opening`): each Traveller is asked how they
    are tied to the next crewmate round the table;
  - crewmate answers come in fights too, and the quietest AI player speaks up out of
    character every few beats (see `SCIFI_RPG_PLAN.md` §4).
- Healing by the book (p78-79, 2026-12-12). `heal` takes a method and never a number of
  points: `first aid` and `surgery` roll the named medic's Medic (EDU) check, Average, as a
  roll the owner picks when the medic is his, and its Effect heals (a failed surgery costs
  the patient 3 plus the size of the failure, a point at a time off the highest of STR, DEX
  and END, the referee's choice the book leaves open). The patient may name the
  characteristics first aid restores first; the rest is shared evenly. `medical care`
  (a crew doctor's Medic, or `doctor_medic` for one outside the crew) and `rest` run day by day
  on the engine's dice, heal INT and EDU a point a day beside them, stop once nothing is left
  to heal, and move the clock by the days used; rest leaves a patient who needs surgery worse
  each day, to death. `stun` is the hour's rest. `wake` rolls an unconscious Traveller's END
  check once a minute, +1 for each failure, and moves the clock. The book's own DMs come from
  fields, not the referee's `dms`: `medikit_tl` on first aid (p109), and on surgery
  `implant_tl` ahead of `facility_tl` (p78). `billed` (a hospital, with `facility_tl`) takes
  p108's fee from the patient's credits, for surgery and for the days of care used, and names
  what is still owed. Readings: a Traveller who
  comes round is `awake` while STR or DEX is still 0 (acting at DM-3 on it), until healed off
  0, and goes under again if hurt (the referee's sheet, the seat strip and the export read
  it); first aid is once per injury, until new damage; care, rest and waking wait for a
  fight to end, and days of care or rest clear stun too.
- The rest of personal combat (p71-75, 2026-12-12, checked against the rulebook). `attack`
  carries the book's modifiers as its own fields, named on the roll by the engine: `aim` (+1 a
  Minor Action, to +6, lost on auto fire), `cover` (DM-2 against shots from a target fighting
  from cover; a target `hiding` wholly behind a named kind, not attacking, also gains its
  armor, p74), `prone` (DM-1 against shots), and the target's `reaction`: a dodge takes the
  higher of its DEX DM and Athletics (dexterity), a parry its best Melee level (any attack in
  close combat, a pistol included, p73). Each reaction costs the defender DM-1 on their next
  check or attack, read as that one action, and is charged only once its attack is accepted.
  An NPC may carry `melee` for parrying. `fire` is single, burst (adds Auto to the damage) or
  full auto (Auto attacks at the target, one after another, the owner picking each, stopping
  once it is down; a dodging target dodges each and pays for each, p72). Ammunition stays
  with the inventory. `opposed_check` runs p59's contest: the first check, then a crew
  opponent's own check or a referee's person on the engine's dice with `opponent_dm`; each
  side takes its own DMs and boon or bane; the higher Effect wins, a tie is the referee's. Healing (above) was checked against p78-79 too.
- The combat audit (p70-80, p94, 2026-12-12). `attack` also takes destructive dice (up to 3DD,
  x10 and no Effect), `stun` (END only; a target taken to END 0 is out for the rounds the
  damage went past it, cleared by `next_round`), the target's `second` (STR or DEX), `laser`,
  `bulky`, `dual`, `target_moved_m`, `smart_tl`/`target_tl`, `break_away`, `laser_sight`,
  `distance_m` with `weapon_range_m` and `scope` (the band and the 100 m rule), the `dive`
  reaction (DM-2 or DM-1 on every shot that round, the cover's armor, and the diver's next
  actions lost) and `blast` with `extra_targets` (one roll, each behind their own armor, no
  dodge). A Traveller's armor is what they wear (`gear` wear and take off; Reflec goes over
  another suit, lasers read the laser value), and a suit whose skill they lack costs DM-1 a
  missing level, DM-3 without it, on every check. `start_combat` rolls each side's Tactics
  check (`tactics`, `their_tactics`). An NPC's attack follows the DM of its wounded
  characteristic. An animal has `hits` (p80). `apply_damage` rolls `dice`, counts no armor
  unless given, can take one `characteristic` (a neurotoxin's INT), a grapple's
  `grapple_effect`, or a dose of `rads` (the lifetime total takes END for good). Rulings:
  `../reference/TRAVELLER_RULINGS.md`.
- Training between adventures (`rpg/traveller/training.py`, 2026-12-12). A finished Traveller
  studies one skill at a time in eight-week study periods; each ends with an Average (8+) EDU
  check, a won period counts, and a level takes as many won periods as the level (one for 0).
  The finished Traveller's last creation screen starts a course, counts weeks (tapped, never
  typed) and rolls the check with the owner's dice; the sheet says what is being studied. At the
  table the referee's `study` tool names the skill the player chose and the weeks truly spent
  studying, and the engine calls the period's check through `call_for_check` (the owner's picks
  or the box's dice), so the course and the new level go home with the Traveller. Naming the skill already under
  study carries on with it; weeks past a period's end are said to be uncounted; a period the
  skill limits would leave no room for is not rolled; and a study check is never a step a
  later check chains from. Readings: the
  check is the characteristic alone; choosing another skill drops the course under way;
  training keeps the lifelong 3 x (INT + EDU) limit (past it, new skills reach level 0 only)
  but not creation's level-4 cap; a specialty is named to train past 0. Checked against the
  rulebook's p52 in the owner's sources: Athletics is checked with the physical characteristic
  its specialty names (any for level 0), and Jack-of-all-Trades is never trained.
- Random encounters and NPC reactions (`rpg/traveller/encounters.py`, 2026-12-12), from the
  pack's own tables (`../reference/TRAVELLER_RULES_PACK.md` "Encounter and reaction tables").
  `encounter` rolls one on the engine's dice and keeps the result as the referee's own note,
  never on the table, so the players meet it only through the story; `reaction` rolls a
  person's reaction in the open, with the referee's DMs, as a transcript card. The rulebook
  has no NPC reaction roll (only animals have a reaction rule, p85), and the owner's pack has
  none; without one in the pack the tool tells the referee the reaction is their call, with a
  social `call_for_check` when a Traveller tries to sway the person. `encounter` applies a D66
  table's DMs to the first die, can roll the daily space check and the Encounter Distance
  table, flags must-respond rows, rolls the p86-88 quick patron and NPC tables and follows
  their "Roll on the ... table" rows.
- **Gear as a history, and the outfitting shop** (owner, 2026-12-12; `rpg/traveller/inventory.py`).
  Every item a Traveller gains, buys, sells or loses is an entry on `sheet["inventory"]` with
  when, where (creation, play, shop, or by hand on the sheet), why, and for money the cost and
  the credits left; what they carry is read from that log, and `lifepath.items` is rewritten from
  it on every change, so the sheet, the crew lines and the export read as before. Whatever
  creation adds or removes on its own is squared into the log as a creation entry. A `note`
  entry is a comment on something carried ("From Jeff, for a job well done"); what they carry
  shows the latest note, or else why it came. The referee records gear as it happens with the
  `gear` tool (a buy or sale with no cost is at the pack's list price, half back on a sale, the
  shop's own reading where the book leaves second-hand prices to the referee) and opens a
  **shopping trip** with `shop` (`state["shop"]`: the world's TL and the place): the owner then
  buys and sells for any of the crew from the game's *Shop open* chip
  (`POST /rpg/games/{id}/shop`), never above that TL, each buy a transcript line, the turn
  untouched. Between games the **outfitting shop** (the hub's *Outfitting shop*, or the
  Traveller sheet's gear card) sells the pack's priced `weapons`, `armour` and `equipment`
  (`GET /rules/{pack}/gear?tl=`), listed by section and category with TL, price, weight and the
  weapon or armor numbers, at a TL the owner picks; the sheet's gear card adds, removes and
  comments on anything by hand (`POST /rpg/traveller/characters/{id}/gear`). A seated Traveller
  changes gear only through the game; the dead only lose things. A Traveller carries at most
  100 different things and 400 in all, and a log past 200 entries is condensed (the oldest fold
  into what they left behind), so a backup always re-imports. The JSON backup carries the log;
  the Markdown sheet prints it.
- The term bound in code (`rpg/traveller/terms.py`, 2026-12-12). Each referee narration that
  reaches the table is checked against a short list of other settings' stock technology that
  Traveller does not have (warp drives, hyperspace, deflector shields, transporters, cloaking
  devices, wormholes and gates, faster-than-light radio, cryosleep and the like). Words the
  line itself uses are left off it: teleportation (a psionic talent), force fields (the black
  globe), stasis and tractor beams; so is plain English (a cloak, a riot shield, a car
  transporter). A term the rules pack's glossary names is never flagged, so a campaign may
  bring its own. Flags gather through the referee's turn into a TERM BOUND line on its next
  sheet, telling it to use the book's word, and the runner clears them once that sheet has
  shown them; each flagged narration's terms and text go into the roll log for the owner's
  audit. Checking every named term against the glossary and the campaign's pages was set
  aside: most nouns in a narration are plain words, not technology, and a glossary miss would
  flag them.

**T5 space combat as built** (`rpg/traveller/space.py` for the rules, `space_play.py` for the
table, the referee's `start_space_combat`, `manoeuvre`, `ship_attack`, `ship_action`,
`space_round` and `end_space_combat`). The crew's ship (its hull, Thrust, armor, sensors and
weapons from the ship sheet, or once from the referee's `our_ship` when the sheet lacks them)
fights the ships the referee brings, each with its own range band from the crew's ship and a few
crew numbers (pilot's skill, gunner, sensor operator and engineer DMs, and optionally its
commander's Tactics). Each Traveller stands at a station (captain, pilot, gunner on a weapon,
engineer, sensors), given by the referee or taken by best skill, and acts only from it; one
pilot and one captain; `ship_action reassign` moves a Traveller, who does nothing else that
round (p161). A ship given as `surprised` takes no actions in round 1 (p155). Initiative is 2D + the pilot's Pilot (by hull size: small craft, spacecraft or
capital ships) + Thrust, plus the commander's Tactics (naval) Effect (with INT's DM), rolled by the engine. Each
round the referee applies each pilot's Thrust (close, open, or held to evade; one ship's Thrust
against the other's nets each round, p156), each gunner's
shot (Gunner, Average, with the range and laser DMs, a sensor lock's boon, evasion and damage DMs; a crew gunner's
roll is a check the owner picks dice for) and the actions step (a sensor lock, a jury-rig:
Engineer, INT or EDU, DM minus the Severity and DM+1 a round already worked, which sets the
critical's effects aside, bar hull damage and what was destroyed, for 1D hours of rounds).
A hit is dice + Effect − armor off the hull (a double or triple turret fires as one, +1 a
damage die a weapon past the first); Effect 6+ and every 10% of the hull (rounded up) lost
roll a critical by location (re-rolled when the ship lacks it) and Severity, whose effects the engine applies (Thrust, armor, a weapon,
fuel, more hull, injuries to the crew). The crew's ship's hull and criticals mirror to the ship
sheet and carry with the campaign until the referee's `ship` tool mends them (`repair`). An AI
seat reads its station on its sheet and acts from it. On the play screen a space-fight card
(`frontend/src/rpg/traveller/SpaceFight.tsx`) sits under the combat tracker: the round, each
ship in initiative order with its hull bar, armor, Thrust left, range strip, guns and
criticals, and who stands at which station; the ship sheet shows armor, sensors, weapons and
the criticals it carries. A jump out ends the fight, and a j-drive critical slows or stops the
next jump.

The rest of the chapter (Core p157-163), built 2026-12-12. **Missiles**: a missile rack fired
in `ship_attack` launches with no roll; every missile one ship launches at one target in a
round, of one kind, flies as one salvo, which strikes in the same attack step at Medium or
nearer and after 1, 4 or 10 rounds at Long, Very Long or Distant. `space_round` counts it down
and refuses to start a round while a salvo is due; `salvo_impact` resolves it: 2D with +1 a
missile left (no Gunner), the Smart DM (the missile's TL, 7 for the core rack, or the
launcher's, less the target's, +1 to +6; lost at Adjacent or Close; +1 when a TL is unknown),
-6 for a Distant launch, a boon from the launcher's sensor lock and the target's evasion. A
hit is one missile's damage less armor, times the Effect (a hit at Effect 0 counts once).
Opening the range from a salvo adds the Missile Flight table's difference in rounds, and a
salvo past 10 rounds of flight, or whose target is gone, goes inert. A rack holds 12 missiles
and a sandcaster 20 canisters; `ship_action reload` (anyone with Gunner) refills one, which
makes no attack that round; reloads are not counted against stores, and each fight starts
with full magazines. **Countermeasures**
(`ship_action`): `point_defence` (a turret laser against a salvo about to strike, Gunner
(turret), its Effect the missiles downed; the laser cannot also fire that round),
`jam_missiles` (Electronics (sensors), Difficult, with the sensors' DMs; once a round each
salvo; for an ally too, when both are Adjacent to the crew's ship), and `disperse_sand` (a sandcaster before an enemy laser fires on the crew, one
canister, 1D + Effect armor against the next laser shot that round). A ship the referee runs
puts up sand by itself against each crew laser shot while it has a sandcaster unused that
round. **Electronic warfare**: `break_lock` and `jam_comms` are opposed Electronics (sensors)
and (comms) against the other ship's operator; the crew's side defends on the engine's dice
from the seat at sensors (unskilled when nobody is), and a tie leaves things as they were. A
jammed ship stays jammed for the fight. **Boarding**: `ship_action board` at Adjacent range
sends boarders, the attacker's and defender's edges given from the book's list; the engine
rolls the 2D rounds and, when they run out, both sides' 2D on the Boarding Actions table:
retreat, a rout (the defenders may board back at DM+4), fighting on for 1D more rounds with
2D hull lost and DM+2 to the side gaining ground, success with 1D hull and 2D rounds of
pacification, or the ship taken at once (*captured*, or *taken* for the crew's own). A rout
lets the defenders board back at DM+4 only when the ships are docked.

**Close in** (p156, p160-163). `ship_action dogfight` between the crew's ship and one within
Close range, at the start of a round: opposed Pilot checks (the crew's pilot rolls their own;
the other pilot answers on the engine's dice), each with its tonnage DM (-1 at 50 tons, -2 at
100 and -1 a 100 tons past it), -1 to the crew for each enemy within Close past the first, +1
for each point of Thrust put in (the acting ship's `thrust`, the other ship all it has left),
and last round's winner's margin. This round the winner's attacks on the loser get DM+2 and
the loser's DM-2, a ship of 100 tons or more DM-6 on its attacks at Close or Adjacent whether
or not a dogfight was called, and a draw
keeps both ships' `fixed` mounts off each other. The dogfight's six-second rounds are kept as
the fight's own rounds: the engine runs one round clock. `dock` (a point of Thrust, Adjacent
range) is a Pilot check, opposed with a bane on the docker when the other ship is unwilling;
opening the range undocks. The engineer's `overload_drive` (Thrust +1 next round) and
`overload_plant` (+10% Power next round)
are Engineer checks, Difficult, DM-2 for each try before in the fight, and a Severity 1
critical to that system on Effect -6 or worse. The captain's `leadership` adds its Effect,
even a negative one, to the ship's initiative next round, and the order is read again.
Power (p143-144, p160) is kept for a ship with a `power` figure (the sheet's, `our_ship`'s or
a referee ship's): basic systems draw 20% of tonnage, each weapon its own (a laser 4, a particle
beam 8, +1 a turret) and each point of Thrust 10% of tonnage, fed in that order, so a plant cut
by criticals (90%, 80%, 30%, none: p159 is cumulative) loses Thrust first and then refuses the weapons it can't
feed. The engineer's `offline_system` / `online_system` (Engineer (power), Average) take weapons
or the non-essentials (half the basic draw) off or back at the start of next round. A jump
needs basic, the weapons online and the J-drive's draw (10% of tonnage per Jump number), and jumping during a
fight is DM-2. The pilot's `aid_gunners` spends a point of Thrust once a round on a Pilot check
whose task chain DM goes on every attack the ship makes that round. Sand at boarders
(`disperse_sand` at a boarding id, from the boarded ship in the launch round) deals 8D to each
of the crew's boarders on their sheets, or gives the referee the roll for its own (a boarding is
not played man to man).

**T4 play screens as built (2026-12-10).** A Traveller game uses the same play screen as the
dice-pool game, with its own pieces (`frontend/src/rpg/traveller/TravellerPlay.tsx`): the seat
strip reads each Traveller's condition (fit, wounded, unconscious, dead) in place of stress; a
check or attack in the transcript shows its dice (dropped ones dimmed), each DM by source, the
total against the target, and the Effect with its word (*Hit*/*Miss* for an attack); damage shows
its dice, the attack's Effect and armor, then where the points went (*7 off END, then 4 off
STR*); the owner's roll waiting on him shows the target, every DM, any boon or bane, the dice he
needs and the chance, then *Pick your dice (N)*; a fight shows its round's coach card and the
combat tracker. Every ⓘ is read from the pack's glossary (`GET /rules/{pack}/glossary`), found by
id, term or aka; a term the pack lacks shows no ⓘ. A Traveller campaign enrolls finished, living
Travellers made on its rules pack, opens a Traveller's own sheet, and has no downtime.
A guest seat at a Traveller game gets the same cards and the fight tracker (its view carries
`ruleset` and the fight, with each NPC's name, characteristics and state; its weapon and the
fight's reason stay home, while its armor and attack DM show, as they do to every player, in
the rolls themselves) and opens its own Traveller sheet.

**Travel as built (T5, 2026-12-12).** The rules are `rpg/traveller/travel.py`; the table's side is
`TravellerTable.plot_jump`, `engage_jump`, `arrive` and `transit`, and the referee reaches them
through two tools, `jump` (one step a call: `plot`, `engage`, `arrive`) and `travel`.

- A jump is two checks and a week. `plot` asks the astrogator for an Easy Astrogation check (EDU,
  DM-1 per parsec); a success holds the plot in the game's `jump` state, a failure is plotted
  again. `engage` asks the engineer for an Easy Engineer (j-drive) check (EDU) with the plot's
  Effect chained in, DM-4 inside the 100-diameter limit, DM-2 on unrefined fuel and DM-1 a month
  of overdue maintenance (the limit named by the referee; the fuel and the maintenance also read
  from the ship's own record, which `upkeep refuel` and a skipped `upkeep month` keep). Pass or fail the ship jumps: the drive
  burns a tenth of the hull's tonnage per parsec (whole tons, rounded up), the engine rolls
  148+6D hours, and the ship is *In jump space*. A jump past the drive's rating or the fuel in the
  tanks is refused before any roll.
- The week in jump is play: scenes aboard, `pass_time` for quiet days. `arrive` runs the clock on to
  the rolled breakout (time already passed counts) and puts the ship *Out of jump at* its
  destination. A failed `engage` is a misjump, read by its Effect as the book does (checked
  against the owner's corpus, 2026-12-12): -1 arrives 1D days late (the engine adds the days to
  the jump), -2 arrives 1D × 100 diameters from the world (the engine rolls it and says so in
  the ship's whereabouts), and anything worse is the referee's: `look_up_rules misjump`, then
  `where` at `arrive`, which refuses that misjump without one. A game that ends mid-jump hands
  the next a ship *In jump space* with no trip; the state sheet says so, `travel` and a new
  plot are refused, and `arrive` with `where` brings it out, with no clock to run.
- `travel` is a transit within a system: accelerate to the midpoint, turn over, brake, so time is
  2 × √(distance ÷ acceleration) with 1G as 10 m/s², which reproduces the book's transit
  table (1,000 km at 1G in 633 seconds, 1 AU in 68 hours). Distance is km, AU, or a world's
  diameters (its UWP size digit × 1,600 km, or a gas giant's `diameter_km`), so "out to the
  100-diameter limit" is `100 diameters`. The time goes on the clock and the ship's `where`
  moves.
- The referee's state sheet shows the trip in hand: a held plot with its Effect, or the time to
  breakout and, after a misjump, that the referee owes the book's answer.

## 6. The PWA

The binding mocks come first, in wave T4. The owner picked direction B of `docs/mocks/traveller/` (2026-12-09): a coach card on every step, an ⓘ on every term. Expected screens:

- the Traveller character sheet (UPP, skills, gear, finances, career history);
- the lifepath wizard;
- check and attack result cards;
- a combat tracker;
- the ship sheet;
- a world card (UWP decoded).

Each term on each screen opens its glossary box. Nothing on any screen comes from a
campaign corpus.

### Export, import and the rules companion (owner, 2026-12-10)

- **Export and import.** A character's screen downloads it as a JSON backup or a readable
  Markdown sheet, and the hub's **Import character** brings a backup back as a new character,
  rebuilt through its rules pack (`rpg/export.py`; the routes are in `SCIFI_RPG_PLAN.md`
  "Character and intake routes"). The backup never carries dealt dice; one taken mid-roll is
  refused, while faces already seen for a refused step (`held`) come back as they were.
- **The Traveller rules persona** (`traveller_rules`, Research's new-chat picker; migration
  0288). Its system prompt holds the `rules` books on the box: whole when they fit half the turn's
  model window (a 3.5-characters-a-token count; Qwen4's 1M interactive slot holds the core
  rulebook easily, Grok's 256k doesn't), else their contents, with `traveller_rules_search` and
  `traveller_rules_read` to open a section. No book text is committed: the books come from the
  corpus the owner uploads (§2). Its tools read the owner's characters, campaigns and game logs
  as the table knows them, never a GM-only note or a `gm` book, and write one thing, a
  character's `look` or `history` (`agent/rpgtools.py`), and that write only on a turn the
  owner typed (`agent_for_owner_reply`), never a task run. The book is sized from the corpus
  listing before its text is read, and kept until the listing or the window changes; the warm
  keeper primes and saves the persona's prefix with that same block, so a new rules chat
  restores it instead of re-reading the book (`PROMPT_CACHE.md`). No web and no knowledge base, since a
  game log carries guests' words and model-written narration.

## 7. Waves

| Wave | Scope |
|---|---|
| **T0** ✅ | `ruleset` on settings, characters and games; the rules-pack format and loader (private, validated, fenced as data); `app.rpg_book_sections` with its RLS test and search; debug upload routes; the glossary API. Invented fixtures only. Shipped: the formats and routes are `../reference/TRAVELLER_RULES_PACK.md`. A Traveller setting loads, but a campaign in it is refused until T3 brings its play. |
| **T1** ✅ | The engine of §3, with tests against invented data and against hand-worked examples of each rule. |
| **T2** ✅ | Character creation (§4) in the engine and its owner API, with owner-picked dice. |
| **T3** ✅ | Play (§5): the referee prompt, its tools, lookups, the term bound, *Ask*, persona seats (see §5 "T3 as built"). |
| **T4** ✅ | The PWA (§6), mocks first. Built: the lifepath wizard (coach card per step, ⓘ per term, owner-picked dice, an event's worded checks, medical care at the end) and the character sheet (`frontend/src/rpg/traveller/`), and the play screens (check, attack and damage cards, the owner's roll before he makes it, the combat tracker; see §5 "T4 play screens as built"). The ship sheet and world card shipped with T5's first step. |
| **T5** ✅ | Ships and the wider game. Built: the ship sheet (stats from the setting and the pack's spacecraft; fuel, hull, account and whereabouts moved by the referee's `ship` tool and carried by the campaign), the world card (the referee's `world` tool records a world the crew has seen; the pack's `uwp` section decodes each digit), and travel (the `jump` and `travel` tools: the jump's two checks, its fuel, the 100-diameter limit, the week in jump, misjumps, and in-system transit times; §5 "Travel as built"). The row under the seats shows the scene and the time in play, and the ship and Worlds chips only when there is a ship or a world seen. Space combat (§5 "T5 space combat as built") and the ship's armor, sensors and weapons. The ship's business: monthly running costs and hired crew (`upkeep`), passengers, freight and mail (`cargo`) and speculative trade (`trade`), read from the pack's own trade tables (`../reference/TRAVELLER_RULES_PACK.md` "Ship business"). |
| **T6** ◐ | Off-repo: the rules pack, corpora and campaign packs built from the owner's books and loaded on his box, Death Station first, then Singularity; then play, and fix what play finds. Loaded so far: the rules pack, `death_station` and `singularity` (settings and GM-only corpora; Singularity's later chapters are titled only "Act One, part 3" and so on, since the owner's screens list every plot). |

T0–T2 come first and can be played as character creation alone. Psionics is an optional
rule in the book and stays off unless the owner turns it on.
