# Watched devices — the home Wi-Fi's comings and goings

> **Status:** **Approved by the owner** (2026-12-29): **C, "Timeline lanes"** is the binding spec · **Last verified:** 2026-12-29

The screens for `../../plans/LAN_DEVICES_PLAN.md` L3. Each page shows four clickable phones
(the watched list, one device, adding a device, the task trigger) and a dashed strip of mock
controls: turn Jeff's Pixel's Wi-Fi off, skip ahead, turn it back on, and see both pushes.

- **`c-timeline-lanes.html` — chosen.** Every watched device is a lane on one 24 h or 7 day
  axis with a "now" line, then a "Comings and goings" feed. A device's page stacks its week
  as lanes with each day's uptime. The task trigger reads as a sentence and says how often
  it would have run in the past week.
- `a-folded-list.html` — a "Watched devices" section above the DNS devices, one row per
  device with a strip. Not built.
- `b-ring-cards.html` — a grid of cards with a ring for today's uptime. Not built.

Shared by all three: a wait before offline (1-15 min, phones 5, other devices 1), a push
switch, rename, and a two-tap "Stop watching" that deletes the history. Device names are
placeholders; the addresses are made up.
