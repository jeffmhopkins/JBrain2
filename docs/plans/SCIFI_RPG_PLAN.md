# Sci-fi RPG: Jerv runs a game on the drill engine

> **Status:** In progress · **Last verified:** 2026-12-31 · **Waves:** R0✅ R1✅ R2◻️ R3🟡 R4◻️ R5✅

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
| **The roll** | A pool of d6 equal to the rating, +1 if another crew member helps (costing the helper 1 stress), and +1 from a push **or** a bargain, never both; take the highest. 6 is a success, two 6s a critical, 4–5 success with a cost, 1–3 a bad outcome. A pool of 0 rolls two and takes the lowest. The dice are the engine's own seeded RNG, logged per roll, except for the owner's own rolls (below). |
| **Position and effect** | The GM proposes *controlled / risky / desperate* and *limited / standard / great* with a reason; the engine accepts only legal values, and a player (human or AI) may trade position for effect before the dice. |
| **Consequences** | Capped by position: a controlled bad outcome can inflict at most level-1 harm or one clock tick, risky level 2 or two ticks, desperate level 3 or three. The engine refuses a bigger one. |
| **Stress and resistance** | Nine stress boxes. A player may resist any consequence: roll the matching attribute, pay 6 minus the highest die in stress (a critical clears 1 stress instead). Resisting reduces or removes the consequence; the GM may not reinstate it. Marking the last box is a trauma and clears the track, as in the SRD, even when the stress was a push or help; the fourth trauma retires the character. Push costs 2 stress. |
| **Harm** | Three levels with fixed penalties (level 1 −1 effect, level 2 −1d, level 3 needs help to act); a fourth is death or worse. Healing is a downtime clock. |
| **Clocks** | 4, 6 or 8 segments (12 for a campaign's plot threads and arcs), created and ticked only through the engine. A threat the GM names is a clock or it is not real: the drills' "invented deadlines" lesson, made mechanical. |
| **The ship and credits** | A hull clock, three systems (drive, comms, weapons) rated 0–3, a credits ledger and a heat track. |
| **Jobs and downtime** | A job opens with an engagement roll (crew's plan + detail) that sets the starting position; between jobs each character gets two downtime actions (the SRD's set: acquire an asset, work a long-term project, recover from harm, reduce heat, train for experience, and indulge a vice to clear stress). |

The engine is the reference: if a rule above and `engine.py` disagree, this doc is fixed.

**The owner picks his own dice** (owner, 2026-12-08). When his seat rolls, the screen shows one
board per die, split into six sections (more for a bigger die) that each hide a face; he taps
a section and its face is his roll. The faces on each board are a fresh shuffle the server
keeps secret until the tap (`engine.HiddenRoll`), so every face is equally likely whichever
section he picks: the choice is his and the roll is still fair. The board is told only how many
sections and picks it has, never the faces. Persona seats roll with the engine's RNG.

## 3. Seats

A game has a **GM seat** and **up to four crew seats**, at least two of them filled. Each crew seat is one of:

- **The owner.** He plays from the PWA: free text for what he does and says, plus buttons for
  the mechanical choices (accept the roll, push, take the bargain, resist, help).
- **A persona.** Either a JBrain persona allowed at the table playing in its own voice (Jerv
  or Minecraft_Dave, `rpg/personas.AGENT_PLAYERS`; GrowBot's Dave once its soul can be read
  headless) or a crew
  persona written for the game: a name, a drive, a flaw, a voice, a playbook. Each persona
  seat is its own agent, with its own turns and context. It plays with the game's player
  tools only; none of its real tools are in a game turn's tool list (the drill rule: the
  sandbox is the registry). A seat brings only the persona's **voice**, the opening paragraph
  of its prompt where each agent says who it is, never the rest: the rest is tools and duties a
  game does not have and the owner's context a game does not need (review of R2, 2026-12-08;
  the whole of Jerv's prompt was 36 KB a turn and named tools the seat could not call). Seat personas are
  checked against the table's allow-list (`rpg/personas.py`), since `agent_for` falls back to
  another agent on an unknown name; the pickers once listed every owner agent, the archivist
  and research sub-agents included (owner, 2026-12-09).
- **The game master** is a persona of the table's own, **Vesper** (owner, 2026-12-09: "the gm
  at this point is its own persona vs Jerv"), the only one offered for the GM seat and the one
  who makes characters in the intake. Its role is `gm.prompt`; the persona adds only its voice.
  Its id (`game_master`) stays put if it is renamed. A game saved with Jerv as GM still runs.
- **A guest, by share link.** The owner sends a link for one seat to someone else, who plays
  that character from a browser with no login (owner, 2026-12-08). See §3b.
- **Empty.**

Seats are the **main characters**, the crew. Everyone else (a rival salvager, a patrol
captain, a voice on an old channel) is an **NPC the GM plays**, as the drills' world agent
plays the neighbors. NPCs are kept in the game state as a roster the engine owns (name,
faction, what they want, what the crew knows of them, any clock tied to them), so a long game
does not rename or rewrite them.

The GM seat is Jerv by default, in its own voice, on the GM prompt; the owner can hand it to
another persona. An all-persona table is **AI against AI**: the runner plays every seat and
the owner watches live, can pause, and can take over a seat mid-game.

## 3a. Characters live outside games

