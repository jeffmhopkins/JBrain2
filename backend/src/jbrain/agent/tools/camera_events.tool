---
name: camera_events
version: 1
permission: web
cost_class: standard
params:
  type: object
  properties:
    camera:
      type: string
      description: One camera, by the name the owner gave it in Settings. Omit it for every camera this chat may use.
    minutes:
      type: integer
      description: The last this many minutes, up to now (default 60, at most 10080, a week). Ignored when since is given.
    since:
      type: string
      description: The window's start, ISO 8601 ("2026-12-23T13:00"); a time with no offset is the owner's time zone.
    until:
      type: string
      description: The window's end, ISO 8601; default now.
    outcome:
      type: string
      description: 'Which events: any (default), alerts (told the owner or woke jerv), not_dropped, dropped, logged, notify, wake.'
    show:
      type: array
      items:
        type: string
      description: Event ids from a listing whose stills to see, at most 4 per call.
    limit:
      type: integer
      description: At most this many events listed, newest kept (default 100, at most 200).
  required: []
---
List the motion the owner's cameras recorded in a time window: for each event its time,
camera, zone, what was seen (person, vehicle, animal, motion), what came of it (dropped and
why, logged, told the owner straight away, woke jerv and what jerv decided) and whether a
still was kept. Use it to look back ("anything at the gate this afternoon?") and for a
scheduled review of the last hour.

To look at some of them, call again with the same window and `show` set to up to 4 event
ids: their stills come back attached when you can see pictures, otherwise as image_ids for
analyze_image. Dropped motion keeps its still only for a day.

Only cameras switched on in this chat are read (a scheduled task with its Cameras group on
has them all for its run); naming one that is off asks the owner with a card. It reads the
record only: to see what a camera sees now, use camera_look.
