---
name: video_status
version: 2
permission: web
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
Where a video make_video started in this chat now stands: still rendering (with its frames
so far), made, or failed and why. It returns at once and shows no new card; the chat's card
already follows the render. A render runs on its own, so do other work while it renders.
When you need the finished video before going on (to watch it, or to say it is done), wait
30 to 120 seconds with `wait` and check again.
A made video carries `audio`: its loudness (`lufs`, aimed at `target_lufs`), `true_peak_dbtp`,
and `ok` with `notes` when it came out off target, loud somewhere (with the time) or over the
peak ceiling. When it isn't ok, fix the page (a quieter trim, a volume lane over that stretch)
and render again; tell the owner the sound was checked only when it is.
