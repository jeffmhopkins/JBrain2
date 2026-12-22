# Future tasks: a chat schedules work for later

> **Status:** Proposed · **Last verified:** 2026-12-22 · **Waves:** F0◻️ F1◻️ F2◻️ F3◻️ F4◻️ F5◻️

The owner asked on 2026-12-22 for "a scheduled task for future things, kind of like a reminder
but in the future". Today's Tasks are standing jobs with their own prompt that run on a
schedule. A future task is different: a chat books itself to pick something up later, once,
and do work when it comes due. The owner set three conditions. It must not turn into "a
bajillion things always requesting turns". Every chat with a future task must show up on the
Tasks page, behind a toggle in the chat's Settings tab. And everything is mocked and decided
before any build starts.

This doc is the plan and the decisions. The mocks are `../mocks/future-tasks/`. Nothing is
built. Paths are relative to `docs/`.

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

A **future task** is a one-off piece of work that a chat books for a later time. When it comes
due, jerv takes one turn in that chat on the note it left itself, does the work, and replies.
The phone hears about it when the work is done.

| | Reminder or timer | Future task | Standing Task |
|---|---|---|---|
| What it is for | Tell the owner something at a time | Do something at a time | Do the same thing on a cadence |
| Who makes it | jerv, any turn | jerv, in the owner's turn; else it asks | The owner, on Tasks |
| Where it runs | The chat that set it | The chat that set it | A new chat each run |
| Phone ping | When it goes off | When the work is done | If the task says so |
| How far ahead | 15 s to 30 days | 15 min to 90 days | Any |
| Repeats | Yes, owner-turn only, bounded | No | Yes |
| Seen where | The chat's strip, the Chats chip | The chat's Settings tab, Tasks › Upcoming | Tasks |
| Counts against | Per-chat caps | Per-chat, box-wide and per-day caps | Its schedule |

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
- `late_until timestamptz`: the last moment it may still start. Default `fire_at + 6 h`.
- `attempts smallint NOT NULL DEFAULT 0`, `last_error text`
- `finished_at timestamptz`, `run_id uuid` (the run-log row), `outcome text CHECK (outcome IN
  ('done','failed','missed','skipped'))`
- `notify_done boolean NOT NULL DEFAULT true`, `ping_held_until timestamptz`
- An index for the budget reads: `(kind, fire_at) WHERE fired_at IS NULL AND canceled_at IS NULL`.

New columns on `app.agent_sessions`:

- `future_tasks_policy text NOT NULL DEFAULT 'yes' CHECK (... IN ('ask','yes','never'))`
- `future_tasks_listed boolean NOT NULL DEFAULT true`

One owner setting in `settings_store`: `quiet_hours` (`{"from": "22:00", "until": "07:00"}`,
default on). The caps are constants in `remindertools.py`, as today's are, so a change is a
reviewed PR rather than a slider.

**RLS.** The rows keep the `has_domain_scope(domain_code)` policy. The new Tasks route reads
under the owner's own context, which holds every scope, so a health chat's future task shows
there with its rose domain chip. Any narrower context sees none of it, and a non-owner
principal sees nothing. The new `agent_sessions` columns ride that table's existing policy.

## 4. Who can schedule

- **The owner's own /chat turn** (`owner_turn` is set): jerv schedules it at once, if the chat's
  policy is *Yes*. The tool result is a receipt card with *Edit* and *Cancel* (mock E).
- **Any other turn** (a reminder's or future task's own turn, a plan step, a Task run, a relay
  from another chat): jerv can only propose. The row is written with `proposed_at`, and the
  card asks (mock F). A turn that read a hostile page cannot quietly book more unwatched turns.
  This is the same line `owner_turn` already draws for repeating reminders.
- **Policy *Ask first***: even the owner's turn proposes.
- **Policy *Never***: the tool is not offered in that chat's turns at all.
- **The owner on the Tasks page**: the detail sheet edits and cancels. Making a new one from
  Tasks is not in this plan. A new one-off from Tasks is a standing Task with kind `once`,
  which exists.
- **Agents**: jerv only, like `reminder`. Curator, teacher, archivist and jmolt observer do not
  get the tool. A Task run can be denied it by switching off the existing `reminders` tool group.

## 5. The turn budget

The design goal is a hard ceiling the owner can say out loud: **at most 6 future-task turns on
any day, one at a time, never ahead of the owner.**

### Limits checked when it is booked