A character is the owner's, not a game's (owner, 2026-12-08: "characters need to be able to
be reused for multiple games"). The **roster** (`app.rpg_characters`) holds each character's
sheet (playbook, action dots, stress, trauma, harm, experience, abilities), its story (a
look, a drive, a flaw, a voice, a short history) and a **portrait** the owner uploads, or has
the box paint from the character's look (`POST /api/rpg/characters/{n}/portrait/paint`: FLUX.2
[klein] at the 512 preset through the shared render core) or edit by the owner's words (`POST
…/portrait/edit`, klein's edit model). Both answer an unsaved preview; keeping one is the
ordinary upload, so backing out leaves the old portrait. A
campaign enrolls characters from the roster; a game seats them. What happens in play is written
back to the character, so it carries its advances, scars and history into the next game. A
persona seat plays a roster character (the persona is who plays it, the character is who it
plays), and personas get an uploaded portrait too.

**Making a character starts with an intake** (owner, 2026-12-08). The owner describes who they
are in his own words, in the chat composer; Jerv asks a question or two, then proposes a
playbook, the seven action dots, a drive, a flaw, a voice and a look. The engine checks the
build against the creation rules before the character is saved, and the owner can change any
of it. The intake is a model conversation, so it lands with the agents (R2); the creation
rules it is checked against land with the engine (R1).

Portraits go through the storage abstraction, as an owner upload, resized on the box and
served only to the owner and, for a seat link, to that game's guest.

**Each character keeps a campaign log** (owner, 2026-12-12: "each AI character (and I guess
human character) should probably have a campaign log that they keep too"): short notes, one
list per character per campaign, on the enrollment row (`rpg_campaign_characters.log`, migration
0289; each entry `{at, by: owner|seat, game?, text}`, at most 500 characters, the oldest dropped
past 200). An AI seat reads its newest 20 lines on each move and may add one with `declare`'s
optional `log`; a line kept at a table with a guest reads back fenced, as a guest table's note
does, and at a guest's table the seat reads only its own lines, never the owner's. The owner reads and edits any character's log from the game screen's character peek. A
seat's line is appended in one statement and an owner's edit only replaces the list it read, so
neither loses the other's.

**Each character keeps save points** (owner, 2026-12-12: "rpg characters need historical points
they can save to, like pre and post campaign, or after store etc, so we can revert"): a copy of
the whole character at a moment (`rpg_character_snapshots`, migration 0293): the sheet (stats,
skills, gear log, credits, wounds, training), story, portrait and every campaign log. The game
takes one for each seated character when a game is made ("Before …") and when its write-back
lands ("After …"); in play it takes one from the seat's live sheet when a study period ends,
a treatment or a day of rest heals someone (not a stun wearing off) and when the referee
closes a shopping trip ("After shopping at …"); between games, the outfitting shop takes one
before a visit's first gear change ("Before outfitting", one per two hours); moments in one stretch of play share one save point,
and one that changed nothing since the last is skipped. Save points never hold a Traveller's
pending dice, and none is taken or put back while dice are dealt, so a revert can't
re-pick the same hidden boards. The owner takes named ones from the sheet's Save points card. Opening one
lists what going back would change and shows the sheet then; going back first saves the state
it replaces (a `revert` save point), so a revert is undone from the same list, and is refused
(409) while a game seats the character and has not yet written its sheets back. The newest 60
automatic save points are kept per character; the owner's own are kept until deleted, up to
100. The campaign's ship is shared by the crew and is not part of a character's save point.
`/api/rpg/characters/{id}/snapshots` lists and takes them, `/{sid}` reads (with the changes)
or deletes one, and `/{sid}/revert` goes back; `/api/debug/rpg/characters/{id}/snapshots`
mirrors all but delete for the debug token.

## 3b. Seat share links

A seat link starts from the chat-share pattern (`agent/chat_shares.py`, `api/chat_share.py`),
but every share so far is read-only (their contexts grant SELECT and nothing else; even a view
count is written under `SYSTEM_CTX`). A seat link is the first one a visitor **acts** through,
so it is designed as a security path from the start:

- **Minting.** The owner mints a link for one seat of one game; only its SHA-256 is stored
  (`app.rpg_seat_links`, owner-only to mint, list and revoke), with an `expires_at`. The token
  travels in the URL fragment and is sent in a header, so it never lands in access logs or a
  `Referer`. Taking or handing off that seat suspends the link; ending the game or revoking it
  ends it, and an open stream on it is closed.
- **Reads.** The guest's context (`rpg_seat_context`, pinned to the token's hash) can read one
  row: its own link, while it is live and unexpired, or for 24 hours after its game ended so
  the page can show the ending. It has no grant on the game, the GM notes, the hidden rolls,
  the roster or the campaign, and RLS isolation tests on real Postgres prove it reads none of
  them, nor any other link. So RLS is the firewall for what the guest's context can *query*,
  but not for what the guest *sees*: the view is built by reading the game **owner-side**
  (`SYSTEM_CTX`) and narrowing it in code with an allow-list (`seat_links.guest_view`), which
  names each key that goes out (the scene, spotlight, clocks, ship, the transcript, this
  seat's sheet, each other seat's name, playbook and portrait, the GM's table name, and the
  pending decision only when it is this seat's) rather than removing the ones that must not,
  so a key added to the state later stays home until it is named there. The transcript is the
  table's, so another seat's stress or harm changing does show in it, as it would at a real
  table; another seat's sheet does not.
- **Writes.** The share context gets **no UPDATE on any game table**. A move is one INSERT
  into an append-only `app.rpg_seat_moves`, its game and seat taken from the link row, never
  from the request. The runner reads it, re-checks the link is still live, the engine
  validates it, and only the runner changes game state. A move is accepted only while the
  spotlight is on that seat (409 otherwise), one pending at a time, its text capped.
- **Cost.** Each link and each game has a turn budget, the routes are rate-limited per link as
  well as per address, and turns a guest's move starts yield the slot to the owner's own work.
- **The model.** A guest's words reach the GM and the persona seats fenced as a player's
  words, never instructions. The GM still holds hidden notes, so fencing alone does not stop
  "tell me your notes": in a game with a guest seat, the GM's and personas' prompts carry no
  owner or household context (each agent's guest-safe voice, `personas.GUEST_VOICES`, never its
  real opening paragraph). The leak test (`tests/unit/test_rpg_guest_seat.py`) is a check of
  what the prompts *contain*, with a faked model: a guest's move asks for the hidden notes and
  the real prompt, and the test checks every system prompt the GM, a persona seat and a side
  question are sent holds no agent's real opening paragraph nor the owner's name, and that the
  attack reaches each model fenced and unable to close its fence. It does not run a real model
  or judge an answer; a model can still be talked into repeating the game's own hidden notes,
  which hold nothing of the owner's.
- **Social steering (a known risk).** Within the rules, a guest is a player, and players can
  talk a GM into things: into harming other seats' characters, into ending the game, or into
  writing GM notes and NPC lines that outlive the game and reach every later game's prompts.
  The engine bounds the first two (harm only through the GM's tools, a roll's consequences
  capped by its outcome; the owner can pause, take the seat back, or revoke the link), and
  they are the owner's risk to take in inviting someone. For the third, every note and NPC
  row the GM writes in a game that has ever had a guest seat (`state.table.had_guest`, set
  when a guest is seated and kept through a revoke or take-back) is tagged
  `body.from_guest_table = true`, and every later prompt renders a tagged row's text, NPC
  name and faction inside the same `<player>` fence a guest's words get (`sheet.note_text`;
  `gm.prompt` says what the fence means there), so a steered note reads as a player's words,
  never the GM's own. The game's summary joins the campaign's story so far tagged the same
  way, and later briefs read it fenced. A known residual: harm and trauma the GM writes onto
  a character at a guest table stay on that character's sheet and reach later prompts
  `safe()`'d (one line, unable to open a tag) but not fenced. Clock names do not carry: only a
  thread clock's fill returns to the campaign, never a name a game wrote.
- **The page** is the director's view the owner picked in R0, narrowed to the one seat, on a
  public router with no owner dependency, `no-referrer` and `noindex`, with its routes and
  policies tested to 100%.
- **Built in the PWA (R5):** the guest page mounts at `/rpg/seat#t=<token>` (`frontend/src/rpg/seat/`)
  with a client of its own that calls only `/api/rpg-seat*`, the token in `X-Seat-Token` and
  stripped from the address bar (the tab keeps it in `sessionStorage` for a reload); the
  stream is read with `fetch`, since `EventSource` cannot send the header. The owner shares a
  seat from *Seats* → *Share*.

## 4. A round

1. The GM frames the scene and puts the spotlight on one seat.
2. That seat says what its character does (a persona through `declare`, the owner in the
   composer).
3. If it is risky, the GM calls `call_for_roll(seat, action, position, effect, why)`. The
   engine checks it; the seat may trade position for effect, push, or take a bargain the GM
   offers; then the engine rolls.
