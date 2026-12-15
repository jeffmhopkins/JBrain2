# Jerv plans and tasks — one plan tool, research as a plan

> **Status:** In progress · **Last verified:** 2026-12-15 · **Waves:** P1✅ P2🟡 P3🟡 P4✅

Replace Jerv's plan, sub-agent and research machinery with **one structured plan of tasks
and sub-tasks**, worked in Jerv's own context, shown by **one card**, and kept moving by
**one keep-going rule**. Open-ended deep research stops being a separate pipeline and becomes
a kind of plan whose last task saves a report.

The owner raised this on 2026-12-13. The owner's view: with a 1M context window, Jerv's tools for
plans, sub-researchers and deep research are in contention for usefulness, plans and tasks
look like the better shape, and Jerv's tools feel clunky next to the newer Coder work. The owner
chose to have it written up first, then (same day) to build it, with research run as a
parallel pipeline beside today's and the old one deleted only once the owner confirms the
new one works.

**Coder stays separate.** The owner ruled on 2026-12-13 that coding happens only in the
Coder agent view. Nothing here is served to Coder or shares code with it. This plan borrows
the look of Coder's Overview and question card for Jerv, and nothing else. Jerv keeps its own
computation tools (`calculate`, `run_python`).

Paths below are relative to `docs/`.

## 1. What exists today

Jerv carries ten tools for this job, all in `JERV_TOOLS` (`backend/src/jbrain/agent/agents.py`):

| Tool | What it does |
|---|---|
| `read_plan`, `write_plan` | Plans in `agent_session_plans`. A chat can hold many plans, each with its own `plan_id`. The latest-created is active, and older inline cards stay bound to their own row (`models/plan.py`). The body is Markdown, rewritten whole on every write, and steps are `- [ ]` lines found by regex. Status runs `not_approved → approved → in_work`; only the owner sets `approved`. `pause="await_owner"` stops the loop for a question. Per-step timing exists (`step_started_at`). |
| `write_plan_result` | Appends a step's synthesis to a `results` scratchpad (heading optional, no step key) and ticks the next box. |
| `spawn_subagent` | A fan of sandboxed children with research, review or summarize personas. Either a flat `tasks` list, or up to two `waves` with `feed` edges and template-bound briefs. |
| `deep_research` | A bounded pipeline (`agent/deep_research.py`, about 3,400 lines): plan sub-questions, fan out research children, judge coverage, one gap round, write, critique, revise. `mode: deepest` loops the gap round. `sources` can be `web`, `library` or `library_first` (presets can also pin `reports`). Presets (`agent/presets/*.preset`) pin the outline. Reports are deduplicated by `question_hash` and can expire (`retention_days`). |
| `deep_produce` | The same engine with a caller-chosen `output_kind`. In W2 the curator received it through `extra_tools`, with a health seed that writes no `research_reports` row. |
| `deepest_research` | Starts a background run and returns at once. The run has a two-tier fan (`decompose_research` at depth 1), lasts up to three hours, and uses `deepest_run.py`, `deepest_lane.py`, `deepest_progress.py` and the `DEEPEST_RUN_TOOLS` ceiling. |
| `research_report`, `show_research_report`, `remove_research_report` | The saved-report library and its card. |

Not every preset uses the fan. `daily_news` runs on the lean `briefing` engine
(`agent/daily_briefing.py`): a fixed gather by news beat, one writer call with no tools, then
a completeness check (`plans/DAILY_NEWS_V2_PLAN.md`). The owner runs it from a scheduled Task.
`tasks/runner.py` lets a headless Task seed a fan only when its title contains "news" (removed in P4).

All this machinery renders as six unrelated views:
- the `plan_card` (in `frontend/src/agent/views/registry.tsx`, shown inline only on the turn that drafted the plan)
- the composer plan pill with its `PlanSheet`
- `SubagentFan`
- the `subagent_synthesis` view
- `DeepResearchProgress`
- `DeepestRunCard`

A long plan keeps going through `agent/continuation.py`: a fresh, capped turn every 60 s
while unchecked boxes remain, at most 20 hops, and only after the owner approves the plan.

