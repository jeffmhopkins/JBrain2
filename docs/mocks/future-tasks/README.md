# Future tasks: the Tasks page, the chat cards, the chat setting

> **Status:** Proposed, round one, not yet reviewed by the owner · **Last verified:** 2026-12-22

The mocks for `docs/proposed/FUTURE_TASKS_PLAN.md`. `gen.py` builds `mock.html` over the real
tokens (`tokens.css`, copied from `../chat-panel-tabs/`, which lifted them verbatim from
`frontend/src/styles/tokens.css`). `render.js` screenshots each phone at 390x844, 2x, with
Playwright (`node docs/mocks/future-tasks/render.js`). Every detail is made up.

Each screen is drawn to the plan's recommended decisions. Where another option would change a
screen, the note under it says how.

## Screens

- `a-tasks-upcoming.png`, `a-tasks-upcoming-light.png`: **A, the Tasks page (recommended).**
  An *Upcoming* chip joins the group chips. In *All*, an Upcoming section sits above the
  standing tasks: one card per chat, its rows soonest first, each with a date block, the title,
  the time and a short line of the note, and a 44px cancel. The chat's head opens the chat. A
  chat hidden from Tasks is counted in one muted line with *Show*. The standing task cards are
  unchanged (group header, toggle, result band).
- `b-tasks-segmented.png`: **B, alternative.** *Standing · Upcoming* as two tabs, with a *Ran
  this week* list under Upcoming. Cleaner, but a future task is out of sight when Tasks opens.
- `c-tasks-agenda.png`: **C, alternative.** One agenda by day that mixes standing runs (green
  repeat glyph) and future tasks (amber calendar). Good for "what happens Monday", noisy once a
  daily task repeats on every day.
- `d-detail-sheet.png`: **the detail sheet.** A tap on any Upcoming row. Title, time with
  *+1 hour · +1 day · +1 week · Pick…*, jerv's note (editable; an edit makes it the owner's
  words), *If it can't start on time* (*Run up to 6 h late · Skip it*), the done ping switch with
  the quiet-hours line, and *Cancel task · Run now · Save*.
- `e-chat-scheduled.png`, `e-chat-scheduled-light.png`: **in chat, when the owner asked.** jerv
  schedules it directly and its tool result is a receipt card: date block, title, time, "runs in
  this chat · one turn", the box-wide count, *Edit* and *Cancel*.
- `f-chat-asks-first.png`, `f-chat-asks-first-light.png`: **in chat, asks first.** A turn the
  owner did not start (here the future task's own run, under its amber *Future task ran*
  divider) wants a follow-up. The card waits: *Schedule it · Pick another time · Don't*. It is
  dropped if unanswered by its time.
- `g-settings-tab.png`, `g-settings-tab-light.png`: **the chat's Settings tab** in the tabbed
  panel (`../chat-panel-tabs/`). A new *Future tasks* section between the chat's facts and
  *Search*: this chat's future tasks with cancel, *Jerv can schedule work here* (*Ask first ·
  Yes · Never*), and *Show on the Tasks page*. The light one shows the switch off.
- `h-limit-in-chat.png`: **limits, in chat.** A repeat is refused with *Make a standing task*
  (opens New task filled in; the owner saves it) or *Just once*. A full day offers the next free
  slot.
- `i-tasks-busy-missed.png`: **limits, on Tasks.** The budget bar (*18 of 20 set*, a full day
  named), a due task *Waiting* because the owner is typing in that chat, one *Queued · 2nd in
  line* behind it, one *Missed* past its late window with *Run now · Reschedule · Drop*, and one
  that ran overnight with its ping held until quiet hours ended. A firewalled chat shows its
  domain chip (rose *Health*) where a jerv chat shows *Jerv*.

## Where another option changes a screen

- **Who can schedule.** If jerv may schedule freely from any turn, screen F goes away and every
  future task gets the receipt of screen E. If every one asks first, screen E becomes screen F.
  If only the owner can, both cards go: the owner makes them from the Tasks page *＋*, and the
  New task sheet gains a *Once, in a chat* kind.
- **Tasks page layout.** B or C replace A and A-light; the detail sheet and states are the same.
- **The toggle.** If it controls only visibility, the *Jerv can schedule work here* choice
  leaves screen G. If it controls only scheduling, the *Show on the Tasks page* switch leaves it
  and the *＋1 hidden* line leaves screen A.
- **Repeats allowed.** Screen H's first card becomes a receipt with a repeat line, and rows on A
  gain the repeat glyph that reminder rows use.
- **Fresh chat per run.** The receipt reads "runs in a new chat", the divider on F moves to the
  new chat's top, and Upcoming groups rows by the chat that set them, with a link to each run.
