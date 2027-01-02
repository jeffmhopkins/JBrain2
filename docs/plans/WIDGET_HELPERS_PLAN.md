# Widget helpers: a widget with its own sub-agent that researches and builds for it

> **Status:** In progress · **Last verified:** 2027-01-02 · **Waves:** W1✅ W2✅ (W2a✅ W2b✅ W2c✅) W3✅ (W3a✅ W3b✅ W3c✅) W4✅ (W4a✅ W4b✅ W4c✅) W5◻️

The owner asked on 2026-12-30: "a widget might be able to include a sub agent task... so it can
research and do things for the widget", then for a dedicated agent to research "the best way to
bring this paradigm to life (dedicated sub agents), probably research, and builder and artifact
control", over several rounds. It came up when Dave, saving a morning stock widget, was refused
an address no search had produced and fell back to guessing at Google Finance's HTML class names.
This plan is four rounds of design (a draft, two red-team reviews, a revision); the owner ruled
on its six open questions the same day (section 9). Paths are under `backend/src/jbrain/`
unless they start with `docs/` or `frontend/`.

## What the owner gets

**Any widget can have a helper: a small sub-agent that works for that widget alone.**

The helper has two jobs:

- **It researches on the widget's own clock.** Weekdays at 7:00, it searches the web, reads what
  it finds, and hands the widget a small, typed result. An example is five headlines, each marked
  up, down or mixed, with where each came from. The widget's code draws that next to its live
  data, so the morning stock card, the library copy and the phone's home-screen widget all show
  7 AM research at 7 AM.
- **It builds and fixes on the owner's tap.** A heavy card is written by a builder in the owner's
  turn. A broken card shows **Ask Dave to fix it**, and one tap starts the fix with the owner
  there.

Every widget can also run on a standing schedule, helper or not: what the stock widget lacked.

The first wave fixes the trigger: Dave finds and tests a real JSON feed instead of scraping a
quote page. Everything is operable from the PWA. In everyday (`general`) chats the helper is a
real sub-agent that picks its own searches (owner, 2026-12-30); a health, finance or location
widget's helper runs only the searches the owner approved word for word.

## 1. The trigger, and the fix that comes first (W1, built)

Dave's stock widget was refused because its source's site had never appeared in the chat
(`agent/url_provenance.py`), so he regex-scraped Google Finance's HTML. `WidgetRunner.dry_run`
(`agent/widgettools.py`) refused to try an unapproved address, so he couldn't test a feed before
asking, and nothing told him to find the API behind the page. As built:

- **The save's try reads new addresses too.** `check_sources` has already admitted each address
  by the rule `web_fetch` applies to a URL the model wrote (site provenance, https, a public
  host; the loop's `position_gate` checks the call's arguments), and a host that answered 429
  this turn is left alone (`host_throttle`), so the try fetches nothing that turn couldn't fetch
  itself. If `web_fetch` ever gains a taint-time limit, the try must follow it. A new address's slots fill **only from the save's declared defaults**, never the
  owner's stored control values (a holding, a home station). A new address that fails to fetch
  fails the try: nothing is saved, nothing is asked, and Dave gets the error (and the turn counts
  as having read outside text, as any failed try does). A feed the owner already allowed that is
  down doesn't block the save, whether or not it adds an address. The code gets the same
  defaults its URLs were filled with.
- **Box facts, not prose.** The save's result tells Dave what each source answered (*quote.json
  answered 200 (JSON, 3 kB)*), and the ask card shows the same under each address (*Tried:
  answered 200, JSON, 3 kB*, `frontend/src/agent/WidgetApproval.tsx`). The type is one of a
  closed set of words (JSON, CSV, XML, HTML, text, other), never the server's header: a clean try
  marks no outside read, so free header text would be a stranger's words in the box's voice.
- **The prompt** (`widget.tool` v11): find the feed, not the page; web_search for the site's API
  or a free JSON feed, web_fetch it to see the body, never scrape HTML or class names.

Left out of W1 on purpose: a `web_fetch` `shape` mode (it already formats a JSON reply, and
`find`/`extract` reach any path in it), a "first returned by web_search" origin per site, and
stripping URLs from a widget's results before they count as provenance. The provenance gate is
site-level and stops regurgitated addresses, not an adversary (its docstring's accepted gaps:
`run_python` output already launders a host the same way), so none of the three closes a real
hole. Evals for "find a feed for …" ride with W2's eval pass.

## 2. Schedules: every widget can run every morning (W2)

