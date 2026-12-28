---
name: generate_music
version: 10
permission: web
side_effecting: true
cost_class: expensive
# NOTE: no JSON-Schema `enum` below (gpt-oss's grammar path segfaults on one; see
# canvas.tool). Allowed values live in the descriptions; the handler validates them.
params:
  type: object
  properties:
    prompt:
      type: string
      description: "Comma-separated style tags, in this order: genre, mood, instruments, timbre, era or reference, production, rhythm (e.g. \"ambient, sci-fi, calm, warm analog pads, distant chimes, soft sub pulse, spacious reverb, slow evolving\"). Never put BPM, key or time signature here: they have their own arguments."
    seconds:
      type: number
      description: "Length in seconds, 10 to 480 (default 60; for a song, leave it out and the length is sized to the lyrics). It renders at about 2x real time once warm, so 60 s takes about 30 s. Very long tracks (past 4 min) can repeat or wander, and the box may refuse one that will not fit beside the language model."
    bpm:
      type: integer
      description: "Tempo, 40 to 200 (optional; default 90). Ambient beds sit around 60-90, tension 100-130, combat 130-170."
    key:
      type: string
      description: "Key as a root and major or minor, like \"D minor\", \"F# major\" or \"Bb minor\" (optional; default D minor)."
    time_signature:
      type: string
      description: "Beats per bar: 2 (2/4), 3 (3/4), 4 (4/4, the default) or 6 (6/8). Optional."
    lyrics:
      type: string
      description: "Words to sing, with section tags on their own lines: [Intro], [Verse], [Pre-Chorus], [Chorus], [Bridge], [Outro] (a hyphen adds a cue, e.g. [Chorus - anthemic]). Leave out for an instrumental. Name the voice in the prompt (e.g. \"female breathy vocal\"). Only when the owner asks for a song."
    title:
      type: string
      description: "The song's name as a record would print it, 1 to 5 words in Title Case (e.g. \"Swamp Puppies\", \"Neon Overpass\"): from the hook or chorus of a song, or an evocative name for an instrumental. Never a genre description. Always give one."
    language:
      type: string
      description: "The lyrics' language as a code: en (default), es, fr, de, it, pt, ja, ko, zh, and most others ACE-Step knows."
    model:
      type: string
      description: "Usually leave it out: a song with lyrics goes to yue2 (YuE2, the best singing) and anything else to standard (ACE-Step, fast). Name yue2 when the owner isn't happy with an ACE-Step song (a voice, words or structure that miss what they asked for) or asks for YuE2, but never for an instrumental: YuE2 sings even with no lyrics, so it is refused without them. Name xl (ACE-Step's bigger, richer, slower model) when they ask for it, and for the next take of an instrumental that missed; standard to keep a song on ACE-Step. A model the owner switched off in Settings is refused; generation_models says which are on."
    seed:
      type: integer
      description: Reuse a seed from an earlier track to keep its take while changing the prompt; pass that track's model too, since a seed is a take only on the same model (optional; omitted = random).
  required: [prompt]
examples:
  - {prompt: "ambient, sci-fi, starport, calm, warm analog pads, distant PA chimes, soft sub pulse, spacious reverb, cinematic", title: "Last Shuttle Out", seconds: 90, bpm: 84, key: "D minor"}
  - {prompt: "orchestral, tense, suspenseful, low strings ostinato, taiko hits, brass swells, dark cinematic, driving", seconds: 60, bpm: 120, key: "C minor"}
  - {prompt: "chiptune, upbeat, adventurous, square-wave lead, arpeggiated bass, 8-bit drums, retro video game"}
  - {prompt: "indie folk, warm, nostalgic, acoustic guitar, soft piano, male gentle vocal, intimate recording", lyrics: "[Verse]\nThe kettle sings, the morning's slow\n[Chorus]\nStay a while, don't go", title: "Stay a While", seconds: 75}
---
Compose a track on the owner's own box (instrumental, or a song when you pass `lyrics`) and
show it in the chat as a player card (play, seek, loop, download). The card offers Add to
library: a chat track joins the Music library only when the owner adds it.

**Which engine.** Leave `model` out and the box picks: ACE-Step 1.5 for instrumentals, beds and
loops, and YuE2 for a dedicated song with lyrics (when YuE2 is installed and switched on, and
the song is in English or Chinese, at most 360 s and in 4/4; otherwise ACE-Step). If the owner
says an ACE-Step track misses what they asked for (the singing, the words, the structure, the
feel), make the next take of a song with `model: yue2` rather than another ACE-Step seed.

**Instrumentals are ACE-Step's.** YuE2 always plans a sung melody and sings it, even with no
lyrics, so it cannot be trusted for a bed, a loop or background music: an instrumental that
missed goes to `xl` next, never YuE2. If the owner asks for an
instrumental on YuE2, tell them it would come out sung.

**ACE-Step 1.5** (`standard`, or `xl`) renders beside the language model at about twice real
time once warm; the first one loads the model (~15-30 s more).

**YuE2** writes a score (melody, chords and words in ABC) and sings it, at about real time. It
chooses its own length up to 360 s, so leave `seconds` out unless the owner set a maximum. It
sings only English (`en`) or Chinese (`zh`), its score sets the meter, and `bpm` and `key` are
hints. A YuE2 song can be changed afterwards with `edit_music` (style, words or score) and read
with `track_score`. `make_loop` doesn't take it.

**Good at:** video-game and film-style background music, ambient beds and drones, moods for a
scene (calm, tension, combat, exploration), and most genres (orchestral, synthwave, lo-fi,
chiptune, folk, electronic, jazz). Background and RPG music should stay instrumental; sing
only when the owner asks for a song.

**Writing the prompt.** Tags, not sentences or instructions. Cover several dimensions: a
genre, a mood, two or three instruments, a timbre or texture word (warm, gritty, airy), and a
production word (spacious reverb, lo-fi, cinematic), and for a song the voice. Put the tempo, key and meter in their own
arguments, never in the prompt.

You cannot hear the result. Describe it from what you asked for, and offer a new seed or a
changed prompt if the owner wants another take. If the box is short on memory the tool refuses
with the numbers and nothing is unloaded: tell the owner, and offer a shorter track.

A song needs room for its words: about two bars a sung line. ACE-Step silently drops lines that
do not fit, so a `seconds` too short for the lyrics is refused with the length they need; leave
`seconds` out for a song unless the owner asked for a length.

In a chat the tool returns as soon as the render starts: its card follows the render and
becomes the player, and the owner is notified when it is done. Do other work meanwhile, check
on it with `music_status`, and when you need the finished track (to use it in a video, or to
say it is done) call `music_status` with `wait_s` to wait until it is made. End one that is no longer wanted (a wrong
prompt, or the owner says stop) with `stop_music`.

Once a sung track is done the box listens to it (about another minute for three minutes of
music), and `music_status` then says what share of the lyric lines were sung and names any it
skipped. When lines were skipped, tell the owner which, and offer another take before calling
the song done.
