# Face ID: the GrowBot knows whose face it sees

> **Status:** In progress · **Last verified:** 2026-12-24 · **Waves:** F1✅ F2◻️ F3◻️

Jeff (2026-12-24), after trying the Voices tab: *"let's add a profile picture for each of those
people. Make it so that the robot can also request that profile picture if it wants so it can
compare the picture of the profile to a picture it just took"*, then *"maybe it's faster to use
another API that can do image comparison … I'm not sure if that's like a huge ram or processing
intensive task"*.

## 1. What it is

The box's vision model can take several pictures in one call (jerv's `compare_images` sends up
to six), but asked "is this the same person" it goes by hair, clothes and glasses, and it is
the slowest thing on the box. A face matcher is the right tool, and it is small:

- **YuNet** (already in `rapidocr` for the cameras and the crop lane) finds each face and its
  five landmarks.
- **SFace** (opencv_zoo, Apache-2.0, 37 MB ONNX) aligns the face on those landmarks and makes
  its print, 128 numbers; two photos of one face score close. OpenCV's `FaceRecognizerSF` runs
  both, so it is one baked file and no new dependency.

Measured on a 2.6 GHz Xeon, two threads: 22 ms a face for the print, 20 ms for YuNet on a 640×480
frame. On LFW (60 people with six or more photos, one photo each to teach, five to test): every
one of the 300 test faces named its person, a person's own faces scored 0.66 on average (0.49 at
the fifth percentile), and 99% of the scores against someone else stayed under 0.29 (the
highest, 0.45). At OpenCV's own 0.363 bar, none of a person's faces fell under it and 0.07% of
strangers cleared it. LFW is adults' press photos: children, siblings and the robot's phone
across a room are F2's field checks.

## 2. How a turn learns whose face it sees (F1)

1. **The photo.** A person's sheet on the Voices tab has *Add a photo* (camera or library).
   The PWA turns it upright and shrinks it to 512 px (`frontend/src/voicePhoto.ts`) and `PUT`s
   the JPEG to `/api/growbot/voices/{id}/photo`. The api asks the sidecar's `/faces/prints` for
   its faces, refuses a photo with none in words (422), and keeps the JPEG with its largest
   face's print on the person's row (migration 0380: `photo`, `face_print`, `photo_at`, all or
   none). `GET` serves it (`Cache-Control: private, no-store`), `DELETE` takes both away.
2. **The turn.** When a creature's turn carries a picture, the model lane
   (`api/growbot_llm.py` `_faces`, `jbrain.growbot.faces`) takes the newest one (the last
   picture of the last user message; a turn with none is left alone, so an old look is never
   news), asks `/faces/prints`, and scores its three largest faces against every photo's
   print. A face is named at 0.363 or more and 0.05 clear of the runner-up, the two sisters'
   case. Between 0.25 and the floor it is a maybe.
3. **The line.** One text part is added after that message's own parts: *"the faces in your
   newest look: Jeff's face, one you know; a face that may be Quorra's (their photo is the next
   picture) (told apart by the face alone, so not certain)"*. A maybe's photo follows it as a
   picture, which is the robot "requesting the profile picture to compare": the box hands it
   over exactly when the face alone can't settle it, and the vision model, now told whom to
   compare, judges the two side by side. Nothing ahead of that message changes, so the cached
   prefix holds.
4. **Never in the way.** The whole step has 1.5 s; no photos (checked first, so the sidecar
   is not woken), no sidecar, a slow sidecar or an unreadable picture leave the turn as it came,
   and so does a face line or photo that would push the turn past its slot. The sidecar shrinks
   a picture to 1280 px before its nets see it. The next turn's history carries the look without
   the line, so its cached prefix ends at that look: a short re-read, accepted. Warm-ups (a turn read ahead while the person
   talks) and debug replays skip it. The call log keeps what was found as `request.faces`
   (`{faces, named, maybe, strangers}`: names only, never a print or a picture).

The photo names a person as closely as a voiceprint does: it rides 0379's owner-only row under
RLS, every persona shares it, and no agent tool, RAG or wiki ingest reads it. A debug token
scores any picture with `POST /api/debug/growbot/faces/identify` (each face's box, its name or
maybe, and every photo's score), so matching can be checked with no terminal.

## 3. Waves

- **F1 ✅ — photos and the face line.** SFace baked into `rapidocr` and served at
  `/faces/prints`; migration 0380; the photo routes and the debug identify; the lane's face
  line and the maybe's photo; the person sheet's *Add a photo* / *Change photo* / *Remove*
  (two taps), and each person's photo in their disc on the list.
- **F2 ◻️ — the field checks.** The children's faces, the two sisters against each other, and
  the robot's phone at a few metres, scored with the debug identify; then tune the floor, the
  near band or the margin.
- **F3 ◻️ — Dave asks on his own.** A way for the creature to ask for a person's photo itself,
  as upstream's visual memories ask for their saved views, when F2 shows the maybe band is not
  enough.

## 4. Decisions

- **Face ID is never an authentication factor.** A photo held up to the camera names its
  person. The line says *not certain* and nothing on the box unlocks by face.
- **The print, not the vision model, decides.** The model only sees the photo when the print
  says maybe, so a confident match costs no extra picture tokens.
