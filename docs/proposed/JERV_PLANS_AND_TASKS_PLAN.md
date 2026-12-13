# Jerv plans and tasks — one plan tool, research as a plan

> **Status:** Proposed · **Last verified:** 2026-12-13 · **Waves:** P1◻️ P2◻️ P3◻️ P4◻️

Replace Jerv's plan, sub-agent and research machinery with **one structured plan of tasks
and sub-tasks**, worked in the agent's own context, shown by **one renderer**, and kept
moving by **one keep-going rule**. Deep research stops being a separate pipeline and becomes
a kind of plan whose last task saves a report.

**Coder stays separate.** The owner ruled on 2026-12-13 that coding is done only in the Coder
agent view, so nothing here is served to Coder or shares code with it. This plan borrows
Coder's UI ideas (the Overview card and the question card) for Jerv and nothing else. Jerv
keeps its own computation tools (`calculate`, `run_python`).

The owner raised it on 2026-12-13: with a 1M context window, Jerv's tools for plans,
sub-researchers and deep research are in contention for usefulness, plans and tasks look
like the better shape, and Jerv's tools feel clunky next to the newer Coder work. He chose
to have this written up before anything is built.

## 1. What exists today

Jerv carries ten tools for this job:

| Tool | What it does |
|---|---|
| `read_plan`, `write_plan` | One Markdown plan per chat (`agent_session_plans.body`), rewritten whole on every write. Steps are `- [ ]` lines found by regex (`models/plan.py`). Status is `not_approved → approved → in_work`; only the owner sets `approved`. |
| `write_plan_result` | Appends a step's synthesis to a separate `results` scratchpad and ticks the next box. |
| `spawn_subagent` | A fan of sandboxed children (research, review or summarize personas), as a flat `tasks` list or up to two `waves` with `feed` edges and template-bound briefs. |
| `deep_research` | A bounded pipeline (`agent/deep_research.py`, about 3,400 lines): plan sub-questions, fan research children, judge coverage, one gap round, write, critique, revise. `mode: deepest` loops the gap round. Presets pin the outline (`research_presets.py`: `candidate_profile`, `daily_news`, …). |
| `deep_produce` | The same engine with a caller-chosen `output_kind`. W2 gave it to the curator with a health seed. |
| `deepest_research` | Enqueue-and-return background run with a two-tier fan (`decompose_research` at depth 1), up to three hours. |
| `research_report`, `show_research_report`, `remove_research_report` | The saved-report library and its card. |

They render as five unrelated surfaces: the `plan_card` (inline only on the drafting turn),
the composer plan pill and `PlanSheet`, `SubagentFan`, `DeepResearchProgress`, and
`DeepestRunCard`. A long plan runs on through `agent/continuation.py`: a fresh, capped turn
every 60 s while unchecked boxes remain, at most 20 hops.