A widget may have **one standing schedule**: daily, weekdays or weekly, at 1 to 4 local times,
using `tasks/schedule.py`'s `ScheduleSpec` and `next_run_after`.

- **The row (as built in W2a).** Columns of `chat_widgets` itself: `schedule` (JSONB, `{freq,
  times, days, tz}`, shape and size CHECKs), `next_run_at` and `schedule_failures`
  (`agent/widgetschedule.py`). The draft put it in `chat_reminders` as a new kind; on the
  widget's own row it needs no change to that table's kind and widget CHECKs, inherits the same
  `has_domain_scope` policy, and goes with the widget on delete. The watch lane's tick claims
  due schedules with the room its watches left, moving each `next_run_at` on from now in the
  claiming transaction (`WidgetRepo.claim_scheduled`), so a missed day is never run in turn. A
  run claimed more than 2 h after its slot is skipped, not run late. The zone is the owner's
  display zone when the schedule is set, stored with it, so 7:00 stays 7:00 across a clock
  change; a later change of the owner's zone does not move it (the list and card show the zone,
  and W2c's editor re-saves it in the current one). After downtime the latest slot already
  passed runs, so a 9:00 slot 30 minutes late is not lost behind a skipped 7:00. A schedule's
  alert is held only while the widget's watch is allowed and not paused. Three failed scheduled runs in a row push once in the box's words.
- **Who sets it.** `widget schedule` and `unschedule` in the owner's own clean turn (like
  `rename`: a page read this turn must not set how often the owner's feeds are fetched), or the
  owner's `PUT /api/agent/widgets/{id}/schedule` and `DELETE` (the app's editor lands in W2c).
  Only an approved widget is scheduled. The card and Tasks rows read it as `schedule` on the
  card's state.
- **The closing run** is the existing LLM-free widget run (approved literal sources, direct
  tier, offline code). A widget with no helper gets just that: no live-turn place, no tokens, not
  counted toward the helper limit. A widget with a helper researches first (§3).
- **After the closing run.** It renders if the card was viewed recently, and applies
  `alert_template` once: a push, never a wake. If the widget also has a watch, the watch owns the
  alerts, so one crossing pushes once.
- **The incident's widget** works every morning with W1's feed and a 7:00 schedule, no helper.
- **Every few hours, until a day (as built 2027-01-02).** The owner asked jerv for a snow widget
  "every 6 hours through Jan 12": a watch is minutes apart for 48 hours at most and a future task
  costs a jerv turn per run (10 runs), so jerv split it into four chat tasks and stacked refusal
  cards. A schedule now also takes `freq: hours` with `every` (1, 2, 3, 4, 6, 8 or 12, each
  dividing the day) and one start time, expanded to that day's times, and any freq may end on
  `until`, a local `YYYY-MM-DD` at most 366 days ahead; past its last day `next_run_at` is null
  and the row says so. After outside text `widget schedule` no longer refuses: it posts one
  `widget_schedule_ask` card with the schedule's words and an Allow that sends that stored
  schedule through the owner's `PUT`, so the owner's tap, not the page, sets it. The Tasks
  sheet's editor gains *Every few hours* (a spacing, a *Starting* time) and *Until*. A turn that
  hits one future-task limit again shows its refusal card once (`ToolContext.refusals_shown`).
  After a review of the owner's snow chat: a save says `{now}` is filled each run, a repeat or
  chain of future tasks that reruns a widget is refused and pointed at the widget schedule
  (`futuretasktools.widget_refresh`), and the tool text adds an alert only when the owner asks,
  at a threshold that matters to them.
- **Refresh reruns the helper (as built 2027-01-02).** The owner expected the card's refresh to
  research too. On a widget with a helper, the time chip and the sheet's Refresh now redraw from
  the sources at once, then start the helper as Update now does (its own run redraws the card
  when it ends); when the helper can't start, the card says *Research not rerun: …* in the box's
  words. While it researches the card offers **Watch it live**, the helper's chat, where its steps
  and thinking stream as the model writes them. jerv's `widget run` and a widget's own buttons
  stay sources-only. The Tasks row reads *No schedule · researches when you refresh*.

## 3. The helper's first job: research (W2 and W3)

**As built in W2b** (`agent/widgetresearch.py`, `agent/widgethelper.py`, the `widget_research` migration), where
it differs from the design below:

