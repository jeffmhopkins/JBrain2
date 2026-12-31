# GUI mock — Voice launcher card

> **Status:** Living · **Last verified:** 2026-12-31 — the owner picked A (2026-12-31) and built it; it was then replaced by the studio of `../voice-unified/` (owner's pick C, 2026-12-31), which is now the reference for `frontend/src/screens/VoiceScreen.tsx`. These stay as history.

Three clickable options for moving voice out of Settings into its own **Voice** tile in the
card launcher (`docs/reference/DESIGN.md` "Navigation: the card launcher"), with a friendlier
layout than the Voice settings screen. Open any `voice-*.html` in a browser; nothing plays.
They reuse the phone chrome and tokens of `../voice-cloning/` (`vc.css`, `vc.js`); `vs.js`
holds the sheets all three share (add, describe with Surprise me and Expand, record, name,
How it sounds).

- `voice-a-one-page.html` — one scrolling card: who's reading, your voices as swipe cards,
  three big Add buttons, built-in voices, one How it sounds row.
- `voice-b-tabs.html` — Listen / Voices / Make tabs.
- `voice-c-player.html` — a player: flip through voices like stations, Use this one.