Coder (`plans/CODER_SESSIONS_PLAN.md`) shows what a better plan looks like. OpenCode's
`todowrite` becomes a plan card and a plan line over the composer (PRs 2159, 2161, 2165), long turns run on, and
the owner picked a design on 2026-12-13 (the Coder thread's Overview/Detail mock):
**Overview** shows the plan as tasks with sub-tasks, each with a one-line result and time, and
the agent's prose as short lines between them. Each task zooms open in place to its own
commands and diffs. A **Detail** toggle shows every step. A **question card** offers one
question with 2–4 options, one recommended, and pauses the turn.

## 2. Why the machinery no longer pays

- **The fan never bought speed on the box.** `tree.py` records that a local route runs the
  fan serially, each child getting the whole device. A sub-agent spends the same tokens Jerv
  would, and then loses detail in its summary.
- **The fan's real job was a clean context**, sized for Jerv's ~32k primed prefix. At 1M,
  the agent can hold every source it read.
- **The cost is real**: ten tools of schema on every turn (`proposed/JERV_CONTEXT_BUDGET_PLAN.md`
  counts the schema load), a page of prose on which research rung to pick, a pipeline Jerv
  calls once and cannot steer, and five progress views.
- **The plan is the weak part, and it is the part worth keeping.** One Markdown blob with no
  sub-tasks, a separate scratchpad, owner-only planning and a pill once approved, against
  Coder's structured Overview.

Two things still need care at 1M, and the design answers both: **prefill time and quality
fall off on a very long context** (§5, the hand-off), and **untrusted web text** (§7).

## 3. Decisions

| Verdict | What |
|---|---|
| **Keep** | The report library and report card; the presets, as plan templates; scheduled Tasks; Jerv's web tools. |
| **Merge** | `read_plan` + `write_plan` + `write_plan_result` → `plan` + `task_note`. `deep_research` (both modes) + `deepest_research` → a research plan ending in `save_report`. Jerv gets an `ask` card modelled on Coder's question card. |
| **Shrink** | `spawn_subagent` → a `worker: true` flag on one task, for bulky reading that should not sit in context. Flat, one persona, no waves or feeds. |
| **Drop** | `decompose_research` and the two-tier tree, `waves`/`feed`/template-bound briefs, the review and summarize personas, the separate results scratchpad, the deep-research pipeline, `SubagentFan`, `DeepResearchProgress`, `DeepestRunCard`, and deep_produce's unbuilt W3. |
| **Change** | Jerv may plan any multi-step job on its own. Approval is needed only when a plan uses side-effecting tools or runs in the background. |

Jerv's tool count for this job goes from ten to seven (`plan`, `task_note`, `ask`,
`save_report`, and the three library tools), and the three research rungs become one.

## 4. The model and tools

### Model

An evolution of `agent_session_plans`, still keyed by Jerv chat. Owner-only RLS as today,
with the isolation test the new columns need.

```
Plan  { id, session_id, title,
        status: draft | approved | working | waiting | done | stopped,
        needs_approval: bool, background: bool, template: str | null,
        tasks: [Task] }
Task  { id: "t1" | "t1.2", title,
        status: todo | active | done | blocked | skipped,
        result: str | null,        -- one line, shown in Overview
        notes: [Note],             -- the substance; replaces the scratchpad
        worker: bool,
        started_at, finished_at,
        subtasks: [Task] }         -- one level deep
```

Steps the agent runs while a task is `active` belong to that task. That is how Overview gets
each line's time and how zooming a task finds its fetches, searches and tool cards, the
same rule Coder's mock uses.

### Tools

- **`plan(title, tasks)`**: writes the whole task list, `todowrite`-style, each task with its
  status and one-line result. Whole-list writes are what small models do reliably, and they
  carry no op-specific parameter (the `scratch_write` lesson of 2026-08-28).
- **`task_note(task_id, note)`**: appends substance to one task: findings with their sources,
  a comparison, a draft. Kept out of `plan` so a rewrite never re-sends long text.
- **`ask(question, options, recommended)`**: one question, 2–4 options each with a label and a
  line of consequence, one recommended. The turn ends, the plan goes `waiting`, and the
  answer starts the next turn. On a note thread it renders as today's `QuestionBlock`;
  `ask_owner`'s batched shape stays for the ingest personas.
- **`save_report(title, markdown)`**: a research plan's last task. Files the report in the
  library and renders the report card. Each `[^n]` must cite a URL the session actually read
  (`url_provenance` `SeenSites`), or it is refused with the bad citations named.

## 5. One keep-going rule

A rewrite of `continuation.py`, for Jerv only:

- **Continue** while the plan is `working` with open tasks and no `ask` pending. Each hop is
  a discrete, capped, recorded turn, as today. That keeps the "no unbounded autonomous loop"
  invariant.
- **Stop** when the tasks are done, the owner sends anything, `ask` fires, or a cap is hit:
  hops, tokens, or wall clock. Background plans get a larger owner-set ceiling.
- **Window**: the 60 s pause shortens while the owner is watching, and Stop / Continue now
  stay on the status line.
- **Background**: `background: true` runs with no client attached and pushes a notification
  on `ask` and on `done`. This is all that is left of `deepest_research`.
