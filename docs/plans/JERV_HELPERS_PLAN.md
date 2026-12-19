# Jerv helpers — up to four streams in a chat turn

> **Status:** In progress · **Last verified:** 2026-12-19 · **Waves:** H1✅ H2✅ H3◻️

The owner asked on 2026-12-19 to allow sub-agents again, cleanly: "I want to be able to run 4
concurrent streams if it would be useful from within a chat from jerv coordinator", then "4
agents at a time including the coordinator jerv". Three options were mocked up (the fan as it
was, helpers beside jerv, parallel plan tasks), and the owner picked **helpers beside jerv**:
`spawn_subagent` starts its children and returns at once, jerv keeps working in its own stream,
and `wait_subagents` reads what they found. At most three helpers run at a time, so a turn is
never more than four streams.

Paths below are relative to `docs/`.

## 1. Why sub-agents had stopped paying

- **2026-06-29:** on the old single-GPU engine two children decoded at ~8 tok/s each against
  ~17-27 alone, and both hit their wall clock. `spawn.py` forced a local fan to one child at a
  time, so it bought no speed.
- **2026-12-13:** `plans/JERV_PLANS_AND_TASKS_PLAN.md` §2 drew the conclusion ("the fan buys
  no speed on the box"), removed the research pipeline, and flattened `spawn_subagent` to one
  fan of `research` leaves that blocks jerv until every child is done.

## 2. What changed

Gufo batches. G0 measured, with the owner's sampling and thinking on: one stream ~117 tok/s
(MTP), two together 153, four together 208, about 52 each (`plans/GUFO_ENGINE_PLAN.md` G0). So
four equal jobs finish in about 56% of the serial time. Prefill (~3,100 tok/s at 32k) is
compute-bound and shared, but a helper's prompt starts small.

The Pooled llama.cpp engine has never measured multi-user decode on Qwen4, and upstream MTP with
parallel slots once leaked one request's text into another's
(`plans/FLASH_ENGINE_QWEN4_MTP_PLAN.md`). So local parallelism is Gufo-only until H3 measures
the Pooled engine. Cloud routes keep running in parallel, as they always did.

K/V: Gufo's 2M pool (q8_0, 24.8 GiB for 14 sessions) holds jerv at its 1M cap plus three
helpers at the research slot's 512k only past the pool (2.5M). Caps are not reservations, a
helper rarely passes 100k, and Gufo reclaims idle sessions and then queues rather than failing
a request. The 512k research cap is the owner's ("make research slots 500k"), so it stays; H3
reads real helper sizes and brings a lower cap to the owner only if the pool is ever short.

## 3. Decisions (owner defaults, 2026-12-19)

| | |
|---|---|
| Streams | jerv plus three helpers (`tree.MAX_PARALLEL` 3, one semaphore across every fan of the turn); twelve helpers a turn (`MAX_TOTAL_AGENTS_PER_TREE`). |
| Lifetime | One turn. The turn cannot end with a helper unread, and Stop or any other end cancels every helper. Anything longer is a plan. |
| Where parallel | Gufo and cloud routes. On any other local engine a helper beside jerv would be a second stream the engine cannot batch, so there `spawn_subagent` blocks as it always did. |
| Plan steps | A plan continuation hop is a streaming root turn too, so it gets a crew; its helpers end with the hop, under the same caps. |
| What helpers hold | Unchanged: web-only `research` leaves, no memory, no location, no domain data, the parent⊆child clamp and the shared tree budget. |
| When jerv uses them | Three or more independent parts, or when the owner asks for helpers. Never for one or two lookups. |

## 4. Design

- **`agent/crew.py` `HelperCrew`.** Per streaming root turn (depth 0, a seeded tree, no
  buffer-retry), made by `AgentLoop.run_stream` and closed in its `finally`, so no helper
  outlives the turn. It holds each helper's task by child session id, the turn's semaphore, and
  the id of the call being dispatched.
- **`spawn_subagent` v8.** With a crew on the `ToolContext`, the admitted fan is minted and
  announced as before, started as crew tasks, and the call returns the helper ids at once.
  Every event a helper emits is stamped with the spawn call's id, since it keeps arriving while
  later calls run. Off the streaming root turn (`run()`, buffer-retry, plan hops) it blocks as
  before.
- **`wait_subagents` v1.** `ids` (default: every unread helper) and `first` (return when any is
  done). Each finished helper's summary is returned once, framed as data, with the
  `subagent_synthesis` view; still-running helpers are named. It is in `NEVER_DEFAULT` and the
  no-replay set beside `spawn_subagent`.
- **Live events while jerv writes.** A model round started while helpers run merges the turn's
  live queue into its stream (`loop._with_live`), so helper rows move as jerv writes, not only
  when jerv next calls a tool.
- **The join.** A round that answers with helpers unread becomes a `wait_subagents` call the
  loop makes for it: the summaries arrive as a tool result (data, never the owner's voice,
  framed exactly as the tool frames them, failures tagged), the round is recorded like any tool
  round so a reopened chat replays the whole answer, and jerv gets one more round. It needs a
  step and budget left, and it is a safety net: the prompt (`agent-jerv-v100`) has jerv call
  `wait_subagents` before answering.
- **Closing.** `run_stream` closes any merged model stream, then the crew, in its `finally`;
  `/chat` and the task runner hold the stream in `aclosing`, so a consumer error ends the
  helpers at once rather than when the generator is collected. A helper that fails outside its
  own run degrades to a failed summary instead of failing the wait.

## 5. Waves

**H1 — the backend (built 2026-12-19).** The crew, non-blocking `spawn_subagent` v8,
`wait_subagents` v1, the live merge, the join, Gufo-only helpers beside jerv, `agent-jerv-v100`.
The PWA's existing fan accordion already shows each helper row from the `subagent_*` events.

**H2 — the PWA crew (built 2026-12-19).** The chosen mock (`mocks/jerv-helpers/`, option B):
compact lanes in the turn while helpers run (glyph, label, newest line, step bar), each opening
the accordion at first. A lane's tap now opens that helper's own chat, drawn live from the parent's fan
while it works, and back returns to the parent (owner 2026-12-19). A dock pill above the composer shipped and was then removed (owner 2026-12-19:
"Just remove it. We can stop them after expanding"). The mock's
folded line after the turn is not built: on settle the persisted `subagent_synthesis` roster
card takes over, as for a blocking fan, so a finished and a reopened chat read the same; a fold
with elapsed time and sources waits on those reaching the events (H3). A crew is told from a
blocking fan by the spawn's result line ("N helpers started"), so while the spawn mints its children (before that line lands) the fan shows briefly as the accordion; marking the crew on `subagent_spawned` would remove that flash and is left for H3. `frontend/src/agent/HelperLanes.tsx`,
DESIGN.md "Sub-agent spawning surfaces".

**H3 — measured on the box.** A three-helper turn on Gufo: wall clock against serial, per-stream
decode, peak pool use, and whether any request queued. Four-user decode on the Pooled engine
decides whether it joins `_BATCHING_ENGINES`. An eval of jerv's helper use: it keeps a part for
itself, never redoes a helper's part, and calls `wait_subagents` before answering.

## 6. Security

Nothing a helper can reach changes: the persona allowlist, the parent⊆child clamp, depth 1, the
tree's agent and token caps, `no_memory` and no location all hold, and summaries are still data.
New is lifetime: a helper now runs while jerv runs other tools, so the crew is closed in the
turn's `finally`, and each child still settles its own run row on cancel. The root's own calls
now draw on the tree budget while helpers do, so up to four calls can be in flight when the
pool is crossed (the old bound was four children); the total stays bounded. The review for H1
includes the security-only agent (`reference/PROCESS.md` "Review").