| Limit | Value | Why |
|---|---|---|
| Minimum lead | 15 min | Shorter is a timer. |
| Maximum horizon | 90 days | Long enough for a warranty or a school term; past that it is a calendar entry. |
| Per chat | 3 open | One chat is one thread of work. Matches `MAX_SERIES_PER_CHAT`. |
| Box-wide | 20 open | Fits on one phone screen of Upcoming. |
| Per local day | 6 due | Caps the worst day before it happens, so nothing is deferred by surprise. |
| Proposals | Count toward all three | A pile of unanswered asks cannot overflow later. |
| Note | 2000 characters | Same as a reminder's prompt. |
| Repeat | Not allowed | Repeating work is a standing Task. jerv offers to fill one in (mock H). |
| Chain | A future task's own turn may only propose | No self-perpetuating chain, without a depth counter. |

Every refusal names the limit and offers the nearest way forward: the next day with room, or
cancelling one of the chat's three (mock H).

All three caps are counted under the per-chat advisory lock that `create` already takes for
series, plus one box-wide lock key for the box and day caps, so two turns cannot both take the
last place.

### When one comes due

- **One at a time.** A separate lane in `ReminderRunner`: at most one future-task turn runs
  box-wide. Reminders keep their own path.
- **Never ahead of the owner.** It starts only when its chat has no turn running or starting,
  no Task run holds the chat (`TaskRunner.holds_chat`, which the reminder path does not check
  today), and the box has at least two free places under the live-turn cap. A future task
  counts toward that cap while it runs.
- **Same-chat coalescing.** Two due in one chat within 30 minutes run as one turn whose brief
  lists both notes. One turn, two outcomes.
- **Order.** Oldest `fire_at` first. The rest show *Queued · 2nd in line* (mock I).
- **Slot.** `SlotRole.SCHEDULED`, as reminders and Tasks use, so it never evicts the chat's
  interactive prefix.
- **jmolt's night.** Held, as today.

### Late, missed, failed

- **Late window.** Default 6 h after `fire_at`; jerv may set 1 to 24 h, and the owner picks
  *Run up to 6 h late* or *Skip it* in the sheet. Past `late_until` without starting, it is
  marked `missed` and the phone is told (subject to quiet hours). The row stays under Upcoming
  with *Run now · Reschedule · Drop* for 7 days, then drops off.
- **Retry.** One automatic retry 10 minutes later, only when the turn failed before the model
  answered (setup error, model down). A turn that ran and errored is `failed`, shown with its
  error and *Run now*. No second retry.
- **Chat gone.** Deleting the chat cascades the row. An archived chat still runs it; the reply
  lands in the archived chat and the ping opens it.

### Quiet hours

A future task due inside quiet hours **runs on time** (the box is idle at night) but its ping
is held until quiet hours end (`ping_held_until`), then sent as one grouped notification. A
*missed* notice is held the same way. Reminders are not touched: a reminder at 2 a.m. is one
the owner asked for.

### What this costs, worst case

Six turns a day on the scheduled slot, each on a short brief. Today, by contrast, one chat
alone may run 24 one-off reminder turns a day and nothing caps the box. This plan does not
change reminders, but section 11 names that as the next thing to look at.

## 6. The chat Settings toggle

A new *Future tasks* section in the Settings tab, between the chat's facts and *Search*
(mock G):

- This chat's future tasks, soonest first, each with cancel; a tap opens the detail sheet.
- **Jerv can schedule work here: *Ask first · Yes · Never*.** Default *Yes*. Writes
  `future_tasks_policy`.
- **Show on the Tasks page.** Default on. Writes `future_tasks_listed`. Off hides this chat's
  rows from Upcoming, but they **still run and still count**, and Upcoming says
  "＋1 in a chat you hid from Tasks · Show". Nothing that wakes the box is ever invisible.
- A note under the group: "2 of 3 this chat can hold. A future task runs once, in this chat,
  and uses one turn."

The section shows only for jerv chats, like the past-chats rows.

## 7. The Tasks page, reworked

Recommended layout **A** (mock A). Alternatives B (two tabs) and C (one agenda by day) are drawn
for the GUI gate (`reference/PROCESS.md` "GUI gate").

- **Chip row.** *All · Upcoming N · the owner's groups · Ungrouped*. Upcoming is amber, the
  pending colour, and filters to future tasks only.
- **In *All*, Upcoming comes first**, above the standing tasks. One card per chat, soonest-due
  chat first. Its head is the chat's name, its agent chip (or the domain chip for a firewalled
  chat), and a chevron that opens the chat. Its rows are soonest first: a date block (amber when
  within a day), title, time and the first line of the note, and a 44px ✕.
