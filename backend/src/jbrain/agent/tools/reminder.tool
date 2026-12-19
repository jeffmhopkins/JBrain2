---
name: reminder
version: 1
permission: web
side_effecting: true
params:
  type: object
  properties:
    action:
      type: string
      enum: [set, list, cancel]
      description: >-
        set (the default) makes a timer or reminder; list shows the ones still waiting in
        this chat; cancel takes one back by its id.
    message:
      type: string
      description: >-
        For set: the words the owner sees when it goes off, short and specific, e.g. "Take
        the pizza out" or "Call the vet about Boss".
    prompt:
      type: string
      description: >-
        For set: what YOU should do when it goes off, written for yourself with the ids and
        details you will need, e.g. "Retry fetch_image on the 3 Wikimedia images still
        missing (urls ...), then add them to the cheetah video". Leave it out for a plain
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
    id:
      type: string
      description: For cancel, the reminder's id (its first 8 characters are enough).
  required: []
examples:
  - {message: "Take the pizza out", in_minutes: 12}
  - {message: "Retrying the cheetah images", in_minutes: 10, prompt: "Retry fetch_image on the 3 images that got 429s: <urls>. Then carry on with the video."}
  - {message: "Call the vet about Boss", at: "9:00am"}
  - {action: list}
  - {action: cancel, id: "3f2a9c1e"}
---
Set a timer or a reminder, at most 30 days ahead. When it goes off, the owner's phone shows
the message (tapping it opens this chat) and you get a new turn in this chat to act on your
prompt; if a turn is already running here, yours starts when it ends. Use it when the owner
says "remind me", "set a timer", "tell me in 20 minutes" or "ping me at 5", and to come back
to work that has to wait minutes or longer (a site that rate-limits you for a while, a render
that will take a long time). For a pause of seconds inside this turn, use wait instead. Write
the prompt so your later self can act without this turn's context: name the ids, urls and
the next step. Confirm the time back to the owner in their own zone, as the result gives it.
