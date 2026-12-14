---
name: make_loop
version: 3
permission: web
side_effecting: true
cost_class: expensive
# NOTE: no JSON-Schema `enum` below (gpt-oss's grammar path segfaults on one; see
# render_html.tool). Allowed values live in the descriptions; the handler validates them.
params:
  type: object
  properties:
    source_music_id:
      type: string
      description: "The music_id of a track from this chat (a generate_music result) to cut the loop from. Give this OR prompt, not both."
    prompt:
      type: string
      description: "Style tags for a new track to render and loop, written as for generate_music (genre, mood, instruments, timbre, production). Give this OR source_music_id."
    bars:
      type: integer
      description: "Loop length in whole bars, 1 to 256 (optional). Omitted: the longest whole phrase (a multiple of 4) the track holds, or 32 bars for a new track. Game and scene music wants long loops (32 bars or more, a minute or several), so it does not repeat noticeably; short loops (4-8 bars) suit a chord bed or a sting."
    seconds:
      type: number
      description: "Loop length in seconds instead of bars (optional; bars wins if both are given). The tool turns it into the nearest whole 4-bar phrase at the tempo, so the loop never ends mid-phrase: 30 s at 72 BPM is 8 bars (26.7 s). Give this for a length in time and leave the arithmetic to the tool."
    bpm:
      type: integer
      description: "With prompt only: tempo, 40 to 200 (default 90). Ambient beds 60-90, tension 100-130, combat 130-170."
    key:
      type: string
      description: "With prompt only: key like \"D minor\" or \"F# major\" (default D minor)."
    time_signature:
      type: string
      description: "With prompt only: beats per bar, 2 (2/4), 3 (3/4), 4 (4/4, the default) or 6 (6/8)."
    model:
      type: string
      description: "With prompt only: standard (default) or xl (only when the owner asks for it or for best quality)."
    seed:
      type: integer
      description: "With prompt only: reuse a seed to keep a take (optional)."
  required: []
examples:
  - {source_music_id: "0a1b2c3d-0000-4000-8000-0000000000dd", bars: 8}
  - {prompt: "ambient, sci-fi, starport, calm, warm analog pads, distant chimes, soft sub pulse, spacious reverb", bpm: 84, key: "D minor"}
  - {prompt: "ambient, deep space, slow evolving pads, sub drone, airy shimmer, instrumental", bpm: 72, seconds: 30}
  - {prompt: "orchestral, tense, low strings ostinato, taiko pulse, dark cinematic, driving", bpm: 120, bars: 16}
---
Make a seamless loop: background music that repeats with no audible join, for a scene, a game
table or a menu. It cuts a whole number of bars at the track's own tempo, so it repeats on the
beat, and hides the join with a crossfade into what the band played next. It shows the loop as
a player card set to repeat, and stores it in the Music screen's library beside its track.

Loop an existing track from this chat with `source_music_id`, or give a `prompt` and it renders
a track sized for the loop first (about 30 s per minute of music, once warm), then cuts it from
the middle of that track, clear of its intro and its ending, so the loop never fades out and in.
Bar counts are best in whole 4-bar phrases (4, 8, 16, 32...). For a length in time, pass
`seconds` and the tool picks the phrase: do not work out bars yourself.
Loops are instrumental: say so in the prompt's style, and do not ask for vocals.

The result says whether the join scored clean and, if not, what is wrong with it in words to
pass on. Then offer another take (a new seed renders a different track) or a different length
cut from the same track (`source_music_id`, which costs no render). You cannot hear the loop: describe it from
the prompt.
