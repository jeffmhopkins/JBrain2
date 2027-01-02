# Minecraft bot — the box's own model plays on our Bedrock server

> **Status:** In progress · **Last verified:** 2027-01-02 · **Waves:** B0✅ B1◻️ B1c◻️ B2◻️ B2b◻️ B2c◻️ B3◻️ B4◻️ B5◻️

The owner wants the box's local model (Qwen4 35B-A3B on Gufo: native vision, about 90 tokens
a second for one chat) to **actually play Minecraft on our own Bedrock server** (owner,
2026-12-28). It is a player in the world, not a chat helper: it walks, mines, crafts, fights
and talks.

This plan rests on a survey of prior work, the Claude Doc "Letting our local model play
Minecraft" (2026-12-28). In short:

- **Small models play through a bot API, not through the screen.** Every project that gets
  them playing (Mindcraft and its Andy-4.2 9B and 4.5B fine-tunes, Voyager, mc-agents) gives
  the model large verbs ("collect 10 oak logs", "craft a table"). Ordinary code does the
  pathfinding, digging and recipes, and the model picks the next verb every few seconds.
- **Pixel play fails for general models.** Pixel-to-keyboard models (JARVIS-VLA, OpenHA,
  Lumine) are fine-tunes built for that one job. On VideoGameBench, frontier VLMs on raw
  screens finished under 2% of real-time games, mostly because of latency.
- **Raw small models fail at unaided crafting.** On the Orak benchmark, Qwen2.5-3B and 7B
  scored 0 on Minecraft crafting. So recipes stay in code, and the model only names the item.
- **None of that prior work runs on Bedrock.** It is all built on Mineflayer, which is Java
  Edition only. Our server is BDS 1.26, which accepts NetherNet connections only
  (`MINECRAFT_BEDROCK_PLAN.md` §M0b).

So we build our own Bedrock version of that design. Mojang's own **SimulatedPlayer**
(Script API, `@minecraft/server-gametest`) is the body. It is a server-side fake player with
pathfinding (`navigateToLocation`), `breakBlock`, `attackEntity`, `useItemInSlotOnBlock`,
`interactWithEntity`, `lookAt*` and `chat`. Canopy (current with Bedrock 26.50) uses it today
for fake players in survival worlds. The brain is a Mindcraft-style agent turn on Qwen4 that
picks one verb at a time from a text snapshot of the world.

**The owner's call (2026-12-28, decision card): "Both: fake player first."** SimulatedPlayer
needs the **Beta APIs** experiment, and `MINECRAFT_BEDROCK_PLAN.md` §3c says no experiment
goes on without asking. The owner said yes for **a test world only**: a world the debug API
made and marked `test` (§SW4), whichever slot it sits in, never a slot picked by number.
That flag is permanent for the world, so the owner's own worlds never get it. A later wave
(B5) builds a stable-API drone body, so the same brain can play in the real world.

**What that means in practice:** until B5, the bot plays only while its test world is the
loaded world, and loading a world is refused while anyone is online (§SW4). So the family can
join the bot in its test world, but the bot can't play in the family's main world until B5.

**The story is not decided here.** Who or what the bot is in the world (one of Dave's drones,
a crew member, something else) is for the Bleepbloop_City lore page (`notes/lore.md`), and
the code follows that page. Until the owner names it, the bot spawns as `JB-Bot`, a
placeholder (§6).

## 1. What already exists to build on

| Need | Precedent |
|---|---|
| Backend → world action | A `scriptevent jb:<name> {json}` sent through the wrapper's `POST /command` (`minecrafttools.py`'s `jb:find`, `jb:waypoint`, `jb:scan`; `minecrafttransport.py`). The pack answers with `[jbrain] …` console lines, which come back in the command's reply. |
| World → backend event | `[jbrain] {"ev":…}` log lines that `bds.py` turns into events, which the api drains (`jbrain.minecraft.door`, the track drain). Text from players is untrusted. |
| Installing a pack into one slot only | `install_pack`/`remove_pack` in `deploy/minecraft/server.py` (the probe pack and the wreck pack are per-slot packs). |
| Reading `level.dat` | `worlds.read_level_dat` (worlds.py's own `_Nbt` reader; `nbt.py` is a separate reader). Writing it back is new (B0). |
| Test worlds the debug token may change | §SW4: `POST /debug/minecraft/test-worlds/{slot}` makes one only in an empty slot and marks it `test`; the owner resetting, importing or restoring over it clears the mark. |
| A per-world pack, removed from every other world at load | `_install_wreck` in `server.py`, gated on the slot record. |
| Tool results with pictures | `ToolOutput.images` in the agent loop. |
| Nearby-world summaries | The pack's `scan.js` (§M25's live scan) and `jb:find` (mobs near players). |
| A headless agent turn on the box | The door: `tasks.runner.LoopTurnExecutor` on the workshop slot, which never evicts the owner's chat prefix. Each turn goes in the run log (`AgentRunLog`), and its model calls are labeled with `model_calls.about(activity=GAMES, kind=…)`. |
| A game creature in a tight model loop | GrowBot (`api/growbot_llm.py`): the box picks the model and a low reasoning level, every call goes in a call log, and frames go in as `image_url` parts. |
| Pack logic tested without a server | `deploy/minecraft/jbrain-sim/` (fake `@minecraft/server`, `*.test.mjs`), with rules kept in pure `*_rules.js` modules. |
| Owner actions without a terminal | The debug router (`api/debug.py`), with a row for each route in `docs/runbooks/DEBUG_ACCESS.md` (non-negotiable #10). |

## 2. Shape of the system

```
 Qwen4 on Gufo ◄── LlmRouter ── bot agent turn (api)          one goal = one turn
                                  │ tools: bot_go, bot_collect, bot_craft, …
                                  ▼
                   wrapper POST /command  "scriptevent jb:bot {op, id, verb, args}"
                                  │
   BDS ── jbrain-bot pack (Beta APIs, its test world only)
            ├─ spawns/despawns the SimulatedPlayer "JB-Bot" (known by its entity id)
            ├─ runs one verb over ticks (system.runInterval), with a timeout
            └─ logs  [jbrain] {"ev":"bot","id":…,"status":"done|failed|running","why":…,"obs":{…}}
                                  │
   wrapper (bds.py) keeps results for the ids it issued ── GET /bot/result/{id}?wait_s≤20
```

- **One verb at a time.** A tool call sends the verb, then polls its result in a loop of
  short long-polls (each under the sidecar client's 30 s timeout and the wrapper's 20 s
  `wait_s` cap, so a 120 s verb never ties a wrapper thread up for long). The result
  carries the outcome ("collected 6 of 10 oak_log, no more within 32 blocks") and a fresh
  **observation**, so the model's next step always reads the world as it is now.
- **The observation** is plain text built by the pack: position, dimension, facing, health,
  hunger, time of day, held item, inventory (counted), the notable blocks within 16 to 32
  blocks with the nearest coordinates of each (logs, ores, water, lava, crafting table,
  furnace, chest, bed), mobs nearby (hostile ones first, with distance), players nearby, and
  the last few chat lines addressed to the bot (B4). It is capped in size (about 1,500
  characters) and the block scan is spread across ticks, so it never lags the server.
- **A separate pack.** `jbrain-bot` depends on the beta script modules. It is installed only
  into a slot whose bot switch is on, and that slot must carry the Beta APIs flag. The
  always-installed `jbrain` pack stays stable-only, so a broken beta module can never take
  Dave, the Tricorder or the gates down with it. As with the wreck pack, every load removes
  `jbrain-bot` from a world whose slot doesn't have the bot switch on.

**Security rules** (from the plan's security review; each one is tested in the wave that
builds it):

- **Results can't be forged.** The bot pack logs only through `emit(JSON.stringify(…))` and
  never puts player-written text into a console line unescaped. `bds.py` accepts an
  `ev:"bot"` line only behind BDS's full `[… INFO] [Scripting] ` prefix, only for a verb id
  that is outstanding and that the wrapper issued itself (random, never from the model), and
  only once its fields pass a schema check, as `scan_event` does. Bot results live in their
  own bounded, time-limited store, not in the `EVENTS_KEPT` ring shared with deaths and Dave
  questions.
- **Only the server console drives the bot.** The pack's `jb:bot` handler refuses any
  script event that isn't from `ScriptEventSource.Server`, so an operator, a command block
  or an NPC can't go around the backend's caps. The backend builds every message with
  `json.dumps` and checks every argument the model supplies: block and item ids against a
  pattern, coordinates bounded and inside the world border, counts at most 64.
- **Player-written text is untrusted from B2 on**, not just in B4: gamertags, mob name tags,
  chat lines and container names reach the observation each fenced on its own
  (`minecrafttools.fence`), and the primer says fenced text is never an instruction.
- **No owner knowledge in the bot's prompt.** The bot's turn reads no scopes
  (`read_context(pid, ())`): no owner memory, preferences, persona or notes. Its prompt holds
  only the goal, the recipe names, the primer and observations, because anything in it can
  come out through `bot_say` to every player. Bot transcripts hold player text and are
  owner-only.
- **The bot is known by its entity id**, which the pack records when it spawns it. It is
  never known by its name or a tag, because an operator could `/tag` themselves.

## 3. The waves

### B0 — Spike on the box: Beta APIs in a test world, a SimulatedPlayer that walks ✅

Driven through the debug API on the test world, like §M0 was. It answers the questions the
rest of the plan rests on, and the answers are written back into this section.

- **The flag.** A wrapper route (`POST /worlds/{slot}/experiments {"beta_apis": true}`,
  behind the wrapper's bearer and the owner's debug token) writes
  `experiments {gametest: 1b, experiments_ever_used: 1b, saved_with_toggled_experiments: 1b}`
  into the slot's `level.dat`. It is refused for a slot not marked `test` (a mark only the
  test-world route sets, never an import) and for the loaded slot while BDS runs. It takes a
  snapshot first and writes atomically. That needs a small little-endian NBT **writer**
  beside worlds.py's reader, which keeps Bedrock's 8-byte header (version and length), with a
  round-trip test on a fixture `level.dat`, under supervisor's ruff (88 columns) and pyright.
  There is no route that turns the flag off, because the game doesn't allow it either. The
  slot record shows `beta_apis` read from the real `level.dat`, never from settings. The
  debug API proxies the route, with a row in `DEBUG_ACCESS.md`.
- **Flagged worlds stay put.** A snapshot of a flagged world restored or imported into an
  owner slot would make that slot experimental forever. So restore and import read the
  incoming `level.dat`, with a plain message for a refusal. Restore refuses a flagged world
  into a slot that isn't `test`. Import refuses a flagged world into **any** slot, test
  slots included, because an owner import never keeps the mark. Two paths clear the `test`
  mark today without an import: the owner renaming or changing the slot (`_update_slot`) and
  any restore (`restore_snapshot`). For a slot that was `test` and whose `level.dat` carries
  the flag, both **keep** the mark. **A slot never gains the mark from the flag**: only the
  test-world route sets it, and the flag only lets a slot keep a mark it has. So a world the
  owner flagged in-game stays an owner world. The cost is availability: the owner can't
  import a flagged world anywhere, or restore one outside a test slot. The PWA shows a
  flagged test slot as *test world (experimental)*. A test-world reset regenerates
  `level.dat`, which drops the flag; that is expected, and it clears the bot switch (built
  in B0).
- **The bot pack, minimal.** It has `jb:bot` `spawn`, `despawn`, `go_to` and `observe`.
  `spawn` calls `spawnSimulatedPlayer` at the world spawn (or at a given block) in survival,
  and records the bot's entity id. The pack gets a `COPY` line in `Dockerfile.minecraft`
  beside the other packs. Its tests get their own supervisor module (as
  `supervisor/tests/test_minecraft_jbrain_pack.py` does for `jbrain-pack`), with a fake
  `@minecraft/server-gametest` (`SimulatedPlayer`, `spawnSimulatedPlayer`) in `jbrain-sim`.
- **Built (2026-12-28; the on-box answers follow the questions):**
  - `worlds.py` has a typed level.dat reader and writer (`parse_level_dat`,
    `dump_level_dat`) that round-trip byte for byte and keep the header's storage
    version. `set_beta_apis` writes the three tags atomically, and `beta_apis` reads the
    flag for the slot listing.
  - The wrapper has `POST /worlds/{slot}/experiments` and the bot switch
    `POST /worlds/{slot}/bot`. The debug API proxies them as `POST …/worlds/{slot}/experiments`
    and `PUT …/worlds/{slot}/bot`, each with a `DEBUG_ACCESS.md` row. The B0 switch is the one B1
    describes; B1 keeps it.
  - Import refuses a flagged world into any slot. Restore refuses one into a slot that
    isn't `test`. An owner edit and a restore keep `test` only for a slot that was `test`
    and is flagged, and never add it. `set_experiments` checks the mark again under the
    lifecycle lock before it writes.
  - A reset, an import or a restore without the flag clears the bot switch, and so does
    any start that finds the mark or the flag gone.
  - `deploy/minecraft/jbrain-bot` handles `jb:bot` `spawn`, `despawn`, `go_to` and
    `observe`, and refuses any source but the server console. Its rules are in
    `bot_rules.js`. It is tested in `jbrain-sim` (`bot_rules.test.mjs`, `bot.test.mjs`,
    `fake_server_gametest.mjs`) through `supervisor/tests/test_minecraft_jbrain_bot.py`.
    The wrapper's side is in `test_minecraft_sidecar.py`.
  - Driving the bot needs no new route. `scriptevent jb:bot {json}` goes through
    `POST /api/debug/minecraft/console`, and the answers come back as that call's reply
    lines, or in `GET …/logs` for a walk's later outcome.
  - Question 2's code answer is `botapi.py`. npm lists each build's betas as
    `X.Y.Z-beta.<build>-stable`, for example `@minecraft/server`
    `2.13.0-beta.1.26.71-stable` for the box's BDS 1.26.71.1. At each start that installs
    the pack, the wrapper looks the build up and writes `X.Y.Z-beta` into the installed
    copy's manifest. The lookup has a 15 s deadline for both modules and is cached. A
    build with no betas listed borrows the nearest lower patch of its own release line
    (1.26.71 for 1.26.75, never 1.26.71 for 1.26.80), and reports `fallback`, asked again
    after 10 minutes. With no answer the shipped pins stay (`2.13.0-beta` and
    `1.0.0-beta`), and `GET /status` reports `bot_api.state: "unverified"` with the reason.
    An exact match reports `ok` with the versions. On the box, BDS loaded the pinned modules
    (question 2).
  - The on-box steps are `MINECRAFT_HOME_TEST.md`, "The bot (B0)". The PWA's *test world
    (experimental)* label moves to B4's owner screen.
- **Questions to answer on 1.26.x:**
  1. Does BDS honor the `level.dat` flag, and does `@minecraft/server-gametest` load on BDS
     with no GameTest running? Canopy says yes; check it on our build.
  2. *(Answered in code and on the box; see the answers below.)*
     **Which beta module versions does this BDS build take**, and can the wrapper learn them
     with no PR (a content-log line naming the available versions, or a file BDS ships)? BDS
     updates are one tap in the PWA (§M3), so the pin can't depend on a code change. If
     there's no way to learn them, the bot's status says "needs an update for BDS x.y" and
     M3's Update screen warns before an update would break it (B1).
  3. Does a SimulatedPlayer show up as `Player connected`, in `list`, in `querytarget`, in
     `world.getAllPlayers()`, or in the `jbrain` pack's join, death and respawn hooks? Each
     one that sees it needs to skip it (B1): the sidecar's players list, T1's travel log, the
     welcome and the Tricorder beam-in, the death log, and the deep-scan quota.
     The owner since asked for the bot to show as a player (2026-12-31): BDS writes no
     `Player connected` for it, so the sidecar notes a join and a leave as its body comes
     and goes, samples it by its id into T1's travel log, and lists it in `/status` as
     `JB-Bot` with `bot: true`. A check for who is playing (a world load or reset over the
     debug token) passes it over; Dave's and the routine's real-player checks already did.
  4. Does it survive a server restart? Does it keep its inventory across `despawn`/`spawn`?
     Does it unload when no real player is near (simulation distance)?
  5. Can a Windows and an Xbox client still join a world with Beta APIs on (§3c)? Does the
     world list show it as experimental?
  6. How long a script log line does BDS print before it cuts the line? That sets the
     observation's cap.
  7. Does `chat()` run text that starts with `/` as a command?
  8. `navigateToLocation` over 50 to 100 blocks of rough ground: how often does it arrive,
     get stuck, or fall? Does `breakBlock` take the real tool-dependent time, and do the
     drops land as item entities it can walk over and pick up?
  9. Does a script `/reload` (or a pack update while BDS runs) leave the old `JB-Bot` body
     standing without a script handle? `spawn` looks the recorded entity id up with
     `world.getEntity(id)` and disconnects (or removes) a leftover body before it spawns a
     new one. Check that this works on a real body, since a plain `Player` read back may
     refuse `remove()`.
- **Done when** the answers are written here and `JB-Bot` walks to a block the debug API
  names.