4. The GM narrates the result and applies consequences only through `inflict_harm`,
   `tick_clock`, `reduce_effect`, `worsen_position` and `spend`/`gain` (R2 tools over the
   engine's harm, clock, trade and purse functions), each capped by the engine; stress is never a consequence, only what a player pays to push, help or resist. The
   seat may `resist`. Between and around scenes the GM also has `create_clock`, the NPC roster
   (`npc_add`, `npc_update`), `engagement_roll`, `start_downtime` and `end_scene` (which takes
   the summary); R2 fixes the full set.
5. The spotlight moves. Every seat gets it at least once a round.

An owner seat **waits** until he moves, so a game can sit for hours and be picked up from the
phone; a persona seat answers in one turn. A waiting game holds no task and no slot: the
runner stops, the game is saved, and his move (or a resume after a deploy or restart) starts
it again from the store. Unlike a drill, which is one in-process task that a restart ends,
a game must outlive the process. A seat's turn is one `converse` call on the scheduled slot
holding only the one player tool its decision needs (`declare`, `choose_roll`, `resist` or
`help`), not a `LoopTurnExecutor` ReAct turn: a seat makes one choice, and a model that
answers badly falls back to the plain legal choice rather than stalling the game. The GM's
turn is a short tool loop (up to eight rounds) on its own kept slot; one that ends without a
spotlight or a roll hands the spotlight to the seat the round still owes.

Two rules the engine does not spell out, fixed here: resisting takes one level off the harm (a
critical takes all of it), and resistance applies to harm; a clock tick or a worse next roll
is not resisted. A consequence's severity is a budget for the roll it follows, spent across
harm, ticks and `worsen`. A roll the GM leaves unsettled (a 1-5 with none of its budget spent, or
progress unticked while a `goal` clock is open) is sent back once when the GM spotlights or
calls the next roll; told once, it may move on, since the story can pay a cost no tool names.
The first live all-AI game (2026-12-08) applied no cost and no progress in its first three
rolls, which is why. That game also showed the model's reasoning filling a 3000-token GM turn
and a 1500-token seat turn before any tool call (a cut-off seat falls back to the plain
choice), so a GM turn may run to 28000 tokens and a seat turn, a side question or table talk to 50000 (the owner, 2026-12-10, after a referee's thinking filled 8000 three turns running: the GM's is what finishes inside the box's 600 s call timeout). A GM turn cut off before it said or did anything (its thinking filled the whole turn, or it stopped mid tool call) is asked again up to twice, at low reasoning effort and told why, since on the box a cut-off turn handed the spotlight on with no word from the GM and the AI crew's turns stacked up one after another (2026-12-10); past that, an answer the adapter cannot read moves the spotlight on as if the GM had only narrated, rather than pausing the game as it did there (the adapter raises `LlmToolArgumentsError` for it); an overflow, a 4xx or a down engine would recur every turn, so they still pause it. The owner found that game's turns unplayable walls of text, with the GM narrating other crew members' actions (2026-12-08), so the table plays like a real one. The turn lengths come from real play (CRD3's Critical Role transcripts: a DM turn's median is 10 words and nine in ten are under 55; a player's median is 6; FIREBALL's Discord play is as short): the GM opens a scene in up to four short sentences, resolves a roll or answers a move in one or two, never past 60 words, in plain concrete words with the setting's terms explained; it says what is at risk before a roll, hands the spotlight on by name with a concrete choice, and never moves, speaks for or decides for any crew member but the one whose action it is resolving. A seat says what its character does in under 40 words with up to two spoken lines, or asks the GM a short question and then acts; a Traveller seat plays a fuller beat, about 60 words with up to three (`TRAVELLER_PLAN.md` §5). A seat may speak to a crewmate by name (`declare`'s `to`, which must name one crewmate alone), and outside session zero an AI crewmate answers with up to three short lines of their own, in their own voice (a tease, a worry, a disagreement, not a polite yes), before the GM goes on; in a fight it is one quick line, at most one a round, since the real table's crew shout to each other mid-round and the first all-AI Death Station game's fights were its flattest stretch (2026-12-14). This is not a turn: the move it follows still waits on the GM, since `last_live` passes over the answer. The real tables the owner compared against talk among themselves between the GM's beats, and an AI crew that only answered the GM never did (2026-12-12). Out of character too: after every third GM beat outside a fight, the quietest AI player in play (fewest lines in the last 40 entries) says one thing to the table, through the table-talk prompt (`_speak_up`, after the beat is saved, and never while a person is up next, who would wait on it): a joke, a worry, an idea, a question to another player. It is a `talk` entry to everyone, and nobody's character hears it. That 71-minute game had no table talk at all, since only the owner's talk was ever answered (2026-12-14). Each kind of call thinks at its own effort (`rpg/tuning.py` `EFFORTS`, tunable live): the GM at medium, the seats, ask-the-GM and table talk at low. The game screen's context meter sits at the composer, or on the bar of a game with no owner seat, as the agent chat's does. It shows the GM's context fill from its last call, and a tap opens a sheet with:
- each voice's fill, cache share, output and level (`state.context`, written by the runner);
- a *Show thinking* switch;
- a level picker for each kind of call.

The sheet works through `GET`/`PUT /api/rpg/thinking`, owner and debug alike. With the switch on, every GM, seat, crewmate-reply and table-talk call keeps its thinking as a `thought` transcript entry, along with the thinking behind a side question's answer. It is shown folded, in the game only. No prompt ever reads a thought back (`entry_line` has no line for one, and `last_live` and `take_back` pass over it). A guest's copy carries no text, since the GM's thinking holds the book's secrets. These levels take the place of the LLM screen's own levels for the game's calls (on Qwen4 our medium is its template's high, where the engine's high had sent xhigh). The box's engine runs an agent turn at high, and in the Death Station run the 36 GM calls that thought past 4k tokens were 56% of all decode time, while prompt re-reading was a small share. Code backs the prompts with safety nets, not targets (the owner would rather a long line run than be cut off): each GM narration is clipped at a sentence end past 800 characters and a persona's move past 600, with markdown and an echoed tool name stripped (the owner's own words are never clipped). `/debug/rpg/tuning` overrides the prompts and caps live, for trying a change on the box before it ships. A game opens with session zero, as real tables do (Critical Role's first episode: the DM sets out the world at length, then each player describes their own character): before any scene the GM sets out the world, the ship and where the crew is (its one long speech, past the usual cap), spotlights each crew member to introduce their own character, then (on a Traveller table of two or more) asks each in turn one question tying them to the next crewmate round the table (how they met, what one owes the other, what gets on their nerves: the rulebook's connections), and only then gives the job (who hired them, the pay, the catch), creates its goal clock and frames the first scene. A new place or person gets two or three sensory sentences, an NPC a face and a manner; the story never talks about clocks or rolls (the screen shows them), the handoff is said once (a spotlight ask is dropped when the GM's own last line already handed off to that crew member: they are the last crew member spoken to by name at the start of one of its closing two sentences and the line either names them last or ends on a question with no other crew member named after it, or they are the last crew member named and it hands them the turn or ends on a question that names them; a framed scene's text is never narrated again, the tool telling the GM the players have already read it), and a goal clock is at least six segments so one roll never ends a job (the owner's first game ended its job in two rolls on a four). The fiction is hard science fiction (the owner, 2026-12-09, after crystals that hummed and a scan heard through the hull): vacuum carries no sound, ships move by burning fuel and shed heat, sensors see specific things (radar, infrared, radio, X-ray), hiding works as it really would, and gear has an engineer's name, never invented science.

## 4a. Scene pictures

The box paints what the crew sees while the GM plays (owner, 2026-12-13: "does Vesper start
showing renders of scenes… is there a toggle for it?", then "we definitely need a toggle").
Three things ask for one, each through the shared render core (`image_gen/render.py`, FLUX.2
[klein], wide at the 768 preset, 768×448, beside the language model or refused, never evicting
it):

- **A new scene.** Every `frame_scene` paints its place, under the framing line: the GM's own
  `picture` of it (where it is, in orbit or aboard or on a surface, the light, what is in
  view), else what its framing text shows. That picture becomes the scene's `look`, and every
  later picture in the scene is painted in that place. A new scene is the GM's new place, so
  this is the "picture per location".
- **A big moment.** While a game's pictures are on, the GM (either ruleset) is offered
  `show_picture(what)`, and both GM prompts name it: whenever a person, creature, ship or room
  that matters first comes into view, one a turn at most, never for a scene it just framed. It
  is not in the tool list at all when pictures are off or the box can't paint, so the GM never
  narrates a picture that will not come.
- **Something new comes into view by itself.** `npc_add`, `start_combat` and
  `start_space_combat` each paint the turn's newest narration unless the GM asked for its own
  picture that turn, and a game in play with no picture for `QUIET_BEATS` (8) GM narrations
  paints its newest one. A runner's notice and a line of pure talk neither count nor paint, a
  call with no new narration of its own paints nothing, and `npc_update` can set a `look`. The first all-AI Death Station game (2026-12-14) never called `show_picture`, and
  its third scene ran 65 minutes with no picture.
- **The owner asks.** *Picture this*, under the GM's newest words on the play screen, paints
  what those words show (or `what`, from the API), whatever the game's switch says. A runner's
  notice or a line that is all talk shows nothing, so the line before it is painted.

What the painter is asked for (`rpg/pictures.py` `picture_prompt`) is built, never the raw
narration: the house style first (the crew portraits' own painterly look, owner 2026-12-14:
"I like the style it painted the characters in"), the scene's place, what is seen with its
spoken lines and its questions to the players dropped (`visible`), then the look of each person
named in it, up to three (`look_book`: each crew member's saved look, and each NPC's table-row
`look` from `npc_add`, else what the crew knows of them), and a line forbidding lettering. Never
the scene's title. In that game a title, "The Silent Calendula", was painted as calendula
flowers, a ship in orbit as an airliner in a hangar, and a line that was all dialogue as two
strangers in a diner; the same four, re-rendered on the box from prompts built this way, each
showed the right place and people (2026-12-14).

Faces and rooms stay the same from picture to picture (owner, 2026-12-15). A picture with a crew
member named in it, or a later picture in a scene already painted, is an edit with klein's edit
model rather than a plain picture. Image 1 is the scene's first ready picture still standing
(not one under words the GM took back, and never an owner's ask, whose words may be elsewhere), which it is told to show again from a fitting angle, or
a blank wide canvas for a new place. The first, not the newest: each edit of the one before would
carry its drift on through a long scene. Then come the
portraits of the crew named (`face_book`: each seated character's portrait), up to three; the
edit takes three images in all, so three faces share two images, two side by side. The prompt
says which image is whom, then the plain prompt follows. It paints at the edit's `tiny` budget
(688x400): about 9 s on the box against the plain picture's 11 s. The edit was tried on the box
first (`POST /api/debug/image/edit-probe`): a room re-drawn from a new angle, faces held from
head-and-shoulders portraits, and two portraits in one image both held. With no edit model, no
one with a portrait in view and no earlier picture of the place, or a portrait or picture gone
or damaged since the ask, the plain picture paints as before. NPCs have no portraits: they are painted from
their looks alone. A game whose setting pack has an `art.look` line paints with it right after
the house style, a scene the GM frames at one of the pack's painted places starts from that
place's picture as image 1, and with an image slot free a pack mood picture rides last for its
colors and light (`RPG_PACK_ART_PLAN.md`).

Pictures live beside the game, never in its transcript: `app.rpg_pictures` (migration 0300,
owner-only with FORCE RLS) holds one row per picture with the transcript line it shows under
(`at`), why it was painted (`scene`, `moment`, `asked`), the prompt, and the WebP's key in the
`rpg-pictures` blob namespace once `ready`, or the reason once `failed` (no room beside the
model, no model downloaded, the render stopped). So a render that takes a minute cold never
waits on the game's lock, and no prompt ever reads a picture back. One picture paints per game
at a time; a GM trigger while one paints is skipped, and an ask is a 409. A picture a restart
cut off is marked failed at boot. Deleting a game deletes its pictures' files.

The game's switch is `rpg_games.pictures` (on by default), a column rather than a key in
`state` because the runner rewrites `state` every turn: the play screen's **pictures** button
(header or bar, "On"/"Off") sets it at once, and it takes effect from the GM's next turn. A
guest's seat page shows no pictures yet.

| Route (owner, and the same under `/api/debug/rpg`) | Does |
|---|---|
| `GET /api/rpg/games/{id}/pictures` | `{available, on, painting, pictures: [{id, at, source, status, reason, url, created_at}]}`; `url` only once ready. The play screen polls it beside the game. |
| `PUT /api/rpg/games/{id}/pictures/on` | `{on}`: the game's switch. |
| `POST /api/rpg/games/{id}/pictures` | `{what?}` → 202 and the `painting` row. 409 while one paints, 503 when the box can't paint, 422 before the GM has spoken. |
| `GET /api/rpg/games/{id}/pictures/{picture}/image` | The WebP, cached for good under its versioned URL. |

## 4b. Voiced play

The table can be read aloud on the box's Kokoro, each speaker in a voice of their own (owner,
2026-12-14: Vesper and each character get their own voice settings, Vesper gets a few male and
female voices for NPCs, a toggle turns it on or off, and each player gets a "narration pitch"
and a "speaking pitch"). `rpg/voice.py` holds the rules:

- **Vesper** reads all narration, in her voice, pitch and speed. She also reads any quoted
  line with nobody named near it. Vesper and each crew character can take any box voice:
  Kokoro, a named Qwen3 voice, or one the owner cloned or designed (owner, 2026-12-31). The NPC
  pools stay Kokoro's, sorted by its accent prefixes. The speech service runs one Qwen3 model
  at a time, so a cast that mixes a named Qwen3 voice with a cloned one waits a couple of
  seconds for the swap between their lines.
- **Made voices** (owner, 2026-12-31: "RPG voices should go through the new engine and we
  should be able to auto-generate using the described voices to make NPCs and characters").
  Anyone who speaks at a voiced table with no voice of their own gets one made
  (`rpg/voice_maker.py`): Vesper until the owner locks hers, a crew character with none chosen,
  and an NPC still on a pool voice. The model describes a voice from who they are (Vesper's
  part, the sheet's voice and look, the NPC's notes), VoiceDesign speaks a sample, and the
  sample is kept as one of the owner's voices (`app.voice_clones`, named "<name> (RPG)"), so
  Base speaks them in exactly that voice from then on. Every made voice runs on Base, so a
  table of them never waits on a model swap; until theirs lands, each speaks in their Kokoro
  voice, which runs on the CPU. One voice is made at a time, under the puppets' hold, and a
  voice the owner picked meanwhile is never overwritten. Each character's Voice section, Vesper's
  in Voices, and each NPC's row in the game's **Cast** sheet pick a saved voice, or open Add a
  voice on Describe (the character's details already written) or Record.
- **A crew character** has a voice and two pitches. On their turn, what they say they do is
  read at the narration pitch, and anything in quotes (or a line marked `said`) at the speaking
  pitch. A character nobody has voiced yet gets a voice from the NPC pools that is not
  Vesper's, the same one each time.
- **An NPC** who speaks for the first time gets the least-used voice of their pool, female or
  male, and keeps it for the rest of the campaign (`rpg_campaigns.npc_voices`, migration 0302),
  even if the pools change later. The GM gives the gender in `npc_add`'s `voice`, which is
  kept on the GM's hidden row. For an NPC added without one (older games, a pack's cast), the
  gender is read from the pronouns in the sentence that names them, plus a pronoun opening the
  next sentence when nobody else was named. Failing that, the NPC draws from both pools.

The GM writes plain prose, so the speaker of a quoted line is worked out from names, with no
model call. The rules are tried in order:

1. A tag right after the line names the speaker, when the name sits just before or after a
   said-verb (`"Hold it," Sela says.` or `says Sela`). A tag that opens on a pronoun (`she
   says, turning to Dax`) is skipped, and so is a beat such as "laughs".
2. Otherwise, the first NPC named in the sentence before the line.
3. Then the last NPC named earlier in that paragraph.
4. Then the NPC who spoke last in the same entry. A crew member is never carried over like
   this (only their own tag reaches them), and no NPC is carried over a crew member's line.
5. Then the first NPC named in the sentence right after the line, unless that sentence is a
   tag.
6. Then the last NPC named anywhere before the line in that entry, unless a crew member said
   the line before.

A name counts in full, or by any word of it (three letters or more, not a title) that names
only one speaker. Single quotes count as a line only when the line opens on a letter and
closes on punctuation, so "'til" and "the Makers' gate" stay prose. Struck lines, rolls, table
talk and thinking are never read. Long narration is cut at sentence ends into renders of up to
300 characters, so the first words come back quickly. A read covers at most 60 lines or 20,000
characters, and only a line's first 64 quotes are found as lines. Names are found once per line, so a long or hostile
line can't stall the api.

The settings are one owner-only `app.settings` row (`rpg_voices`). The **Voices** sheet
("Voices: Vesper and NPCs", on the RPG home under the games and at the top of a game's context
sheet) holds only the table's own voices: Vesper's voice, pitch and speed, and the two NPC
pools as chips (a pool keeps at least one voice). A character's voice is set on their own
profile, never there (owner, 2026-12-14: "a characters voice should be set from it's
profile"). The **Voice** card on their sheet, below Current appearance, and on their card
opened from a game's seat strip, holds their voice and two pitches. Its **Test** button plays an
action at the narration pitch, then a line at the speaking pitch. The game's switch is `rpg_games.voice` (off by
default, a column like `pictures`). The play screen's **Voice** button turns it on. That reads
from the GM's newest line, then each new line as it lands, one render ahead. While it speaks,
the button shows who is talking. A game opened with Voice already on waits for a tap ("Tap"),
because phones refuse sound that no tap started. The audio itself comes through `GET
/api/brain/tts`, which applies the owner's pronunciations and the box's pitch effect. Voice
plays on the owner's device only: a guest's seat page is not read aloud yet.

| Route (owner, and the same under `/api/debug/rpg`) | Does |
|---|---|
| `GET /api/rpg/voices` | `{gm: {voice, pitch, speed}, npc: {female, male}, characters: [{id, name, voice, narration_pitch, speaking_pitch, chosen}]}`. |
| `PUT /api/rpg/voices` | Any of `gm`, `npc`, `characters` (by id, null for back to default), each part replaced whole. 422 on a bad voice id, pitch (±12) or speed (0.5 to 2). |
| `GET /api/rpg/games/{id}/voice?start=n` | `{available, on, next, lines: [{at, parts: [{who, voice, pitch, speed, text}]}]}` for up to 60 lines from `n`. It gives a first-time NPC their voice. |
| `PUT /api/rpg/games/{id}/voice/on` | `{on}`: the game's switch. |

## 5. Keeping a long game straight on a local model

- **The state sheet is code-rendered** into every GM and player turn: characters, stress,
  harm, clocks, ship, credits, the NPC roster (the GM's copy only), the current scene and spotlight. The model never has to
  remember a number.
- **The GM keeps the whole session in a kept slot of its own** (`rpg-gm-{game}`), as the
  drill's world agent now does (`drill/world.py`, PR 2014): with only its last eight answers in
  view, the world contradicted a camera view it had written hours before. Each GM turn is
  rendered from the transcript followed by the state sheet; past 60,000 characters the oldest
  entries give way to the scene summaries so far. Between calls the runner keeps each GM and
  seat chat as sent and adds one message (the story lines since, then the sheet as it stands),
  so the prompt grows only at its end and the slot's cache holds the rest. A take-back, a fold,
  a changed prompt or tools, or 60k characters of growth start a fresh chat (`PROMPT_CACHE.md`). Rebuilding from the transcript is what lets a
  game resume after a restart with nothing but the store. Between sessions the GM writes a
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

The game's **setup** lives in the owner's **JCampaigns** repo (2026-12-08): each setting's
pack, a `canon.md` for its world, plot outlines by stage, and pre-made characters. Campaigns
in play, and characters once played, are not kept there: they live on the box (owner,
2026-12-08). That repo is the source of truth for the setup, as the Bleepbloop lore is for the Minecraft
world: JBrain2 holds the code and a copy of each pack it ships, and when they disagree the copy
here is fixed to match.

A setting is a YAML pack under `rpg/settings/`, like the drills' scenarios: the premise, the
factions, places, the crew's ship, the playbooks (Pilot, Mechanic, Medic, Face, Muscle,
Hacker, in our own words), the starting job hooks, and the GM's hidden notes. R1 ships one
original setting; more are R4.

Published plots are mostly closed even where the rules are open (Cepheus Light marks its
storylines, places and characters as product identity). Openly licensed ones the owner could
play (2026-12-08): *Non-Retrieval Companion* (Raymond Towers, CC BY) and *Opera*'s starter
adventure (CC BY-SA). The owner turned Non-Retrieval down once he read it (2026-12-08): it is
straight military sci-fi, and he wants spaceship sci-fi like Kestrel Reach's salvage crew. So
R4 deepened Kestrel Reach with plots for every stage first; a pack may carry a `credit` line
for any openly licensed conversion that comes later. An adventure the owner owns but that is not
openly licensed is never committed: R4 lets him load a pack from his own files into the box's
storage, so it stays private to the box. Such a pack is untrusted input: read with
`yaml.safe_load` under a size limit, through the storage abstraction, and fenced as data in the
GM's prompt (`sheet.setting_block` wraps a private pack in a `<setting_pack>` fence it cannot
close), since it is text the owner did not write. The Bleepbloop lore stays Minecraft canon and is not reused here
unless the owner asks.

A published campaign the owner owns (2026-12-09: Mongoose's *Singularity* for Traveller, his
copy, loaded only into his box) needs more than one pitch per game. Its later chapters' secrets
must not reach the GM in the first session, and its recurring people must keep their names and
aims across games. So a starter hook or plot may carry its own hidden `gm_notes`, which reach
the GM's sheet only in that game (the brief's `plot_notes`, never its `plot`, which the table's
side questions read), and a pack may carry a `cast` (`id, name, faction, known, wants, notes`)
that a hook or plot names by id. Building the game seeds that cast into the campaign's NPC
roster as `npc_add` would write them (`sheet.npc_key`), once: someone already on the roster
keeps what play has made of them. A cast member with nothing `known` gets only the GM's row, so
the table does not see a name before meeting it; the GM's first `npc_update` with `known` puts
them on the table's roster.

## 8. Store and routes

`app.rpg_characters` (the roster, §3a), `app.rpg_campaigns` (the setting, the stage, the characters enrolled, the ship,
factions and the summaries so far) and `app.rpg_games` (one row per game: its seats, the
job's state, the shared transcript with every roll), both owner-only, each with its RLS
isolation test. Anything one seat must not see lives in rows of its own, never inside those
rows, so a share policy can leave it out (§3b): `app.rpg_gm_notes` (hidden notes, the NPC
roster, plot threads, with a visibility column) and, with the seat links in R5, `app.rpg_seat_moves` (each seat's
moves, by seat). A game row is rewritten
after every turn like `app.drill_runs`, but never pruned: `drill_runs` keeps only its newest
50, and a saved game or campaign must not vanish that way. Deleting a game is the owner's act. A game is never a chat session. Owner routes start,
pause, resume, take or hand off a seat and act for the owner seat; debug routes
(`../runbooks/DEBUG_ACCESS.md`) read a game and run AI-only games headless for tuning. These
routes are a security path: their scope checks are tested to 100%.

## 9. Waves

| Wave | What lands |
|---|---|
| **R0** ✅ | This plan and three PWA mock directions (`../mocks/rpg/`), per the GUI gate. The owner picked **C, the director's view**, with the main agent chat's composer (`Omnibox`) in place of the mock's own (2026-12-08). |
| **R1** ✅ | The rules engine (`rpg/engine.py`) with downtime and advancement, the setting-pack loader and one setting with its starter hooks, the creation rules, and the store (the character roster, campaigns, games and GM notes) with their RLS tests. Pure code and tests, no model. Landed: `rpg/engine.py`, `rpg/setting.py` with `settings/kestrel_reach.yaml`, `rpg/store.py`, migration 0281. |
| **R2** | Built in parallel with R3 and R4 against §11. The character intake (§3a), and the GM and player agents over the engine: prompts, the tool set, the runner (spotlight, owner seat blocks, AI seats play), the state sheet, summaries, owner and debug routes. AI-vs-AI games run headless from the debug API and are read back to tune the prompts, as the drills were. Landed so far: migrations `0282` (§11's R2 migration) and `0283` (a pending roll's boards are invisible to a read-only transaction, so the debug SQL console cannot read them); B's scene loop and AI seats (`rpg/table.py`, `rpg/sheet.py`, `rpg/runner.py`, `rpg/tools/`, the GM and player prompts, `api/rpg_games.py`); A's roster routes and portraits (`api/rpg_characters.py`, `rpg/portrait.py`) and the intake (`rpg/intake.py`, `rpg/intake.prompt`). |
| **R3** 🟡 | The PWA to the picked mock, C, with the chat's `Omnibox` composer (the launcher tile, the character roster with portrait upload and the intake, campaigns and games, seat setup, the play screen and the owner's controls), then the early stage for real: the owner plays starter games and the bugs they find are fixed. Landed: the launcher tile, the games list, the play screen (director's view, the omnibox composer, Pause, take and give back a seat) and the dice sheet; then, to mock D (`docs/mocks/rpg/hub-d-campaign.html`), the RPG home, the campaign hub, downtime, seat setup, the character page with portrait upload and advances, and the intake chat, every list on a swipe rail, and *Ask* in the play composer, a private out-of-character question to the DM (`frontend/src/rpg/`, `screens/RpgScreen.tsx`, `api/mockRpg.ts`, `api/mockRpgCampaign.ts`). The client calls the §11 routes; outside `dev:mock` it is on the real backend wherever those routes have landed. Seat share links shipped with R5 (the owner's *Seats* → *Share* sheet, the guest seat on the play screen). Still to come: the early stage played for real. |
| **R4** | The mid and end stages and one-offs: the GM building games from campaign state, plot threads, multi-session pacing, the arc and its finale, and a campaign recap the owner can read. Then more settings and private setting packs loaded from the owner's files. Landed (backend): `rpg/campaign.py` (stages, threads, `brief`/`after_game`, downtime, advancement, recap, the private-pack library), `api/rpg_campaigns.py` with its debug mirror, and Kestrel Reach's `plots` (two mid games, two end arcs, two one-offs). Still open: the campaign screen (C), the GM's use of the brief (B), and a second setting. |
| **R5** ✅ | Seat share links (§3b): the link table and its share-context RLS policies, the public seat router, and the one-seat page. Reviewed by a second, security-only agent before merge. Landed (backend): migration `0285` (`app.rpg_seat_links`, owner-only to mint, list and revoke, with a guest SELECT pinned to the token's hash while the link is live; the append-only `app.rpg_seat_moves`, guest INSERT only, its link, game and seat checked in the policy; a trigger that ends a game's links when it is saved `done`), `rpg_seat_context` in `db/session.py`, `rpg/seat_links.py` (the store and the guest's view, built owner-side by naming what goes out: no other seat's sheet, no GM note, no board), `api/rpg_seat_links.py` (the owner's mint, list and revoke under `/api/rpg`; the guest's read, stream, portraits, move, choose, pick and help under `/api/rpg-seat`, token in `X-Seat-Token`, rate-limited per address and per link), and the `guest` seat kind in `table.py` and the runner, which waits on it as on the owner's and applies its moves the same way. A table with a guest hears each agent's guest-safe voice (`personas.GUEST_VOICES`), never its real opening paragraph, and a guest's words reach the GM and the persona seats fenced. Landed (PWA): the one-seat page at `/rpg/seat#t=<token>` (`frontend/src/rpg/seat/`), the owner's share sheet (`rpg/ShareSeatSheet.tsx`) and the guest seat on the play screen, with *Take back* for a seat whose link expired or spent its turns. Hardened on review: a stream's place is checked and taken in one step, so guests never take the owner's; Caddy caps the guest POST bodies; a move's turn is counted at its claim and refunded if refused; the runner re-checks the link under the game lock; a guest seat comes back mid-roll on fresh dice; an ended link reads the ending for 24 hours; GM notes written at a guest table are tagged and read fenced. |

## 10. Open decisions

- **Slot sharing.** Decided for the parallel build (§11): one long run at a time across
  drills and games, the second waiting (`queued`).
- **A referee pass.** A second, cheap model check that flags narration contradicting the roll
  ("you slip past unseen" on a 2). Proposed: log the flag in R2, decide in R3 whether to show it.
- **Speed of AI-only games.** Proposed: no artificial pacing, but a budget: a session ends at
  a turn cap (proposed 120) or two hours, whichever is first, so an AI-only game never holds
  the scheduled slot from the owner's own tasks. The owner can pause it at any time.

## 11. The contract for building R2–R4 in parallel

The owner asked (2026-12-08) for R2, R3 and R4 to be built at the same time, in separate
threads. Each thread builds against this section, not against another thread's code. A thread
that needs the contract to change edits this section in its own PR and messages the threads it
affects. It never works around the contract on its own side.

### Who owns what

| Thread | Owns (new files) | Reads but does not change |
|---|---|---|
| **A: intake and portraits** | `rpg/intake.py`, `rpg/intake.prompt`, `rpg/portrait.py`, `api/rpg_characters.py`, the `rpg-portraits` blob namespace (WebPs by digest, the digest in `rpg_characters.portrait_key`) and the `rpg.persona_portraits` setting | `engine.new_character`, the character methods of `store.SqlRpg` |
| **B: scene loop and AI seats** | `rpg/runner.py`, `rpg/sheet.py` (the state sheet), `rpg/tools/`, `rpg/gm.prompt`, `rpg/player.prompt`, `api/rpg_games.py` (owner and debug routes), the R2 migration | `engine`, `store`, D's `campaign` hooks |
| **C: the PWA** | `frontend/src/rpg/`, `frontend/src/screens/Rpg*.tsx`, the `rpg*` methods in `frontend/src/api/client.ts`, `frontend/src/api/mockRpg.ts`, the launcher tile | everything in `backend/` |
| **D: stages, downtime and settings** | `rpg/campaign.py` (campaign state, stage moves, plot threads, downtime and advancement, recaps, one-offs), the setting packs after Kestrel Reach, the private-pack loader, `api/rpg_campaigns.py` | `engine`, `store`, B's `runner.create_game` |

**Shared files.** `engine.py`, `setting.py`, `store.py` and `backend/src/jbrain/main.py` are
shared. A thread may add a function, add a router line, or add a **keyword-only parameter with
a default** to an existing function. It must not change an existing parameter, return value or
JSON key.

**Migrations.** Only **B** writes a migration in this round. It holds everything the other
threads need, which is listed below, so that no two threads race for the same Alembic head.

### B's R2 migration

- **`app.rpg_hidden_rolls`** `(id, game_id, pending_id, boards jsonb, picked jsonb, created_at)`
  is owner-only FORCE RLS, with an FK to the game (deleting the game takes its boards) and one
  row per `(game_id, pending_id)`, so a retried choose cannot deal a second set. It holds the
  shuffled faces of an owner roll while the game waits. **No route reads it.** The game read,
  the stream, and the notes, campaign and recap reads never join it, and a test checks that no
  response body contains a board, save the pick response's own just-tapped one (`faces`).
- **`app.rpg_intakes`** `(id, messages jsonb, proposal jsonb, setting text, created_at,
  updated_at)` is owner-only, for A. An intake left alone for 7 days is pruned.
- **`app.rpg_gm_notes.kind`** gains `roll_log`, which B uses for the engine-RNG audit of
  persona rolls.

Each new table comes with its RLS isolation test.

### The game state (`app.rpg_games.state`)

B writes it, C renders it, and D reads it. Every key is always present (empty, not missing):

```jsonc
{
  "version": 1,
  "scene": {"title": "str", "number": 1, "summary_so_far": "str"},
  "spotlight": {"seat": "s1", "since": "iso8601"},        // null between scenes
  "seats": [{
    "seat": "s1",                                          // stable id, s1..s4; "gm" for the GM
    "kind": "owner|persona|guest|empty",                   // "guest" only through a seat link (R5)
    "persona": "jerv",                                     // persona seats and the GM ("game_master") only
    "character_id": 12,                                    // crew seats only
    "sheet": { /* engine.Character.to_dict(): name, playbook, actions, stress, trauma, harm, xp, abilities, dead */ }
  }],
  "clocks": [{"id": "c1", "name": "str", "segments": 6, "filled": 2,
              "kind": "threat",                            // or "goal"; may be absent (below)
              "thread_note_id": null}],                    // set when the clock mirrors a campaign thread
  "ship": { /* engine.Ship.to_dict(): name, hull {name, segments, filled}, systems, credits, heat */ },
  "pending": null,                                         // or one pending decision, below
  "queued": false,                                         // true while waiting for the slot (§10)
  "budget": {"turns": 0, "turn_cap": 120, "started_at": "iso8601"}
}
```

**`table`** is one more key, the runner's own bookkeeping, which clients ignore: the roll whose
consequences the GM may still apply (`open_roll`: its severity budget left and the progress it
earned), the seats the spotlight still owes this round, the edges `worsen` left on a seat's next
roll, and a consequence or roll held while a seat answers.

The NPC roster, plot threads and GM notes are **not** in this blob. They are `app.rpg_gm_notes`
rows (§8), so a seat link can be kept away from them. An NPC is **two rows**: a `gm` row (what
they want, their clock) and a `table` row (what the crew knows), linked by `body.npc`.

**`pending`** is the one thing the game is waiting on. Every type carries `id` and `seat`:

```jsonc
{"type": "move"}                                                     // the seat says what it does
{"type": "roll", "roll": "action", "action": "fly", "position": "risky", "effect": "standard", "why": "str",
 "stage": "choose",                                                  // then "pick"
 "options": {"push": true, "bargain": "str|null", "trade": ["effect", "position"], "help_offers": ["s2"]},
 "pool": null, "sides": 6, "picks": null, "picked": 0}               // pool and picks filled in at "pick"
{"type": "roll", "roll": "resist|vice", "attribute": "prowess", "consequence": "str",
 "stage": "choose"}                                                  // "choose" asks whether to resist at all
{"type": "help", "for_seat": "s3", "action": "sneak"}                // offer help to another seat's roll, 1 stress
{"type": "downtime", "left": 2}                                      // between games, from D
```

The board's shape is fixed only **after** the choice. At `stage: "pick"`, B sets `pool` to the
final pool (push, bargain and help included) and `picks` to the number of boards (2 when the
pool is 0, as in `hidden_roll`). `picked` counts the taps so far, so a reloaded page resumes in
the right place. The faces never appear in `state`.

**Who picks dice.** The owner picks his own dice for every roll his seat makes: action,
resistance and vice. The engine gains `picked: HiddenRoll | None = None` on `resist` and
`indulge_vice` for this (the keyword-only rule above). Engagement rolls and persona seats use
the engine's RNG.

### The transcript (`app.rpg_games.transcript`)

The transcript is append-only, and each entry is one of these:

```jsonc
{"t": "narration", "seat": "gm", "text": "str", "at": "iso8601"}
{"t": "speech",    "seat": "s2", "text": "str", "at": "iso8601"}     // a persona or the owner, in character
{"t": "roll",      "seat": "s1", "roll": "action|resist|engagement|vice",
                   /* ActionRoll.to_dict() for an action roll; dice, kept and outcome for the rest */
                   "picked_by": "owner|engine", "at": "iso8601"}
{"t": "change",    "kind": "harm|stress|trauma|clock|ship|credits|heat|xp", "seat": "s1", "detail": {...}, "at": "iso8601"}
{"t": "scene",     "number": 2, "title": "str", "at": "iso8601"}
{"t": "end",       "summary": "str", "at": "iso8601"}
```

`outcome` is `engine.Outcome`'s value: `critical`, `success`, `partial` or `bad`. C colors it as
in the dice mock: critical and success green, partial yellow, bad red.

### Owner routes (B's `api/rpg_games.py`, under `/api/rpg`)

| Route | Does |
|---|---|
| `GET /personas` | Lists `[{name, label}]`, the personas a seat or the GM may use: JBrain's owner-selectable agents (Jerv first) and `crew`, a seat that plays its roster character from the character's own story with no JBrain agent's voice (not a GM). The server refuses any other name, because `agent_for` falls back silently. |
| `GET /games?campaign_id=` | Lists games (`GameRow` without the transcript). |
| `GET /games/{id}` | Returns the game, its state and the transcript. Accepts `?after=<index>` for the tail: `transcript` then holds entries `index + 1` onward. |
| `GET /games/{id}/stream` | SSE. Pushes `{"index", "entry"}` per transcript entry, and `{"state"}` when the state changes. |
| `POST /games` | Creates the game in `setup`, through `runner.create_game` (below). |
| `POST /games/{id}/start` · `/pause` · `/resume` | Runs, pauses or resumes the game. A new game sits in `setup` until started: the PWA starts it when its game screen opens (a failed start shows why, beside a Start button), and the games list marks one "Not started" with a start action. Starting or resuming a game already under way answers its status, never an error, and a game saved as playing with no run behind it is run again. |
| `POST /games/{id}/move` | `{pending_id, text}`: the owner's action, which ends his turn. |
| `POST /games/{id}/say` | `{pending_id, text}`: a line in character on the owner's turn that does not end it (the composer's Say), so he can talk and then act, as at a real table. |
| `POST /games/{id}/roll/choose` | `{pending_id, push, bargain: bool, trade: "effect"\|"position"\|null, help: "s2"\|null}`. For a resistance roll, `{pending_id, resist: bool}`. |
| `POST /games/{id}/roll/pick` | `{pending_id, section}` → `{"face": 4, "faces": [2, 4, 6, 1, 5, 3], "done": false}`. `faces` is the board just tapped, in section order, so the die can show every face with the pick highlighted (owner, 2026-12-08); a board no tap has opened never leaves the server. The last pick returns `{"face", "faces", "done": true, "roll": <transcript roll entry>}`. |
| `POST /games/{id}/help` | `{pending_id, help: bool}`, the owner's seat answering a `help` pending. |
| `POST /games/{id}/ask` | `{text}` (1-4000 chars) → `{"answer": "...", "retracted": bool}`. **Ask the DM** (owner, 2026-12-08): an out-of-character question about the rules or the world, asked at any time, whose seat or turn it is or not, and never a turn. The GM answers privately (nothing is written to the game; the answer exists only in the response) from what the table can see: the transcript, the crew's sheets, clocks, table-visible NPCs, the job's pitch, the setting without its GM notes, and the asking player's own character's story. It never sees the GM's hidden notes, NPCs' secret wants or the setting's GM notes, so it cannot spoil past where the players are. **Taking it back** (owner, 2026-12-10): while the game waits on the owner's move, the GM is offered a `take_back` tool; when the question shows its last words were its own mistake it calls it, the table appends a `{"t": "retract", "of": [indices], "why"}` entry, the pending move is cleared and the GM's turn runs again with the reason, and `retracted` is true. Only the GM's narration since the last other entry comes back: a roll, a change or a scene stands. The struck entries stay in the record but no prompt reads them again. Refused (the table moved on since the question read it, or nothing but dice to take back), the answer still stands. One question at a time per game (409 while one is answering); it reads without the game's lock, so a GM turn in flight never blocks it. |
| `POST /games/{id}/end` | Ends the game (the GM's `end_game` tool does the same). Sets `done`, then does the write-back below. |
| `POST /games/{id}/seats/{seat}/take` · `/hand` | The owner takes a seat from a persona, or hands it to one with `{persona}`. |
| `DELETE /games/{id}` | Deletes the game, as the owner. |

A clock may carry `kind`, which says how it fills: a `threat` (and the hull) only as a
consequence, a `goal` only as the crew's progress, so a success cannot be spent pushing a
danger along. The GM's `create_clock` makes threats unless told otherwise; a clock with no kind
(one D copies in from a campaign thread) takes either.

`take` and `hand` answer **409** while that seat is part way through picking dice, so handing a
seat away cannot reroll dice the owner has already seen. A route never waits out a model turn
in flight: past a few seconds it answers 409 ("try again"). The stream takes the same `?after=`
as the read, answers 404 for no such game and 429 past eight open streams on one game, and ends
after 30 minutes; the client reconnects with `?after=`.

A second `start` or `resume` of a game already playing answers **422**. A session's two
hours count only the time the game runs, never hours it waits on the owner or behind a drill.

Each owner move route returns **409** when its `pending_id` is not the current one, **422** for
a move the rules refuse (with the reason), and **404** for no such game. `roll/choose` answers
`{"result"}`: `pick` (tap the boards), `rolled`, `help` (a helper must answer first) or
`applied` (an unresisted consequence landed).

`start`, `resume`, `move` and the debug `run` all follow §10's slot rule, which is now decided:
a second long run **waits**. The route returns 202, the game shows `queued: true`, and it starts
when the slot frees.

`/debug/rpg/...` mirrors these routes for the debug token, plus `POST /debug/rpg/games/{id}/run`,
which plays an all-persona game headless, and `/debug/rpg/tuning`, which overrides the GM, seat
and ask prompts, the length caps and each call's reasoning effort live from `app.settings` (`rpg/tuning.py`), so a prompt is
tuned against real runs without an Update; the shipped `.prompt` files stay the defaults.

**`runner.create_game(ctx, campaign_id, *, kind, title, gm_persona, seats) -> int`**. Each entry
in `seats` is `{"seat", "kind", "persona"?, "character_id"?}`. The function:

- refuses `guest`: a guest's seat is made by minting its link (§3b), which seats the character
  first;
- refuses a persona that is not in `/personas`;
- refuses a character that is not enrolled in the campaign;
- refuses a game with fewer than two filled crew seats;
- refuses a kind that the stage does not allow (`KINDS_BY_STAGE`).

D calls this function for the games it builds.

**The write-back.** When a game ends, **B is the single writer**. It saves the game `done`,
copies each seat's `sheet` back to `rpg_characters`, then calls D's
`campaign.after_game(ctx, campaign_id, game_id)` (`app.state.rpg_campaigns`), which is
idempotent per game. These are separate store calls, not one transaction, so the state marks
its progress: `table.sheets_written` once the sheets are copied (a redo never copies them
again, since the character may have played on in another game since) and `table.written_back`
once the hook has run. A game left `done` without `written_back` (a crash, a failing hook, or no
campaign service yet) is finished by `end` or at the next boot. The write-back runs as its own
task, one per game, which a pause, an end or a shutdown waits for rather than cuts off. That call moves the ship, credits, heat and
the clocks marked `thread_note_id` into the campaign. For a one-off, it moves no arc clock (§6).

### Seat link routes (R5, `api/rpg_seat_links.py`)

The owner mints with `POST /api/rpg/games/{id}/seats/{seat}/link` `{hours: 1-168 = 24,
turn_budget: 1-200 = 40}` → 201 `{link_id, token, expires_at, seat, turn_budget}`, the token
in that response only; a crew seat holding a character becomes `guest`, and a second link for
it revokes the first. `GET /api/rpg/games/{id}/links` lists them (status `live`, `suspended`,
`revoked`, `expired` or `ended`, never a token) and `DELETE /api/rpg/links/{link_id}` revokes
one, giving its seat back to the owner. `take` and `hand` suspend a seat's link; ending or
deleting the game ends it.

The guest's routes are public, with the token in `X-Seat-Token`: `GET /api/rpg-seat` (the
game, the seat, `you` with its sheet, `table` with the GM first (`{seat: "gm", kind:
"persona", name: <its table name>, playbook: null, portrait_url: null}`) and then every filled
crew seat's name, playbook and portrait only, the scene, spotlight, clocks, ship, `queued`,
`pending` when it is this seat's, the transcript from `offset`, `turns_left`; `?after=` as the
owner's read), `GET /api/rpg-seat/stream` (`?after=` too; the owner stream's index events, and
`{"state": <the read's view without the transcript>, "status"}` per state change, ending with
`{"error": "link closed"}`, or right after the state that shows the game `done`), `GET
/api/rpg-seat/portrait/{character_id}` for a character at that table, and `POST
/api/rpg-seat/move`, `/choose`, `/pick` (`{face, faces, done, roll?}`: the tapped board's
faces, as the owner's pick answers, never a board not yet tapped) and `/help` in the owner
routes' shapes, text capped at 2000 and the body at 64KB by Caddy. A link that is not live is
one 401 whatever stopped it, except that for 24 hours after its game ended the read, stream
and portraits still answer (every act is still 401); a decision not this seat's or not
current, or a move already in flight, is 409; a spent turn budget (`"... used all its
turns"`) or a rate limit is 429, and only a dead link is 401, so the page drops its token only
then. Only a `move` counts a turn: counted when the move is claimed, in the transaction that
locks the link, and given back if the move is refused.

### Character and intake routes (A's `api/rpg_characters.py`)

A character belongs to a **setting**, because its playbook and abilities come from that
setting's pack. The setting is kept in `sheet.setting`. `enrol` refuses a character whose
setting differs from the campaign's.

A **build** is the one shape the intake proposes, the owner edits and the engine checks
(`intake.check_build`): `{name, playbook, actions: {fly: 2, ...}, ability, look, drive, flaw,
voice, history}`. `ability` is the one special ability a new character starts with, from its
playbook; the story fields are short text, any of them optional. A saved character's sheet is
`Character.to_dict()` plus `setting`, and its `story` holds the story fields.

| Route | Does |
|---|---|
| `GET /api/rpg/characters` · `GET /{id}` | Returns the roster, each `{id, name, setting, sheet, story, portrait_url, updated_at}`; `portrait_url` is null until one is set, and changes with each upload. |
| `POST /api/rpg/characters` | `{setting, name, playbook, actions, ability, story}`: a build typed by hand, outside the intake. 422 with the engine's reason when it breaks the creation rules. |
| `GET /api/rpg/characters/{id}/portrait` | Serves the WebP, owner-only. |
| `POST /api/rpg/intake` | `{setting, text}` → `{intake_id, reply, proposal?}`, the proposal a build. Jerv asks a question or two, then proposes a character. |
| `POST /api/rpg/intake/{intake_id}` | `{text}` continues the conversation. `{accept: true, edits?}` saves the character (201), `edits` any build or story keys laid over the proposal; the engine checks it, and a broken build returns 422. A build the engine refuses twice is never offered: `proposal` is null until Jerv proposes a legal one. 503 when the model cannot answer. |
| `PUT /api/rpg/characters/{id}` | `{sheet?: {name, playbook, actions, ability}, story?: {...}}`, any keys of each. The build is re-checked against the creation rules, and only the name changes once a character has grown in play (more than one ability, or dots past the starting seven). A story field sent empty is cleared. |
| `PUT /api/rpg/characters/{id}/portrait` | Multipart `file`: an image of 8 MB at most (PNG, JPEG, GIF or WebP), resized on the box to 512 px WebP with its EXIF dropped → `{portrait_url}`. |
| `DELETE /api/rpg/characters/{id}` | Deletes the character, and its portrait if nothing else shows it. |
| `GET /api/rpg/characters/{id}/export` · `/export.md` | The character as a download (`rpg/export.py`): the JSON backup `{format: "jbrain.rpg.character", version: 1, exported_at, character: {name, ruleset, sheet, story, portrait_webp}}`, the sheet as a client may see it (a part-made Traveller's dice boards stay on the box) and the portrait base64; or a readable Markdown sheet. Both on the character's screen. |
| `POST /api/rpg/characters/import` | A JSON backup (4 MB at most) → a **new** character (201), never an overwrite. Every field is rebuilt by the code that made it: a Traveller's lifepath through its rules pack (409 when the pack isn't on the box; a pending roll is dropped, so that step deals fresh dice), a dice-pool sheet through the engine (no action past 3, stress and trauma in range), the story through the intake's caps, the portrait through the re-encoder. 422 with the reason for a file that doesn't rebuild. The hub's **Import character**. |
| `GET` · `PUT /api/rpg/personas/{name}/portrait` | The same for a persona, for the GM's chair and persona seats; only an owner-selectable persona. `api.rpg_characters.persona_portrait_urls(request, ctx)` gives B's `GET /personas` a `{name: url}` map to attach. |

`PUT` and `DELETE` on a character return **409** while it is seated in a game that is not
`done` (`store.character_seated`). B's write-back copies `sheet` over the roster's, so it keeps
`setting`: write `{**stored_sheet, **seat_sheet}`, not the seat's dict alone.

`/debug/rpg/characters` and `/debug/rpg/characters/{id}` read the roster for a debug token (with `/export`, `/export.md` and `POST /debug/rpg/characters/import` beside them), and `/debug/rpg/intake` and `/debug/rpg/intake/{id}` run the intake (accepting saves a character), so the intake prompt can be tuned headless.

### Campaign, downtime and advancement (D's `api/rpg_campaigns.py`)

D owns **`rpg_campaigns.state`**. B changes it only through D's functions:

```jsonc
{"version": 1, "ship": { /* Ship.to_dict() */ }, "factions": {"corvex_combine": 0},   // -3..+3
 "summaries": [{"game_id": 3, "text": "str"}], "arc": {"thread_note_id": null},     // "closed": true once its clock fills
 "plays": {"3": {"kind": "mid", "plot": "synod_ledger", "threads": [7], "sessions_planned": 2, "closed": true}},
 "downtime": {"open": true, "after_game": 3, "used": {"12": 1}},
 "projects": {"Fix the comms": { /* Clock.to_dict() */ }}, "healing": {"12": { /* Clock */ }},
 "assets": [{"name": "str", "by": "str", "cost": 6}], "log": [ /* last 50 campaign events */ ]}
```

**D's service** is `app.state.rpg_campaigns` (`rpg.campaign.Campaigns`). Its hooks for B:

- `await brief(ctx, campaign_id, game_id)`, called when a game first starts, returns
  `{stage, kind, sessions_planned, plot: {id, title, pitch}|null, clocks: [{id, name, segments,
  filled, thread_note_id}], story_so_far: [str], threads: [{id, name, pitch}], factions, ship}`.
  B puts `clocks` straight into `state.clocks`, and the rest on the GM's sheet. A game made by
  B's own route (not D's `build_game`) gets a bare brief: no plot, no thread clocks.
- `await after_game(ctx, campaign_id, game_id)`, called after B saves the final sheets and
  status. It refuses (409) a game whose status is not `done`, and is safe to call twice.
- `create_game` refuses with a `ValueError` (its own subclass, `StoreError` or `RuleError`),
  which D's route maps to 422. An end game plays only a plot whose `thread` is the arc.
- D's writes run one at a time behind a process lock, since each rewrites a whole jsonb
  state or sheet and the box runs one worker.
- `add_thread(ctx, campaign_id, *, name, pitch, status="proposed", game_id=None)` and
  `shift_faction(ctx, campaign_id, faction, amount)` back the GM's tools for proposing a
  thread and moving a faction's standing.
- D's `POST /{id}/games` calls `app.state.rpg_runner.create_game(...)`, which is B's runner.

**Setting packs** gain optional `plots` (`id, kind: mid|end|one_off, title, pitch, sessions,
clocks, thread: {name, pitch}`). A mid game runs 2–3 sessions and an end arc 3–5; an end arc
names the thread it closes, and a one-off names none. Packs also gain `credit`, and a
`private` flag for the owner's own packs. Every pack is refused if it uses YAML anchors or
aliases (an alias bomb fits under the size cap). Store additions (additive): `SqlRpg.campaigns(ctx)`
and `SqlRpg.save_note(ctx, id, *, body=None, visibility=None)`.

Plot threads live as `rpg_gm_notes` rows of kind `thread`. Each row's body holds the thread's
clock. That row is the one source of truth, and a game holds only a copy of the clock, marked
with `thread_note_id`.

The routes:

- `GET/POST /api/rpg/campaigns`
- `GET /api/rpg/campaigns/{id}`: the stage, the enrolled characters and the table-visible threads
- `POST /{id}/enrol`
- `POST /{id}/stage`: moves early → mid → end one step at a time, and refuses going backwards.
  `{stage: "end", arc: <thread note id>}` promotes that thread to the main arc
- `POST /{id}/games`: builds the next game from the campaign state, through `create_game`
- `GET /{id}/recap`
- `PATCH /{id}` `{title?, archived?}` renames or archives (archived campaigns stay readable, and
  the list and the campaign carry `archived`); `DELETE /{id}` deletes it with its games and
  notes, 409 while a game in it is not `done`, and leaves its characters on the roster
- `POST /{id}/threads/{note}/choose`: the crew picks a proposed thread, which the table then sees
- `GET/POST /{id}/characters/{character}/log` reads a character's campaign log or adds `{text}`
  to it (404 when the character isn't enrolled); `PATCH /{id}/characters/{character}/log/{n}`
  `{was, text}` rewrites entry `n`, or deletes it when `text` is null or blank, and answers 409
  when entry `n` no longer reads `was` (§3a)
- `GET /api/rpg/settings` (never a pack's GM notes), `POST /api/rpg/settings` `{text}` loads a
  private pack into the box's storage, and `DELETE /api/rpg/settings/{id}` removes one no
  campaign plays in
- `/api/debug/rpg/...` mirrors every route above for the debug token

Downtime runs between games:

- `POST /api/rpg/campaigns/{id}/downtime` takes `{character_id, action, ...}` and allows two
  actions per character per gap.
- `POST /api/rpg/characters/{id}/advance` takes `{action}` or `{ability}`, checked against that
  setting's playbook.
- A persona seat picks its downtime actions in one turn on the player prompt. The owner picks
  his on the campaign screen.

### Until the backend lands

C builds against `frontend/src/api/mockRpg.ts`, which fakes exactly the shapes above, as
`mockDrills.ts` does for the drills. A field C needs that is missing here gets added to this
section first.

### Order of merging

A, C and D merge in any order. A's intake store and anything that needs the hidden-roll table
wait for **B's migration** to reach main, so B lands its migration as its first PR. C can merge
on its mocks and switches to the real routes as they land. R5 (seat links) starts once B and C
have merged.
