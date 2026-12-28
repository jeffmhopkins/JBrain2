---
name: location_query
version: 4
permission: read
domains: [location]
params:
  type: object
  properties:
    place:
      type: string
      description: A saved place name or address to aggregate the owner's fixes at (e.g. "Walmart", "Home").
    hours:
      type: number
      description: The window to look back over, in hours (default 24, max 744 ≈ 31 days).
    radius_m:
      type: number
      description: Match radius around the place in meters when it has no saved fence (default 150, max 50000). With to_pad, a smaller radius than the fence narrows the export (e.g. 40 for one intersection).
    show:
      type: boolean
      description: Show the owner the fixes there as a map card (default false). Set true only when a map helps the answer.
    from:
      type: string
      description: ISO date (YYYY-MM-DD), the first local day to read. With from or to, the window is those whole days (up to 31) instead of `hours`.
    to:
      type: string
      description: ISO date (YYYY-MM-DD), the last local day to read. Optional; defaults to today.
    to_pad:
      type: string
      description: A pad file name ending .csv, e.g. "drive.csv". Writes every fix there as CSV instead of answering, and returns only the file's columns and row count, for run_python (pad true) to analyze with pandas. Posts no map.
  required: [place]
---
Answer an aggregate question about the owner's own device at a place over a time
window — how many fixes there, the battery range, the mean accuracy (e.g. "battery
at Walmart last night"). OWNER-ONLY: location is owner-only and a chat without the location domain is refused. The place resolves to a saved fence first; on a miss
it forward-geocodes the text on-box (a local read, never sent off the box). Requires
the owner's device to be linked. Returns the place name and the aggregate numbers
(plus a map card with show=true) — never a coordinate in the text.

For analysis of the passes through one spot (how long the owner waits at a light, speeds through
it), pass `to_pad` with a saved place and work on the file in run_python with `pad: true`: one row
per fix inside the radius (the location_history columns, lat and lon in a Brain chat, plus dist_m,
east_m and north_m, meters from the place's center in whole meters, east and north positive; Jerv
gets dist_m alone). A run of rows with small gap_s is one pass; a gap of minutes starts the next.
Up to 31 days a call. For a spot that isn't a saved place, a Brain chat can export location_history
and filter on lat/lon in the code; elsewhere the owner saves it first (save_place, or Add place on
the Location screen). Never write a coordinate into your answer.
