---
name: location_history
version: 3
permission: read
domains: [location]
params:
  type: object
  properties:
    subject:
      type: string
      description: The person or device whose history to map (e.g. "Jeff's phone"). Omit, or "me", for the owner's own device.
    hours:
      type: number
      description: How far back to look, in hours (default 24, max 744 ≈ 31 days).
    show:
      type: boolean
      description: Show the owner the trail as a map card (default false). Set true when they asked to see it or a map is the answer; leave it off when you only need the facts.
  required: []
---
Map a person or device's recent location history as a trail. OWNER-ONLY: location
is owner-only and a chat without the location domain is refused. The subject must be a
linked device (or a person whose device is linked); an unlinked or unknown subject
is reported as such. The answer leads with a prose summary (distance, time span, and
any GPS gaps spelled out in words), then the stops of 5 minutes or more: when, how
long, and the saved place it was at, else the map's shop beside it ("probably <name>
(<street, town>)", when that state's map is on the box: a guess from the nearest door, so
say it as one), else "an unsaved spot near <town>". That list is how to answer "where did
I go"; with show=true it also attaches a map card. A GPS
gap is never drawn across — the trail splits into separate legs where the phone went
quiet and turned up somewhere else (a quiet stretch where it sat still is not a gap). Returns names, times, and
distances only — never a coordinate (coordinates render only on the map).
