# Future tasks: a chat schedules work for later

> **Status:** In progress · **Last verified:** 2026-12-27 · **Waves:** F0✅ F1✅ F2✅ F3✅ F4✅ F5◻️

The owner asked on 2026-12-22 for "a scheduled task for future things, kind of like a reminder
but in the future". Today's Tasks are standing jobs with their own prompt that run on a
schedule. A future task is different: a chat books itself to pick something up later, once or
a few times, and do work when it comes due. The owner set three conditions. It must not turn into "a
bajillion things always requesting turns". Every chat with a future task must show up on the
Tasks page, behind a toggle in the chat's Settings tab. And everything is mocked and decided
before any build starts.

This doc is the plan and the decisions. The owner ruled on all of them on 2026-12-22
(section 10), so the decisions are locked. The mocks are `../mocks/future-tasks/`, drawn to
those rulings. F1 (the model and the tool), F2 (the lane that runs them), F3 (the chat's
cards and its Settings section) and F4 (the Tasks page) are built (section 9); the on-box
sign-off is next. Paths are relative to `docs/`.

## 1. What exists today

Three things already put work on the clock. A future task has to fit beside them, not become
a fourth scheduler.

### Standing Tasks

`backend/src/jbrain/tasks/` with `models/tasks.py` (`tasks`, `task_runs`, `task_groups`).

- The owner writes a prompt, picks an agent, and a schedule kind from `schedule.py`:
  `on_demand`, `once`, `repeat` (daily, weekdays, weekly) or `on_command` (a radio packet).
- `scheduler.py` ticks every 60 s, claims due tasks and runs each through `runner.py`.
- Every run opens a **new chat** (`TASK_ORIGIN`) and records a `task_runs` row. The result band
  on the card opens it.
- `allowances.py` (#2576, #2591): per-task *Without asking* (cast to picked TVs, search past
  chats) and tool groups. One group is `reminders`, so a task's run can already be denied the
  reminder tool.
- Runs are headless. They do not register in `live_turns`, so the box's turn cap does not
  count them (`api/agent.py` `_MAX_CONCURRENT_TURNS = 4`).
- jerv cannot create a Task. Only the owner can, on the Tasks page.
- The page is `frontend/src/screens/TasksScreen.tsx`: group chips (DESIGN.md "Tasks: grouping"),
  cards with a result band ("Tasks: the result band"), and the Edit task page as summary rows
  ("Tasks: the Edit task page").

### Chat reminders and timers (one thing in the code)

`backend/src/jbrain/agent/remindertools.py`, `agent/reminder_turns.py`, table
`chat_reminders` (migrations 0329, 0336).

- jerv's `reminder` tool sets one in the chat it runs in: `message`, `fire_at`, and an optional
  `prompt` of up to 2000 characters, jerv's note to itself.
- `ReminderRunner.tick` runs every 10 s. When one is due it pings the phone, then starts a
  **turn in the same chat** as soon as that chat has no turn running. **It does this even with
  no prompt** ("tell the owner it went off"). So every timer already costs one model turn.
- The turn runs on a short brief, not the replayed chat (`reminder_conversation`): the clock,
  the chat's recent work as data, and the note framed as jerv's own words.
- It uses `LoopTurnExecutor`, whose default slot role is `SCHEDULED`.
- Limits today: 30 days ahead (`MAX_AHEAD`), 20 waiting per chat, 24 one-off turns per chat per
  day, a chain depth of 3, repeats only from the owner's own turn (`owner_turn`), 15 min to a
  day apart, at most 24 occurrences and 3 series per chat.
- A due reminder waits while its chat is busy or the box is at its cap of 4 live turns, and
  while jmolt's night hold is set. There is no box-wide cap on how many exist, no quiet hours,
  no expiry for a held one, and no retry for a turn that failed after it started.
- The UI: the reminder strip and its tucked clock ring in the chat (`ReminderStrip.tsx`,
  `ReminderEditSheet.tsx`), the *Reminder went off* divider, and the Chats row timer chip
  (`TimerChip.tsx`). Nothing shows on the Tasks page.
- RLS: `has_domain_scope(domain_code)`, the artifact firewall. Tested in
  `backend/tests/integration/test_chat_reminders_rls.py`.

### Plan continuations

`agent/continuation.py` keeps an approved plan moving, a capped turn every 60 s. It is not a
schedule and is out of scope here. It shares the same live-turn cap and night hold.

### The chat's Settings tab

