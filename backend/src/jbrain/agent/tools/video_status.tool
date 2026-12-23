---
name: video_status
version: 4
permission: web
cost_class: cheap
params:
  type: object
  properties:
    video_id:
      type: string
      description: A video_id make_video gave in this chat (the full id or its first 8+ characters).
    wait_s:
      type: integer
      description: >-
        Optional. Wait up to this many seconds (0 to 1800, default 0) for the video to finish
        before answering. It returns the moment the render ends (made, failed or stopped), or
        early when the owner writes to you.
  required: [video_id]
examples:
  - {video_id: "6f1c2a9e"}
  - {video_id: "6f1c2a9e", wait_s: 1800}
---
Where a video make_video started in this chat now stands: still rendering (with its frames
so far), made, or failed and why. Without wait_s it returns at once; it shows no new card: the chat's card
already follows the render. A render runs on its own, so do other work while it renders.
When you need the finished video before going on (to watch it, or to say it is done), call
this with `wait_s` (up to 1800) and it waits until the render ends: no reminder or loop of
`wait` calls needed. If the owner writes meanwhile it returns at once; read the note, then
call it again if you still need the video.
A made video carries `audio`: its loudness (`lufs`, aimed at `target_lufs`), `true_peak_dbtp`,
and `ok` with `notes` when it came out off target, loud somewhere (with the time) or over the
peak ceiling. When it isn't ok, fix the page (a quieter trim, a volume lane over that stretch)
and render again; tell the owner the sound was checked only when it is.
A made video's answer also names what the automatic checks found (silent, too loud or
clipping, shorter or longer than the page declares, black at the start or end). Before you
tell the owner a video is done, watch it once with `watch_video` at its defaults, then fix
or flag what you saw and what the checks found.
