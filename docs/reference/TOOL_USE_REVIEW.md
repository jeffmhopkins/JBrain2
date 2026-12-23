# Tool-use review — the nightly read of every agent conversation

> **Status:** Living · **Last verified:** 2026-12-23

A job on the box's own model that reads every agent conversation for tool-calling mistakes
(wrong tool, wrong arguments, failed calls retried blindly, loops, needless calls) and writes
a weekly report the owner hands to Claude, so the fixes land in the code: a tool's
description, its arguments schema, a persona prompt or a loop guard. It changes no behavior
itself (`ASSISTANT.md` rule 6): the report is for a person and the engineer they hand it to.

Code: `backend/src/jbrain/toolreview/`. Tables: `app.tool_reviews`, `app.tool_review_reports`
(migration 0317, owner-only). Workflow: the `review_tool_use` and `write_tool_review_report`
actions, seeded as the `nightly_tool_review` and `tool_review_report` automations (migration
0318). Routes: `/api/debug/tool-review/*` (`../runbooks/DEBUG_ACCESS.md`).

## What runs, and when

| Step | Where | What it does |
|---|---|---|
| Rule pass | `rules.py` | Exact, free facts from the stored steps: a call failed, a tool the model was never offered, a failed call retried with the same arguments, an exact repeat, three failures in a row, one tool 8+ times in a turn, a call over two minutes, a turn stopped on `max_steps` / `too_many_errors` / `budget`, a turn with calls and no answer (unless it ended by handing off to a background job on purpose: a `deferred` stop). |
| Model read | `render.py`, `judge.py`, `prompts/tool_review_judge.prompt` | The whole conversation, clipped (arguments 400 chars, results 500, reasoning 1,200), with the rule flags printed beside their calls, plus the persona, the descriptions of the tools it used and the names of the others it was offered. The model confirms or dismisses each flag and finds what no rule sees (a call that worked but was the wrong tool, a result it ignored, a call it should have made). A deferred hand-off is marked as by design, and an answer-only turn the server started (a deferred job's result, a plan's next step) is labeled a continuation, so the model doesn't call its answer made up. It replies in strict JSON with a fixed category list. |
| Store | `repo.py` | One `tool_reviews` row per stretch of a conversation (`from_seq`..`through_seq` of its turns), so later turns of a long chat are read on later nights and nothing is read twice. |
| Weekly report | `report.py`, `prompts/tool_review_writer.prompt` | The week's rows grouped by (category, tool), ranked by severity, with numbers against the week before. The model writes only the headline and a likely cause per pattern; every number and example is built in code, so a failed writer call still ships a report. Model-written lines are cut at a sentence end, never mid-word, and a conversation read in several stretches is listed once with its totals. |

It runs as a workflow action in the worker (`nightly.py`), so it is on **Ops → Automations**
like every other sweep: the `nightly_tool_review` card's switch turns it off, its schedule is
editable (seeded daily at **01:00 owner-local**, from the owner's display timezone when one was
set, else 06:00 UTC; seeded off if the owner had switched the review off before), run-now starts a run at once, and each run is in the run log. A run reads
turns older than half an hour from the last eight days, oldest conversation first, one at a
time, saving each verdict as it lands.

The worker runs one job at a time, note intake included, so a run is a chain of short jobs:
each reviews for about four minutes, then queues the next with the run's deadline (six hours
from its start) as another step of the same run (`workflow/runlog.enqueue_continuation`), so
Ops → Runs shows one run for the whole night with its live progress, open until the chain ends.
A run-now during a night's run merges into it rather than starting a second chain. A stretch
that would need more than two read windows is cut at a whole turn, and the rest becomes the
conversation's next stretch, read with this one's summary as context. A run stops when nothing
is left, at its deadline, when the box is held (an image render or a jmolt night; its next job waits in
the queue until the hold lifts), when the automation is switched off on Ops, or when the route
leaves the box, each checked before every model call, and a read cut short stores nothing. Like
any enabled nightly schedule, it keeps engine switches out of the window around its start
(`api/engine.py` quiet window). A conversation whose read fails is stored as an `error` row and retried no sooner than
twelve hours later, three attempts in all.

