# GUI mock — Voice as one screen

> **Status:** Living · **Last verified:** 2026-12-31 — the owner picked C, the studio (2026-12-31), then a blend of C and B, `blend/d-lineup.html`, which is now the reference for `frontend/src/screens/VoiceScreen.tsx` and DESIGN.md "Voice" (`blend/README.md`). A, B and C stay as the record.

The owner asked for every voice to keep its own speed, pitch and effects, and for the Voice card
and its *How it sounds* page to become one screen that feels like one system (2026-12-31). These
three were drawn by a design agent that saw only `REQUIREMENTS.md` and `tokens.css`, never the
old screens. Open any file in a browser; add `#voice` to the address to see one voice's sound
controls open. Nothing plays.

- `a-library.html` — one list of voices grouped by source; a voice's sound opens in its row,
  with a short Who speaks card on top.
- `b-cast.html` — built around roles: a card per part of the app, a grid of voices below, a
  voice's sound in a bottom sheet.
- `c-studio.html` (picked) — one voice on the deck with play, its sound and plug-in toggles for
  the parts of the app it speaks for; a grid of pads loads another voice; a list shows who
  speaks where.

Echo, Radio and Whisper in the mocks only show that the effects grid holds five or six; the
box has Chorus and Robot.
