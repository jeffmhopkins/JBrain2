---
name: stop_music
version: 1
permission: web
side_effecting: true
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
Stop a track generate_music or edit_music started in this chat that is no longer wanted: the
wrong prompt, lyrics or length, or one the owner asked you to stop. It frees the music model at
once for the render you do want; nothing of the stopped one is kept, and its card says it was
stopped. A track that already finished is not touched. Don't stop a render only to check on
it: that is `music_status`.
