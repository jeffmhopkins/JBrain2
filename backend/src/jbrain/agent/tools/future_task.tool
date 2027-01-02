---
name: future_task
version: 3
permission: web
side_effecting: true
params:
  type: object
  properties:
    action:
      type: string
      enum: [set, list, cancel]
      description: >-
        set (the default) books work for later in this chat; list shows the ones still open
        here; cancel takes one back by its id (a repeat's id ends the whole series).
    title:
      type: string
      description: >-
        For set: a short name for the work, under 80 characters, e.g. "Check the passport
        renewal" or "Re-run the flight price search". The owner sees it on the Tasks page,
        and the phone shows it when the work is done.
    note:
      type: string
      description: >-
        For set: what YOU will do when it comes due, written for yourself with the ids, urls
        and the next step, e.g. "web_search the renewal status for application 4471 and tell
        the owner if it moved past 'in review'". Your later self has only this note and the
        chat's recent turns.
    at:
      type: string
      description: >-
        For set: when, in the owner's own timezone: an ISO date-time ("2027-01-05T09:00"), or
        a clock time ("9:00am", the next one to come). At least 15 minutes ahead and at most a
        year.
    late_hours:
      type: integer
      description: >-
        For set, optional: how many hours late it may still start if the box is busy, 1 to
        24 (default 6). Past that it is missed and the owner is told.
    every_minutes:
      type: integer
      description: >-
        For a repeating set: minutes between runs, 60 (an hour) to 129600 (90 days), e.g.
        10080 for weekly. Give times with it. Only when the owner asks for a repeat.
    times:
      type: integer
      description: >-
        For a repeating set: how many runs in all, 2 to 10, the last within a year.
    id:
      type: string
      description: For cancel, the future task's id (its first 8 characters are enough).
  required: []
examples:
  - {title: "Check the passport renewal", at: "2027-01-05T09:00", note: "web_search the renewal status for application 4471 and tell the owner if it moved past 'in review'."}
  - {title: "Flight price check", at: "8:00am", every_minutes: 10080, times: 4, note: "Search fares BOS to DEN for Mar 14-21 again and compare with $312 from today."}
  - {action: list}
  - {action: cancel, id: "3f2a9c1e"}
---
Book work for later in this chat: when it comes due you get one turn here on your note, do
the work, and reply; the owner's phone hears when it is done. Use it when the owner says "check
back on this next week", "look again on Monday", or when work has to wait more than an hour
(a status that changes slowly, a price to watch, a follow-up after a deadline). For telling
the owner something at a time ("remind me", "set a timer"), use reminder instead. If the
owner wants both a ping and the work, set both. To keep a widget fresh ("rerun it every 6
hours until the trip"), use `widget schedule`, never future tasks: one schedule, one OK, and no
turn of yours per run. A repeat or chain of future tasks that reruns a widget is refused.

It runs once, or repeats a few times with every_minutes and times (2 to 10 runs, an hour to 90
days apart); fit the whole ask into one booking, since a repeat is never extended later. A
chat holds 3 at most and the box 50, a repeat counting as one. In the owner's own turn it is
booked at once; from any other turn, or in a chat that asks first, it becomes an ask the owner
approves, and only one ask may wait per chat. The result says which happened: tell the owner
the time in their own zone, as the result gives it. If it is refused, the result names the
limit and what to do instead.
