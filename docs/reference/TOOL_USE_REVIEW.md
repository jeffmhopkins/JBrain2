# Tool-use review — the nightly read of every agent conversation

> **Status:** Living · **Last verified:** 2026-12-16

A job on the box's own model that reads every agent conversation for tool-calling mistakes
(wrong tool, wrong arguments, failed calls retried blindly, loops, needless calls) and writes
a weekly report the owner hands to Claude, so the fixes land in the code: a tool's
description, its arguments schema, a persona prompt or a loop guard. It changes no behavior
itself (`ASSISTANT.md` rule 6): the report is for a person and the engineer they hand it to.

Code: `backend/src/jbrain/toolreview/`. Tables: `app.tool_reviews`, `app.tool_review_reports`
(migration 0317, owner-only). Routes: `/api/debug/tool-review/*` (`../runbooks/DEBUG_ACCESS.md`).

## What runs, and when

| Step | Where | What it does |
|---|---|---|
| Rule pass | `rules.py` | Exact, free facts from the stored steps: a call failed, a tool the model was never offered, a failed call retried with the same arguments, an exact repeat, three failures in a row, one tool 8+ times in a turn, a call over two minutes, a turn stopped on `max_steps` / `too_many_errors` / `budget`, a turn with calls and no answer. |
| Model read | `render.py`, `judge.py`, `prompts/tool_review_judge.prompt` | The whole conversation, clipped (arguments 400 chars, results 500, reasoning 1,200), with the rule flags printed beside their calls, plus the persona, the descriptions of the tools it used and the names of the others it was offered. The model confirms or dismisses each flag and finds what no rule sees (a call that worked but was the wrong tool, a result it ignored, a call it should have made). It replies in strict JSON with a fixed category list. |
| Store | `repo.py` | One `tool_reviews` row per stretch of a conversation (`from_seq`..`through_seq` of its turns), so later turns of a long chat are read on later nights and nothing is read twice. |
| Weekly report | `report.py`, `prompts/tool_review_writer.prompt` | The week's rows grouped by (category, tool), ranked by severity, with numbers against the week before. The model writes only the headline and a likely cause per pattern; every number and example is built in code, so a failed writer call still ships a report. |

The pass runs in the web process on its own loop (`nightly.py`), every night between **01:00
and 07:00 owner-local**, over turns written before today's midnight and within the last eight
days. It reads conversations oldest first, one at a time, saving each verdict as it lands, and
it stops when the night ends, when jmolt holds the box for its hour (the night hold), or when
the switch is turned off, checked before every model call, so a long conversation does not run
on past any of them (the stretch it was reading is left whole for another night). A
conversation whose read fails is stored as an `error` row and retried no sooner than twelve
hours later, three attempts in all. A single stretch is read for at most twelve windows (about
180k tokens); anything past that is skipped and the read says so.

**Every caller is reviewed** (owner, 2026-12-16): jerv, curator, archivist, Coder, jmolt,
Minecraft_Dave, scheduled tasks, plan continuations, sub-agents (labeled as such) and the
note-ingest passes. A conversation that runs past one read (about 60k characters) is read in
windows on call boundaries, each window carrying the previous one's summary. GrowBot is not
in it: the creature's lane strips `tools` from its requests, so it makes no tool calls.

**Local only.** The `agent.tool_review` route follows `agent.turn` (hidden from the model
picker), and the pass refuses to run when it resolves to anything but `local`: the
conversations hold health, finance and location data, and a week of them must not go to a
cloud model. Every call also passes `local_only=True` to the router, which checks the route it
is about to send on (after admission, so an engine switch or a re-pointed `agent.turn` mid-night
cannot slip a window to a cloud fallback) and refuses rather than sends. A skipped night says
why on `GET /debug/tool-review`.

## The report

Each Monday, once last week's conversations are all read (or once the night is over), the
report for Monday–Sunday is written and delivered as a new chat titled "Tool-use review: …"
(origin `tool_review`, never itself reviewed), with a notification. The chat is filed under the
`teacher` persona, which holds no mail, knowledge-base or write tools: replying in it puts the
report, which quotes untrusted text, in front of a model that cannot act on it. One report is
written per week however many callers ask at once. A token holder reads it
with `GET /debug/tool-review/report`. It holds:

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
| See whether it ran | `GET /api/debug/tool-review` (`last_pass`, `pending_conversations`, `local_model`) |
| Run it now | `POST /api/debug/tool-review/run` |
| Rewrite a week's report | `POST /api/debug/tool-review/report?week=<Monday>` |
| Turn the nightly pass off or on | `POST /api/debug/tool-review/enabled` `{"enabled": false}` |

The PWA has no switch for it yet; the debug routes are the operator surface.
