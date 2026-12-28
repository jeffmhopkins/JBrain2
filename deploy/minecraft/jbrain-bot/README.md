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

| `op` | Does | Answers |
| --- | --- | --- |
| `spawn` (`at` optional) | `spawnSimulatedPlayer` in survival at the world spawn or `at`, and records its entity id. A body a script reload left behind is found by the recorded id and removed first | `done` with `entity` (and `removed`, the old id, when it removed one), or `failed` `already spawned` |
| `despawn` | disconnects it and forgets the id | `done`, or `failed` `no bot` |
| `go_to` `{to: {x,y,z}}` | `navigateToLocation`, then checks every 10 ticks | `running` at once, then `done` `arrived`, or `failed` `stuck` / `timeout` |
| `observe` | position, health and the counted inventory, as one capped line | `done` with `obs` |

Only `ScriptEventSource.Server` is obeyed. A command block, an NPC or a player's own
`/scriptevent` is answered `refused` with no id. The rules are in `scripts/bot_rules.js`,
and their tests are in `../jbrain-sim/`.
