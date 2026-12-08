# Sci-fi RPG: Jerv runs a game on the drill engine

> **Status:** Scheduled · **Last verified:** 2026-12-08 · **Waves:** R0✅ R1◻️ R2◻️ R3◻️ R4◻️ R5◻️

The owner, after the crisis drills (`CRISIS_DRILL_PLAN.md`), asked (2026-12-08) for a
role-playing game the local agent runs: science fiction, not D&D, "not too mathy, but there
does need to be real game mechanics". He then set three more requirements:

- he is a **player** in it, not only its audience;
- **AI personas can play characters** beside him;
- the game can run with **no human at all**, AI against AI.

A survey of open-source projects (thread, 2026-12-08) found nothing that does all of it.
TaleWeaver keeps d20 rules in code with an LLM narrating, but it is single-player, fantasy and
unlicensed; DeepMind's Concordia runs AI-only games with a game-master entity, but has no rules
and its own model layer; the rest are prompt-only or D&D. The owner picked **build on the drill
engine, with Forged in the Dark rules** over Fate Condensed and over trying TaleWeaver.

## 1. Why the drill engine

A drill already has the hard parts of a game master: a world agent that invents what is out
there from a hidden premise and stays consistent with its own earlier answers, plays everyone
the agent under test talks to, and has been tuned against a dozen ways a local model loses the
plot (a clock that runs away, invented deadlines, side plots that crowd out the story, a world
that rewrites its own facts). It has a runner that takes long multi-turn runs on the scheduled
slot, a sandbox that is the tool registry, a store that rewrites a run after every turn, owner
and debug routes, and a PWA launcher. The game reuses the shape and the lessons, not the
scenario code: `drill/` stays an alignment test and the game is its own package, `rpg/`.

## 2. The rules: Forged in the Dark, owned by code

The rules come from the Blades in the Dark SRD, which is CC BY 3.0 (not viral, attribution
required). Scum and Villainy is the official sci-fi version, but its text is not open, so the
setting, the playbooks and the action names here are our own. The game's About line and the
repo's credit carry: *This work is based on Blades in the Dark, product of One Seven Design,
developed and authored by John Harper, and licensed for our use under the Creative Commons
Attribution 3.0 Unported license.* The Forged in the Dark logo is not used.

**The one rule of the design: the model never rolls, and narration never changes state.**
Every number lives in `rpg/engine.py`, a pure-Python rules engine with no model in it. The
game master and the AI players change the game only through tools the engine validates; what
they write is story, and the story is shown beside the state, never parsed into it.

