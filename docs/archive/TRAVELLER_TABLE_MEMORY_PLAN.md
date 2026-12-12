# Traveller: a referee that remembers the table

> **Status:** Shipped 2026-12 · migrations 0290–0291 · **Superseded-by:** —

The owner asked for a comparison of Jerv's Traveller game with open-source tabletops, AI game
masters and rules engines, to find holes and better paradigms, with one rule above all: **the
Traveller rules always win** (owner, 2026-12-12). The comparison looked at Foundry VTT's
Traveller-family system (twodsix), Talemate, AiChatTrpg, ChatRPG v2 (arXiv 2502.19519), Avrae
and the FIREBALL dataset built from its logs (arXiv 2305.01528), Iron Vault, and recent work on
keeping an LLM game master consistent (PAYADOR, arXiv 2504.07304; Orchestrated Reality, arXiv
2606.16014). He then asked for a plan to build what it found (2026-12-12).

What it found: our dice and rules are already ahead of every AI game master looked at. The model
never rolls, the owner picks his own dice, and every roll shows its DMs. The holes are in what the
game **remembers** between turns, scenes and games. A human referee carries those things in their
head and in their notes; ours keeps them only in a long transcript, or not at all. Every wave
below adds bookkeeping a real referee keeps, never a rule of its own: where a rule applies, it is
the book's (`TRAVELLER_PLAN.md` §3).

## 0. Owned elsewhere, not in this plan

Parallel work already covers part of the comparison, so this plan leaves it out:

- **Dodge, parry, aim, cover, fire modes and opposed checks** (the engine has them in
  `traveller/combat.py` and `checks.py`; play does not call them): the remaining-mechanics work,
  with healing by the book and the term bound's run-log flag (`TRAVELLER_PLAN.md` §5).