- **The snapshot lives on the row** (`chat_widgets.research_snapshot`, JSONB with a 128 kB
  CHECK), not in a blob: at most 10 rows of 12 short fields, under the widget's own firewall
  with no blob-ref plumbing. The fill's reasoning is kept there too, to be read after its run
  (dropped first if a snapshot would pass the CHECK). A changed block drops the old rows, and
  a run that outlived its block (changed or deleted mid-run) keeps nothing.
- **Taking turns with future tasks is a check on each side**, not a shared lane repo: the
  future-task lane's `also_busy` reads the helper runner's `running`, and the helper's `why_not`
  reads the lane's, the night hold, and the two free places. The lane reads as running from its
  last check through its claim's await, and the helper takes its flag with nothing awaited
  after its checks, so one unattended model run of either kind runs at a time.
- **It runs inside the widget's scheduled slot** in the watch lane, before the closing run. A
  helper that can't start then is skipped, and the closing run reads the last good snapshot,
  which `meta.json` marks stale. **Update now** is `POST /api/agent/widgets/{id}/research`, at
  most every 15 minutes and only once the widget is allowed, 409 with the box's fixed reason
  when it can't start. A running helper is a live turn with its task: Stop in its chat ends it.
- **10 steps and 6 minutes**, pinned on the helper's profile (`turn_steps`, a token bound),
  not left to the effort's guardrails.
- **The helper's chat** is made on the first run (`research_session_id`), is a child of the
  widget's chat with no memory, and is deleted with the widget. It keeps its last 14 runs'
  turns (`AgentTranscript.keep_last_runs`); the run log keeps every run.
- **`agent` mode in `general` chats only**: a block in a health, finance or location chat is
  refused until W3's `fixed` mode, so no searching model runs inside a firewall; the domain is
  checked again at every run. Brain chats (no web) get no helper. The brief and queries name no
  site, and a block with a hidden character (control, bidi, zero-width, tag) is refused. A
  re-save that names no `research` keeps the allowed block (never one only asked, even on a
  widget never allowed; an outside-text save keeps the asked one, so it asks the same);
  `research_off: true` removes it (asked like a source). The ask card names a helper set or
  removed on its own line whatever its headline.
- **What a page can put in front of the owner is narrowed**: strings are NFKC-folded with
  every spelling of a site, path or mail address dropped, and a helped widget's push slots
  take only numbers of at most 9 digits (no phone numbers), yes or no and the block's enum
  words. A helped widget can't go to the
  library until W3 carries its block on copies. The ask card shows the block word for word.

**As built in W2c** (`frontend/src/agent/WidgetHelperTab.tsx`, `WidgetCard.tsx`): the violet
chip in the card's bottom row reads *research 7:02 AM*, *research · stale*, or *Researching…*,
and a failed run's box words sit under the row. While the helper runs the card re-reads its
state on the card's existing run poll, a status and never model text; the run's own steps and
thinking stream only in the helper's chat, which **Watch it work** and each past run open (the
chip does not yet name the page being read). The sheet gains a Controls | Helper tab: the brief
and row shape, the schedule with its editor (also on the Controls tab, for any allowed widget),
the last result's rows and cited hosts as plain text, the next run, **Update now**, the past
runs (`GET /api/agent/widgets/{id}/research/runs`) and **Remove helper**
(`DELETE /api/agent/widgets/{id}/research`, the owner's own route, so it goes at once with its
chat). The ask card's helper block landed with W2b.

**As built in W3a** (`agent/widgetgather.py`): `fixed` mode is the default and the only mode in
a health, finance or location chat, and an opt-in for an everyday one; a fixed block needs 1 to 3
queries. Each run the box news-searches every query word for word (the web when the day's news is
empty), takes the top 3 https hits per query once each, and opens them to text within 40k
characters; no model chooses a query or a page. The run is recorded in the helper's chat like an
`agent` run (its `web_fetch` steps are the record of its reach), and a firewalled widget's fill is
`local_only`. The ask card says *No model picks a search* and *These searches leave the box, word
for word*. A firewalled widget's helper is always asked on the card, even from the owner's own
clean turn, and its helper chat is remade when the widget's chat is re-scoped. The queries reach
the box's search engines (SearXNG, and its hosted fallbacks when it comes back thin) and nothing
else. A block's literal `pages` are not built yet. Both modes read a run's reach from each web
step's `web_sources`.