- **States on a row**, as one pill under the title: *Waiting · you're in this chat* (amber,
  pulsing), *Queued · 2nd in line*, *Needs your OK* (a proposal; tap opens the chat at its card),
  *Missed* (rose, with actions), *Done · told you at 7:00*.
- **Budget bar** under the chips when the Upcoming chip is on, or whenever 15 or more are set:
  *18 of 20 set*, and the first full day if any (mock I).
- **Ran recently.** Under Upcoming, a folded *Ran this week* list. Each row opens the chat at
  the turn the run made.
- **Standing tasks** below, unchanged: group headers, cards, result bands, the Edit task page.
- **Organize mode** does not touch Upcoming; future tasks are ordered by time only.
- **Detail sheet** (mock D): title; *Runs at* with *+1 hour · +1 day · +1 week · Pick…*; the note,
  editable (the edit becomes the owner's words and the brief says so); *If it can't start on
  time*; *Tell my phone when it's done*; *Cancel task · Run now · Save*. *Run now* is subject
  to the same lane: it queues if another is running.
- **The launcher's Tasks tile badge** adds future tasks that finished and whose chat the owner
  has not opened, using the same device-local viewed map (`tasks/viewed.ts`).

Routes (all owner-only, RLS-scoped):
`GET /api/future-tasks` (Upcoming, ran recently, budget, hidden count),
`PATCH /api/future-tasks/{id}` (time, title, note, late rule, ping),
`DELETE /api/future-tasks/{id}`, `POST /api/future-tasks/{id}/run`,
`POST /api/future-tasks/{id}/approve` and `/decline` (the ask card). The chat's own list rides
the existing `GET /api/sessions/{id}/reminders` with a `kind` field.

## 8. In the chat

- **Receipt card** (mock E): `future_task` tool view. Date block, title, time, "runs in this
  chat · one turn", the box-wide count, *Edit* (the detail sheet) and *Cancel*.
- **Ask card** (mock F): the inline approval pattern (`reference/DESIGN.md` "Past chats in the
  chat"). *Schedule it · Pick another time · Don't*. After an answer it folds to a one-line
  receipt.
- **Divider**: *Future task ran · 9:00 AM · title*, the amber hairline twin of *Reminder went
  off*. It rides the turn's `continuation` slot as `{"future_task": title, "fire_at": iso}`.
- **Not on the reminder strip.** The strip's timeline is minutes and hours. A task 40 days out
  would squash it. The chat's future tasks live in the Settings tab.
- **The tool.** A new `future_task` tool (`set`, `list`, `cancel`) beside `reminder`, so the
  model sees two clear jobs. `set` takes `title`, `at`, `note`, optional `late_hours`. Its
  result tells jerv whether it was scheduled or proposed, and why if refused.

## 9. Waves

- **F0 · Decisions and mocks.** This doc and `../mocks/future-tasks/`. The owner rules on
  section 10 and picks a Tasks layout. Exit: decisions ratified in this doc.
- **F1 · Model and tool.** Migration on `chat_reminders` and `agent_sessions`; the
  `future_task` tool with every booking limit; propose versus schedule by `owner_turn` and
  policy; the `reminder` tool's description and long-prompt guard. Tests as in section 12.
- **F2 · The lane.** The future-task lane in `ReminderRunner`: one at a time, two free places,
  `holds_chat`, coalescing, late window, missed, one retry, quiet-hours ping hold, done ping,
  the divider marker. The `quiet_hours` setting with its row in Settings.
- **F3 · In the chat.** Receipt and ask tool views, the divider, the Settings tab section, the
  `setPolicy` fields. DESIGN.md sections for each.
- **F4 · Tasks page.** The routes, the Upcoming chip and section, row states, budget bar, ran
  recently, the detail sheet, the hidden-chat line, the tile badge. DESIGN.md "Tasks" updated.
- **F5 · On-box sign-off.** The owner books three from a real chat, hides one, lets one go
  missed, and confirms the ping and the Tasks page on the phone.

Each wave is one PR with its tests and doc changes, per `reference/PROCESS.md`. F1 carries a
migration, so it merges through `scripts/premerge-migrations.py --merge`.

## 10. Decisions

Each has one recommendation. The mocks are drawn to the recommendations.

1. **Who can schedule a future task?**
   (a) jerv freely, from any turn. (b) jerv freely in the owner's own turn; any other turn asks
   first. (c) Owner only, from the Tasks page.
   **Recommend (b).** The owner asking is the consent, and an unwatched turn cannot book more
   unwatched turns.

2. **How many per chat?**
   (a) 1. (b) 3. (c) 5.
   **Recommend (b) 3.** Enough for a short thread of follow-ups, and it matches the series cap.

3. **How many box-wide, and per day?**
   (a) 10 open, 3 a day. (b) 20 open, 6 a day. (c) 50 open, no daily cap.
   **Recommend (b).** Twenty fits one screen, and six a day is a ceiling the owner can say out loud.

4. **How far ahead, and how soon?**
   (a) 15 min to 30 days, like reminders. (b) 15 min to 90 days. (c) 1 hour to 1 year.
   **Recommend (b).** Reminders already cover a month; a quarter covers a term or a warranty.

5. **Repeating, or one-shot only?**
   (a) One-shot only; offer a standing Task for repeats. (b) Bounded repeats, like reminders.
   (c) Unbounded repeats.
   **Recommend (a).** Standing Tasks already do repeating work well, with their own settings.

6. **What happens when several are due, or the box is busy?**
   (a) Start each as soon as its chat is free, as reminders do. (b) One at a time box-wide,
   only with two free places, same-chat ones merged into one turn. (c) Batch every due one into
   a single digest turn.
   **Recommend (b).** It bounds load at the moment it matters and never takes the owner's seat.

7. **Run in the original chat, or a fresh one?**
   (a) The chat that set it, on a short brief. (b) A new chat linked back, like a Task run.
   **Recommend (a).** The answer belongs with the thread, and the reminder brief keeps it cheap.

8. **Quiet hours?**
   (a) None; jmolt's night hold only. (b) Run on time, hold the ping until quiet hours end.
   (c) Never schedule inside quiet hours.
   **Recommend (b).** The box is idle at night; the owner only cares about not being buzzed.

9. **The chat Settings toggle: what does it control, and its default?**
   (a) One switch, visibility on Tasks only. (b) One switch, scheduling only. (c) Both: a
   *Ask first · Yes · Never* choice for scheduling and a *Show on Tasks* switch, both
   defaulting to allow and show.
   **Recommend (c).** They are different worries; a hidden chat is still counted on Tasks.

10. **Where is a future task stored?**
    (a) `chat_reminders` with a `kind` column. (b) A new `chat_future_tasks` table. (c) The
    `tasks` table as a `once` task with an origin chat.
    **Recommend (a).** It reuses the claims, the firewall, the cascade and the runner;
    `tasks` is owner-only and runs in a fresh chat.

11. **Tasks page layout.**
    (A) Upcoming above standing tasks, plus an Upcoming chip. (B) Two tabs. (C) One agenda by day.
    **Recommend A.** He asked to see them under Tasks, and A shows them the moment it opens.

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
- **Booking limits**, each at the edge: 14 and 15 min lead, 90 days and a minute over, the
  4th in a chat, the 21st box-wide, the 7th on one local day across a DST change, a repeat ask,
  a proposal counting toward each cap, two concurrent bookings racing for the last place.
- **Who schedules**: owner turn with policy *Yes* schedules; *Ask first* proposes; *Never*
  hides the tool; a reminder turn, plan step, Task run and relay turn each only propose.
- **Lane**: never two at once; waits for a live or starting turn in its chat; waits for a Task
  run holding the chat; waits with fewer than two free places; same-chat coalescing within 30
  minutes and not at 31; oldest first.
- **Late and failure**: missed past `late_until`; one retry on a setup failure and none after;
  failed after a model answer; proposal canceled at `fire_at`; archived chat still runs;
  deleted chat cascades.
- **Quiet hours**: runs on time, ping held to the end of the window, grouped; outside the
  window sent at once; missed notice held.
- **The `reminder` tool**: a long prompt past a day is refused with a pointer to `future_task`.
- Security paths (propose versus schedule, RLS) at 100% coverage.

Frontend (Vitest):

- Upcoming groups by chat, sorts by time, shows each state pill, cancels with a 44px target.
- The hidden-chat line counts and *Show* reveals.
- The budget bar shows at 15 and names the first full day.
- The detail sheet nudges, saves, and shows the server's refusal words.
- The Settings section writes `future_tasks_policy` and `future_tasks_listed` through `setPolicy`.
- The receipt and ask cards' actions call the right routes and fold to a receipt.
