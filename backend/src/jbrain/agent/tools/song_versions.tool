---
name: song_versions
version: 1
permission: web
side_effecting: true
cost_class: cheap
params:
  type: object
  properties:
    music_id:
      type: string
      description: "The song: a music_id from this chat (its first 8 characters are enough), or the song's name as the owner calls it (\"Saturday Morning\"). Any of its versions finds them all."
    show:
      type: string
      description: "Play this version in the chat: its tag from the list (\"v3\") or its music_id. Leave out to list them."
    keep:
      type: string
      description: "Keep this version: star it and put it in the owner's songs. Its tag from the list (\"v2\") or its music_id. Only when the owner says which one to keep."
  required: [music_id]
examples:
  - {music_id: "Saturday Morning"}
  - {music_id: "0a1b2c3d", show: "v3"}
  - {music_id: "Saturday Morning", keep: "v2"}
---
The song page's Versions tab from chat. Every version of a song, oldest first, tagged v1, v2
and so on: the original, each re-render, part redone, mix of its stems and loop, what each one
changed, what it came from, its length, and whether it is starred or in the owner's songs.

`show` puts one version on a player card in the chat, so the owner can hear it beside another
(show two in a row to compare them). `keep` stars the version the owner picks and files it in
their songs; the others stay as they are. You cannot hear them: say what each one changed, not
which sounds better.