Order: W2 builds schedules and `agent` mode for `general` widgets (the owner's default); W3
adds `fixed` mode, which is what health, finance and location widgets get, and the copies.

### 3.1 The declaration

There is one optional `research` block per widget. It is approved with the widget, on the same
card and under the same `ask_digest`:

```json
{"name": "outlook.json", "mode": "fixed",
 "queries": ["NVDA analyst consensus today", "NVDA premarket news"], "pages": [],
 "brief": "Per story: a headline under 100 chars, and whether it reads up, down or mixed.",
 "fields": [{"key": "headline", "type": "string", "max": 100},
            {"key": "stance", "type": "enum", "values": ["up", "down", "mixed"]}],
 "rows": 5, "max_age_h": 24}
```

It runs on the widget's schedule (§2).

- **`mode`** is `agent` by default in a `general` chat and always `fixed` elsewhere (section 3.2).
  The example is a `fixed` block; an `agent` block's `queries` are starting points the
  sub-agent may go past.
- **In `fixed` mode, `queries` and `pages` are the only text that leaves the box:** up to 3
  queries of 120
  characters and 3 URLs gated like `sources`, all **literal** (no slots, so a ticker control
  doesn't change what is researched), all through `position_gate`.
- **`brief`** is up to 400 characters and tells the reader what to pull out.
- **`fields`** is a flat list of up to 12 fields. Each is a `string` (`max` 300 or less), a
  `number`, an `integer`, a `boolean`, or an `enum` of up to 12 values. **`rows`** is 1 to 10.
  *As built since 2027-01-02:* a `text` field is a write-up of up to 4,000 characters (default
  2,000, two at most a block, rows times their `max` at most 24,000), cleaned like a string line
  by line so its paragraphs survive, and never push-safe; `rows` is 1 to 25; a block with a text
  field fills with 12,000 output tokens instead of 4,000 (owner: "a 300 character widget helper is almost
  useless").

### 3.2 Two ways to gather

- **`agent`** (W2, `general` widgets, **the default there**, owner 2026-12-30) is the real
  sub-agent, below.
- **`fixed`** (W3, every domain, and opt-in for a `general` widget) is `daily_briefing`'s
  gather: the box runs `news` and
  `web_search` on each literal query and fetches the top 3 hits plus the `pages`, about 40k
  characters. No model chooses a query or a URL.
- **The sub-agent** (`agent` mode) is `replace(agent_for("research"),
  tools={web_search, web_fetch, news, current_time}, extra_tools=frozenset())`, built like
  `watch_wake_profile` (`agent/agents.py:1445`), at most 12 steps and 6 minutes. Its only input is
  the approved block in a short versioned `.prompt` frame: no pad, files, control values,
  transcript, memory or location. `research` is already storable, so no persona CHECK changes.

Both modes run in **one child session per widget** (*stock-prices' helper*, `parent_session_id`
the widget's chat), each run a new run in it, trimmed to the last 14 and deleted with the widget
(children never lapse on their own, `agent/session.py:296`). The run is kind `agent` with a new
`pipeline` argument on `runlog.start` (`widget-research:<slug>`), so the stranded-run reaper
covers it (`agent/runlog.py:226`).

### 3.3 The fill

One tool-less `router.complete(json_schema=…)` call over the brief and the fenced, numbered
pages. The prose lives in `widget.research_fill.prompt`; the box compiles the schema per widget at
call time (as `wiki/lint.py:752` does): `{"items": [{…fields, "src": integer}], "note":
string|null}`, every property `required` and `additionalProperties` false (absent means
nullable), since the local engine refuses anything else (`llm/promptfile.py:125`). `max`, `rows`
and enum sizes are checked after the call.

The box validates types, lengths and counts; NFC-normalizes strings and strips control, bidi and
zero-width characters and every URL; and requires every `src` to index a page this run gathered,
writing the cited hosts itself. A miss gets one repair call, then the old snapshot stays.

The fill runs under `SlotRole.SCHEDULED`, whose route the owner already picks in Settings; a
domain widget's fill is `local_only`. On a local engine that can't batch a second stream, a run
waits until no owner turn has run for 2 minutes.

### 3.4 Where research runs: the future-task lane, given a second job kind

Research runs one at a time on the box, **shared with future tasks**. It needs 2 free places
under the live-turn cap, holds one while it runs, and pauses for the night hold, all as
`FutureTaskLane` does. But the lane is built for jerv turns only, so W2 does real work there:

- **The repo learns kinds.** `agent/futuretasktools.py` hard-codes `kind == 'task'` in
  `_waiting`, `_running`, `finish`, `retry` and `orphans`; they take a `kinds` argument.
  `_running` and the box lock cover both kinds, so "one at a time" is real, and the restart sweep
  closes an unfinished research claim as *restarted*.
- **`tick` dispatches by kind**, oldest due first. Coalescing (two in one chat within 30 minutes
  as one turn) is for tasks only. A research row runs its own function, never enters a jerv
  brief, and pings nothing when missed.
- **The live turn is the child session's**, never the widget's chat, or the owner would get "a
  turn is already running" in his own chat (`api/agent.py:1672`). The busy-chat skip doesn't
  apply, and the closing run takes the widget's own one-run hold.
- **Plain schedules** need no model, so the same tick runs them without taking a place.

**Update now** on the chip is the owner's act, like a Task's *Run now*: at most every 15 minutes.

### 3.5 Bounds, stated aloud

The books are the bound, as the owner chose for future tasks (no daily cap): **at most 8
widgets with a helper, each researching at most 4 times a day**, a worst case of 32 runs a day,
one at a time. A `fixed` run is one fill plus at most one repair; `agent` adds at most 12 steps.
The count is box-wide through `owner_wide`; a 9th is refused at save (*8 of 8 widget helpers
set*).

### 3.6 Where the result goes

- **The snapshot** is a blob registered in `blob_refs`. The widget's `research_snapshot` holds
  its sha, `produced_at`, the cited hosts, the run id and the last error kind. It is written in
  one UPDATE after the blob put, so a crash keeps the old snapshot.
- **The widget's code** reads `artifacts/outlook.json` like any fetched body. `meta.json` gains
  `research_at`, `stale` and `research_missing`, and the code decides what to draw. Runs stay
  deterministic and LLM-free: the helper fills the tank, and the run reads it.
- **The library and the phone (W3).** The pointer is copied, with a **library-owned blob ref**,
  to every item saved from the widget (`source_widget_id`), under the widget's domain so RLS
  refuses a cross-domain copy. `library.refresh`, which the phone's redraw calls
  (`api/phone_widgets.py:128`), hands it to the code: the phone at 7 AM shows 7 AM research. A
  widget added *from* the library reads the item's snapshot and books no research; if the source
  chat is deleted, the item shows *research stopped*.
- **Share pages: research shown, labeled (owner, 2026-12-30).** A share page today serves the
  library item's one stored picture, redrawn by the same `refresh` the phone uses
  (`agent/widget_shares.py`, `agent/widgetlibrary.py`). W3 gives a shared item with a helper its
  own share picture: the same code run, with `meta.json`'s `share: true`, so the code draws the
  research beside a fixed label (*research · reuters.com · 7:02 AM*, written by the box from the
  snapshot's cited hosts and time, never by the model). A visitor's open still never starts a
  model run: it redraws from the stored snapshot, at most every 2 minutes as today. Only a
  `general` item is shareable, as today, so a firewalled widget's research never reaches a link.

**As built in W3b** (migration `0435_library_research`): a library item keeps the block and the
snapshot on its own row (`research`, `research_snapshot`), not a blob ref, matching the widget's
row. `record_research` updates every item saved from that widget in the same transaction, under
the chat's context, and only while the item carries the widget's current block, so a copy saved
before a block change keeps its last result. A widget added from the library keeps no block of its
own: each run reads its item's research (`WidgetRepo.library_research`), so it books no research
and isn't counted among the 8; its push words still follow the item's block's rule. Once the
source widget is gone, or its helper is removed or changed, the copy's result is marked `stopped`
(a run under the same block again feeds it live), and `meta.json` says `research_stopped`. Copies
never keep the fill's reasoning or the run's error. A share page shows the library's one picture with the box's
label beside it (*Research · nasa.gov · Dec 30, 7:02 AM*, from the snapshot's hosts and time),
not a second `share: true` picture. The library page shows the same label, and the save card
lists the helper's newest result as going with the copy.

## 4. The helper's second job: building and fixing (W4)

### 4.1 Building, in the owner's turn

For a heavy card (a map, a big SVG), jerv may hand the code to the existing `BUILDER` crew role
(`agent/crewroles.py`, `BUILDER_TOOLS`).

- The builder writes `desk/widget-<name>.json` (name, title, sources, research, code, controls),
  testing the code offline in `run_python`. Its report lists every source URL, so the report is
  provenance for jerv's save.
- **jerv saves** with `widget save from="desk:widget-<name>.json"`, tried and approved as today;
  the draft is then deleted so no `pad: true` run loads it. `widget` stays in `NEVER_CREW_TOOLS`
  (`agent/crewroles.py:46`).
- Crew children have an empty read scope (`agent/spawn.py:17`): web, nothing private. In a
  non-`general` chat, jerv builds it himself.

**As built in W4b:** `widget save` takes `from: "desk:widget-<name>.json"`
(`WidgetRunner.desk_draft`). The draft's `name`, `title`, `sources`, `research`, `code`,
`controls`, `width` and `theme` are the save's; a field given both there and in the call is
refused, and anything else in the draft is ignored. The file must be `widget-<name>.json` for the
widget it drafts. Reading it marks the turn as having read outside text (`desk`), so the save goes
as one after outside text: a new widget or new sources ask on the card, even in the owner's turn,
and a code-only change saves with Undo (a watched widget's asks). The draft is deleted once the
save is saved or asked. A health, finance or location chat refuses a draft.
`widget.tool` v18 tells jerv how to brief the builder.

### 4.2 Fixing, only when the owner asks

**There is no automatic repair.** A feed's failure is chosen by whoever runs the feed. Starting a
web-holding job on it would let third-party content start a background job with a channel out,
which ASSISTANT.md invariant 10 forbids.

- A failed card shows **Ask Dave to fix it**. The tap starts an owner turn through the existing
  `card_answer` path, with a box-written line: *Fix widget stock-prices: its source quote.json
  answered 404* (the slug and the `watchlane.error_words` kind, no feed text). jerv works with
  the owner present, using W1's tools, a research helper or a builder.
- A code-only fix to an unwatched widget in that turn saves at once after a clean try, with
  *Dave changed the code · Undo* (owner, 2026-12-30). A new
  address or query still asks, with box facts; a watched widget's code change still asks.
- **Undo** restores the `previous` column in one tap.

**As built in W4a** (migration `0437_widget_previous`): the fix tap is the `widget_fix` card
answer. The box reads the widget's last error under its chat's context and writes *Fix the
widget stock-prices: source quote.json answered 404* (`api/agent.py` `_fix_why`), and the turn is
the owner's own with no bubble. Every code-only save (the branch that already saved at once,
since the code never changes what leaves the box) keeps `previous = {code, code_sha, at}`; the card
shows *Dave changed the code · Undo* while the current code still hashes to `code_sha`, and
`POST /api/agent/widgets/{id}/undo` puts the old code back once and the app runs it again. New
sources, an Allow or an outright re-save clear it. The restored code keeps its alert hold and whether the owner's turn
wrote it, and Undo is refused while a watch is open, since a watch's code decides its pushes.

### 4.3 Artifact control: the builder makes and updates the widget's artifacts

The owner's meaning (2026-12-30): a helper that makes or updates **canvas scenes and
Artifacts-panel items** for the widget. It is the builder's third job, always inside the owner's
turn, never a background agent:

- **What it makes.** A canvas scene drawn from the widget's latest values (a bigger map, a
  week's chart), a kept file (a CSV of the research rows), or an updated label on the widget's
  Artifacts-panel item. It reads the widget's last result and snapshot from the desk, which jerv
  puts there; it never reads the pad or the chat's files.
- **How it lands.** The builder writes to the desk; jerv places it with the tools that already
  own each kind (`canvas`, `save_file`, `artifact_labels`), so every existing rule (scene ids,
  the Artifacts tab's items, a firewalled chat's domain) holds unchanged. A canvas scene made
  this way names its widget, so the widget's card can offer *Open the big view*.
- **What it never does.** Rewrite a widget's sources or code (that is the save, which only jerv
  makes), touch another chat's artifacts, or run on the clock. Data still flows to the library
  and phone copies on its own (section 3.6), since that needs no agent.

**As built in W4c:** `widget desk` puts the widget's latest values on the desk as
`desk/latest-<name>.json` (its title, last good result and time, and the research snapshot
without the helper's reasoning or error), and marks the turn as having read outside text. Only
an everyday chat's widget goes there. The builder reads that, writes markup or a file to the desk,
and jerv places it: `canvas` takes `widget: "<name>"`, and a shown figure that names a widget in
this chat sets `chat_widgets.big_view_id` (migration 0440) to its chat image, so the card's
*Open the big view* opens the newest one in the image viewer. Files go through `save_file` as
before. `canvas.tool` v19 and `widget.tool` v19 say how.

## 5. Security and privacy

**Invariant 10 holds unchanged.**

Research starts from the clock under an owner-approved block, as `daily_briefing` does; nothing a
run reads can start, reshape or rebook a job. Repair starts only from his tap. A snapshot's only
channels are offline code, a picture, and a push limited to numbers and enums.

Enforced by which tools are bound, and pinned by exact-set tests: whoever can choose a URL or
query reads nothing private (the `agent` helper, the builder, any research helper); whoever reads
private data has no network (the widget's offline code); in `fixed` mode nothing a model chose
leaves the box; model output is never provenance (URLs stripped, a snapshot reaching jerv fenced
and marking outside text read); changers write drafts, only jerv saves, and only the owner's
clean turn or tap widens egress (a new address, query or page, or `agent` mode).

**Push words.** In a widget with a helper, an `alert_template` slot holds only a number, a
boolean or one of the block's enum values; otherwise the box's plain line goes (*stock-prices
crossed its alert line*), so a page's headline never reaches the lock screen in Dave's voice.
Research never wakes Dave.

**Health, finance and location widgets:** `agent` mode is refused, since model-written
queries leave the box whatever the route. `fixed`
is allowed, and the card says *These searches leave the box: "…"* word for word, invariant 9's
exact-payload standard. The fill is `local_only`; the row, child session and snapshot carry the
domain stamp.

**Prompt injection.** In `fixed` mode a page can at worst put false text in the snapshot, bounded
by the schema, cited to gathered pages, URL-free, and labeled *research · reuters.com · 7:02 AM*.
In `agent` mode it can also steer what the helper reads, but the helper holds nothing private.

## 6. What the owner sees

- **The helper chip** sits in card B's bottom row: *research 7:02 AM*, turning amber and *stale*
  past `max_age_h`.
  - While a run works it reads *Researching · reading reuters.com*, built from the child
    session's tool events on its held-open `/chat/runs/{id}/stream` (the run bus's `run_started`
    carries the child id). A status, never polled.
  - A tap offers **Update now** and **Watch it work**, which opens the child session as
    `HelperLanes.tsx` opens a helper; `agent` mode's thinking and steps stream there as deltas.
- **The approval card** has one block: *Every weekday at 7:00 · searches the web for: "NVDA
  analyst consensus today", "NVDA premarket news" · returns 5 × headline, stance*. In `agent` mode
  it adds *Dave's helper may choose its own searches*. It is one card per widget.
- **Failures** are in box words: *Research didn't finish (no pages found). Showing yesterday's,
  7:02 AM.* *Details* gives the kind and step count, never page text.
- **The Controls sheet** gains a *Schedule* line and a **Helper** section: the brief, fields, last
  and next run, Pause and Delete.
- **The Tasks page** (W3) lists schedules and helpers under their chat. It shows *N of 8* and has
  *Pause all helpers*. *As built in W3c:* a *Widgets* chip beside *Watching*
  (`tasks/WidgetTasks.tsx`, `GET /api/agent/widget-tasks`), one row per widget with its
  picture, when it runs, its helper chip and a failed run's line; a tap opens its chat. *Pause
  all helpers* is one box setting (`widget_helpers_paused`, `POST
  /api/agent/widget-tasks/helpers/{pause,resume}`), read in the helper's `why_not`, so no
  helper starts, on a schedule or from *Update now*, while the widgets keep running on their last
  result. `GET /api/debug/widgets` reports it as `helpers_paused`.
- **Debug.** Each `GET /api/debug/widgets` item gains `schedule` and `research` blocks (state,
  why it waits, next due, last run, cited hosts, schema misses, route), documented in
  `docs/runbooks/DEBUG_ACCESS.md`. Nothing needs a shell.

**Streaming (rule 14).** The fill can't stream (`converse_stream` takes no schema), and nothing
pretends it does: the screen shows the status *Writing the result*, the result arrives as data
drawn into a picture, and any reasoning a route returns on the fill is kept with the run and
shown only after it ends, in the helper session (never as if live). Every model
word shown while written is the `agent` loop's own deltas.

## 7. Data model: one migration (W2)

- **`chat_widgets`:** `research`, `proposed_research`, `research_snapshot` and `previous` (for
  Undo), JSONB with shape and size CHECKs. (`schedule`, `next_run_at` and `schedule_failures`
  landed in W2a's own migration, and a schedule is set outright in a clean owner turn, so there
  is no `proposed_schedule`.)
- **`widget_library_items`:** `research` (block plus snapshot pointer), used from W3 but landed
  now so the plan has one migration.
- **`chat_reminders`:** a `child_session_id` column for the research run's claim. (No
  `schedule` kind: W2a keeps schedules on the widget's row.)
- No table, `runs` kind or persona CHECK. It merges through `premerge-migrations.py --merge`. The
  existing chat_widgets, widget-library, chat_reminders and agent_sessions RLS suites gain
  cross-domain cases for each new column, the `schedule` kind, the child session and the fan-out.

## 8. Waves (each one PR)

- **W1, the incident fix (built, no migration):** section 1.
- **W2, schedules and the sub-agent helper in the chat**, landing as three PRs: **W2a,
  schedules** (built: section 2, its own small migration, no model), **W2b, the research
  helper** (section 3 with `agent` mode, its migration), and **W2c, the app** (the chip, the
  ask block, the Helper tab, the schedule editor). Splitting it keeps each PR reviewable; it
  means two migrations for W2 rather than section 7's one.
  - **Mocks first** (`docs/mocks/widget-helpers/`, three layouts each, drawn 2026-12-30). The
    owner picked A for all three: a violet chip in the card's bottom row, today's ask card plus
    a helper block, and a Helper tab beside Controls in the sheet.
  - **Watch it live, review it after** (owner, 2026-12-30): *Watch it work* opens the run in the
    widget's helper session with its steps and thinking streaming as deltas, and every run stays
    there (the last 14), so a finished run's steps and reasoning can be read later; the Helper
    tab lists past runs, each opening its own. The fill's reasoning is kept with its run and
    shown after it ends, never replayed as if live.
  - Then section 2, sections 3.1 to 3.6 in the chat with `agent` mode, and the debug blocks.
  - **Tests:** research never coalesces with a task; one-at-a-time holds across kinds; the owner
    can post in the chat during a run; the restart sweep closes a research claim; an ungathered
    citation is refused and URLs stripped; push slots take only numbers and enums; a watched
    widget alerts once; the 8 count box-wide; fill reasoning shows only after its run; the exact `agent`
    tool set; `agent` refused off `general`; the child gets no pad, files or memory.
  - **Evals:** the fill makes no claim its cited page lacks; an injected page can't add a
    citation; "find a feed for …".
  - **Review:** plus a security-only reviewer.
- **W3, `fixed` mode, the copies and share pages (no migration):** `fixed` gather (health,
  finance and location widgets), the library and phone fan-out, the labeled share picture, the
  Tasks page. Tests: cross-domain fan-out refused by RLS; the phone redraw reads the snapshot; a
  visitor never starts a model run; a share picture's label is the box's words.
- **W4, building, fixing and artifact control (no migration):** section 4.
- **W5, measure:** a week of the stock widget (tokens per run by mode, lane waits, the owner's
  first-token delay with a run going).

## 9. Owner decisions (2026-12-30)

| # | Question | Ruling |
|---|---|---|
| 1 | What "artifact control" means | The builder makes and updates canvas scenes and Artifacts-panel items for the widget, in the owner's turn (section 4.3). |
| 2 | Code-only fix after *Ask Dave to fix it* | Saves at once after a clean try, with Undo. New addresses and watched widgets still ask. |
| 3 | Share links on a widget with a helper | Yes, with the research labeled by the box (section 3.6). |
| 4 | Who picks the searches in a `general` chat | The full sub-agent, by default. Firewalled widgets keep approved searches only. |
| 5 | Bounds | 8 widgets with a helper box-wide, 4 research runs a day each, 12 steps a sub-agent run. |
| 6 | Automatic repair | No: a broken feed waits for the owner's tap. Invariant 10 stands. |

## How the rounds changed it

The rounds' files are kept in the project's shared folder (`widget-helpers/rounds/`), not in the
repo.


- **Round 1** drafted four new agent kinds, a fifth lane, three migrations and automatic repair,
  with the owner's idea in wave 4 of 6.
- **Round 2** red-teamed it: automatic repair broke invariant 10, research never reached the
  phone, the caps contradicted the no-daily-cap rule, and a caption "stream" couldn't exist.
- **Round 3** put research first, reused the `research` persona, the builder and the future-task
  lane, made repair owner-tapped, and cut to one migration.
- **Round 4** found three reuse claims that were wording: the lane can't take a second kind
  without real work, the share page can't drop research while sharing the phone's picture, and
  the stock widget still couldn't run every morning. It also limited push words to numbers and
  enums, kept the owner's chat unlocked during runs, split W2, and made the roles one helper.