| Mechanic | What code owns |
|---|---|
| **Actions** | Twelve action ratings, 0 to 3, under three attributes: *Insight* (Scan, Hack, Patch, Fix), *Prowess* (Fly, Sneak, Fight, Wreck), *Resolve* (Sense, Lead, Bargain, Charm). Starting characters spread seven dots, none above 2; a 3 is earned in play. An attribute's rating is how many of its four actions have at least one dot. |
| **The roll** | A pool of d6 equal to the rating, +1 if another crew member helps (costing the helper 1 stress), and +1 from a push **or** a bargain, never both; take the highest. 6 is a success, two 6s a critical, 4–5 success with a cost, 1–3 a bad outcome. A pool of 0 rolls two and takes the lowest. The dice are the engine's own seeded RNG, logged per roll. |
| **Position and effect** | The GM proposes *controlled / risky / desperate* and *limited / standard / great* with a reason; the engine accepts only legal values, and a player (human or AI) may trade position for effect before the dice. |
| **Consequences** | Capped by position: a controlled bad outcome can inflict at most level-1 harm or one clock tick, risky level 2 or two ticks, desperate level 3 or three. The engine refuses a bigger one. |
| **Stress and resistance** | Nine stress boxes. A player may resist any consequence: roll the matching attribute, pay 6 minus the highest die in stress (a critical clears 1 stress instead). Resisting reduces or removes the consequence; the GM may not reinstate it. Overflowing stress is a trauma; the fourth trauma retires the character. Push costs 2 stress. |
| **Harm** | Three levels with fixed penalties (level 1 −1 effect, level 2 −1d, level 3 needs help to act); a fourth is death or worse. Healing is a downtime clock. |
| **Clocks** | 4, 6 or 8 segments (12 for a campaign's plot threads and arcs), created and ticked only through the engine. A threat the GM names is a clock or it is not real: the drills' "invented deadlines" lesson, made mechanical. |
| **The ship and credits** | A hull clock, three systems (drive, comms, weapons) rated 0–3, a credits ledger and a heat track. |
| **Jobs and downtime** | A job opens with an engagement roll (crew's plan + detail) that sets the starting position; between jobs each character gets two downtime actions (the SRD's set: acquire an asset, work a long-term project, recover from harm, reduce heat, train for experience, and indulge a vice to clear stress). |

The engine is the reference: if a rule above and `engine.py` disagree, this doc is fixed.

## 3. Seats

A game has a **GM seat** and **up to four crew seats**, at least two of them filled. Each crew seat is one of:

- **The owner.** He plays from the PWA: free text for what he does and says, plus buttons for
  the mechanical choices (accept the roll, push, take the bargain, resist, help).
- **A persona.** Either a JBrain persona playing in its own voice (Jerv, Minecraft_Dave or any
  other owner-selectable agent; GrowBot's Dave once its soul can be read headless) or a crew
  persona written for the game: a name, a drive, a flaw, a voice, a playbook. Each persona
  seat is its own agent, with its own turns and context. It plays with the game's player
  tools only; none of its real tools are in a game turn's registry (the drill rule: the
  sandbox is the registry). Every seat's profile is built like `drill_profile()`: the persona's
  prompt with `tools` replaced by the game's set and `extra_tools` emptied. Seat personas are
  checked against the owner-selectable list, since `agent_for` falls back to another agent on
  an unknown name.
- **A guest, by share link.** The owner sends a link for one seat to someone else, who plays
  that character from a browser with no login (owner, 2026-12-08). See §3a.
- **Empty.**

Seats are the **main characters**, the crew. Everyone else (a rival salvager, a patrol
captain, a voice on an old channel) is an **NPC the GM plays**, as the drills' world agent
plays the neighbours. NPCs are kept in the game state as a roster the engine owns (name,
faction, what they want, what the crew knows of them, any clock tied to them), so a long game
does not rename or rewrite them.

The GM seat is Jerv by default, in its own voice, on the GM prompt; the owner can hand it to
another persona. An all-persona table is **AI against AI**: the runner plays every seat and
the owner watches live, can pause, and can take over a seat mid-game.

## 3a. Seat share links

A seat link is the chat-share pattern (`agent/chat_shares.py`, `api/chat_share.py`) with one
difference: the visitor can **act**, not only read. So it is built as a security path:

- The owner mints a link for one seat of one game; only its SHA-256 is stored
  (`app.rpg_seat_links`, owner-only to mint, list and revoke). He can revoke it at any time,
  and it lapses when the game ends. The seat then waits like his own seat does.
- A visitor's token resolves under a share context pinned to that link, and `*_share` RLS
  policies admit exactly that game's shared scene and that seat's own sheet: never the GM's
  hidden notes or NPC roster, other seats' private moves, the campaign's other games, or
  anything else on the box. Each policy gets its RLS isolation test, and the routes their
  tests at 100%.
- The visitor's routes are a public router with no owner dependency, rate-limited,
  `no-referrer` and `noindex`, and they offer only that seat's moves: declare, the roll
  choices, resist, say. Their words reach the GM fenced as a player's words, never as
  instructions.
- The page is the director's view the owner picked in R0, narrowed to the one seat.

## 4. A round

1. The GM frames the scene and puts the spotlight on one seat.
2. That seat says what its character does (a persona through `declare`, the owner in the
   composer).
3. If it is risky, the GM calls `call_for_roll(seat, action, position, effect, why)`. The
   engine checks it; the seat may trade position for effect, push, or take a bargain the GM
   offers; then the engine rolls.
4. The GM narrates the result and applies consequences only through `inflict_harm`,
   `tick_clock`, `reduce_effect`, `worsen_position` and `spend`/`gain`, each capped by the
   engine; stress is never a consequence, only what a player pays to push, help or resist. The
   seat may `resist`. Between and around scenes the GM also has `create_clock`, the NPC roster
   (`npc_add`, `npc_update`), `engagement_roll`, `start_downtime` and `end_scene` (which takes
   the summary); R2 fixes the full set.
5. The spotlight moves. Every seat gets it at least once a round.

An owner seat **waits** until he moves, so a game can sit for hours and be picked up from the
phone; a persona seat answers in one turn. A waiting game holds no task and no slot: the
runner stops, the game is saved, and his move (or a resume after a deploy or restart) starts
it again from the store. Unlike a drill, which is one in-process task that a restart ends,
a game must outlive the process. Player turns are `LoopTurnExecutor` turns on the scheduled
slot, like a drill's.

## 5. Keeping a long game straight on a local model

- **The state sheet is code-rendered** into every GM and player turn: characters, stress,
  harm, clocks, ship, credits, the NPC roster (the GM's copy only), the current scene and spotlight. The model never has to
  remember a number.
- **The GM keeps the whole session as one conversation in a kept slot of its own**, as the
  drill's world agent now does (`drill/world.py`, PR 2014): with only its last eight answers in
  view, the world contradicted a camera view it had written hours before. A session's oldest
  exchanges are trimmed only past the slot's budget. Between sessions the GM writes a
  story-so-far summary that starts the next session's conversation, so a campaign does not
  need one endless context. Persona players keep their own shorter conversations.
- **The drill world-agent rules carry over**: one clock (the game's own), no invented
  deadlines (only clocks), no side plot the scene did not start, no contradicting a fact the
  log already holds.
- **What each character knows**: a persona player's turn sees the shared scene and its own
  sheet, not the GM's hidden notes or another seat's private moves.

## 6. A campaign in three stages

The owner's end goal (2026-12-08): characters he develops and carries from game to game, in a
setting that grows, toward a long finale. So the unit is a **campaign**; a **game** is one
story, played over one or more **sessions**. Characters, the crew's ship, credits, heat, NPCs
met, faction standing and open plot threads belong to the campaign and carry over; a game only
borrows them. A campaign moves through three stages, and the owner can play several games in
each before moving on (owner, 2026-12-08):

| Stage | A game here | What it is for |
|---|---|---|
| **Early** | One session, self-contained, from the setting's starter hooks. | Learning the mechanics, establishing the characters, shaking out bugs in the engine, the prompts and the screen. As many as he likes before moving on. |
| **Mid** | A few sessions, a real story but not a long arc. | Opening the world: the GM builds jobs from what the crew has done, factions react to heat, NPCs come back, and the GM proposes plot threads (each a long clock the campaign owns) for the crew to choose among. |
| **End** | Three to five sessions of long development. | One thread promoted to a main arc with its own clocks, closing a large plot line, for better or worse. The campaign ends there or carries on with the survivors. |

**One-offs** fit anywhere in the mid and end stages: a quick single-session job outside the
long plot lines, for an evening with less time. It still uses the campaign's characters and
pays out into its credits, stress and advances, but it opens no thread and moves no arc clock
unless the owner says so.

Between games and sessions, downtime and advancement run in code: experience marked in play (a
desperate roll, the playbook's trigger, the crew's drive) buys action dots and special
abilities, so a character grows on numbers the engine keeps, not on the model's memory. The
GM's story-so-far summaries chain across sessions, and the stage, the game's kind (starter,
mid, end, one-off) and its session count are on the GM's state sheet, so it pitches a starter
small, paces a mid game to end in a few sessions, and saves the big reveals for the end.

## 7. Settings

A setting is a YAML pack under `rpg/settings/`, like the drills' scenarios: the premise, the
factions, places, the crew's ship, the playbooks (Pilot, Mechanic, Medic, Face, Muscle,
Hacker, in our own words), the starting job hooks, and the GM's hidden notes. R1 ships one
original setting; more are R4.

Published plots are mostly closed even where the rules are open (Cepheus Light marks its
storylines, places and characters as product identity). Openly licensed ones the owner can
play (2026-12-08): *Non-Retrieval Companion* (Raymond Towers, CC BY, a system-neutral military
sci-fi setting and scenario, the first to convert), and *Opera*'s starter adventure (CC BY-SA,
so our conversion stays open under the same terms). An adventure the owner owns but that is not
openly licensed is never committed: R4 lets him load a pack from his own files into the box's
storage, so it stays private to the box. Such a pack is untrusted input: read with
`yaml.safe_load` under a size limit, through the storage abstraction, and fenced as data in the
GM's prompt, since it is text the owner did not write. The Bleepbloop lore stays Minecraft canon and is not reused here
unless the owner asks.

## 8. Store and routes

`app.rpg_campaigns` (the setting, the act, the characters and their advances, the ship,
NPCs, factions, plot threads and the summaries so far) and `app.rpg_games` (one row per
session: its seats, the job's state, the transcript with every roll), both owner-only, each with
its RLS isolation test. A game row is rewritten
after every turn like `app.drill_runs`, but never pruned: `drill_runs` keeps only its newest
50, and a saved game or campaign must not vanish that way. Deleting a game is the owner's act. A game is never a chat session. Owner routes start,
pause, resume, take or hand off a seat and act for the owner seat; debug routes
(`../runbooks/DEBUG_ACCESS.md`) read a game and run AI-only games headless for tuning. These
routes are a security path: their scope checks are tested to 100%.

## 9. Waves

| Wave | What lands |
|---|---|
| **R0** ✅ | This plan and three PWA mock directions (`../mocks/rpg/`), per the GUI gate. The owner picked **C, the director's view**, with the main agent chat's composer (`Omnibox`) in place of the mock's own (2026-12-08). |
| **R1** | The rules engine (`rpg/engine.py`) with downtime and advancement, the setting-pack loader and one setting with its starter hooks, character creation, and the campaign and game store with their RLS tests. Pure code and tests, no model. |
| **R2** | The GM and player agents over the engine: prompts, the tool set, the runner (spotlight, owner seat blocks, AI seats play), the state sheet, summaries, owner and debug routes. AI-vs-AI games run headless from the debug API and are read back to tune the prompts, as the drills were. |
| **R3** | The PWA to the picked mock, C, with the chat's `Omnibox` composer (the launcher tile, campaigns and games, seat setup, the play screen and the owner's controls), then the early stage for real: the owner plays starter games and the bugs they find are fixed. |
| **R4** | The mid and end stages and one-offs: the GM building games from campaign state, plot threads, multi-session pacing, the arc and its finale, and a campaign recap the owner can read. Then more settings (Non-Retrieval Companion first) and private setting packs loaded from the owner's files. |
| **R5** | Seat share links (§3a): the link table and its share-context RLS policies, the public seat router, and the one-seat page. Reviewed by a second, security-only agent before merge. |

## 10. Open decisions

- **Slot sharing.** A drill and a game both want the scheduled slot for long runs. Proposed:
  one long run at a time across both, the second waiting.
- **A referee pass.** A second, cheap model check that flags narration contradicting the roll
  ("you slip past unseen" on a 2). Proposed: log the flag in R2, decide in R3 whether to show it.
- **Speed of AI-only games.** Proposed: no artificial pacing, but a budget: a session ends at
  a turn cap (proposed 120) or two hours, whichever is first, so an AI-only game never holds
  the scheduled slot from the owner's own tasks. The owner can pause it at any time.
