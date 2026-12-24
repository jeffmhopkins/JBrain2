# Voices — teaching Dave who's talking, three directions

> **Status:** Picked: A, Record in a sheet (owner, 2026-12-24); binding for `../../plans/VOICE_ID_PLAN.md` V2 · **Last verified:** 2026-12-24

The GUI gate for voice ID on GrowBot. A small voiceprint model (CAM++) turns a few seconds of speech
into a voiceprint. The box keeps one set per family member, shared by every persona. For each thing
someone says, it matches the voice to a name, or guesses *a man*, *a woman* or *a child* for a voice it
doesn't know. No audio is kept, only the voiceprint numbers. Each page shows phones at 412 × 915
(Pixel 10 Pro), in dark and light, and every control works: add, record or teach, save, rename, link a
face, and delete (two taps, with Undo).

All three put **Voices** as a fourth GrowBot tab (*Personas · Body · Phones · Voices*), because a voice
belongs to the household, not to one persona. Each person is a row with five pips and their sample
count (*14 samples · knows well*, *4 samples · getting there*), and a face line when it's linked to a
face in a persona's Memories.

- `a-record-sheet.html` — **A · Record in a sheet**: *Add a person* opens a sheet with their name, an optional face, then three short lines the person reads into this phone. A live level meter runs while it listens, each line gets a tick when it's caught, *Again* redoes a line, and *Save* comes once all three are in. A person's sheet has *Record three more lines*, *Start over*, *Rename*, *Link a face* and *Delete*.
- `b-teach-from-heard.html` — **B · Teach from what Dave heard**: nobody records anything. *Heard, not known* lists the words (never the sound) an unknown voice said to Dave, grouped by voice, with his guess. Jeff taps one and says who it was (*That was Tamsin*), and the lines Dave thinks are the same voice come along, ticked. A person's sheet lists the lines their voice was learned from, so a wrong one can be taken out (*Not Quorra*).
- `d-test-face-and-voice.html` — **Test face and voice together** (owner, 2026-12-24: *"a spot that enables a camera … identifies people by face, and then if I talk at the same time it'll say it recognizes … the voice"*). Two layouts for Test recognition with a camera: **A** camera on top with the face and voice results side by side and a *Face and voice agree* banner; **B** camera on top, then *who's here*, the household list with each person marked seen, heard, or both, with their face and voice scores. **Picked: B** (owner, 2026-12-24); binding for `../../plans/FACE_ID_PLAN.md` F1b.
- `c-dave-asks.html` — **C · Dave asks**: *Teach Dave a voice* takes a name, and then Dave chats with the person out loud through the robot: five easy questions, each answer caught by his own mic. The PWA follows live, showing his question, the answer as he hears it, his mic level, and a bar of voice gathered out of 15 s. *Skip*, *Stop*, then *Test it* (they say anything and Dave says who he thinks it is) and *Save*. A person's sheet offers *Ask Dave to learn more*.

## Files

- `tokens.css` is the app's token sheet and `growbot.css` the GrowBot screen's styles, both copied verbatim (`frontend/src/styles/tokens.css`, `frontend/src/screens/growbot.css`). `voice.css` and `voice.js` are the shared mock code: the app-shell top bar, segment row and sheet copied from `styles.css`, plus the shared model, the simulated level meter, the toast and the armed delete.
