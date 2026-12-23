---
name: read_video
version: 2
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
draft_id of its page. The page is put in the pad as `video-<first 8 of the id>.html` (the
result names it) and the draft follows that file: `pad_edit` it, then `check_video
draft_id=...` alone, and render it with make_video. For a recipe video, make_video again with
changed params is simpler. The page itself is not returned.
