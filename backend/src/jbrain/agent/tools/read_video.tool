---
name: read_video
version: 1
permission: web
side_effecting: true
cost_class: cheap
params:
  type: object
  properties:
    video_id:
      type: string
      description: A video_id make_video gave in this chat (the full id or its first 8+ characters).
  required: [video_id]
---
Read back a video made in this chat: its title, status, length, size and recipe, an outline
of its scenes (times and the assets each one shows) and the asset names, plus a fresh
draft_id of its page. To change the video, revise that draft with check_video edits and
render it with make_video; for a recipe video, make_video again with changed params is
simpler. The page itself is not returned.
