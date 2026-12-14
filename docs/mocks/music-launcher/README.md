# Music launcher: screen-path music generation (mock gate)

Three interactive directions for a **standalone Music screen**, a card-launcher destination
that drives ACE-Step 1.5 through ComfyUI directly (instrumental only). It is the "I just want
a track" test surface and the music sibling of the Image launcher (`DESIGN.md`, "The image
launcher"; plan `docs/plans/MUSIC_GEN_PLAN.md`). Like images, a render goes **beside** the
resident language model and never evicts it. A render that won't fit is refused with the
numbers (the `_admit` wording in `image_gen/render.py`). It is not a chat surface. Each mock
has one quiet line saying the owner will also be able to ask jerv in chat, later.

Per `docs/reference/PROCESS.md`, the owner picks one. The pick becomes the binding spec and
the others stay here as the record. **No code until the owner picks.**

**Owner's pick (2026-12-13): A plus C's mood presets** — variant A with mock C's mood preset row
(Calm space, Tension, Combat, Starport, Derelict, Custom) as one row of chips above the prompt.
It is the binding spec in `DESIGN.md`, "The music launcher".

All three are self-contained HTML (inline CSS and JS, nothing linked) and tokens-only (the
token block mirrors `frontend/src/styles/tokens.css`, dark). They are phone-framed at 390 px,
with ≥ 44 px targets, and they honor `prefers-reduced-motion`. Each has a dashed **mock state**
strip (Ready / Rendering / Result / Empty library / Not installed / No room) that is not part
of the design. `?state=result` (and the other state names) opens a state directly. There is no
real audio: the player toggles play/pause, moves its playhead and time, and scrubs by tap/drag
or arrow keys over a waveform drawn from seeded fake data. Every variant covers the same knobs
the plan names: style/mood tags, length, BPM (blank = the model picks), key, time signature
(4/4 default), and seed (random or kept). Each also shows the queued → loading → step *n* of 8
→ decoding render, the result (player, `duration · BPM · key · meter · seed · model · render
time`, and Download / New seed / Reuse), the library with inline play and a detail sheet, the
not-installed state (**Install music model** opens Settings → On-box models, no terminal), and
the no-room refusal.

| File | Direction |
|---|---|
| `music-a-form-and-shelf.html` | **A. The form, then the shelf.** The image launcher's shape: prompt, collapsible config card, Render, result card, library list below. |
| `music-b-player-first.html` | **B. Player first.** Now-playing card and library are the screen. A docked **New track** button opens the composer as a sheet, and a render waits as a pending row. |
| `music-c-studio-console.html` | **C. Studio console.** A monitor deck on top, mood presets (Calm space, Tension, Combat, Starport, Derelict) that fill tags and knobs, a 2×2 console of big −/+ readouts, and a shelf tagged by mood. |

## Accent: `--teal`

Violet is images, so music needs its own hue, and only existing tokens are allowed. The mocks
use **`--teal` (`#6FB6B1`)**, tinted with the tokens' 13% formula through `color-mix` (no new
hex). Reasons:

- It is the only existing accent that is clearly apart from violet (images), steel (agent,
  Full Brain), green (saved/ok), amber (pending/warnings, which the no-room refusal uses) and
  rose (errors, medical). Periwinkle and orchid sit too close to violet and rose. Sage sits
  next to green, which already means "saved".
- The image launcher set the precedent: violet is also the financial domain's color, and image
  models still ride it on the residency ladder. A model-kind color that reuses a domain hue
  away from that domain's screens is already accepted. Teal is the location domain's hue
  (`--location`), so it is the same move.
- Trade-off to settle at build time: on a location screen, teal means location. The two never
  share a screen, and the residency line names the model. If the owner wants no overlap,
  `--sage` is the fallback. Light theme would need a `--teal-text` (the `--*-text` pattern, about
  52% toward `--text`). These mocks are dark-only.

## The variants

**A: the form, then the shelf.** This is the image launcher's settled B form with the music
knobs. From the top: the residency line ("renders on-box · ACE-Step 1.5, beside the language
model"), a style & mood textarea, then the quiet "instrumental only — no lyrics or vocals"
line. Next comes a collapsible **configuration** card with a one-line summary: length as
30 s / 1 min / 2 min / 3 min, tempo as a stepper with *auto*, key and seed side by side, and a
4/4 · 3/4 · 6/8 time signature. Below it are one **Render track** button, the render/result
card, and the library under it all. *Strengths:* the owner already knows this screen, so it has
the lowest learning cost. Every knob is visible and explicit, and the settings can be read off
one card. It builds from the image launcher's parts almost one-for-one. *Trade-offs:* the
library sits below the fold. It is a "make one, then look" layout, weakest for listening back
through earlier tracks. Re-rolling over and over scrolls between the result and the form.

**B: player first.** The tracks are the screen. A large **now-playing** card (big waveform,
meta, actions) sits on top with the library under it. A docked **New track** button in the
thumb zone opens the composer as the shared bottom sheet. The composer has a 10–240 s length
slider, BPM with an *auto* toggle, key and time side by side, and a seed with dice and keep
buttons. A render in flight is a **pending row** at the head of the library with its step bar,
so the owner can keep listening while it renders. Playing any row lifts it into the
now-playing card. *Strengths:* best for judging output. It is about listening and comparing,
which is what a test surface is for. Creation is always one thumb-tap away, and a render never
blocks the screen. The continuous slider covers the whole 10 s – 4 min range this screen allows. *Trade-offs:*
the knobs hide behind a sheet, so the current settings are not visible at a glance (Reuse
reopens the sheet filled in). It departs from the image launcher's always-visible form, so the
two siblings look less alike.

**C: studio console.** A **monitor deck** on top shows idle, rendering (eight sampler-step cells,
with ComfyUI's real step progress), or the result. Mood presets come next: **Calm space,
Tension, Combat, Starport, Derelict**, plus *Custom*. Each fills the tags, BPM, key, meter and
length. The prompt is **removable tag tokens** with an add field. The knobs are a 2×2 **console**
of big mono readouts (length, tempo, key, time) with −/+ steppers. Then come the seed and a
**Loop** switch shown disabled as *coming* (loops land with the loop toolkit, M2–M3), the Render
button, and a **shelf** where each track carries its mood chip. *Strengths:* fastest route to a
usable RPG cue, one tap on a mood and one on Render. It previews the plan's calm / tension /
combat vocabulary and the set library that M6 will need. The big readouts are easy to work with
one thumb. *Trade-offs:* it is the busiest and tallest screen. The presets are an opinion baked
into a test surface. Steppers are slower than a slider for big jumps in length, and most of the
shelf sits well below the fold.

## Recommendation

**A, with C's mood presets as one row above the prompt.** This is a test surface whose
sibling is already settled. A keeps the Image and Music screens one design: same residency
line, same config card, same result card. Then a build reuses the image launcher's parts rather
than inventing a player-first shell, and the knobs stay readable while the owner is checking
what ACE-Step does with them, which is the point of v1. C's presets cost one row and make the
first render one tap, and they seed the calm / tension / combat words the RPG sets will use. B
is the better *listening* screen. Its player-first layout fits the M6 set library and the
table's player better than a v1 test form, so it is worth keeping for that later round.
