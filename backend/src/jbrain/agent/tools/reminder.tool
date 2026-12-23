---
name: reminder
version: 7
permission: web
side_effecting: true
params:
  type: object
  properties:
    action:
      type: string
      enum: [set, list, cancel]
      description: >-
        set (the default) makes a reminder; list shows the ones still waiting in this chat;
        cancel takes one back by its id. A timer ("12 minutes") or a wake-up alarm is the
        alarm tool's, not this one.
    message:
      type: string
      description: >-
        For set: the words the owner sees when it goes off, short and specific, e.g. "Take
        the pizza out" or "Call the vet about Boss".
    prompt:
      type: string
      description: >-
        For set: what YOU should do when it goes off, written for yourself with the ids and
        details you will need, e.g. "web_search the Starship launch window again and tell
        the owner if it moved from 9:40 am". Leave it out for a plain
        timer and you will just tell the owner it went off.
    in_minutes:
      type: number
      description: >-
        For set: how many minutes from now, e.g. 20 for "in 20 minutes", 90 for "in an hour
        and a half". Use this or at, not both.
    at:
      type: string
      description: >-
        For set: a time in the owner's own timezone, either a clock time ("17:30", "5:30pm",
        the next one to come) or an ISO date-time ("2026-12-24T09:00"). Use this or
        in_minutes, not both.
    every_minutes:
      type: integer
      description: >-
        For a repeating set: minutes between each one, 15 to 1440 (a day), e.g. 60 for
        "every hour". Give times with it. The first goes off at in_minutes or at, or one gap
        from now when neither is given. Only when the owner asks for a repeat.
    times:
      type: integer
      description: >-
        For a repeating set: how many in all, 2 to 24, the last within 30 days. Work it out
        from what the owner said ("every hour until 4:30" from 9:00 is 8).
    id:
      type: string
      description: For cancel, the reminder's id (its first 8 characters are enough).
  required: []
examples:
  - {message: "Take the pizza out", in_minutes: 12}
  - {message: "Checking the launch time", in_minutes: 60, prompt: "web_search the Starship launch window again and tell the owner if it moved from 9:40 am."}
  - {message: "Call the vet about Boss", at: "9:00am"}
  - {message: "Starship hourly update", at: "9:00am", every_minutes: 60, times: 8, prompt: "web_search the Starship launch status and post the update card."}
  - {action: list}
  - {action: cancel, id: "3f2a9c1e"}
---
Set a reminder, at most 30 days ahead. When it goes off, the owner's phone shows
the message (tapping it opens this chat) and you get a new turn in this chat to act on your
prompt; if a turn is already running here, yours starts when it ends. Use it when the owner
says "remind me", "tell me in 20 minutes" or "ping me at 5", and to come back
to work that has to wait minutes or longer (a site that rate-limits you for a while, a render
that will take a long time). For a pause of seconds inside this turn, use wait instead. Write
the prompt so your later self can act without this turn's context: name the ids, urls and
the next step. Confirm the time back to the owner in their own zone, as the result gives it.
When the owner asks for one "every hour" (or every N minutes, or daily), set ONE repeating
reminder with every_minutes and times instead of many one-offs; each occurrence runs your
prompt in its own turn, and cancelling its id stops the rest. Fit the whole ask into that
one: a reminder's own turn can't start a new repeat, so never promise to set it again later.
A reminder is for telling the owner something at a time. For work to do more than an hour from
now (check back on something, redo a search, follow up on a job), use future_task instead: it
runs in this chat, counts where the owner can see it, and tells the owner when it is done. A
reminder more than a day out takes a prompt of one line at most.

When the owner asks for a timer ("set a timer for 12 minutes") or an alarm ("wake me at
6:30"), use the alarm tool: a timer counts down on the phone and pops up once when it is
done, and an alarm rings until stopped. A reminder pops up once and gives you a turn.
