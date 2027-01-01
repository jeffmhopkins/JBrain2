# Waist-up puppets with scripted gestures — build plan

> **Status:** In progress · **Last verified:** 2027-01-01 · **Waves:** G0✅ G1🟡 G2🟡 G3🟡

The owner wants a painted puppet framed from the waist up, with arms that move, and wants those
movements "scripted into the delivery" (2027-01-01: "I would prefer if we had a waist-high puppet,
and it had arms that moved somehow"). This builds on `PUPPETS_PLAN.md`'s picture mode (P4) and
leaves the mouth to that plan.

## 1. How the arms move: painted poses, swapped like the mouths

A painted puppet's mouth is seven painted shapes. Only the part each edit changed is kept, and
those parts are swapped on cue over one base picture (`PUPPETS_PLAN.md` §3). The arms work the
same way. The base picture is the whole figure from the waist up with its arms at rest, and each
gesture is one more edit of that picture that changes only the arms. Its changed region is kept
as a patch.

This was measured on the box on 2027-01-01 with the owner's clay puppet and FLUX.2 klein 4B edit
(about 17 s an edit). The face held in every pose: none of the face box's pixels moved by more
than 40 of 255 in any channel sum. So the mouth and blink patches, which sit on the face,
still line up over any pose. The rejected alternative, cut-out arms that rotate at the shoulder and
elbow, would move more smoothly. But a painting has no hidden torso behind its arms and no clean
elbow, and the seams are unproven.

The poses are a fixed set, so the driver and the script share one vocabulary:

| Gesture | Pose |
|---|---|
| `rest` | both arms at the sides (the base picture) |
| `wave` | one hand up by the shoulder, palm out |
| `explain` | both forearms forward, palms up and out |
| `point` | one arm out, pointing off to the side of the frame |
| `shrug` | both palms up at the shoulders |
| `together` | hands clasped in front of the belly |

Each gesture also gets one in-between pose, halfway from rest, which the test showed reads
cleanly (the wave's mid pose). Going into a gesture shows the in-between for two frames, then
holds the gesture. Coming out is the reverse. All swaps land on 2s, like the mouths. A gesture
that fails its check is left out, and a cue for it shows `explain` or nothing. Each pose edit is
checked two ways:

- **The face must not move.** This is a pixel check on the face's box, at the same bar of 40.
  It is free.
- **The pose must be right.** The vision model reads the pose against its one-line description,
  the same way a mouth is checked against its shape.

## 2. Framing

- **New puppet.** The Look switch gains a framing choice, Head or Waist up. Waist up paints the
  base on a 3:4 picture, with the whole figure standing and centered, and its arms hanging free
  of the body so an arm edit has room.
- **An existing painted puppet** can be given arms from Edit ("Add arms"). Its face is set small
  on a tall canvas and painted out to the waist, with the face as a reference. The test kept the
  face, glasses and beard. The mouths and blink are then painted again on the new base, because
  the face moved. This is a change to the puppet (Save or Save as new), so the head-only puppet is
  kept until the owner saves over it.
- **In a video**, a waist-up puppet presents larger, and the recipes' puppet box takes the taller
  aspect. The head bob moves the whole figure a little, as the head alone can't move off its body.

## 3. The script: gestures written inline

Jerv writes a gesture in a narration line as a bracketed word before the word it lands on:

> [wave] Hi there. [explain] Here's what happened on the last night of the year.

- The brackets are taken out before the line is spoken, so TTS never reads them, and `/mouth`
  reads the clean text.
- Each gesture lands on the start of the word after it. That time comes from the narration
  WAV's word times, which Parakeet in `tts-stt` already returns (`stt_parakeet.py`). The script's
  words are aligned to the heard words by a plain sequence match, because a misheard word
  shouldn't move a gesture. Where the alignment finds no word, the time is the word's share of
  the line's speech.
- A gesture holds until the next one, or for 2.5 s before it eases back to rest. `[rest]` puts
  the arms down early.
- The times are saved in the narration manifest as `gestures: [{start, gesture}]` beside the
  `mouth` cues, so a render never runs the recognizer.
- Untagged lines keep the arms at rest. An unknown tag is dropped and named in `video_assets`'s
  answer so Jerv can fix it.
- The Puppets screen's **Say something** takes the same tags, so the owner can test a gesture.

## 4. Waves

- **G0 ✅ — the test and this plan.** Pose edits measured on the owner's clay puppet: a waist-up
  base, and wave, explain and point, plus the wave's in-between.
- **G1 🟡 — the painter.** Built (`video/puppet_body.py`): the figure painted head to hips on
  a 3:4 picture and cropped to a medium shot from just over the head, so it sits on the stage's
  bottom edge (asked for "waist up", the image model stood the body on a flat base). Every edit
  is of that one picture, so each lines up with it: the blink finds the eyes, which place the
  square the face steps (`puppet_picture._head`) work in, at a close-up's scale, and the mouths
  are painted on the whole picture and read through that square. Five gestures (`wave`,
  `explain`, `point`, `shrug`, `together`; `think` was dropped, as a hand at the chin sits
  under the mouth patches), each with its in-between, checked for a face that moved (by the
  channel that changed most, past 40) and by the vision read, and painted again once. A pose
  is the pose's pixels where it changed the body, with the body's own around them, under a
  mask from its own cutout, over a hole in the body's mask the driver opens with it, so the arm
  at rest never shows through. Its box has a hard edge, as both sides of it are the body's own
  pixels: a feathered box over a blurred hole let the page show where the two blurs differed.
  The face's patches lie under a second copy of the cutout, as a mouth's area can run past the chin, and a pose that can't be cut out over a cut-out body is left out. The figure doesn't nod, since tipping it as one piece lifted a corner of the body off the stage's edge. The fence now holds 32 pictures, 100 KB each, in a rig of 640 KB; a head-only face keeps its 60 KB. **Give it arms** paints a
  head-only puppet's face out to the hips on a tall picture and makes it again from there. Every painted rig carries its look (an empty `look-<name>` group), so arms and repaints use it; a rig from before that is read for its look by the vision model. The arms prompt names nothing the face may lack (it once named glasses and a beard, and gave a woman's comic face both), and every body is painted fully dressed, in plain everyday clothes where the source shows none, since a puppet may be a real person's photo. On the 9B (2027-01-01) the arms ask also leads with who the face reads as (`who_is`, as a photo's does), since a comic woman came out a man, and carries on whatever clothes the face's picture shows in the same colors, since a dark blue shirt came out olive. A pose's face check holds each pixel of either face to its nearest match in the other within 2 pixels: the 9B's picture sits a pixel off once resized back and redraws fine lines a pixel differently, and compared pixel for pixel that threw away good wave, explain and point poses, while a line moved or drawn anew still counts. Not
  yet: repainting a waist-up puppet's face or mouths in Edit, and a photo painted waist up
  (paint it, then give it arms).
