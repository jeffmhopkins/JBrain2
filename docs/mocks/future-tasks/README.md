# Future tasks: the Tasks page, the chat cards, the chat setting

> **Status:** Living, decisions locked by the owner on 2026-12-22; the plan is in progress (F1 to F4 built: the chat screens E to H and the Tasks page screens A, D and I are in the app) · **Last verified:** 2026-12-23

The mocks for `docs/plans/FUTURE_TASKS_PLAN.md`. `gen.py` builds `mock.html` over the real
tokens (`tokens.css`, copied from `../chat-panel-tabs/`, which lifted them verbatim from
`frontend/src/styles/tokens.css`). `render.js` screenshots each phone at 390x844, 2x, with
Playwright (`node docs/mocks/future-tasks/render.js`). Every detail is made up.

Each screen is drawn to the owner's rulings of 2026-12-22 (the plan's section 10): jerv
schedules freely only in the owner's own turn and asks first from any other; 3 per chat; 50 in
all with no daily cap; 15 minutes to 1 year ahead; limited repeats (at most 10 runs, 1 hour to
90 days apart); one at a time, never ahead of the owner; in the chat that booked it; no quiet
hours; both Settings controls; stored in `chat_reminders`; Tasks layout A.

## Screens

- `a-tasks-upcoming.png`, `a-tasks-upcoming-light.png`: **A, the Tasks page (chosen).**
  An *Upcoming* chip joins the group chips. In *All*, an Upcoming section sits above the
  standing tasks: one card per chat, its rows soonest first, each with a date block, the title,
  the time and a short line of the note, and a 44px cancel. A repeating row (Tamsin's swim
  sign-ups) shows the amber repeat glyph, its cadence and the runs left. The chat's head opens
  the chat. A chat hidden from Tasks is counted in one muted line with *Show*. The standing task
  cards are unchanged (group header, toggle, result band).
- `b-tasks-segmented.png`: **B, not chosen.** *Standing · Upcoming* as two tabs, with a *Ran
  this week* list under Upcoming. Kept for the record.
- `c-tasks-agenda.png`: **C, not chosen.** One agenda by day that mixes standing runs (green
  repeat glyph) and future tasks (amber calendar). Kept for the record.
- `d-detail-sheet.png`: **the detail sheet**, here on a repeat. Title, next run with *+1 hour ·
  +1 day · +1 week · Pick…*, a *Repeat* row (*Every 2 weeks · 3 of 6 left · last run Feb 2*),
  jerv's note (editable; an edit makes it the owner's words), *If it can't start on time* (*Run
  up to 6 h late · Skip it*), the done ping switch, and *Cancel series · Run now · Save*. A
  one-off reads *Runs at*, has no Repeat row, and its first button is *Cancel task*.
- `e-chat-scheduled.png`, `e-chat-scheduled-light.png`: **in chat, when the owner asked.** jerv
  schedules it directly and its tool result is a receipt card: date block, title, time, "runs in
  this chat · one turn", where it shows, *Edit* and *Cancel*. It names no box-wide count: the
  receipt stopped saying it in F1 (the tool's result no longer carries it).
- `f-chat-asks-first.png`, `f-chat-asks-first-light.png`: **in chat, asks first.** A turn the
  owner did not start (here the future task's own run, under its amber *Future task ran*
  divider) wants a follow-up. The card waits: *Schedule it · Pick another time · Don't*. It is
  dropped if unanswered by its time.
- `g-settings-tab.png`, `g-settings-tab-light.png`: **the chat's Settings tab** in the tabbed
  panel (`../chat-panel-tabs/`). A new *Future tasks* section between the chat's facts and
  *Search*: this chat's future tasks with cancel, *Jerv can schedule work here* (*Ask first ·
  Yes · Never*), and *Show on the Tasks page*. The light one shows the switch off.
- `h-limit-in-chat.png`: **repeats and limits, in chat.** The owner asks for a weekly check
  until the fair; the receipt shows the series (*Every week · 9:00 AM · 3 runs, last Jan 19*) and
  says it counts as one: 3 of 3 here, 6 of 50 in all. A fourth ask in that chat is refused at the
  per-chat cap, with *See this chat's 3* or *Just remind me Thu* (a plain reminder).
- `i-tasks-busy-missed.png`: **limits, on Tasks.** The budget bar (*46 of 50 set · 4 left*), a
  due task *Waiting* because the owner is typing in that chat, one *Queued · 2nd in line* behind
  it, one *Missed* past its late window with *Run now · Reschedule · Drop*, and a weekly repeat
  that ran this morning, showing its next run and the runs left. A firewalled chat shows its
  domain chip (rose *Health*) where a jerv chat shows *Jerv*.

## Not chosen

Layouts B and C stay in this folder for the record; the owner picked A. The overridden
recommendations (20 open and 6 a day, 90 days, one-shot only, a held ping in quiet hours) are
no longer drawn anywhere.