Coder (`plans/CODER_SESSIONS_PLAN.md`) shows what a better plan looks like. The owner picked
a design on 2026-12-13, the Coder thread's Overview/Detail mock:
- **Overview** shows the plan as tasks with sub-tasks. Each task has a one-line result and its time, with the agent's prose as short lines between tasks.
- Each task zooms open in place to its own steps.
- A **question card** offers one question with 2–4 options, one recommended, and pauses the turn.

## 2. What still pays, and what doesn't

- **The fan buys no speed on the box.** On a local route, `spawn.py` runs children one at a
  time, each with the whole device (up to 4 at once only on a cloud route). Locally, a
  sub-agent spends the tokens Jerv would have spent, then loses detail in its summary.
- **The fan's real job was a clean context**, sized for Jerv's ~32k primed prefix. Jerv now
  gets far more: 1M on Qwen4 and 262k on Flash-Next (`llm/slot_roles.py`).
- **A big window is not free.** Qwen4's 1M comes out of a 2M KV pool that other roles
  share, so one Jerv chat near 1M takes half the pool. Prefill time and answer quality also
  fall off long before the cap. On a cloud route, every long turn costs money. §5 answers
  this with a hand-off tied to the model's live window.
- **The machinery costs a lot.** Ten tools of schema on every turn
  (`proposed/JERV_CONTEXT_BUDGET_PLAN.md`), a page of prose on which research rung to pick,
  a pipeline Jerv calls once and cannot steer, and six progress views.
- **The plan is the weak part, and it is worth keeping.** It already has approval, pause and
  step timing. What it lacks:
  - sub-tasks, a per-task result and notes tied to their task
  - a card that stays in view after approval
  - a real question card in place of a prose question behind `pause`
- **The lean engines still pay.** The `briefing` engine works because it is deterministic,
  so it stays.

## 3. Decisions

| Verdict | What |
|---|---|
| **Keep** | The report library and its card; the `briefing` engine behind `daily_news`; scheduled Tasks; Jerv's web, library and computation tools. |
| **Merge** | `read_plan` + `write_plan` + `write_plan_result` → `plan` + `task_note`. `deep_research` (all modes and sources) + `deepest_research` → a research plan ending in `save_report`. The fan presets → plan templates. Jerv's prose question → `ask_owner`, granted to Jerv and given a recommended option. |
| **Shrink** | `spawn_subagent` → a `worker: true` flag on one task, for bulky reading that should not sit in context. Flat, research persona only, no waves or feeds. |
| **Drop** | `decompose_research` and the two-tier tree; `waves`, `feed` and template-bound briefs; the review and summarize personas; the separate results scratchpad; the deep-research pipeline and the deepest modules; the live progress views (read-only renderers stay for old chats, §8 P4); deep_produce's unbuilt W3. |
| **Approval** | Unchanged in spirit. Jerv may draft and work a plan inside the current turn without asking. Any plan that keeps going past the turn, or runs in the background, waits for Approve. A rewrite that adds tasks to an approved plan drops it back to draft. |

For this job Jerv goes from ten tools to eight:
- `plan`, `task_note`, `ask_owner` and `save_report`
- the three library tools
- a small `news_briefing` tool that runs the briefing engine for the news Task

The three research rungs become one.

## 4. The model and tools

### Model

An evolution of `agent_session_plans`. It keeps `plan_id`, many plans per chat and the
latest-active rule, and stays owner-only under RLS. The new columns get their own isolation
test.

```
Plan  { plan_id, session_id, title,
        status: draft | approved | working | waiting | done | stopped,
        background: bool, template: str | null,
        tasks: [Task], sources: [Source] }
Task  { id: "t1" | "t1.2", title,
        status: todo | active | done | blocked | skipped,
        result: str | null,        -- one line, shown in Overview
        notes: [Note],             -- the substance; replaces the scratchpad
        worker: bool, tools: [str] | null,   -- a worker's allowlist, set by templates
        started_at, finished_at,
        subtasks: [Task] }         -- one level deep
Source { kind: web | browse | video | report, ref, title, read_at }
  -- web/browse: the final URL actually returned; video: corpus id + timestamp;
  -- report: a library report id. Written by the tools that read, never by the model.
```

Steps Jerv runs while a task is `active` belong to that task. That gives Overview each
line's time, and lets a zoomed-open task show its own searches, fetches and tool cards.

