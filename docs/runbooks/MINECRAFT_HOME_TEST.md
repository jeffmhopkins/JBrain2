# Minecraft home test — the at-home checks, in one sitting

> **Status:** Living · **Last verified:** 2026-12-29
>
> Verified against the code only (the bot's walking fallback, B1b step 6, MINECRAFT_BOT_PLAN §B1 "Built (walking fallback)"; the bot's B1b steps, MINECRAFT_BOT_PLAN §B1b; the bot's B1a steps, §B1a; the bot's B0 steps, §B0; rows added, not yet run on the box: beds and respawn points on the map, §M8 rows 29–32; /dave with cheats off; Dave's welcome lines 6 s apart; the Tricorder's equip pop-up and once-a-session hint; villagers, pets and the portal arrow, §M4e; the /dave quick menu and the arrival chime; prior: Dave's welcome and first-time beats, DW1)

The checks in `../plans/MINECRAFT_BEDROCK_PLAN.md` §M0b that need a real player on a real
client. Every in-game feature waits on them: Dave in game (M5/M6), the tricorder (M9),
Power Packs (M10), the chests (M11), the gates (M12), the laser cannon (M13) and powered
armor (M14).

Row 6 onward is **Dave in game** (M5's door, P2): the owner's three phrases, "point me home",
"mark this location as tree farm" and "navigate to tree farm", typed as `/jb:dave …`.

Rows 10–16 are **the Tricorder and the Power Pack** (M9, M10, DW1's rules), which are no
longer part of the kit: the always-installed `jbrain` packs carry them, with their icons,
into every world the box loads.

Rows 17–21 are **Dave's welcome and the first-time beats** (DW1). They happen as you play
the rows above: the welcome on your first join (rows 1–2), the Ender Pearl and Power Pack
beats at row 4, the first death at row 7. Each is once per player per world, so they are
checked where they happen; the rows only say what to look for.

Rows 29–32 are **beds and respawn points on the map** (§M8, beds): what the game really
reports for a bed, a broken bed and a respawn anchor, which the map's dashed "no bed seen
there" tile and the death card's "Respawned at …" line rest on. Play them on the test world,
then look at the map in the PWA (tap yourself; tap the death).

**The owner just plays, and the assistant reads the answers.** The test kit logs each
finding as a `[jbrain-probe]` line on the server, the `jbrain` pack logs its own as
`[jbrain] …`, and the assistant watches over the debug console
(`GET /api/debug/minecraft/logs`). There is nothing to write down. It runs on the **test
world** in slot 1, never on an imported real world.

## Before (assistant, over the debug console)

1. **Install the kit:** `POST /api/debug/minecraft/probe-pack {"install": true}`. The
   server restarts with the probe behavior pack, which only logs what it sees. Every world
   already has the rest, with no route: the `jbrain` behavior pack (the custom items
   `jbrain:power_pack` and `jbrain:tricorder`, the Power Pack recipe, the arrow)
   and the `jbrain` resource pack (their icons, pushed to every joining client), with
   `texturepacks-required=true` and `content-log-console-output-enabled=true` pinned.
2. **Check the server log for content errors** (a bad item or recipe file is logged as it
   loads). If an item failed, fix it before the owner sits down.
3. **For rows 13–16, turn the Power Pack switch on** for the test world:
   `PUT /api/debug/minecraft/worlds/slot1/power-pack {"on": true}` (log
   `[jbrain] config power_pack_keep=true`). Turn it off again afterwards.
4. **Make sure joining is open:** the allowlist is off, and the owner knows the LAN
   address (Minecraft screen → Join).

## The checks (owner, at the console or controller)

| # | Do | What it answers | Read from |
|---|---|---|---|
| 1 | **Join from Windows** (Friends → LAN Games, or Servers → add the LAN address, port 19132) | Windows reaches the server over NetherNet; the **resource pack downloads by itself** on join, with no install step and no third-party site | Minecraft screen's Players; log `Player connected` + resource pack download |
| 2 | **Join from the Xbox** (Friends → Joinable LAN Games) | Whether the Xbox sees the server in LAN Games at all (else: add it by address), and the same automatic pack download | Same |
| 3 | Open the inventory and the recipe book; search `Power` | **The items show their set-A icons and names** (not a purple-black square), and the Power Pack's recipe is in the recipe book | Your eyes |
| 4 | In survival with cheats on: `/give @s ender_pearl 8` and `/give @s blaze_powder 1`, then put the pearls in a ring round the powder in a crafting table | **The Power Pack recipe works** (eight pearls round one blaze powder) and makes one Power Pack | log `power_pack in inventory` |
| 5 | Hold **your Tricorder** (beamed into your inventory the first time you joined, named "<you>'s Tricorder") and turn around | The **actionbar arrow** follows your facing smoothly ("↗ World spawn · 120 blocks") — the M9 mechanic | log `tricorder in inventory: … lock inventory; keepOnDeath true`; your eyes on how smooth it is |
| 5b | Ask Minecraft_Dave "point my tricorder at the nearest diamonds" (it finds them, then sets the waypoint), then hold the tricorder | The arrow now leads to **Dave's waypoint** with its label, distance and depth ("↗ Diamonds · 40 blocks · y -58"), and says "You're here" on arrival | log `waypoint set for …`; your eyes |
| 6 | Type `/jb:dave what can you do` | The custom command (from the always-installed jbrain pack) appears in autocomplete and runs on a vanilla client; you see "Dave is thinking…" and then a private `<Dave> …` reply nobody else sees | log `[jbrain] {"ev":"dave",…}`; a Minecraft_Dave chat titled "In game: <your gamertag>" in the PWA |
| 6a | Stand somewhere, then `/jb:dave mark this location as tree farm` | **Saving a place** where you stand: Dave says it's saved with its coordinates | the PWA chat's `mc_place_save` step; `GET /api/debug/minecraft/logs` |
| 6b | Walk away, then `/jb:dave navigate to tree farm`, and hold the tricorder | **Navigating to it:** Dave says which way and how far; the arrow leads back to "tree farm" | log `waypoint set for …`; your eyes |
| 6c | `/jb:dave point me home` — first with no bed set, then after sleeping in a bed (or saying `/jb:dave mark this location as home`) | **Home:** with nothing to go on Dave says so and offers to mark it; with a bed the arrow points at the bed ("Home (your bed)"); a saved home wins over the bed | the reply; the PWA chat |
| 6d | `/jb:dave "Dave, mark this location as tree farm"` (with quotes), and the same without them | A **comma or a number needs quotes** (checked on a server console; the unquoted one should show a syntax error), and a leading "Dave," is ignored | your eyes |
| 7 | Die once (fall, or `/kill @s`) | **Deaths reach the travel log with their cause**, and whether a dead player's inventory is still readable (the keep-inventory work); **the Tricorder stays with you**; and a plain *Died at x, y, z in the Overworld (fell from a high place)* entry in your progress log | `GET /api/debug/minecraft/travel` deaths +1; log `player died`; ask Minecraft_Dave in the PWA for your progress log |
| 8 | Walk somewhere for a minute | Travel-log trail samples are recorded | `GET /api/debug/minecraft/travel` samples grow |
| 9 | *(optional)* Everyone at once, both devices | Memory and CPU with real players (the 2 GB cap) | debug status |
| 10 | Try to get rid of your Tricorder: the drop key (Q / the controller's drop), dragging it out of the inventory, putting it in a chest | **It's locked to your inventory** on Windows and on the Xbox: none of them work | Your eyes |
| 11 | `/clear @s jbrain:tricorder`, then `/kill @s` and respawn (or leave and rejoin) | **Re-beamed on waking:** a new one arrives with Dave's "…there you are. Without your Tricorder I nearly lost you…" line | log; your eyes |
| 12 | `/clear @s jbrain:tricorder`, then `/give @s jbrain:tricorder` (an unowned copy, which reads as retired), hold it and type `/jb:dave hello`; then `/clear` it and ask again with none at all; rejoin to get yours back | **Owner only:** no arrow (the actionbar says "This tricorder is retired"), and Dave answers "…static… that one isn't tuned to you." in chat; with none, "…kssht… no signal…". No question reaches Dave either way | your eyes; no `"ev":"dave"` line in the log |
| 13 | Switch on (Before, step 3). With a Power Pack and your Tricorder, die with a full inventory, some XP and armor | **Kept:** everything stays, one pack burns (the smallest stack), and on respawn a private "Your Power Pack burnt out…" line with a fizz | log `power pack: … kept their things` |
| 14 | Switch on. Die again with no pack (and once with a pack but someone else's Tricorder) | **Dropped like a normal death** at the spot: items, armor and off-hand fall, Curse of Vanishing items vanish, XP drops as orbs and resets, the Tricorder stays | log `power pack: … dropped their things`; check enchantments, names and durability on the dropped items |
| 15 | Switch on. Fall into the void (the End, or below bedrock in creative→survival) | The drops land **at the last place you stood**, not in the void | log; your eyes |
| 16 | Switch off. Die with a Power Pack | **Vanilla:** everything drops, the pack included; the Tricorder stays (keep on death) | your eyes |
| 17 | Your first join since the welcome shipped (everyone gets it once, even players who had joined before, owner 2026-10-12) | **The welcome, about 40 s:** the screen dark for 2 s with "…where am I?", sparkles falling onto you with a rising chime, "…what's this?", then a chime and your Tricorder in your hand (no second one if you already had yours: it's selected instead), a crackle and **SIGNAL ACQUIRED**, then Dave's six lines 6 s apart (8 s to 38 s), each readable before the next. A world with a crash site says "Look up. That ship is ours…" and "Your pod kept you alive…"; one without (an import) says "Our ship came down long ago…" and "This land has grown over…". Nobody else online sees or hears any of it | your eyes; log `[jbrain] config wreck=true` (or `false`) at load |
| 18 | Leave in the middle of a welcome (a second account, or a sibling's first join), then rejoin | **No replay and no error:** it just ends; on rejoin you have your Tricorder and no welcome | your eyes; no `welcome step … failed` line in the log |
| 19 | `/dave hello`, then `/d hello` | **The welcome's six Dave lines again**, 6 s apart, with no darkness, no title and no second Tricorder, and no "Dave is thinking…" | your eyes; no `"ev":"dave"` line in the log |
| 20 | Your first death (row 7) | Dave's two first-death lines ("…that was close…", then "The transporter can only carry you…"); a later death says nothing more. If a Power Pack saved your things on that first death (row 13 first), only the first line | your eyes |
| 21 | Your first Ender Pearl, then your first Power Pack (row 4) | The pearl line once ("…is that an Ender Pearl?…"); on the first Power Pack, the field line only with the keep switch on, and the saved-places line only with the transport switch on. With both off, nothing, and it comes the next time you hold a pack after one is turned on | your eyes |
| 22 | Type `/dave` with nothing after it, then close the chat | **The quick menu** opens once chat is closed (a form can't show over the open chat; the pack asks again each second for 10 s, then prints the old "Ask Dave something…" hint): *Where am I?*, *Point me home*, *My last death*, *Save this spot* (a "Name this spot" box) and *Ask something else…* (an "Ask Dave" box). Each asks Dave as if typed; closing a form does nothing. On a controller too | your eyes; log `[jbrain] {"ev":"dave",…}` with the button's words |
| 23 | Have Dave point your Tricorder somewhere close (row 5b), walk there holding it; then again with it in your pocket, not in hand | **The arrival chime:** one quiet XP-orb ding as "You're here" shows, not repeated while you stand there; carried in a pocket, the ding comes when the map's arrival clear lands (within about 10 s). Nobody else hears it, and nothing during a live scan | your ears |
| 24 | Tame a wolf and a horse, name the wolf with a name tag, make it sit; then `/dave where's my dog` | **Dave finds it:** "*Rex* is *N* blocks *…*, sitting right where you left him. Hold your Tricorder and follow the arrow.", free within 48 blocks, a deep scan farther; the Tricorder points at it | `GET /api/debug/minecraft/map/pets?x=0&z=0&owner_name=<you>` lists both, `owner` set (the `pid` on your `dave` line in `GET /minecraft/logs`) |
| 25 | Open a librarian's trade screen; then `/dave who sells <one of its books>` | Only the trades the screen shows (its unlocked levels); the line "From up here I see a librarian … who sells … for N emeralds." | `GET /api/debug/minecraft/map/villagers?x=<x>&z=<z>&profession=librarian` matches the screen |
| 26 | Light a Nether portal, go through, ask Dave to point you home | In the Nether the held Tricorder reads `↑ Nether portal · N blocks · Home is in the Overworld`, pointing at the portal; back through, it points home | `GET /api/debug/minecraft/map/portals` lists the portal; break one and `check=false` still lists it while the default leaves it out |
| 27 | Rejoin, select your Tricorder, wait, then switch to another slot and back to it a few times | **The heading isn't hidden:** the first hold this session shows "Your Tricorder points where Dave says · ask with /dave" on the actionbar for about 3 s, then the heading; it doesn't come back on a re-select (only after leaving and rejoining). The held-item pop-up over the hotbar shows just "<you>'s Tricorder", one line, no description, and the heading ("↑ World spawn · N blocks") is readable within about 2 s of each re-select. A Tricorder from before this fix loses its old "Points where Dave says" line within a second | your eyes |
| 28 | On a world with **cheats off** (the slot's allow-cheats off in the PWA), as a non-operator if you can: `/dave where am I` | **Dave answers**, with no "cheats must be enabled" error; `/d` and `/ai` work too | log `"ev":"dave"` line |
| 29 | Place a bed and sleep in it (or tap it); note the bed's block coordinates | **Which block `getSpawnPoint()` names** (the bed's own, the other half, or the spot beside it): the pack counts a bed at or touching the point, and the map's **Bed** line and **Show the bed** tile sit on it. A join always resends the line | `GET /api/debug/minecraft/logs`: `[jbrain] {"ev":"spawnpoint","player":…,"kind":"bed",…}` a tick after; its x/y/z against the bed's; the PWA map, tap yourself |
| 30 | Standing near it, break that bed and wait 10 s; then die (`/kill @s`) and respawn | **A broken bed before the next death:** the 10 s check reads `kind` `other` at the same point (the game keeps the point), so the map draws the bed **dashed**, *no bed seen there*; after the respawn the line is `none` and the death card says only *Respawned at the world spawn* | log `"kind":"other"` then `"kind":"none"`; the PWA map: tap yourself, then the death |
| 31 | In the Nether, set a respawn anchor with glowstone and use it; then die until its charges run out | **An anchor:** `kind` `anchor` with `"dim":"nether"`; and **what an anchor at zero charges reports** (still `anchor`, or `none` once the game gives up on it) — record which | log `"kind":"anchor"` lines; the PWA's Layers → In this world |
| 32 | With the bed back, die somewhere away from it and respawn; and once with no bed set | **How far a waking lands:** the death card says *Respawned at their bed* only within 4 blocks of the point, and *at the world spawn* within 16 of it (the box's `spawnRadius` is 10) — record the real distances; the curve ends at the bed or the star | log `"ev":"respawn"` x/z against the bed's and the world spawn's; the PWA map, tap the death |

## After (assistant)

1. **Record every answer** in the plan's M0b section and §3c's compatibility table, and
   unblock or re-plan the waves they gate.
2. **Remove the kit:** `POST /api/debug/minecraft/probe-pack {"install": false}`. The
   server restarts without the probe pack; the `jbrain` packs stay, as in every world.
3. **Turn the Power Pack switch back off** unless the owner wants it:
   `PUT /api/debug/minecraft/worlds/slot1/power-pack {"on": false}`.

## If something fails

- **No pack download prompt, items show as purple-black squares:** the client didn't take
  the resource pack. Check that `texturepacks-required` is set and the pack is listed in
  `world_resource_packs.json`. If the pack really can't be pushed to that client, M9/M10
  fall back to the no-download designs in the plan.
- **An item is missing entirely:** a content error, which is in the log from step 2 of
  "Before". Usually the item's `format_version` or a component name.
- **The Xbox can't see the server under LAN Games:** add it as a server by the LAN address
  and port 19132. Note which one worked; it decides the join instructions for the family.

## The bot (B0)

The on-box spike for `../plans/MINECRAFT_BOT_PLAN.md` §B0, all over the debug API: Beta
APIs in a test world, then Mojang's SimulatedPlayer `JB-Bot` walking to a block. The
assistant runs it alone. Only the client-join check (step 9) needs the owner. Write
each answer back into the plan's B0 section.

1. **Make a test world** in an empty slot (say slot 4):
   `POST /api/debug/minecraft/test-worlds/slot4 {"seed": "42"}`. Then load it once so BDS
   generates it: `POST /api/debug/minecraft/worlds/slot4/load` (refused while anyone is
   on).
2. **Load another world back**, such as the owner's slot 1:
   `POST /api/debug/minecraft/worlds/slot1/load`. The loaded world's `level.dat` can't be
   written while BDS holds it, and the debug API's `stop` stops the whole container, wrapper
   included. A test world that isn't loaded can be written with the server running.
3. **Turn on Beta APIs:** `POST /api/debug/minecraft/worlds/slot4/experiments
   {"beta_apis": true}`. The answer shows `beta_apis: true`, and `GET
   /api/debug/minecraft/snapshots` lists a `pre-experiments` backup.
4. **Turn the bot's switch on and load the world:**
   `PUT /api/debug/minecraft/worlds/slot4/bot {"on": true}`, then
   `POST /api/debug/minecraft/worlds/slot4/load`. The start installs `jbrain-bot`.
5. **Check the pack loaded:** `GET /api/debug/minecraft` should show `server.bot_api.state`
   `ok`, with the versions picked for this BDS build. Then read `GET
   /api/debug/minecraft/logs` for content-log errors naming `@minecraft/server` or
   `@minecraft/server-gametest`. If the state is `unverified`, the shipped pins were used:
   `why` says why npm didn't answer.
6. **Spawn it:** `POST /api/debug/minecraft/console
   {"command": "scriptevent jb:bot {\"op\":\"spawn\",\"id\":\"b0-1\"}"}`. The reply's lines
   hold `[jbrain] {"ev":"bot","id":"b0-1","status":"done","entity":…}`. Then check
   question 3 with `list`, `querytarget @a` and the `/status` players list.
7. **Look:** `scriptevent jb:bot {"op":"observe","id":"b0-2"}` returns `obs`, with the
   position, health and inventory on one line.
8. **Walk:** `scriptevent jb:bot {"op":"go_to","id":"b0-3","to":{"x":…,"y":…,"z":…}}`,
   aimed 50 to 100 blocks away. The reply says `running` at once. The outcome (`done`
   `arrived`, or `failed` `stuck` / `timeout`) arrives later as a log line, so poll
   `GET /api/debug/minecraft/logs`. Repeat it several times over rough ground (question
   8).
9. **Owner, once:** join the test world from Windows and from the Xbox, and note whether
   the world list marks it experimental (question 5).
10. **Despawn:** `scriptevent jb:bot {"op":"despawn","id":"b0-9"}`. To finish, turn the
    switch off (`PUT …/worlds/slot4/bot {"on": false}`) and load the owner's world back.

A message sent any other way, from a command block, an NPC or a player's own
`/scriptevent`, is answered `refused` with no id, and the bot doesn't move.

## The bot (B1a)

The verbs of `../plans/MINECRAFT_BOT_PLAN.md` §B1a, on the bot test world from "The bot
(B0)" (loaded, Beta APIs on, the switch on), all over the debug API. Every verb is
`POST /api/debug/minecraft/bot/verb {"verb": …, "args": {…}}`, which answers with an
`id`; its outcome is `GET /api/debug/minecraft/bot/result/{id}?wait_s=20`, polled again
while `status` is `running`. Write each answer back into the plan's B1 section.

1. **The wrapper hears the pack.** `GET /api/debug/minecraft/bot` shows `on: true`. Send
   `spawn`: its result is `done` with `entity`. If it stays `sent`, the wrapper's strict
   line pattern (the full `[YYYY-MM-DD … INFO] [Scripting] [jbrain] ` prefix) doesn't
   match this build's lines: read the spawn line in `GET /api/debug/minecraft/logs` and
   fix `bds._BOT_LINE`.
2. **The jbrain pack skips it.** Straight after the spawn, in `GET …/logs`: no `spawnpoint`
   line for JB-Bot, no welcome, and `observe`'s `inv` holds no `tricorder`. If it does,
   the bot pack's `jb:botbody` scriptevent reached the stable pack too late, or not as
   `Server`: note which.
3. **The ticking area.** `POST /api/debug/minecraft/console {"command": "tickingarea
   list"}` lists `jb_bot` around the bot. After a long `go_to` it is centered near
   where the bot stopped.
4. **`go_to` 60 blocks of rough ground** (at peaceful or easy, `difficulty …` on the
   console: at normal the unarmed bot died to zombies three times in ten minutes): `{"verb": "go_to", "args": {"x": …, "z": …}}`
   aimed about 60 blocks off. It should end `done` `arrived`. Repeat three times and note
   any `stuck` with its `at`.
5. **`collect oak_log 5`** next to trees: `{"verb": "collect", "args": {"block": "oak_log",
   "count": 5}}`. The result's `broken` and `picked`, and `obs.inv`, should show 5 logs.
   This answers question 8's second half: note how long each break takes, and whether
   the drops were picked up.
6. **`craft crafting_table 1`:** first `craft` `{"item": "planks", "count": 8}` (the
   table takes 4 of them), then `{"item": "crafting_table", "count": 1}`. Then `place {"block": "crafting_table"}` and
   `craft {"item": "stick", "count": 4}`, `craft {"item": "wooden_pickaxe", "count": 1}`.
7. **`say`** `{"text": "hello"}` shows in chat, and **question 7**: `{"text": "/time set
   night"}` is refused by the wrapper (400). To check what `chat()` itself does with a
   leading `/`, run `scriptevent jb:bot {"op":"say","id":"q7","text":"/time set night"}`
   on the console: the pack refuses it too, so `chat()` is never reached. Leave the
   question as "not reachable" unless the owner wants it tested directly.
8. **Question 6, the longest line.** With a full inventory and a few mobs about, send
   `observe`, then find its line in `GET …/logs` and note its length and whether BDS cut
   it. The observation is capped at 1,500 characters; lower `OBS_MAX` if BDS cuts sooner.
9. **The reflexes.** At night, let a creeper come close: the running verb ends `failed`
   with `reflex: "flee"`. With bread in the inventory and hunger at 6 or under (after a
   long walk), it ends with `reflex: "eat"`. First check that `observe`'s `obs.hunger`
   is a number. If it is null, and `GET …/logs` has a `notice` that hunger is
   unreadable, the pack's hunger component name is wrong for a SimulatedPlayer.
10. **A death and `respawn`.** If the bot dies, its running verb ends `failed` `the bot
    died` with `died_at`. `respawn` brings it back with `restored` items, and reports
    where it died.
11. **Question 9, a script reload.** `POST …/console {"command": "reload"}`, then
    `observe` (`failed` `no bot` is expected: the handle is gone). `spawn` again: its
    result names the old body as `removed`, and `list` shows one JB-Bot, not two.
12. **Question 4, a restart with the bot out.** `POST /api/debug/minecraft/restart`, then
    `GET …/bot` and `list`. Note whether the body is still there after the restart, and
    whether `spawn` restores its inventory.
13. **`despawn`**, then turn the switch off and load the owner's world back, as in B0's
    last step.

## The bot (B1b)

The verbs of `../plans/MINECRAFT_BOT_PLAN.md` §B1b, on the same world and the same way as
"The bot (B1a)": `POST /api/debug/minecraft/bot/verb`, then poll
`GET /api/debug/minecraft/bot/result/{id}?wait_s=20`. Give the bot things with the console
(`give JB-Bot …` names the body BDS lists, which `list` shows). Write each answer back into
the plan's B1b bullets, the guesses first.

1. **Smelt iron with coal.** `give` it a furnace, 3 `raw_iron` and 1 `coal`, then
   `place {"block": "furnace"}` and `smelt {"item": "raw_iron", "count": 3}`. It answers
   `running`, then about 30 s later `done` `smelted` with `made: 3`, and `obs.inv` holds 3
   `iron_ingot`. If it fails at once with "the furnace's container can't be reached", a
   furnace block doesn't answer `minecraft:inventory` on this build. If it ends
   `out of fuel` with `made: 0`, look in the furnace: items in the wrong slots mean the
   slot order is wrong, and items in the right slots that never cook mean a
   script-filled furnace doesn't light.
2. **Out of fuel.** `give` it 4 more `raw_iron` and 2 `stick`, and
   `smelt {"item": "iron_ingot", "count": 4}`. It ends `done` `out of fuel` with
   `made: 1`, and the 3 left come back to `obs.inv`.
3. **Attack a zombie at night with a wooden sword.** `time set night`, `difficulty easy`,
   `give` it a `wooden_sword`, and summon one 8 blocks off
   (`execute at JB-Bot run summon zombie ~8 ~ ~`). `attack {"mob": "zombie"}` ends `done`
   `killed` with its `hits`, and `obs.held` is the sword. Also: `attack {"mob":
   "villager"}` is a 400 from the wrapper, and a zombie given a name tag is never chosen
   (`failed` "no zombie the bot may attack"). Note whether the bot hits from 3 blocks or
   has to close in.
4. **Follow.** With the owner online in the overworld, `follow {"player": "<their
   gamertag>"}`: the bot walks to within 3 blocks and keeps up as they walk about. It ends
   `done` `the player left` when they leave, or `stop` ends it.
5. **The defend reflex.** With the sword and full health, summon a zombie next to the bot
   while it is idle: once it hits the bot, a `reflex` line `defend` is in
   `GET /api/debug/minecraft/logs`, and the zombie dies. Then take the sword
   (`clear JB-Bot wooden_sword`) and summon another during a `go_to`: the verb ends
   `failed` with `reflex: "retreat"` and "a zombie hurt the bot, getting away". If neither
   reflex ever fires, `entityHurt` doesn't name the zombie as `damagingEntity` for a
   SimulatedPlayer: note what the event carries.
6. **The walking fallback.** `difficulty peaceful`, on the test world (seed 42). From
   spawn at (-44, -7), send `go_to` to (16, -7), then (16, 50), then (-44, -7), then
   (-44, 50), each after the last ends. These are the four trips that crossed lake shores
   and a ravine at y 60 and ended `stuck`. Note each outcome and its `at`. Most should end
   `done` `arrived`. One that ends `stuck` beside water or a step means `moveToLocation`
   stopped there or a jump didn't lift it: note where it stood. `stuck` at the bottom of
   the ravine is expected until B1c's pillaring. Write the answers into the plan's
   "Built (walking fallback)" guesses.
7. `despawn`, then turn the switch off and load the owner's world back.

## The bot's brain (B2)

The goals of `../plans/MINECRAFT_BOT_PLAN.md` §B2, on the bot test world from "The bot
(B0)" (loaded, Beta APIs on, the switch on). The owner must be online in that world: a goal
pauses when nobody but the bot is. Every goal is
`POST /api/debug/minecraft/bot/goal {"goal": …}`, which answers with a `run_id` at once;
`GET /api/debug/minecraft/bot/runs/{run_id}` shows it as it goes and when it ends
(`running`, `stop_reason`, `run_steps`, `transcript`), and `GET …/bot/runs` lists them all.
The model calls are on Box vitals under Games as `minecraft_bot`. Write the numbers back
into the plan's B2 section.

1. **The first goal, in daylight.** From a fresh spawn (`time set day`, `difficulty
   easy`, `despawn` first so the goal spawns a new body):
   `{"goal": "get 10 oak logs, make a crafting table and a wooden pickaxe"}`. Poll
   `…/bot/runs/{run_id}` until `running` is false. Record whether it ends `end_turn` with
   the pickaxe in `obs.inv` (the last tool result in the transcript shows it), the wall
   time (`seconds`), the model calls (the `model` rows in `run_steps`), the prefill and
   decode tokens (Box vitals' calls for the run), and the verb where it got stuck if it
   did. Run it three times; done is at most 40 model calls and 10 minutes in two of three.
2. **The same goal at night.** `time set night`, the same goal. Note any `reflex` in the
   tool results and whether it still finishes.
3. **`{"goal": "get 3 iron ingots"}`.** Note how far it gets (stone tools, an ore found,
   a furnace placed) and where it stops.
4. **The caps.** Start a goal and, while it runs, post a second: 409. Log out of the
   world mid-goal: within one verb it ends `paused` and the bot stands still. Send a chat
   message in the PWA mid-goal: the goal's next model call waits for that chat turn to
   finish (its `run_steps` times show the gap).
5. **A long goal compacts once.** A goal of many steps (`"collect 64 oak logs, 64
   cobblestone and 20 sand, then make a chest and a furnace"`) passes the 48k mark: the
   api log (`GET /api/debug/logs/api`) has one `agent.compacted` line for its run, and its
   later steps keep running.
6. `despawn`, then turn the switch off and load the owner's world back.
