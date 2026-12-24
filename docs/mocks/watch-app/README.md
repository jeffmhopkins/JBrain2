# Watch app: the talk and Add a watch

> **Status:** Plan · **Last verified:** 2026-12-24

The GUI gate for `../../plans/WATCH_APP_PLAN.md` waves 2 and 3. **The owner picked D on 2026-12-23**
("I like it"), so `d-logo.html` is the binding spec for both surfaces:

- **The watch talk**: the JBrain logo (`frontend/public/favicon.svg` without its tile) at the top of the
  round screen is what listens (branch tips glow steel blue, the core breathes), thinks (an amber spark
  runs out along each branch in turn) and speaks (green, the long branch pulsing with the words). Under it
  the talk scrolls as captions, the owner's words right-aligned and dimmer, jerv's word by word as spoken,
  with a reminder or hand-off chip in line. The road (Home Wi-Fi, Tunnel, Via phone) sits under the logo.
  The watch face complication is the same logo. Offline turns it rose.
- **Add a watch** on the phone: one step per screen with a bar of steps on top, a picture of the watch's
  own menu with the item to tap outlined, Back and one primary button, a plain fix in rose when a step
  fails (the button becomes Try again), and a welcome-back line when the owner returns mid-way.

The owner first saw A (a ring), B (captions first) and C (an orb, with a walkthrough that checks itself),
asked for the logo, then "more like B". A, B and C stay here as the rivals. Times, names and the six
words in them are made up.

## E: the brain as the button (2026-12-24)

After the first real talks on the watch the owner asked for the whole interface to be redone around
"a large brain logo for touch to talk", and approved mock E ("Beautiful"). **E replaces D for the watch
talk, its settings, the pairing screens and the tile**; D still stands for Add a watch on the phone.
`e-brain/Main.dc.html` is the talk, History and Settings as one tap-through, and `e-brain/Others.dc.html`
the tile, the launcher icon and the pairing screens. Both are Design canvas artboards and need that
canvas's runtime (`support.js`) beside them to open; the round face in them is 440 px for about 220 dp.
An Opus 5.6 review of the first pass found it drawn at half size (px taken for dp), and led to the one
mode button, states that differ in shape, and the "Didn't catch that" and "No answer" faces.
