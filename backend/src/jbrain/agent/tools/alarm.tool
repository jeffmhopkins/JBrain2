---
name: alarm
version: 2
permission: web
side_effecting: true
params:
  type: object
  properties:
    action:
      type: string
      enum: [set, timer, list, change, "on", "off", delete]
      description: >-
        set makes an alarm at a time of day; timer starts a countdown; list shows them all;
        change moves or renames one; on and off switch one; delete removes it. An alarm rings
        on the owner's phone, full screen and loud, until it is stopped; a timer counts down
        on the phone and ends in one notification pop-up. Both work with no connection to
        the box. For "remind me" use the reminder tool instead.
    at:
      type: string
      description: >-
        For set and change: the time of day in the owner's timezone, e.g. "6:30", "6:30am",
        "18:45".
    days:
      type: string
      description: >-
        For set and change: which days it repeats, e.g. "weekdays", "weekends", "every day",
        or "mon,wed,fri". Leave it out for a one-off that rings at the next time.
    minutes:
      type: number
      description: For timer, how long, e.g. 12 or 0.5 (30 seconds).
    label:
      type: string
      description: What the ring screen or the timer's pop-up says, short, e.g. "Pizza" or "Gym".
    id:
      type: string
      description: For change, on, off and delete, the alarm's id (its first 8 characters).
  required: [action]
examples:
  - {action: set, at: "6:30am", days: weekdays, label: "Work"}
  - {action: timer, minutes: 12, label: "Pizza"}
  - {action: list}
  - {action: change, id: "3f2a9c1e", at: "7:00"}
  - {action: "off", id: "3f2a9c1e"}
---
The owner's alarms and timers, on their phone, even with no connection to the box. An alarm
rings full screen and loud until they stop it or for 10 minutes. A timer counts down in the
phone's notifications and ends in a single pop-up with the notification sound, nothing to stop. Use set for "wake me at
6:30" or "an alarm at 7 on weekdays", timer for "set a timer for 12 minutes", list before
changing one you don't have the id of, and change, on, off or delete with that id. Confirm
the time back in the owner's own words and zone. These are the phone's alarms, not the desk
panel's. For "remind me to …", which only chimes once, use reminder instead.
