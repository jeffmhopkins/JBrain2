# Phone notifications and the phone's own alarm system

> **Status:** Shipped 2026-12 · migrations 0363 (outbox), 0366 (alarms)
>
> **Since:** the phone's alarms and timers (N3, the Alarms screen, the ring, the `alarm` tool)
> were removed 2026-12-23 (owner: "Delete the alarms, yes"; migration 0373 drops the table). A
> timer or a wake-up is a reminder. The rest of this plan still describes what runs.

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
- **N4 (the app's notifications) ✅** In `com.jbrain.app.notify`: a `specialUse` foreground
  service (`NotifyService`) holding the stream on its own mutual-TLS connection (`BoxLink`, through
  `HomePath`'s dial, so the tunnel wave carries it away from home), with catch-up from the last
  acked seq and backoff, started on boot and update (`BootReceiver`) and stopped on unpair. The
  seven channels below plus the link, ringing and timers channels, private on the lock screen. A
  tap opens its chat or screen through the PWA's `#open=` hook (`nativeOpen.ts`), held until
  sign-in. After sign-in the app asks for notifications, then once for the battery exemption and
  for full-screen alarms. Approvals open the chat; there are no action buttons (owner, 2026-12-22).
- **N5 (the app's alarms) ✅** In `com.jbrain.app.alarms`: the synced copy (`Book`, in
  device-protected storage, keyed to the pairing, started over when the box's `head` falls behind),
  `setAlarmClock` for each next ring, re-armed on boot (before the first unlock too), time and zone
  change and update; a ring due while the phone was off rings late within 10 minutes and is
  reported missed after. The full-screen ring screen is the owner's pick, mock B, slide to stop
  (`docs/mocks/phone-alarms/`), with Snooze, Open chat when jerv set it, and a TalkBack Stop. It
  rings at alarm volume (fallback sounds, then vibration alone) for 10 minutes, then leaves a
  missed note; timers count down in a note with Cancel. Every ring, stop, snooze and miss is
  reported back.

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

- Not built from N4's sketch: inline reply, grouping per chat, and silence while that chat is on
  screen. Add them if the owner misses them.

- Battery and delay measured for a week once N4 runs (from `ANDROID_APP_PLAN.md`).
