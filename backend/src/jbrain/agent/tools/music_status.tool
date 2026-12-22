---
name: music_status
version: 2
permission: web
cost_class: cheap
params:
  type: object
  properties:
    music_id:
      type: string
      description: A music_id generate_music or edit_music gave in this chat (the full id or its first 8+ characters).
    wait_s:
      type: integer
      description: >-
        Optional. Wait up to this many seconds (0 to 1800, default 0) for the track to finish
        before answering. It returns the moment the render ends (made, failed or stopped), or
        early when the owner writes to you.
  required: [music_id]
examples:
  - {music_id: "6f1c2a9e"}
  - {music_id: "6f1c2a9e", wait_s: 1800}
---
Where a track generate_music or edit_music started in this chat now stands: still rendering
(with how far), made (with its length, frame, silences and, for a song, which lyric lines were
sung), stopped, or failed and why. Without wait_s it returns at once; it shows no new card: the chat's card
already follows the render. When you need the finished track before going on, call this with
`wait_s` (up to 1800) and it waits until the render ends. If the owner writes meanwhile it
returns at once; read the note, then call it again if you still need the track.
