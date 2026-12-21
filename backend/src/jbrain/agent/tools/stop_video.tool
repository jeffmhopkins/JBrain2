---
name: stop_video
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
examples:
  - {video_id: "6f1c2a9e"}
---
Stop a render make_video started in this chat that is no longer wanted: one started from a
page you have since fixed, the wrong recipe or size, or one the owner asked you to stop. It
frees the renderer at once for the render you do want; nothing of the stopped one is kept,
and its card says it was stopped. A video that already finished is not touched. Don't stop
a render only to check on it: that is `video_status`.
