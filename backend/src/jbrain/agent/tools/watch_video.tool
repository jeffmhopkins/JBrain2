---
name: watch_video
version: 5
permission: web
cost_class: expensive
# NOTE: no JSON-Schema `enum` below (gpt-oss's grammar path segfaults on one; see
# canvas.tool). Allowed values live in the descriptions; the handler validates them.
params:
  type: object
  properties:
    video_id:
      type: string
      description: A video_id make_video gave in this chat (the full id or its first 8+ characters).
    source_attachment_id:
      type: string
      description: Instead of video_id, the id of a video the owner attached in this chat (from its "[attached video …]" line).
    start_s:
      type: number
      description: Where to start, in seconds of the video (default 0).
    end_s:
      type: number
      description: Where to stop, in seconds of the video (default its end).
    fps:
      type: integer
      description: Frames per second of the video to see, 1 to 8 (default 4).
    size:
      type: string
      description: "low (480 px frames, 16 to a picture; the default), medium (960 px, 4 to a picture) or full (one frame per picture, up to 1920 px)."
examples:
  - {video_id: "6f1c2a9e"}
  - {video_id: "6f1c2a9e", start_s: 11.5, end_s: 14.5, size: "full"}
  - {source_attachment_id: "0b7e4c1d-0000-4000-8000-000000000001", start_s: 20, end_s: 23, fps: 8, size: "medium"}
---
Watch a video yourself: a render from this chat (video_id) or one the owner attached
(source_attachment_id). You get the span as a clip you look at directly (or, on an engine
that takes no clip, as the clip's pictures in order). The clip is frames only; what is said
in the span comes with it as a timed transcript (when the box can transcribe), so you know
the speech without hearing it.

What a watch cannot show: whether a puppet's mouth matches its voice. You see no sound,
and at these frame rates a mouth shape lasts a frame or two, so never tell the owner a
puppet's lip sync is right. Say what you could check (the puppet on screen, its mouth
moving while a line plays) and that the sync is theirs to judge by ear.

How to watch: first the whole video at the defaults (low size, 4 fps), to find what looks
off (a bad cut, a jump, clipped text). Then watch just a few seconds around it again at
full size, or at a higher fps for fast motion, to see it clearly.

Limits, per watch: low at 4 fps fits about 120 s, medium about 30 s, full about 7 s (about
3.5 s at 8 fps); as pictures, about half of each. For a longer video ask for a lower fps or
watch it in parts. Each turn holds two watches' worth and each chat 8 watches an hour; a
span that does not fit is refused with what does, never cut short. The result says how a
frame maps to the video's time (at low and medium each frame is a grid of consecutive
moments); go by that, not the clip's own timestamps. What you are shown stays in the
chat until its history is compacted.