### Tools

- **`plan(title, tasks)`** writes the whole task list, each task with its status and
  one-line result. Small models handle whole-list writes reliably, and the tool has no
  parameter that applies to only one operation (the `scratch_write` lesson of 2026-08-28).
- **`update_task(task_id, status?, result?, progress?, add_subtasks?)`** (added 2026-12-15)
  moves one task without resending the list: a status, a one-line result, a short progress
  line the card shows under a running task (the latest 12 kept), or new sub-tasks. Sub-tasks,
  statuses and progress need no approval, even on an approved plan (owner, 2026-12-15); only a
  new top-level task, a reworded task or a renamed plan goes back. The owner's Settings switch
  `plans_auto_approve` (off by default) approves a plan as it is saved.
  A draft is never worked (owner, 2026-12-15): writing one ends the turn (`awaiting_approval`),
  its statuses can't move, `update_task` and `task_note` refuse it, and the PWA shows it in
  the plan pop-up for approval instead of an inline card.
- **`task_note(task_id, note)`** appends substance to one task: cited findings, a
  comparison, a draft. It is a separate tool so that a plan rewrite never re-sends long text.
- **`ask_owner`, extended rather than duplicated.** It already ends the turn, is held by
  the curator and the teacher, and renders as `QuestionBlock` in chats. Jerv gets it, and the
  schema gains an optional `recommended` candidate. A single question with candidates gets
  Coder-style one-tap option rows, and the tap is sent as the owner's reply. A batch keeps
  today's answer-then-send-from-the-composer behavior. The plan goes `waiting` until the
  owner answers.
- **`save_report(title, markdown)`** is the last task of a research plan. It files the report
  in the library and renders the report card, keeping today's `question_hash` dedup and
  `retention_days` expiry. Each `[^n]` must cite an entry in the plan's `sources` ledger: a page, a video timestamp
  or a library report that a tool actually read. Otherwise the call is refused with the bad
  citations named. The ledger is new: `SeenSites` (`agent/url_provenance.py`) records domains
  seen anywhere, not what was read, so it cannot do this check. The ledger lives on the plan,
  so it survives the §5 hand-off.

## 5. One keep-going rule

A rewrite of `continuation.py`:

- **Continue** while an approved plan is `working` with open tasks and no pending question.
  Each hop is a discrete, capped, recorded turn, as today, which keeps the "no unbounded
  autonomous loop" invariant.
- **Stop** when:
  - the tasks are done
  - the owner sends anything
  - `ask_owner` fires
  - a cap is hit: hops, tokens or wall clock

  Background plans get a larger ceiling, set by the owner and shown at Approve.
- **The pause between hops** gets shorter while the owner is watching. Stop and Continue now
  stay on the status line.
- **Background:** `background: true` runs with no client attached and sends a push
  notification on a question and on `done`. Like today's sweep, the next hop is a due time
  on the plan row, so an Ops → Update restart only delays it. This is all that remains of `deepest_research`.
- **Hand-off instead of summary:** past a share of the model's live window, the next hop
  starts a fresh context. The share is measured in P2, and the window is read from the slot,
  not assumed. The fresh context is seeded with the plan, its task results and notes, and
  its sources ledger. The plan is the compaction, so the fabrication-prone summarize-in-place
  that `proposed/CONTEXT_COMPACTION_PLAN.md` §0 rejected never runs.

## 6. Research as a plan

A research request becomes a plan Jerv writes: one task per angle, then a write-up task.
Jerv works each angle with its own tools:
- the web tools, or `external_video`/`research_report` for what used to be the `library`, `library_first` and `reports` sources
- cited findings go into `task_note`s
- it ends with `save_report`

Between angles Jerv can steer, ask, and add a task when a gap appears. The pipeline allowed
none of these.

A fan preset becomes a **template**: fixed tasks, a fixed report outline and variables,
started with `plan(template=…, variables=…)`.
- `candidate_profile_v2`'s deterministic public-records pre-gather becomes the template's first task. It is a `public_records` call, not a model choice.
- `compare_candidates` stays library-only by tool, not by prompt: its template makes the
  gather a `worker` task whose `tools` is today's `research_report`-plus-math allowlist.
  Library-only research works the same way with the `external_video` allowlist.
