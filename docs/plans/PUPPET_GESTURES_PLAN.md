# Waist-up puppets with scripted gestures — build plan

> **Status:** In progress · **Last verified:** 2027-01-01 · **Waves:** G0✅ G1◻️ G2◻️ G3◻️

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
(about 17 s an edit). The face came back pixel-identical in every pose, with 0% of the face's
pixels changed past a difference of 40. So the mouth and blink patches, which sit on the face,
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
| `think` | one hand at the chin |
| `together` | hands clasped in front of the belly |

Each gesture also gets one in-between pose, halfway from rest, which the test showed reads
cleanly (the wave's mid pose). Going into a gesture shows the in-between for two frames, then
holds the gesture. Coming out is the reverse. All swaps land on 2s, like the mouths. A gesture
that fails its check is left out, and a cue for it shows `explain` or nothing. Each pose edit is
checked two ways:

- **The face must not move.** This is a pixel check on the face's box. It is exact and free.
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

> [wave] Hi, I'm Jeff. [explain] Here's what happened on the last night of the year.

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
- **G1 ◻️ — the painter.** Waist-up framing for a new painted puppet, the seven poses and their
  in-betweens with both checks, the rig's pose patches through the sanitizer (raising its
  picture cap), and Add arms for an existing puppet.
- **G2 ◻️ — the driver.** `jb_puppet.js` plays a `gestures` track: an in-between in, a hold, and
  a way back to rest on 2s. The recipes and the presenter box take the taller figure.
- **G3 ◻️ — the script.** Bracket tags in `video_assets` narration and **Say something**, word
  times from Parakeet, `gestures` in the manifest, and Jerv's tool text teaching the tags.

## 5. Risks

- **Pose drift.** A pose edited from an earlier pose drifted in the test, tinting the background,
  so every pose is edited from the base, never from another pose.
- **A hand in front of the face** (`think`). The pose patch draws over the mouth patch, so a
  hand at the chin hides the mouth where it covers it, as a real hand would.
- **The rig grows.** It goes from about 10 pictures to 20 or more, and from about 60 KB to about
  200 KB. The fence's caps rise with it, still priced by what it draws.
