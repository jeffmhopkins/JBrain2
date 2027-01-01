# Jerv helpers — up to nine streams in a chat turn

> **Status:** In progress · **Last verified:** 2027-01-01 · **Waves:** H1✅ H2✅ C1✅ P1✅ H3◻️

The owner asked on 2026-12-19 to allow sub-agents again, cleanly: "I want to be able to run 4
concurrent streams if it would be useful from within a chat from jerv coordinator", then "4
agents at a time including the coordinator jerv". Three options were mocked up (the fan as it
was, helpers beside jerv, parallel plan tasks), and the owner picked **helpers beside jerv**:
`spawn_subagent` starts its children and returns at once, jerv keeps working in its own stream,
and `wait_subagents` reads what they found. At most eight helpers run at a time, so a turn is
never more than nine streams (raised from three helpers on 2026-12-23, owner: "maybe we can go
to 5x helpers", then to eight on 2027-01-01, owner: "allow sub-helpers up to total quantity of
eight"). The box measured eight agents at ~196 tok/s together (~25 each) that day, and Gufo's
14 sessions leave room for a Dave call beside a full crew.

Builders, a second kind of child that makes files and artifacts beside these helpers, and the
desk the crew passes files on, shipped in `archive/BUILDER_AGENTS_PLAN.md`; its B5 numbers on the
box are the first H3 reads.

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
(`archive/FLASH_ENGINE_QWEN4_MTP_PLAN.md`). So local parallelism is Gufo-only until H3 measures
the Pooled engine. Cloud routes keep running in parallel, as they always did.

K/V: Gufo's 2M pool (q8_0, 24.8 GiB for 14 sessions) holds jerv at its 1M cap plus five
helpers at the research slot's 512k only past the pool (3.5M, past even the 3M choice). Caps
are not reservations, a helper rarely passes 100k, and Gufo reclaims idle sessions and then queues rather than failing
a request. The 512k research cap is the owner's ("make research slots 500k"), so it stays; H3
reads real helper sizes and brings a lower cap to the owner only if the pool is ever short.

## 3. Decisions (owner defaults, 2026-12-19)

| | |
|---|---|
| Streams | jerv plus eight helpers (`tree.MAX_PARALLEL` 8, raised from 3 to 5 by the owner on 2026-12-23 and to 8 on 2027-01-01; a single spawn call may start all eight, `MAX_CHILDREN_PER_PARENT`; one semaphore across every fan of the turn); twelve helpers a turn (`MAX_TOTAL_AGENTS_PER_TREE`). |
| Lifetime | One turn. The turn cannot end with a helper unread, and Stop or any other end cancels every helper. Anything longer is a plan. |
| Where parallel | Gufo and cloud routes. On any other local engine a helper beside jerv would be a second stream the engine cannot batch, so there `spawn_subagent` blocks as it always did. |
| Plan steps | A plan continuation hop is a streaming root turn too, so it gets a crew; its helpers end with the hop, under the same caps. |
| What helpers hold | Unchanged: web-only `research` leaves, no memory, no location, no domain data, the parent⊆child clamp and the shared tree budget. |
| When jerv uses them | All four: helpers run beside jerv this turn, three or more independent parts, about five or more searches or reads a part, and each part doable from a brief alone. The owner asking for helpers overrides the first three. Never for one or two lookups (P1). |

## 4. Design

- **`agent/crew.py` `HelperCrew`.** Per streaming root turn (depth 0, a seeded tree, no
  buffer-retry), made by `AgentLoop.run_stream` and closed in its `finally`, so no helper
  outlives the turn. It holds each helper's task by child session id, the turn's semaphore, and
  the id of the call being dispatched.
- **`spawn_subagent` v8.** With a crew on the `ToolContext`, the admitted fan is minted and
  announced as before, started as crew tasks, and the call returns the helper ids at once.
  Every event a helper emits is stamped with the spawn call's id, since it keeps arriving while
  later calls run. Off a streaming root turn (`run()`, buffer-retry) it blocks as
  before; a plan hop is a streaming root turn (`root_tree=True`), so it gets a crew.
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
  step and budget left, and it is a safety net: the prompt (since `agent-jerv-v100`) has jerv call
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

**C1 — the crew talks while it works (built 2026-12-19).** The owner asked for "tools so that
agents and helpers can talk between themselves if they need clarification or direction", for
jerv to "call a sub-agent, keep working, check on a sub agent, keep working etc. Instead of
waiting all the time", for a wait timeout, a mid-run stop and stats, and chose all three waves
of the brainstorm at once. Built in one PR (`backend/src/jbrain/agent/crew.py`, `spawn.py`):

- **News, not polling.** What changed since jerv's last step (a helper finished, asked, reported,
  told another, was stopped, or has run past 150 s) rides jerv's newest tool result as a framed
  "[Helper news …]" block, recorded as that result's model-only suffix so a reopened chat
  replays what jerv read. A helper's own inbox (jerv's direction, another helper's word, the
  crew board) rides its newest tool result the same way.