- **On the box (2026-12-28, BDS 1.26.71.1, a debug-made test world in slot 4, no real
  player online):**
  1. **Yes.** BDS logged `Experiment(s) active: gtst` and loaded `JBrain Bot` beside `JBrain`
    with no content-log errors. `spawnSimulatedPlayer` works with no GameTest running.
  2. **Yes, with no PR.** `bot_api` was `ok`, with `@minecraft/server` `2.13.0-beta` and
    `@minecraft/server-gametest` `1.0.0-beta` picked from npm for 1.26.71, and the pack
    loaded with them.
  3. **It is a player to everything script-side.** It is in `list` and `querytarget @a`. The
    `jbrain` pack's hooks all fired for it: the spawn-point log, the welcome's Tricorder
    beam-in (it held `jbrain:tricorder` within seconds), and the death log (`killer
    minecraft:zombie`). BDS logged no `Player connected`, so the sidecar's players list
    stayed empty. B1's skip list is therefore the pack's join, welcome, Tricorder, death and
    spawn-point hooks, T1's `querytarget` sampling, and the deep-scan quota. The sidecar
    needs nothing.
  4. **Partly answered.**
     - `despawn` then `spawn` makes a fresh body with an **empty inventory**, so B1 keeps
       the bot's inventory itself, or never despawns mid-game.
     - It died at night within 30 s of spawning. B1's reflexes and a "come back" `respawn`
       op are needed from the start.
     - **It loads almost no world around itself:** with no real player on, blocks 15 to 20
       blocks away read as "outside of the world". A `tickingarea` of radius 4 chunks
       around it fixed that at once. So B1 keeps one ticking area that follows the bot,
       moved when it leaves the middle (BDS allows 10).
     - A server restart was not tested with a live bot.
  5. Not yet. This needs the owner on Windows and the Xbox.
  6. Not yet. B0's `observe` lines were short. B1 measures it with a long observation.
  7. Not yet. B0 has no `say` op.
  8. **Walking works only in short hops.**
     - `navigateToLocation` found a full path and arrived for every target 10 to 20 blocks
       away whose `y` was the real standing height: 4 of 4 runs, about 5 s each.
     - Every target 25 or more blocks away, or with a wrong `y`, came back `isFullPath:
       false`. The bot then **did not move at all**, so it reported `stuck`.
     - So B1's `go_to` takes `{x, z}`, finds the standing height itself
       (`dimension.getTopmostBlock`, skipping leaves), and walks a long trip as a chain of
       hops of at most 16 blocks, re-planning a hop that comes back partial.
     - `breakBlock` and drops are B1a's first box check.
  9. Not yet tested on a real `/reload`.

  B0 is done: the bot walks to a block the debug API names. Questions 5, 6, 7 and 9, the
  restart half of question 4 and the `breakBlock` half of question 8 move to B1a's box
  checks.

### B1 — The body: the verb set, safely

B1 lands in two PRs: **B1a** is `go_to`, `collect`, `craft`, `place`, `say`, `stop`,
`respawn`, `eat` and the reflexes (B0 saw the bot killed at night within 30 s), the following ticking
area, the kept inventory, the skip rules and the routes; **B1b** is `smelt`, `attack` and
`follow`.

What B0 found on the box shapes the body:
- **A ticking area follows the bot.** With no real player on, it loads almost nothing
  around itself. The pack keeps one `tickingarea` (radius 4 chunks) centered on it, and
  moves it when the bot gets within a chunk of its edge. BDS allows 10, and the bot uses
  one.
- **The pack keeps the bot's inventory.** A `despawn` and `spawn` make a fresh body with
  nothing in it. So `despawn` saves the inventory into a dynamic property, and `spawn` puts
  it back.
- **`respawn`** brings a dead bot back at its spawn point with its kept inventory, and
  reports where it died.

- **Verbs**, each a pure rules module (`bot_rules.js`) plus a thin driver (`bot.js`), tested
  in `jbrain-sim` against a fake SimulatedPlayer:

  | Verb | Does | Ends when |
  |---|---|---|
  | `go_to {x,z}` / `{player}` / `{place}` | The pack finds the standing height itself (`dimension.getTopmostBlock`, skipping leaves) and walks a long trip as a chain of `navigateToLocation` hops of at most 16 blocks, because B0 saw a farther or wrongly-high target leave the bot standing still. A hop that comes back partial is tried bent to each side, then walked straight at (the walking fallback), then re-planned shorter, up to 3 times. The backend resolves a player from the wrapper's online list (never from text) and a place from the saved places of the player who set the goal (the owner's, for a debug-started goal) | arrived within 2 blocks, stuck (a hop failed 3 times), or 5 s a block of the straight-line distance, at most 180 s |
  | `collect {block, count}` | nearest matching block within 32 → walk next to it → pick the best tool in the inventory → `breakBlock` → pick up the drops → repeat | count reached, none left in range, or 120 s |
  | `craft {item, count}` | **our own recipe table** for the early game: planks, sticks, crafting table, wooden and stone tools, furnace, torch, chest, bread. 3×3 recipes need a crafting table within 4 blocks. The pack checks the inputs, takes them out of the inventory and puts the output in. | done, or which input is missing |
  | `smelt {item, count}` | uses a furnace within 4 blocks: puts fuel and input in through its container, then waits | done, out of fuel, or 10 s an item plus 30 s (at most 11 min) |
  | `place {block, at}` | `useItemInSlotOnBlock` at a spot next to the bot, or one block ahead. Refuses lava, fire, TNT, flint and steel and buckets, and never uses an item on a door, lever, button, trapdoor or container it didn't place | placed, or why not |
  | `attack {mob}` | `navigateToEntity` and `attackEntity` until it dies or flees. Hostile mobs only, from an allowlist: never a player, a tamed animal, a villager or a mob with a name tag | dead, lost, the bot's health under 6, or 30 s |
  | `eat` | the best food in the inventory | eaten, or no food |
  | `follow {player}` | stays within 3 blocks | `stop`, the player leaves, or 5 min |
  | `say {text}` | `chat`, at most 200 characters, with line breaks and `§` codes stripped, refused if it starts with `/`; at most one line every 10 s and 5 a goal | at once |
  | `stop` | cancels the running verb | at once |