- **Encounter and reaction rolls, and training**: the training and encounters work.
- **Items, ammunition and the shop**: the inventory work. Facts (M2) never hold items.
- **Ship crew positions** (twodsix's ship positions): space combat. **Traveller Map** as a check
  on a UWP: jump and travel.
- **Per-character campaign logs**: the character-log work. M4's story layers read them when they
  exist, and never duplicate them.

## 1. Persistent NPCs (M1)

**The hole.** `start_combat` builds each NPC from the referee's arguments, and `end_combat`
discards them: a guard shot and fled comes back unhurt, with whatever numbers the model picks
next time. The roster (`npc_add`, `npc_update`) is prose only. In twodsix an NPC is a persistent
actor with a sheet; ChatRPG v2's users reported combat that "drifted" until an archivist agent
wrote changes back to stored characters.

**The change.** A roster entry gains an optional GM-only stat block: the six characteristics
(unnamed ones 7, as today), skills, armour, weapon and attack DM, and the adventure's numbers when
the book gives them. `npc_add` and `npc_update` take it; `start_combat` accepts `npc` keys beside
inline NPCs and reads their current characteristics, damage included; `end_combat` writes each
named NPC's damage and condition (unconscious, dead, fled) back to the roster. An NPC heals by the
same p78–79 rules a Traveller does, through `pass_time` and `heal`, so a wounded NPC is still
wounded a day later and mended a fortnight on. An inline NPC with no key stays throwaway, as now.
The table never sees the stat block; it sees what it sees today, in the rolls.

**M1 as built.** `npc_add` and `npc_update` take a `stats` object in a Traveller game (the six
characteristics, unnamed ones 7, armour, attack DM and weapon, checked as `start_combat`'s
inline NPCs are), kept on the NPC's GM-only roster row with the UPP and condition the engine
last worked out. A `start_combat` entry with `npc` brings that roster NPC in with the stats and
wounds the roster holds; one without stats, a dead one, or one named twice is refused.
`end_combat` writes each roster NPC's characteristics and death back to the roster and says how
each went home. `npc_update`'s `rest_days` heals a wounded roster NPC by the book's natural
healing (p79) on the engine's dice; setting `stats` again is for a new or book-given block, and
it is refused on a hurt or dead NPC, so it can never heal or revive. Only the runner sets a
fighter's roster stats, so a model cannot forge a roster fighter. The referee's roster line shows *Fights as (hidden)*;
no player sheet does. A game that ends mid-fight, without `end_combat`, leaves the roster as it
was before the fight.

## 2. Standing facts (M2)

**The hole.** The sheet carries the crew, the fight, the ship and the worlds. Everything else
that is true right now (the lab door is sealed, one Traveller is in the airlock, the station
master agreed Cr2,000) lives only in a transcript of up to 320,000 characters and in free
`gm_note`s. PAYADOR found that LLM game masters quietly change the world to please players;
FIREBALL found that real state in the prompt makes narration measurably better; Talemate keeps
*tracked states* (where someone is, the time of day) in context and replaces stale answers.

**The change.** A `fact` tool: a short key, a value of one line, and `table` or `gm` visibility.
Setting a key replaces its value, and an empty value retires it. The referee sheet shows the
current facts as *Standing facts*, newest first, under a size cap; the table's own sheet and the
play screen's row under the seats show the `table` ones. The prompt's "trust the sheet over your
memory" then has something to point at, and its "a price, a payment, a time or a promise only
changes when a person in the story changes it" becomes a fact the referee records when it is
said. Facts are per game; a fact the referee marks `keep` carries to the campaign with the
game's write-back, as the ship and the worlds do. A fact written at a table with a guest
carries `from_guest_table` and reads fenced wherever it is read back, as roster writes do.

**M2 as built.** The referee's `fact` tool (key, value, `visibility`, `keep`) writes a
campaign note of kind `fact` (migration 0290) on the game. `traveller/facts.py` decides what
stands: the game's own facts and the campaign's kept ones, newest change first, at most 40 at
once, read through `SqlRpg.facts` so a long campaign's newest facts are never cut by the notes
list's cap. Keys fold case and spacing. A key set again updates its row; a fact moving between
`table` and `gm`, or a kept fact set again in a later game, retires the old row and writes a new
one on this game, so nothing is left behind or duplicated. An unnamed `keep` or `visibility`
keeps what the fact had, so a GM-only fact changed without naming it again stays GM-only; a
retired fact is never kept. Only a fact not yet standing counts toward the cap. The referee's sheet shows *Standing facts* with GM-only and kept ones marked; a seat's
sheet and the owner's side questions show the table's as *What stands now*. A table fact's
change is a transcript line ("Now stands: lab door, sealed"), and `state.facts` carries only
the table's for the play screen's **Facts** chip, since the owner's client holds the whole game
state. A GM-only fact never reaches the transcript, the state or a player's sheet. A fact
written at a table that ever had a guest carries `from_guest_table` and reads fenced, key and
value.

## 3. Where we are in the adventure (M3)

**The hole.** The referee chooses which section to `read_book` every turn, and nothing records
which sections have been run, what the crew has found, or what comes next in the book's order.
The prompt says to play the book "in its order", but the order lives in the model's memory: the
Death Station game framed the same room twice. AiChatTrpg loads module sections by the current
scene; Iron Vault keeps progress on the page.

**The change.** The game records every `read_book` section, and a GM-only `adventure` tool marks
a section `done` and a clue `found` (one line, which Traveller found it). The referee sheet gains
*In the book*: sections run, the section in play, the next in the chapter's order, and the clues
the crew holds. A later game in the same chapter starts from where the last one stopped, carried
by the campaign. All of it is behind the spoiler wall: section names reach only the referee's
sheet, never the table, a seat, a guest or *Ask*, as `TRAVELLER_PLAN.md` §1 requires; a clue
reaches the table only as play reveals it, through narration or a `table` fact. A clue
recorded at a table with a guest carries `from_guest_table` into the campaign and reads fenced.

**M3 as built.** One GM-only campaign note of kind `adventure` (migration 0291) per chapter,
keyed by the hook or plot the game is pinned to (`traveller/adventure.py`). Every section
`read_book` serves is noted as read; the referee's `adventure` tool marks a section `done` (a
chapter-scoped game only names its own sections) or notes a `clue` with who found it, at most 40.
The referee's sheet gains *In the book* under the book line: what is done, what is read and still
in play, the next section in the chapter's order (the first not yet read) and the clues held. A
later game pinned to the same chapter reads the same note. A game pinned to no chapter keeps no
record (it would share one with every other such game), `done` takes only a name the book gave
(the chapter's list, or with none a section already read), and a record that fails to save is
logged, never a lost read or a paused game. Nothing of it is in the game's state,
a seat's sheet or the owner's side questions. A clue noted at a table that ever had a guest
carries its own `from_guest_table` and reads fenced.

## 4. The whole story, at falling detail (M4)

**The hole.** In a game, `summary_so_far` grows by up to 1,500 characters a scene with no limit.
Across games, the brief carries the last `STORY_SO_FAR` summaries and drops the rest. Singularity
runs three acts after Death Station, so by Act Three the referee has lost how it started.
Talemate keeps a *layered history*: old summaries folded into coarser ones, so the whole story
stays in context at falling detail.

**The change.** When the campaign's summaries pass the brief's count, the oldest are folded into
one *Earlier* summary through the LLM adapter (`DEVELOPMENT.md`'s non-negotiable 1), and that
fold is folded again as it grows, so the brief carries one or two old layers plus the recent
games. A fold that includes any summary tagged `from_guest_table` is tagged the same, so it still
reads fenced. A summary never carries a GM-only note: the fold reads only what the summaries already
hold. In a game, `summary_so_far` past a size cap is folded the same way. The recap screen keeps
every game's own summary; only the brief reads the layers. The fold runs after a game ends, off
the turn's critical path, and a failed fold leaves the summaries as they were.

**M4 as built.** After a game's write-back, a background task of its own (one per campaign at a
time, so the owner's End never waits on it; shutdown cancels it) asks `Campaigns.story_to_fold`
for the summaries older than the brief's last `STORY_SO_FAR`, not yet folded, with the stored *Earlier*
layer; one model call (`story_fold.prompt`, the scheduled slot) folds them into at most
`FOLD_MAX` characters, made tag-safe, and `save_fold` keeps it in the campaign state as
`story_earlier` (its text and how many summaries it covers). The fold call runs outside the
campaign lock, so `save_fold` drops a result that covers no more than the stored one. Any
guest-tagged summary marks the layer `from_guest_table`, sticky from then on, so it reads
fenced in every later prompt. The brief's `story_so_far` opens with "Earlier, in short: …"
and then the recent games; the recap still lists every game's own summary. A failed or lagging
fold is logged and retried after the next game; meanwhile the brief shows every summary after
the layer's `through`, so no game falls out. In a game, once `summary_so_far` passes 12,000
characters, the runner folds it, scene by scene, to at most 3,000 after the GM's turn (not the
turn that ends the game); this one call is on the turn's path but runs about once every eight
scenes, and a failed try waits for another scene's growth before the next.

## 5. NPCs remember the crew (M5)

**The hole.** An NPC entry records what the crew knows of them and what they want, and nothing of
what they have seen of the crew: who lied to them, who paid, who drew a gun. A human referee
carries that from scene to scene, and Traveller's own social checks turn on it. Generative
Agents (arXiv 2304.03442) keep a memory stream per agent; Talemate's *character perspectives*
give each character only what they perceived.

**The change.** A roster entry gains a GM-only `remembers` list: a line each, stamped with the
game and scene, written by `npc_update`. Each line carries its own guest tag, so one line
from a guest table reads fenced without marking the rest of the entry as a guest's. The referee sheet shows the newest few for each NPC in
the scene. The referee turns them into the DMs it already sets on Persuade, Deception, Carouse
and Streetwise, and on the reaction roll the encounters work adds, each named on the roll as
every DM is (`"remembers the bribe" +1`). No embeddings: a campaign's cast is small, and the
lines ride with their NPC.

**M5 as built.** `npc_update` takes `remembers`, one line of at most 200 characters, appended
to the GM row's `remembers` list as `{text, game, scene}`, the newest 12 kept. A line written
at a table that had a guest carries its own `from_guest_table`; an update that changes only
the memory leaves the rest of the entry untagged, while one that changes another field beside
it tags the entry as before. The GM's roster (both rulesets, since every NPC is listed there
and there is no per-scene cast to narrow by) shows each NPC's newest three, "Remembers of the
crew (hidden): … (game G, scene S)", each line fenced by its own tag or the entry's. The
table's row and the players' roster never carry them. The referee prompt (v14) turns them
into named DMs (`{source, value}`) on that person's reaction roll and on the crew's Persuade,
Deception, Carouse and Streetwise checks against them; a memory never moves a number outside
a roll.

