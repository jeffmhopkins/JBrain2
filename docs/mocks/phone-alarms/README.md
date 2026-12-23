# Phone alarms — Alarms screen and ring screen, three directions each

> **Status:** Removed 2026-12-23 (owner: "Delete the alarms, yes"); kept as the record of what was built. Was decided: Alarms A, List first; Ring B, Slide to stop (owner, 2026-12-22) · **Last verified:** 2026-12-23

The GUI gate for wave N5 of `docs/archive/OWNER_NOTIFICATIONS_PLAN.md`. The phone rings its own
alarms and timers, separate from the desk panel's. Each page shows phones at 412 × 915 (Pixel 10 Pro),
in dark and light, and every control works: switches toggle, add opens a sheet, Stop and Snooze
respond. The mock clock starts at Tue 11:18 PM, 7 h 12 min before the first alarm.

## Alarms screen (PWA, from a launcher tile)

- `alarms-a-list.html` — **A · List first**: next-alarm line, Alarm/Timer buttons, timer rows with countdown and cancel, then alarm rows with switches (the phone Clock app's shape).
- `alarms-b-cards.html` — **B · Big-clock cards**: the next alarm as a large hero, then an Alarms | Timers switch over a two-column grid of clock cards and draining timer rings.
- `alarms-c-timeline.html` — **C · Timeline of the day**: the next 24 hours as a vertical line from now through the night, timers and alarms placed where they fall, a day strip for other days, add buttons docked.

All three share the edit sheet (time, repeat days, label, sound Beacon/Chime/Rise, snooze 1–30 min, two-tap Delete, *Open chat* on jerv's) and the timer sheet.

## Ring screen (native Android, full screen over the lock screen)

- `ring-a-big-stop.html` — **A · Big Stop button**: one large pulsing round Stop, with a smaller Snooze pill above it.
- `ring-b-slide.html` — **B · Slide to stop**: drag a knob to stop, so a tap can't; Snooze is a full-width tap button above.
- `ring-c-two-buttons.html` — **C · Two equal buttons**: Snooze and Stop side by side, the same size.

Each shows jerv's alarm (with *Open chat*), your alarm in light, a finished timer, and the missed-alarm notification after 10 minutes. Under each phone, the *Skip ahead* button and the *Ring again* button let you try the snooze and the 10-minute timeout.

## Files

- `alarms-a-list.png`, `ring-b-slide.png` — 2× pictures of the two picks (`node render.js <this folder> <name>…` renders any page).
- `tokens.css` — the app's tokens, copied verbatim; `alarms.css`, `alarms.js`, `ring.css`, `ring.js` — shared mock code.