`frontend/src/agent/ChatPanel.tsx` (#2588; long-press a conversation tab opens it). Sections:
the chat's facts and public link, model and reasoning, *Search*, *Keep this chat*, *Memory*,
then archive and delete. Per-chat policy columns on `agent_sessions` (`past_chats_never`,
`retention_days`, `retention_action`) save through one `setPolicy` call.

## 2. The concept

A **future task** is a piece of work that a chat books for a later time. When it comes due,
jerv takes one turn in that chat on the note it left itself, does the work, and replies. The
phone hears about it when the work is done. It runs once, or repeats a few times on a cadence
(at most 10 runs, section 5).

| | Reminder or timer | Future task | Standing Task |
|---|---|---|---|
| What it is for | Tell the owner something at a time | Do something at a time | Do the same thing on a cadence |
| Who makes it | jerv, any turn | jerv, in the owner's turn; else it asks | The owner, on Tasks |
| Where it runs | The chat that set it | The chat that set it | A new chat each run |
| Phone ping | When it goes off | When the work is done | If the task says so |
| How far ahead | 15 s to 30 days | 15 min to 1 year | Any |
| Repeats | Yes, owner-turn only, bounded | Yes, at most 10 runs, 1 h to 90 days apart | Yes |
| Seen where | The chat's strip, the Chats chip | The chat's Settings tab, Tasks › Upcoming | Tasks |
| Counts against | Per-chat caps | Per-chat and box-wide caps | Its schedule |

The line between a reminder and a future task is the ping. A reminder's ping is the point,
and its turn is a short follow-up. A future task's turn is the point, and the ping carries its
result. If the owner wants both, jerv sets both.

A reminder with a long prompt already behaves like a future task. After this ships, the
`reminder` tool's description tells jerv to use a future task for work more than an hour out,
and the tool refuses a prompt longer than a line for anything past a day. That keeps the
reminder strip a strip of timers, and keeps work where the budget and the Tasks page can see
it.

## 3. Data model sketch

No new table. A future task is a `chat_reminders` row with `kind = 'task'`. It reuses the
claim-once stamps, the per-chat lock, the session cascade, the retention hold, the domain
stamp and its RLS policy, and the runner's busy and cap checks.

New columns on `app.chat_reminders` (one migration):

- `kind text NOT NULL DEFAULT 'reminder' CHECK (kind IN ('reminder','task'))`
- `title text` (at most 80 characters; required for a task). `message` stays the ping words.
- `set_by text NOT NULL DEFAULT 'turn' CHECK (set_by IN ('owner_turn','turn','owner_ui'))`
- `proposed_at timestamptz`, `approved_at timestamptz`: an asks-first task is a row with
  `proposed_at` set and `approved_at` null. The runner never claims one. Unanswered at
  `fire_at`, it is canceled.
- `late_until timestamptz`: the last moment it may still start. Default `fire_at + 6 h`; for a
  repeat, never past the next run's time.
- `attempts smallint NOT NULL DEFAULT 0`, `last_error text`
- `finished_at timestamptz`, `run_id uuid` (the run-log row), `outcome text CHECK (outcome IN
  ('done','failed','missed','skipped'))`
- `notify_done boolean NOT NULL DEFAULT true`
- An index for the budget reads: `(kind, fire_at) WHERE fired_at IS NULL AND canceled_at IS NULL`.

**Repeats need no new columns.** A repeating future task is a series exactly as a repeating
reminder is (migration 0336): one row per run sharing `series_id`, run `repeat_index` of
`repeat_count`, `repeat_every_minutes` apart, counted from `repeat_anchor`. Only the next run
is ever open. The run after one opens when that run is claimed or marked missed
(`next_occurrence`, which skips slots that already passed, so a late run never fires the rest
in a row). Cancelling the open row ends the series. The unique `(series_id, repeat_index)` index
keeps the insert idempotent. `_open_series` and `MAX_SERIES_PER_CHAT` gain a `kind` filter, so a
chat's three repeating reminders and its three future tasks are counted apart.

**Every existing reminder query gains `kind = 'reminder'`.** Sharing the table means a task row
would otherwise be picked up by paths built for pings: `claim_notify` (which pings at the due
time, cancels older open runs of a series during a hold, and opens the next run), `due_turns`
(which would claim an unapproved proposal), `turns_since`, the `MAX_PENDING_PER_CHAT` count, and
the `reminder` tool's list and cancel. F1 adds the filter to each one, with a test per query
that a task row is invisible to it. Tasks get their own claim path in the lane, which never
pings at due time; the only ping is the done ping.

New columns on `app.agent_sessions`:

- `future_tasks_policy text NOT NULL DEFAULT 'yes' CHECK (... IN ('ask','yes','never'))`
- `future_tasks_listed boolean NOT NULL DEFAULT true`

No new owner setting. The caps are constants in `remindertools.py`, as today's are, so a
change is a reviewed PR rather than a slider.

**RLS.** The rows keep the `has_domain_scope(domain_code)` policy. The new Tasks route reads
under the owner's own context, which holds every scope, so a health chat's future task shows
there with its rose domain chip. Any narrower context sees none of it, and a non-owner
principal sees nothing. The new `agent_sessions` columns ride that table's existing policy.

## 4. Who can schedule

- **The owner's own /chat turn** (`owner_turn` is set): jerv schedules it at once, if the chat's
  policy is *Yes*. The tool result is a receipt card with *Edit* and *Cancel* (mock E).
  `owner_turn` follows `owner_spoke`, so a turn the debug console sent, or any turn in a debug
  chat, is not the owner's. And once the turn has run any tool that returns outside text (a
  fetch, a search, mail, a note, a file, another chat, a helper's report: anything not in the
  loop's `INSIDE_TOOLS`, `ToolContext.read_outside`), a booking in it only proposes, so a page
  read in the owner's own turn cannot book an unwatched turn either. The same holds for outside
  text it brings in: a turn whose message carries attachments, or whose last three earlier
  turns (`loop.SEED_TURNS`) called a tool that hands back raw text an outsider could write
  (`loop.OUTSIDE_TEXT_TOOLS`: the web, mail, notes and files, chat search, research and
  helpers' reports), starts marked (`loop.outside_seed`), and proposes instead of scheduling.
  An older read has been answered over, and the weather, the location or a painted picture
  was never anyone's words, so neither marks it. With only the client's text history the calls
  can't be seen, so any answer in those three turns counts. The ask names where the outside
  text came from (this turn's call, earlier in the chat, an attached file).
- **Any other turn** (a reminder's or future task's own turn, a plan step, a Task run, a relay
  from another chat): jerv can only propose. The row is written with `proposed_at`, and the
  card asks (mock F). A turn that read a hostile page cannot quietly book more unwatched turns.
  This is the same line `owner_turn` already draws for repeating reminders.
- **Repeats follow the same rule.** The owner's own turn starts a repeat at once; any other turn
  proposes it, and the ask card shows the cadence and the run count.
- **Policy *Ask first***: even the owner's turn proposes.
- **Policy *Never***: the tool is not offered in that chat's turns at all.
- **The owner on the Tasks page**: the detail sheet edits and cancels. Making a new one from
  Tasks is not in this plan. A new one-off from Tasks is a standing Task with kind `once`,
  which exists.
- **Agents**: jerv only, like `reminder`. Curator, teacher, archivist and jmolt observer do not
  get the tool. A Task run can be denied it by switching off the existing `reminders` tool group.

## 5. The turn budget

The design goal is a ceiling the owner can say out loud: **at most 50 future tasks on the books,
each at most 10 runs, run one at a time, never ahead of the owner.** There is no daily cap
(owner, 2026-12-22). So the queue below and the 50 cap are the only bounds on turns.

### Limits checked when it is booked

| Limit | Value | Why |
|---|---|---|
| Minimum lead | 15 min | Shorter is a timer. |
| Maximum horizon | 1 year | Covers a renewal or a yearly check. Every run of a repeat must fall inside it. |
| Per chat | 3 open | One chat is one thread of work. Matches `MAX_SERIES_PER_CHAT`. A repeat counts as one. |
| Box-wide | 50 open | The owner's number. A repeat counts as one. |
| Proposals | Count toward both caps; at most 1 open per chat | A pile of unanswered asks cannot overflow later, and a turn that read a hostile page cannot fill the caps with ask cards. |
| Note | 2000 characters | Same as a reminder's prompt. |
| Repeat runs | 2 to 10 | A short series of check-ins, not a standing job. |
| Repeat cadence | 1 hour to 90 days | Tighter is a timer's job; wider is a calendar's. |
| Chain | A future task's own turn may only propose | No self-perpetuating chain, without a depth counter. |

A repeat is checked as a whole when it is booked: its last run, `fire_at` plus
`(runs - 1) × cadence`, must be inside the year. So a 90-day cadence holds at most 5 runs. A
repeat is never extended from its last run; a new series is a new booking, under the same rules.

Every refusal names the limit and offers the nearest way forward: cancelling one of the chat's
three, fewer runs or a shorter gap for a repeat, or a plain reminder instead (mock H).

Both caps are counted under two advisory locks of their own, taken in this order: the chat's
(`future-task-chat:<id>`, not the reminder series key `create` takes) and one box-wide key
(`future-task-box`), so two turns cannot both take the last place.

**The box-wide count is read under the owner/system context, not the turn's session.** The tool
runs on the turn's domain-scoped session (`remindertools.py`), where RLS hides other domains'
rows, so a general chat would not see a health chat's tasks and would undercount. The count is a
single number read through the system context; no row from another domain reaches the turn.
Approving a proposal checks both caps again, under the same locks.

### When one comes due

- **One at a time.** A separate lane in `ReminderRunner`: at most one future-task turn runs
  box-wide. Reminders keep their own path. Each run of a repeat is one turn in this lane, like
  any other.
- **Never ahead of the owner.** It starts only when its chat has no turn running or starting,
  no Task run holds the chat (`TaskRunner.holds_chat`, which the reminder path does not check
  today), and the box has at least two free places under the live-turn cap. A future task
  counts toward that cap while it runs.
- **Same-chat coalescing.** Two due in one chat within 30 minutes run as one turn whose brief
  lists both notes. One turn, two outcomes.
- **Order.** The oldest due task *that can start now* goes first. A task whose chat is busy is
  skipped, not waited on, so one busy chat never holds up the rest. The others show *Queued ·
  2nd in line* (mock I). Nothing starves forever, because `late_until` ends every wait.
- **Slot.** `SlotRole.SCHEDULED`, as reminders and Tasks use, so it never evicts the chat's
  interactive prefix.
- **jmolt's night.** Held, as every scheduled turn is today. A future task due while the hold is
  set waits for it inside its late window, then is missed.

### Late, missed, failed

- **Late window.** Default 6 h after `fire_at`; jerv may set 1 to 24 h, and the owner picks
  *Run up to 6 h late* or *Skip it* in the sheet. For a repeat the window ends at the next run's
  time at the latest, so runs never stack. Past `late_until` without starting, it is marked
  `missed` and the phone is told. The row stays under Upcoming with *Run now · Reschedule ·
  Drop* for 7 days, then drops off. A missed run of a repeat does not end it; the next run
  opens as usual.
- **Retry.** One automatic retry 10 minutes later, only when the turn failed before the model
  answered (setup error, model down). A turn that ran and errored is `failed`, shown with its
  error and *Run now*. No second retry.
- **Chat gone.** Deleting the chat cascades the row. An archived chat still runs it; the reply
  lands in the archived chat and the ping opens it.

### Quiet hours

None (owner, 2026-12-22). A future task runs and pings at the time it was booked for, day or
night, as a reminder does.

### What this costs, worst case

With no daily cap, the honest ceiling is the books: **50 open, each at most 10 runs, so at most
500 future-task turns standing at any moment.** The tightest a day can get is 50 hourly repeats
booked the same morning: 50 runs due every hour for 10 hours, **up to 500 turns in one day**.
The lane takes them one at a time and only with two free places, so they can never crowd the
owner out, but it can stay busy all day. Coalescing trims some, since a chat's three due
together are one turn. What the lane cannot start inside its late window, which for an hourly
repeat is under an hour, is missed rather than stacked. Each turn is on the scheduled slot and a
short brief.

Nothing unattended refills the books. A future task's own turn, a plan step, a Task run or a
relay can only propose, so once the owner stops booking, the turns left are the ones already
there. For comparison, one chat alone may run 24 one-off reminder turns a day today, and nothing
caps the box. This plan does not change reminders, but section 11 names that as the next thing
to look at.

## 6. The chat Settings toggle

A new *Future tasks* section in the Settings tab, between the chat's facts and *Search*
(mock G):

- This chat's future tasks, soonest first, each with cancel; a tap opens the detail sheet.
- **Jerv can schedule work here: *Ask first · Yes · Never*.** Default *Yes*. Writes
  `future_tasks_policy`.
- **Show on the Tasks page.** Default on. Writes `future_tasks_listed`. Off hides this chat's
  rows from Upcoming, but they **still run and still count**, and Upcoming says
  "＋1 in a chat you hid from Tasks · Show". Nothing that wakes the box is ever invisible.
- A note under the group: "2 of 3 this chat can hold. Each run is one turn, in this chat. A
  repeat counts as one."

The section shows only for jerv chats, like the past-chats rows.

## 7. The Tasks page, reworked

Layout **A** (mock A), chosen by the owner on 2026-12-22. Alternatives B (two tabs) and C (one
agenda by day) stay in the mocks folder, marked not chosen.

- **Chip row.** *All · Upcoming N · the owner's groups · Ungrouped*. Upcoming is amber, the
  pending colour, and filters to future tasks only.
- **In *All*, Upcoming comes first**, above the standing tasks. One card per chat, soonest-due
  chat first. Its head is the chat's name, its agent chip (or the domain chip for a firewalled
  chat), and a chevron that opens the chat. Its rows are soonest first: a date block (amber when
  within a day), title, time and the first line of the note, and a 44px ✕. A repeating row shows
  the repeat glyph that reminder rows use, its cadence and the runs left, and only its next run
  is listed. Its ✕ ends the series.
- **States on a row**, as one pill under the title: *Waiting · you're in this chat* (amber,
  pulsing), *Queued · 2nd in line*, *Needs your OK* (a proposal; tap opens the chat at its card),
  *Missed* (rose, with actions), *Done · told you at 7:00*.
- **Budget bar** under the chips when the Upcoming chip is on, or whenever 40 or more are set:
  *46 of 50 set* (mock I).
- **Ran recently.** Under Upcoming, a folded *Ran this week* list. Each row opens the chat at
  the turn the run made.
- **Standing tasks** below, unchanged: group headers, cards, result bands, the Edit task page.
- **Organize mode** does not touch Upcoming; future tasks are ordered by time only.
- **Detail sheet** (mock D): title; *Runs at* with *+1 hour · +1 day · +1 week · Pick…*; for a
  repeat, a *Repeat* row (*Every 2 weeks · 3 of 6 left*, with the last run's date); the note,
  editable (the edit becomes the owner's words and the brief says so); *If it can't start on
  time*; *Tell my phone when it's done*; *Cancel task · Run now · Save*. On a repeat the first
  button reads *Cancel series*, and moving *Runs at* moves the rest of the series with it. *Run
  now* is subject to the same lane: it queues if another is running. On a repeat, *Run now* runs
the open run early and uses it up; the next run keeps its own time. Any change to *Runs at*, a
repeat's gap or its runs is checked again against the 15-minute lead and the one-year limit for
the last run.
- **Ask cards (asks first).** *Schedule it* locks the row and is refused once `fire_at` has
  passed; the card then reads *Expired*. *Pick another time* checks the lead, the horizon and
  both caps again. A proposed repeat is approved or declined as a whole. A proposal with less
  than an hour of lead is not offered; jerv picks a later time or sets a plain reminder.
- **The launcher's Tasks tile badge** adds future tasks that finished and whose chat the owner
  has not opened, using the same device-local viewed map (`tasks/viewed.ts`).

Routes (all owner-only, RLS-scoped):
`GET /api/future-tasks` (Upcoming, ran recently, budget, hidden count),
`PATCH /api/future-tasks/{id}` (time, title, note, late rule, ping; the owner may shorten a
repeat's runs but not add to them),
`DELETE /api/future-tasks/{id}`, `POST /api/future-tasks/{id}/run`,
`POST /api/future-tasks/{id}/approve` and `/decline` (the ask card). The chat's own list rides
the existing `GET /api/sessions/{id}/reminders` with a `kind` field.

## 8. In the chat

- **Receipt card** (mock E): `future_task` tool view. Date block, title, time, "runs in this
  chat · one turn", *Edit* (the detail sheet) and *Cancel*. No box-wide count: a domain chat's
  turn would learn how many other domains booked, so the count reaches a turn only as the
  refusal at the 50th; the owner-only Tasks page shows *N of 50 set*.
  A repeat's receipt adds its cadence, run count and last date (mock H).
- **Ask card** (mock F): the inline approval pattern (`reference/DESIGN.md` "Past chats in the
  chat"). *Schedule it · Pick another time · Don't*. After an answer it folds to a one-line
  receipt.
- **Divider**: *Future task ran · 9:00 AM · title*, the amber hairline twin of *Reminder went
  off*. It rides the turn's `continuation` slot as `{"future_task": title, "fire_at": iso}`.
- **Not on the reminder strip.** The strip's timeline is minutes and hours. A task 40 days out
  would squash it. The chat's future tasks live in the Settings tab (moved to the chat panel's
  Tasks tab in WIDGETS_PLAN W4, beside its watches; the Settings row keeps who may book).
- **The tool.** A new `future_task` tool (`set`, `list`, `cancel`) beside `reminder`, so the
  model sees two clear jobs. `set` takes `title`, `at`, `note`, optional `late_hours`, and an
  optional `every_minutes` with `times` for a repeat (both or neither, as the `reminder` tool
  takes them). Its result tells jerv whether it was scheduled or proposed, and why if refused.

## 9. Waves

- **F0 · Decisions and mocks.** Done. This doc and `../mocks/future-tasks/`; the owner ruled on
  section 10 and picked layout A on 2026-12-22.
- **F1 · Model and tool.** ✅ Migration on `chat_reminders` and `agent_sessions`; the
  `future_task` tool with every booking limit, repeats included; the `kind` filter on
  `_open_series`; propose versus schedule by `owner_turn` and policy; the `reminder` tool's
  description and long-prompt guard. Tests as in section 12.
  *As built:* migration 0358; `backend/src/jbrain/agent/futuretasktools.py` holds the tool, the
  caps (constants there rather than in `remindertools.py`, beside the code that checks them) and
  `FutureTaskRepo` (`book`, `pending`, `cancel`, `counts`, and `approve` / `decline` for F3/F4's
  routes). The `kind = 'reminder'` filter went on every `ReminderRepo` read and write, not only
  the listed ones: `claim_turn`, `release_turn`, `summary` (the Chats timer chip), snooze and move
  too. A proposal whose time passed unanswered holds no place in either count, ahead of F2
  canceling it. A proposal needs an hour of lead (section 7). *Never* hides the tool from the
  chat's /chat turns and the handler refuses it in every other turn. `future_task_run`, the
  contextvar F2 sets around a task's own turn, already forces a propose. A booked series carries
  its late window to each later run (`_open_next`), never past the gap. The tool's step label and
  inline arguments are in `frontend/src/agent/toolSummary.ts`, which the step-polish gate
  requires of every sidecar.
- **F2 · The lane.** ✅ The future-task lane in `ReminderRunner`: one at a time, two free places,
  `holds_chat`, coalescing, late window (capped at a repeat's next run), missed, one retry, done
  ping, opening a repeat's next run on claim or miss, the divider marker.
  *As built:* `backend/src/jbrain/agent/future_task_turns.py` (`FutureTaskLane`, the brief, the
  marker and the pings) over `FutureTaskLaneRepo` in `futuretasktools.py`. `ReminderRunner.tick`
  ticks it after the reminders' own starts; under jmolt's hold it still expires asks and marks
  late runs missed, and only the start waits. A claim stamps `fired_at` and counts the attempt,
  so a running task holds no place in either cap. A missed run is `finished_at` with `fired_at`
  still null, so `_open_next` now skips finished rows when it looks for an open sibling. The
  retry moves the run's `fire_at` ten minutes on and stretches `late_until` to ten minutes past
  that, never past a repeat's next run; with no room before that run it is `failed`. A turn
  "failed before the model answered" when it raised with no answer text, step or thinking
  recorded, or its chat is gone; a Stop is `failed`, never retried. A claim takes the
  `future-task-box` advisory lock and lands only while no task is claimed and unfinished, so one
  at a time holds across processes. Before its first claim a lane fails any task claimed and
  never finished (the box restarted mid-run), canceled ones included so none holds the claims,
  under the same lock, and tells the phone; a sweep that errs runs again next tick. `book` also
  caps a repeat's late window at its gap, not only the tool. The done, missed and failed pings
  are `kind = "future_task"`, `ref` the chat; one published while no device listened is held
  (at most 20, in memory) and sent once one does. The marker for a merged turn joins the titles with
  " · ".
- **F3 · In the chat.** ✅ Receipt and ask tool views, the divider, the Settings tab section, the
  `setPolicy` fields. DESIGN.md sections for each.
  *As built:* the tool's result carries a `future_task` view for a booking, an ask and a refusal
  (`BookingRefused.limit` names which cap held, and the card words it; the box-wide count never
  reaches it). The card is `frontend/src/agent/FutureTasks.tsx` (`FutureTaskCard`), and it reads
  the booking again on mount (`GET /api/sessions/{id}/future-tasks/{task}`, a repeat by its
  series' id), so a reload shows an answered ask folded and a passed one *Expired*. The ask card
  shows jerv's whole note. The chat-side answers ride the chat's own routes rather than the Tasks
  routes of section 7, which F4 adds for the cross-chat page: `POST
  /api/sessions/{id}/future-tasks/{task}/approve` (*Schedule it*, or with `fire_at` *Pick another
  time*; 410 once expired, 409 with the limit in the owner's words), `/decline`, and `DELETE
  /api/sessions/{id}/future-tasks/{task}` (a repeat ends whichever run is open). The chat's list is
  `GET /api/sessions/{id}/reminders?kind=task`, each row carrying `kind`, `title`, `note` and
  `awaiting_approval`; without `kind` the route still lists reminders only, so the strip is
  unchanged. `future_tasks_policy` and `future_tasks_listed` ride `SessionOut` and the session
  PATCH (`AgentSessionRepo.set_future_tasks`). The receipt's *Edit* opens the chat's Settings tab
  until F4's detail sheet exists; a refusal's *Just remind me* sends the owner's ask for a plain
  reminder as the next message, offered only on the chat's last, settled turn.
- **F4 · Tasks page.** ✅ The routes, the Upcoming chip and section, row states, budget bar, ran
  recently, the detail sheet, the hidden-chat line, the tile badge. DESIGN.md "Tasks" updated.
  *As built:* `backend/src/jbrain/agent/future_task_board.py` (`FutureTaskBoard`, a
  `FutureTaskRepo` that reads every chat at once on the caller's own RLS session: the route
  passes the owner's whole context, anything narrower sees only its scope, a non-owner none)
  behind `backend/src/jbrain/api/future_tasks.py`. Beside the plan's routes there is `GET
  /api/future-tasks/{id}` (a row by its id or its series'), which the sheet opens on when the
  chat's card *Edit* calls it; the card's *Edit* now opens that sheet over the chat instead of
  the Settings tab. *Waiting* and *Queued · 2nd in line* are read from this process's live
  turns, the registry the lane checks, in the order the lane takes due tasks. *Skip it* is a
  ten-minute late window (`SKIP_GRACE`), so the lane's tick still gets to it. *Run now* moves
  the run's time to now, so it queues in the lane; on a repeat the anchor stays and the next run
  keeps its own time. A missed or failed run stays under Upcoming for a week with *Run now ·
  Reschedule · Drop*; putting it back on the books takes a place again, under both locks and
  caps, and *Drop* cancels the finished row so it leaves the page. A repeat's missed run offers
  *Run now* and *Drop* only, its next run being already booked. An ask on Tasks opens its chat
  at the card; PATCH and *Run now* refuse it (`POST …/approve` and `/decline` exist, reusing
  F3's repo calls under the chat's scope). *Ran this week* rows open the chat, not yet at the
  run's own turn. The tile badge marks a chat seen whenever it opens on this device
  (`markChatOpened`, `ft:<chat id>` in `tasks/viewed.ts`). The mocks' fixture is
  `frontend/src/api/mock.ts` (`npm run dev:mock`).
- **F5 · On-box sign-off.** The owner books three from a real chat, one of them an hourly repeat
  of 3 runs, hides one, lets one go missed, and confirms the pings and the Tasks page on the
  phone.

Each wave is one PR with its tests and doc changes, per `reference/PROCESS.md`. F1 carries a
migration, so it merges through `scripts/premerge-migrations.py --merge`.

## 10. Decisions (owner, 2026-12-22)

The owner ruled on all eleven. Four of them override the recommendation, marked *overrode*. The
rest of this doc and the mocks follow these rulings.

1. **Who can schedule.** jerv freely in the owner's own turn; any other turn asks first. As
   recommended.
2. **Per chat.** 3 open. As recommended.
3. **Box-wide.** 50 open, no daily cap. *Overrode* 20 open and 6 a day.
4. **Horizon.** 15 minutes to 1 year ahead. *Overrode* 90 days.
5. **Repeats.** Limited repeats. *Overrode* one-shot only. Built on the reminder series: at most
   10 runs, 1 hour to 90 days apart, every run inside the year. A series counts as one of the
   chat's 3 and one of the 50. Each run is one turn in the same queue. Starting one follows
   ruling 1.
6. **Several due, or the box busy.** One at a time box-wide, only with two free places,
   same-chat ones merged into one turn. As recommended. With no daily cap, this queue and the 50
   cap are the only bounds on turns (section 5).
7. **Which chat.** The chat that booked it, on a short brief. As recommended.
8. **Quiet hours.** No special handling: it runs and pings at the booked time. *Overrode* "run
   on time, hold the ping".
9. **The chat Settings toggle.** Both controls: *Ask first · Yes · Never* for scheduling and
   *Show on the Tasks page*, defaulting to *Yes* and shown. As recommended.
10. **Storage.** `chat_reminders` with a `kind` column. As recommended.
11. **Tasks layout.** A: Upcoming above the standing tasks, plus an Upcoming chip. As
    recommended.

## 11. Open questions

- **Plain timers still wake a turn.** Every reminder starts a model turn, even one with no
  prompt (owner, 2026-12-19). That is the biggest source of turns this area has, and it is
  uncapped box-wide. A follow-up could skip the turn when a phone heard the ping. Not in this
  plan, since the owner asked for that turn.
- **Unattended turns can still set prompt-carrying reminders**, within the depth chain. After
  F1 the long-prompt guard narrows that. Whether to make them propose too is a later call.
- **The name.** "Future task" in this doc; the UI says *Upcoming* and *Future task*. The owner
  may prefer *Follow-up*.
- **Caps as settings.** Kept as constants. If the owner wants them on a slider, they become
  owner settings in a later PR, with the code constants as ceilings.

## 12. Tests

Backend (real Postgres via testcontainers, LLM faked):

- **RLS isolation** (extend `tests/integration/test_chat_reminders_rls.py`): a health chat's
  future task is invisible to a general and a finance context; a scoped principal cannot stamp
  an out-of-scope domain; a non-owner principal reads none from `GET /api/future-tasks`; the
  new `agent_sessions` columns cannot be read or written across principals.
- **Reminder paths ignore tasks**: `claim_notify`, `due_turns`, `turns_since`, the
  per-chat pending count and the `reminder` tool's list and cancel each skip a `kind = 'task'`
  row, including an unapproved proposal.
- **Box-wide count across domains**: a general chat's booking sees the health chat's tasks in
  the 50 (read under the system context) without any of their rows reaching the turn.
- **Lane order**: with the oldest due task's chat busy, the next startable one runs first.
- **Ask cards**: a second open proposal in a chat is refused; approving re-checks both caps;
  approving after `fire_at` is refused and shows *Expired*; *Run now* on a repeat uses up the
  open run; moving a repeat's time past the year is refused.
- **Booking limits**, each at the edge: 14 and 15 min lead, 1 year and a minute over, the 4th
  in a chat, the 51st box-wide, a proposal counting toward each cap, two concurrent bookings
  racing for the last place.
- **Repeats**: 1 and 2 runs, 10 and 11; a 59 and a 60 minute cadence, 90 days and a minute over;
  a last run a minute past the year refused; a series counts once toward the chat's 3 and the
  50; a repeating reminder and a repeating future task do not share `MAX_SERIES_PER_CHAT`; the
  next run opens on claim and on miss, and skips slots already passed; cancelling the open run
  ends the series; a non-owner turn's repeat is a proposal.
- **Who schedules**: owner turn with policy *Yes* schedules; *Ask first* proposes; *Never*
  hides the tool; a reminder turn, plan step, Task run and relay turn each only propose.
- **Lane**: never two at once; waits for a live or starting turn in its chat; waits for a Task
  run holding the chat; waits with fewer than two free places; same-chat coalescing within 30
  minutes and not at 31; oldest first.
- **Late and failure**: missed past `late_until`; a repeat's late window ends at its next run;
  one retry on a setup failure and none after;
  failed after a model answer; proposal canceled at `fire_at`; archived chat still runs;
  deleted chat cascades.
- **The `reminder` tool**: a long prompt past a day is refused with a pointer to `future_task`.
- Security paths (propose versus schedule, RLS) at 100% coverage.

Frontend (Vitest):

- Upcoming groups by chat, sorts by time, shows each state pill, cancels with a 44px target.
- A repeating row shows the glyph, cadence and runs left; its ✕ and *Cancel series* end it.
- The hidden-chat line counts and *Show* reveals.
- The budget bar shows at 40 and reads *N of 50 set*.
- The detail sheet nudges, saves, and shows the server's refusal words.
- The Settings section writes `future_tasks_policy` and `future_tasks_listed` through `setPolicy`.
- The receipt and ask cards' actions call the right routes and fold to a receipt.
