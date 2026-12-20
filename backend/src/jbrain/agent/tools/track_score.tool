---
name: track_score
version: 2
permission: web
side_effecting: false
cost_class: cheap
params:
  type: object
  properties:
    music_id:
      type: string
      description: "A YuE2 song from this chat (a generate_music or edit_music result; its first 8 characters are enough), or the song's name as the owner calls it for one made on the Music screen."
  required: [music_id]
examples:
  - {music_id: "0a1b2c3d"}
---
The ABC score a YuE2 song was written from: its tempo, metre and key lines, then the melody with
its chord names in quotes and its words on `w:` lines under the notes. Read it before changing
notes or chords with edit_music, and edit only the bars the owner asked about. ACE-Step tracks
(standard or xl) have no score.