- **Reflexes in the pack, not the model** (mc-agents' lesson): eat when hunger is 6 or under,
  and retreat from a creeper within 4 blocks. A reflex interrupts a verb and says so in its
  result, and follows the same attack rules.
- **One verb at a time in the pack too:** a new verb is refused while one runs, unless a
  `stop` comes first.
- **No griefing.** `collect` takes only natural blocks (an allowlist: logs, leaves, dirt,
  sand, gravel, stone and its variants, ores, clay; no crops, since those are player farms).
  It never breaks a block within 8 blocks of a protected point: every player's saved places
  (Postgres rows the backend sends the pack through `jb:config`), No-Spawn Beacons, wormhole
  gates, and every known bed and respawn point. It can't tell a natural block from one a
  player placed, so §6 asks whether this is enough. `place` never removes anything but
  ground cover a placement takes the place of, as it does for a player (short grass, fern,
  dead bush, leaf litter, dry grass, one snow layer; B1a's box run, below). The bot
  opens only a chest whose spot it recorded when it placed it, and picks up only drops from
  blocks it broke in the last 30 s, never things lying near a logged death.
- **The stable pack ignores the bot.** Everything that B0 question 3 found to see it skips
  the bot by its recorded entity id: the `jbrain` pack's join, welcome, Tricorder beam-in,
  death and spawn-point hooks, T1's `querytarget` sampling, and the deep-scan quota. BDS logs
  no `Player connected` for it, so the sidecar's players list needs nothing.
- **Wrapper routes**: `GET /bot` (spawned, where it is, the running verb, the beta-version
  state), `POST /bot/verb` (issues the id, sends the scriptevent) and
  `GET /bot/result/{id}?wait_s=` (at most 20). Bot lines get their own, stricter regex (the
  full BDS `[Scripting]` prefix, unlike the shared `_PACK_LINE`), and `_pack_event` branches
  them to the bot store before the shared event ring, under the §2 security rules.
- **The bot switch** is per slot (`bot: true`), allowed only on a `test` slot whose
  `level.dat` carries the Beta APIs flag. Turning it on installs `jbrain-bot` at the next
  start. Each load checks all three (the `test` mark, the real `level.dat` flag and `bot`)
  before installing, as `_install_wreck` reads its slot record. The switch clears whenever
  the mark or the flag goes. It has a debug route (`PUT /api/debug/minecraft/worlds/{slot}/bot`)
  and a `DEBUG_ACCESS.md` row.
- **Built (B1a, 2026-12-28; run on the box the same evening, answers below):**
  - `jbrain-bot` answers `go_to`, `collect`, `craft`, `place`, `say`, `stop`, `respawn`
    and `eat`, plus `protect` (the protected points) and B0's `spawn`, `despawn` and
    `observe`. The rules are in `bot_rules.js` and the driver is a 5-tick step loop in
    `bot.js`. Each is tested in `jbrain-sim`, refusals and reflexes included.
  - `go_to` takes `{x, z}` or `{x, y, z}`. A hop that fails (a partial path, or 5 s with
    no gain) is tried again at half the length: 16, then 8, then 4 blocks. The third
    failure of one hop is `stuck`. The table's "re-planned up to 3 times" was read as
    "3 tries a hop".
  - `collect` counts **blocks broken**, not items picked up, and reports both (`broken`,
    `picked`). It refuses an ore its best tool can't harvest ("needs a stone_pickaxe or
    better"). Each block has 15 s to break, and a block that won't is skipped.
  - `collect` takes only blocks in reach: at most 2 below or above the standing height
    of the spot beside the block, and with a face open to the air. A tall trunk's top and
    a buried ore are left. A walk that ends at the stand spot still out of reach counts
    as a failed try, and the block is skipped after one failure.
  - `say`'s 5-a-goal cap is B2's, since the pack doesn't know goals. The pack enforces
    one line every 10 s.
  - The reflexes run every step, with or without a verb. Their own lines carry
    `id: null` and `status: "reflex"`, which the wrapper ignores. The interrupted verb's
    result says `reflex`.
  - The kept inventory is snapshotted every step, by id and amount only, so
    enchantments and names are lost. `despawn` keeps it, and `spawn` puts it back into
    the empty body a tick later. A death clears the snapshot unless `keepInventory` is
    on (the drops are on the ground), so `respawn` duplicates nothing.
  - The observation is structured JSON, capped at 1,500 characters. Gamertags and name
    tags are `{"untrusted": …}`.
  - **Skipping the bot by id.** The bot pack sends its entity id with
    `system.sendScriptEvent("jb:botbody", …)` the moment it spawns the body. The jbrain
    pack takes it only from the `Server` source and keeps the last 4 ids
    (`jbrain-pack/scripts/botskip.js`). It was chosen over the two options in the brief:
    a pack can't read another pack's dynamic properties, and a `jb:config` from the
    wrapper would land after the spawn hooks had run. The welcome, the Tricorder
    beam-in, the death, respawn and spawn-point lines, the per-player arrow and unlock
    loop, and `/dave` all skip it. Refusing `/dave` is what keeps it off the deep-scan
    quota, which the backend charges per `dave` question. T1's sampling already reads
    only BDS's connected list, which never holds the bot. `parse_querytarget` also
    passes over any entry whose `uniqueId` is a body the wrapper saw spawned.
  - **The wrapper** (`botverbs.py`) has `GET /bot`, `POST /bot/verb`,
    `GET /bot/result/{id}?wait_s=` (at most 20) and `POST /bot/protect`. Ids are
    `v` + 16 random hex digits. Results go to a store of 64 kept for 10 minutes. Only
    lines behind the full `[YYYY-MM-DD … INFO] [Scripting] [jbrain] {"ev":"bot",…}`
    prefix reach it (`bds._BOT_LINE`), only for an issued id that hasn't had its final
    answer, and only the schema's fields. A bot line never enters the event ring.
    `{player}` is read from the connected list and `querytarget`.
  - **Protected points:** before each `collect` or `place`, the debug route reads the
    world's saved places (`app.mc_places`), beacons and gates (`markers`) and every
    current respawn point (`spawnpoints`). These are the tables the jbrain pack already
    fills. It first sends an `observe` and reads where the bot stands now (a 409 when
    there's no answer), keeps the points in the bot's dimension within 48 blocks of that
    spot on x and z, and sends them through `POST /bot/protect` with the spot as the
    set's `center`. More than 512 is a 409, never a cut list. So is a set the pack didn't
    confirm as loaded.
  - **The protected window:** a set covers only 48 − 8 = 40 blocks of its center (a
    block past that could sit next to a point left out). `collect` fixes where it began
    and takes only blocks within 32 of that spot, so a chain of breaks can't wander. It
    refuses outright when the bot stands outside the window, and skips any block outside
    it. `place` refuses a spot outside it. `NEAR_BLOCKS` in `jbrain/minecraft/bot.py`
    and `bot_rules.js` must stay equal.
    The bot pack adds the online players' live spawn points. `collect` and `place`
    refuse from the first chunk of a new set until its last lands. The set is kept in
    memory only, so a reload needs a fresh send. A place saved without a height
    protects its whole column.
  - `place` refuses items that aren't blocks to put down: tools, shears, bone meal, a
    brush, spawn eggs, buckets, flint and steel, fire charges and TNT. It also refuses a
    spot within 8 blocks of a protected point.
  - The jbrain pack's first-spawn waking (the welcome and Tricorder) and the join's
    spawn-point line wait 3 ticks, so the bot's id lands first. The Replicator's unlock
    look skips the bot as well. A wormhole gate still sends the bot through like anyone
    else, which is accepted. The strict fake (an item amount outside 1 to 255 throws)
    found a stack set to 0 in the Power Pack fold (`main.js` `fold`), fixed here.
  - **The debug API:** `GET /api/debug/minecraft/bot`, `POST …/bot/verb` (with
    `go_to {place, by?}` resolved from the saved places) and `GET …/bot/result/{id}`,
    each with a `DEBUG_ACCESS.md` row. The on-box steps are `MINECRAFT_HOME_TEST.md`,
    "The bot (B1a)".
  - **Guesses for the box to confirm:**
    - BDS's script line prefix.
    - That `sendScriptEvent` arrives as `Server` before the spawn hooks' next tick.
    - That world-spawned SimulatedPlayer methods take world coordinates.
    - That `useItemInSlot` on food eats it within 2 s.
    - That `dimension.runCommand("tickingarea …")` works from a script.
    - That a SimulatedPlayer answers `minecraft:player.hunger`. If it doesn't, the
      observation's `hunger` is null, and the pack logs one `notice` that the eat
      reflex is off.
- **Done when** every verb passes its `jbrain-sim` tests, and on the box `go_to` crosses
  60 blocks of rough ground, and `collect oak_log 5` and `craft crafting_table 1` work when
  sent by hand through the debug console. B0's carried box checks are answered here too: a
  server restart with the bot out, the longest log line (question 6), whether `chat()` runs
  a `/` command (7), a script `/reload` (9), and `breakBlock` timing and drops (8). The
  client join (5) waits on the owner.
- **What the box answered (2026-12-28, test world slot 4, nobody online):**
  - **The guesses held.** The wrapper's strict line pattern matched the first spawn
    (`done` with its `entity`). The stable pack skipped the bot: no welcome, no
    `spawnpoint` line, no Tricorder. `jb_bot` was listed and followed the bot.
    `obs.hunger` is a number, and the eat reflex ate bread at hunger 5.
  - **`collect oak_log 5`** broke 5 logs in about 40 s, walking included. It picked up
    10: the extra 5 were its own drops from a run that a zombie had cut short. A
    SimulatedPlayer picks up any item it walks over, as a player does, so B1's rule
    ("only drops from blocks it broke in the last 30 s") is true of what it walks *to*,
    not of everything it ends up holding. B2b's death-drop rule is written with that in
    mind.
  - **`craft`** made planks, a crafting table and sticks. The pickaxe asked for a table
    within 4 blocks, as it should. The runbook's step 6 now crafts 8 planks first,
    because the table takes all of the first 4.
  - **`say`** and the wrapper's refusal of a leading `/` (question 7) both held. The pack
    never reaches `chat()` with one.
  - **The longest line (question 6):** a 36-stack inventory gave a 956-character
    observation, which BDS didn't cut.
  - **A script reload (question 9):** `observe` said `no bot`, and `spawn` named the old
    body as `removed` and restored all 36 stacks. `list` showed one body, named
    `JB-Bot(2)`: BDS adds a number while the old name is still being freed, so nothing may
    look the bot up by its name (nothing does; it is found by entity id).
  - **A restart with the bot out (question 4):** the body is gone after the restart, and
    `spawn` brings back the kept inventory.
  - **The flee reflex** stopped a `go_to` within a second of a summoned creeper at 4
    blocks, and the bot walked clear.
  - **Two fixes, in the PR that wrote this:**
    - **`go_to` failed on rough ground.** It worked over 16-block hops on open land, but a
      straight hop into a lake, a cliff or a house came back partial at every length. 4
      of 4 trips of 50 to 60 blocks ended `stuck`. A failed hop is now tried bent 45° and
      90° to each side before it is halved (`DETOUR_TURNS`). The last hop, onto the target's
      own column, isn't bent. `collect`'s short walk stays straight, and the flee reflex
      bends too, which helps it get around what's in the way.
    - **`place` found no empty spot on a forest floor.** Every spot near the bot held leaf
      litter. Ground cover (short grass, fern, dead bush, leaf litter, dry grass, a snow
      layer) now counts as open, as it does when a player places a block. "Ahead" also
      falls back to the bot's right, left and back.
  - **What it shows about B1b:** with nothing to fight back with, the bot died to zombies
    three times in ten minutes: in a cave it had walked into, standing still at night,
    and in the middle of a `collect` just after dawn. Its only reflex is to flee a creeper. B1b's `attack`, plus a
    flee from any hostile mob at low health, comes before any trip at night. Until then, a
    box test runs at peaceful or easy.
  - **The detours on the box (2026-12-29, after the update):** 1 of 4 trips of 57 to 60
    blocks arrived, against 0 of 4 before. The other three each got 16 to 37 blocks along
    before ending `stuck`, at lake shores and in a ravine at y 60. Detours help, but
    `navigateToLocation` still won't plan across water or out of a deep hole. So the next
    walking fix is a fallback for a hop with no full path: walk straight with
    `moveToLocation` and jump, and swim across shallow water. It is built ahead of B1c,
    whose tunnels need it too: see "Built (walking fallback)" below.
  - Still to see: the client join (5), which waits on the owner.
- **Built (walking fallback, 2026-12-29; run on the box the same morning, below):**
  - When every heading at a length came back without a full path, and before the hop is
    halved, the walker tries one more heading: a **direct move** at the straight-line hop
    target with `moveToLocation(to, {faceTarget: true})`, which walks straight with no
    pathing. It has the same stall and stuck checks as any hop (`walkStep`), and one that
    arrives carries the trip on. `go_to` and the flee and retreat reflexes use it;
    `collect`'s one straight try doesn't.
  - Each step (5 ticks, about 1.1 blocks at full speed) reads every column the body
    sweeps over the next 2 blocks, sampled every 0.5 block along the line and 0.3 to
    each side (half a body, so a diagonal move's clipped corners count), and the target
    column (`sweptColumns`, `aheadOf`, `aheadAll`, `directStep`). It **jumps** when it
    has gained under 0.2 blocks for 0.5 s and a column ahead is a 1-block step (solid at
    foot height, air above) with no 2-block wall beside it. **In water** (`isInWater`) it
    jumps every step, since the game has no held jump, to stay at the surface while it
    goes on.
  - **It never** moves into lava, fire or magma at the feet, the head or the floor ahead,
    or at a target standing on one, and never walks off a drop of more than 3 blocks
    (the floor under each swept column is read 4 blocks down; water counts as floor). Any
    of them in any swept column stops it at once, and the try fails. Reading 0.3 to each
    side also keeps it off a cliff edge or a 1-wide ledge, which is the safe way to err.
    **At the bottom of a ravine or a hole**, more
    than 3 blocks under the hop target's standing height, stalled and with no step to
    jump, the try fails too. Pillaring up out of one with placed blocks is later (B1c).
  - `stop`, a reflex and a verb's end cancel it with `stopMoving`, and the jumping ends
    with the task.
  - **Guesses for the box to confirm:** the names `moveToLocation`, `jump` and
    `isInWater` are in the 1.0.0-beta typings (`@minecraft/server-gametest`
    1.0.0-beta.1.26.71-stable, `@minecraft/server` 2.12), so these are about behavior:
    that `moveToLocation` takes world coordinates for a body spawned outside a GameTest,
    as `navigateToLocation` does; that it keeps walking when it meets water or a step
    and after a `jump()`; that a `jump()` every 5 ticks keeps a body swimming at the
    surface; and that `stopMoving` ends a `moveToLocation`.
  - On the box: the home test's B1b step 6 retakes the four trips that ended `stuck`.
- **What the box answered for B1b and the walking fallback (2026-12-29, test world slot 4,
  nobody online, peaceful and then easy):**
  - **`place` of a furnace** went to the bot's side, because the spot ahead was full: the
    side fallback works.
  - **`smelt raw_iron 3`** with coal made 3 iron ingots in 31 s. So a furnace answers
    `minecraft:inventory`, a script-filled furnace lights and cooks, and the slot guess
    (0 input, 1 fuel, 2 output) is right.
  - **`attack husk`** killed a summoned husk in 5 hits and 6 s with a wooden sword; the bot
    kept 18.5 health. `navigateToEntity` and `attackEntity` work under those names, and
    `killed` came from a real death. `attack cow` and `attack villager` were refused.
  - **The defend reflex**, with the bot standing idle, killed a husk that hit it, in 4
    hits. So `entityHurt` names the mob as `damagingEntity`.
  - **`follow`** is untested: it needs a real player online.
  - **The walking fallback:** the same 4 trips again gave 1 of 4 arrived, as with the
    detours alone. The other three stopped against stone faces 2 or more blocks high,
    which a jump can't climb, after 16 to 40 blocks. So the next walking step is
    climbing: dig a step into a face, or pillar up with a placed block, which B1c needs
    anyway.
- **Built (climbing, 2026-12-29):** a direct move stalled at a face of 2 or more blocks
  (a swept column solid at foot and head height) **digs a step** into it, as a player
  stairs up a hill. It clears the headroom over itself and the two blocks above the face's
  foot block, in the next column along the heading's larger axis, then jumps onto the
  step and walks on (`climbPlan`, `climbRefusal`, the walker's `climbStart` and
  `climbStep`). One level a climb, at most 8 in a hop and 30 s of digging in one, and
  sand or gravel that falls in is dug again.
  - **It digs** only what `collect` may break: a natural block (no cobblestone, planks or
    anything a player builds with), with the tool that gets its drop, outside the
    protected radius and inside the window the points were sent for. Every block is
    checked before the first is dug and again just before it is. A block with lava, fire
    or water beside it is never dug, so nothing pours into the step.
  - **So a `go_to` now sends the protected points first,** as `collect` and `place` do,
    and climbs only with points that landed in the last 10 s: an older set may lack a bed
    or a place saved since. When they can't be sent (the bot can't be observed, too many
    points are near, the sidecar errs), the trip still goes, and a face it meets is a
    failed try, as before. The flee and retreat reflexes and `collect`'s walk never dig.
  - It won't dig headroom with sand or gravel over it, which would fall on the bot, and it
    counts kelp, seagrass and a waterlogged block as water. Sand or gravel that falls back
    into the step is checked again before it is dug: another kind at once, the same kind
    once 6 s pass with it unchanged, longer than any natural block takes with its tool.
  - The window is the 40 blocks around where the points were sent from, so a trip
    longer than that climbs only in its first part. Sending the points again partway is
    later work, and so is pillaring out of a hole with no face to dig into (B1c).
  - **On the box (2026-12-29, after the update, test world slot 4, peaceful, a stone
    pickaxe and shovel given):** 4 trips of 60 blocks from spawn, one each way: **3 of 4
    arrived**, against 1 of 4 before. The bot dug through 9 logs and some dirt on the
    way. The fourth, north into a dark oak forest, ended `stuck` 37 blocks along, standing
    on the canopy's leaves at y 75 with every way down a drop of more than 3. Getting down
    from a canopy (dig the leaves under it, or step down a trunk) is the next walking fix.
- **Built (the forest, 2026-12-29, tried on the box by pack push before the PR):**
  - **Off a canopy:** a direct move that would walk off a drop of more than 3 digs the
    leaf block holding it up (under its center, or under a corner of its body at an
    edge) when the fall is at most 3 and lands on neither deep water nor, under any
    column its body overlaps, a hazard, and drops a level (`descendPlan`). Same checks as
    a climb, and it counts as one.
  - **Leaves at head height** over open feet (under a low canopy) are a wall now: the
    climb digs just that block and walks on with no jump.
  - **Vines, glow lichen and hanging roots** are walked through, as ground cover is; a
    dark oak forest hangs them in every gap, and the walk read them as walls.
  - **Water 2 or more deep is never walked into** (nor a lake level with the shore): on
    the box a swimmer jumping every step still sank in a lake and drowned. One already
    swimming swims on, so it can reach the shore. Wading 1 deep stays.
  - Vines being ground cover, `place` may set a block where one hangs, as a player can.
  - **On the box, from spawn:** the three open-ground trips of 60 blocks still arrive.
    The three into the dark oak forest north and west each get further, with dozens of
    climbs on the way, but still end `stuck` or `timeout`: the bot climbs up vines it
    walks into, and a 2×2 dark oak trunk turns it back and forth. Walking a dark forest
    well (cut through a trunk, or route around the grove) is later work. Box trials after
    a push must find the bot's name with `list`: a reload makes it `JB-Bot(2)`, so a
    `tp JB-Bot` there quietly moves nobody.
- **Built (pushing the pack without an update, 2026-12-29, owner's ask):** the bot's body
  is the pack's scripts, so a change to it no longer waits on an Ops → Update.
  `POST /api/debug/minecraft/bot/pack` sends new `scripts/*.js` to the sidecar, which
  writes them into the loaded test world's installed bot pack and runs `reload`;
  `{"reset": true}` puts the shipped ones back. Never the manifest (its modules and API
  pins are the sidecar's), only where the bot is on (a `test` world), and every install
  of the shipped pack (a start, a world load, an update) undoes it, so main always wins.
  A box test of a pack change is then: push the branch's scripts, run the trials, and
  merge the PR as usual. The brain, the tools and the backend still ship in an update.
  - **On the box (2026-12-29):** a push of `bot_rules.js` and a reset each reloaded the
    pack in under a second, and `pushed` showed the file's sha256 as sent.
  - **New verbs with a push (2026-12-30, owner's ask):** a push may carry `verbs`, the new
    verbs its scripts add, each arg and answer field one of `int`, `number`, `word`,
    `flag` or `point` (`{"hole_up": {"args": {}, "fields": {"hole": "flag"}}}`). The
    wrapper then takes them on `/bot/verb` and passes their fields back, held to those
    shapes. A name a shipped verb, op or field already has is refused, at most 8 of each.
    They last as long as the pushed scripts (a reset or any install of the shipped pack
    clears them), `verbs` sent alone replaces just the list, and a verb not shipped gets
    the protected points first, as it may dig. So a new verb is tried on the box with no
    update; the routine's own use of it (backend policy) still ships in one.

- **Built (B1b, 2026-12-28; run on the box 2026-12-29, below):**
  - **`smelt {item, count}`** takes an input (`raw_iron`) or an output (`iron_ingot`, read
    as the input the bot has most of). Our table: iron, gold and copper ores and raw metals
    to ingots, sand and red sand to glass, cobblestone to stone, logs to charcoal, and raw
    meats and fish to cooked. It uses only a furnace within 4 blocks whose spot `place`
    recorded, and moves items through the block's `minecraft:inventory` container (slots
    0 input, 1 fuel, 2 output). It takes back whatever an earlier run left in the furnace
    first. `place` now records `[x, y, z, dim, typeId]`. A furnace counts only on a spot
    recorded in the bot's dimension as a furnace, with a furnace or lit furnace there now. A
    spot whose block is no longer the kind recorded is dropped when the record is read. A
    block the bot collects back, one a player breaks (`playerBreakBlock`) and one a blast
    takes (`explosion`) are dropped at once, so a furnace broken and rebuilt between two
    reads is never the bot's. A running smelt checks every step that its spot is still on
    the record, and stops with "the furnace is gone" when it isn't. What it still can't see, accepted for a test
    world: a furnace or chest swapped by a piston, `/setblock`, `/fill`, a structure or a
    script, or broken and rebuilt while the pack isn't running. Each needs deliberate setup,
    and the record's size cap only ever shrinks what the bot thinks is its own. A B1a entry (a bare `[x, y, z]`)
    counts for nothing, for furnaces and for `place`'s "a block it placed" alike. Fuel is one kind, best first (coal, charcoal, planks, logs, sticks): the first
    that covers the whole count, else the one that covers most. The output is taken out
    every step. It ends `smelted` (only once `made` reaches the count), `out of fuel` (an
    empty fuel slot and nothing cooked for 15 s), `inventory full; output left in the
    furnace`, or `timeout` at 10 s an item plus 30 s (at most 11 minutes, so a stack of 64
    fits), and takes back what didn't cook, as `stop` does. Any end with `made` above 0 is
    `done`, with its reason. A
    furnace with no reachable container fails with that reason.
  - **`attack {mob}`** picks the nearest mob of that type within 16 blocks that the attack
    rules allow, holds the best weapon (a sword by tier, then an axe), and chases it with
    `navigateToEntity` (one hop toward it when that path is partial), swinging with
    `attackEntity` every 10 ticks within 3 blocks. It ends `killed`, `lost` (past 24
    blocks, or a handle that went invalid with no death seen: a despawn or an unloaded
    chunk), `health low` (under 6) or `timeout` at 30 s. `killed` needs the game's
    `entityDie` for that entity's id, or a valid handle at 0 health. The rules are checked again every
    step, so a mob named mid-fight ends it.
  - **The attack rules** (`targetRefusal`): the allowlist is the zombie family, skeleton,
    stray, spider, cave spider, creeper, slime, magma cube, witch, drowned, husk, phantom,
    pillager, vindicator, silverfish, endermite, hoglin, zoglin, blaze, ghast, wither
    skeleton and piglin brute. Never the bot, a player, a villager, a wandering trader, a
    mob with a name tag or a tamed one. A creeper only with a sword in the inventory, and
    the creeper reflex doesn't flee a creeper the bot is fighting. The wrapper refuses a
    mob off the list too (`botverbs.ATTACKABLE`, tested to equal the pack's list).
  - **`follow {player}`:** the wrapper resolves the name from its online list and
    `querytarget` (overworld only), as `go_to {player}` does, and sends the pack the name
    as the server lists it. The pack follows that player's entity id, never the bot (which
    BDS lists among the players), re-navigating at most once a second while they're more
    than 3 blocks off. It ends on `stop`, `the player left` (or changed dimension),
    `timeout` at 5 minutes (a `done`), or `lost` past 64 blocks, which a gate or a
    teleport causes and no path covers.
  - **The defend reflex** reads `world.afterEvents.entityHurt`, filtered to the bot's id,
    for the entity that hurt it. A listed mob (not a creeper) within 3 blocks that hurt it
    in the last 2 s is fought back (`reflex: "defend"`) when the bot's health is 10 or more
    and it has a weapon. Otherwise, or when the attack rules refuse that mob (a named
    zombie), the bot gets away with the flee walker (`reflex: "retreat"`). It works idle or
    mid-verb, interrupts the verb with the reason, and answers each hit once. No reflex cuts
    into a fight, and the eat reflex waits for one to end. A reflex that can't start is
    quiet for 10 s, per kind: an eat with nothing to eat never mutes the flee or defend,
    and a quiet defend still leaves the retreat.
  - **Arming, and the night it was for (2026-12-29).** A recorded goal on Test 42 ran
    from dusk to dawn in the dark oak forest with no weapon. Every hit started a
    retreat, the zombie followed, and the bot died three times. The model sent 9 verbs
    that came back "busy with flee" or "busy with retreat", and it never crafted the
    sword its primer asks for. So the pack now arms the bot itself:
    - A bot with no sword or axe that crafts or places at a crafting table makes a wooden
      sword from what it carries (`armIfBare`, `armPlan`: planks and a stick, else sticks
      from planks, else planks from a log). The answer says `armed`.
    - It never spends what that craft just made, so "craft planks, then a table" still
      gets its table, and with a sword the defend reflex fights back.
    - The backend holds a verb that comes back busy with a reflex. It waits up to 12 s,
      reading `running` from fresh observes, and sends the verb once more, so the model
      no longer spends a call on each.
  - **A place the game took and didn't do.** The same goal's crafting table, aimed at
    the block under a forest-floor spot, was used and never appeared.
    - Where the spot holds ground cover, the pack now uses the item on the cover itself,
      as a player does when clicking leaf litter, then on the block under it, then on the
      bot's other sides.
    - A failure says how many spots it `tried` and what was `under` the last one.
    - Pushed to the box with `POST /bot/pack`, the table placed on the forest floor at
      once. In the same test, the bot crafted planks and armed itself from the log it
      had left over.
  - The debug verb route takes the three verbs (`DEBUG_ACCESS.md`), and the on-box steps
    are `MINECRAFT_HOME_TEST.md`, "The bot (B1b)".
  - **Guesses for the box to confirm:** that a furnace block answers
    `minecraft:inventory` with slots in that order, and that a script-filled furnace
    starts cooking; the names `navigateToEntity`, `attackEntity` and `lookAtEntity`, and
    that `attackEntity` hits from 3 blocks; that `entityHurt`'s `damagingEntity` is the
    mob (a skeleton for its arrow); that `isValid` goes false on a mob's death; that `world.afterEvents.explosion` exists and its `getImpactedBlocks()` lists the blocks; and the
    ids `zombie_villager_v2` and `villager_v2`.

### B1c — Strip mining

After B1b, since it builds on B1a's verbs (owner's direction, 2026-12-28).

- **`strip_mine {y, direction, length, branch_every}`**, for example: go to y -58, dig a
  1×2 tunnel 64 blocks east, with a 1×2 side branch every 3 blocks. The pack runs it
  block by block, with no model call per block. The model decides only where to dig
  and when to head home.
- **While it digs**, the pack:
  - places a torch about every 8 blocks;
  - swaps to a fresh pickaxe when the one in hand is nearly worn out;
  - stops and backs off when lava or water is next to the block it would dig next,
    and seals that face with cobblestone if it has some;
  - stops when the inventory is full;
  - climbs out of a ravine or a hole the walking fallback can't (B1) by pillaring up:
    jumping and placing a block under itself;
  - reports each ore it found, with its coordinates.
- **Coming home:** it can come back to a named player or to a chest it placed, and hand
  over what it found (dropped at the player, or put in the chest).
- **Limits:**
  - Only in the bot's test world until B5.
  - It breaks only stone, deepslate, dirt, gravel, tuff and ores.
  - Never within the protected radius of anyone's places or beds, checked for every
    block. The protected set sent for a strip mine covers the whole tunnel's bounding
    box (main tunnel and branches) plus the protected radius, not B1a's 48-block square
    around the bot. The pack refuses any tunnel block outside the box the set was sent
    for, so a tunnel never digs past what was checked.
  - `length` at most 128.
- **Done when** a 64-block tunnel with branches finishes on the box, and its ore list
  matches what was mined.

**The first cut (shipped 2026-12-29).** `strip_mine {dir, down, length, branch_every,
branch_len}` and the `bot_strip_mine` tool:
- From the block the bot stands on, it digs a 2×2 spiral stair `down` blocks (at most 48),
  then a 1×2 tunnel `length` blocks `dir`ward (at most 32), with 1×2 side branches of
  `branch_len` (at most 4) to each side every `branch_every` blocks. Then it walks back up
  the stair to where it began. The plan is pure (`bot_rules.js` `stripPlan`,
  `stripHome`), and the pack digs it block by block.
- Before each block, it checks the same things as a climb: the block is one a strip mine
  digs (stone and its kinds, dirt, gravel, clay and ores; never sand, which falls, or
  anything placed), no lava, fire or water is beside it, the block is inside the window
  the protected points were sent for and not near a protected point, and the bot has a
  tool that gets its drop. Before each step it checks the floor: a one-block gap (the
  ground sloping away at the start) is filled once with a plain block the bot carries,
  and a deeper drop or a cave ends the mine. Any of these, a full inventory or a stuck
  step, ends the mine, and the bot walks home and says why. Gravel that falls back in is
  dug again a few times. Running out of time ends the digging, not the walk home, which
  has its own allowance. The stair starts at whichever corner of its 2×2 makes it end at
  the front corner, so the tunnel never runs through a step.
- A block in its way back (gravel fallen into the stair behind it) is dug out with
  whatever it holds, a bare hand if its pickaxe wore out, a few times a trip, when it is
  a block the mine may dig; one that won't break leaves it stuck, as before. Trial 26
  (2026-12-31) wore out its last pickaxe down a mine, found its way back filled, and
  stopped stuck at y 37, 34 blocks under its bed.
- It answers with what it broke and picked up, and every ore it dug or saw beside the
  tunnel (at most 32), with coordinates.
- **What it leaves for later:** torches, sealing a fluid face with cobblestone, swapping
  pickaxes before one wears out, pillaring out of a hole, handing the haul over, and
  tunnels past 32. A longer tunnel needs the protected set sent for its own bounding box,
  not B1a's window around the bot; until then the caps keep every block in that window.
- **On the box** (test world, by pack push): a mine 8 down with an 8-block tunnel and
  branches finished and came home (53 blocks, 43 cobblestone). A mine 30 down with a
  16-block tunnel and branches dug 132 blocks, found and dug a lapis vein at y 35 (25
  lapis), and came home when its stone pickaxe wore out. Two earlier tries ended on
  zombies in the dark oak forest at night, and the trial finished on peaceful. The
  first try showed the start problem the floor fill and the stand-block check fix.

### B2 — The brain: a goal becomes one agent turn on Qwen4

- **A `Minecraft_Bot` agent** (`agents.py`) whose only tools are the verbs (`bot_go`,
  `bot_collect`, `bot_craft`, `bot_smelt`, `bot_place`, `bot_attack`, `bot_eat`,
  `bot_follow`, `bot_say`, `bot_stop`, since the first box goal `bot_respawn`, and since B1c `bot_strip_mine`) and `bot_observe`. It has no notes, web, admin or
  console tools, and reads no scopes (§2). It is kept out of the owner's chat agents (the
  engine-only set in `agents.py`, or a new one).
  Each tool is a `.tool` sidecar with a `toolSummary.ts` entry (the `test_tool_step_polish`
  gate).
- **A goal is one headless turn** on the door's path (`LoopTurnExecutor`). The
  prompt carries the goal, the recipe names `craft` knows, a short survival primer (wood,
  then a table, then a wooden pickaxe, then stone…), and the first observation. Each tool
  result is the verb's outcome plus the new observation. **Low reasoning effort**, as GrowBot
  uses: a step is a short decision, not an essay.
- **The executor needs its own knobs.** Today `LoopTurnExecutor` sizes a turn from the global
  `agent.turn` effort, where low effort means 20 steps, and the loop has a 200k cost-token
  backstop. A goal needs more steps than that and low effort at once. So B2 adds a per-agent
  step budget, a per-agent effort and its own LLM task, plus a cost cap sized for 80 steps.
- **Its own lane.** A 20-minute goal on the workshop role would push the door's, the wiki's
  and intake's prefixes out of the cache, so the bot gets its own slot role, as GrowBot
  does (`SlotRole.GROWBOT`), with a `RoleReservation` sized above the compaction point plus
  the prompt (GrowBot's is 65,536).
- **Caps**: at most 80 tool calls and 20 minutes per goal, one goal at a time box-wide, and a
  daily cap on goals (10 to start). The owner's own chat goes first: before each model call
  the bot waits while an owner chat turn is running, tools included. `model_calls` only
  holds open model calls, so B2 builds a small roster of running owner turns (opened and
  closed around each turn, not each call) and checks it. The turn pauses (the verb `stop`s and the turn ends
  with "paused") when no real player is online, counting BDS's connected list minus the bot,
  so it never runs the GPU for an empty world. Its model calls are labeled
  `model_calls.about(activity=GAMES, kind="minecraft_bot")`, and a goal the debug API
  started carries `via=model_calls.DEBUG_TOKEN`, so the vitals page names it and doesn't show
  it as the owner's.
- **Context**: append-only, so the prompt cache holds from step to step. Rewriting older
  results would make every step prefill again. When a goal's context passes about 48k
  tokens, the turn compacts once into a summary of what's done and what's left. `AgentLoop`
  has no compaction inside a turn today, so this is new loop code with its own tests.
- **Who starts a goal**: the owner, through `POST /api/debug/minecraft/bot/goal {"goal": …}`,
  with `GET …/bot/runs` and `…/bot/runs/{id}` for the transcript, tool steps and timings,
  each with a `DEBUG_ACCESS.md` row. Runs live in `AgentRunLog`; if B2 needs a table of its
  own, it is owner-RLS'd with an isolation test (non-negotiable #3). The owner's PWA screen
  is B4 (GUI gate).
- **The first test**, run on the box and written here with its numbers: from a fresh spawn
  in daylight, *"get 10 oak logs, make a crafting table and a wooden pickaxe."* Record
  whether it finishes, the wall time, the model calls, the prefill and decode tokens, and
  where it got stuck. Then the same goal at night, and then *"get 3 iron ingots."*
- **Tests**: tool handlers against a fake wrapper, the argument checks, the caps, the pause,
  the compaction, the no-scope context, and a scripted multi-step goal with the LLM faked.
- **Done when** the daylight wood-to-pickaxe goal finishes on the box in at most 40 model
  calls and 10 minutes, at least two runs out of three, and the numbers are written here. If
  it doesn't, the numbers and where it stalled go to the owner before B3.
- **Built (B2, 2026-12-29; waiting for the box):**
  - **The agent** is `minecraft_bot` (`agents.py`, `minecraft_bot.prompt`): the eleven tools
    above and nothing else, no knowledge base, engine-only (a goal opens its session; no
    picker offers it). Its tools are `web`-class sidecars, so no wildcard agent can hold one,
    and each refuses outside a running goal. The handlers are `minecraft/botbrain.py`; each
    verb goes through `minecraft/bot.py`'s `send_verb`, the same path, saved-place lookup
    and protected-points send the debug console's verb route now uses too.
  - **A goal** is one turn on `LoopTurnExecutor` (`BotBrain.play`). The first message is the
    goal and the first observation. The primer and the recipe names are in the system
    prompt, which never changes, so it stays cached across goals. Each tool result is one
    outcome line from the pack's own fields, then the fresh observation, with each
    `{"untrusted": …}` value taken out and fenced on its own (`obs_text`).
  - **The knobs** are on `AgentProfile` (`turn_task`, `turn_effort`, `turn_steps`,
    `turn_cost_tokens`), read by `LoopTurnExecutor`. Every other persona leaves them at their
    defaults, so its turns are sized from `agent.turn` exactly as before. The bot runs on its
    own router task, `agent.minecraft_bot` (which follows `agent.turn`'s model, like jerv
    light's), at `low` on every call, with 84 rounds and 640,000 cost tokens (8k a step).
  - **Its lane** is `SlotRole.MINECRAFT_BOT`, capped at 65,536 on every pool. Its warm slot
    is freed third, after the small and browse ones.
  - **The caps**, all in code: the 81st verb, and the first after 20 minutes, end the turn
    (`tool_cap`, `timeout`), with a 60 s hard backstop over the whole goal. One goal runs
    at a time (409). There are 10 in any 24 hours, counted from the run log (429). `say`
    is held to 5 lines a goal. The owner's turns are a roster (`agent/owner_turns.py`)
    that `/chat` opens and closes around each turn. Before its first step a goal waits
    for it to empty, and so does each tool after its verb, since a model call always
    follows a result. A tool that finds nobody but the bot online `stop`s the verb and
    ends the turn `paused`. Model calls are `model_calls.about(activity=GAMES,
    kind="minecraft_bot", via=DEBUG_TOKEN)`.
  - **The compaction** is `agent/compaction.py`, hooked into `AgentLoop`
    (`allow_compaction`). Before each model call, if the last step's prompt and output
    passed 48,000 tokens, the context becomes the opening message plus a summary of
    what's done and what's left, once per turn. The summary is a low-effort call over the
    goal's step log (each verb, its arguments and the pack's outcome line, never the
    observations, so no player text is restated), falling back to the log's tail.
  - **The routes** are `POST /api/debug/minecraft/bot/goal` (202 with the run id),
    `GET …/bot/runs` and `GET …/bot/runs/{id}`, each with a `DEBUG_ACCESS.md` row. Runs
    are `app.runs` rows of each goal's own session, so there is no new table. Migration
    0422 adds `minecraft_bot` to the two agent CHECKs. The on-box steps are
    `MINECRAFT_HOME_TEST.md`, "The bot's brain (B2)".
  - **Changes from the text above:**
    - Flash-Next's pool now serves 12 slots, not 11, because `KvPool` needs a slot per role
      and its 11 were all taken. On a Flash-Next box this orphans the saved prefix files
      once. Qwen4's 14 are unchanged. The eviction ranks are renumbered with their order
      kept.
    - The daily cap is a rolling 24 hours, since the box's day has no fixed time zone here.
    - A goal spawns the body when `observe` says there is none, so "from a fresh spawn"
      needs no separate step.
    - `bot_place` takes `x`, `y`, `z` beside `block`, not a nested `at`, as flat arguments
      are easier for a small model.
    - `bot_attack` checks only the id's shape. The mob list stays the wrapper's and the
      pack's, which already refuse a mob off it.

- **The first goal on the box (2026-12-29, test world slot 4, daylight, empty inventory,
  `"alone": true`):** *"get 10 oak logs, make a crafting table and a wooden pickaxe."*
  - **Run 1, at easy:** it collected 6 logs, made 12 planks, then wandered south-west
    looking for more trees, was mobbed by zombies under the canopy and died. It had no
    verb to respawn with, so it ended there (45 steps, 23 model calls, 237 s, 11,460
    cost tokens) with a correct account of where it stopped.
  - **Run 2, at peaceful:** it **finished**. It collected 10 logs over 6 trips (the trees
    near spawn ran out, so it walked about 130 blocks), crafted planks, sticks and a
    table, placed the table and crafted the pickaxe. 51 steps, 25 model calls, 379 s
    (6.3 minutes), 13,116 cost tokens. That is inside the Done-when's 40 calls and 10
    minutes.
  - **Run 3, at normal, with `bot_respawn`:** it **finished** in 276 s (4.6 minutes), 57
    steps, 29 model calls and 16,531 cost tokens, holding a wooden pickaxe, sticks, planks
    and logs. That makes two of three runs inside the Done-when. Eleven seconds after it
    ended, idle, a mob killed it (an enderman, a skeleton and a spider were within 13
    blocks at daylight), so a finished goal should leave the bot somewhere safe; B2b's
    home base is where that belongs.
  - **What it changed:** a `bot_respawn` tool (the `respawn` verb, which B1a already had),
    and two primer lines: respawn and go back for your drops, and craft a wooden sword
    early where mobs are about. Prompt `agent-minecraft-bot-v2`.
  - The box's CPU sensor read 97 to 98 °C throughout, at 4 % load, with the GPU at 35 to
    56 °C. Another thread is looking at that reading; the bot made no difference to it.

- **First on the box (2026-12-29):** the first goal ended `paused` in half a second,
  because nobody but the bot was online, exactly as written. A goal the owner sends
  through the debug route can now say `"alone": true` to play an empty test world. That
  is a one-goal say-so with the same caps, not B2b's standing switch.

### B2b — Home base: a bot that lives in the world (owner, 2026-12-28)

The owner's goal: *"survive, collect enough to make a bed and chests, put all the inventory
in there and then just continuously mine, making the tools it needs and sleeping at night."*
B2's goals end after 20 minutes. This wave adds a **standing routine** that runs for as long
as the bot's test world is loaded. It needs B1b (`smelt`, `attack`), B1c (`strip_mine`) and
B2 (the agent and its lane), plus a box check before it starts that a SimulatedPlayer can
sleep in a bed at all.

- **New verbs** (B1's rules apply: one at a time, the protected window, the security rules):
  - `deposit {items | "all_but_kit"}` and `withdraw {item, count}` work on a chest within 4
    blocks that the bot placed itself.
  - `sleep` uses a bed the bot placed. It is refused while a hostile mob is within 8 blocks.
    It reports whether the night was skipped: that happens only if `playersSleepingPercentage`
    counts the bot alone, which the box checks on the test world.
  - `shear {mob}` shears a sheep (never a tamed or named one) for wool, or with no shears
    kills it for the wool it drops (2027-01-01).
  - `craft`'s recipe table gains the bed (3 wool + 3 planks), shears (2 iron ingots) and the
    iron pickaxe, sword and axe.
- **Home**
  - The bot remembers one home: a bed, and chests next to it that it placed.
  - Home is a protected point for everyone else, and its own chests are the only containers
    it opens. The bot's own bed, chests and spawn point are **exempt from its own protected
    radius**, because they are its placements (recorded when placed). Every other player's
    points still apply around home.
  - A first-day bootstrap builds it: wood, then a table, tools, a shelter at dusk, then
    wool and a bed, then chests.
- **The routine runs in the pack's code, not the model's.**
  - The loop:
    - check health, food and tools;
    - craft or smelt a replacement before a pickaxe breaks (wood, then stone, then iron);
    - strip mine;
    - walk home when the inventory is nearly full or night falls;
    - deposit everything but a kit (tools, food, torches);
    - sleep, and repeat.
  - It logs one progress line a minute: blocks mined, ores found, and what the chests hold.
- **After a death** the routine respawns at its bed, walks back to its home, withdraws a
  kit from its chests (or crafts one), and goes back to where it was digging. As a stated
  exception to B1's pickup rule, it may collect its **own** drops: only around the death the
  pack logged for the bot's recorded entity id, within 30 blocks and under 4 minutes old,
  and nothing at all when another player's logged death is within that radius.
  - The game keeps a spawn point only as long as the body, so a `spawn` with no spot puts
    the bot by its own newest bed (the world's spawn when that ground won't load), and any
    spawn sets its respawn point there. After a server restart on 2026-12-31 it had come back at the
    world's spawn, 300 blocks from home, and died twice on the walk back empty-handed.
  - **Hurt by day** (under 12 health), it walks home, eats if it is too hungry to heal, and
    waits there until it has 18 again, giving up for the day after two minutes without healing.
  - **Torches at home:** each morning a home with fewer than 2 of its own torches inside the
    wall's ring gets them at the ring's inner corners, a step up or down on a slope. It
    crafts them from coal and a stick, asks the chest for each once a day, and never
    stands on one. A dark ring is where mobs spawned by the bed: on
    2026-12-31 it died four times inside its own wall in one night, and then a creeper took
    the bed.
  - **Its own home on open ground:** a homeless bot with a bed in its pack puts it down on
    the nearest spot within 40 (16 found none in trial 21's forest) where every column 4 round is plain ground under open sky,
    within a block of the bed's height, the nearest with a tree within 20 first (trial 21
    settled on bare plains, wore out its pickaxes and had no wood within 32 to make
    another), else the nearest. The pack finds the spot when the routine plans, and
    a home with no chest gets the one in the pack. Under a dark oak canopy on 2026-12-31,
    mobs killed it twice by day and a creeper took the bed within ten minutes.
  - **Wood past its own wall by the gate:** a `collect` whose log stands beyond the bot's
    open wall walks out by the gate's spots first, as a `go_to` does, and from there may
    detour. Trial 25 (2026-12-31) stood in its home with a birch five blocks off past the
    wall, walked straight into the wall at every log, and stopped with no wood for a pickaxe.
  - **A ring of torches round the home:** once the two inner corners are lit, the morning's
    torches go on to eight spots 8 out round the bed (four sides and four corners), each
    at the bed's height or up to two steps up or down. The creepers that blew up its bed
    came from the dark outside the wall (trials 17 to 22, 2026-12-31; owner, the same day:
    "Time for torches too?").
  - **A bed made when its home is lost:** with no home and no bed, the routine makes one:
    wool from sheep, shorn or, with no shears, killed (eight tries a run, a minute's wait for wool to grow back when the sheep in sight are shorn, a walk 32 out a new way each time when none is in sight), planks from a
    log (cut from the trees near if it has none), then a bed at a crafting table in sight, which it then settles with as before.
    Creepers blew up its bed in trials 17 to 22 (2026-12-31), and each run stopped there.
    A death while homeless is picked up after by day first, as with a home: trial 23 was
    shot down cutting wood for the bed, and its wool lay where it fell.
  - **A creeper fought with a sword:** with a sword in the pack and health 14 or more, a
    creeper within 4 sets off a `strike` reflex in place of the flee: hit it, back off
    (away from home, as a flee bends) until it is 7 out or 2 s pass, close in, hit again,
    until it dies, blows up, is lost or health runs under 6. A fled creeper followed the bot
    through six flees and blew up its bed (trials 19 and 20, 2026-12-31). Hurt or with no
    sword, it still flees, and within 10 of its own bed too: there the flee bends away from
    home and the creeper that follows is fought out past it (trial 24: one hit by the bed,
    and the blast took the new bed).
  - **A creeper flee bends away from home:** at the bed's level, a flee that would end within
    10 of the bed turns up to 90 degrees off straight-away, so a blast that follows it misses
    the bed and chest. When no bend gets that far, and down a mine, it flees straight.
- **The model is the planner, not the driver.**
  - A routine call to Qwen4 happens only at a decision point: where to dig next, a step that
    failed twice, or a new night. There are **at most 6 calls an hour and 60 a day**.
  - Each call is one short turn through the same agent as B2, with the same scope.
  - The routine has its own counters, **separate from B2's 10 goals a day**. While it runs,
    it holds no goal slot. A goal the owner or a player sends pauses the routine, runs, and
    then the routine resumes.
  - Before each call it waits while an owner chat turn runs (B2's rule). The code loop
    keeps going meanwhile, because it uses no GPU.
- **Alone or not: a switch** (owner, 2026-12-28: "maybe I should have a toggle to turn
  them on"). *Work while nobody's on* is a per-bot switch, **off by default**. Off, the
  routine pauses when no real player is online, as a goal does. On, the code loop keeps
  running alone, with model calls still capped. It is stored with the slot's bot record
  (`bot_alone`), set by a debug route (`PUT /api/debug/minecraft/worlds/{slot}/bot-alone`)
  with a `DEBUG_ACCESS.md` row, and is a switch on B4's Bot card. Either way the routine
  runs only while its test world is the loaded world. A box update or a server stop ends it,
  and it resumes from its home at the next start if the slot's `bot` switch is still on.
- **A timer on the switch** (owner, 2026-12-28: "maybe also a timer, so like let him work
  for eight hours").
  - Turning the switch on takes an optional `hours` (1 to 24, or none for "until I turn it
    off"). The same `PUT …/bot-alone` route and its `DEBUG_ACCESS.md` row carry it.
  - It is stored as a wall-clock end time, `bot_alone_until`, beside `bot_alone`, so a
    restart doesn't reset it. Turning the switch off clears it.
  - The routine checks the stored end time at every step and at each start. So a timer
    that ran out while the server was stopped is already off when it comes back.
  - When the time passes, `bot_alone` turns itself off. The bot then acts as if the switch
    had been off all along: if nobody is online, it finishes its current step, walks home,
    deposits and pauses; if a player is on, it keeps working.
  - The Bot card offers 2, 4 or 8 hours or "until off", and shows the time left.
- **Done when**, on the box, from a fresh spawn, over one hour of real time and at least
  three sunrises:
  - the bot sets up a home with a bed and two chests;
  - it slept or sheltered each night, and it died at most once;
  - it crafted at least one replacement pickaxe and was never without one for more than a
    minute;
  - its chests hold at least 200 mined blocks and the ores it logged;
  - the model made at most 20 calls over the run.
  - The numbers are written here.

- **The box check before it starts (2026-12-30): a SimulatedPlayer can sleep.**
  - On Test 42 at night, `interactWithBlock` on a bed the bot had placed put it to sleep at
    once (`isSleeping` true within a second).
  - With no real player on, the night passed within 5 s (`playersSleepingPercentage`
    counts the bot alone).
- **Built, step 1 (the home's verbs):**
  - `sleep`, `deposit {items | "all_but_kit"}` and `withdraw {item, count}`.
  - Each works only on a bed or chest within 4 blocks that the bot placed (on the record).
  - The kit a deposit keeps is the best pickaxe, axe, shovel and sword, all food, and
    torches. A full chest leaves the rest in the inventory and says what's `left`.
  - A chest joined to another is refused, since the other half may be a player's, and
    the bot never places a chest beside one. A withdraw moves the chest's own stack, so
    enchantments, wear and contents come with it.
  - `sleep` is refused with a hostile mob within 8 blocks. It answers `slept` only when
    the night passed (the clock jumped further than the time in bed). Woken early, or
    still in bed after 10 s with players up, it fails, and it gets out of bed first, as
    it does on a `stop` or a reflex, so no walk starts from a bed. The eat reflex
    never wakes it. It fails when the game won't let the bot lie down, by day.
  - A bed's head half gets the same checks as the foot the bot clicks.
  - `craft` gains the bed, shears and the iron tools. The bed takes any 3 wool, mixed
    colors too, because the script crafts it, not the game's table; the bed is white.
  - Known gap, older than this step: a block the bot placed stays on its record until
    the bot itself breaks it. Broken by anything else and replaced by a player's chest
    or furnace on the same spot, it would still count as the bot's. The home record
    (step 2) checks this.
- **The box check for step 2 (2026-12-30): a SimulatedPlayer can shear.** On Test 42,
  `interactWithEntity` on a summoned sheep with shears in hand sheared it, and the bot
  walked over 3 wool. With the verb itself, the game answered `true` and the shear came
  back `sheared` with `count` 2, then 1.
- **The night it was armed for (2026-12-30, Test 42, after B1b's arming shipped):** a
  model goal to survive a night from dusk. It lived to dawn at full health with its
  wooden sword in hand (the night before it died 3 times). It escaped a group of
  zombies, a skeleton and a drowned up into the canopy, where its attacks couldn't reach
  them (0 hits) and it couldn't climb back down. About 35,000 tokens over 9 minutes.
  Walking down from a tree is a gap for the routine.
- **Built, step 2 (the home and wool, in review):**
  - `shear` takes no arguments: the nearest grown, unsheared sheep within 16 blocks that
    no one named or tamed, and never one within 8 blocks of a protected point (a sheep
    in a pen by a player's bed or saved place is theirs), so the route sends the points
    first, as for `collect`. It walks to it and uses shears on it, or with none kills it
    (since 2027-01-01) and takes the wool where it died. Only the
    game answering yes counts as its shear. It then walks over the wool that fell, for
    up to 3 s, never wool that already lay there, and answers `count`, the wool gained.
    A sheep that wanders near a protected point while the bot walks after it is left.
  - The home is derived, not stored: the bed the bot placed last in its dimension, and
    its chests within 4 blocks of it. Every observation carries it as `home {bed,
    chests}`, so the routine and the model read the same one, and a broken bed (off the
    record) moves home to the one before or to none.
  - The bot's own respawn point (`JB-Bot`'s, in the respawn records) is no longer sent as
    a protected point, so its bed doesn't keep it away from its own home. Every other
    player's point still is.
  - The routine (step 3) is next.
- **The iron pickaxe goal (2026-12-30, Test 42): it failed, and why.** A model goal to
  mine iron and coal, smelt 3 ingots and craft an iron pickaxe ran its 17 minutes to the
  verb cap with no iron, and the bot died 6 times. Two causes:
  - `collect` takes only a block with a face open to the air, so the iron ore its
    observation named a few blocks away, buried in stone, was out of reach ("no more
    iron_ore in reach"). A strip mine reported ores beside its tunnel, then walked home,
    and a `collect` of them failed the same way.
  - The goal ran into the night. Each death left the bot an empty inventory (its drops lie
    where it died), and bare-handed in the dark it died again within a minute. The
    routine's dusk rule (home and sleep, or shelter) and its own-drops pickup are the fix.
- **Built, step 2b (digging to a block, in review):** `mine_to {x, y, z}` digs to one block
  the bot knows of, by strip mine's rules and with its body (the same per-block checks,
  stops, deadline and way home). The plan stairs down or up a block a step along the
  longer way across and tunnels the rest at the block's height. Steeper than a stair can
  go, it spirals down first. Of the ways tried, the shortest that never digs out a floor
  it stood on wins, so the way home is always there. It reaches up to 24 blocks across, 48
  down and 8 up (a stair up no steeper than one a step). It breaks the block, steps into
  its spot (picking up the drop), walks back, and answers `reached`. The model has it as
  `bot_mine_to`, and the prompt (v5) says to use it for an ore buried in stone, and lists
  the iron tools, bed and shears.
  - They're debug verbs for now; the routine (step 3) is what will use them.
- **Built, step 3 (the routine):** the standing work loop is ordinary backend
  code (`jbrain/minecraft/routine.py`) with no model calls: each step it observes, picks one
  verb by a fixed policy, sends it through the same checks as a debug verb, and learns from
  the answer. By day it strip mines, each mine from its own site: parallel lanes north and
  south of the home, 11 blocks apart and alternating east and west of it (a stair dug
  beside another's digs out its floors, so mines never share a spot). It digs to the iron, coal, gold and diamond
  ores a mine passes (up to three a mine, with `mine_to`), and goes home with a full pack.
  From dusk it walks home, puts all but its kit in the chests and sleeps through the night,
  waiting at home if a player is still up. It takes a pickaxe from a chest (the best first) or
  crafts a stone one when its own breaks, respawns after a death, and stops (with why) when a verb fails
  three times in a row, when it has no home, when it can't put things away (the chests full,
  none, or out of reach), or when its hours run out, home with things put away. An ore past
  `mine_to`'s reach from the mine's start is never a trip. The observation keeps the
  bot's tools when it trims a long bag, so the loop never thinks its pickaxe gone.
  The "work while nobody's on" switch is `alone`: off, it pauses while no player
  is online. One routine at a time, never beside a goal. The debug API starts it for a
  quarter hour to 24 hours (`/minecraft/bot/routine`).
  - A backend restart (an Ops → Update's included) ends a running routine today, so it
    is started again after one.
  - First box trial (Test 42, 2026-12-30, a quarter hour, alone): the first mine broke 145
    blocks and found four coal ores before its stone pickaxe wore out. The walk home then
    fell into the mine's own stair, which opened between the start and the bed, and was
    stuck three times, so the routine stopped. Each mine now stairs down up to 3 blocks
    less, so the pack turns its stair square to the far side of the start from home. A
    worn-out pickaxe with an empty chest and no sticks still stops it ("no pickaxe"),
    which the first-day bootstrap is for.
  - Second trial (same day, after the stair fix, on fresh ground away from the first
    trial's holes): the first site was under a tree (a dark oak log in the way, so on to
    the next), and the second mine broke 134 blocks before an ore that needs an iron
    pickaxe stopped it. Then a creeper made the bot flee three times from its ore trips,
    each counted as a failure, so the routine stopped. Now an interruption by a reflex
    is waited out and never a failure, and the bot walks back to the mine's start before
    the next ore trip. The go_to walker still can't climb out of a pit two blocks deep,
    which a scarred test area showed: the next thing to design out.
  - Third trial (same day, after that fix): the second trial's home had been wrecked by a
    creeper and was swarming with mobs, so the bot got a fresh home. Its second mine went
    down to y 19, where a zombie villager killed it. It came back at the world's spawn,
    200 blocks from home, since a bed sets a respawn point only once slept in, and it
    died twice more walking home at night. Now a bed the bot places sets its respawn
    point beside the bed (`place` answers `spawn`), and four deaths in one run stop the
    routine. Surviving mobs underground (armor, torches, fighting back in a tunnel) is
    the gap these trials keep showing.
  - Fourth trial (same day, after that fix): the bed it placed answered `spawn: true`.
    Its first mine broke 249 blocks; home at dusk, it stood on the bed's far side, out of
    reach of the chest beside the bed, so putting away failed and the routine stopped (as
    it should for a chest out of reach). The observation's `home` now carries the newest
    chest's spot (`chest`), and the routine walks to it before putting away or taking a
    pickaxe. The trial also showed the bot's chunks may not load after a teleport with
    no player near (blocks read as unloaded), which a ticking area around the test home
    worked around. The cause, found on the box with a pushed debug script: the pack moved
    its own ticking area by removing it and adding it again under the same name in one
    tick, which the game refuses (the add answers a count of 0), so after any move far
    enough the bot had none. The area now moves by adding the next under the other of
    two names before removing the last, a refused add is tried again 100 ticks on, and a
    spawn clears a last body's areas a tick before adding its own.
  - Fifth trial (same day, with that area fix pushed): the bot's ground stayed loaded the
    whole way down. Its first mine met a cave under the next spot; its second dug for
    about four minutes, then a creeper made it flee down in the tunnel, and the walks back
    and home (go_to, which can't climb a stair) were stuck three times, so the routine
    stopped. Now a mine a reflex or a stop cuts short keeps its way out, the spots it
    stood on back to its start (`way_out: true` on the answer, which also counts what it
    broke), and the routine's first step after one is `leave_mine`, which walks that way
    out from the spot on it nearest the bot, before any walk.
  - Sixth trial (same day, with `leave_mine`): five mines broke 461 blocks, and it went
    home at dusk and fought off two zombies there. Then a creeper blew up the home, bed
    and chest. The newest bed left on the bot's record was an old one 220 blocks away,
    so the routine took that as home and walked to it at night; skeletons, spiders and
    zombies killed it four times on the way, and with nothing picked back up its kit was
    gone. Now the routine keeps the bed it began with, takes a bed put back within 16
    blocks as the same home, and stops ("its bed … is gone") at one farther off.
    Surviving the night at home (a shelter, armor, torches) and picking up its own drops
    are the gaps this trial showed.
  - **Built, a night in a hole:** when a night's sleep fails (a mob within 8 blocks, players
    up), the routine's next step is `hole_up`. The pack digs a shaft three blocks down
    where the bot stands, drops in, covers the top with a plain block placed against the
    side, and waits there until the sun is well up (time of day 500, when undead burn) or
    ten minutes pass; then it digs a three-step stair out to one side and climbs it. It
    plans the hole first and refuses one over a cave or a drop, with a cave beside it, or
    with no side whose steps stand on solid ground under open air (so a bed or chest on
    the ground beside it is never undermined), and every block it digs passes the strip
    mine's rules. A creeper over the cover sets off no flee, since a flee can't leave the
    shaft. Sent again while down its hole (a reflex cut in), it carries on from where it
    is; the answer's `hole` says whether the bot is still down, and the routine sends
    `hole_up` before anything else until it's out. A hole it can't dig is a fault, and the
    next night tries the bed first again.
  - **Built, a night out on a straw bed** (owner, 2026-12-31: "maybe it needs to take a bed
    with it"): the straw bed from the 26.3 update is in our version (the box handed one
    over by `give` on 1.26.71). It skips a night, breaks on waking and sets no respawn
    point, so the bot carries straw beds and keeps its real bed at home. Farther than 32
    blocks from home as dusk falls, with one in the pack, the routine waits where it is,
    puts it down ahead at night and sleeps in it (the nearer of its own beds); it never
    counts as the home, and a death still respawns by the home bed. A straw bed it can't
    put down sends it home as before; one it couldn't sleep in (a mob about) has it hole
    up right there.
  - Seventh trial (same day, a fresh home 70 blocks west): the first mine broke 324
    blocks, and with more pickaxes given a second broke 312 more. That second mine began
    near noon and took 7 minutes, so it was still out at night; a creeper cut it short by
    the home and the bot died. Back at its bed, it was sent to put things away from an
    observation taken mid-flee, out of the chest's reach, which stopped the routine. Now a
    mine's tunnel is cut short to be back by dusk (about 60 ticks a move, stair and way
    back included), none under 8 blocks starts (the bot goes home and waits instead), and
    an ore trip that would not be back by dusk waits for the morning, and nothing is
    decided while the bot is busy (the observation's `running`).
  - Eighth trial (same day, a new home again, as a creeper had taken the seventh's bed):
    two full nights at home, slept both, and 899 blocks over four mines and two ore trips.
    On the third day zombies killed it twice, one down an ore trip at y 29, and with its
    spare pickaxes lost the routine stopped ("no pickaxe"). Between the deaths it walked
    back and forth between the mine's start and home: an ore trip too late in the day was
    judged after the walk to the mine, so it walked there, found it late, and went home,
    over and over. The trip is now judged first, and twelve walks in a row with nothing
    else between stop the routine. Fighting back underground and picking up its own
    drops are the gaps left.
  - `recover` (after trial 8): at respawn, before the body leaves, the pack reads the item
    entities lying within 4 blocks of where it died that are kinds it was carrying, and
    the respawn answer counts them (`drops`). By day the routine's next step is
    `recover`. The pack walks back for those item entities only, never anything else
    lying there, so another player's drops stay put. When it died in a dig, it goes back
    in by the dig's own way out, walked the other way, as a walk can't take a stair, and
    it keeps that way for `leave_mine`. It never digs. It is tried once, got or not, and
    a death at night leaves the things lying.
  - The policy moved into the pack (owner, 2026-12-31: changes to it shouldn't wait on an
    update). `jbrain-bot/scripts/routine.js` is the routine's `decide` and `learn`, the
    same policy as `routine.py`'s, checked step for step against it over 60,000 random
    steps before the move. The backend's runner asks the pack's `plan` op for each step,
    runs it through `run_verb` as before (protected points and all), and asks again. The
    pack learns from its own answer to that step, never one passed back through the
    console, and is told why when the backend got none (`blip`); a step it was never sent
    (the plan's answer lost) is answered again, not learned. Its state is kept on the
    world, so a push of a new policy takes effect at the next step, and a body the push's
    reload took is spawned back where it stood, once a load. The Python policy runs
    only for a pack with no `plan` op, and goes once every box runs one that has it.
  - Ninth trial (2026-12-31, from trial 8's home): 275 blocks over two mines and an ore
    dug. Underground it fought and killed a zombie with its pickaxe, and `recover` twice
    picked up everything it had dropped. On the surface it "got away" from zombies six
    times running and died to them four times, which stopped the run. A mob that hurts
    from up close (`CLOSE_RANGE`: zombies, spiders, slimes and their kin) is as fast as the
    bot, so it is now fought anywhere with what it holds, down to `LOW_HEALTH`; one that
    shoots is still fought only armed and at `DEFEND_HEALTH`, or underground. This was
    the first fix tried with a pack push alone, mid-trial.
  - Fighting back underground (after trial 8): with natural rock in the three blocks over
    its head (never a roof, glass or a canopy), the defend reflex fights a listed mob that
    hurt it down to `LOW_HEALTH` (6), armed or not, as running down a tunnel one block
    wide was no escape and a zombie followed it.
    With no sword or axe a fight holds its best pickaxe, then a shovel (`bestMelee`).
  - Armor (after trial 10, 2026-12-31: three zombies at once in the rain, where undead
    don't burn by day, killed it in a few minutes with a pickaxe in hand). The pack puts
    on the best armor it carries every second (`armorToWear`: leather up to netherite,
    never a turtle shell or an elytra), whatever brought it in, and keeps what it wears
    with its inventory, so a despawn, a reload or a death's pickup gives it back. Each
    morning at home the routine works toward iron armor before mining, chestplate first:
    it places a crafting table it carries (kept through the night's putting away, as is a
    furnace), crafts a furnace from 8 cobblestone and places it, both from beside the
    bed, asks its chest once a morning for each of ingots, raw iron and coal (the whole
    set's worth), and smelts and crafts piece by piece. Those steps are marked
    `armor`, so one that fails or lacks what it needs leaves armor for the next morning,
    never a fault that stops the routine. The home's table and furnace are its own,
    within 8 blocks of the bed (`homeOf`), and it walks to each before using it.
    Only the pack's policy does this; the Python fallback doesn't.
  - The home's wall (`home_wall`, after trial 10): a ring of plain blocks three out from
    the bed (`wallPlan`), each column two over the highest ground beside it outside (so
    nothing walks or jumps over), a one-block dip under it filled first, with a two-high
    gate on the south side. The pack builds it from inside the ring, walking round, and
    refuses it for ground that drops away or banks up, water or lava, its own chest,
    furnace, table or bed in the ring, or anything there that isn't a full block (a
    flower, a fence). Its record (`jb:bot:wall`) names the gate and each gate block the bot
    put in, written as it goes in; only those are ever dug, and nothing else it places
    goes in the gateway. The observation's `home.wall` (open or shut) is
    the routine's word on the wall, as the routine's own state starts again each run.
    Each morning at home, before the armor, the routine sends it once, a repair once it
    stands; short of blocks, it asks the chest for cobblestone once, and a refusal of the
    ground's is final for that bed. At dusk, once things are put away, it shuts the gate
    from inside (not when the run's time is up); by day the gate opens before anything
    else, and a gate that won't open is the one wall fault that counts toward the stop.
    A gate it shut around an older bed near this one (a bed moved) is still opened.
    The inside is open to the sky and unlit, and spiders climb: a torch and a lip are
    for later; so is a way home for a bot left outside a shut ring at night.
    It needs the wrapper's update (a new verb), so it can't be tried by a pack push alone.
  - Eleventh trial (2026-12-31, after the update brought armor and the wall): the bot
    began in a fight by the bed, went straight to mine, and died three times in four
    minutes; back home, the wall was refused, as the test world's ground by the bed isn't
    flat and the gate could only go south. Pushed mid-trial: a gate on the first side
    with room for one, stands and the gate a block up or down, a wall's ground counted in
    full blocks only (no gap under one over a flower), and an unwalled home walked back
    to before anything else. A second try ended when a creeper had blown up the bed: the
    fresh run took the record's older bed 300 blocks off as home and walked there. A
    fresh run now keeps the last run's home, so that stops ("its bed … is gone"); a bed
    the bot places itself forgets it, which is how a home moves on purpose. A wall
    column fills every open spot up from its unbroken ground, so a leaf overhead leaves
    no gap, and a gate low in a dip is passed over for another side.
  - Twelfth trial (same day, pushed with no update): four mines and 81 blocks; it died
    once in a mine and `recover` picked up all 12 things. The wall was refused again,
    the home's ground rising to a bank on one side, so a ring column may now stand four
    over the bed's floor (ground three up beside it). A restart then stopped at once,
    "the chests are full": the test world's home chest holds eight trials' worth.
  - Thirteenth trial (same day): creepers had cratered the home and blown up its bed and
    chest, and zombies held the shade of an oak beside it by day. With the craters filled,
    the wall was refused twice more and fixed both times by pack push: the oak's leaves
    over open air read as a bank (a tree two up and higher no longer counts), and the bot
    stood on the chest to build a corner it couldn't reach (it never stands on a station
    now, and a block that won't go in gets one more try from its spot's center). Then it
    built all 50 blocks and shut and opened its gate. Mining from there, its one pickaxe
    wore out after 148 blocks and the run stopped for want of two sticks: it now cuts a
    tree by home for planks and sticks, makes and sets down a crafting table if the home
    has none, and crafts a stone pickaxe (seen on the box, end to end). Walled in with the
    gate open, its walk to the next mine ran into the wall three times: a walk across
    the wall now goes by the gate's inner and outer spots. Left over from it: a flee after
    dark that takes the bot past a shut gate. Its walk home now stops at the gate's outer
    spot and the routine opens the gate from there, at any hour, shutting it again from
    inside at dusk.
  - Fourteenth trial (same day, cut short for an update): three mines and 94 blocks, then a
    skeleton killed it 45 down; it couldn't climb back to its things, and with no
    cobblestone left it stopped. With none, it now makes a wooden pickaxe from a tree by
    home, which mines the stone for the next.
  - Twenty-seventh trial (2027-01-01): at dusk it put its sticks and 362 cobblestone in
    the chest with the rest, found no pickaxe there next morning, found no tree it could
    reach, and stopped with nothing to make one with. With no pickaxe in the chest it now
    takes sticks and cobblestone out of it too, and three iron ingots at hand make an
    iron pickaxe ahead of stone.
  - Twenty-eighth trial (same night): stopped at once with "the chests are full", its one
    chest full of what its mines dug up. A deposit into a full chest now throws rubble
    away (cobblestone, cobbled deepslate, dirt, gravel, tuff, granite, diorite, andesite and
    the like, never anything else): the pack's own at once, and the chest's, the smallest
    stack first, to make room for anything worth more. The chest always keeps 128
    cobblestone for walls, furnaces and pickaxes. It answers with what it threw away
    (`thrown`). A chest full of things worth more still stops the run.
  - Twenty-ninth trial (same night, after an update): its bed, chest and table were gone,
    blown away while it stood idle by them, and it stopped with no home and no bed. It had
    3 raw iron and 360 cobblestone. With no home and no bed it now digs in at night
    (`hole_up`) instead of working in the dark. By day it gets wool with no shears at
    all (Jeff, 2027-01-01: "it doesn't need shears, just kill the sheep"): `shear` without
    shears kills the nearest grown, unsheared, unnamed sheep it may (never one by a
    protected point) and picks up the wool it drops. It makes the bed at a table it sets
    down if none is near. A table that won't go down ends that for the run.
  - Thirtieth trial (same night, homeless from the start): it found sheep, killed two for
    2 wool, and spent its other six tries on chases that ran out of time, then stopped.
    Left standing idle, zombies killed it that night. A try that gets wool no longer counts
    against the eight, and a kill gets 60 s, not the shear's 30.
  - Thirty-first trial: no sheep were left near its old home, and its look for them walked
    the same 32-block square round and round. Each leg of the look is now longer by 32
    every other leg, a spiral out.
  - Thirty-third trial (started by sheep in a ravine at dusk): its hole was refused ("no
    side to dig a way out"), so it hunted sheep in the dark and died four times. A homeless
    bot with no bed now stops at dusk and digs in at nightfall. A refused hole moves it 8
    blocks and tries again, up to four spots a night, none of them counted as a fault.
  - **A new world each trial (Jeff, 2027-01-01: "start it with a new seed every single
    time to randomize it").** Slots 4 and 5 take turns over the debug API. The one not
    loaded is made or reset with a random seed and loaded once to generate it. The other
    is loaded back so the new `level.dat` is free, Beta APIs and the bot's switch go on,
    and the new world is loaded. It is three restarts, each refused while anyone is on.
    Turning Beta APIs on at generation, in one step, is the gap to design out. On the
    first new world (seed 437413341) the world spawn stood at y 320, the build limit. The
    bot, spawned and respawned there with no bed, fell and died three times. A spawn or
    respawn more than 3 over its column's top block is now set down on it. On the
    second new world the column under the spawn couldn't be read before the body was
    there, so a spawn with no bed is also checked two ticks on and set down then.
  - Thirty-fifth trial (the new world, from nothing): its look for sheep spiraled out
    about 90 blocks in a day's eight tries, found one sheep in 200 blocks' worth of
    loaded ground but not within reach, and stopped. A day's tries that run out now
    wait for nightfall, dig in, and start again the next day, the spiral going on from
    where it got to, for up to three days before the run stops.
  - Thirty-sixth trial (a second new world, from nothing): it dug in each nightfall and
    lived through three nights, but found no sheep in three days of looking, and spent the
    rest of each day standing still. Those spare hours now go on wood: it cuts logs until
    it has the 7 planks' worth a bed and its table take, before it waits.
  - Thirty-seventh trial (a third new world): it drowned twice at one lake, a walk ending
    with its head under. Whatever it is doing, a head under water is now a jump each
    loop, the game's only way to swim up. It went three days bare-handed, with no sheep,
    and stopped after four deaths. A homeless bot's spare hours now make its first tools
    before the bed's wood: a table set down where it is, then a wooden sword and
    pickaxe, with the bed's 3 planks kept back.
  - Trial 38 (slot4, seed 64494366, world spawn in a lake) drowned three times with the
    swim fix in. Tried live: a simulated player's `jump()` answers false in water and it
    sinks, while `applyImpulse` works on it. It now swims up with a push of
    `SWIM_LIFT` each loop its head is wet.
  - Trial 39 (slot5, seed 898093980) floated on its spawn lake instead of drowning. It
    found no sheep and no trees within 32 blocks, and the run stopped the first night
    after four refused holes ("stand on solid ground"), each 8 blocks on and still in
    water. With every kind of log looked for, it now walks up to `WOOD_ROAMS` legs of
    `WOOD_ROAM` a day to look again. Each hole spot is further on than the last (8, 16,
    24 blocks).
  - Trial 40 (slot4, seed 866434860) suffocated four times in six minutes. The world
    spawn's column was unread, so the bot went in at the y 64 guess, inside a hill, and
    the set-down two ticks on still read no top. Now the set-down looks again, up to
    `SET_DOWN_TRIES` times, until the column reads. A body set in solid ground under the
    top goes up onto it.
  - Trial 41 (slot5, seed 1630668266) still suffocated on its first spawn, in solid
    stone at y 64 to 72. Ten looks two ticks apart weren't long enough for the column to
    read. The looks now go on `SET_DOWN_GAP` ticks apart for about ten seconds, as long
    as a buried body lasts at full health. Its night stopped the run too: all four hole
    spots on its hillside were refused ("no side to dig a way out"), as the stair out
    wanted open air over every step. A side whose stair air is earth, topsoil or rock
    (never cobblestone), with nothing over it that falls, is now taken when no open side
    is and no wall of its own stands about. That air is dug out first, from the ground.
  - Trial 42 (slot4, seed 509671591), from nothing, had a bed, home, furnace, stone
    pickaxe and two strip mines by the end of day 1, with no deaths. Its walk home came up
    short in its mine's tunnel, twelve blocks under the bed. The routine measured home
    flat, so it took that for home, and it failed its sleep (and its hole) there until
    the run stopped. Home now also has to be within `HOME_RISE` of the bed's height.
  - Trial 43 (slot5, seed 1881250262) made wooden tools, spent a night in a hole and
    killed three sheep. Then it died four times to mobs over two days, and each death
    cost it its tools. Trial 44 (slot4, seed 1006534318) died four times on day 1: to the
    new world's leftover night mobs (the trial start now sets the day a minute before the
    spawn), and once drowned in a pocket of water under a grass bank, pushed up against
    it. With its head under water and plain ground (`isEarth`) right over it, it now digs
    through that roof.
  - Trial 45 (slot5, seed 1666370039) walked on to find wood and spent its first night in
    a hole. It climbed out at tick 500, into a zombie still standing by the hole, and was
    killed. A hole is now left at `HOLE_OUT_TICKS` 2000, once the night's zombies have
    burned, and its longest wait (`HOLE_MAX_TICKS`) covers a hole dug at nightfall until
    then. On night 2, all its hole spots were refused on sand and ice ("a strip mine digs
    only stone, dirt and ores"), and the run stopped. A hole now also digs `HOLE_SOFT`: a
    desert's or snowfield's ground, never ice.
  - Trial 46 (slot4, seed 1892221077) had all four hole spots refused in a wood on its
    first night (leaves over, a cave, water), and the run stopped. It now tries
    `HOLE_SPOTS` 8, turning all four ways, each spot up to 48 blocks on.
  - Trial 47 was cut off by an update. Trial 48 (slot4, seed 1808672988), on snowy slopes,
    walked into powder snow twice and froze to death both times. The pathfinder walks
    over it as ground. Sunk in it (feet or head), the bot now digs it out, head first,
    and pushes up, except in a mine.
  - The owner (2027-01-01): the bed comes first once it is alive. With no sheep near, it
    "runs in a straight line as fast as possible until it achieves a biome or an area
    that has a sheep", and an ocean may get in the way. The sheep search is now a
    straight line east, in `SHEEP_LEG` 96-block legs, up to `SHEEP_LEGS` a day. A leg it
    can't walk (an ocean, a cliff) turns it a quarter round, and that is never a fault.
    "No sheep near" no longer spends a try, but a chase that gets no wool still does.
    Setting `isSprinting` on its own made no difference on the box (about 60 s for 60
    blocks either way). Timed position by position, the pathed walk moved at about 3
    blocks a second but wound up to 20 blocks off the line, about 1.5 overall. A trip of
    `STRAIGHT_FROM` 60 blocks or more is now run straight at, hop by hop, sprinting. The
    pathed headings are the fallback for a hop the run can't make, and that costs no
    try. On the box, 94 blocks took 36 s that way.
    Trial 49 spawned in a stone hollow by its spawn with no pickaxe and spent its day
    "stuck". A hop's last try now climbs out by digging soft stone by hand (`byHand`:
    stone, andesite, diorite, granite, tuff and the like), giving up the drop. Earlier
    tries still need the tool.
    Trial 50 walked 1,000 blocks by sheep 40 blocks off, as the bot only saw mobs within
    16 and only looked at each leg's end. Sheep are now seen within `SHEEP_SIGHT` (40,
    the protected window's reach), the shear chases from there, and a leg out to sheep
    ends as soon as one it may take is in sight.
    Its first kill there picked up no wool. A killed mob drops its loot only once its
    death has played out, so the shear now waits `DEATH_DROP_TICKS` for it, at the spot
    the last hit knocked the sheep to.
    Trial 51 chased one sheep it couldn't reach three times over. A sheep whose chase
    runs out of time is now passed over for `SHUN_TICKS` (3 minutes). It is left out of
    what the bot observes, so the routine walks on to look for others.
    Trial 52 had its three wool by noon, on a plain with no tree within 32 blocks. It
    walked its three 48-block legs and the run stopped, with a message blaming the wool.
    The look for trees is now a straight line like the sheep's: legs of `WOOD_ROAM` 64
    (twice the collect's reach, so no tree along it goes unseen), up to `WOOD_ROAMS` 16 a
    day, a quarter round when a leg can't be walked. A day whose legs run out digs in and
    looks again tomorrow, counted against `SHEEP_DAYS`. Only the last day's stop says "no
    trees".
    Trial 52's bot then died in the dark three times, losing its wool. It had waited out
    dusk, and was chased off every hole it began after dark. A homeless bot now digs in
    from dusk, before the night's mobs are about. `HOLE_MAX_TICKS` is now 16000, which
    covers a hole dug at dusk until it is out in daylight.
    Trial 53 lost two shear tries to sheep 35 to 40 blocks off that ran past the edge
    of the area the protected points were sent for when hit. That now fails as "the
    sheep ran past the protected points' area", which spends no try, and the shear is
    sent again with points centered on the bot. Three a day spend no try; after that
    each counts, so a sheep drifting back and forth over the edge can't hold the bot.
    Trial 53 then stopped on the corner of a grass block at a ravine's edge, its middle
    over open air: every walk read that as a drop and every hole as no ground to dig. A
    verb that plans from underfoot (go_to, collect, the mines, hole_up, home_wall) now
    first sets the bot on the middle of the block that holds it up.
    Trial 54 made and placed its bed within minutes, then walked between its bed and its
    table six blocks off twelve times: the pickaxe step sent it to the table, and away
    from home the day's steps sent it back. A pickaxe craft at the table now happens there.
    Then it mined, wore out its first pickaxe, found every kind of tree by home looked
    for, and stopped with "no pickaxe, and nothing to make one with". A homed bot now
    walks the straight tree line too for a pickaxe's wood, four 64-block legs a day,
    cutting what it finds out there, and the legs come back with each night's sleep.
    Trial 55 spawned in a mangrove swamp and most legs out stuck a few blocks in: standing
    on mud (0.875 high) its feet read as inside the mud, so each mud block ahead was a step
    up, and roots over the mud were walls it might not dig. Its look ahead now takes its
    feet from a quarter block up, and mud, mangrove roots, moss and rooted dirt are natural
    blocks it digs by hand. Rerun live from the same spot, a leg that had stuck 4 blocks
    in went 79.
    Trial 56 (seed 1356617376) had a home, a stone pickaxe and a furnace on day one, slept,
    and dug four mines and 185 blocks with no deaths. Then its walk to the fourth site fell
    25 blocks into a cave. It mined from the cave's floor and wore out its pickaxe there, a
    creeper blast dropped it further, and its walks home were stuck. A site walk that ends
    more than 8 blocks under home's level now skips that site: it walks home first, to
    home's height with its pickaxe whole so its climbs can dig, and a cave it cannot
    climb out of stops the run saying so.
    Trial 57 made and placed its bed, then stood on the top of a slope by it to set down its
    crafting table: every spot at its level ahead, beside and behind had open air under it,
    and three places failed. "Ahead" now also tries the four spots a step down.
    Resumed, it dug 3 mines and 108 blocks, found 2 ores, made a furnace and slept in its
    bed. Then it stood still at its torch corners and its gate: its home sits on a slope,
    and those spots carry the bed's height, two over the ground there, where no walk ever
    arrives. A go_to's height over open air now walks to the ground under it (up to 3
    lower); a height under the column's top (a mine, a cave) is kept.
    Trial 58 (seed 438271705) found no sheep on its first day, and at dusk every hole spot
    by a lake was refused. It died once, tried again from its spawn, and the run stopped
    for a night out of holes. Such a night is now waited out where it is, with its
    reflexes fighting or running, and a death's respawn tries the night's holes again.
    Only the last day's night, or the run winding down, still stops.
    Trial 59 (seed 63355296) had no pickaxe on a stony hill at dusk: all eight hole spots
    were refused with "needs a wooden_pickaxe". A hole now digs soft stone by hand, as a
    climb out of a pit does, and as stone dug by hand drops nothing, the cover then needs
    a plain block in the pack: refused for one, a homeless night collects a little dirt
    first, then tries again.
    On day 2 it had its three wool but stopped "stuck" on the leaves 5 blocks over its
    own crafting table: a hop to its own column is no move, and only a failed step
    sideways dug down. Standing over its goal, it now digs down through the canopy first.
    Trial 60 (seed 538130391) was the best run yet: a bed, a furnace, a walled and lit
    home, 15 mines, 907 blocks and 6 ores in three days with no deaths. Then a skeleton in
    the birch wood by its home shot it at health 6; each time it ran 8 blocks (still in
    bow range), walked back home to rest, and was shot again, four deaths in ten minutes.
    Shot at and hurt, it now digs a covered hole where it got away to and rests there, out
    of the arrows: a `hole_up` begun by day is a rest, out once healed (health 18) or
    after 2400 ticks, and one begun at dusk still waits for the sun. A new retreat from a
    shooter asks again, up to three holes until it is healed; a shot in the dark is
    forgotten. Any `hole_up` begun between ticks 2000 and 11000 is now such a rest,
    answering "rested"; one that runs into the night answers "out" at sunup and counts as
    a night done. No new arg, so no update.
    Trial 61 (seed 351784274) killed one sheep, gave up on the others after two chases
    timed out, and then waited out most of the day "for their wool to grow back". The shear
    now says when the wooly sheep near are ones it can't reach, and the routine walks a leg
    on from them as if none were in sight.
    Trial 62 (seed 431164879) walked 420 blocks for sheep, made a home on a hill, mined,
    and fought off a creeper; then an ore trip's way back up its stair stuck 10 blocks
    under home, and three walks home ("stuck") stopped the run. A step up is a jump, so
    the way back now also digs out a block over the head of where it stands, unless sand or
    gravel sits on it. Still open: the same head room on a leave_mine, which never digs.
    Trial 63 (seed 10007429) lost one life to a drowned on its sheep line, then built a
    walled, lit home and dug 8 mines and 440 blocks. A strip mine's next spot filled with
    gravel from above as it stepped in; it turned home and stuck on a clear step of its
    stair, and the walks home that followed ran into water. A spot refilled by sand or
    gravel is now dug again (a few times a spot), and a way back stuck on a clear step
    backs off a step and tries again (three times a trip).
    Trial 64 (seed 827456575) cut the trunk under its new crafting table and stood 4
    blocks under it; every walk there was "stuck", and the run stopped in its first
    minutes. A walk with climbs whose every way round failed within 3 blocks of its
    goal's column, 2 or more under it, now digs a stair up, the goal's way first and a
    quarter round when a way won't dig, until level with it (at most 24 steps, with
    time of its own), once a walk. That also closes trial
    62's open case, a walk home from straight under it.
    Trial 65 (seed 1318689573) started among mobs and died three times on day one,
    running bare-handed from each one that hit it. With no bed, no sword and a tree in
    sight by day, it now makes its camp tools first (a table where it stands, a wooden
    sword, then a pickaxe), before the day's look for sheep; never a walk out for wood,
    which still waits for the spare hours.
    Trial 66 (seed 406252528) made its sword first, then its bed and walled home on day
    one, slept, and dug 4 mines with no deaths. Then a mine's way back left it in an
    open cave 29 under home; its stair up climbed 13 blocks in two walks, but each walk
    that gained ground still counted as a failure, and three stopped the run. A failed
    walk that ended 4 or more blocks nearer its goal is now sent again with no fault (6
    times running at most), and a stair up with no wall to dig into any way towers up
    on blocks under its own feet, as a player does. Checked live in that cave: 16 up to
    its home in one walk.
    Trial 67 (seed 763928581) died three times over two nights by a lake full of
    drowned, its hole spots refused by caves and water, and lost its wool with each
    death. On day three it made its bed, but its home stood by a swamp: all five mine
    sites met water. Then it stood stuck in a pocket of water one deep, under a bank two
    high: in water a jump does nothing, and no step is dug by water. Wading at such a
    bank, it now places a block under its own feet in the water (three a walk at most,
    with four kept back) and steps out from there. Checked live in that pocket.
    Trial 68 (seed 259912794) killed three sheep for two wool, then spent its first
    afternoon waiting by lambs for wool to grow back. Lambs, named and tamed sheep are
    no reason to wait: with none shorn among the sheep it won't take, the shear says so
    and the routine walks its next leg on from them.
    Trial 69 (seed 1274033992) had its bed, furnace and stone pickaxe on day one and
    dug 4 mines and 212 blocks in two days with no deaths; then its next mine site lay
    over a sand pit, and three walks there stopped the run. A site it can't walk to is
    now skipped for the next, with no fault, up to 4 in a row; past that each is a fault,
    and a mine done starts the count over.
    Sent on from there, it passed the pit's site; then a skeleton in the shade by its
    home, which had no wall, shot it dead twice as it stood eating. The defend reflex
    only answers a hit from 3 blocks or nearer, so it did nothing about a shooter 12
    off. Now a hit from a shooter past that reach, or a fight with one that ends
    without a kill, counts as being shot at: by day and hurt, the routine digs a
    covered hole where the bot stands and heals there (PR 3392's shot hole).
    Trial 70 (seed 2051198719) found no sheep on day one. At dusk its hole wanted
    dirt for a cover, and the nearest dirt lay on the floor of a cave by its spawn: it
    died there to skeletons three times, respawning beside it each time. Dirt and grass
    are now collected only from 3 blocks under its feet or higher; wood, stone and ores
    still come from lower down.
    Trial 71 (seed 968365207) placed its bed within minutes, then set down a crafting
    table for a pickaxe beside it: three times the game took the table and placed none,
    and the run stopped. The cause didn't show again when tried by hand. A table the game
    won't place is now tried again 2 blocks round its bed, twice a day, before it is a fault.
    Trial 72 (seed 1734889433) had wool by day two but no trees near; two nights in
    covered holes, then logs, a table and a bed, 290 blocks from its spawn. Three walks
    to its new home's spot each ended in an error, a block read in a chunk the game had
    not loaded yet, and the run stopped. A task now waits out such reads for up to 40
    loops in a row (10 seconds) while the area round the bot loads.
    Trial 73 (seed 1657564653) came into the world at y 64, the guess for a spawn whose
    column isn't read yet, and that was the air of a dripstone cave 30 under a
    mountain. Dark all day, its mobs killed it four times before it ever saw the sky. A
    new body 8 or more under its column's top is now set on the ground above, as the
    game sets a player.
    Trial 74 (seed 960807036) set down its table, walked sheep legs 114 blocks out, and
    then each walk back to its table was refused as it began: the game hands back the top
    of a column not loaded yet, and reading it throws. Such a column now reads as unknown,
    and the walk sets out as it would to a column not yet read.
    Trial 75 (seed 180149142) had its bed, table and stone pickaxe on day one and dug
    4 mines, 335 blocks and 2 ores in two days with no deaths. Then on its second evening
    a witch by its home threw potions at it as it waited for dark, and it died there four
    times. Shot at by dusk or dark, it now digs the night's hole where it stands, rather
    than wait in range or walk home through it; by day, as before, the shot hole rests.
    Trial 76 (seed 1617416285) made its bed on day one in a spruce forest, then stopped:
    no open, level ground under open sky within reach for a home. With a bed and no such
    ground, it now walks on a leg at a time by day to look again, a few legs a run, and
    digs in for the night as a bot with no bed does.
  - Not built yet: the switch and timer kept on the world's slot record (so a restart
    keeps them and the routine resumes) and a Bot card in the PWA to set them; a first-day bootstrap (wood,
    tools, bed and chest from nothing); picking up its own drops after a death; and the
    model planner (at most 6 an hour and 60 a day) for anything the policy can't do.

### B2c — Building: the model designs, code places (owner, 2026-12-28)

The owner asked for a house and simple builds: *"plan out block structures for a house and
make him build simple structures; 35B should have decent 3D understanding."* The split is
the same as everywhere else in this plan. The model writes a **blueprint**, and ordinary
code checks it and places every block. The model never steers block by block. It needs B1
(`place`), B2 (the agent) and B2b (home and chests, which hold the materials). The preview
picture needs B3, so until B3 lands the preview is the text layers alone.

- **A blueprint is short JSON in local coordinates.** Small models are much better at
  naming shapes than at listing hundreds of coordinates, so it is built from parts:
  - `palette`: names to blocks, such as `wall: oak_planks`, `roof: oak_stairs`.
  - `parts`: `floor`, `walls` (a hollow box), `box` (solid or hollow), `roof` (`flat`,
    `gable` or `hip`, with an overhang), `door`, `window`, `column`, `stairs`, `fence`
    and `torch`, each with its position, size and facing.
  - `layers` for small details: a list of rows of letters per height, as a last resort.
  - A size cap of 16 × 16 × 12 and at most 600 blocks.
- **A starter library in code**, which the model may pick from and size instead of writing
  one: a 5 × 5 hut (the first-day home of B2b), a 7 × 9 house with a gable roof, a
  storage shed, a watchtower and an animal pen. Each is a blueprint in the same format, so
  it is tested the same way.
- **The checker runs before any block is placed**, and its answers go back to the model:
  - The parts expand to a block list, and the list must fit the cap.
  - The footprint must be flat enough (at most 2 blocks of slope, filled or cut). Every
    block it would clear must be on `collect`'s natural-block list or among the bot's own
    recorded placements. The footprint, the scaffold and a margin must stay outside the
    8-block radius of every protected point. The pack can't tell a natural block from one
    a player placed (§6), so these lists are the guard, the same one `collect` relies on.
  - The building must make sense: it has a door, the roof covers every inside column, and
    a flood fill from inside escapes only through the door and windows, which is what
    keeps mobs out.
  - A **materials list** is checked against the bot's inventory and chests. What's
    missing becomes a gathering list, which the B2b routine works through before
    building.
- **A preview the model can look at** (with B3): the checker renders the blueprint as an
  isometric picture and as one text layer per height. The model reviews it once and may
  revise the blueprint once before it builds.
- **`build {blueprint, origin, facing}`** is a new verb, and it runs in pack code:
  - Bottom-up, supports first. The bot walks to stand within reach of each block.
  - For blocks above reach, it puts up a dirt scaffold column and takes it down after.
  - It saves its progress after each layer, so a stop, a death or a server restart
    resumes where it left off.
  - It may clear only inside the footprint, and only what the checker allowed: blocks on
    `collect`'s natural-block list and its own scaffold. `build` is the only verb that
    removes a block it placed, and only one it recorded placing.
  - The protected set sent with a build covers the build's bounding box plus the 8-block
    radius, and `build` refuses to work outside it, as `strip_mine` does. The set is kept
    in memory only, so a resume after a restart waits for a fresh send.
  - Timing: `build` reports progress after every layer. One call runs at most 180 s, like
    every verb, so the agent or the routine calls it again to go on. A build is one B2 goal
    (counted once against the 10 a day); if it hits the goal's 20 minutes, the next goal
    resumes it. Gathering missing materials is a separate goal, or B2b routine work.
  - At the end it compares the world to the blueprint and reports any missing blocks,
    which it then fixes, or names when it can't.
- **Measured, not assumed.** A box eval of 20 building asks, such as "a small house by your
  home" or "a tower with a lookout". For each, the eval records how often the first
  blueprint passes the checker, how often it passes after one fix, and how many model calls
  and tokens it took, with and without the preview picture. The numbers are written here.
  The library stays the default for any kind of building the model's own designs fail at.
- **Testing before survival gathering:** a debug route
  (`POST /api/debug/minecraft/bot/fill-materials`, with a `DEBUG_ACCESS.md` row) fills the
  bot's chests with a blueprint's materials, so building is tested apart from mining. It is
  refused unless the loaded slot is `test` and its bot switch is on.
- **Done when**, on the box, from the goal "build a small house next to your home" (sent through the
  debug goal route; from chat once B4 lands),
  with the materials filled by the debug route, and once more gathered by the bot itself:
  - the bot builds at least a 7 × 7 house with walls, a door, a roof and windows;
  - the world matches the blueprint block for block;
  - the flood fill shows it enclosed;
  - the build goal took at most 8 model calls (the gathering goals count apart, under
    B2's caps);
  - the eval's numbers are written here.

### B3 — The camera: our own renderer, the bot's view, and time-lapses (owner, 2026-12-29)

Owner's ask: "a way to capture a picture every x seconds and record video of the bot's
actions … a time lapse", rendered by our own engine ("let's try our own rendering
engine"), and "allowing the llm to view a camera POV view if it wants".

The server has no camera and Bedrock has no Linux client, so the box draws its own
frames from block data the bot reads live. One renderer makes three things: a picture
the model asks for, the frames of a goal's time-lapse, and a picture the owner asks for.

**What the bot sends (pack and wrapper).**
- A `look {ahead, side, up, down}` **op**. Like `observe`, it runs while a verb is
  going and is never refused `busy`, so a time-lapse frame can be taken in the middle of
  a long `collect`. It is not in `VERBS`. One look runs at a time; a second is refused.
- It reads a box that leans toward the bot's facing: by default 32 ahead, 8 behind,
  12 to each side, 6 down and 10 up (41 × 17 × 25, about 17,000 blocks); at most 48
  ahead and 25,600 blocks. It reads at most 1,024 `getBlock`s a tick (about 17 ticks for
  the default box, at most 25), so the server never stalls. An unloaded block or one past the build height counts as air.
- Beside the box: the bot's position, facing and pitch, the time of day, and the mobs
  and players in the box by kind and position only. **No name, name tag, chat or sign
  text**: a sim test holds the entity list to that.
- The box goes back y-major as a palette and one run string: a palette character (one
  of the 57 printable ASCII characters that is not a base36 digit, `"` or `\`), then a
  lowercase base36 length when over 1. At most 57 palette ids: past that the rarest go
  out as `other` (a neutral color), and a view never fails for it. Each part is at most
  `VIEW_PART_MAX` characters (`bot_rules.js`, 1,700 to start), at most 32 parts, or the
  look is refused `too varied`. Estimated on synthetic terrain, the default box is 2 to
  4 parts.
- Parts are `{"ev":"view", id, part, of, …}` lines. They get their own strict pattern in
  `bds.py` (the same full BDS prefix as `_BOT_LINE`) and their own bounded store,
  `botverbs.Views`: a few views, a part cap, a byte cap and the results' TTL. It takes
  parts only for an outstanding `look` id the wrapper issued. A view counts only once its
  last part has arrived and every field checks out (palette ids, run lengths that fill
  the box, coordinates in range). The `look` result line (`ev:"bot"`, `done`) follows
  the last part.
- View parts never fill the log: `_record` keeps them out of `_lines` (the debug
  `/logs` ring), out of command replies and out of the printed container log, and keeps
  a one-line stub instead (`[jbrain] view v… part 3/5, 1,700 chars`).
- The wrapper adds each palette id's flat color from `blockcolors.color` (and `CLEAR`
  for see-through blocks) to the view it serves on `GET /bot/view/{id}`. So the backend
  needs no color table of its own.
- **B3a's box check (answered 2026-12-29, by pack push in the test world):** a
  4,700-character `console.log` line came through BDS's log whole, so 1,700 is well
  inside what survives. Parts stay at 1,700 for now. The default box at the test world's
  spawn (dark oak forest) was 40 palette ids and 3 parts, read and sent in under a
  second, and the renderer drew it from those parts.

**The renderer (backend, `jbrain/minecraft/render.py`).**
- A vectorized numpy ray caster (DDA through the box's grid) and Pillow. It lights the
  first solid face by its side (top, north/south, east/west) from the sky, darkens its
  corners where blocks close them in (per-corner ambient occlusion, as the game's smooth
  lighting), and adds the sun's or moon's light on faces turned to it that a shadow ray
  finds open to the sky (`render.sun`, `render.shadowed`). Distance haze fades far blocks
  toward the sky, so depth reads at a glance; no blur, which would hide far blocks from the
  model. Fluids and glass are see-through with a tint. A ray that leaves the box draws sky
  or fog, never a void.
- Time of day tints the sky and lowers brightness to a floor of about 60%, never to
  dark. The renderer has no torch light, and night work (B2b) must still show.
- **POV camera:** from the bot's eyes, along its facing and pitch, 70° wide, 384 × 216.
  **Chase camera:** behind and above the bot, looking at it, 640 × 360. Underground or
  indoors it pulls in to the first open cell between the bot and its spot, and blocks
  more than 2 over the bot's head between the camera and the bot are cut away. So a
  strip mine's frames show the bot, not stone.
- The bot is a simple box with a marker; mobs and players are small colored boxes.
- It runs in the api with `asyncio.to_thread`, one render at a time, with a time cap.
  Measured on synthetic boxes: POV 0.02–0.04 s, chase 0.26–0.30 s; textures may double
  it. At a frame every 10 s that is under 5% of a core. The sidecar shares a 2 GB
  container with BDS's tick and has no numpy, so it never renders.

**Textures.**
- Faces use Bedrock's own block textures where the box has them, and the view's flat
  colors where it doesn't. Mojang publishes the textures in `Mojang/bedrock-samples`
  under the Minecraft EULA, so they are **never committed to this repo**. Tests use
  synthetic 16 × 16 PNGs, never Mojang's.
- The sidecar (`deploy/minecraft/textures.py`) downloads one pinned `bedrock-samples`
  tag's tarball (sha256-pinned, and large, so streamed with stdlib `tarfile`, never
  unpacked whole) into its data volume, on its start when the pinned tag isn't kept (so a
  new pin arrives with Ops → Update), beside the BDS install rather than in its way. It
  keeps only `textures/blocks/` (color pictures, no PBR maps), `blocks.json` and
  `terrain_texture.json`, as one zip of about 1.3 MB written in one rename once the whole
  stream matched the pin, and serves it on `GET /bot/textures`.
- The backend (`jbrain/minecraft/textures.py`) maps blocks to face textures (top, side,
  bottom) with those two JSON files. It prefers a block's `carried_textures`, which come
  already tinted, crops a flipbook's first frame (lava, magma), tints the gray grass,
  leaves and vines that have no carried picture with the plains colors, as the wreck
  spike's `prep_tex.py` does, and fills a leaf's see-through texels with its own color,
  darker, since the camera draws every solid block as a cube. Water keeps the renderer's
  see-through tint. The zip is cached through the storage abstraction (namespace
  `minecraft-textures`, by its digest) and the atlas is built from it in memory, in about
  0.2 s.
- `GET /minecraft` reports `textures: ok|fetching|missing|failed`, and a debug route fetches
  them again. A box without them still renders, in flat colors.

**The model's view: `bot_look`.**
- A tool that sends `look`, renders the POV and answers with the picture
  (`ToolOutput.images`) and one line on what the view holds (blocks of note, mobs).
  Qwen4 reads images natively. The tool shows nothing in the chat, so it needs no
  data-only option.
- A `.tool` sidecar, in `TOOL_VERBS` and the `minecraft_bot` profile, and in
  `toolregistry.VISION_ONLY`, so a route without vision hides it rather than handing
  back text alone.
- **Cost.** On a llama.cpp-served Qwen4 the picture floor is 2,048 tokens
  (`local_catalog.image_min_tokens`), and slot admission charges a flat 4,096 an image.
  So through the LLM adapter (rule 1), `MINECRAFT_BOT_TASK` asks for a 256 floor where
  the serving entry has one, as GrowBot does (`api/growbot_llm.py`), and the slot fit
  charges at that floor (`openai_slot_fit.estimate_prompt_tokens(image_floor=…)`). That
  is a new adapter field: `LlmImage` and `openai_compat` carry no floor today. On the
  Gufo engine, which has no floor and rejects unknown fields, the field is left out and
  the charge uses Gufo's own image counts. Either way a 384 × 216 look costs a few
  hundred tokens; B3c measures it on the box and writes it here. Images stay in the append-only context until the goal's one compaction,
  which drops them.
- A look counts against the goal's 80 tool calls and has its own cap of 8 a goal. The
  prompt says when a look helps (a build, a place it can't name, being lost) and when
  the observation is enough.

**Time-lapses.**
- A goal can record. Every `every_s` seconds (default 10, 5 to 60) and after each verb,
  a recorder takes a `look` and renders a chase frame, captioned with the time and the
  verb running ("collect oak_log ×10"). It makes no model calls.
- The recorder is its own asyncio task beside the goal's turn, since the bot's tools
  block in `run_verb`'s long-poll. It shares one backend look lock with `bot_look` and
  the debug look: a frame taken while a model look is running reuses that look. The
  wrapper sends a `look` with `wait_s=0` (not `_bot_send`'s 1 s), so a frame never holds
  the console lock.
- At most 240 frames a goal. When the goal ends, a worker job stitches them into an MP4
  at 4 frames a second, through a new `jbrain.media` helper: its input-protocol and
  demuxer guards, an image2 input from a temp directory, `nice`, a time cap, and
  `media.ffmpeg_available()` to skip cleanly. ffmpeg, numpy and Pillow are already in
  the api image and `dev-setup.sh`.
- Recording is on by default for debug-API goals and a toggle for others. B2b's "work
  while nobody's on" timer records too, so the owner can watch the night's work in the
  morning.

**Storage.**
- Frames and videos are blobs in their own storage namespace, `minecraft-media`
  (`jbrain.minecraft.timelapse`), listed in a new `app.bot_media` table: run_id (→
  `app.runs`, ON DELETE CASCADE), kind (`frame` or `video`), n, sha256, bytes, at. That is
  migration 0428 (merged through `premerge-migrations.py`), owner RLS with an isolation
  test (rule 3). A namespace rather than the attachment store, so no
  `blob_refs.BLOB_REFERENCES` row: no other feature can name one of its digests, and a
  delete asks only `app.bot_media` whether another row still holds it (identical frames
  share a blob). Backups and exports leave the namespace out, as they do
  `minecraft-textures`: the sweep turns it over, and a restore shows those goals without
  their pictures.
- The run log has no retention of its own, so B3 adds a sweep, run after each recorded
  goal. It keeps the newest 30 recorded goals' media, under a 2 GB cap. Once a goal's
  video is made it keeps 8 of its frames, evenly spread. The owner can delete a run's
  media from the debug API.

**Where the owner sees them.**
- Debug routes (rule 10): `POST /api/debug/minecraft/bot/look` renders a picture now
  (POV or chase); `GET …/bot/runs/{id}/video` and `…/frames/{n}`; the texture status and
  fetch; media delete. Each gets a `DEBUG_ACCESS.md` row.
- The PWA has no bot screen yet. Playing the video there goes through the GUI gate
  (three mocks, `PROCESS.md`) or lands with B4's Bot card. Until then the debug routes
  serve it. The textures switch
  starts as a debug-set setting, then joins `MinecraftServerSettings`.

**Limits:** test world only until B5, like every op of the bot pack. One look at a time.
No player text in a view.

**B3a's first cut (shipped).** The `look` op, the wrapper's `Views` store (parts kept off
the log ring, the console replies and the printed log), `GET /bot/view/{id}` with flat
colors, the renderer with both cameras (block edges drawn darker so flat colors read as
blocks; the chase camera backs off at head height, then up, and cuts away whole blocks
from the bot's feet up that stand between it and the bot), and
`POST /api/debug/minecraft/bot/look`. The debug verb list also gains `strip_mine`, which
B1c left out.

**B3b, the textures (shipped).** The sidecar's fetch and `GET`/`POST /bot/textures`,
the backend's atlas, textured faces in both cameras (the darker block edges stay for
flat-colored blocks only), `GET`/`POST /api/debug/minecraft/bot/textures`, and the debug
look's `textures` switch. Every block in the test world's spawn look (39, besides air)
draws textured; `blocks.json` keys a few blocks by old names (`seaLantern`), which an
alias table covers. Rendering costs the same with textures as without. Review folded in:
the stream is bounded (bytes and a deadline) before the pin is checked, one fetch runs at
a time, the backend caps the zip's JSON, unpacked size and picture count, Pillow decodes
PNG and TGA only, a set that won't build draws flat (and isn't rebuilt on every look),
looks stay textured during a refetch, and side faces read unmirrored.

**B3c, `bot_look` (shipped).** The tool (no arguments; the POV from the bot's eyes,
textured when the box keeps the set), its one line (notable blocks by id, nearby mobs
and players by kind, never a name), the cap of 8 a goal on top of the 80 calls, the
prompt's line on when a look helps (v4), and `bot_look` in `VISION_ONLY`. The line names
what the look's box holds, seen or not (the box reaches behind and below the bot), and
says so. The image-floor field is left out of this step. The router's in-process slot
admission books every picture at its flat 4,096 tokens, on any engine, while the model's
usage counts what a picture really cost. So the goal's one compaction (`BotCompaction`)
comes early by 4,096 for each picture still in the context, so looks can't push the
booked prompt past the 64k `MINECRAFT_BOT` cap before it; after it, which drops the
pictures and is the goal's only one, a goal holds at most 3 more. A per-picture charge sized
from the picture, for the engines that take a floor and for Gufo's own counts, is the
proper fix and a later step. On the box (2026-12-29, Test 42), a goal told to look first
did, described the spawn correctly from the picture (the tree ahead, the ore in the
hollow, the base behind), and went on to its logs; the model step right after a look cost
a few hundred tokens in the run log, so a 384 × 216 picture is far under the flat 4,096
the router books for it.

**B3c's follow-up: the look's data (owner, 2026-12-29: "when passing something like a
image for look to the local model, make sure it also passes the actual blocks data
structure").** `bot_look` answers with the picture and, beside it, the same look as data
(`botbrain.view_data`): where the bot is and faces, the box read, each block id in it
with its count and nearest three spots in world coordinates, and the mobs and players by
kind and spot. The test world's spawn look is about 3,100 characters of it, some 1,000
tokens.

**B3d, the time-lapses (shipped).** The recorder (`timelapse.Recorder`, its own task
beside the goal's turn: a chase frame at the start, every `every_s` and after each verb,
captioned with the goal's clock and the verb running, skipped when the camera is busy, at
most 240), the MP4 made when the goal ends (`media.frames_to_mp4`: an image2 input of
numbered files in a temp directory, local files only, H.264 at 4 frames a second, `nice`,
a five-minute cap; skipped cleanly without ffmpeg), the stills and the sweep, migration
0428, and the debug routes. The video is made in the api right after the goal's run row
closes, not in a worker job: it is a few seconds of one niced ffmpeg, and the frames are
already there, in a task of its own so the goal reads as over (a new one may start) while
it is made; a stopped goal keeps its frames only. A caption never carries what a player
wrote (a gamertag, a saved place's name, a say's line). The rows go with their run when its
chat is deleted or lapses, so the sweep also collects the namespace's files no row names
once they are an hour old (`Media.collect_orphans`). Debug goals record by default
(`record`, `every_s` 5 to 60).

**B3e, the lighting (owner, 2026-12-29: "we have constant lighting in these screenshots
... better lighting to give more depth").** Ambient occlusion, sun and moon shadows and
stronger distance haze in the renderer (above). The sun crosses east to west with the day
clock, a little to the south, and fades in and out at the horizon; the moon is dimmer.
The bot and the mobs are never darkened by corners, so they stand out. A frame costs
about a fifth more to draw (the chase about 1.4 s on the dev box at the test spawn).

**Built in steps:** B3a the `look` op, the wrapper's view store and the renderer in flat
colors, with the debug look route and the line-length check; B3b textures; B3c
`bot_look` and the image floor; B3d recording, the video, `app.bot_media` and its sweep;
B3e lighting.

**Done when:**
- the line-length check is answered and written here (done);
- a goal on the box makes a time-lapse the owner can play;
- a strip mine's time-lapse shows the bot, not stone;
- a goal where the model calls `bot_look` answers with something only the picture
  showed.

Measure goals with and without `bot_look` (success, steps, tokens), and write the numbers
here.

### B4 — Players and the owner's screen

- **Players ask the bot**, through Dave (`/dave ask the bot to follow me`, `…to get me 20
  logs`), so no new custom-command parameters are needed. Dave's in-game tier gets one tool,
  `bot_request`, which queues the asker's exact words, fenced, with the asker's xuid from
  BDS. It is **off by default** until the owner answers §6 question 3. A player's goal runs
  in its own player-tier session, never the owner's, and gets no `attack` or `place`. The
  pack enforces every tick that the bot stays within 64 blocks of that player and in their
  dimension. Each player may have one goal queued, the queue holds 3, and the owner's goal
  goes first. The queue is a new table, owner-RLS'd with an isolation test.
- **Players chat to the bot**: the last lines addressed to `JB-Bot` reach its observation,
  fenced as untrusted. That needs the beta `chatSend` event, which is fine because it lives
  only in `jbrain-bot`.
- **The owner's screen**: a Bot card on the Minecraft screen (spawn and despawn, a goal box,
  the live run with each step, stop), and the Worlds screen's *test world (experimental)*
  label for a flagged slot. **GUI gate first**: three mocks, and the owner picks.
- **A Jerv tool** to start a goal from the owner's chat. Per the project rule, any tool that
  both fetches data and shows a component has a data-only mode.

### B5 — A drone body for the real world (no experiments)

The owner's second half of "both": a body built only on stable APIs, so the same brain can
play in the imported world.

- **A custom entity** in the `jbrain` packs (its model and texture ride in the resource pack
  that downloads on join), moved by our own script (A* over block data, with `teleport` or
  impulse steps). It mines by timed `setType` to air, with drops from the block's loot table,
  and fights with `applyDamage`.
- It answers the **same verbs with the same results**, so B2's agent works on either body.
- What it looks like, and what the lore says it is, go through the GUI gate and the lore
  page. Scope and size get re-checked against B2's results before this wave is scheduled.

## 4. Risks

- **The bot plays only in its test world** until B5 (the intro). If the owner wants it in the
  family's world sooner, B5 moves up.
- **Beta APIs change with every BDS release**, and the server updates with one tap. B0
  question 2 decides whether the version pin can follow by itself. If it can't, the bot
  breaks after an update until a PR, and the update screen must warn first.
- **SimulatedPlayer is built for tests.** Some events don't fire for it, and B0 lists which
  ones matter. If pathfinding or breaking is too unreliable on 1.26, B5's drone body moves
  ahead of B2.
- **Gufo is shared.** The caps, the empty-world pause (unless B2b's work-alone switch is on,
  when the routine's hourly and daily call caps hold instead) and one goal at a time keep the bot
  from starving the owner's chats. Its own slot role (B2) keeps it off the chat, door and
  wiki prefixes.
- **The bot changes the world.** It changes only its test world until the owner says otherwise, the
  natural-block allowlist and the protected radius apply, and the test world can be reset
  from the debug API or the PWA.
- **The model may stall** by looping on one verb or talking instead of acting (the Andy-4.2
  model cards report this). The caps end it, and the transcript shows where. B2's measured
  numbers decide whether the primer or the verb set needs to change.

## 5. Out of scope

- Driving a real Bedrock client from pixels with mouse and keyboard.
- A Java server, Mineflayer or Mindcraft itself.
- Fine-tuning a model for Minecraft.
- More than one bot at a time.

## 6. Owner decisions (open)

1. **The bot's name and what it is in the story.** `JB-Bot` is a placeholder until the lore
   page names it.
2. **Whether the natural-blocks-only rule and the protected points are enough** to keep it
   off players' builds. Beds and respawn points are protected by default.
3. **Whether real players other than the owner may give it goals** (B4), or only the owner.
4. **Whether it plays in the real world**, which means the B5 drone. The real world never gets
   Beta APIs.
