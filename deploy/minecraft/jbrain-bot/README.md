# jbrain-bot — the bot's body

The pack for `docs/plans/MINECRAFT_BOT_PLAN.md`. It spawns one Mojang **SimulatedPlayer**,
`JB-Bot`, and drives it through `scriptevent jb:bot {json}` sent from the server console.
Each outcome is logged as one `[jbrain] {"ev":"bot","id":…,"status":…}` line.

It depends on the **beta** `@minecraft/server` and `@minecraft/server-gametest` modules, so
it is kept out of the always-installed `jbrain` pack. The wrapper (`../server.py`,
`Rig._install_bot`) installs it at each start only into a world whose slot has `bot: true`,
the `test` mark and the Beta APIs flag in its real `level.dat`. It removes the pack from
any other world.

**The module versions in `manifest.json` are a guess for BDS 1.26.x.** B0 confirms them on
the box (the plan's B0 question 2). A version BDS doesn't have is logged as a content error
when the world loads.

| `op` | Does | Answers |
| --- | --- | --- |
| `spawn` (`at` optional) | `spawnSimulatedPlayer` in survival at the world spawn or `at`, and records its entity id | `done` with `entity`, or `failed` `already spawned` |
| `despawn` | disconnects it and forgets the id | `done`, or `failed` `no bot` |
| `go_to` `{to: {x,y,z}}` | `navigateToLocation`, then checks every 10 ticks | `running` at once, then `done` `arrived`, or `failed` `stuck` / `timeout` |
| `observe` | position, health and the counted inventory, as one capped line | `done` with `obs` |

Only `ScriptEventSource.Server` is obeyed. A command block, an NPC or a player's own
`/scriptevent` is answered `refused` with no id. The rules are in `scripts/bot_rules.js`,
and their tests are in `../jbrain-sim/`.