- **Hand-off instead of summary**: past a context threshold (measured in P2; a starting
  guess is a few hundred k, below where prefill and quality fall off), the next hop starts a
  fresh context seeded with the plan, its task results and its notes. The plan is the
  compaction, so the fabrication-prone summarize-in-place that `proposed/CONTEXT_COMPACTION_PLAN.md`
  §0 rejected never runs.

## 6. Research as a plan

A research request becomes a plan Jerv writes: one task per angle, then a write-up task.
Jerv works each angle with its own web tools, writes cited findings as `task_note`s, and ends
with `save_report`. It can steer between angles, ask, and add a task when a gap appears,
none of which the pipeline allowed.

A preset becomes a **template**: fixed tasks, a fixed report outline and its variables,
started with `plan(template=…, variables=…)`. `daily_news` keeps its scheduled run through
the workflow scheduler, and `compare_candidates` keeps reading only the library.
`candidate_profile_v2`'s public-records pre-gather becomes the template's first task.

The deep-research critic pass becomes a template task too ("check every claim against its
source"). Whether it keeps its own fresh-context reviewer is decided by the P3 A/B.

## 7. Security

- **No new surface from reading web text inline.** Jerv already reads raw pages through
  `web_fetch`. Today's children wrap their summaries as data, and a `worker` task keeps that
  quarantined-summary path for bulk reading.
- **A surface goes away.** The two-tier tree and its brief-laundering bound
  (`MAX_SUBFAN_PER_TASK_AGENT`) are deleted with `decompose_research`.
- **Citations are checked**, not trusted: `save_report` refuses a source the session never
  read.
- **Approval stays for anything with effects.** A plan whose tasks call side-effecting tools,
  or that runs in the background, starts `draft` and waits for the owner's Approve.
- **Domain firewalls are unchanged.** A plan is conversation-local, owner-only data, as
  today. A curator plan reads only what the curator's session scope allows (§9).

P1, P2 and P4 touch security paths and get the second, security-only review agent
(`reference/PROCESS.md` "Review").

## 8. Waves

**P1 — the shared plan for Jerv.** The model and migration (existing Markdown plans become
one-task-per-checkbox, read-only), `plan`, `task_note`, `ask`, and the Overview card with
per-task zoom, replacing `read_plan`/`write_plan`/`write_plan_result`, the `plan_card` and the
`PlanSheet`. Jerv may plan unprompted; approval follows §3. The card borrows the look of Coder's mock but
is Jerv's own component. Tests: RLS isolation on the new columns, plan-write validation, the
old-plan migration, the renderer.

**P2 — one keep-going rule.** The module in §5 replaces `continuation.py`: background flag,
push on `ask`/`done`, and the context hand-off. Measure prefill time and answer quality at
100k, 300k and 600k on the box's interactive model to set the threshold. The numbers go in
this plan.

**P3 — research as a plan.** `save_report` with citation checks, the templates for every
preset, and the research guidance in Jerv's prompt. **A/B** `daily_news` and
`candidate_profile` against today's pipeline for a week, on report quality, citations that
check out, wall clock and tokens. The pipeline stays until P3 passes.

**P4 — delete.** The deep-research pipeline, `deepest_*`, `decompose_research`, `deep_produce`
(after §9's curator answer), `spawn_subagent`'s waves, feeds and extra personas (what is left
becomes the `worker` flag), and the three old progress views. `DEEP_RESEARCH_TOOL_PLAN`,
`DEEP_PRODUCE_PLAN`, `DEEP_RESEARCH_SCRATCHPAD_PLAN` and `proposed/DEEP_RESEARCH_MODULE_SPLIT_PLAN`
are archived as Superseded by this plan.

## 9. Open questions

1. **The curator's `deep_produce`.** W2 shipped a health-seeded produce for the curator. Does
   the curator get `plan` + `save_report` under its own scope, or does a small seeded-produce
   path survive P4?
2. **Approval default**: is "side effects or background" the right line, or should every
   plan over some number of tasks wait for Approve?
3. **The hand-off threshold** per model, from P2's measurements.
4. **The critic**: a template task in the same context, or a fresh-context worker, after the
   P3 A/B?
