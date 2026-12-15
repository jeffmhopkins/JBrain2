---
name: track_lyrics
version: 1
permission: web
side_effecting: false
cost_class: cheap
params:
  type: object
  properties:
    music_id:
      type: string
      description: "The music_id of a sung track from this chat (a generate_music result); its first 8 characters are enough."
    words:
      type: boolean
      description: "Also list every word the speech recognizer heard, with its start and end time and confidence (optional; long). Leave it out unless you need word-level timing, e.g. for captions or a lyric video."
  required: [music_id]
examples:
  - {music_id: "0a1b2c3d"}
  - {music_id: "0a1b2c3d", words: true}
---
Which lyric lines a sung track actually sang, and when. After generate_music renders a song,
the box transcribes it with its speech recognizer and lines the heard words up against the
lyrics; the language model settles the doubtful lines. ACE-Step can drop or change lines
without a word, so this is how you know the song is complete.

Returns the share of lines sung, then one row per lyric line: its section, status (sung,
changed or skipped), start and end time (m:ss.s), the recognizer's confidence, and the words it
heard. With `words`, every heard word with its own times, for captions, a lyric video or
timing a scene to a line.

If the check is still running (about a minute for three minutes of music) it waits up to a
minute and a half, then asks you to call again. Recognition of sung words over music is
imperfect: a "changed" line with heard words that sound like the lyric was most likely sung.
When lines were skipped and the owner wants the whole song, offer another take with a new
seed.