- `daily_news` is not a template. It stays on the `briefing` engine behind `news_briefing`, and the owner's news Task prompt changes from `deep_research` to `news_briefing` in P3. Today the engine is called and saved from inside `deep_research.py` (`_run_briefing`: the report row, dedup, 7-day expiry, its progress phases) and borrows `_ChildResult` from `spawn.py`, so P3 moves that path and its progress view into `news_briefing` before P4 deletes anything.

The critic pass becomes a template task ("check every claim against its source"). P3's A/B
decides whether it keeps a fresh-context reviewer.

## 7. Security

- **Approval stays the gate on autonomy.** Today a plan never auto-continues until the
  owner approves it, and that holds here (§3). An in-turn plan is only a view of work Jerv is
  already doing under the turn's caps. A tool's side-effect flag cannot be the gate: it is
  missing on `web_fetch`, `browse`, `panel_notify` and `sdr_listen`, and a task does not
  declare its tools in advance.
- **No turn replays.** Reflexion's buffer-retry is off for Jerv today only because the
  guard in `api/agent.py` keys on `spawn_subagent` and `deep_research`. A replayed turn would
  re-write plans, duplicate notes, re-ask and re-save reports, so P1 re-keys the guard on the
  new tools before P4 removes the old ones.
- **Re-injected plan text is untrusted data.** Today `_plan_blocks` re-injects plan text and
  results inside trusted framing, and a body rewrite never demotes an approved plan
  (`proposed/JERV_CONTEXT_BUDGET_PLAN.md`). Research notes carry more web text than that, and
  they seed the hand-off. So in P1, every task title, result and note is re-injected inside
  the `briefs.py` untrusted-data sentinel. Adding a task to an approved plan demotes it to
  draft.
- **Reading web text inline adds no new surface.** Jerv already reads raw pages through
  `web_fetch`. A `worker` task keeps the quarantined-summary path for bulk reading.
- **A surface goes away.** The two-tier tree and its brief-laundering bound
  (`MAX_SUBFAN_PER_TASK_AGENT`) are deleted with `decompose_research`.
- **Citations are checked against the ledger**, not trusted.
- **Domain firewalls are unchanged.** A plan is conversation-local, owner-only data. A
  health-seeded curator run must never write to the `external`-domain report library (W2's
  zero-row rule). §9 keeps that open until it is settled.

P1, P2 and P4 touch security paths, so each also gets the security-only review agent
(`reference/PROCESS.md` "Review").

## 8. Waves

**P1 as built (2026-12-13).** Narrower than the list below, on purpose, so nothing
existing had to move at once:
- The columns are `title`, `tasks` and `approved_snapshot` on `agent_session_plans`
  (migration 0296). No row is converted by the migration: a plan with `tasks` null is a
  legacy Markdown plan and keeps working (its `task_note` ticks the next box). If Jerv
  calls `plan` on a legacy plan that still has open work, the plan is rewritten as tasks
  from its checkboxes, and any prose in its body is dropped. `body` is rendered from
  `tasks`, so the pill's sheet, old cards and `read_plan` keep reading it, and old cards
  keep polling and still render.
- Reapproval is checked against `approved_snapshot` (the title plus each task's id and
  title, taken when the owner taps Approve), not against the previous write. Any new task,
  any retitled task, open or closed, or a renamed plan sends the plan back for approval. The
  owner's own edit of an approved plan becomes its snapshot. A
  plan approved before snapshots existed is checked against its previous write, and
  reopening a closed task also counts there. Task titles, results and the plan title are
  boundary-defanged before they are re-fed, and the notes fed back are capped, keeping the
  newest.
- A blocked task is open but never worked by the loop or closed by the safety net. The
  safety net skips a turn that stopped on `ask_owner`.
- Statuses stay `not_approved | approved | in_work`; `draft/working/waiting/done/stopped`
  wait for P2, where the keep-going rule needs them.
- Notes reuse the `results` list, each entry tagged with a `task_id`; no per-task notes
  column yet. `worker`, `tools`, `background`, `template` and `sources` are not built.
