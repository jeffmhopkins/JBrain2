# GrowBot clips: Dave watches a moment, not one picture of it

> **Status:** Shipped 2026-12 · W1–W3 in #2907, #2911 and the PR that packs the page's clips · **Superseded-by:** —

The owner's ask (2026-12-25): "Dave can see pictures, but maybe he needs to be able to capture
low resolution video when he's interested in a dynamic event?" A still answers what is there; a
clip answers what just happened. Built in `growbot/patches/growbot-clip.js`, wired by
`apply.py` `CLIP_PATCHES`, tested in `backend/tests/unit/test_growbot_clip.py`.

## What was measured (box, Gufo, 2026-12-26)

A made-up 4 s clip (a red ball rolls across a living room, hops near the couch, drops at the
right), sent through the creature's lane (`debug-connect.sh growbot-replay`), each call cold:

| Sent | Prompt tokens | Prefill | Answer |
|---|---|---|---|
| 1 frame (the last) | 147 | 0.7–1.0 s | "rolled across the floor": made up, a still cannot show it |
| 4 frames | 381 | 0.3 s | left to right |
| 8 frames, 320 px | 693 | 0.5–2.2 s | left to right, the hop, off the right |
| 16 frames, 320 px | 1,317 | 1.3–4.0 s | left to right |
| 8 frames, 160 px | 693 | 0.5 s | left to right, missed the hop |
| contact sheet, 8 tiles | 212 | 1.0 s | left to right |

- About 65 tokens a 320 px frame with its label, and about 0.15 s of prefill. A 160 px frame
  costs the same, because the engine scales small pictures up to its floor, so a clip stays at
  the eye's 320 px.
- A warm creature turn with one picture was 1.1 s at the median (call log, 24 h, 58 turns), so
  8 to 12 frames keep a turn at about 1.5 to 3 s. 16 frames reached 4 s and answered no better.
- One synthetic clip is thin evidence on quality; real clips from the robot are W1's field check.

## The design (W1, W2)

- **The ring.** While the eye is open and the page shows, each camera tick (`camTick`, 250 ms,
  500 ms on low power) adds a 320 px JPEG (240 px on low power) to a 4 s ring in page memory.
  The eye closing or the page hiding empties it.
- **Three triggers.**
  - *Motion*: the 48x36 frame difference passes 3 (the page's "big motion" line), and the
    picture's mean did not shift by most of that (a lamp switched on moves every pixel one
    way). Only while he is still (no gesture, walk, ride or carry, the phone's motion level
    under 0.8), awake, not dreaming, paused or in travel mode. At most one every 20 s with
    someone around (a detected face, or speech starting, in the last minute), every 2 minutes
    in an empty room (owner's pick, 2026-12-25). The clip runs 1.5 s before the jump and 1.5 s
    after it, so it holds the start of the event.
  - *Asked*: a person's "watch this", "look at this", "watch me", "keep watching" films the
    next 3 s.
  - *His own*: `"watch":true` in his reply films the next 3 s, at most once every 30 s, and
    never from a turn his own clip set off (no chains).
- **The turn.** A finished clip asks for a turn (a tick for motion, an event for the other two)
  with a moment line that says what the frames are, and asks again every 0.7 s for 12 s while
  turns refuse (one in flight, one just ran); then it is dropped. Whichever turn runs first
  takes it: its 4 to 12 frames, thinned evenly, replace that turn's stills, each labelled
  `[camera clip (eye) — frame k of n, s into s]`, the last with how long ago it ended. The
  labels open `[camera` so a lane that cannot see strips them with the pictures.
- **What is kept** (owner's pick, 2026-12-25). The frames live in page memory for that one
  request and are gone after it. The turn keeps one still of the clip in his looks
  (`growbot-looks.js`), as any picture he is sent, which a dream clears. The box's call log
  writes each picture as its size, as for every picture; Gufo's prompt cache holds the turn
  for a while, as for every still.

## W3: native video in the creature lane

Gufo's patch 0008 takes an `input_video` part as frames and pairs consecutive frames into one
image's worth of tokens, the way Qwen's vision tower was trained to see motion
(`GUFO_ENGINE_PLAN.md`, "Video input needs our patch").

- **The lane takes the part** (`api/growbot_llm.py`, #2911). A part
  `{"type":"input_video","input_video":{"frames":[...],"fps":4}}` passes only as 2 to 24 inline
  `data:image/...;base64,` frames at 0.5 to 8 fps, each under the picture cap, with no other
  key, so there is no container to decode and no URL the box would fetch. It is charged one
  picture per pair at that frame's size (`openai_slot_fit`), encoded at the creature's picture
  floor, and logged as its pair count and size (`growbot/calls.py` `redact_images`). Some
  clips go as stills instead: on a model whose engine cannot take a clip
  (`local_catalog.supports_video` and `video_as_frames`), on a turn admitted to such a model,
  and on a turn the engine refuses with Gufo's own "text or image_url" 400. A refused turn
  goes once more as stills, and the refusal stands for a while (`local_catalog.refuse_video`).
- **The page's clips are packed on the box** (`_packed_clips`). The page still sends a clip as
  a label and a picture per frame. Every other brain, and the page's blind-lane strip, depend
  on `image_url` parts, so the page stays as it is. On an engine that takes clips, the lane
  finds a whole clip in order by its labels and sends it as one label and one clip part, at
  the clip's own rate. This runs after the face naming, which reads the clip's last frame as
  it does any picture. Anything that is not a whole clip in order stays as stills.

### Measured (box, Gufo with patch 0008, 2026-12-26)

The same synthetic clips through `growbot-replay`, each cold. Prefill is the engine's.

| Clip | Sent as | Prompt tokens | Prefill | Answer |
|---|---|---|---|---|
| ball rolls right, 8 frames | clip part | 380 | 0.33 s | left to right, off the right |
| same | 8 pictures | 800 | 0.46–0.53 s | left to right; once the hop |
| same, 12 frames | clip part | 528 | 0.36 s | left to right, the hop, ended right |
| same | 12 pictures | 1,179 | 0.72 s | the hop, off the right |
| ball goes right and back, 12 frames | clip part | 528 | 0.38–0.41 s | "started on the left, moved to the right, rolled back toward the left" |
| same | 12 pictures | 1,179 | 0.66–0.67 s | the same order |

A clip part costs less than half the tokens and about 40% less prefill, and it answers as well,
time order included. No `video_refused` was logged, which is also patch 0008's own box check.

## Open after this plan

- A field check on the real robot: a ball rolled past him, a "watch this".
- A pair whose two frames differ in size reaches Gufo, which refuses it. The page's frames are
  all one size.
