---
name: location_history
version: 5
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
    from:
      type: string
      description: ISO date (YYYY-MM-DD), the first local day to read. With from or to, the window is those whole days (up to 31) instead of `hours`.
    to:
      type: string
      description: ISO date (YYYY-MM-DD), the last local day to read. Optional; defaults to today.
    to_pad:
      type: string
      description: A pad file name ending .csv, e.g. "drive.csv". Writes every fix there as CSV instead of answering, and returns only the file's columns and row count, for run_python (pad true) to analyze with pandas. Posts no map.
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

For travel analysis (speeds on a drive, time stopped, gaps), pass `to_pad` and work on the file in
run_python with `pad: true`: one row per fix (columns time, lat, lon, speed_mps, course_deg,
accuracy_m, altitude_m, battery_pct, gap_s, step_m; step_m and gap_s are meters and seconds since
the fix before, so step_m / gap_s is a speed where speed_mps is empty). The phone saves a fix about
every 2 seconds while moving, so one day is a few thousand rows; a pad file holds about two to
three days, so read a longer span as several files with from/to. lat and lon are there only in a
chat that holds no tool off the box (a Brain chat); elsewhere the file has none. Filter by them in
the code, and never write them into your answer: name the place instead.
