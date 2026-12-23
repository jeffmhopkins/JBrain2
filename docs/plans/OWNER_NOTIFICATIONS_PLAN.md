# Phone notifications and the phone's own alarm system (in progress)

> **Status:** In progress · **Last verified:** 2026-12-23 · **Waves:** N1✅ N2✅ N3✅ N4◻️ N5◻️

The owner, 2026-12-22: "when a turn from a session that I've initiated responds I should maybe get
a notification … Same thing with like reminders and alarms." This plan is wave N of
`ANDROID_APP_PLAN.md`, in detail. The owner's review copy is the Claude Doc "Android app
notifications proposal".

## Owner decisions (2026-12-22)

- Build it. The app rings **its own alarms and timers** from the phone's clock, not the phone's
  Clock app, which can't be edited or cancelled from outside and never reports back.
- **Replies:** only from chats he has written in, sent the moment the turn ends.
- The **desk panel and the phone are two separate alarm systems**; neither rings the other.
- An alarm or timer nobody stops rings **10 minutes**, then shows as missed.
- **No Approve or Deny buttons** on notifications: a tap always opens the chat.
- Every box update needs his explicit yes, asked each time.

## Waves

- **N1 (outbox) ✅** `app.owner_notifications` and `app.owner_notify_cursors` (migration
  `0363_owner_notifications`, owner-only RLS). The bus stores each event, then fans it out with
  its `seq`; a write failure still reaches a live phone. The stream sends `seq` as the SSE id and
  resumes from `?after=`, `Last-Event-ID`, or the enrolled phone's cursor (`POST
  /api/notifications/ack`), replaying at most 200 events from the last 7 days. Keepalive 60 s.
- **N2 (channels and replies) ✅** Each event carries `channel`, `open` (`<screen>[:<id>]`, what a
  tap hands the PWA), `collapse` and `private` (`notify/channels.py` fills them from the kind when a
  publisher doesn't). `notify/replies.py` listens for turn ends on the run bus and pings for a
  chat with an owner message in it, skipping desk panel, task, tool-review and debug chats and
  reminder turns; a turn that ends waiting on the owner (a question, an approval) goes to Needs
  you instead; a chat that
  reads a firewalled domain is `private`. The outbox decides that for every event whose tap opens
  a chat (the chat or a parent reads a firewalled domain, names a subject, or has turns that read
  one, mail included; an unreadable chat counts). A private event's body is never stored: the
  live phone gets it off the lock screen, a replay shows only the title, and the tap opens the
  chat. A new phone starts at the newest
  event, not a week back. Tap targets are a closed list: `chat:<uuid>`, `task:<id>`,
  `camera:<12 hex>[:<event uuid>]`, `screen:<cameras|jmolt|ops|growbot|alarms>`.
- **N3 (alarms on the box) ✅** `app.owner_alarms` (its own migration, owner-only RLS, at most 50
  live rows): alarms (minute of the day in a zone, Monday-first repeat bits, 0 once) and timers
  (an end instant), with label, sound (beacon, chime, rise), snooze 1-30 min, on/off, the chat that
  set it, and a version from one sequence on every change; a delete is a tombstone so the phone
  hears of it. `/api/alarms` lists, adds, changes and deletes them, `/api/alarms/sync?after=`
  gives the phone everything past the version it holds, and `/api/alarms/{id}/events` takes
  what rang and what the owner did (a stopped or missed one-off switches off, a finished timer
  goes). Every write pings the phone with an unstored `signal` event (`alarms_changed`) on the
  notification stream, so a timer jerv sets reaches it at once. jerv's `alarm` tool sets, lists,
  moves, switches and deletes them; `reminder` sends timers and alarms there and stays a one-chime
  reminder. The PWA's **Alarms** screen (launcher tile) is the owner's pick, mock A
  (`docs/mocks/phone-alarms/`): next alarm, Alarm and Timer buttons, running timers with a
  countdown and cancel, alarm rows with switches, and the edit sheet.
- **N4 (the app's notifications) ◻️** In `com.jbrain.app.notify`: a `specialUse` foreground
  service holding the stream on its own mutual-TLS connection (behind `BoxProxy`'s dial function,
  so the tunnel wave carries it away from home), the seven channels below, catch-up and acks,
  collapse, private on the lock screen, a tap that opens its target through the native bridge,
  inline reply, and silence when that chat is on screen. The PWA gains the open hook.
- **N5 (the app's alarms) ◻️** In `com.jbrain.app.alarms`: the synced copy, `setAlarmClock` for
  each enabled alarm, re-armed on boot, time change and update; the full-screen ring screen
  (Stop, Snooze), the live timer countdown, 10 minutes then missed, and Stop or Snooze reported
  back. The ring screen is the owner's pick, mock B, slide to stop (`docs/mocks/phone-alarms/`).

## Channels

| Channel | Raised by | Shows |
| --- | --- | --- |
| `alarms` | The phone itself (N5) | Full screen, loops until stopped or 10 min, through Do Not Disturb |
| `needs_you` | jmolt alerts; a turn waiting on the owner (N2); refused radio commands | Heads-up, stays |
| `camera` | `camera_motion` | Heads-up, the snapshot |
| `replies` | `reply` (N2) | Heads-up, grouped per chat, inline reply |
| `reminders` | `reminder` | Heads-up, one chime |
| `results` | tasks, future tasks, tool review, renders, radio, anything unnamed | Normal, silent |
| `health` | jmolt status and digests, web search health, GrowBot policies | Silent |

The app's own foreground-service notification is a further, minimised channel on the phone only.

## Open

- Publishers that hold pings in memory while no phone is connected (the reminder runner's
  `delivered=False`, future tasks' resend) predate the outbox; the phone now gets those on
  reconnect, so they can just publish.

- Battery and delay measured for a week once N4 runs (from `ANDROID_APP_PLAN.md`).
