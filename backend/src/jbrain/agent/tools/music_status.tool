---
name: music_status
version: 1
permission: web
cost_class: cheap
params:
  type: object
  properties:
    music_id:
      type: string
      description: A music_id generate_music or edit_music gave in this chat (the full id or its first 8+ characters).
  required: [music_id]
examples:
  - {music_id: "6f1c2a9e"}
---
Where a track generate_music or edit_music started in this chat now stands: still rendering
(with how far), made (with its length, frame, silences and, for a song, which lyric lines were
sung), stopped, or failed and why. It returns at once and shows no new card; the chat's card
already follows the render. When you need the finished track before going on, wait 30 to 120
seconds with `wait` and check again.
