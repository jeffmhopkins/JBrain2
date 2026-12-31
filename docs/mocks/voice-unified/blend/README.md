# Voice: two blends of B · Cast and C · Studio

> **Status:** Living · **Last verified:** 2026-12-31 — the owner picked D, the lineup (2026-12-31); it is the reference for `frontend/src/screens/VoiceScreen.tsx` and DESIGN.md "Voice". Built without D's "Phone voice" row (the phone's voice is a voice you pick for reading, not a part of the app), and the "picked on their own pages" rows open their cards without listing their voices.

Both files link only `../tokens.css`, are one plain vertical scroll at 390px (no fixed-height
page, no inner scroll on the page itself), and are clickable: tap a role or a voice pad to load
it, tap Play/Stop, tap Shape. Add `#voice` to the URL to see a tapped voice loaded with its
sound open (a Qwen3 voice, so Speed shows "Not available" with the reason), and `#light` (or
`#voice&light`, or the sun button) for the light theme. Data: your voices Dave, Sammy, Jeff,
Jeff 2 (being made), Quorra, Ryan; box voices Lewis, Emma, Heart, Michael, Bella; the phone's
voice. Effects are Chorus and Robot, with a "More soon" slot showing the grid has room.

## D · Lineup (`d-lineup.html`)
B's roles come first, as a compact list: one row per part of the app (Reading to you, Video
narrator, Phone voice; then Tabletop game, GrowBot personas and Puppets under "Picked on their
own pages"), each showing the voice it uses and whether it's "Same as reading". The voice pads
follow right after, with a number on each voice for how many places use it. C's deck is docked
as a slim player at the bottom of the screen (play, live waveform, Shape). Tapping a role or a
pad loads that voice into it; Shape or tapping a pad raises the full deck as a sheet: waveform,
speed, pitch, effects, Runs on, Reset, and "Use this voice for" toggles.
Screens: `d-lineup.png` (full page), `d-lineup-screen.png` (first screen with the dock),
`d-lineup-voice.png` (Quorra on the deck, sound open), `d-lineup-light.png`.

## E · Deck and cast (`e-deck.html`)
C's deck stays on top, but shorter: voice, play, waveform, a speed/pitch/effects summary and
one "Shape" button that opens the controls inline. Inside the deck, "Where Dave speaks"
replaces both C's plug-in toggles and its "Who's plugged in where" list with B's role cards:
every role is a tile showing the voice it uses now, lit with a check if it's the deck voice,
otherwise "Tap to use Dave". Pads and pronunciations follow; tapping a pad loads it and jumps
back to the deck.
Screens: `e-deck.png` (full page), `e-deck-voice.png` (Sammy on the deck, sound open).

## Recommendation: D · Lineup
It answers the first question, "who's speaking where?", at a glance with no deck in the way,
and the voices start about one screen down. Shaping lives in a sheet you open on purpose, so the
page never grows. The docked player keeps C's best part (hear it, shape it) one tap away from
anywhere on the page. E is closer to what's built, but once you open Shape the deck runs about
1,000px before the voices, and that's the "long page" problem again.
Open question: "Phone voice" as a role (used when the box can't be reached) came from the
brief, not REQUIREMENTS.md. Drop the row if that isn't a real role.

## Pick: D · Lineup
It answers "who's speaking where?" first, with the voices right behind, and the page never
grows: shaping happens in a sheet you open on purpose, while the docked player keeps the deck one
tap away. E is closer to C, but once Shape is open its deck runs about 1,000px before the voices.