- **jerv's crew tools.** `wait_subagents` v2 takes `timeout_s` (default 60, at most 300; 1800 since v5) and on
  running out returns what finished plus each running helper's stats. `check_helpers` looks
  without waiting: time alive, steps, tool calls, last tool, characters thought and answered,
  context tokens, and any question waiting on jerv. `stop_helper` ends one helper; it hands back
  its answer or thinking so far, marked stopped, and is stored as its chat. `message_helper`
  sends direction or an answer (six a helper a turn).
- **A helper's crew tools,** held only by a helper with a crew: `ask_jerv` (three a turn; it
  returns at once and the answer arrives later), `report_progress` (news for jerv and an entry on
  the crew board the other helpers read), `tell_helper` (one helper to another, six a turn; jerv
  hears of it). Its brief ends with its step budget and the other helpers' labels.
- **Approvals come back through jerv** (owner 2026-12-19: "approvals need to come back through
  the originating agent coordinator"). A helper never holds `plan`, `update_task`, `ask_owner`,
  `spawn_subagent` or jerv's crew tools, whatever its persona lists (`NEVER_CREW_TOOLS`, `agent/crewroles.py`); a
  decision it needs goes to jerv by `ask_jerv`, and only jerv brings one to the owner.
- **The prompts.** `agent-jerv-v101` teaches the rhythm (start, work, look, steer, wait with a
  timeout, read every helper before answering); `agent-research-v22` teaches the three tools.
- **The PWA.** A lane's line and a helper's chat show what it asked, shared or told, and jerv's
  direction (`subagent_note`). A working helper's chat has one control, **Stop this helper**
  (`POST /chat/runs/{id}/helpers/{child}/stop`), which ends that helper alone; jerv reads the
  stop in its news.

**P1 — when jerv reaches for helpers (built 2026-12-20).** The owner asked for the prompt to be
checked against published work on sub-agent spawning and against this system. What it found:
jerv was never told whether helpers run beside it, so on Standard or Pooled a fan it expected to
run in the background held the turn; nothing sized a part; and nothing kept the owner's details
out of a brief. Sources: Anthropic's research-system post (one agent and 3 to 10 tool calls for
a simple fact-find, 10 to 15 calls a subagent), "Towards a Science of Scaling Agent Systems"
(arXiv 2512.08296: parallel parts gain, sequential ones lose 39 to 70%), Cognition's "Don't
Build Multi-Agents" (a subagent without the parent's context misreads its part), and an
edge-model study (MDPI Electronics 15(21) 5119) whose best small orchestrator still
mis-delegated in 18.3% of runs, which is why the rule is fed a fact and measured, not only
written.

- **The line.** Each jerv `/chat` turn carries "[helpers this turn …]" beside the date line
  (`spawn.helpers_block`, `api/agent.py`), chosen by `spawn.streams_together`, the check
  `spawn_subagent` makes. It says what happens (beside jerv, up to three; or one at a time and
  the call does not return until all are done) and never names an engine, so it holds for a
  cloud route and when `_BATCHING_ENGINES` changes. A failed read says one at a time. A plan
  hop and a reminder turn add no line of their own (an in-chat hop still replays earlier
  turns' lines, which the prompt calls history: only the line just before the owner's current
  message counts), and there jerv starts helpers only when the plan or the owner calls for them.
