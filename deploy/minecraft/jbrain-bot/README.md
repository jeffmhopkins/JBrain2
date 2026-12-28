# jbrain-bot — the bot's body

The pack for `docs/plans/MINECRAFT_BOT_PLAN.md`. It spawns one Mojang **SimulatedPlayer**,
`JB-Bot`, and drives it through `scriptevent jb:bot {json}` sent from the server console.
Each outcome is logged as one `[jbrain] {"ev":"bot","id":…,"status":…}` line.

It depends on the **beta** `@minecraft/server` and `@minecraft/server-gametest` modules, so
it is kept out of the always-installed `jbrain` pack. The wrapper (`../server.py`,
`Rig._install_bot`) installs it at each start only into a world whose slot has `bot: true`,
the `test` mark and the Beta APIs flag in its real `level.dat`. It removes the pack from
any other world.

**The module versions follow the running BDS build.** A beta module exists only in the
build it shipped with. Mojang publishes each build's betas to npm as
`X.Y.Z-beta.<build>-stable`, for example `2.13.0-beta.1.26.71-stable`. At each start that
installs this pack, the wrapper (`../botapi.py`) looks the build up on npm. BDS 1.26.71.1
reads as 1.26.71. A build with no betas listed borrows the nearest lower patch of its own
release line (1.26.71 for 1.26.75, never for 1.26.80), and `GET /status` shows
`bot_api.state: "fallback"`. The wrapper writes `X.Y.Z-beta` into the installed copy's
manifest, so a one-tap BDS update needs no PR. The lookup has a 15 s deadline. If npm
can't answer, the shipped pins in `manifest.json` stay (`2.13.0-beta` and `1.0.0-beta`,
for 1.26.71), and the state is `"unverified"` with the reason. A version BDS doesn't have is logged as a
content error when the world loads.

The backend drives it through the wrapper's `POST /bot/verb` (plan §B1a), which checks
every argument and makes each verb's id. Results come back through
`GET /bot/result/{id}`. Every outcome carries a fresh `obs`.

| `op` | Does | Answers |
| --- | --- | --- |
| `spawn` (`at` optional) | `spawnSimulatedPlayer` in survival at the world spawn or `at`. Records its entity id, tells the jbrain pack that id (`jb:botbody`), puts the kept inventory back, and adds the `jb_bot` ticking area. A body a script reload left behind is found by the recorded id and removed first | `done` with `entity`, `restored` (and `removed`) |
| `despawn` | Keeps the inventory, removes the ticking area, disconnects the bot | `done`, or `failed` `no bot` |
| `observe` | Nothing | `done` with `obs` |
| `go_to` `{to: {x, z}}` or `{x, y, z}` | Hops of at most 16 blocks at the standing height. A failed hop is retried at half the length, and the third failure is stuck. Allowed 5 s a block, at most 180 s | `running`, then `done` `arrived`, or `failed` `stuck` / `timeout` |
| `collect` `{block, count}` | Breaks natural blocks only, in reach (2 blocks down or up from where it can stand, with a face open to the air), never within 8 of a protected point, and only within 32 blocks of where the collect began. Uses the best tool, and walks over the drops | `running`, then `done` / `failed` with `broken` and `picked` |
| `craft` `{item, count}` | Our recipe table (`bot_rules.js` `RECIPES`). 3×3 recipes need a crafting table within 4 blocks | `done` with `made`, or `failed` with what is `missing` |
| `place` `{block, at}` | Places a block ahead of the bot (`"ahead"`) or into a block next to it. Blocks only: never fire, TNT, buckets, tools or spawn eggs. Never into a full spot, never within 8 of a protected point, never using an item on a door, chest or the like it didn't place | `running`, then `done` `placed` |
| `say` `{text}` | `chat`: one cleaned line, never a `/` command, at most one every 10 s | `done` `said` |
| `eat` | The best food it has | `running`, then `done` `ate` |
| `stop` | Ends the running verb (it answers `failed` `stopped`) | `done` `stopped` |
| `respawn` | Brings a dead bot back with its kept inventory | `done` `died_at` |
| `protect` `{mode, center, points, done}` | Replaces the protected points, in chunks (`[x, y, z, dim]`, y null for a whole column). A `replace` names `center` (`[x, z, dim]`), where the bot stood when the set was sent. `collect` and `place` refuse from a `replace` until the chunk marked `done` arrives, and never touch a block more than 40 blocks from `center` on x or z | `done` `protected`, `loaded` |

One verb runs at a time. Another is `failed` `busy with …` until `stop`. The reflexes
interrupt any verb: eating at hunger 6 or under, and stepping away from a creeper within
4 blocks. The verb's result names the `reflex`, and the reflex logs its own `status:
"reflex"` lines with no id.

Only `ScriptEventSource.Server` is obeyed. A command block, an NPC or a player's own
`/scriptevent` is answered `refused` with no id. The rules are in `scripts/bot_rules.js`,
and their tests are in `../jbrain-sim/`.
