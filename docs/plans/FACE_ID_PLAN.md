# Face ID: the GrowBot knows whose face it sees

> **Status:** In progress · **Last verified:** 2026-12-26 · **Waves:** F1✅ F1b✅ F2◻️ F3◻️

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
strangers cleared it. Taught from three photos instead of one (people with eight or more, the
same 300 tests), a person's own faces rose to 0.74 on average and 0.60 at the fifth percentile,
which is why a person keeps up to five (F1b). LFW is adults' press photos: children, siblings and the robot's phone
across a room are F2's field checks.

## 2. How a turn learns whose face it sees (F1)

1. **The photos.** A person's sheet on the Voices tab has a strip of up to five photos and
   *Add photos* (camera or library, several at once). The PWA turns each upright and shrinks it
   to 512 px (`frontend/src/voicePhoto.ts`) and `POST`s the JPEG to
   `/api/growbot/voices/{id}/photos`, one at a time so a photo with no face stops only itself.
   The api asks the sidecar's `/faces/prints` for its faces, refuses a photo with none in words
   (422), a sixth (409, before the sidecar is woken) and a print the sidecar got wrong (502), and keeps the JPEG with its largest
   face's print as a row of `app.growbot_voice_photos` (migration 0382, which moved 0380's one
   photo a person across). `GET …/photo` serves the newest (the person's disc), `GET` and
   `DELETE …/photos/{photo_id}` one by its id (`Cache-Control: private, no-store`).
2. **The turn.** When a creature's turn carries a picture, the model lane
   (`api/growbot_llm.py` `_faces`, `jbrain.growbot.faces`) takes the newest one (the last
   picture of the last user message; a turn with none is left alone, so an old look is never
   news), asks `/faces/prints`, and scores its three largest faces against each person's photos: the
   mean of their prints, which steadies an odd angle in any one photo. A face is named at 0.363 or more and 0.05 clear of the runner-up, the two sisters'
   case. Between 0.25 and the floor it is a maybe.
3. **The line.** One text part is added after that message's own parts, the faces left to
   right, each with where it sits in that look (Jeff, 2026-12-26: *"passing box geometry
   information to Dave … so he can see where [faces] are"*): *"the faces in your newest look:
   Jeff's face, one you know, on the left, close up; a face that may be Quorra's (their photo is
   the next picture), on the right, farther back (the box's match by face: usually right when it
   names someone, sometimes wrong; a maybe is less sure)"*. Left, middle and right split the frame
   at about a third each; close up is a face a third of the frame tall or more, farther back
   under an eighth. Left and right are the picture's own, as the page sends the camera's frame
   unflipped, so they agree with the image whichever eye took it. A maybe's newest photo follows it as a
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

A photo names a person as closely as a voiceprint does: its table is owner-only under RLS like
0379's, it goes when its person does, every persona shares it, and no agent tool, RAG or wiki ingest reads it. A debug token
scores any picture with `POST /api/debug/growbot/faces/identify` (each face's box, its name or
maybe, and every person's score), so matching can be checked with no terminal.

## 2b. Testing it live (F1b)

*Test recognition* on the Voices tab tests face and voice together (mock
`docs/mocks/voice-id/d-test-face-and-voice.html`, the owner's pick **B**, *who's here*, made one
screen with one *Start testing* button at the owner's ask). It opens the camera and the mic at
once. A frame (640 px, `frontend/src/faceCam.ts`, read from the on-page preview, since a phone may
never paint frames into a video that isn't on the page) goes to the owner route
`POST /api/growbot/faces/identify` every half second on its own (the owner: *"half second is
perfect"*), one in flight, so a slower box only spaces them out. Each face is boxed on a small
preview (green named, amber dashed a maybe, grey a stranger; the front camera mirrored, and its
boxes with it). Under it, *who's here* gives every person one line, marked *seen*, *heard*,
*seen + heard*, *maybe seen* or *not here* with their face and voice scores; a face holds for
1.5 s after its last frame and a voice for 4 s, and a face or voice it doesn't know gets a line
of its own. A camera that gives no picture says so within five seconds; both go off by
themselves after five minutes; nothing is kept.

## 3. Waves

- **F1 ✅ — photos and the face line.** SFace baked into `rapidocr` and served at
  `/faces/prints`; migration 0380; the photo routes and the debug identify; the lane's face
  line and the maybe's photo; the person sheet's *Add a photo* / *Change photo* / *Remove*
  (two taps), and each person's photo in their disc on the list.
- **F1b ✅ — more photos and the live test.** Up to five photos a person, matched by their
  mean (migration 0382's `growbot_voice_photos`), the person sheet's photo strip, the owner
  `faces/identify` route, and Test recognition's camera with *who's here*.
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