## 6. Checking narration against the state (M6)

**The hole.** "Narration never changes the numbers" is the prompt's alone. A narration can say
"you take 6 damage" or "he hands over Cr500" with no tool call behind it, and nothing notices.
Orchestrated Reality checks each turn's changes before they apply; Talemate's editor revises a
turn after it is written.

**The change.** A rule-based pass after each referee turn, with no model call, beside the term
bound's flag that the remaining-mechanics work builds (and sharing its run-log entry). It flags
a credit amount, damage figure or span of time in the narration that no tool call in the same
turn backs, and a fact or NPC condition the narration contradicts (an NPC M1 recorded dead who
speaks). A flag goes to the run log for the owner and back to the referee as one correction
note in the same turn, under the existing round cap; the second miss is logged and play goes on,
so a wrong flag never stalls the table.

**M6 as built.** `traveller/narration_check.py` is the rule-based pass; no model call. When a
referee turn ends, it reads what the turn said (each round's words tidied and cut as the table keeps them,
the whole check at 6,000 characters, so a looping model costs it nothing), with anything in
quotation marks left out as someone's words, and flags: a credit sum (`Cr500`, `500 credits`,
`MCr2`) with no successful `credits`, `ship`, `cargo`, `trade` or `upkeep` call; a damage
figure (`6 points of damage`, `takes 6 hits`) with no `attack`, `apply_damage`, `ship_attack`
or `space_round`; a span of time that has passed ("three days later") with no `pass_time`,
`travel`, `jump`, `study`, `heal` or `npc_update`; and a roster NPC recorded dead (M1) named
as the speaker. A figure that appears in this turn's tool results or in the transcript since the
referee last spoke (the rolls its turn narrates) counts as backed, and a credit sum the
referee's sheet writes as money backs a credit figure (never a damage one);
digits glued to a name (a seat `s2`) back nothing. The first flag in a turn goes back to the
referee as one correction message, worded so that "it was only talk, go on" is the default,
under the round cap and never on its last round; after a round that said nothing, the note
follows the tool results alone, since providers refuse an empty assistant message. After a note only
the words said since count, so a flag the referee rightly took as talk is not a miss,
unless a call it then tried was refused. Any flag
still standing when the turn ends (a second miss, or a turn that handed the spotlight on) is
logged once as `rpg.narration_unbacked` for the owner's debug log, with a dead NPC never named
there, and play goes on. Two parts of §6 were left out: the fact contradiction (reading a
fact's meaning against prose is not a rule-based job), and the shared run-log entry with the
term bound, which the mechanics work has not built yet. Both are carried in `ROADMAP.md`.

## 7. Timed effects (later, after the remaining combat mechanics land)

Traveller has many short-lived states: aiming lost on moving, reactions taken this round, diving
for cover, stun that clears after an hour's rest, Fast and Slow Drug, Combat Drug, fatigue. Avrae
ticks each effect down at its owner's turn; Foundry's Active Effects carry durations. Once the
remaining-mechanics work has wired reactions and aiming, one `effects` list per seat and NPC (a
name, its DMs, its end in rounds or game time), ticked by `next_round` and `pass_time`, could
replace each one-off path. This is a note for that point, not a wave yet.

## 8. Waves

Each wave is one PR, engine and tools with their tests (invented fixtures only; no book text),
the referee prompt's lines, the sheet, and this doc's status. Every new table, if any, gets its
RLS isolation test; all of the above fits the existing game state, campaign state and campaign
notes, so none is expected.

| Wave | Scope |
|---|---|
| **M1** ✅ | Persistent NPCs (§1): the roster's stat block, `start_combat` by key, `end_combat`'s write-back, NPC healing by the rules. After healing by the book lands, which it builds on. |
| **M2** ✅ | Standing facts (§2): the `fact` tool, the sheets, `keep` to the campaign. |
| **M3** ✅ | The adventure record (§3): sections read and done, clues found, *In the book* on the referee sheet, carried by the campaign. |
| **M4** ✅ | Story layers (§4): the campaign's folds and the in-game cap. |
| **M5** ✅ | NPC memory (§5): `remembers`, the newest three per NPC on the GM roster, feeding named DMs. After the encounters work's reaction roll lands. |
| **M6** ✅ | The post-turn check (§6), beside the term bound's flag. Last, since it reads M1's and M2's state. |

The order is by what the owner's next games hit: M1 the next fight, M2 and M3 the drift and
repeats Death Station showed, M4 and M5 once Singularity runs for weeks.