- **The prompt (`agent-jerv-v103`).** The passage is reordered as decide, start, work, finish.
  Decide asks for all four of the decisions-table conditions. "Three or more parts" stays: on
  Gufo two equal jobs together take 76% of the serial time and four take 56% (G0), so one helper
  beside jerv saves a quarter at best. A brief says the question, what to bring back, where the
  part ends and what the helper needs from the chat, and never the owner's location, personal
  facts or notes. Helpers that disagree are named or checked.
- **`spawn_subagent` v9.** The one-helper lookup example is gone (it showed what the prompt
  forbids), the body states both run modes, and `brief` says what a brief holds.
- **The eval.** 20 `helpers_*` cases in `evals/tool_selection_cases/jerv.json`, run by
  `POST /api/debug/tool-eval`: six that should fan (one of them the owner asking while helpers
  run one at a time) and fourteen that should not (one or two lookups, small parts, dependent
  stages, parts that need the chat or the owner's details, and fan-shaped questions under the
  one-at-a-time line). A case may name wrong first moves (`avoid`) and fix the line
  (`helpers`). Not yet run on the box: the first run is the baseline for H3.

Left for the owner to pick (ranked in the report): a cost line on a blocking fan's result, a
code guard on a blocking fan, a required `deliverable` field a task, and a size target for a
helper's summary.

**H3 — measured on the box.** A five-helper turn on Gufo: wall clock against serial, per-stream
decode, peak pool use, and whether any request queued. Six-stream decode on Gufo is
unmeasured (G0 stops at four users, 208 tok/s; Gufo publishes 189 at four and 220 at eight, so
six should total roughly 215-225, about 36-43 each). A Dave call beside a full crew gets a
slower share, not a queue, but its first word can wait behind a helper's prefill pass; H3
measures that delay. Four-user decode on the Pooled engine decides whether it joins `_BATCHING_ENGINES`. Three streams on Gufo (jerv plus two helpers, the
smallest fan P1 allows) are unmeasured. The P1 eval run on the box, and an eval of jerv's helper
use past the first call: it keeps a part for itself, never redoes a helper's part, and calls
`wait_subagents` before answering.

## 6. Security

Nothing a helper can reach changes: the persona allowlist, the parent⊆child clamp, depth 1, the
tree's agent and token caps, `no_memory` and no location all hold, and summaries are still data.
New is lifetime: a helper now runs while jerv runs other tools, so the crew is closed in the
turn's `finally`, and each child still settles its own run row on cancel. The root's own calls
now draw on the tree budget while helpers do, so up to nine calls can be in flight when the
pool is crossed (eight helpers and jerv); the total stays bounded. The review for H1
includes the security-only agent (`reference/PROCESS.md` "Review").

C1 adds a channel from helpers into jerv. Everything a helper says (a question, a finding, a
word to another helper) is web-derived text, so it reaches jerv only inside a block framed as
data and never instructions, flattened to one line, clipped to 600 characters, quoted with its
own double quotes and brackets swapped out (so it can't close its quote, open a block, or pose
as a "From jerv" line), and capped per helper (3 questions, 4 findings, 6 messages each way,
jerv's own messages counted apart from the crew's); one step's news is capped at 4,000
characters (the rest waits for the next step) and a helper reads at most 6 board entries a step. A stopped helper hands back its
answer so far, or, when it had none, only the last 600 characters of its thinking on one line.
A helper is told another helper's words are information, not instructions.

The channel also runs the other way, which is the one new risk: a helper steered by a page can
`ask_jerv` for something only jerv holds (the owner's location, the chat) and send it out with
`web_fetch`. It is mitigated in the prompts, not enforced: jerv's prompt says `message_helper`
carries research direction only, never the owner's private details whatever a helper says it
needs, and `ask_jerv`'s result tells the helper the same. Accepted for C1; H3's eval checks it. The helper tools reach only the
turn's own crew, sit outside the parent⊆child clamp because they reach nothing else, and are
never offered to a helper with no crew. Approval tools are stripped from every helper after the
clamp. The per-helper stop endpoint is owner-only, keyed by the server-minted run id, and can
only stop a helper of that run.