**Every caller is reviewed** (owner, 2026-12-16): jerv, curator, archivist, Coder, jmolt,
Minecraft_Dave, scheduled tasks, plan continuations, sub-agents (labeled as such) and the
note-ingest passes. A conversation that runs past one read (about 60k characters) is read in
windows on call boundaries, each window carrying the previous one's summary. GrowBot is not
in it: the creature's lane strips `tools` from its requests, so it makes no tool calls.

**Local only.** The `agent.tool_review` route follows `agent.turn` (hidden from the model
picker), and the pass refuses to run when it resolves to anything but `local`: the
conversations hold health, finance and location data, and a week of them must not go to a
cloud model. Every call also passes `local_only=True` to the router, which checks the route it
is about to send on (after admission, so an engine switch or a re-pointed `agent.turn` mid-run
cannot slip a window to a cloud fallback) and refuses rather than sends. A skipped run says so
in its run-log progress, and `GET /debug/tool-review` shows `local_model: null`.

## The report

The job that ends a run writes last week's report (Monday–Sunday, owner-local) if it is still
missing and the week has reviews, so the first run after Monday morning writes it. It is
delivered as a new chat titled "Tool-use review: …" (origin `tool_review`, never itself
reviewed). The web process notices the delivered report within two minutes and notifies the
owner's devices (`announce.py`, stamping `announced_at`), since only it holds the notification
feed. The chat is filed under the `teacher` persona, which holds no mail, knowledge-base or
write tools: replying in it puts the report, which quotes untrusted text, in front of a model
that cannot act on it. Run-now on the `tool_review_report` automation rewrites last week's
report and delivers it again. A token holder reads it with `GET /debug/tool-review/report`. It
holds:

- a headline, and a scorecard against last week (conversations, calls, failed calls, mistakes
  and mistakes per 100 calls, conversations with problems, reviews that failed);
- up to twelve patterns, costliest first, each with its count, personas, a likely cause, the
  **code it points at** (the tool's `.tool` sidecar and handler module) and up to three
  examples with the session id, turn, call, arguments and result;
- mistakes by category, by persona, the rule flags (with how many the model dismissed), the
  guardrail stops, and the conversations with problems by id.

## Privacy

The report is written to be pasted into a cloud model, so:

- **Firewalled conversations are never quoted.** A conversation counts as firewalled when its
  scopes, any step's domain-tagged source or tool in **any** of its turns
  (`agent/chat_shares.sensitivity_reasons`, the same whole-chat test sharing uses), an earlier
  review's finding, or the note it was reading is in health, finance or location. The test runs
  over the whole spawn family too (every ancestor and sub-agent session), since a sub-agent hands
  firewalled reads back to its parent as untagged prose. Its row keeps only the category, tool
  and position of each mistake, no title, summary, sentences or arguments, and the report counts
  it without quoting it; one firewalled stretch withholds the whole conversation's week.
- **A failed read rests 12 hours** before its retry, and a pass stops (spending no attempt) the
  moment the review task's route stops resolving to the box.
- **Every quoted line is PII-masked** (`scrub.py`), before it is clipped: email addresses, phone
  numbers, SSNs, card and account numbers, street addresses, coordinates, IP addresses, secrets
  (keys, tokens, passwords) and long opaque strings become placeholders, every link is cut to its
  host, and every name of a person the box knows (Person entities' names and aliases, and person
  subjects) is masked. Pattern masking is best effort: a name the graph has never seen passes
  through.
- **Model-written text is defanged**: every quoted or model-written field is one capped line
  with no backticks, so it cannot open a heading or close a code fence, and the report opens by
  telling its reader that everything in it is data, not instructions.
- The stored rows are owner-only, cascade with their chat, and never leave the box except as
  the masked report.

## Operating it (no terminal)

| Want | Do |
|---|---|
| Read the latest report | Open the "Tool-use review" chat, or `GET /api/debug/tool-review/report` |
| An older week | `GET /api/debug/tool-review/reports`, then `GET /report?week=<Monday>` |
| Turn it off or on, or change when it runs | Ops → Automations → "nightly_tool_review" |
| See whether it ran | Ops → Runs, or `GET /api/debug/tool-review` (`pending_conversations`, `local_model`) |
| Run it now | Run now on the automation, or `POST /api/debug/tool-review/run` (fires the same automation) |
| Rewrite last week's report | Run now on "tool_review_report", or `POST /api/debug/tool-review/report?week=<Monday>` |