- **G2 🟡 — the driver.** Built: `jb_puppet.js` (and its byte-identical frontend copy) reads
  each line's `gestures` (`[[start, name]]`, from the line's start) and swaps the poses on 2s,
  as the mouths are: the in-between for two frames in, the pose held until the next gesture or
  about 2.5 s, the in-between for two frames out (none when the next gesture follows at once),
  then rest. An arm starts 0.2 s before its word, so it lands on the stress. A pose shows with
  its hole; a gesture the rig has no pose for is skipped, and one with no in-between swaps
  straight. The puppet recipe already stands the figure on the stage's bottom edge; the
  presenter box puts a waist-up puppet on the frame's bottom edge in either corner's side.
- **G3 🟡 — the script.** Built (`video/gesture_tags.py`): `[wave]`, `[explain]`, `[point]`,
  `[shrug]` and `[together]` before a word, in `video_assets` narration and **Say something**.
  `narration.synthesize` takes them out before the line is spoken or lip-read and times each to
  its word's start from Parakeet's word times (only for a line with tags), falling back to how
  far into the letters the word falls when Parakeet is away or misheard it. Each line keeps
  `gestures: [{start, gesture}]` in the manifest beside `mouth`, and `spoken_lines` carries them
  to the page. Jerv's `video_assets` text teaches the tags (v8), and the puppets list names a
  waist-up puppet's gestures. Verified on the box once it is updated.

## 5. Risks

- **Pose drift.** A pose edited from an earlier pose drifted in the test, tinting the background,
  so every pose is edited from the base, never from another pose.
- **A hand in front of the face.** The mouth patches lie over the poses, so a hand at the chin
  would show the mouth through it; no gesture puts one there (`think` was dropped for it).
- **The rig grows.** A painted rig holds up to 11 pictures now and is already over 100 KB, under
  a 200 KB cap. Poses and in-betweens add about 12 pictures, each bigger than a mouth patch. The
  caps rise with them, the rig is still priced by what it draws, and if it gets too big, the
  in-betweens go first.
