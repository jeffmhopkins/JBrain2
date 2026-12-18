---
name: edit_music
version: 2
permission: web
side_effecting: true
cost_class: expensive
# NOTE: no JSON-Schema `enum` below (see canvas.tool). The handler validates the values.
params:
  type: object
  properties:
    music_id:
      type: string
      description: "The YuE2 song to change: a music_id from generate_music or edit_music in this chat (its first 8 characters are enough)."
    style:
      type: string
      description: "The whole new style tags, when the sound changes: instruments, voice, mood, production (e.g. the song's own tags plus \"no drums\" or \"acoustic guitar instead of piano\"). Leave out to keep the song's own."
    score:
      type: string
      description: "The whole edited ABC score, when notes or chords change: read it with track_score, change only what was asked (a melody line, a chord, a bar), and pass all of it back. Leave out to keep the song's own."
    lyrics:
      type: string
      description: "The whole new lyrics, with their section tags, when words change. Leave out to keep the song's own."
    section:
      type: string
      description: "Re-render only this section, cut into the song on its bar lines: a lyric tag like \"chorus\", \"verse 2\" or \"bridge\". The rest of the song stays exactly as it was. Leave out (and leave out start and end) to render the whole song again."
    occurrence:
      type: integer
      description: "Which time the section is sung, from 1 (default 1): \"the second chorus\" is section chorus, occurrence 2."
    start:
      type: number
      description: "Re-render only from this second (with `end`), instead of a section: the owner's own times, like 30 to 50. Widened to whole bars."
    end:
      type: number
      description: "Where that stretch ends, in seconds (with `start`)."
    key:
      type: string
      description: "Move the song to another key: a key name that keeps it major or minor (\"E minor\", \"Bb\"), or semitones (\"+2\" up a tone, \"-3\"). The score is transposed for you: don't pass a transposed `score`."
    tempo:
      type: integer
      description: "The new tempo in quarter-note beats a minute (40 to 200). Set in the score for you."
    longer:
      type: integer
      description: "Bars to add at the end (1 to 32; \"make it longer\" is 8). The song up to its old end stays the exact take. Alone, the new bars are the song's closing bars again as an instrumental tag; for an outro with its own melody, also pass the whole `score` with those bars written at its end. Never with `key`, `tempo`, `section` or `start`."
  required: [music_id]
examples:
  - {music_id: "0a1b2c3d", style: "indie pop, warm, piano, female breathy vocal, intimate, no drums"}
  - {music_id: "0a1b2c3d", section: "chorus", occurrence: 2, style: "indie pop, warm, piano, female breathy vocal, intimate, slower, sparse"}
  - {music_id: "0a1b2c3d", start: 30, end: 50, score: "X:1\nT:Stay\nM:4/4\nL:1/8\nQ:1/4=88\nK:Dm\n..."}
  - {music_id: "0a1b2c3d", key: "+2", tempo: 96}
  - {music_id: "0a1b2c3d", longer: 8}
---
Change a YuE2 song and keep the rest of it: the one tool for every change the owner asks of a
song YuE2 made. A YuE2 song is written from an ABC score (melody, chords, words) and played in
a style (instruments, voice, sound). This renders a new version from that score with the same
seed, changing only what you pass: `style` for the sound ("remove the drums", "make it
acoustic"), `score` for notes and chords, `lyrics` for words, `key` and `tempo` to move it to
another key or speed. Pass every change the owner asked for in one call; never split one
request into several edits.

With `section` (or `start` and `end`), only that stretch is rendered again and cut into the
song on its bar lines, so everything outside it is the exact take the owner already has.
Without one, the whole song is rendered again from the same score and seed: close to the
original, not identical, because every note is played anew. `longer` is the other way to keep
the take: the song up to its old end is kept as it is and the new bars are cut on after it.

The result is a new track linked to the one it came from; the original stays. It takes about
real time for the song's length. Only YuE2 songs have a score; for an ACE-Step track (standard
or xl), make a new one with generate_music.