- `write_plan` and `write_plan_result` are gone. Jerv's `read_plan` stays (v2); the owner
  edits a plan through `api/plans.py`, which reads the edited checklist back as tasks.
- `ask_owner` carries `recommended`, shown as a quiet badge. One-tap send and the per-task
  zoom into its own steps are not built (§9 Q4 still open).
- A turn that works a draft shows one card per plan (the last write), not one per call.
- Approve is not yet tied to the version the owner saw: a rewrite that lands between the
  owner reading the card and tapping Approve is approved with it. P2 should send
  `updated_at` with Approve and refuse a mismatch.

**P1: the new plan.**
- The model and migration:
  - each existing plan keeps its `plan_id`
  - checkboxes become tasks
  - the unkeyed `results` entries move to a plan-level note, since mapping them onto tasks would lose information
  - pending continuations and `awaiting_owner` flags are carried over
- `plan` and `task_note`, `ask_owner` for Jerv with `recommended` and one-tap rows, and the Overview card with per-task zoom, which replaces the live `plan_card`, the pill's `PlanSheet` and the plan endpoints (`api/plans.py`) in place
- `continuation.py` adapted to the new model in the same wave (it reads `- [ ]` lines and the old statuses today), so carried-over continuations keep working until P2's rewrite
- Old plan cards render a frozen snapshot from their stored tool result and stop polling `/plans/{id}`, so the new response shape cannot break them
- The buffer-retry guard re-keyed on the new tools
- The untrusted-data sentinel on re-injection, and demotion on added tasks
- Tests: RLS isolation on the new columns, plan-write validation, the migration (several plans per chat, a pending continuation), the sentinel, and the renderer

