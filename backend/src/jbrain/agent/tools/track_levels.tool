---
name: track_levels
version: 1
permission: web
side_effecting: false
cost_class: cheap
params:
  type: object
  properties:
    music_id:
      type: string
      description: "The music_id of a track (a generate_music, edit_music or make_loop result; its first 8 characters are enough), or the song's name as the Music screen shows it."
    start_s:
      type: number
      description: "Look from this many seconds in (optional; default the start)."
    end_s:
      type: number
      description: "Look up to this many seconds in (optional; default the end)."
    step_s:
      type: number
      description: "Seconds per timeline row (optional; default 1 s, coarser when the span needs more than 90 rows; at least 0.1 s). Use a small step with start_s and end_s to zoom in on one stretch."
  required: [music_id]
examples:
  - {music_id: "0a1b2c3d"}
  - {music_id: "0a1b2c3d", start_s: 45, end_s: 60, step_s: 0.5}
---
How loud a track is over time, and where it is silent: what you read instead of listening.
A rendered track can stop its music early and fill the rest with silence while its length
still says the full time, so check before you use a track as a video's bed or call it done.

Returns the track's usual level and peak, every silence (start, end, how long, and whether at
the start, inside or at the end), where the music starts and stops, then a timeline: one row
per step with its loudness in dB against the track's usual level (0 is usual, -10 clearly
quieter, -45 or lower silence) and a bar. A fade shows as falling rows before the silence.

generate_music and edit_music already run this check and say when there is silence; call
this for the times, to zoom in on one stretch, or for a track from earlier. For deeper
analysis (beats, a spectrum, your own measure), run_python with `audio` gets the track as a
WAV file.