**P2 as built (2026-12-13), the budget half.** `continuation.py` is adapted, not replaced:
- A chain now stops on any of three budgets, not hops alone (`ChainLimits` in
  `models/plan.py`, migration 0298): 20 steps, 3M tokens or 3 hours since its first step in
  the foreground; 60 steps, 12M tokens or 24 hours for a plan the owner approved with **Run
  in background** (the ceilings are in the button's hint). The owner approving or writing
  anything starts a fresh budget. A spent plan's card says why it stopped.
- Between steps the plan runs on its own, the pause is 10 s while the owner is watching the
  plan stream (they can Stop at any moment), and stays 60 s otherwise. The step after the
  owner's own chat turn keeps the 60 s window.
- Approve names the write the owner was looking at (`seen_updated_at`, also after an edit).
  The approving UPDATE matches only that write, so a rewrite that lands even between the read
  and the write answers 409, and the card re-reads the plan and says it changed.
- A step that errors or is stopped charges no tokens: an error ends the chain (it never
  re-arms) and a Stop halts it for the owner, so neither can run up the budget unseen.
- Already true before P2, so not rebuilt: every step is a fresh context seeded only with
  the plan, its results and notes (the hand-off, for plan steps); the next step is a due
  time on the row, so an Ops → Update only delays it; and each finished step sends the
  content-free push poke, which covers a question and `done`.
- Not built yet: the measured hand-off share for a long foreground chat (it needs prefill
  timings from the box at 25/50/75% of each model's window), and the status renames
  (`draft/working/waiting/done/stopped`).

**P2: one keep-going rule.**
- The module in §5 replaces `continuation.py`, including `tasks/runner.py`'s `root_tree` opt-in for plan hops.
- Background flag, push on a question or `done`, and the hand-off.
- Measure prefill time and answer quality at 25%, 50% and 75% of the window, on Qwen4 and Flash-Next, to set the hand-off share. The numbers go in this plan.

**P3 as built so far (2026-12-13): `save_report` and the guidance.** Runs beside
`deep_research`, which stays the default:
- The sources ledger is what the tools already record: every `read=True` web source (a
  `web_fetch`, a `browse` page, a video transcript), from this turn
  (`ToolContext.read_pages`) and from the chat's earlier turns (the transcript's stored
  steps), so it survives continuation hops without a column of its own. A search hit is not
  a read, and neither is a page only a sub-agent read (its reads stay in its own session) or
  one `browse` passed through on the way to the page it ended on.
- `save_report(question, markdown, sources, retention_days?)` refuses a source nobody read, a
  `[^n]` that names no source, a source never cited, no sources or no markers (code and
  `[^n]:` definition lines don't count as citations), and a link the PWA would render live
  (`[text](target)` or `【target】`, any scheme or case) to a page nobody read, naming each.
  It files through `persist_report` under tool `plan_report`, so it dedups per question and
  sits beside a `deep_research` report on the same question for the comparison, and shows
  the same report card captioned "research plan".
- Jerv's prompt (`agent-jerv-v66`) describes research as a plan and keeps `deep_research` the
  default, using a plan when the owner asks for one or the question needs steering.
- `news_briefing` (`agent/news_briefing.py`) is the briefing engine's own tool. The run, its
  save, its framing and its Gather / Read / Write phases moved there from `deep_research.py`,
  which now delegates `preset=daily_news` to it. It needs no sub-agent tree, so a scheduled task
  runs it without the `news` title opt-in. Its rows are stored under tool `news_briefing`, so a
  day's two briefings sit side by side while both paths exist. The owner's news Task prompt is
  owner data, so the owner points it at `news_briefing` from the Tasks screen.
- Templates (`agent-jerv-v68`, `plan` v3): `plan(template=…, variables=…)` renders a web
  research preset (`candidate_profile`, `candidate_profile_v2`) into a draft plan: the
  public-records sweep first when the preset has `records_subject` (a task whose brief says to
  call `public_records`, identity first, then every name found), one task per angle, then the
  write-up task (the question, the section outline, `save_report` with the preset's retention).
  Each task carries a `brief` (its angle plus the preset's method rules). Only the server
  writes briefs: a brief rides its task id across rewrites only while the task keeps its
  title, a renamed plan loses every brief, and the model's own `brief` field is ignored, so the
  instructions an approval covered cannot be rewritten or hidden behind clean titles. Template
  variables are only the preset's declared ones, each one line of at most 120 visible
  characters (no separators, zero-width, bidi or tag characters, already NFKC), the rendered
  title must fit uncut so the owner sees every name the briefs carry, and
  `{{today}}`/`{{now}}` cannot be overridden. A template never replaces a plan with open work
  unless `new_plan` is set. Only the brief of the
  task the plan is on is re-fed, boundary-defanged, and briefs never reach the PWA
  (`public_tasks`). `compare_candidates` is not a template yet: it must stay library-only by
  tool, which needs the `worker` allowlist, so it stays on `deep_research` until then.
- Not yet: a library report as a citable source, the `worker` flag, and the A/B.

**P3: research as a plan.**
- The sources ledger and `save_report` with citation checks, dedup and expiry.
- Templates for `candidate_profile`, `candidate_profile_v2` and `compare_candidates`.
- `news_briefing`, with the briefing save path and progress view moved out of `deep_research.py`, and the news Task moved onto it.
- Jerv's research guidance in its prompt.
- Runs as a parallel pipeline beside `deep_research` (owner, 2026-12-13): both stay offered while an A/B on `candidate_profile` and a set of open questions compares report quality, citations that check out, wall clock and tokens. The pipeline stays until the owner confirms the new one works.

**P4 as built (2026-12-14): the pipeline is gone.** The owner confirmed P3 (the news
Task runs `news_briefing`, and a side-by-side briefing matched), and chose to drop the curator's
`deep_produce` and `compare_candidates` with it rather than keep a slim engine (§9 Q1 answered:
neither option, the curator simply loses the tool it was never prompted to use).
- Deleted: `deep_research.py`, `deep_produce`, `deepest_research` and its four modules,
  `decompose_research`, `research_scratchpad.py`, the `compare_candidates` preset, the
  `research_scout` / `research_fetch` / `research_deep` personas and the four library and
  report personas with their prompts, and `DEEPEST_RUN_TOOLS`. `TreeState` loses the two-tier
  depth, the one-shot decomposition and the stage time reserve; `can_spawn_at` is the fixed
  root-only rule again.
- The deepest runtime: the startup resume and shutdown drain in `main.py` and their registry
  wiring are gone, and a migration drops `app.research_run_state`. The deploying update's
  old process still runs its own shutdown drain, which cancels an in-flight run and posts its
  stopped notice into the chat, and the new process has no resume, so no run is left half-run.
- A Task titled "news" no longer seeds a sub-agent fan: `news_briefing` needs none.
- Jerv's prompt (`agent-jerv-v71`) makes a plan the way to research; the analyzed-video library
  is read with `external_video` directly.
- Kept: `news_briefing` and its engine, `research_presets.py` (the templates and `daily_news`),
  `save_report`, the report library and its `deep_research_report` card. The PWA's step labels
  and renderers for the old tools stay (`_RETIRED` in `test_tool_step_polish.py`), so old chats
  read as they did; library rows keep their `tool` values.
- Second pass: `spawn_subagent` (v7) is one flat `tasks` fan of `research` children. The
  staged `waves`, `feed` edges, template-bound briefs and feed blocks (`briefs.py` keeps only
  the boundary tag and `neutralize_boundary`, which other tools use), `MAX_WAVES` and the
  final-wave reserve are gone, and so are the `review` and `summarize` personas and prompts
  (`RETIRED_PERSONAS` maps old rows under those names to `research`). A `waves` call is refused
  with a pointer to a plan, and Jerv's prompt (`agent-jerv-v72`) sends dependent stages to a
  plan. The per-persona `web_search` / `web_fetch` budgets (only the scout set them) and the
  preset fields only the engine read (`min_reads`, `news_feeds`, `lean_tail`, `output_kind`)
  are removed; a preset's default consumer is now `plan` (was `pipeline`). The PWA still
  renders an old staged fan's grouped roster.

**P4: delete, only after the owner confirms P3 works.**
- Remove:
  - the deep-research pipeline
  - `deepest_research`, `deepest_run`, `deepest_lane`, `deepest_progress` and `DEEPEST_RUN_TOOLS`
  - `decompose_research`
  - `deep_produce`, after §9's curator answer
  - `spawn_subagent`'s waves, feeds and extra personas
  - the extra child personas: `research_scout`, `research_fetch`, `research_deep`, and the four library and report personas
  - the panel labels keyed on the old tools (`api/panel_labels.py`)
  - the deepest runtime: its startup resume and shutdown drain in `main.py`, its references in `panel_agent.py` and the scheduler's push, and a migration dropping `app.research_run_state`. The deploying PR first refuses new deepest runs and lets in-flight ones finish or marks them stopped, so none is left half-run.
- What survives of the spawn machinery: `spawn.py`, `TreeState` and child sessions, trimmed to the one-level `worker` flag. The Runs screen keeps showing workers.
- Old chats keep read-only renderers for `plan_card`, `SubagentFan`, `subagent_synthesis`, `DeepResearchProgress` and the deepest card, so reopening them still works.
- Library rows keep their `tool` values.
- Archived as Superseded by this plan (done in P4, with `plans/CANDIDATE_PROFILE_V2_PLAN.md`): `plans/DEEP_RESEARCH_TOOL_PLAN.md`, `plans/DEEP_PRODUCE_PLAN.md`, `plans/DEEP_RESEARCH_SCRATCHPAD_PLAN.md`, `plans/REPORT_PRESET_PLAN.md` (its fan half), `proposed/DEEP_RESEARCH_MODULE_SPLIT_PLAN.md`. `plans/DAILY_NEWS_V2_PLAN.md` stays: its engine is kept.
- The Living docs that describe these tools are corrected in the same PR: `reference/ASSISTANT.md`, `reference/DESIGN.md`, `reference/SERVICES.md`.

## 9. Open questions

1. **The curator's `deep_produce`.** W2 shipped a health-seeded produce for the curator. One
   option: the curator gets `plan` plus a report sink that writes into its own domain, never
   the `external` library. The other: a small seeded-produce path survives P4. Either way,
   W2's zero-row rule holds.
2. **The hand-off share** for each model, from P2's measurements.
3. **The critic:** a template task in the same context, or a fresh-context worker? Decided
   after the P3 A/B.
4. **One-tap answers:** should a tap on an `ask_owner` option send at once (Coder's card), or
   fill the composer for a final send (today's `QuestionBlock`)? This plan assumes send at
   once for a single question.
5. **In-turn plans:** should an unapproved plan that Jerv drafts and works within one turn
   show its card at all, or only once it asks to continue past the turn?
