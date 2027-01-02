# JBrain2 — GUI Design System

> **Status:** Living · **Last verified:** 2027-01-02
>
> Changes up to 2026-12-23 are logged in `../archive/changelogs/DESIGN.md`; later ones are in git.

Binding reference for all UI work. Derived from the owner-supplied JBrain v1
reference screens (dark composer, knowledge hub, calendar, medical entry).
Components use **tokens only** — no raw hex values outside the token sheet.

## Principles

1. **Phone-first, one-thumb.** Primary actions live in the bottom half of the
   screen. Touch targets ≥ 44px. Bottom nav is the spine.
   **44px is a floor on the hit area, not on the painted box, and it never
   scales** — not with the text-size setting, on any property (`min-width` as
   much as `min-height`). Where painting it would inflate a row around small
   type — the turn foot's play/copy buttons, which draw nothing but a glyph and
   were making a 7.8px label sit in a 48.9px strip at 65% — the control paints
   to its content and reclaims the floor with a transparent centered overlay.
   That only works where the overlay has somewhere to overhang and nothing
   interactive to overlap; the omnibox's `.seg` row has neither, so it keeps a
   real 44px. `frontend/src/fontScaleCoverage.test.ts` fails the build if a
   44px floor is ever multiplied by `--font-scale`.
2. **Minimal / utilitarian.** Near-monochrome surfaces; color is *information*
   (state, domain), never decoration. No gradients, no glass, no shadows
   heavier than a hairline border.
3. **Comfortable density.** Generous padding and type sizes; fewer things per
   screen, each easily hittable. Data-dense surfaces (logs, lab tables,
   location history) may use the compact variants noted below.
4. **Color codes the domain.** Accents are muted and contextual: an active
   medical surface tints rose, research tints amber, general/info tints
   steel blue. The accent tells you *where you are and what kind of data
   you're touching*.
5. **Honest status, always visible.** Connectivity, sync, and server state are
   surfaced persistently (status dot + banner), never hidden behind a tap.
   The app must feel trustworthy about what it is and isn't doing.
6. **Open on the last value, never on a blank.** A screen whose numbers or lists come from
   the box paints the last answer it got (`frontend/src/lastValue.ts`,
   `useLastValue`) and swaps in the fresh read when it lands. A live reading says
   how old the copy is while it waits ("from 3 min ago"); a list the owner can act
   on drops any read asked for before their last change, so a delete or rename
   made on the copy is never put back. A key is added to that file's
   `KEPT` list deliberately: never for a firewalled domain (health, finance,
   location), never for a state someone could act on as current (an update
   running, a service up). Copies are per principal, at most a day old, and
   cleared at sign-out.

## Theming

Dual theme, dark-first. Implementation:

- All colors are CSS custom properties on `:root`, overridden by
  `[data-theme="light"]`. Components reference tokens only.
- **Themes are presets of twelve colors** (owner, 2026-12-27 — binding mock
  `docs/mocks/theme-editor/a-gallery.html`, direction A). The twelve: Background
  (`--bg`), Cards (`--surface`), Raised (`--surface-2`), Lines (`--border`), Text,
  Secondary text, Faint text (`--text`, `--text-2`, `--text-3`), Accent (`--steel`), Good
  (`--green`), Warning (`--amber`), Danger (`--rose`) and jerv (`--violet`). Everything else
  a theme changes is derived from them (`frontend/src/themeColors.ts` `themeVars`): the 13%
  tints, the scrim, the composer floor, and the light-theme accent words deepened toward
  `--text` as the `[data-theme="light"]` block does. Lanes, map, media and entity colors are
  not part of a theme.
- **Built-ins:** Dark, Dark+ (`dark-bright`) and Light paint from tokens.css through
  `[data-theme]` as before; Black, Midnight and Paper are color sets painted inline. The
  owner's own themes (`mine-…` ids) are copies saved from any theme, kept in one owner-only
  `app.settings` key and synced across phones (`GET /api/themes`, then `PUT` / `DELETE
  /api/themes/{id}` one theme at a time, so two phones never undo each other). The phone
  caches the list for first paint and queues any write the box hasn't taken; a sync lays
  that queue over the box's list, and the queue is sent again when the phone comes back
  online or the app is reopened. A write the box refuses for good (a 51st theme) is dropped
  with a line saying so, so it never holds up later ones. Deleting the theme this phone wears
  puts it on Dark+ or Light by the deleted theme's background; a pick naming a theme deleted
  on another phone (whose colors this phone no longer has) wears Dark.
  An inline theme sets its custom properties on `<html>` over `[data-theme]` set to `dark` or
  `light` by its background's luminance, so per-light/dark stylesheet rules still apply.
- **Editor:** Device settings → This phone → Theme, opened in place like every setting:
  *One theme* / *Follow phone* (Follow phone keeps a dark pick and a light pick, default
  Dark / Light), the built-in and own theme cards (each a slice of the app in its colors),
  then the twelve colors grouped Surfaces / Text / Accents, each opening a shade square, hue
  strip and hex field in place with the readability checks it affects. Changing a built-in
  never changes it: the edit previews live as a draft with *Undo* / *Save as new*. An own
  theme changes in place and saves after a pause; it can be renamed or deleted (two taps).
  Which theme a phone wears stays on that phone. The cards' app slice is a fixed miniature
  (9–11px type, 8–14px radii) that does not follow the text-size setting: it is a swatch of
  the colors, not text to read.
- **Chat background** (owner, 2026-12-27; mock A's Background sheet, unfolded in place): an
  own theme can carry a set of pictures shown behind the open chat (`.fb-shell.has-bg`), with
  the theme's `--bg` laid over the picture at the theme's *Darkness* (20–90%, default 55%),
  so words keep their theme's contrast; bubbles and the reminder strip turn to frosted glass
  over it in the omnibox's recipe (a 12px blur with `--glass-dim`; answers and the strip at
  62% `--surface`, the owner's bubbles keep their steel tint), so a little of the picture
  shows through (owner, 2026-12-28). Each conversation is given one picture from the set by the box
  the first time it opens (at random, and never one of the last three that surface was given while the set has others: Research, Brain, a note and the notes list each keep their own three, owner 2027-01-01; `POST /api/themes/{id}/background/pick`) and keeps it
  on every phone; a new chat not saved yet shows its view's stand-in (`POST /api/themes/{id}/background/stand-in`,
  drawn the same way, and the one the box will give it). A long-press on the chat's bare background (not a bubble, a card, a button or an empty line's text) gives it another picture from the set at random, never the one the box holds or the phone shows, with a short buzz (owner, 2027-01-01; `POST /api/themes/{id}/background/shuffle`): a saved chat keeps it as its own, and a chat not saved yet moves its view's stand-in, so its first message keeps it. Entry wears the set too (owner, 2027-01-01): a note's conversation like any chat, and the notes list one picture of its own, kept under the fixed key `notes-list` and shuffled the same way, with its day cards in the bubbles' frosted glass. Whenever the picture changes (a new chat taking its own, switching chats or themes, a
  new set, or moving between Entry and Research or Brain, whose new screen starts on the picture the last one showed) the new one is loaded in full and then cross-fades in over the old in 900ms
  (`ChatBackdropLayer.tsx`); with reduced motion it simply replaces it. The theme's *Chat
  background* row (thumbs, then in place: the Darkness slider, the set as phone-shaped tiles
  with a remove mark each, *Photo*, *Generate*, *New pictures every night*, *Remove the
  background*) saves its settings like a color; the pictures are the box's alone
  (`jbrain/theme_store.py`): only the photo, generate and remove routes change the set, so a
  stale save can never drop one. A built-in theme keeps a plain background and offers *Make
  a copy*. *Generate* takes an idea and a count (1, 4 or 10) and makes them on the box while
  chatting goes on, at the phone's own screen size in device pixels
  (`chatBackdrop.ts` `phoneSize`): the render core draws each at its `phone` aspect (9:20)
  at its largest size and the box scales it to cover the phone, cropped, never stretched
  (`jbrain/theme_backgrounds.py`); the prompt asks for a lower half that is deeper and calmer.
  It describes only the picture, never the interface or what to leave out: the image model
  (no negative prompt) draws whatever is named, so naming a message box or a watermark drew
  them, and an idea's own "no …" clauses are taken out before it is drawn. A set of more than
  one is a series (owner, 2026-12-29; mock "3A. Pick what changes"): *Each picture differs by*
  picks one thing that changes from picture to picture, its main color (from a fixed wheel,
  or *Use the theme's colors* for the theme's five accents by name), time of day, season or
  look, or *Nothing* for the older lighting takes, spread evenly so four are as far apart as
  ten (`jbrain/theme_series.py`). Swatches under the picker show the box's own plan
  (`GET …/background/series`), and the choice is kept on the theme for the nightly set, which
  turns the list three places a night. Tapping a picture shows the idea it was made from
  (`GET …/background/{image}/idea`, read back from its stored prompt; a photo has none) with
  *Use this idea*, and the Generate form offers three suggestions written by the box's model
  from the theme's colors and earlier ideas (`POST …/background/ideas`, the `theme.ideas`
  small-slot one-shot, `jbrain/theme_ideas.py`), with *More ideas*. *New pictures every
  night* makes a fresh set of the theme's count from its idea at 02:30 owner-local (the `nightly_theme_backgrounds` automation on
  Ops; clear of the 01:00 tool review, the 02:13 wiki jobs and the tasks from 03:00); a set
  replaces the old only once one picture is made, so a failed night keeps today's, and a
  replaced picture a chat still wears is kept for that chat. Removing a picture by hand
  takes it off its chats too; removing the background or deleting the theme stops any set
  being made and takes every picture it held. One set is made per theme at a time (three in
  all), and a photo is refused past 20 MB or 40 MP.
- **Readability checks** (`checks`): text on background and secondary text on cards at 4.5:1,
  accent words on cards at 3:1, faint text at 2.2:1, lines against cards at 1.15:1. A failing
  check warns; it never blocks a save.
- A shared Minecraft map link (`/mc/s/{token}`) defaults to Dark+ when the
  viewer has no saved theme; it is not persisted, and a saved pick still wins.
- The PWA `theme-color` meta updates with the active theme.
- **Text size**: every type token is `calc(px × var(--font-scale))`; a
  Device settings "Text size" control (65 / 75 / 90 / 100%) sets the scale,
  persisted locally. **Default is 75%** of the drawn px values (settled in
  Phase 1 polish — the doc's sizes read large on real devices).
- **The setting scales the interface, not only its type.** A size token gets
  the words right and still leaves the surface around them wrong: with the
  chat's prose on `--fs-chat` but its box in flat px, the agent turn rendered
  **byte-identical at 65 / 75 / 90 / 100%** — an 11.5px Thinking/Worked chip on
  a 25px floor with ±6px margins — and a fixed 18px glyph held the omnibox tab
  row open, so at 75% both read as chrome wrapped around small text. So in the
  **agent turn** (`.fb-shell`, `.bubble`) and the **omnibox**, the
  size-defining properties — `font-size`, padding, margin, gap, the min/max and
  explicit box dimensions, and glyph `width`/`height` — are written
  `calc(px × var(--font-scale))`, or in `em` for a glyph that should track its
  own label. `frontend/src/fontScaleCoverage.test.ts` fails the build if one
  goes back to a bare px. Four things stay absolute, by design:
  - **44px tap targets** and **1px hairlines** — floors, not type-relative;
  - **map, weather, hurricane and chart tool views** (`.loc-map*`, `.tv-wx*`,
    `.tv-hu*`, `.tv-cc*`, `.tv-bar*`, `.tv-plot*`) and **the Minecraft map's canvas and
    floating chrome** (`.mc-map*`, approved with the map's GUI gate) — they draw into
    canvases and SVG viewBoxes and lay out on hand-tuned pixel grids, so their cells
    cannot scale while their tracks do not. The Minecraft map's persistent panel, its
    sheets and the chat card are not exempt: they use the type tokens;
  - **`border-radius`, shadows and absolute offsets** — shape, not size;
  - **`@media` and `@keyframes` bodies** — breakpoints and animation geometry.

## Color tokens

### Neutrals (dark / light)

| Token | Dark | Light | Use |
|---|---|---|---|
| `--bg` | `#0E0F11` | `#F7F7F5` | App background |
| `--surface` | `#17181B` | `#FFFFFF` | Cards, tiles, composer |
| `--surface-2` | `#1E2024` | `#F0F0EE` | Nested surfaces, inputs, inactive segments |
| `--border` | `#26282C` | `#E2E2DF` | Hairline borders (1px) |
| `--text` | `#E6E7E9` | `#1A1B1E` | Primary text |
| `--text-2` | `#9A9DA3` | `#5C5F66` | Secondary text, descriptions |
| `--text-3` | `#5C5F66` | `#9A9DA3` | Muted: placeholders, disabled, out-of-month days |

### Accents (identical across themes, tuned for both)

Muted, desaturated pastels — never saturated/neon. Each has a `-tint`
(translucent background for active segments, badges, banners).

| Token | Value | Tint | Meaning |
|---|---|---|---|
| `--steel` | `#7FA7C9` | 13% alpha | Brand (wordmark dot), Full Brain mode, links, focus ring, info |
| `--green` | `#8FBC9A` | 13% alpha | Entry mode / "saved", success, healthy |
| `--amber` | `#C9A36A` | 13% alpha | Research mode (read-only), pending/in-progress, warnings |
| `--rose` | `#CF8A8F` | 13% alpha | Medical domain, errors, destructive |
| `--violet` | `#A493C9` | 13% alpha | Financial domain |
| `--location` | `#6FB6B1` | 13% alpha | Location domain (teal) — map trail/fence/start, location tool-views |

Semantic aliases: `--ok: var(--green)`, `--warn: var(--amber)`,
`--danger: var(--rose)`, `--info: var(--steel)`, `--location: #6FB6B1`. The
location domain's color is **teal `--location` (`#6FB6B1`)** — settled by the
L3 location-assistant GUI gate (owner chose Option B + the teal location accent;
see `docs/mocks/location-views/README.md`). It is distinct from the five mode
accents and shares the teal hue with the MedicalProcedure entity disc (a
type-axis use, not a domain one — the two axes are independent). The inline
location tool-views (`location_map`/`place_card`) and their Leaflet trail/fence/
start markers ride this token (the steel `loc-lf-*` classes on the full-screen
map are unchanged unless separately re-decided).

**Accent text tokens** — `--ok-text`, `--warn-text`, `--danger-text`, `--steel-text`,
`--violet-text` — are for accent-colored *words* (button labels, badges, links, state
words). Dark reads the pastel as-is; light mixes it 46–54% toward `--text` so the words
clear 4.5:1 (the Syntax tokens' pattern; `--violet-text` is 52%, measured 6.5:1 on white).
Dots, tints and rules keep the pastel. Added with the Minecraft screen (`--violet-text` with
the map's wormhole gates, `docs/mocks/minecraft-map-markers/`); new surfaces use them for
accent text.

**Map-only tokens** (the Minecraft map; approved with its GUI gate,
`docs/mocks/minecraft-map/README.md`). The void, the *Explored by* veil, the glyph halo and
the glyph ink are part of the **picture**, so they stay dark (ink light) in both themes; only
the label plate follows the theme. Biome colors are the renderer's own table — raw RGB inside
the image, like any other canvas content — and the legend's swatches repeat them.

| Token | Dark | Light | Use |
|---|---|---|---|
| `--map-void` | `#141518` | `#1E2024` | Where there is no ground at all (the End's void, outside the world) |
| `--map-fog` | `#0B0C0E` | `#0B0C0E` | The *Explored by* veil (at 62%) |
| `--map-halo` | `rgba(8,9,11,.9)` | `rgba(8,9,11,.85)` | The dark backing under every marker glyph and count badge |
| `--map-plate` | `rgba(23,24,27,.9)` | `rgba(255,255,255,.92)` | Label and scale-bar plates (text on them is `--text`) |
| `--map-ink` | `#F2F2F2` | `#F2F2F2` | Glyph strokes and badge numerals on the halo |
| `--map-ink-on` | `#0E0F11` | `#0E0F11` | The initial on a filled player disc |

**Media-only tokens** (camera stills, `CamerasScreen`). A still is a photo, so the letterbox
behind it and the badges laid over it stay dark in both themes, like the map's picture tokens.

| Token | Dark | Light | Use |
|---|---|---|---|
| `--media-bg` | `#000` | `#000` | The box a still (or its thumbnail) sits in |
| `--media-chip` | `rgba(14,15,17,.72)` | `rgba(14,15,17,.72)` | A badge laid over a still (its age, where it points) |
| `--media-chip-text` | `#E6E7E9` | `#E6E7E9` | Text on `--media-chip` |
| `--media-faint` | `#8A8E96` | `#8A8E96` | The glyph and words in an empty still box |

**Mode/domain coding rule** (settled in the Phase 1 omnibox review):
green=entry/save, amber=research/read-only, steel=full-brain/agent,
rose=medical, violet=financial. A surface's active segment, status dot,
send button, and section markers all take its mode color — you can *see*
which mode and firewall you're inside.

### Entity-type accents

A separate axis from domain color: the entity-type icon disc is tinted by the
entity's *type*, while domain still rides its own dot on the same row. The five
accents above are reused where a type maps naturally; five muted tones plus a
neutral slate fill the rest, all in the same desaturated register so the disc
never out-shouts the chrome. `Entity.kind` is free text — anything outside this
set normalizes to **Thing**.

| Type | Token | Value | Type | Token | Value |
|---|---|---|---|---|---|
| Person | `--steel` | `#7FA7C9` | Animal | `--sage` | `#A8BD7E` |
| Organization | `--violet` | `#A493C9` | CreativeWork | `--rose` | `#CF8A8F` |
| Place | `--green` | `#8FBC9A` | MedicalCondition | `--terracotta` | `#D0917F` |
| Event | `--amber` | `#C9A36A` | MedicalProcedure | `--teal` | `#6FB6B1` |
| Product | `--periwinkle` | `#8F9FD0` | Drug | `--orchid` | `#C98AB4` |
| | | | Thing | `--slate` | `#9AA0A8` |

The disc is `color-mix(in srgb, <accent> 16%, transparent)` background with the
accent as the glyph color — one tint formula, no per-type `-tint` tokens.

### Syntax tokens

Code is colored from a closed set of seven role tokens (`tokens.css`), never from an
accent directly, so every listing — a chat code block, the `code_run` step view — reads
the same. Dark takes the accents as they are; light deepens each toward `--text`, because
the muted pastels sit near 2:1 on the light `--surface-2` (fine for a chip, too faint to
read code by) — a deliberate exception to "accents identical across themes", scoped to
these tokens.

| Token | Dark | Light | Colors |
|---|---|---|---|
| `--syn-keyword` | `--violet` | violet 62% → `--text` | keywords, literals (`True`, `null`), `self`/`this` |
| `--syn-string` | `--green` | green 58% → `--text` | strings, regexes, diff additions |
| `--syn-number` | `--amber` | amber 62% → `--text` | numbers, symbols, list bullets |
| `--syn-func` | `--steel` | steel 62% → `--text` | function names, keys/attributes, headings |
| `--syn-comment` | `--text-3` | `--text-2` | comments |
| `--syn-type` | `--teal` | teal 58% → `--text` | types, classes, built-ins |
| `--syn-meta` | `--rose` | rose 62% → `--text` | decorators/preprocessor, variables, diff deletions |

### Vitals lane colors

The Box vitals GPU graph stacks six features in one column, and the muted accents, all at
one lightness and chroma, ran together there. So the graph alone draws in a saturated
categorical set that steps brightness as well as hue, validated (chroma floor, color-blind
and normal-vision separation for every pair, contrast) on each theme's own surface. Dark
deliberately runs past the validator's lightness band: the pale lime and cyan are what set
the four busiest lanes apart. It is an
exception to the muted register, scoped to these tokens and to the vitals lane marks
(legend swatches, the graph, a call row's rule).

| Token | Dark | Light | Lane |
|---|---|---|---|
| `--lane-chat` | `#2F5FD0` | `#1946B5` | Chat & assistant |
| `--lane-jobs` | `#C7E26B` | `#81980F` | Background jobs |
| `--lane-images` | `#E0469A` | `#94055E` | Images |
| `--lane-music` | `#45D4E8` | `#018492` | Music |
| `--lane-games` | `#F0903C` | `#9B540B` | Games & creatures |
| `--lane-coder` | `#B07CF5` | `#9560D6` | Coder |

## Typography

- System font stack: `system-ui, -apple-system, "Segoe UI", Roboto, sans-serif`.
- Scale: 12 (micro/labels) · 14 (secondary) · 16 (body, inputs) · 18 (card
  titles) · 22 (screen titles) · 28 (wordmark/hero). Line-height 1.4. Two 20px
  steps sit above body for prose read at length: `--fs-editor` (the
  focused-writer page) and `--fs-chat`.
- **Markdown headings scale with the prose they sit in** (`em`, not a size token): `#`
  1.25×, `##` 1.15×, deeper 1.05×, weight 600. A fixed `--fs-note` heading read SMALLER
  than the 20px chat body once Flash-Next started writing real `###` headings (2026-10-05).
- **A conversation and the note it is about read at the SAME size**
  (`--fs-chat`, on both `.bubble` and `.fb-turn0-body`). They did not: the
  bubble carried a raw `15px` while turn 0 took `--fs-secondary`, so the
  agent's restatement rendered 43% larger than the owner's own words — the
  inverse of "notes are the sole sources of truth". A size token, not a raw
  px, is also the only way the chat answers Device settings → This phone → Text size.
- Weights: 400 body, 500 titles/buttons, 700 wordmark only.
- Section headers (e.g. KNOWLEDGE, AUTHORING): 12px, uppercase, letter-spacing
  0.08em, `--text-3`.
- The wordmark is `JBrain` + a `--accent` period: **JBrain.**

## Spacing & shape

- 4px base unit. Common steps: 4 / 8 / 12 / 16 / 24 / 32.
- Screen gutter 16px; card padding 16px; grid gap 12px.
- Radii: 16px cards/composer/tiles, 12px inputs/segments, 999px pills/dots.
- Borders: 1px `--border` on every raised surface; no drop shadows in dark,
  optional `0 1px 2px rgba(0,0,0,.06)` in light.
- Touch targets ≥ 44×44px; compact-variant rows may reduce to 36px height but
  never shrink tap areas below 44px including padding. One owner exception
  (2026-12-15): the lyric sheet's lines are touching 36px rows, because 44px
  rows read as double-spaced lyrics; a tap between two lines still lands on one.
- **The 44px floor never rides `--font-scale`.** Padding expressed in `em` of a
  scaled font shrinks the tap target when the owner lowers Text size — the mode
  row, the app's primary navigation, computed to ~37px at the 0.75 default and
  ~34.6px at 65%. Thin the control in `em` above the floor; declare the floor in
  px.
- **A control that pulls its layout box back must be spaced off its HIT area.**
  `.icon-btn` bleeds 8px past its box via `margin: -8px`, so a 14px flex gap left
  the composer's paperclip and send overlapping by 2px — and a near-miss on
  attach sends the note. Leave ≥ 8px of dead space between two 44px targets;
  the composer's paperclip and send are the owner's one exception (2026-12-15): their
  hit areas meet edge to edge, never overlapping, for a 20px glyph gap. The paperclip
  sits the same 20px off its left neighbor (meter or pill), its hit area 10px clear.
  `backend/tests/unit/test_tap_targets.py` gates both rules.

## Core components

**Top bar** — wordmark (or back chevron + screen title) left; right cluster: the
**vitals chart** (below). Height 56px. The chart is a readout that is also the *only*
control in the cluster: a tap opens the vitals detail card, and a double tap opens Ops
(owner, 2026-12-24; the single tap waits out a ~260ms window so a double tap never
flashes vitals on the way to Ops or leaves it on the back trail). Nothing else there is
tappable, and the chart never became a launcher — the launcher stays on the omnibox
swipe-up.

**Status banner** — full-width strip under the top bar for connectivity/sync
problems: `--rose` text on rose-tint background, e.g. *"Browser online, but
JBrain server unreachable — retrying…"*. Auto-dismisses on recovery. Never
use modals for connectivity.
The **engine banner** (`components/EngineBanner.tsx`) is the same strip for the on-box
engine, and it rides **every** screen: under every `TopBar`, and under the own header of
each full-screen overlay that brings one (Automations, Image, Radio, Tasks, Coder,
jlaunch, pet Control, jpanel, Room endpoints) — a switch pauses local AI on all of them,
so "only on the screens with the shared bar" would hide it exactly where a long-running
local job lives. Like the status banner it is for problems and transitions only — the
steel *"Flash-Next active"* strip it first carried was removed at the owner's request
(2026-10-03); the Ops **Engine** tile says which engine serves. **Amber**
while something holds the engine (a switch, a desired-≠-effective fallback,
admission closed by a debug job), **rose** after a rollback or a
failed switch — dismissable, per switch. When the latest read failed it keeps the last
reading and says so (*"· can't reach the engine"*) rather than going silent or stale
without a word. Its text is the live region, not the strip, so its own buttons are not
re-announced on every poll. Its *Details* opens Ops straight onto the Engine page. See
"Ops Engine page".

**Status dot** — 8px circle: green=healthy, amber=degraded/retrying,
rose=error, `--text-3`=unknown. Used in the composer footer. It no longer
appears in the top bar — see the vitals chart, which carries sync as its
baseline rule.

**Vitals chart** (settled in a two-round GUI gate — chosen **E "instrument"** over
D "typographic" and F "stateful block"; binding mock
`docs/mocks/topbar-vitals/e-instrument.html`, rivals `{d-typographic,f-stateful-chip}.html`).
The top bar's right cluster is a **12-second strip chart** of the box's vitals — the
newest twelve seconds of the same client-side ring the vitals detail plots
(`hostVitals.ts`), re-read once a second. It deliberately keeps no buffer of its own: a
private strip resampled the published reading on a second clock, so the seconds a
reconnect backfilled into the ring stayed holes in the strip while the detail graph
filled — the "empty bars after coming back to the PWA" symptom.

- **GPU busy %** is a row of hairline columns that ticks left each second. Columns
  fade with age so the eye reads direction of travel, and go `--warn` past 85%.
  When the box exposes no amdgpu gauge, a **dashed mid-line** stands in — a flat row
  of zero-height columns would misread as an idle GPU.
- **Tokens/sec** is a `--steel` trace over the same axis: the **whole box's** output speed
  [owner, 2026-12-19], drawn while anything on the box writes and **broken by a gap**
  wherever nothing was generated. It is read off the engine (`llm.prefill_meter`
  `output_reading`): every writing slot of every ready model, timed off its exact decode
  count and summed, so two research helpers on one model read as both together, not one
  helper's speed, and a background job counts too. The box keeps it in its one-second ring
  as each sample's `output`, so the trace survives a reload. It is always the engine's count
  of tokens written, never characters divided by a guess [owner, 2026-12-28]: where the box
  sends no reading, the readout and trace stay blank. A running call's speed on the vitals
  page is its own slot's count too (`model_calls._slot_count`). The two channels share a box
  but not a y-scale, so each is comparable against itself over time and never against the
  other.
- **Prefill tokens/sec** is a `--violet` trace on the same axis, drawn while the box is
  reading a prompt and nothing streams yet [owner, 2026-12-15]. It covers EVERYTHING the
  engine prefills, whatever route or process sent it (a chat turn, an uploaded image, a
  background job, a load's warm-up): while the PWA watches, the api reads every ready model's
  `/slots` in the background about once a second (`llm.prefill_meter`; the frame never waits
  on the engine), times each prefilling slot's exact prompt counter
  (`llm.prefill.PrefillRate`), sums them, and sends the figure as `prefill_tps` on every
  vitals frame. It scales to itself like the decode trace. The t/s readout takes it in violet
  while no words stream, reading `1.5` `k/s` past a thousand so the slot keeps three digits;
  once words stream, the steel decode rate takes the readout back. A stalled stream drops the
  readout rather than freezing on the last figure.
- **Sync is the chart's baseline rule**, and **a healthy connection is silent**
  [decided]: synced draws a neutral `--text-3` rule with no word at all. Only
  `pending` / `unreachable` color the rule (`--warn` / `--danger`) and show the
  word beneath it. This is what replaced the top bar's 8px status dot. Note the
  order of that decision: the word is dropped *and* the color with it, because a
  green rule on its own would make color the only encoding of "healthy" — the one
  thing the pairing rule forbids. Silence, not a green light, is the healthy state;
  the aria-label still reports it. A stalled stream — unreachable server, suspended
  app — **freezes and dims** the trace rather than draining it: the strip's window is
  anchored at the ring's newest sample, because advancing the axis with nothing
  arriving would draw blanks that read as "the box went idle" when they mean "we
  stopped being told". The em-dash readout and the sync word carry the staleness.
- Digits sit in fixed tabular slots and the t/s row keeps its space when idle, so
  no state change can nudge the ellipsizing session title.
- **A reading nobody has is an em dash, not a blank** [decided]. Three states, three
  renderings: a figure when the box answered, `no gpu` when it answered that it has no
  amdgpu gauge, and `—` when the stream is merely down. Blank was the original answer for
  that third case, and it is indistinguishable from an idle box: when the stream died the
  chart drew no columns and the readout showed nothing, so a dead meter and a quiet one
  looked identical. The meter also **reopens a fatally-closed stream itself**: EventSource
  retries a dropped connection but not a fatal one (a 502 while the box redeploys), and
  leaving that stream in place blanked the top bar for the rest of the session while the
  detail screen — reading the server's ring over plain fetches — carried on showing
  numbers. **A silent stream is also treated as dead** [decided]: the route sends a frame
  every second whether or not the reading moved, precisely so silence is diagnostic, and a
  stream can stop delivering while the socket stays OPEN — a proxy buffering
  `text/event-stream`, a half-open connection after a network change. Neither raises an
  error event, so the fatal-close recovery never fires and the meter just sits blank. Six
  missed frames replaces the stream. The server also asks proxies not to buffer
  (`Cache-Control: no-cache, no-transform`, `X-Accel-Buffering: no`); the watchdog is the
  backstop for one that ignores the ask.
- **The meter reports on itself** [decided]. The stream's own health — frames seen, opens,
  errors, reopens, `readyState`, time since the last frame — is on the detail surface
  behind a collapsed row, and beaconed to the box so it can be read through the debug
  token. It is there because the failure is invisible from the server: the top bar sat
  blank while the box served 97% quite happily, and *frames not sent*, *sent but not
  arriving*, and *arriving but dropped* need different fixes yet look identical from the
  box — a connection the browser declines to open leaves no trace there at all. Collapsed,
  because it is a diagnostic and not part of the reading.
- **Every retry clears its own handle** [decided]. The pending-retry handle is not just a
  timer — the reopen path reads it as *an attempt is already scheduled, don't add
  another*. So a callback that fired without clearing it did not merely leak a handle: it
  left the slot occupied forever, and from that moment the silence watchdog could tear a
  dead stream down but never bring one back. The meter stayed blind for the rest of the
  session with no reconnects reaching the box at all. One failed probe was enough to arm
  it, and a probe fails on every deploy, when the route is briefly gone. All retries now
  go through one helper that nulls the handle before running the attempt.
- **The chart and the GPU figure share one grid row** [decided]. They are the pair
  the eye reads together, and laying them out as two independently-centered columns
  put the chart's middle 11px above the figure's — the reserved t/s slot pushed the
  figure down while the sync word's line box pushed the chart up. Row sharing holds
  the two on one line at any `--font-scale`; the sync word gets its own row beneath,
  dropped from flow when healthy so the cluster doesn't hang high in an empty bar.

The honest signal this buys: **streaming fast while the GPU stays cold means a
cloud model answered, not the box.** The first round (A/B/C) folded the launcher
into the readout as a tap target; the owner ruled that out — the bolt is gone
entirely and nothing in the cluster is tappable.

**Vitals detail** (first settled in a three-way GUI gate — **I "drill-down"** over
G "instrument panel" and H "dossier", `docs/mocks/vitals-detail/i-drilldown.html`; level 1
reimagined in a second three-way gate, owner 2026-12-13 — chosen **A "who's using the
GPU" plus C's Speed tab** over B "lanes", binding mocks `docs/mocks/vitals-v2/a-timeline.html`
and `c-ledger.html`, rivals in `docs/mocks/vitals-v2/README.md`; the lane colors since follow "Vitals lane colors", not those mocks; the Speed tab since gave way to speed lines on the graph, owner's variant C of `docs/mocks/vitals-speed-lines/`). Tapping the top bar's
vitals chart opens a **full-screen card** — the paradigm table's answer for a graph plus a
drillable list plus expandable detail — with **two levels**. Its job: a busy GPU is never
unexplained, and every model call says what it is, where it came from, why it ran, and how
fast it read and wrote.

- **One gauge, one sampler, every surface** [decided]. Inside the API there is exactly
  ONE reader of `gpu_busy_percent`: `vitals_ring.sample_loop`, once a second, on a thread
  with a timeout. The probe, the SSE stream and the roster all answer from its newest
  sample rather than taking their own read. Before this there were three readers — the
  supervisor's (feeding the Ops tile every 30s), the API's inline read per stream frame,
  and the ring's — so two surfaces both labeled "GPU" could legitimately disagree, which
  is exactly what the owner kept seeing. Two consequences follow: a stalled read can no
  longer block a request path (it is off the loop, and there is one of it rather than one
  per client per second), and `latest()` returns None once its sample ages past a few
  ticks, so a dead sampler reads as *no reading* instead of a confident frozen number. The
  supervisor keeps its own copy on purpose — separate deployable, no shared package — but
  it feeds only the 30-day history, never a live figure shown next to a live one.
- **The live part of the surface runs on ONE clock, at 1 Hz** [decided]. The graph ticked
  at 1 Hz while the roster refetched every 3s and an open turn every 2s, so three things
  describing the same instant disagreed on screen — a turn's load appeared in the plot
  before its row appeared in the list. On the live ranges (15m, 1h) the graph, the running
  calls, the run log and the box events all move at 1 Hz. The wide ranges' reads (6h and
  up) poll every 5–60 s instead: a week does not change in a second, and its read walks
  the week's rows. The polls chain from completion rather than sitting on an interval: a
  read slower than the period would stack requests, and the moment the box is busiest is
  exactly when this screen is being watched. Each read is held with the window it was
  read for, so a range switch shows *reading…* rather than the last range's answer under
  the new label. Bounded by being owner-only, open-only and foreground-only.
- **Level 1** is a headline (GPU busy now; the range's average, peak and how long models
  were held), the **GPU graph stacked by feature** over **15m / 1h / 6h / 24h / 7d**, a
  legend that doubles as each feature's share, and two tabs: **Calls** (running calls, one
  row per thing across the window, each call on request, then *On the box* and the agent
  runs) and **Speed**. 15m and 1h plot the browser's 1 Hz ring (seeded from the box's
  hour-long ring); 6h and up read the box's host history (5-second samples for two days,
  then one-minute buckets to thirty days, hourly past that) averaged per column, with each column's **peak** dotted above it so a spike is
  not averaged away [decided]. The owner's complaint was that the page stopped at fifteen
  minutes. The worker takes those samples on a task of its own, never between jobs:
  sampled between jobs, a three-minute tool-use review left one reading per job and 6h drew
  the night's busiest stretch as bars with gaps (owner, 2026-12-16).
- **The colors split the GPU reading by who held a model, never by GPU share** [decided].
  Six lanes in a fixed order and color, bottom of the stack up — *Chat & assistant* deep
  blue, *Background jobs* pale lime, *Images* magenta, *Music* cyan, *Games & creatures*
  orange, *Coder* violet — drawn solid in their own `--lane-*` tokens, not the muted
  accents: at one lightness and chroma, steel, green and teal ran together in a column
  (owner, 2026-12-15). The set steps brightness as well as hue (the owner's pick, option C
  of `docs/mocks/vitals-lane-colors/`), the busiest four furthest apart, and every pair
  clears the color-blind and normal-vision separation floors in both themes [decided]. Each
  bucket's reading colored in proportion to the seconds each feature's local calls held a
  model in it, or a render ran (`/api/ops/vitals/attribution`; a render is a row of the
  model-call record with Images or Music as its feature, owner 2026-12-14, and one from
  before renders had rows comes from the box's `image_render` record), and only
  up to how much of the bucket was held at all. The rest stays **gray**: a model load, work
  nothing accounts for. A GPU
  percentage cannot honestly be divided between concurrent calls; model-busy time can.
  Hovering a column with a mouse names the calls in flight in fine columns and each
  feature's share in wide ones.
- **The graph is one timeline; the range buttons are presets** [decided] (owner
  2026-12-22: "drag it left and right and scroll, and then also pinch zoom"; then "the
  view becomes a one stop shop, the pills for time become a preset for a window"). The
  graph shows a window on the box's clock (`screens/vitalsWindow.ts`): two fingers pinch
  its width between 2 minutes and 7 days, one finger drags it back through the last 30
  days (the host history's minute tier and the model-call record), and *15m* to *7d* set
  the width and bring it back to now, as does a double tap or *Back to now* between the
  axis ends, which read the window's clock times while it is away from now. The graph
  loads a window's width either side of the one on screen, cut into about 120 columns per
  window on whole steps of the clock, as fine as the record still holds there (the
  browser's one-second ring for the last hour, 10-second columns of the box's 5-second
  samples for two days, minute buckets after), and re-reads once the fingers lift if the window left those
  columns or a pinch wants a finer step, so zooming in sharpens the bars. The history,
  attribution and speed reads take `until_ms` for a window in the past. A finger never
  opens the column box (owner: "I don't like the little info box"); a mouse hovering still
  does. The headline averages the window on screen, the chips show only while it reaches
  now, and the calls list, medians row, run log and box events stay on the preset (the
  medians row and *models held* hide while the window is away from now).
  Vertical drags stay the page's (`touch-action: pan-y`); on a desktop a trackpad pinch
  (ctrl + wheel) zooms and a sideways scroll drags.
- **The run log and the box's events answer for the moment** [decided]. *Agent runs* and
  *On the box* read at most fifteen minutes and say *last 15m* on a wider range, since
  they are the detail behind a turn or a load, not a week's history. The agent-run list
  has **no empty state**: it used to say *No agent turns* under running model calls, a
  contradiction the owner saw; the calls list now answers what the GPU is doing.
- **Under load, every list is capped at four rows** (settled in a second three-way GUI
  gate — chosen **J "capped lists"** over K "collapsing graph header" and L "segmented
  lists"; binding mock `docs/mocks/vitals-scrolling/j-capped-lists.html`) [decided]. At
  the 15-minute range a working box posts thirty model loads above a roster nobody can
  reach, so each section — the calls, the box's own work, the agent runs — shows
  four rows and offers the rest on a **"Show all N" footer row** inside the list, with a
  **"Show fewer"** to put it back. The cap counts ROWS but never splits a parent from the
  fan it spawned, and one fan always survives however wide: half a research fan reads as a
  fan that lost children, not as a list that was trimmed. The **ordering is what makes the
  cap safe** — a load still in flight and a running turn sort first, so the cap can only
  ever take from the settled tail. Section headings are **sticky**, since an expanded list
  is the only place on the app where thirty rows can pass under one label. K was rejected
  for leaving the scroll as long as it found it, L for putting the box's work and the turn
  that provoked it behind different tabs.
- **The screen's sections may not shrink** [decided]. `.vitals-detail` is a column flex
  container of a definite height, so a section is a flex item — and a flex item whose own
  overflow is not `visible` has an automatic minimum size of ZERO. Both list cards clip
  their corners with `overflow: hidden`, so the screen answered a busy box by squashing
  ten events into one and a half rows and a *Running now 1* card into 20px, and did not
  scroll at all. Every section is pinned at its natural height (`flex-shrink: 0`), and
  anything added here must be a real child of the scroller — a `display: contents` wrapper
  hands its children up to the flex container and puts them out of that rule's reach.
- **Level 2** is a pushed layer that is entirely one turn: what it is doing now, its
  children, **the call** (model, provider, reasoning effort, context window, tools,
  persona), **the run** (id, parent, started, trigger, session, domain, ran-as), the
  triggering message, the **step trail**, and the **raw output** — last, so it can run
  as long as it likes. It climbs back with the chevron and the platform back gesture,
  like every other stacked layer.
- **Raw output has two sources, and says which** [decided]. A parent `/chat` turn still
  in flight has an in-process render accumulator — the only way to see a turn
  mid-answer — and its output is badged *streaming*. Everything else (a sub-agent, which
  never registers a live handle, or any settled turn) reads its stored transcript and
  says so. Collapsing the two would let a finished answer masquerade as one still
  arriving.
- **The graph opens with a past** [decided]: GPU load is sampled once a second into an
  in-process ring server-side (`backend/src/jbrain/vitals_ring.py`) and the browser
  seeds its shared ring from it — on every stream (re)open (`hostVitals.ts`, sized to
  the hole the dead stream left, so a resume backfills the time away for the top bar
  and this screen alike), and on a slow re-seed poll while this screen is open. A
  reload no longer starts the plot empty. Deliberately not
  `app.host_metrics`, which samples every 5 s — a one-minute window read from it is
  twelve points, and writing a row a second to serve a fifteen-minute view would
  multiply that table fivefold for a question that stops mattering a quarter of
  an hour later. The **box-wide output rate** rides the same ring (`output`), and feeds
  the top bar only, since this screen's speeds come from the per-model decode meter and
  the calls themselves.
- **One sample per wall-clock second, stamped on the box** [decided]. The trace showed
  occasional one-second dropouts — a gap in a line where nothing had actually failed to
  record. Nothing was dropping frames; the second was being *aliased away*. The plot gives
  each whole second one slot, and three separate places each stretched the cadence past a
  second: the sampler and the stream loop both slept a full second *after* doing their
  work (so the period was a second plus the work, slipping a whole tick every minute or
  two), and the browser bucketed each reading by the instant its frame ARRIVED, where a
  few tens of milliseconds of network jitter is enough to put two readings in one slot and
  none in the next. All three are fixed at their source: both loops now sleep to the next
  whole second rather than for a whole second, each sample is stamped with the second it
  is a reading **of**, and a frame carries every sample since the last frame sent, so
  neither loop's phase can drop one. The browser plots those stamps, reconciled to its own
  clock by an offset estimated from the frames themselves (the minimum `arrival − stamp`,
  re-based only on a step larger than a wobble). A gap on the trace is therefore a second
  the box genuinely has no reading for — which is the whole point of drawing gaps rather
  than zeroes. The screen also re-reads the box's ring on a slow timer, because the
  seconds a *reconnect* costs are seconds the box recorded and the browser did not.
- **The box narrates what it is doing, not just how loaded it is** [decided]. Between the
  calls and the agent runs sits *On the box, last N* — model loads, the evictions that made
  room for them, image renders — because the surface's commonest reading was a trace
  pinned at 94% above an empty roster, and the heaviest work this box does is not a turn.
  Three properties make it an explanation rather than a log. It is **written when the work
  starts**, so a load in flight reads "loading gpt-oss-120b…" *during* the spike instead
  of being accounted for a minute after it passed. It carries **why**, supplied by whoever
  knew — "to make room for gpt-oss-120b", "an image render needs the whole memory pool",
  "you unloaded it" — which is the difference between two unexplained events and one
  comprehensible swap. And it is **cross-process** (`app.box_events`, not an in-process
  ring like the samples): the worker loads models of its own for deferred transcription
  and ingest, and those are precisely the loads nothing on screen asked for, so a row
  the api narrated is badged only when it wasn't — a *background* chip on the worker's.
  The card is hidden entirely when there is nothing to report; a permanently empty card
  teaches the eye to skip the place the answer appears. A row left open by a process that
  died mid-load ages out as *stale* rather than claiming to still be loading. A **running**
  load also carries **how far in it is** — "loading gpt-oss-120b… 43%", measured as the
  **device-memory delta** against the catalog's projected footprint. The elapsed count
  beside a row answers *how long has this been going*; only the fraction answers *how much
  longer*, which on a load that reads tens of GB is the question actually being asked. No
  figure before the first sample lands, or on a box with no device probe (never a `0%`,
  which reads as stuck), and none on a settled row — "loaded gpt-oss-120b 100%" would put a
  progress figure on a row whose point is that it is over.
- **Every model call is listed and describes itself** [decided, owner 2026-11-18, extended
  2026-12-13]. Creature thinks, Coder sessions, the worker's jobs and every
  feature that runs through the generic `agent.turn` task (campaigns, research, briefings,
  tasks) reach the model with no agent turn around them, so the page once said *assistant
  turn* or *No agent turns* at 98% busy. Each call now carries, from an ambient scope its
  feature opens (`model_calls.about`): the **feature**, **what** it is (*Campaign GM*,
  *Coder*, *Creature*, *Wiki*), **where** it came from (the chat's title, the campaign,
  the repo, the article), **why** it ran (*Narrating turn 14 of The Sunken Keep*), and a
  link to its thing. A call with no scope falls back on its caller and task label. Each
  row reads tokens in (with the cached share), tokens out, and **prefill** and **decode**
  speed; a running call shows *reading the prompt…* or *writing · N t/s* live, from
  output counted every two seconds, and once it writes, **one line of its newest words**
  (answer, thinking or a tool call's arguments) under that, **streamed as the model writes
  it**: the router publishes each call's words through the live hub (`call:<turn>:<id>`,
  ten slices a second) and every line on the page follows one stream,
  `GET /api/ops/vitals/calls/live` (`vitalsCallsLive.ts`), which first replays the newest
  ~2,000 characters of each running call; the card keeps the line's end at the right edge,
  fading the start, and new words fade in as a chat reply's do [decided, owner 2026-12-30:
  "disallow the chunked path"; until then the row's two-second narration glided in like a
  ticker]. The row keeps none of the words. A call sends none of them when it runs inside a
  chat that reads health, finance or location or is let read health statistics or location
  that turn, a worker job (which can read any domain unsaid), or an intake; and the stream
  sends a call only once its row reads under the caller's scope, its ref is not a job's or an
  intake's, the row is not marked walled, and no chat it spoke for, or any chat above it, is
  firewalled (reads health, finance or location, or has health statistics or location on).
  A walled call says so on its row (`model_calls.walled`), and a turn's peek with any walled
  call shows its numbers alone, never its transcript or live rounds; a chat a walled turn
  spoke in stays walled, since what that turn read is still in its context. The call's **own page** shows the
  same words as a chat reply's **last four lines** instead, wrapped with its paragraph
  breaks, the newest line at the bottom pushing the oldest up under a fade, so the list's
  line tells what is active and the page is where it is read [decided, owner 2026-12-18:
  "four lines … like a normal chat reply"]. A call the **debug console** made
  carries an amber *debug token* chip, and groups apart from the owner's own: the token's
  auth marks every call its routes and their background jobs make
  (`model_calls.mark_via`), so the token holder's work is never passed off as his
  [decided, owner 2026-12-17]. A card also shows **the first two lines of what the turn
  was asked** under its title, muted and clamped at two lines, so a run of bare *assistant
  turn* cards can be told apart at a glance [decided, owner 2026-12-22]: the owner's own
  message for a chat turn (never for a walled one), a debug
  probe's prompt; a group shows its newest, and the record drops them after seven days. The
  graph carries **no explanatory paragraph** under it (owner 2026-12-22: "just taking up
  real estate"). **A turn is one card, and opening it peeks into the turn** [decided, owner
  2026-12-22, pick A of the interactive mock]: every call records the run it belongs to
  (`model_calls.turn`, set by `about(turn=…)` wherever a turn runs: a chat, a plan step, a
  reminder, a relay, a task, a helper as its own turn), and the list groups by it, so a
  turn's model calls are one card however many rounds it took and a lone assistant call
  with no turn (a tool-eval probe) is a card of its own. Three or more alike lone cards in a
  row fold under the first as *N more like this*. A tap on a turn's card opens a half-height
  **peek** Sheet (`vitalsTurnPeek.tsx`, `GET /api/ops/vitals/turns/{turn}`, owner only):
  what it was asked, then each round's thinking (four lines, a tap opens it whole), its
  tool calls with their argument, time and a line of the result, and the answer formatted
  as the chat formats it. A running chat turn is **followed on its own event stream** from
  where the read left it (`frames`, `GET /api/chat/runs/{run}/stream?after=`), so thinking
  grows as its newest four lines and the words fade in as the chat's do, instead of being
  re-read every two seconds in blocks [decided, owner 2026-12-23: "blocky and kind of
  stepping on itself"]. A note's pass, a task and a helper are followed the same way: they
  publish their events through the live hub and the api mirrors each as a live turn
  (`agent/turn_feed.py`). A running turn with no stream of either kind is read again when
  one of its calls starts or ends, with the call's newest words under it off the calls'
  stream. Under them the turn's calls, each
  opening its own page. A chat that reads health, finance or location peeks as its calls'
  numbers alone, and shows no first lines on its card, since host telemetry holds no
  domain data; that holds for a task reading one, a helper whose parent does, and a chat
  that can't be found. **The bottom is one tab row, Turns · Calls · Slowest** [decided,
  owner 2026-12-22, pick D]: Turns is the cards, Calls each call newest first, Slowest the
  calls by decode speed with a bar against the fastest; *Stream health* sits under a
  *Diagnostics* heading below, and the list's footnote is behind an (i) by its heading.
  Recorded where every caller passes (the router, the
  gateway proxies, Coder's route), cross-process, kept thirty days. Cloud calls carry a
  *cloud* chip and add no GPU time. The running list is every open call however old; a
  call cut off by a restart settles as *stopped*.
- **Image and music renders list beside the calls** [decided, owner 2027-01-01: "image calls
  show up … their prompt and where they're going, what model they're using"]. A render
  opens a row of the same record (`caller` *render*, feature Images or Music, whatever
  asked for it), so it counts in the legend's shares and sits on its chat's turn card when
  a chat asked. Its card reads *image render*, *image edit* or *music render*, where it came
  from (the chat's title) and what it was for (*Painting a theme background*, *jerv
  painting a picture*), two lines of its prompt, its size and steps, and its model; its
  page shows the whole prompt where a call shows where its time went. It has no tokens,
  so it is never in the speeds. A render inside a firewalled scope keeps no prompt, and a
  prompt is dropped with the previews once no range reaches it.
- **A Qwen3 voice speaking lists the same way** [decided, 2027-01-01]. Every api path to a
  Qwen3 voice (read-aloud, the panels, door talk, narration, a persona's voice, a clone or a
  designed voice) opens a *speech* row (`audio/speech_calls.py`) for as long as the clip
  takes, streamed clips until their relay closes. Its card reads *Qwen3 speech* or *Qwen3
  voice design*, how many characters, and the voice; the words are never kept, since
  read-aloud cannot tell whether they came from a firewalled chat. Kokoro speaks on the CPU
  and is not listed. Not listed yet: a GrowBot creature's named Qwen3 voice and the wall
  kiosk's read-aloud, which ask tts-stt directly without passing the api.
- **Every model call streams, so every call is read the same way** [decided, owner
  2026-12-16: "force all calls through the same streaming path"; "close the other path
  too"]. The vitals row learns a call's first word and running output from its streamed
  parts, and only `converse_stream` used to stream: a tool-use review, a wiki rewrite or a
  vision caption read *reading the prompt… written 0* until its answer was whole, then
  counted the whole call as prefill. The adapters now ask for every answer over SSE,
  `complete` and `converse` included, and hand their parts to the router's one narrator
  (`llm.live`, `router._narrated`); there is no unstreamed request left to fall back on,
  and a whole-answer stream cut short is asked again, still
  streamed, up to three times in all. Only a watched `converse_stream` opens the box's
  prefill row, which feeds the chat's status line. A proxied client that asks
  for a whole body itself still gets one, and its row takes its first word from the
  engine's decode time, counted back from the end.
- **What a screen shows of a call streams too** [decided, owner 2026-12-30: "I thought we
  make it a rule to always use real streaming. Can we disallow the chunked path"]. A thinking
  box or a draft pane is fed the call's deltas over a stream it holds open; it never re-reads
  a stored snapshot on a clock, stitches and paces tails, or falls back to polling when the
  stream drops. DEVELOPMENT.md rule 4; `archive/REAL_STREAMING_PLAN.md`.
- **Prefill and decode are timed by the engine when it can** [decided, owner 2026-12-13].
  llama-server reports its own prompt and generation times; those win. Otherwise the call
  is split at its first token, which counts a cold model load as prefill, and the call's
  page says so. Prefill speed counts only the prompt read fresh, since a cached prefix
  costs almost nothing and would inflate it.
- **A call has its own level 2** [decided]. Tapping a call pushes it alone: status, the
  feature badge, what / where / why, a bar of where the time went (prefill, writing), the
  numbers (prompt in, from cache, prefill speed, written, decode speed, first word), and
  what it ran on (model, task, caller, process, what it belongs to). Under the numbers, a
  **graph of the call's decode speed across its own duration** [decided, owner 2026-12-13]:
  a stepped line from its output count, which is the engine's own: the call's slot's
  `n_decoded`, read every two seconds and kept by the row as `token_trace`, ending on the
  server's count [owner, 2026-12-28: real tokens, never characters over four]. A call the
  engine never reported a prompt size for (the external-coder and Coder relays, which strip
  `prompt_progress`) shows no live count until it settles. The prefill stretch is shaded
  and labeled by its average. Prefill is one number because the engine reports the prompt read only as a
  whole, and drawing it on the decode scale would put two measures on one axis. A chat call
  whose turn is in the run log links to that turn's level 2.
- **Speed rides on the graph as two lines** [decided, owner 2026-12-15, variant C of
  `docs/mocks/vitals-speed-lines/`; replaces the Speed tab and its per-call dot charts;
  revised owner 2026-12-16]. Over the GPU bars, dimmed only to 80% (45% washed the lanes
  out), the **prefill** (steel) and **decode** (amber) speed of the **busiest on-box
  model**: one model, since two models' speeds on one line would read as the box speeding
  up when it only switched models; cloud calls hold no GPU and are not drawn. **Each line
  covers only its own phase of a call**: prefill from the call's start to its first word,
  decode from there to its end. A call reads, then writes, never both at once, and drawing
  both speeds across the whole call showed the box doing both at the same moment; on a
  wide range a column still holds both phases of many calls, two averages over one stretch
  of time. **Each column is a level step** across its own width, like the bars, joined only
  to the column before it: **any column with no call breaks the line**, so idle time never
  reads as a slope from one call to the next. A column's value is the tokens its calls moved
  over the time any of them ran there, so **calls running at once add up** (three helpers
  draw the model's whole speed, as the top bar does) while calls one after another keep
  their own speeds; for **decode up to six hours** it is instead the box's own reading of
  the writing, tokens over the seconds any call was writing per column from each call's
  output trace, so a call that slowed as its context grew sinks across its span, and a model whose
  only call is still writing is followed too. For **decode on 15m and 1h** it is first the
  box's **decode meter**, the engine's own `n_decoded` per slot read with the prefill meter
  and kept beside it in the ring per model, the followed model's streams writing that
  second summed (owner 2026-12-20: three helpers drew one helper's speed); the calls'
  traces fill only the columns the ring has no reading for. For **prefill on
  15m and 1h** it is the box's **prefill meter, kept once a second** in its in-memory ring
  beside the GPU reading (`vitals_ring`; the ring asks the meter every second, so the meter
  now runs for the life of the process, not only while a screen is open), averaged per
  column over the seconds it was reading: a long prompt that slowed as it grew shows the
  slowing, and while the box reads a prompt now the chip shows that speed and the newest
  column is dashed. The meter is box-wide (every slot of every model on the box), as the top
  bar's prefill trace is. Past an hour the ring has no record, and prefill is one number a
  call, since the engine reports a prompt read only as a whole. Columns a
  running call writes in are dashed. **Each line has its own scale** (prefill on a band of
  92% of the height, decode on 55%, so they usually lie apart): prefill runs around ten
  times decode, and one linear axis would flatten decode against the floor. So there is
  **no numeric axis**; the newest speed (a running call's own, else the last finished
  call's) rides as a **chip** in a gutter at the right edge, chips pushed apart when they
  would touch. Scrubbing a column adds the newest call reading and the newest writing in
  it to its tip. Under the range picker, **one row of the model's medians**: decode,
  prefill, from cache, first word. The range's five slowest calls (by decode) fold into the
  calls list behind *Show the slowest calls*. The speed read polls with the range, every
  5 s at the fastest, and keeps a few hundred calls per model **thinned evenly across the
  window** (the newest call in each of a few hundred bins on the wall clock, so a poll
  keeps the calls the last one kept and the line holds still), never the newest N, which
  on a busy box cut a week's line to its last twenty minutes; calls the faster call list
  shows finished since that read join the line, so a call never drops out between the two
  polls.
- **A load says so in the chat too, on the line above the composer** [decided]. The same
  reading, deliberately duplicated onto the conversation surface's status line
  (`AgentStatusLine`): *Loading **gpt-oss-120b**… 43% · 12s*. A cold 120B takes the better
  part of a minute to read in, and for every second of it that line said "Thinking it
  through" with a climbing timer — the agent looking hung during the heaviest work the box
  does. It **outranks** both the turn's own phase and the plan's between-steps countdown,
  because until the weights are resident neither of those can move. It shows with **no turn
  running** as well: a load the owner started from Settings, or one the worker started, is
  why the next thing they type will sit there, and saying so before they type it is the
  point. Its clock is the **load's**, from the box's own record, not the phase it replaced.
- **The fraction is measured, not narrated — and it covers the whole wait** [decided]. A
  load span is **two phases with two different sources**, because MEASURED on the box one
  cold gpt-oss-120b span ran 198.7 s and split 80 s reading the weights, then 118 s in the
  priming warm-up. The second is 60% of the wait the owner sits through.

  Phase one, the weights read, is measured by the **page-cache sweep's own accounting**
  (`llm.local_gateway._sweep_page_cache_during_load`): every GiB that appears in `Cached`
  is a GiB that came off disk, so the running total survives the drops that keep taking it
  back out. Phase two, the warm-up, is measured by its **prefill** against `/slots` — the
  same mechanism a real turn's prefill uses, so the two cannot drift apart. The fraction is
  mapped into 0–40% and 40–100% by their measured shares, so the bar keeps advancing across
  the phase boundary rather than restarting.

  It is **not** the load watchdog's device-memory samples, which is what shipped first and
  is what the earlier version of this entry claimed. Device memory is the **reservation**:
  llama.cpp commits the whole GTT buffer before it reads a byte (measured — 57 GB committed
  up front), so that reading was already at 0.78 four seconds into a 198 s span, then flat
  at 0.99 for the last two minutes. It was not wrong about the load — it was accurately
  describing a load that had finished while a phase nothing measured ran on. The watchdog is
  a watchdog again: a question about the booking, which is exactly right for catching a
  runaway and wrong for "how far in is this".

  Before that it was a parse of llama-swap's log buffer, which had **no source on this
  build** at all: the model loader prints nothing at the default verbosity, so every
  consumer had only ever received `null`. Three attempts, each shipped without being checked
  against a real load; the pattern that ended it was measuring on the box first.

  It is written where it is read from, so the vitals list, the chat line, and the code-mode
  loading bar cannot report different percentages. The denominator is the catalog's
  projection, which drifts (measured 69.26 GiB against a predicted 68.55 on that load), so
  the fraction is clamped — a model that outgrows its estimate reads as arrived rather than
  as 118%, and one the catalog over-predicts sits short of full, which is honest: the rest
  is not known.
- **The wait after the load says so too** [decided]. Once the weights are resident a long
  prompt still spends tens of seconds in **prefill** before the model can say a word, and
  that silence is the same failure the loading line was built to end, one step later in the
  turn. `llm.prefill` reads it from llama-server's `/slots`, on a schema **measured on the
  box** rather than guessed:

  - `n_prompt_tokens_processed` is the numerator — exact, monotonic, advancing one batch
    (2048) at a time.
  - `n_prompt_tokens_cache` is the prefix the KV cache already held, and it is **not** in
    the numerator: these tokens are never processed.
  - `n_prompt_tokens` is **not** the total. While a slot is busy it reads
    `processed + batch + cache`, a window trailing the work by one batch; the true total
    appears only once the slot settles. Used as the denominator it reads 0.75 where the real
    answer is 0.50. It is still a **floor** on the total — it is clamped at it, measured —
    so it is worth taking when it comes out above our own estimate.
  - `next_token[0].n_decoded` separates "still eating the prompt" from "answering", which
    `is_processing` alone cannot.

  So the numerator is exact and **the denominator is not in the body**. It comes from us:
  the prompt's own character count over a chars-per-token ratio that every completed turn
  corrects from its real `usage.prompt_tokens`, **less the cached prefix**. Approximate on
  purpose and clamped, and cheaper than the exact alternative — llama-server's `/tokenize`
  would cost a second full send of the prompt per slow turn to remove an error a handful of
  turns removes anyway. Nothing is drawn for a turn that answers inside three seconds, or
  for a first reading that has not got a batch in yet, which is what keeps a prompt-cache
  hit — measured returning instantly on an identical repeat — from ever flashing a bar.

- **The bar measures the work, not the prompt** [decided]. Scaling it to the whole prompt
  was wrong for every round of a tool loop, which is most of what a long turn is. MEASURED
  2026-08-29, the same prompt sent twice: cold it was 18,057 tokens with an empty cache;
  with a new tail appended, 22,561 tokens of which the cache held 18,054, leaving 4,507 to
  eat. The owner's own turn after a `web_fetch` was the same shape — a 38,207-token prompt
  whose page was ~8.7k new tokens — and the line read *Reading your prompt… 11%*, climbed to
  22%, and vanished. A bar that never finishes reads as a box that gave up. Taking the
  reused prefix out of the denominator makes the figure the fraction of the work **this
  request actually has to do**.

- **It says what it is reading** [decided]. *Reading **your prompt*** is true only on the
  first round: after that the conversation is in the cache and the one new thing in front of
  the model is the result that just came back, so the line reads *Reading **what web_fetch
  returned*** — the tool named where one name covers the round. The phrase is written where
  the prompt is assembled (`llm.router._reading`), rides the same row as the fraction, and
  both surfaces repeat it rather than guessing: the status line and the vitals row cannot
  describe different work. It is not named by model, on either wording: while the weights are
  still arriving the model's name answers "why is nothing happening", and once they have
  arrived it explains nothing. One exception names the cause instead: a jerv turn whose
  render compacted the chat (the stream's `history_compacted`) re-reads most of it, minutes
  on a long one, so until that turn produces anything its first read shows *Compacting **a
  long chat**…* (`status.compactingPrefill`); every later round reads normally.
- **A chat reads only its own prefill** [decided]. A load is the whole box's (nothing moves
  until the weights are in), but a prefill is one run's wait, and the box reports its newest
  open one whoever owns it. At 05:01 on 2026-12-17 the owner's music-video chat read
  *Reading **what gmail_search returned*** while the 05:00 Email overview task read its
  search results (owner: "we have bleed through"). The prefill row carries its run's
  `model_calls` ref (`chat:<uuid>`, `task:<uuid>`; `box_events.ref`) and the chat drops any
  prefill that is not `chat:<its id>` (`status.loadForChat`), falling back to its own turn's
  line. The frame carries every open prefill (`others`), since with helpers reading too the
  newest is often one of theirs. On Gufo each call's figure is the engine's own count for that
  call, from its stream (`prefill.StreamedPrefill`), with the prompt, cached and read token
  counts beside the fraction; a pinned engine's is still estimated off its slot. A sub-agent's prefill names the child chat, so its parent shows its own tool line.
- **It rides the stream that is already open** [decided]. The load is a field on the 1 Hz
  vitals frame (`/ops/vitals/stream`), not a poll or a socket of its own. That stream is
  already open on every screen, already foreground-gated, already access-probed, and
  already ticking at exactly the cadence a load indicator wants — so the chat line costs no
  new connection and cannot disagree with the trace beside it about what second it is.
  The answer is read **once per second for the box**, not once per client per surface: a
  screen with several readers open would otherwise make a database round trip each, every
  second, during the one minute the box has nothing to spare.
  Every path that gives up on the gauge — a fatal close, a silent socket, backgrounding —
  drops the load with it, so a line can never sit there naming a load that finished four
  minutes ago.
- **The detail plot is its own stacked column chart** (`components/StackedGpuPlot.tsx`)
  [decided, 2026-12-13]. It replaced the shared Ops sparkline (`TimeSeriesPlot`) because
  a line cannot be split by who caused it, and the token-rate panel went with it: the
  calls now carry their own prefill and decode speeds, per call and per model. **GPU busy
  stays pinned to 0–100%**, so an idle box does not draw as a mountain range.

What this surface is careful about:

- **A column grid anchored to whole steps of the box's clock** [decided]. 15m draws 90
  ten-second columns, 1h 120 thirty-second ones, wide ranges up to 168. The grid ends at
  the column holding "now" and its edges are multiples of the step, never derived from
  the moment of a read: an earlier scheme took its edges from `Date.now()` each tick, so
  the partition slid a fraction of a column every second and samples visibly hopped
  between columns. The ring's samples (on the phone's clock) are moved onto the box's
  clock before bucketing, so the colors, the call times in the tip and the GPU reading
  line up whatever the phone's clock says. The box answers on the same grid: its
  attribution buckets also sit on whole steps of its clock, the last one holding now. The
  first build anchored only the page, and the box's buckets, starting at now minus the
  window, moved every edge by a fraction of a column on every read, so the colored part of
  each column changed shape as the owner watched. An attribution read for another range is
  not drawn onto this grid.
- **A value at the floor still draws a line** [decided]. The plot reserves a stroke's
  width inside its own box at both ends, because a series sitting exactly at its scale
  minimum — a token rate of zero, the commonest case — landed on the viewBox edge with
  half its stroke clipped away, and a real zero became indistinguishable from no data.
  That is the one distinction these plots exist to keep: a **gap** means "we were not
  told", a **floor** means "it was zero". Nulls still draw nothing at all.
- **A turn opened from a call's page climbs back to the call** [decided]. The layer id is
  `call:<id>|<run>`, and back strips the last part, so a call, then its turn, then back,
  lands on the call, as back does everywhere else.
- **The verbatim prompt is shown, from memory only** [decided]. It is captured as each
  model call goes out and held in a process-lifetime ring
  (`backend/src/jbrain/agent/prompt_capture.py`), never written to a table. An assembled
  agent prompt is a verbatim copy of everything the turn retrieved — including whatever
  crossed the health, finance and location domains — so persisting it would duplicate
  data whose protection is row-level security into a new artifact every backup then
  carries, to answer a question about what the box is doing *now*. A restart empties it
  and the screen says the prompt was not recorded. It is collapsed by default (the
  largest thing on the surface) and states its own clipping when a prompt is too long
  to render whole.
- **A busy GPU with an empty roster is a real state**, not a bug: GPU busy covers the
  whole box, image generation and model loads included. The empty state explains that
  in words instead of looking broken.

**Making the chart a control** [decided]: the drawing is untouched at 48×20, and only
the hit area grows to clear the 44px minimum. It also stops being an `<output>` when
tappable — a live region that is also a control would announce the whole reading on
every 1 Hz tick — so it becomes a button with a stable name.

**Segmented control** — pill row on `--surface-2`; inactive segments
transparent with `--text-2` label + icon; active segment gets the
*context-appropriate* accent tint background with accent icon and `--text`
label (Entry=accent, Research=amber, Medical=rose, Financial=green). The picked fill runs to
the bar's edges (a `<fieldset>` bar sheds the browser's own padding), and where the screen sets
no `--mode-tint` it falls back to the accent.
**It is the only tab bar and the only pick-one row** (owner 2026-12-23: "Standardize it to the
correct one"). A tab bar (`role="tablist"`) is a `.seg-row` of `.seg` tabs, `.seg-on` on the open
one, icons in `.seg-ic` and a count in `.seg-n` (which takes the bar's `--mode` when picked); a
pick-one value row is `PickOne` ("Pick-one control"). A screen may tint its bar by setting `--mode`
/ `--mode-tint` on it (Data's steel / amber / rose per task, Music's teal, Image's violet); over a
`PickOne` that needs a doubled selector (`.pick-one.cam-pick`), since `.pick-one` sets the accent
at a class's weight. A screen's class on a bar holds only margin, width and tint, never its own
segment look. `frontend/src/segBarGuard.test.ts` fails a tablist that is not a `.seg-row`, a tab
that is not a `.seg`, or CSS styling a picked state of a home-made `-seg` / `-tabs` / `-steps` /
`-picker` row. Its allowlists hold the few the owner picked as their own drawing: Tasks' group
chips, the wall panel's night colors drawn in
themselves, and the image card's icon-only Compare / Edited. Not covered: on/off switches,
multi-select filter chips, buttons that act, and lists of option cards with a line of detail.

**Pick-one control** (owner 2026-12-23, after the chat panel's Reasoning row: "the reasoning
level in the component that I like … a lot of the other ones with random pills") — whenever the
owner picks one of a few values, it is **`components/PickOne.tsx`**, never a row of loose pills.
It is the segmented control's joined bar (`.seg-row` / `.seg` plus `.pick-one`): one hairline
box, equal-width segments split by hairlines, the picked one `aria-pressed` with the accent tint
and a `--text` 600 label, the rest transparent with `--text-2`. A `<fieldset>` names the group.
- **A second line** (`sub`, e.g. *(default)*) stacks under its label at 0.8em in `--text-3`, so it
  is always smaller than the label at any text size.
- **A danger value** (`warn`, e.g. *Delete it*) tints `--danger-tint` with `--danger-text` when
  picked, instead of the accent.
- **Too many to fit** — past five options the bar folds into rows of three inside the same box,
  every cell keeping its hairlines. That is the one fallback: no wrapping pills, no sideways
  scroll. A list that would run past about nine is a list of radio rows or a Sheet instead.
- **Tapping the picked segment does nothing**; picking acts at once, with no Save.
- **Not for** filters that switch on and off on their own (the Artifacts shelf's ★ Finals, the
  map's layer chips, Runs' kind chips) or buttons that act (presets that fill a form, a trick to
  run): those stay chips.

**Card / tile** — `--surface`, 16px radius, hairline border. Hub tiles:
3-column grid, outline icon top, 16px/500 title, 12px `--text-2` description.

**Composer** — the signature surface: card with mode segments on top, large
16px placeholder body, footer row with status dot + context microcopy left
(*"Files to notes/medical/ · PDFs staged."*) and paperclip + send icons right.

**Buttons** — primary: accent-tint background, accent text (no solid fills);
secondary: `--surface-2` + border; destructive: rose-tint + rose text;
ghost: text-only. All 12px radius, 44px min height. Destructive actions get
an inline confirm (button morphs to "Tap again to confirm") — `window.confirm`
is a Phase-0 placeholder to be replaced.

**Inputs** — `--surface-2` fill, hairline border, 12px radius, 16px text;
focus = 2px `--accent` ring (`:focus-visible` only). Selects match.

**Lists** — full-bleed rows inside cards, 1px `--border` separators, 44px+
rows; leading icon optional, trailing chevron for navigation.

**Badges** — 12px text on the relevant tint, pill radius (e.g. `running`,
`healthy` in the Ops screen).

**Meters** — 6px pill-radius track on `--surface-2`; fill is `--ok`, turning
`--warn` above 80% and `--danger` above 92%. Always paired with a text
value — the bar is a glance aid, never the only encoding.

**Status-card grids** — glanceable per-item status (Ops containers and
similar) uses **half-width cards** in a 2-column grid, not full-width rows
(settled in Phase 1 polish); names/images truncate with ellipsis rather
than wrapping.

**Ops Host tile** — the tile that **turns red by itself**. A failing host setting puts a
rose dot and *"1 issue"* on the Host tile on the Ops grid without being opened; all holding,
it reads *"all good"* and stays quiet. The asymmetry is deliberate and is the reason the
check exists: `ttm.pages_limit` sat misconfigured for weeks and nothing said so, so a page
the owner has to think to open would not have helped. On the page a failing row earns the
space to state what breaks and what to do; a passing row is one quiet line. Remedies that
need a shell are prefixed **"Needs host access:"** rather than being styled the same as the
ones an Update fixes — the owner has no terminal (CLAUDE.md #10), so "press the button" and
"plan a reboot" must be distinguishable at a glance.

**Ops Engine page** — a calm status page whose one *Change* picks what Gufo serves. The
Standard / Flash-Next segmented control the 2026-10-02 GUI gate chose (binding mock then
`docs/mocks/engine-switch/a-segmented-toggle.html`, round record in
`docs/mocks/engine-switch/README.md`) left when the owner settled on Flash-Next (2026-10-10);
the Gufo engine (`docs/plans/GUFO_ENGINE_PLAN.md` G2) brought a choice back, and the owner
picked **C, one Engine row and a Sheet** (binding mock
`docs/mocks/engine-three/c-engine-sheet.html`, 2026-12-18; rivals A and B and the round record
in that folder's README). Since 2026-12-22 Gufo is the only engine
(`docs/plans/GUFO_ONLY_ENGINE_PLAN.md`): the mock's Standard and Pooled radios are gone, and
the Sheet holds Gufo's choices alone. The confirm, guard, progress and rollback registers below
are still the engine-switch mock's.

- **The Engine row** names what Gufo serves — *Gufo · {model} · {pool} · {K/V}* — and beneath
  it the session count and *serving since HH:MM*. Its *Change* (disabled while a change runs)
  opens the **engine Sheet**; there is no separate Model row.
- **The engine Sheet** lists Gufo's models (`GufoModelOptions.tsx`, formerly
  `FlashModelSheet.tsx`; `GUFO_ENGINE_PLAN.md` G7) as radios, the serving one marked *serving*,
  each with its quant, its own **Pool** buttons and what a load books, in the server's own
  figures (`gufo_models` on the engine read, whose `load_choices` price every pool and K/V
  type — the page never estimates one). An uninstalled model is a disabled radio reading *not
  installed* with *Download in LLM Settings*. The **K/V cache** *q8_0 · default* | *f16*
  buttons and a memory bar (*Loads N GB of T GB GTT · L GB left*, then *With C GB of
  checkpoints, N GB of the box's T GB · L GB left*, since checkpoints are system memory; the bar
  is drawn against the whole box, the load in steel and the checkpoints past it in amber, and the
  Gufo row and the confirms give the same total; and what the other type would cost) follow the picked model; a model whose K/V is fixed (Flash-Next's F16) shows
  none. Between them a **Chat checkpoints** dropdown (owner, 2026-12-22: "drop down menu
  style") sizes the memory that lets a chat stopped mid-answer resume: *Off* | *5 GB · chats to
  350K* | *10 GB · chats to 700K* | *16 GB · chats to 1.15M*, in the server's figures for the
  picked K/V type, shown only for a model that offers a choice, with a line saying it comes on
  top of the load. A different model on a running Gufo arms *"Serve {model}?"* / *Serve it*, the
  model-change confirm. The primary reads
  *Nothing changed*, disabled, until a choice differs from what serves. Nothing runs from the
  Sheet: *Continue* closes it and arms the page's confirm. The mock's speed comparison is
  left out until the server reports per-engine speeds.
- **What Continue arms.** With Gufo stopped, *Start Gufo* arms a confirm that says what
  pauses and what loads (model, pool, K/V and its GB); there is no other engine to switch to
  or roll back to, so a failed start leaves no local engine up and says so. What the choice
  sets on a stopped Gufo (a pool, its K/V) is **saved directly at Continue with a note**
  (*"Gufo's K/V is set to f16; it applies when Gufo next starts."*), since nothing resident
  reads it. On a serving Gufo, a K/V change arms *"Change Gufo's K/V to {type}?"* / *Change it* and a pool change
  *"Resize Gufo's pool to {N}?"* / *Resize it*; both say Gufo **unloads now** and reloads on
  its next call, and give the memory before and after. A checkpoint size alone arms *"Set chat
  checkpoints to {N} GB?"* / *Change it*, with no before and after, since the load is the same. Those settings are saved only from the
  confirm (a Cancel leaves them as they were).

- **Recovery leads back to Gufo** — *Try again* after a failed start, *Start Gufo* when no
  engine is up — and each, like
  every Sheet choice, only **arms an inline confirm** that states the consequence (pause,
  drain, smoke, automatic rollback) with Cancel / *Start {engine}*. When the server's `guard`
  says now is a bad time (the nightly window, a workflow run) every confirm says so, and its
  *… anyway* (rose,
  `force: true`) stays disabled until a separate **"I understand — nightly jobs may fail"**
  box is ticked; the tick is bound to that guard's text. Force must never land under a
  finger: if a guard appears while a confirm is open, the *same* button turns disabled — it
  is never swapped for an enabled one under the tap. With no guard there is no force control
  at all. A confirm armed against one engine is dropped if the serving engine changes under
  it. A chosen engine that cannot start (not installed, a one-shot running) is offered no
  action rather than a dead one.
- **Gufo's models** follow the model-row mock (`docs/mocks/flash-model/a-model-row-sheet.html`,
  round record in its README), first drawn for the Pooled engine. A resize of the model serving
  now arms *"Resize {model}'s pool to {N}?"* / *Resize it*, which says it **unloads now** and
  reloads on its next call — with the guard and its tick as above. A Sheet confirm is dropped
  when a change starts or the served model changes. While a model change runs, and in its done
  and rollback notices, the models are named, not the engine.
- **Cancel only while draining** (*"Cancel — nothing has stopped yet"*,
  `POST /api/settings/llm/engine/cancel`), and only while the server offers the route; a
  server without it (404) stops being offered it. A canceled switch ends **neutral** —
  *"Switch canceled — X still serving"*, no amber, no rose — because nothing was stopped.
  Every surface reads endings from one `isTerminal()`, so a new terminal stage cannot
  leave the banner saying "Switching…" forever.
- **No local engine up** is the one state louder than a rollback: a rose, non-dismissable
  *"No local engine is up — reason"* on the page and the banner, with *Start Gufo* (a
  real, confirmed start; there is no fallback engine). It is read against what is running now, so it clears itself the
  moment an engine is up again.
- **Progress is phased text + a five-step list with timestamps + the notes tail** —
  Drain → Stop → Start → Load → Smoke — the Server-update register, no fake bar.
- **Readouts are label rows** — Engine (desired vs effective),
  Memory (GTT used / pool, host free), Decode, Last smoke (per-probe chips), Engine
  log. Anything the api does not report reads **—**, never a guess (`decode_tps`,
  `effective_since` and `fallback_reason` render when the server sends them). A failed
  read keeps the last reading under *"Can't reach the engine · last read HH:MM"*.
- **One shared store** (`engineState.ts`) feeds the page, its tile and the banner: the shell
  polls on a 30 s idle beat and every 2 s while a switch runs, backs off 2 → 4 → … → 30 s
  on failed reads (reset on success), pauses while the app is hidden, and stops only on a
  403 — until the next foreground signal (a 404 is transient: mid-update the api is briefly
  an older build). They can never disagree about whether a switch is happening, and a
  header costs no request.
- **LLM settings follows the engine**: the model Gufo serves is locked on its Models list
  (*Serving*: no switch, no Remove), and the box refuses to switch it off (409, shown under
  the row). A model switched off in Settings is left out of Change's model choice
  (`switched_off` on `gufo_models`), unless it is the one serving, and the box refuses a
  switch to it (409). With one engine there is no off-engine model and no "switch engines"
  sentence. LLM Settings' Engine card shows this section **compact** (`LocalEngineSection
  compact`): the Engine row with Change and the Memory bar, without Decode, Last smoke or the
  log, which stay on Ops.

The page has **no prompt-cache knobs**: *Keep chats on disk* and *Prompt cache disk* set the
retired llama.cpp engines' SSD cache and went with it (`docs/plans/GUFO_ONLY_ENGINE_PLAN.md`
W2), as did the update's *Track newest llama.cpp* and *Fast Qwen loads* switches. Gufo's own
cache is sized with its model (the Sheet's memory choice) and keeps only primed prefixes on
its disk tier.

**KV pool view** (GUI gate settled 2026-10-03 — chosen **C, a quiet row line + a Sheet**;
binding mock `docs/mocks/kv-pool/c-slot-sheet.html`, rivals A "summary that expands to a
table" and B "stacked bar of caps" kept beside it with the round record in
`docs/mocks/kv-pool/README.md`; behavior `docs/archive/FLASH_NEXT_ENGINE_PLAN.md` F3b; drawn
for the retired Pooled engine's slots and kept for Gufo's sessions,
`docs/plans/GUFO_ONLY_ENGINE_PLAN.md` W2). Gufo serves **one shared KV pool**
(`kv_pool.n_ctx`) across `kv_pool.n_slots` **floating sessions**, each call capped by its
role. Its window and session count are set by the entry (Ops → Engine), and the server
refuses changes to them (409), so the row has no per-model selects. The API sends one row per
**role** (`slot` is the row's index, `role`, `label`, `cap`).

- **Pool models only** (`kv_pool` non-null): the *context window* select gives way to one
  line — *KV pool · **2M** shared · 14 sessions* on Qwen4 (`n_slots`, else the row count), a strip of
  **one unlit tick per session**, and **View roles →**. *Keep loaded* and *image detail* are
  unchanged.
- **The Sheet** (the shared `Sheet`, "Modal system") is read-only and says so: a lock and
  *set by the engine*, and the lede *One shared memory pool; its N sessions float between
  these jobs*. Three stat tiles (Pool, Sessions, Caps total), then **one row per role** —
  label, a **role chip** and a **cap bar** scaled to the largest cap — and **Done**. Tapping
  a role adds one line on what it serves (a frontend role → sentence map; the API carries
  only the label). No warm-slot chip, chat-pair holds or overflow link: Gufo places no slot
  for a role.
- **Role hues pair by job family** — steel for you (interactive, and voice: jerv light on the
  watch), amber for background work (ingest, scheduled), violet for agents (research, Coder),
  green for writing (workshop, pet), gray for small and growbot. An unknown role reads gray rather than failing.
- **The overcommit is a light footer, not a warning**: the caps add up to more than the
  pool, because not every job runs at once, and when a request needs room Gufo reclaims idle
  sessions first. Pool sizes format in binary steps (e.g. 512k, 1.34M) so the overcommit is
  stated truly.
- **Caps only.** Live use is the Context sheet's, so the mock's live states (an *In use*
  tile, lit ticks, filled bars, per-slot state dots) stay out of this Sheet. Nothing is
  estimated.

C won because it keeps the model row as short as its neighbors while the whole pool is
one tap away, and gives the slots the most room and the friendliest labels. Its cost — the
ticks are a hint, not a reading, and it adds a Sheet — is carried by the Sheet being the
one the modal system already has. A's inline table was dense on a phone and only *said*
the caps exceed the pool; B drew the overcommit best but was the tallest row (~330 px),
added a new chart pattern to LLM settings, and left Kid pet a sliver reachable only from
its legend.

**LLM Settings: one page for what runs on the box** (owner, 2026-12-23: the old page was "all
over the place"; "combine LLM and engine into one common GUI"; binding mock
`docs/mocks/llm-settings-refresh/v2-one-level.html`, round record in its README). Three cards,
then AI usage (the mock's Code mode card went with jcode, CODER_SESSIONS_PLAN C5):

- **Engine.** Ops → Engine's section, compact (the Engine row with *Change*, the Memory bar),
  the served model's KV pool line and the stale-gateway warning, then one pointer line:
  *Thinking, free memory and putting models back: Server settings → Engine & models.* Those
  three are owner-wide choices, so the settings sweep (W2) moved them there; what is per model
  stays here.
- **Images and music.** ComfyUI's state with Free / Stop / Start, the recommended set's
  Download while one is missing, and **Keep loaded after a render**.
- **Models.** One list for every model, language, image and music alike, under **On the box
  | Catalog** tabs and an **All · Text · Image · Music** filter. Every row has one shape: the
  name with a kind chip, one line of size and state, the control on the right. *On the box*
  gives every installed model a switch (the one the engine serves reads *Serving*, locked).
  *Catalog* gives every model **Download** or **Remove**: Remove takes a second tap to
  confirm, a queued download shows its percentage and *Cancel*, a queued remove shows *Keep*,
  and the language models' queue bar (*N to download · GB*, *Download now*) sits under the
  list. FLUX.2 klein's generate and edit share their files, so the catalog shows the pair as
  one row whose Remove takes both, while on the box each keeps its own switch.
- **Retired with it**: the On-box models drawer and its shared meter, the routing tier cards
  and per-task overrides, Stage / Load / Unload, *keep loaded* pins and the image detail
  floor per model. Gufo serves one model, so none of them changed what runs.

**The engine's one thinking level** — set in Server settings → Engine & models → *Thinking*
since the settings sweep W2, as a pick-one bar rather than a select (first drawn 2026-10-03 as the Flash-Next reasoning card,
binding mock `docs/mocks/flash-reasoning/b-flash-card.html`; behavior
`docs/archive/FLASH_NEXT_ENGINE_PLAN.md` §4c, Gufo-only since 2026-12-22,
`docs/plans/GUFO_ONLY_ENGINE_PLAN.md`). While Gufo serves, every task runs on its one model at
**one thinking level** (owner, 2026-12-23: the model is fast, so its own recommended level
suits every task). The level is stored apart from the routing picks (`engine_efforts` on the
LLM snapshot).

- **It names the model the engine serves**, never the first catalog entry on it: the
  Thinking default (*Qwen4's default*) and the Keep earlier thinking hint
  read the server's `model_label`, cut to its name and build (*Qwen4 35B-A3B Q8 engram*). An
  older server that sends none gets *the model's default*.
- **One Thinking pick.** *Default* (the model's own recommended level, `model_default`) first, offered
  once, then the other levels it honors (`levels`) by what they do: *Off* (none), *Light*
  (low), and *Medium* / *High* where a model takes more. The hint says what runs (*Every task
  thinks as Qwen4 recommends.*, or *Every task thinks at light. A chat's own pick still
  wins.*). A stored level the model no longer takes stays listed so the pick can show it;
  the box runs the default meanwhile. While Gufo isn't serving, a note says the level applies
  the next time it does, and the level can still be set.
- **No optimistic state.** Every write returns the whole snapshot. Only its `engine_efforts`
  is taken. A pick is locked while its own write is out, and a write's answer that an earlier
  one overtook is dropped. A refusal (422) shows under it.
- **An older server** sends no `engine_efforts`: the Thinking line is absent.

**Ops Data card** (settled in a three-way review — inline card won over a
backup-vault list and a guided transfer sheet): a "Data" section with two
inline buttons. **Export backup** runs a supervisor one-shot that bundles
the database dump + blob files + manifest into one `.jbrain.tar`, then the
browser downloads it. **Import backup…** picks a file, shows
`name · size`, and arms a rose tap-again confirm that names the
consequence ("current data is overwritten"); a safety backup is taken
first, the stack restarts mid-import (the card tolerates the api being
unreachable, like Server update), and success offers **Reload app**.
**Reset DB** (right of Import, danger-styled) is a testing convenience
with the same double-press confirm — tap arms "Tap again — erases ALL
notes and data" (3s auto-disarm) — that takes a safety backup first, then
truncates all content data (notes, attachments, chunks, jobs, the entity
graph, facts, review items, analyses) and empties the blob volume while
auth/identity, domains, and llm_usage telemetry survive; the worker
restarts and success offers **Reload app**.
Progress is phased text + the one-shot's log tail, matching the update
card — no fake progress bars. **The Data flows now live on their own
card-launcher screen, not Ops** — see "Data screen" below; the behavior
(one-shots, tap-again confirms, reload-on-done) is unchanged.

**Data screen** (settled in a three-way review — reference mock
`docs/mocks/data-screen/data-c-segmented-tasks.html`; rivals A "action
list" and B "status dashboard"). The export / import / reset flows, lifted
off the Ops screen in the B3 redesign, get their own **card-launcher
destination** (a Data tile under SYSTEM; `DataScreen`). Chosen **C —
segmented tasks**: a **Backup · Restore · Reset** segmented control shows
**one focused task at a time**, the active segment taking that task's accent
(backup = steel, restore = amber, reset = rose, via the shared `.seg-on`
`--mode`/`--mode-tint`). Each panel is a guided surface — a task lead
(icon + one-line intent), then either an at-a-glance **summary** (Backup
shows live db size / notes·files / blob footprint from ops metrics; Reset
lists what it erases vs. keeps) or **numbered steps** (Restore), then a
single primary action. The destructive paths keep their settled
confirmations: Restore arms a rose "Tap again — current data is
overwritten"; Reset arms "Tap again — erases ALL notes and data" (3s
auto-disarm). C won for putting the dangerous actions behind a deliberate
tab rather than one long scroll of buttons (A) and for not leaning on a
"last backup" freshness signal the backend doesn't track (B).

**Ops screen — live readings on top, everything else behind tiles** (owner-reviewed
2026-10-10 against the clickable mock `docs/mocks/ops-launcher/ops-launcher.html`; it
replaces the 2026-era stack of collapsible cards, mock
`docs/mocks/ops-redesign/ops-redesign-b3-system-open.html`, which had grown past a phone's
worth of scrolling). The pattern the old Settings grid used:

- **Always open, in this order**: the **vitals** card (CPU, GPU, disk, power, memory —
  current value plus meter; memory, the one that matters most, always spans the last row, and
  with CPU unreported power spans the row above it rather than leave a hole; CPU is whole-box busy % of
  every thread, shown only when the supervisor reports it; the footer carries the load
  average worded as threads running or waiting, never a percentage, plus uptime and
  Refresh); a **problem banner** that
  exists only while a service is down or degraded, names the services, and opens Services;
  the **Updates** card, closed to one line (*Updates*, then what has an update waiting, *New for the server
  and phone*, *All up to date*, *Update running*, and a caret; owner 2026-12-24: "a collapsed one-liner unless I
  open it"); open, a row each for the server, the phone app, the JBrain Keyboard and the watch (the keyboard has no switch of its own: the phone app installs it, so it goes with the phone's; what is new and the versions, or *Left out of Update now* for one switched off, and inside
  the app *Install it now*, *Update the keyboard* (its setup screen) and *Update the watch* for a build that didn't install itself; the *Include* switches, which only pick what Update now does, moved to Server settings → Updates in the settings sweep W2, and the card's note ends *The switches: Server settings → Updates.*) over the **one
  Update now** (its caption names what it will do, *The server, then the phone, the keyboard and the watch*, and with every
  switch off it is disabled; tap, *Tap again to update*, the log, which opens out of the Server row it belongs to, under it and above the phone's (owner 2026-12-27; at the card's foot only when the rows couldn't be read), *Reload app* — the only update control in the PWA; a
  server already on the latest main is left alone; it asks the box on every open and return to the foreground, so a
  running update is picked back up after the app was closed, and a result under an hour old
  shows once with *Dismiss*; the log streams in like a reply (owner 2026-12-22): each three-second read's tail is joined onto the last, its new lines let out a word at a time over about the wait for the next read (`pacedText.ts`), each word fading in at a tool's pace and the box following its end by the pixel, unless scrolled up); the **History** graphs with their range picker.
- **Then a 3-wide tile grid** in the launcher's own tile styles: Services, Memory, Engine,
  Minecraft (when the box has its container; it opens the Minecraft screen), Panels, Host,
  Runs (opens the Runs surface), Storage (database, notes/files/blobs, disk, swap, fans).
  Each tile carries a one-line state; a tile that needs a look gets an amber or rose dot and
  colors its line. A tile's accessible name is *"Title: state"*, plus the longer line where
  the tile has room for one word (Minecraft's who's-on).
- **A tile pushes its page** (`components/PageLayer.tsx`, once shared with the old Settings grid): its own back
  bar, climbed by back or the platform back gesture.
- **Services** are grouped by what they are **for** — Core (the app and the way in: api,
  worker, supervisor, db, proxy, cloudflared), Models, Assistant tools, Devices, Apps,
  One-shot jobs; frontend-only mapping, anything unrecognized falls into a trailing Other.
  Each group is a collapsed `OpsCard` whose header carries a count and a **roll-up state**
  (green "all up" / amber "degraded" / rose "down", worst-wins). A row shows a level dot,
  name, state/health badges, what the service is in plain words, and memory; tapping it
  expands **its own log tail** (Follow = the SSE stream, one-tap **Copy logs**) with
  Restart and Stop/Start. *Restart all* sits at the foot of this page. There is no
  per-service Rebuild: Update rebuilds everything.
- **Off is gray, never a fault.** A service that is stopped and opt-in (a compose profile:
  comfyui, sdr, mqtt, the engine not chosen, the one-shot jobs) reads **off** — gray
  dot, an *off* badge, a Start button — and never counts against its group, the banner or
  the tile; a group of nothing but off services reads *off*. The chosen engine stopping is
  still a failure. Before this, AI and "AI - Optional" sat amber and rose for good and the
  color stopped meaning anything.
- **AI usage lives on the LLM Settings screen** (`AiUsageCard`,
  `frontend/src/screens/aiUsage.tsx`): token spend belongs with the model config that
  drives it.

Status colors stay paired with text (the dot's level is also the badge or the tile's line).

**Runs — filtering (settled in a three-way mock review; chosen **B —
multi-select show/hide chips + filter sheet** over A "kind segmented lanes" and
C "collapsible groups, agent pinned"; reference mocks
`docs/mocks/runs-filter/{a-segmented,b-chips-sheet,c-grouped}.html`).** The run
log is dominated by the scheduler's ~0-token housekeeping (`reconcile_*`,
`geofence_sweep`), which buries the runs that carry signal — agent turns and
integrations — and the surface shipped with no filter. B won for doing exactly
what was asked ("show/hide pipeline and other runs", agent turns one tap away)
with the most expressive control and the least new paradigm:

- A **multi-select chip row** (reusing the settled `.filter-chip` pattern), one
  chip per kind — **Agent · Integration · Pipeline** — each carrying a live
  count and its kind tint (steel / green / violet). A `subagent` run rides the
  Agent chip. Tapping a chip strikes it out and hides that kind; **any
  combination is legal** (additive, not one-lane-at-a-time). Agent is always a
  first-class chip, so a turn is never buried.
- A **filter button** (sliders glyph, with a non-default-count badge) opens the
  shared `Sheet` for the lower-frequency controls: a **date range** (`.seg-row`
  Today / 7d / 30d / All), a **result limit** (25 / 50 / All), and a one-tap
  **Hide reconcile sweeps** switch that drops the seeded housekeeping
  (`reconcile_*` / `geofence_sweep` / `purge_deleted_artifacts`) without hiding
  real pipelines like `nightly_predicate_sweep`.
- **Filtering is server-side and opt-in.** `GET /api/runs` takes `kinds` /
  `exclude_sweeps` / `since` / `limit`, so picking a kind fetches *that kind from
  the whole history*, not just whatever survived the reconcile noise in the recent
  page — the first cut shipped client-side over the fetched 50, but the sweeps fire
  every few minutes and saturate that window, so agent turns never reached the app
  to be filtered (the reported failure). The **status tiles + chip counts come from
  a separate `GET /api/runs/stats`** aggregate over the whole log — so the tiles
  stay honest while the list is filtered, and "tokens today" reflects the day
  rather than the last 50 rows. The default shows everything (the surface reads as
  before until a control is touched); a `N of M runs · <range> · <kinds> hidden ·
  sweeps hidden` count line and a **reset** link report what's applied; an emptied
  list names the fix rather than reading as "no runs".

Rejected rivals: A's exclusive segmented lanes (can't see agent + integration
together without re-mixing the noise) and C's structural grouping (loses the
strictly-chronological cross-kind default).

**Cause, not just symptom — idle sweeps are reaped [shipped].** The reconcile /
geofence sweeps fire every few minutes; a fire that reconciles *nothing* used to
still write a 0-work run, and that flood is what saturated the window in the first
place. The worker now **reaps an idle sweep's run right after the job completes**:
the four housekeeping handlers (`REAPABLE_IDLE_SWEEPS` in `workflow/scheduler.py`)
return their work count, and `runlog.reap_idle_run` deletes the run when a fire did
zero work (guarded to a lone-step, 0-token, done run, so a real pipeline is never
touched; needs the `app.runs` DELETE grant, migration `runs_reap_delete_grant`).
So no-op reconcile fires no longer appear in the log at all, while a fire that
actually picked up work still shows. Server-side filtering (above) is the display
control; reaping is the upstream cleanup — together the log reads as real activity.

**Calendar** — Day/Week/Month/List segments; month grid with hairline cell
borders, out-of-month days in `--text-3`, today = accent ring around the day
number; selected-day panel below with `+ Add` (accent link) and `Open day →`.

**Home stream** (settled in the Phase 2 home review): home is NOT an
infinite timeline — it shows the **last 2 days** of notes with an
"older notes live in Search" pill above. The stream area is
**mode-scoped**: Entry shows the note stream; Research / Full Brain show
that mode's **conversation cards** (title, last-message preview, time,
mode dot) — tapping one descends the tree into the conversation layer;
typing in those modes always starts a NEW conversation. With no
conversations yet, the mode shows a one-line empty state.
**Swiping a note bubble left** slides it to reveal an
**icon action rail — Delete · Edit · Hide** (settled in the entry-mode swipe
review; **Move domain** was dropped from the rail to the note-view ⋯ menu and
**Hide** added — three 64px buttons, RAIL_WIDTH 192, each an outline icon over
a lowercase label). **Edit** opens the full-screen **focused-writer** editor (— settled in the
Phase 2 edit review against two rival designs: chrome fades to a whisper
context line (domain dot · date) with a quiet ✕; the note is the screen at
`--fs-editor` (20px-scale) with 1.7 line-height and a 38em measure, steel
caret/selection; the thumb bar holds live `words · chars` (+ amber
`· unsaved`) and a 44px **done** button — surface-2 until savable, then
green-tint per the green=save rule — riding above the keyboard; dirty ✕
arms an inline rose "discard edits?" that auto-disarms in 3s or on typing;
saving PATCHes the body and re-triggers ingestion (a note that has gained
clarification blocks loads them in the editor like any other text, and the
PATCH removes exactly those blocks again before storing — they are rows, not
body, so an edit cannot destroy them and cannot duplicate them. An edit that
also changed the appended blocks is refused whole, 409, with the note
untouched and the text still in the editor: the blocks are a record of what
was said, not a field); the editor also owns
**attachment management** — a paperclip in the thumb bar adds files, chips
above the bar list them with a tap-again rose remove; adds/removals apply
immediately to the note, independent of the text's done/cancel). **Delete**
uses an inline tap-again confirm (the button arms to a filled-rose state).
**Hide** removes the note from the home stream **without deleting it** — a
persisted per-note `hidden_at` flag (not a local view filter), so it survives
reload and syncs across devices; the note's chunks are untouched, so it stays
in Search and openable from there. Hiding offers a single **undo** toast
(green=save rule does not apply — undo links steel); there is **no persistent
hidden tray** and **no swipe-right gesture**. Hide/unhide are dedicated
endpoints (`POST /notes/{id}/hide|unhide`), never a PATCH, so visibility
toggles never re-ingest. Tapping a bubble opens the note sheet.

**Capture location** (settled in the Phase 2 review): a Device settings → This phone toggle (*Tag notes with where you are*),
**on by default** (browser permission prompt on first launch; denial just
means location-less notes). While on, the app keeps a warm geolocation fix
and attaches lat/lng/accuracy to a note at send **only if the fix is under
2 minutes old** — capture is never blocked or delayed waiting for GPS.
Note-location is owner-eyes metadata: Phase 7 scoped tokens never receive
location fields, regardless of the note's domain.

**Image analysis** has no setting: every picture gets a verbatim transcription plus a salient
description (objects, people, context, relationships visible — the text the fact pipeline
mines). Its *Text only | Full analysis* pick, once the first server-synced setting, was cut in
the settings sweep (W3); a stored `image_analysis_mode` is ignored. Server-synced settings are
GET/PUT `/api/settings` over `app.settings`, owner-only RLS; theme and text size stay
device-local. Capture never waits: vision runs after sync.

**Note view** (settled in the Phase 2 review; Attachments tab settled in a
later three-way review — **manifest** won over gallery and inline-viewer
designs; the tab row reworked **2026-09-14**): entry-stream bubbles clamp
at **3 lines**; tapping a row **loads that note's conversation into
Entry's main view** (see *Entry is a conversation surface* below), and the
note view layer is the note's **record**, reached from that conversation —
a **Note / Files tab split**, **opening on Note**.

⟲ **THE NOTE SCREEN IS NOT THE CONVERSATION'S HOST.** For one release it
was: tabs `Thread · Note · Files`, Thread by default, with a composer of
its own on the tab. The owner rejected that build on **2026-09-14**, with
a screenshot — *"This is still not presenting right? You should use the
same omnibox as everything else, but the conversation of the main view
should change to the note and then have the ability to go back to the note
list by hitting back on the top left"* — and then settled the whole shape
in one sentence:

> *"I want you to keep the one omnibox just like jerv. The difference is
> the default view of entry would be notes. And when you select a note, it
> basically loads a conversation the same as if I had swiped left inside of
> jerv and picked a different conversation."*

So the conversation lives where every other conversation lives: the home
surface, under the one omnibox. This screen keeps everything a transcript
cannot hold — the body, the eraser, the record with its re-run controls,
the files — and is **one tap from the conversation**, on the top bar's
note button. Its ⋯ carries **open the conversation**, the way back for a
note reached from Search, an entity mention or a cited source card.

The head + tab row stay **pinned above the tab body**, so the way between
the note's text and its files is never something you scroll a long record
to find. The note leaves by the back chevron or the back gesture; no card
closes on a swipe down ('Navigation').

- *Note tab* (default): the markdown body, the clarification eraser, **and the
  record** — everything the Analysis tab used to show, folded in whole
  under a **`What this note says`** rule. Thread took Analysis's slot;
  its content was not dropped, because the transcript records *decisions*
  while that table is the *current head* (a value superseded later still
  reads "written" in the turn that wrote it), and because it carries the
  only no-terminal re-run controls the box has. No attachment chrome
  (files live in their own tab) and no action buttons — note actions live in a
  **⋯ menu right-aligned on the domain/date line** (same affordance as
  the attachment rows' ⋯; kept out of the top bar, which stays
  navigation-only) opening the shared bottom sheet with **edit**
  (amber-tint), **move domain**, and **delete** (rose, tap-again confirm
  "tap again — deletes this note"); the ⋯ hides for not-yet-synced
  outbox notes. ⟲ **The "Add a thought" row is gone** (2026-09-14): it
  existed only because the conversation lived on another surface, and
  tapping the note in Entry's list is that door now — what he types into
  the thread is appended to the note as his own words and read again with
  it, exactly as before. O16's gap (the stream's ask chip appears only
  while a thread is WAITING, so the moment he most wants to speak had no
  door) is closed by the row's own tap, not by a button.
  Above the record and **only when the note has any**, a
  collapsed **"What you've added"** disclosure with a count pill: the note's
  D6 clarification blocks, each with a rose tap-again **erase**. Both block
  shapes are listed — answers he gave, and additions he made unprompted,
  which carry the label "you added" in place of a question. This is
  not a second rendering of the blocks — they are already in the body as
  prose, which is the whole of D6's storage-only treatment — it is the
  ERASER, and the only place a block's id is reachable at all, since the
  body is one composed string. A block becomes the note's own searchable,
  citable text, so a password or a diagnosis typed into one has to be
  removable without deleting the whole note; on a box with no terminal
  (CLAUDE.md #10) that is not a limit the owner can work around. Absent
  entirely on a note that was never asked about and never added to, which is
  nearly every note — so the note screen is unchanged for it, as D6 requires.
- *Files tab* (named `Attachments` until 2026-09-14; the mock's word is
  Files) — the **canonical attachment
  manager** (the editor keeps its quick paperclip for capture-time adds).
  The tab label carries a count pill. Layout is a **manifest**: a one-line summary
  (`N files · total size · how many searchable / indexing / awaiting ocr`),
  then one bordered card of rows — type icon, filename,
  `size · media type` meta line, and a **pipeline status chip** derived
  client-side (`indexing…` amber while the note's ingest is pending,
  `text extracted` green-tint for text/PDF, `ocr queued…` amber for an
  image whose vision cache is empty, `text extracted (ocr)` for an
  OCR-only image, `text + description` once full analysis also cached a
  description). Each row ends in a 44px `⋯` that opens the shared
  bottom sheet with **open** (new tab) and **remove** — remove uses the
  tap-again confirm and spells out the consequence ("removes file + its
  extracted text"). The card's last row is a steel **add files** row
  (multi-select) with the hint "pdfs and images become searchable";
  adds/removals apply immediately and re-trigger ingestion.

  **Image extracts moved out** (settled twice: first a three-way review
  chose inline expansion in the manifest [mock C]; then the Sources-card
  review [decided: **variant B** of three mockups] relocated viewing +
  the analyze re-run to the **Sources card**): Files is a **pure
  manifest** again. The status chips stay; rows are **inert**
  — no caret, no tap expansion, no pdf-hint line; the per-file ⋯ sheet
  (open / remove) is untouched.
- *The record*, `What this note says` on the **Note tab** (the former
  *Analysis tab*, folded in whole and otherwise unchanged; lights up by
  phase): generated title + 3-6 tags (P3 —
  pre-P3 the header shows only domain + date, **no title fallback**);
  salient facts with kind badges (measurement/state/event/preference),
  status chips (active / pending-review / **pinned**) and confidence;
  entity chips → entity pages; wiki backlinks → articles (P6). At the
  bottom, the **Sources card** (settled review — variant B, "sources
  provenance card") frames analysis as a pipeline:
  - A **note-text row** (char count, always ✓), then **one row per image
    attachment** with a per-stage status line (`ocr ✓ · description ✓`;
    amber spinners for in-flight stages, `queued` while a stage waits on
    OCR).
  - Image rows carry a disclosure caret and **unfold in place** — a small
    thumbnail strip with `open full image →`, the verbatim OCR in a quiet
    monospace inset (clamped ~6 lines, "show all N lines" grows in place,
    `[illegible]` rendered muted-italic and never reworded), the
    description beneath when present with tool/confidence micro-meta and
    the "mined for facts in analysis" provenance line
    (`ocr · xai:grok-4.3 · 70%`). A settled row lacking a description reads
    *"no description cached — re-run image analysis to add one."*
    Extracts are fetched eagerly when the card mounts (the stage line
    needs them up front).
  - Each image row's **⋯ opens the shared bottom sheet** with **re-run
    image analysis** — an on-demand full analysis for THAT attachment
    regardless of the global mode; in flight the row reads a calm
    *"analyzing image…"* and the fresh result polls in without reopening
    the note.
  - The **card footer unifies provenance with the note-level re-run**:
    the "analyzed Jun 11 · xai:grok-4.3" line (the former provenance
    foot — it has exactly one home, this card) next to a steel **re-run
    analysis** button (`POST /notes/{id}/analyze`, 202; a 409 means a
    run is already in flight and reads the same). After posting, the tab
    polls the analysis (~3s, cleared on unmount/tab switch) until
    analyzed_at moves, then swaps the fresh result in.
  - **Gated empty state**: the backend gates analysis on image extracts,
    so when analyzed_at is null and ≥1 image still lacks extracts the
    facts area is absent with the quiet line *"waiting on image analysis
    — facts extract once every source below is in."*, the Sources card
    renders mid-flight (per-stage spinners/pending), and the footer's
    re-run is disabled (*"analysis waits here — runs automatically when
    every source is in."*). Plain not-analyzed (no images outstanding)
    keeps the existing quiet line. With no images at all, an analyzed
    note's card collapses to the note-text row + footer.

  Gating makes the lifecycle-chip sequence **truly one-way** — indexing…
  → reading image(s)… → analyzing… → quiet. `analyzed` suppresses the
  chip ahead of the awaiting-images check (the backend's analyze-anyway
  paths can leave an image without extracts forever), and a note-level
  re-run flips analyzed back to false — the chip resumes at "analyzing…"
  without re-indexing.

Search results and stream taps open the same surface — this *is* the
former "note sheet", upgraded.

**The record + entity pages** (settled in the Phase 3 three-way review as
the *Analysis tab* — **graph-forward** won over a dense dossier and soft
cards; it is the Note tab's `What this note says` section since
2026-09-14, and again when the conversation left it that evening; its
rendering did not change either time): it renders facts as
**literal property-graph edges grouped by subject node** (`me.blood_pressure → 128/82 mmHg`,
`appt:patel-follow-up.scheduled_time → Sep 2026 ±`), predicate paths in
monospace; subject headers double as entity navigation. Tapping a fact
cites back to the **highlighted source words**. The **entity page is a
hub**: centered node with kind/alias/domain meta, current facts as
outbound edges, inbound edges from other entities, provisional state
marked. **The page is current-only [decided: declutter]**: each property
shows its live value (a `pending_review` value stays on the page — it needs
the owner), and prior **once-true superseded** values collapse behind a
quiet `N earlier →` disclosure that opens that property's **revision
timeline rail** (each dot a supersession link citing its note) in the
shared `Sheet`. Muting stale values inline only dimmed them while keeping
their full footprint, so a multi-revision entity clogged; the rail is the
same settled paradigm, just relocated off the default view. **Retracted**
facts (machine extraction errors — never true) are excluded from the value
view entirely (audit-only, a later opt-in surface), never shown beside
once-true history. Correction is never a direct edit —
facts route to **review / pin** with tap-again confirms; the pipeline owns
the data. Temper the raw notation toward the lowercase-calm voice during
implementation (the chosen mock's `~provisional`/`.96` chrome reads too
developer-facing — keep paths, soften the meta). The launcher's **Entities
tile** opens a browse list of the graph — the search screen's live filter
input plus kind chips over standard list rows in a card, each row opening
the entity page — pure reuse of settled paradigms, so it shipped without a
variant review.

**The graph "Map" — Focus + Sheet, 2-hop local view** (settled in a
mobile-first review against five rivals; reference mocks under
`docs/mocks/entity-graph/` — desktop renders A "constellation", B "orbits",
C "clusters", then the mobile-first trio D "focus + sheet", E "orbit deck",
F "cluster drill"; **owner chose D, 2-hop**, `graph-d-focus-sheet-2hop.html`).
The earlier force-directed overview/focus map was a desktop port — it leaned on
hover, wheel-zoom, and sub-44px chrome, and a whole-graph hairball is unreadable
on a phone (the convergent finding of the UX research pass). The Map is now a
**local view centered on one focal entity**, never the whole graph at once:

- **Deterministic 2-hop layout** — focal at the center, 1-hop neighbors on an
  inner ring, 2-hop clustered just outside each parent (capped: 8 first-ring,
  4 second per parent). No force simulation, so nodes never overlap tap targets
  and the layout never fights gestures. A floating **1 / 2 hops** toggle
  (bottom-left, one-thumb) sets depth; default is 2.
- **Tap is the only affordance** (no hover): tapping a node or a relationship
  row **re-centers** on it, pushing a **breadcrumb** that walks the path back.
  Every node carries a ≥44px target (the disc *is* the button).
- **A persistent bottom panel** (not the modal `<Sheet>` — it co-occupies the
  screen, Google-Maps style; drag the handle to resize) shows the focal's
  type-disc, name, kind · domain · link count (firewalled domains flagged rose),
  and its relationships as fat tappable rows. The single footer action is
  **Open entity →**.
- **Search is the front door** — a top input filters the in-memory graph; a
  result drops you into that entity's local view.
- One dataset backs it: the whole graph (centered on "Me") by default, or a
  named root's 2-hop ego; re-centering explores within what's loaded. Pinch /
  drag pan and focal-anchored zoom stay as a bonus, never required (the layout
  fits the stage). Edge labels show only on the focal's own edges, and the
  density-aware label grid keeps the rest legible.

**Former / past relationships — the interval timeline** (settled in a three-way
review — **variant C** won over an inline "former" chip [A] and a current/
previously section split [B]; reference mock:
`docs/mocks/legacy-links-c-interval-timeline.html`). A relationship/state is
**current** only when it is `active` **and** open (`valid_to IS NULL`); a closed
interval (`valid_to` set) is **former**, even when nothing replaced it (the
two-axis model — `docs/archive/research/legacy-links-handling.md` §3.1). A former edge
stays **visible on the default view** (it is not superseded history to hide
behind the `N earlier →` rail), rendered with a compact **validity track** under
the edge: a `--green` open span to **now** for the current value, a faded/dashed
`--slate` span for a former one — and **bounds the note never gave stay vague**
(an undated "used to" reads `former`/`ended ≤ <capture>` at era precision, never
an invented date). Tapping the row opens that property's **revision rail** in the
shared `Sheet` — the same settled history paradigm — where each dot cites its
note (so source citation lives in the rail, not a separate inline expansion).
Concurrent former values with no stated order are **co-equal** (neither
supersedes the other); the rail lists them without implying a sequence. A closed
relationship has **no derived inverse** (so a former `worksFor → X` never shows
`X employs Me`).

**Review inbox — two tabs** (resettled twice. First the **split inbox** won over the
original one-at-a-time triage: you couldn't move between items, and a proposal that was
only *reject*-able was a dead end. Then the agent-conversation ingestion change replaced
the lanes with two tabs — binding mock `docs/mocks/agent-ingest-inbox/a-inbox-holds.html`,
variant A; build plan `docs/plans/AGENT_INGEST_CONVERSATION_PLAN.md` D4/D5). The
segmented filter carries **notes · wiki** with live count pills, and the two are
deliberately **asymmetric — notes redirects, wiki decides**. That asymmetry *is* the
ruling: the conversation is the only place note ingestion is settled, or the inbox
becomes a second surface where it happens.

- **notes** — the ingestion questions and staged approvals waiting on you, **oldest
  first** so the list drains from the top. A row carries the note it came from, what is
  being asked, how long it has waited, how much the agent already committed, and a kind
  chip (`question` / `approval`). Tapping it **opens the conversation**, which since
  2026-09-14 means **loading that note's thread into Entry's main view** — the card and
  launcher drop to reveal it, and back returns to the notes list. A row about **no** note
  (a staged `owner_prefs` approval) still opens its session on the Full Brain surface,
  because there is no note to open. There are no
  answer controls, and the wire agrees — `GET /api/review/notes` returns no item id and
  there is no endpoint an inbox row could answer through. Answer chips on the row were
  briefly this variant's headline feature and were removed by the ruling. A conversation
  still on its first pass is listed but **uncounted** — it is not waiting on you. Empty,
  it reads as one calm sentence: no push, no nagging badge, no zero to clear.
- **wiki** — the findings that never start from a note (`wiki_contradiction`,
  `wiki_stale_claim`, the EMR importer's failures, the location firewall's catch), and
  where deciding happens: the browsable list → detail described below.

An **empty tab carries no count pill.** The shipped screen rendered a `0`; only the
launcher tile badge gated on `> 0`. Both do now.

**The launcher's Review tile badge is the only signal**, and it sums both tabs (the wiki
findings plus the notes rows actually waiting). It polls only while the launcher is on
screen. Nothing counts on home, in the top bar, or as a push.

*The decided log is reached from inside the wiki tab* — a quiet `N decided` line under
the list, toggling that tab between the open findings and the decision log. Variant A
dropped `decided` from the segment track without saying what becomes of **reopen**
(below: a shipped, binding full unwind), so it lives one level down rather than being
deleted or promoted to a third tab.

Within the wiki tab, the list is **browsable** — every item in the lane is
listed (kind badge, domain dot, one-line summary, confidence badge,
when), not metered out one card at a time. A **select** toggle turns rows
into checkboxes with a contextual bulk bar (**defer all · approve all**),
and a one-tap **"approve N high-confidence"** suggestion clears the easy
volume; bulk actions resolve through one batch call and raise the same
undo. Tapping a row **pushes a detail** view (back to inbox + **N of M** +
**prev/next** chevrons, so you move between items without returning to the
list). The detail leads with the proposal: a **before→after value diff**
for collisions/conflicts (struck `current` over green `from this note`),
a **proposed-fact panel** (the `predicate → value` edge it would write,
rendered exactly as the entity page) for **every fact-bearing card** — a
low-confidence inference hold, and (beside the before→after diff) a fact
conflict or attribute collision — so it's clear what the decision records, and
that fact is **editable in place** (*correct in place*,
docs/mocks/review-inference-c-correct-in-place.html): the predicate via a
weighted picker (the canonicals nearest the proposed relation, plus free
entry), the value as a free-text chip→input or a member picker for a **typed
(closed-enum) predicate** like `gender → {male, female, unknown}` whose members
ride on the card payload, and the modality (the assertion stance). Deciding
unchanged records the pick (an inference's *approve*, a conflict's chosen
side); an edit flips the primary to *approve correction*, which files a
correction note (the #7 channel — the wiki stays machine-written) instead of
the footer's *correct it* detour (dropped for every editable fact card,
replaced by the inline edit). Or a what-happens panel for the rest;
then a one-line rationale, a
confidence badge, the **cited evidence** snippet (provenance), and the
**proposals to choose among** as stacked buttons (destructive ones —
splits, `distinct_from` — keep the armed tap-again). One universal escape hatch sits in
the footer: **correct it**, which files the owner's fix as a correction note (the #7
channel). *(Earlier drafts described **defer** and **talk it over** as two footer
hatches. Neither shipped — `Footer.tsx` renders `rfoot-correct` alone, and the deferred
lane is gone — so the doc was what was stale, not the screen.)* Every decision raises an **undo
snackbar** (undo is the server's own unwind — clean for a parked item, a
reopened tombstone for a real decision). Item kinds unchanged: fact
conflicts, attribute collisions, merge proposals, ambiguous mentions,
domain promotions, low-confidence extractions, splits.

**The decided log** (**reopen = full unwind**), reached from the quiet `N decided` line
under the wiki tab's list. *(A **deferred** lane was once specified here — parked items
with a **resume** — and never shipped: `defer` and `talk it over` have no producer and no
footer button. It is described nowhere now.)* The log is reverse-chronological: each row
carries **what was decided in plain language** (the chosen option's own copy), dismissed
rows muted. Its detail shows the cited evidence, the **proposals that were
offered with the chosen one marked**, and an amber **reopen** (armed
tap-again) whose consequence text **names the unwind** per kind. Reopening
returns the item to pending (count pills update) and reverses the
resolution's recorded graph effects; the decided row stays behind as a
**struck-through "reopened" tombstone**. The one permanent exception is a
rejected merge: the `distinct_from` edge survives by doctrine. An empty tab, and an
empty log, read as one calm `--text-2` sentence.

*Edit model:* "approve with edits" has two shapes, neither of which writes
the graph by hand (honoring non-negotiable #7 — facts aren't edited
directly). **Choose-among-proposals** picks among the values the pipeline
already proposed. **Correct in place** edits the proposed fact's predicate,
value, or modality directly on the card — available on **every fact-bearing
card** (inference holds, fact conflicts, attribute collisions), since each now
carries its structured proposed fact in the payload; an edit files the same
**correction note** rather than a verbatim pick, so the inline editor *is* the
correction channel for these kinds (their footer *correct it* is dropped).
For the kinds that carry no editable fact (merges, ambiguous mentions, domain
moves, …), **correct it** opens a composer that files the human's
fix as a real **correction note** (the #7 channel) in the item's domain and
resolves the item as *corrected*; the pipeline applies it when it processes
that note (**re-adjudicate**, never a hand-written fact), so the wiki stays
machine-written and the value lands once extraction runs — reopening keeps
the note (it's the human's own). The note is filed with
`provenance=owner_correction` (`POST /api/review/{id}/correction`, owner-gated
like the wiki path), so its facts *force-supersede + pin* what they correct;
filing it as a plain `human` note instead let a same-value correction of a
prose-valued attribute read as a fresh conflict and spawn another collision
card — the correction spawned reviews rather than resolving one. Because that
note lands *pinned, in the card's own domain*, a card may declare itself
**uncorrectable** (`correctable: false` on its payload) and drop the footer
affordance: the EMR location firewall's `firewall_address` card exists precisely
because a value was held OUT of the domain the card sits in, so *correct it*
there would offer re-planting the leak as the way out. The flag is a gate, not only
a render hint: the endpoint loads the target card on the caller's own scoped session
and **409s** a payload that says `correctable: false`, because it is reachable by
anything that is not the shipped UI. Absence keeps meaning *correctable* (server and
client both read it as `correctable !== false`). Such a card MUST advertise
its own verb in `choices` (the firewall's is `dismiss`) — a card with neither
renders with no controls at all. The planned third mode, **talk it over
with the assistant**, is the conversational version of the same — the
assistant drafts that correction-note body from your intent; until that
handoff is wired the footer affordance parks the item for the assistant.
Whether a human may ever pin a typed value directly, short-circuiting the
pipeline, stays the open #7 decision.

*Detail composition: the block registry [decided].* The review detail is
**assembled from a sequence of typed, reusable blocks**, not a per-kind
conditional screen — so a new review kind is "declare a block sequence", not
"add a branch". The vocabulary is `header`, `claim:{inference,diff,notice,contradiction}`,
`trace`, `action`, `evidence`, plus a lane-driven `footer` appended to every
detail. A `kind → block-sequence` table (`frontend/src/review/blocks/registry`)
declares each kind's blocks in a canonical order (e.g. a collision is
`header · trace · claim:diff · action · evidence`; an inference is
`header · claim:inference · trace · action · evidence`; a wiki_contradiction is
`header · claim:contradiction · action · evidence`, the source-grounded
side-by-side that makes a `wiki_lint` clash decidable in place — the raw source
is the hero, each paired record's facts hang beneath it, chosen via the
three-mock GUI gate, `docs/mocks/review-wiki-contradiction-{a-ledger,b-source,c-verdict}.html`);
listed blocks
**self-gate** — they render nothing when their payload data is absent — so a
sequence can be generous and reads as the kind's intent. The polymorphic
`action` block carries the per-lane fork (pending controls / decided record /
deferred park) and the per-kind controls (collision choices, inference
approve-reject, new_predicate map/keep/rename); the inference's edit state is
hoisted to the detail so `claim:inference` (the editable proposed-fact panel)
and `action` (the approve button that flips to *approve correction* on an
edit) share it. **The block-to-kind mapping is frontend-only** [decided]: it is
derived from `kind` + payload-field presence, leaving the backend display
contract (`display.py`, which emits card fields, not layout) and its tests
untouched — layout iterates without a wire migration. A future kind that needs
an ordering `kind` can't express may add an optional `payload.blocks` the
frontend prefers; until then the table is the single source. (Rejected:
backend-declared block sequences — couples the Python display contract to a
React layout vocabulary for no present gain.)

**Search** (settled in the Phase 2 review; input mode revised on-device):
**live as-you-type** — results update per keystroke behind a 250ms
debounce, stale responses sequence-guarded, previous results stay visible
while the next query is in flight; enter / the Search button forces an
immediate run. **Passage-first results** — the matched chunk is the hero text with
`--amber-tint` highlight marks, the source note is a one-line context row
beneath; domain-colored dot + date in the head; every result carries its
**match badge** (`semantic` steel-tint / `keyword` surface-2) — retrieval
transparency is a feature, not debug chrome. Domain filter chips under the
search bar. Degraded mode shows the amber "keyword-only results — semantic
search recovering…" banner (never an error page). Tapping a result opens
the **note sheet** — a minimal full-note view (body, attachments, metadata)
as a slide-up layer; back returns to results. The omnibox Research /
Full Brain modes drive agent conversations; passage search lives behind the
Search tile.

**Empty states** — one `--text-2` sentence with the action inline: *"Nothing
scheduled — tap to add."* No illustrations.

**Toasts** — bottom-anchored above the nav, `--surface-2`, auto-dismiss 4s,
single action max.

## Motion

Fast and physical: 120–180ms ease-out for state changes; segment/theme
changes crossfade ≤150ms; no springs, no parallax. Honor
`prefers-reduced-motion: reduce` by disabling all non-essential animation.

**Scroll bars show while you scroll, on a touch screen** (owner 2026-12-23: "even when I'm
actively scrolling them"). The Android app's WebView paints no bar for anything that scrolls
inside the page, which is nearly every list here. On a coarse pointer every scroller gets a
4px rounded thumb in `--text-3` that appears while it scrolls and clears about a second after
it stops (`scrollActivity.ts` marks the scroller `data-scrolling`; styles.css "Scroll bars").
A chip strip that hides its bar with `scrollbar-width: none` keeps it hidden; a mouse keeps
the platform's own bars.

**A streamed reply costs the same in a long chat as in a short one.** A turn is its own memoized
row (`TranscriptRow`, `FullBrainSurface.tsx`), so a delta redraws the live turn and no settled
one; anything a row takes must keep its identity while its turn is unchanged, which is why its
callbacks come from one stable set. While a reply streams the chat wears `fb-streaming` once
it has been drawn whole, and everything above its last few pieces that is off screen skips
layout and paint (`content-visibility`), holding its remembered height so nothing moves; a settled chat has no such rule. The device
times its own frames through each reply and reports them (`frameMeter.ts`, logged as
`client.stream_frames`), since a desktop browser cannot say how the phone feels.

**Streaming text fades in, never waits** (owner's pick A of `docs/mocks/stream-fade/`,
2026-12-18: "a fade in effect that can handle the speed and still be realtime … a single show
effect for all streaming text"). Every surface that streams text shows each character the moment
it arrives; only a new word's appearance is eased, from transparent to its own color over
400 ms (ease-out; owner 2026-12-19, lengthened from the first 240 ms). A delivery that lands several words at once ripples across them over at
most 80 ms, so a slice never reads as a block; that ripple is the only delay the fade adds, and
nothing is ever queued behind the stream. One effect does all of it (`streamFade.ts`,
`useStreamFade`): it paints Ranges with the CSS Custom Highlight API on one shared animation
clock, so the renderer's DOM is untouched, a long answer carries no per-word nodes, and a
browser without the API or with reduced motion simply shows text as it lands. It covers the
chat answer and any streaming `<Markdown>` (a sub-agent's answer, a research draft), the
thinking trace, a tool call's draft window, the research thinking box, the guided intake's
interviewer, a game's new lines, and Vitals' live line (whose two-second reads ripple across
the wait to the next). A trimmed text (the draft window, the research thinking, the Vitals
line) passes its running character count so only its newest end fades. The old typewriter
reveals and Settings' *Response typing speed* are gone: a fade has no rate. What a tool writes, a tool
call being written in the thinking trace and a Coder command's output, fades in half that, 200 ms
(`TOOL_FADE_MS`; owner 2026-12-19: "just the tool running writing. Reasoning stays 400").

**A box follows streaming text by the pixel, not by the line** (owner's pick C of
`docs/mocks/stream-scroll/`, 2026-12-19: "at like 80+tok/s vertical line pushes is choppy").
Snapping to the foot on every delta moved the view a whole line in one frame each time the
newest line wrapped. Instead the view rises by how far the newest line is written: as words fill
a line it climbs that fraction of a line height, so a line rises one line-height over its own
writing time and a wrap adds nothing (`footFollow.ts`, `FootFollower` / `useFootFollow`).
Streaming text keeps one line of runway under it (`[data-stream-live]`, `[data-stream-runway]`)
so its newest line stays in view, and what is left (a paragraph break) is eased over a few frames,
faster when more than a line behind. Growth with no text streaming (a tool call's row and draft
window arriving, a step landing, a card, the status line) is eased to the foot the same way,
never jumped (owner 2026-12-19: "when it goes to run tools it jumps down"); only a chat just
opened, and everything under reduced motion, lands at once. Every box where a turn's text grows
follows this way and fades its new words: the chat, the thinking trace (its runway kept through
a tool draft), a tool call's draft window, the Worked steps, a Coder command's output, the
sub-agent fan and each child's trace and answer, the research draft and thinking, the guided
intake, a game's new lines (`easeIntoView` in place of `scrollIntoView`), and Vitals' four-line
page (eased, with no runway in so small a window, and a box-tall spacer ahead of the text so the
newest line sits at the bottom). A reader who scrolls up still lets go of the follow, but a
message they send while jerv works, or a new question, takes the chat back down to it and
follows again (owner 2026-12-23: "My comments that interrupt aren't bumping up the chat";
2026-12-25: "It didn't auto scroll after I asked this"). In the chat only the reader lets go: a
move up counts only with a finger or mouse button on the chat, or just after a wheel turn or a
scrolling key, so the box clamping as the composer empties never strands the answer below it.

**A turn's foot panel glides between Thinking, Worked and closed** (owner 2026-12-19: "when
jumping between thinking/worked/complete in an agent turn, they need to smoothly change the chat
position like our fade text effect does"). Opening, closing and swapping views animate the
panel's height over 320 ms (`heightGlide.ts`, Web Animations), starting mid-glide from where the
last one had got to; the chat follows its turns' sizes every frame, so the chat above moves by
the pixel too. A closing panel keeps what it showed as it shuts over it, and the view swapped in
fades up over the same 320 ms.

In the chat the live answer's runway is eased (`LiveRunway` in `footFollow.ts`). The answer's
card is headed for its text plus as much of a line as its newest line is written, plus half a
line of reserve, and its height glides there on a critically damped spring while the chat holds
its foot (owner 2026-12-19: the bottom of the agent box "kept jumping up and down one line at a
time vs being fluidly at the bottom"). Words that land take their room out of the runway, so the
frame they land in moves nothing; the runway then grows back by the pixel every frame, and that
is the only motion. A runway sized straight off the newest line moved the chat a step with every
word and a line or two with every slice of words (owner 2026-12-20: "it doesn't fluidly scroll,
it kind of jitters"). The spring's time constant is 40 to 140 ms, as long as the reserve allows
at the text's speed, and up to 180 ms (0.7 of the wait between slices) for text that lands in
slices, so a burst every quarter second reads as one even rise; it is stepped by elapsed time,
so a 120 Hz screen gets twice the frames of the same glide. Text that outruns the eased height
(a paragraph break, a slice of several lines) is clipped to it (`data-live-clip`), its newest
lines rising into view through a fade as deep as what is still hidden, at most a line; the card
grows by the pixel however the words land. A browser lands a scroll on a whole CSS pixel, so while the runway eases the chat is shifted
by the remainder to the nearest device pixel (`shiftBySubpixel`, a `translate` taken off the
moment the follow rests). The shift does not depend on what the reader touches: overlays opened from a turn
(a computation's popover, a `Sheet`, a `Dialog`) mount beside the chat, not inside it
(`components/overlayRoot.tsx`), since anything `position: fixed` inside a transformed box is
placed against that box instead of the screen. When the stream ends the runway eases shut instead of dropping the card.
Anything taller landing mid-answer is still eased by the follow. Prose with a card after it is
done, so it keeps no runway, and the line under a code block or table cell still steps, since
its lines do not wrap across the answer's width.

**Nothing under a live turn is shoved and eased back** (owner 2026-12-29, a fast reply beside
four helpers: "it gets super jumpy ... I don't want any of this jumpiness, it should just be
smooth"). The answer sits above its foot panel and the helpers' lanes, so every burst of lines,
every reasoning line wrapping and every step landing pushed all of that down at once, and the
chat's follow eased it back up a few frames later. Each source now grows by the pixel instead:
the answer's clip above; the foot panel's growth while the turn streams (`useHeightGlide`'s
`grow`, held at what it painted and eased on a 90 ms spring, its new height read off its content
so the chat is never laid out with the panel shut for a moment, which clamped the scroll); and
the follow moves with a foot that grows by the pixel and eases only what it was still short of.
While it follows its foot the chat's scroll anchoring is off (`data-follow`), since it moved the
view against the follow. When the turn settles and its lanes and helper marker stand down, what
went above the answer's last stretch is taken out of the view's place and what went under it is
given back as room under the turns that eases shut (`ShrinkCushion`, `--settle-room`), so the
chat slides down rather than dropping. A reader scrolled up is not followed, but the growth under
them still eases. `npm run dev:mock` plays the turn on a message starting "stream test" ("stream
test slices" for quarter-second slices), for checking this by eye or frame by frame.

**A turn with a Thinking line glides like any other** (owner 2026-12-21: "still a little jittery
in the vertical scrolling if both thinking and main agent reply"). Four things stood in the way.
The device-pixel shift read the chat's true foot off its last bubble and gave up when the scroll
range ended anywhere else, which it does by a fixed 4.5px under every turn that has a Thinking
line, so those turns moved by the whole pixel; the fixed part is now found and held apart, and
only the rounding is shifted. The follow read its place back off the box each frame, so a step under half
a pixel never took: it stopped a few pixels short of the foot and started over at each line. It
keeps its place to the part of a pixel now, and glides on the same spring as the runway, keeping
its speed when asked again, so the thinking trace growing a line at a time moves the chat in one
rise and not a jolt per line; the shift covers that glide as well. Inside the capped trace the
text is shifted by the part of a pixel too (its content, not its box, whose edges would shimmer).
And an answer's first words start from the height of the ghost lines they replace, so the bubble
does not lose those lines in one frame as the trace folds.

## Iconography

One outline set (Lucide), 1.5px stroke, 20px in controls / 24px in tiles and
nav. No filled icons except the status dot. No emoji in UI chrome: an emoji draws in the
phone's own colors, which no token governs (owner 2026-12-23, of a red 📌 on Keep). A mark
set in a line of text is an outline icon inside `.ico-inline`, sized in `em` so it follows
the text size; `src/noEmojiIcons.test.ts` reads the source and fails on any emoji outside
the kids' pet controller (whose play buttons are emoji by design) and jerv's speech mapper.
Final and Source are the one exception to "no filled icons": their star and diamond fill
when the role is on. The Artifacts tab's add control is a bare `--text-2` plus with a 40 px
target and no border, fill or label (`.art-find-add`, owner 2026-12-23: "a subdued plus
icon. Not a blue pill"); its empty state reads *Tap + to put a file here*.

**Entity-type icons** — a cohesive Lucide-style set, one glyph per canonical
entity type (Person, Organization, Place, Event, Product, Animal, CreativeWork,
MedicalCondition, MedicalProcedure, Drug, Thing). Rendered in a round disc
tinted by the type's accent (see "Entity-type accents") on entity rows and the
entity hub header. The glyph carries the *type*; the row's dot still carries the
*domain*.

**Food icons** — the stand-in for a meal photo on JHealth's Today and Log (`food/FoodIcon.tsx`,
owner's pick 2026-12-27 of three styles: "outline on a tinted tile"). 49 outline glyphs
(`food/foodIconArt.ts`): Lucide's food icons plus a dozen drawn in the same idiom for foods Lucide
lacks (taco, wrap, fries, pasta…). Each sits in one of five families whose tint fills the tile and
whose `-text` token draws the glyph, the entity-disc pattern: drinks steel, breakfast and dairy
violet, meals rose, snacks and sweets amber, fruit and veg green. `food/foodIcons.ts` picks the
glyph in the browser from the meal's words (first item in title order, else the typed note, else
the plain plate), by whole word, with the last match before the first *with* or comma winning
(else the last anywhere), so *shrimp enchiladas with cheese sauce* is a wrap. A real photo always wins. Nothing is
stored, so meals logged before the icons existed have one too.

## Voice & microcopy

Terse, factual, lowercase-calm with em-dashes; say what the system is doing
and what it won't do: *"Ask anything about your notes — I only read; I won't
change anything."* Errors state the situation + the recovery: *"Server
unreachable — retrying…"*. Never blame the user; never exclamation marks.

## Accessibility

- Text contrast ≥ 4.5:1 against its surface in both themes (the muted accents
  are for chrome/tints; body text is always `--text`/`--text-2`).
- **Never dim a TEXT container with `opacity`.** It multiplies every color beneath
  it, a descendant cannot undo it, and the figures above are token-to-token: one
  `opacity: 0.72` on a block took four of its lines under the floor, `--text-2`
  included, and each had to be bought back by hand. Dim by token — give up the
  fill, the accent border, the inviting head color — so the words keep the
  contrast their tokens certify. (Gated for the question block by
  `backend/tests/unit/test_block_contrast.py`.)
  - **Scope, and the sweep this does not pretend to have done.** It binds a
    container whose own words have to stay readable — a card, a row, a block. It
    says nothing about `opacity` on a chip's fill, an icon, a divider, a bar, a
    disabled control's whole affordance, or a transition, and `styles.css` uses it
    that way about a hundred times. The rule arrived here (R3f, fourth review) as a
    categorical ban with no scope clause, which the shipped app broke in more than a
    dozen places the day it was written — `.auto-card.off` (0.62, **on the owner's
    own Ops screen**), `.task-card.off` (0.60), `.loc-card-revoked`,
    `.imgsteps.locked` and `.graph-filter.is-off` (0.55), `.cal-wev.cancelled`
    (0.50), `.vitals[data-sync="unreachable"]` (0.42). Those are not this wave's to
    fix and are not filed as its debt: they belong to the muted-token contrast
    audit, which is where a sweep of dimmed text across every screen is tracked. A
    binding rule the code contradicts on the Ops screen is worse than no rule, so
    the scope is the part that binds today and the audit is the part that closes the
    rest.
- Visible focus rings on `:focus-visible`; full keyboard operability on
  desktop layouts.
- Status conveyed by dot color is always paired with text.
- Respect safe-area insets (`env(safe-area-inset-*)`) in top bar and bottom nav.

## UI development process

Binding workflow for every new screen or significant UI change:

1. **Mock-first, approval-gated.** UIs are built and reviewed against mock
   data before any backend wiring. The frontend ships a mock mode
   (`npm run dev:mock`) where the typed API client is backed by fixtures —
   realistic, varied data including empty, long, error, and offline states.
   Backend endpoints are implemented only after the owner approves the
   mocked UI.
2. **Options before commitment.** New surfaces are presented as **3–4
   distinct variants** (layout, interaction pattern, or visual treatment —
   not color-swaps of one idea). The owner picks; the *reasoning and chosen
   pattern* are added to this document in the same PR, so the next surface
   reuses the decision instead of re-litigating it.
   **No reuse exemption [decided]:** every NEW screen or surface gets an
   interactive mockup round before implementation, even when it composes
   entirely from established paradigms — "it's just a list" is not a
   waiver. Paradigm reuse shapes the variants; it does not skip the review.
   Small in-place changes to an existing surface (a chip state, a button on
   an existing card) remain exempt.
3. **Decisions accrete here.** If a review settles anything reusable — a
   list pattern, a modal flow, an empty-state style — it gets a subsection
   in this doc immediately. This document is the memory; "we decided this
   already" must be checkable by reading it.

## The omnibox home (approved Phase 1 review — reference mock: `docs/mocks/phase1-omnibox-approved.html`)

The home screen is a **bottom-docked omnibox** with a day-grouped transcript
stream above it (newest at the bottom). Capture is message-send: instant
local append with an amber "pending sync" chip until the outbox clears.

- **Modes**: one segmented row carries Entry / Research / Full Brain.
  **Tapping Entry while it is active morphs the other two slots into the
  entry sub-types (Medical / Financial); tapping it again morphs back.**
  The row is a full-width bordered rect with hairline dividers; the active
  segment takes its mode tint, colored icon, and bold label.
- **Two lines to type until you type more** (owner 2026-12-30, after a day at one line;
  the phone's assistant sheet too, the same evening): the empty text area is two lines tall, the
  placeholder on the first, and the box grows with what is typed, staged, or dictated, up
  to 40% of the screen (a third on a phone on its side); past that the text scrolls inside
  the box, so the tabs and the foot stay on screen even with the keyboard up.
  Medical/Financial add their destination row inside the box — mode icon, path
  (`notes/medical/`), destination select, `+ New` — on top of those two lines, so the box
  is that row taller there.
- **A big paste asks first** (owner 2026-12-30): in Research and Brain, a paste (the
  browser's paste, such as long-press → Paste) of 2,000+ characters or 30+ lines opens a sheet, *Attach this paste as a text file?*, with its line and character count.
  **Attach as file** (the default) stages it as `Pasted text.txt` (then `Pasted text 2.txt`…),
  a text chip like one picked with the paperclip; **Paste as text** puts it in the box at the
  caret. A capture mode (Entry, Medical, Financial) and a box with no paperclip just paste:
  there the pasted text is the note, and a note needs words to save.
- **Footer**: mode-colored dot + mode microcopy left ("Saved to your wiki ·
  no AI." / "Read-only — nothing gets written." / "Files to notes/medical/ ·
  PDFs staged."); right icons are paperclip + send (Research swaps the
  paperclip for the bolt). Send button tint follows the mode.
- **The box floats over what is above it** (owner 2026-12-22, `docs/mocks/omnibox-float/`):
  on home it holds exactly the spot it held in the flow, but the notes list or chat behind
  it runs to the screen's bottom and scrolls under it rather than being cut off at its top
  edge. The box is frosted glass (`--surface-composer` at 45% with a 10px blur, lighter
  than the mock's 62% / 18px after the owner asked for "a little less diffused and a little
  more transparent" on 2026-12-23; dimmed by `--glass-dim` so a bright video behind it
  never fights the typed words), a fade to 55% `--bg` from just above it dissolves what
  scrolls down, and the agent's status line floats just over the box on a frosted pill of
  its own, so it reads over a picture. The chat clears room for that pill only while it is
  up, easing open and shut so the last turn is pushed up and pulled back down with it (owner
  2026-12-24: no empty band above the box once the line has faded). A clean finish puts up no line at all
  (owner 2026-12-24: the green "Answered · N tools used" is gone); only live work, a stop, an
  error or a wait shows. The scrollers pad themselves by the box's measured height
  (`--dock-h`), so the last line always scrolls clear. The lateral panels still stop at
  the box's top. Coder and the RPG keep their in-flow box.
- **The top bar floats the same way** (owner 2026-12-23: "the same transparency to the very
  top bar too"): on home the bar and the engine banner under it hold their spot but leave
  the flow, in the same glass as the box (`--bg` at 45%, a 10px blur, `--glass-dim`), so
  the chat scrolls up behind them. The scrollers pad by the bar's measured `--top-h`; the
  reminder strip and its tucked bell step down below the bar. Other screens keep theirs.
- **Type sizes**: composer body/placeholder 17px (the 22px draft read too
  big), segments 15px/500, footer 14px, destination row 15px.
- Research / Full Brain sends hand off to the (Phase 4) conversation
  surface; in Phase 1 they explain themselves via toast.
- **Entry is a conversation surface too, once a note is open** (settled by
  the owner, **2026-09-14**, after he rejected two builds that put the
  conversation on the note screen instead: *"I want you to keep the one
  omnibox just like jerv. The difference is the default view of entry
  would be notes. And when you select a note, it basically loads a
  conversation the same as if I had swiped left inside of jerv and picked
  a different conversation."*). So:
  - **The notes list is Entry's session picker** — the structural twin of
    Full Brain's Sessions panel, and what Entry shows by default. With no
    note selected the box still CAPTURES: Entry is where a new note is
    written, and nothing about that changed.
  - **Tapping a note loads its conversation into the main view**, rendered
    with the shipped `AgentTranscript` — turn 0 the frozen note, the
    violet Thought chip, the steel Worked chip, the live phase line, the
    step rows, the question block. Never a bespoke ingest view.
  - **The omnibox is the same omnibox**, mode row and all: the send is a
    turn in the open note's thread (carry strip included), the placeholder
    reads *"Reply about this note…"*, and Stop, the context meter and the
    per-turn read-aloud control behave exactly as they do in the other two
    conversation modes. **There is no second composer anywhere in the app.**
  - **Back, top left, returns to the notes list** — the top bar carries
    the thread's name behind a back chevron instead of the session title
    that opens a picker, because Entry's picker is the list behind that
    arrow. A tap on any mode-row segment also returns to the list: Entry's
    default view is the notes list every time it is entered.
  - **The note itself is one tap from its conversation** — a note button in
    the top bar's right cluster (beside the vitals readout, like the radio
    icon, and present only while a note conversation is open) opens the note
    view layer with the body, the record and the files.
  - **No Sessions panel on Entry.** Two pickers for one surface would be two
    answers to *which conversation am I in*. The **proposal sheet** does
    mount, because a note turn can draw the navigational *Review proposal*
    chip and that chip has exactly one destination.
  - **The lateral swipe works here too, and means the same two things.**
    ⟲ Entry was excluded until 2026-09-15, when the owner asked for it:
    *"While in a note conversation, the omnibox top bar swipe right should
    bring you back to the note list, and a swipe left should pull up the note
    specifics the same as … the icon up top."* Right reaches the **picker**
    (here the notes list, which IS Entry's picker) and left reaches the
    **detail** about the conversation you are in (here the note's own record)
    — the same two meanings the gesture carries in Full Brain and Research,
    so this makes it consistent rather than giving Entry a gesture of its own.
    Entry's two targets are NAVIGATION rather than panels: nothing slides
    half-open, each fires its top-bar twin (the back chevron, the note icon),
    and the bar stays the discoverable way to reach both. An open proposal
    sheet takes the back-swipe first.
  - A note the box has not read yet has **no conversation to open**: the
    column says so and offers *open the note*, the composer says *"No thread
    yet — open the note above"*, and a send is refused out loud (a toast)
    with the typed words handed back, never swallowed.
- **Conversation-surface foot** (added post-Phase-1): a live context-window
  meter fills the foot's left, with the action icons hard right. When the open
  conversation has a **per-conversation model pick** (below), a small mode-tinted
  model chip sits beside the meter as a reminder the turn isn't on the default route.
  **Tapping the meter opens the Context sheet** (owner, 2026-12-05; binding mock
  `docs/mocks/context-sheet/`): a bottom sheet of the chat's live context, with no tabs
  (the *Disk cache* tab listed the retired llama.cpp engines' SSD files and went with them,
  `docs/plans/GUFO_ONLY_ENGINE_PLAN.md` W2). It names the model, engine and reasoning level,
  then, above the tiles, the chat's compaction card (where this chat stands, *Compact now* /
  *Later*, and one line pointing at Server settings → Engine & models, where the two levels for
  every chat are set since the settings sweep W2). It reads `GET /sessions/{id}/context`
  every 3 s; a cloud chat or an unreachable engine falls back to the chat's recorded
  per-slot fills (`context_slots`), listed as *Slots this chat used*. Work run by the worker
  process shows as other work, not this chat's. Gufo places no slot for a chat (owner
  2026-12-19: the sheet read *This chat 0%, in 0 slots* mid-turn), so *This chat* reads the
  chat's own prompt against its window. *Whole KV pool* reads Gufo's own gauges
  (`pool.engine_cache`, its `/metrics`; owner 2026-12-20: three helpers ran and the sheet showed
  only this chat): its sessions share one K/V block and an idle one keeps its prompt there
  until a request needs the room, so the tile says how much is held and how much of that is
  running now, and the pool bar is *Running* (violet, the busy `/slots` fill), *Kept between
  turns* (green, the rest of what is held) and *Free*; with no gauges it falls back to the live
  `/slots` fill as *Running* and *Free*. Held less Gufo's reclaimable gauge is not what runs
  (owner 2026-12-29: *Working 36k* with nothing in flight, beside a 389k chat): Gufo keeps a
  small unreclaimable floor while idle, and its reclaimable gauge also counts room mapped past
  a prompt's need, so the note under the bar says the kept part can exceed the listed streams
  and that this chat's prompt can still be in it while it waits. A part of the pool never rounds up to
  the pool's own size (*998k of 1M*, not *1M of 1M* beside 97%). Below, **Streams
  on this engine · last hour** lists every chat, helper, creature and job that ran on it
  (`pool.streams`, from the box's model-call record): this chat first (accent row, *this
  chat*), then its helpers (*helper*, named by their task), then everything else tagged by its
  kind (another chat's helper reads *Helper in <chat>*), each with its last prompt's size, a
  busy dot and *working now* or how long ago it last ran, and *N calls · 93% of its last
  prompt from cache*. **Prompt cache** under it reads the RAM cache's size (on an entry with
  a disk tier, that it holds the latest chats' restore points, with persona prefixes on the
  SSD), the share of prompt tokens served from cache since Gufo started, and, without a disk
  tier, that nothing is saved to the SSD on this engine yet. The meter and the sheet read
  tokens in the same binary k for a power-of-two window (they said 112k and 109k for one
  prompt), and while a plan runs the meter is the chat's own fill plus what each step has added
  past its own first prompt, which is recorded with the step and replayed on the chat's next
  turn, so it moves with the step instead of sitting still (this app session's count: a reload
  reads the chat's own fill until its next turn). **While the box reads this chat's prompt**
  (owner's pick C of `docs/mocks/prefill-meter/`, 2026-12-21) the meter is that read's progress
  bar: a dotted lane for the prompt's new part (the cached prefix left out, since it is most of
  the prompt on most turns) and a fill for what is read, eased over the box's report (four a
  second while a read is open: the vitals stream sends `loading` as its own `event: loading`
  between the whole-second frames), labeled with the counts and percent only (*59k/168k ·
  35%*, from the vitals load's `prompt_tokens` / `cached_tokens` / `read_tokens` on Gufo; an
  engine that sends none reads the percent alone). It is **violet**, the Box vitals prefill
  trace's color, so a read never passes for the context fill (owner, 2026-12-23), and goes
  back to used/window at the first token: the chat's own stream closes it the moment the turn
  writes anything, before the box's next report says the read is over.
- **Omnibox long press** (or right-click) on a main-row tab opens the chat on screen's
  left-swipe panel at one of its tabs (owner 2026-12-28): **Entry** its **Artifacts**,
  **Research** its **Settings**, **Brain** its **Sub agents**. It is always the open chat's
  panel, whichever tab is lit. Medical and Financial have no long press, and neither do
  the capture screen and a note's conversation, which have no chat panel to open.
- **Per-conversation reasoning pick** (the chat panel's Settings tab): long-pressing
  (or right-clicking) the **Research** tab opens the open chat's left-swipe panel on its
  **Settings** tab (owner 2026-12-22; the bottom sheet that held these is gone). The tab lists no models (owner 2026-12-22: a chat runs on the default
  route). When the default route reasons, a **Reasoning** row opens a sheet with a radio pill row
  (None / Low / Medium / High, styled like the chat picker's Today/Older/Archived
  segments) — no separate "Auto": the route's effective default level carries a small
  **"(default)"** marker under its label and reads selected while no override is set.
  While an engine with levels of its own serves (Gufo) and `agent.turn` runs on it, that
  level is the engine's `effective` level for `agent.turn`, else its `model_default`, not
  the Standard effort, and only the levels its model honors are offered; tapping the
  marked pill clears the override so the route's own effort keeps applying. The pick is
  scoped to **that conversation only** — it rides every turn of that chat and is kept in
  memory (a reload reverts it); it never touches the global task routing in Settings. The
  foot's chip shows the level when one is set. Only conversation tabs arm the gesture;
  capture tabs keep their native tap/right-click.
- **A chat's Memory card reads the composer meter**: the Settings tab's *Memory used* line is
  the meter's own reading in the meter's units (binary k on a local window), so the two
  never disagree (*73k of 1M · 7%* beside *73k/1M · 7%*).
- **Read-aloud (per turn)**: when the open chat's *Read answers aloud* is on (its
  Settings tab, migration 0441; a helper follows its parent, a note's conversation always
  reads), each settled answer carries a **three-state** play
  control just left of its copy button. Tapping it speaks that one turn and the glyph
  flips to **pause**; tapping pause (or playing another turn, or leaving the surface)
  stops it. A **long-press** arms **auto-play** (a violet loop-marked triangle — the
  third state): every new turn then speaks itself *as it streams in*, fed
  sentence-by-sentence so it starts talking without waiting for the whole answer;
  long-press again to disarm. Auto-play is a device-local, persisted preference, also set from
  Device settings → This phone → *Read answers out loud* (the same switch; each follows the
  other). The
  **engine** is chosen in **Server settings → Voice** (`brain_read_aloud_engine`):
  **Kokoro** renders each sentence on the box in the chosen voice (`brain_answer_voice`,
  streamed back over the api's `/api/brain/tts` proxy and played back-to-back) and
  falls back to the device's native voice when the box is unreachable, has no Kokoro weights,
  or a clip fails to render (the failure is logged on the box, since a silent fall back reads
  as the wrong voice); **Native** uses
  the device's own Web Speech voice. In Kokoro mode the same card offers the voice picker
  — any installed `kokoro-<voice>` — a *play sample* button, and a *read custom text* button;
  that voice also reads the wall display's answers. **Read custom text** opens a full-screen
  surface that is mostly a text area (paste a note or a book chapter, or **Upload .md** to drop
  a `.md`/`.txt` file's contents into the area to review and edit) with an **Upload .md**,
  **Play/Stop**, and **Export audio** foot — Play renders the text on the box clip-by-clip and
  plays it gaplessly in the chosen voice; Export renders the whole thing and downloads it as a
  single WAV. The text is normalized on Kokoro's profile, so custom text reads exactly as a chat
  answer in that voice does. On-box (Kokoro) only, since it needs the box to render capturable
  audio; a back button is its explicit exit. With read-aloud on, the copy button drops its "Copy" label
  to just the icon so the pair fits on the foot line.

## Hold-to-dictate (owner 2026-12-19 — binding mock: `docs/mocks/hold-to-dictate/mock.html`)

The one omnibox can be spoken into. *"If I hold down the send button, listen and transcribe
turns on."* The mock predates the 2026-12-24 change below: where its spoken commands, command
hint and mic-in-the-send-slot disagree with this section, this section wins.

- **Starting.** A tap on send still only sends. Held, send shows the mic beside it and
  never starts listening (owner, 2026-12-29: *"I don't want the dictation button automatically
  enabled. I just want it to hide and show the dictation button when I hold the send"*); held
  again, it hides the mic, turning listening off if it was on and leaving the words in the box
  unsent. Whether the mic shows is kept per device. Nothing shows for the first second of a
  press (`RING_DELAY_MS`), so a normal send never flashes a ring (owner, 2026-12-29); then a
  steel ring fills round it over `RING_MS`, the phone buzzes once and the hold fires. A tap on
  the plain mic starts listening, and the mic turns to the listening disc at the tap, before
  the phone has opened the microphone (owner, 2026-12-29: *"this weird delay"*); a tap while
  it is still opening calls the open off. Send therefore stays live on an empty box wherever
  the browser can record (`aria-disabled` and dimmed, not `disabled`). While a turn streams,
  Stop takes the same hold: a tap still stops, a hold shows or hides the mic.
- **Listening.** The box takes a steel edge and glow, and the mic says the rest, as the phone
  keyboard's does (owner, 2026-12-27: *"operate the same as my keyboard does. with the border
  that reacts to sound? and then we can remove that line that's above it"*). There is no strip
  over the box (the mock's seven-bar strip is superseded): the mic is a filled steel disc whose
  darker ring, drawn inside it, grows with the voice, 1 px in silence up to 6 px when talking
  (`--mic-level`, the level in decibels over -56 to -28 dBFS, as the keyboard reads it), with
  dark ink on the disc in both themes, and the disc turns amber while a phrase is out at the
  box being heard. A strip shows only for a dictation error, with *Dismiss*. There is no Stop
  link. Send stays in its slot (owner, 2026-12-24: *"include a send button
  in the original spot"*), so a tap still sends and listening carries on (the send waits for
  the phrase being spoken and any still at the box, so the last words go with it); the filled
  mic sits just to its left (to the left of Stop while a turn streams) as listening's switch,
  and holding Send again hides it, turning listening off.
- **Words land a phrase at a time, at the caret.** The phone cuts the mic at each ~0.7 s
  pause and the box transcribes each phrase (`POST /api/dictate`, Parakeet or whisper per
  Settings), so audio never leaves the box. A phrase goes where the caret is: a selection or a
  caret strictly inside a word is replaced (tap into a misheard word and say it again), a
  caret between words inserts with a space either side, and the caret moves after the phrase.
  Typing works throughout.
- **A noise gate keeps the quiet out** (owner, 2026-12-25: *"it hallucinates when I'm not
  talking"*). Device settings → Notes & reading → *Dictation noise gate*, Low · Medium · High,
  per phone, default Medium. Each step up needs a louder sound, further over the room's own
  level, held longer, before a phrase is sent; Low is the gate as first shipped. The phone
  app's voice keyboard follows the same pick (the page hands it over).
- **No spoken commands** (owner, 2026-12-24: *"delete the automatic commands … just
  transcription when the transcription button is on"*). *send*, *pause*, *clear* and *stop*
  are written down like any other word.
- **The mic pauses and resumes.** A tap keeps the words so far (the phrase in progress
  included). Paused carries no color, never amber or steel (owner, 2026-12-24 and 2026-12-25):
  the box keeps its plain edge, the mic goes back to the plain `--text-2` icon, no ring or disc,
  like the paperclip beside it (its focus outline gray too), with no strip over the box. Paused lets the microphone go
  (owner, 2026-12-25: dictation not active *"should also release the microphone"*), so the
  phone's mic-in-use light is off and nothing in the room is heard at all; another tap opens it
  again and resumes.
- **Leaving the app pauses it** (owner, 2026-12-25: *"when the app goes away to the background,
  it should release the microphone"*). Another app in front or the screen locked turns
  listening to paused, keeping the words so far, and coming back finds it still paused: the
  mic never reopens without a tap.
- **A send mid-turn that the turn can't take queues.** A steel pill *Queued · sends when jerv
  finishes* with *Send now* (stops the turn, then sends) and ✕ (unqueue); the queued words
  dim to `--text-3`.
- **A send mid-turn that the turn takes** sits under the live turn, dashed with a clock until
  jerv's next step reads it, then solid with *Read by jerv · time*. That line shows for 15 s
  from the read, fades, and the bubble glides down to its words (owner, 2026-12-29); a chat
  opened after the window never shows it.
- Listening turns itself off after two minutes with nothing said (or two minutes paused), and
  when the composer unmounts.

## The phone's assistant sheet and Mark up (owner's pick A, 2026-12-24 — binding mock: `docs/mocks/phone-assistant/a-peek-sheet.html`; rivals B "circle first" and C "straight to chat" retained in `docs/mocks/phone-assistant/README.md`; plan `docs/plans/PHONE_ASSISTANT_PLAN.md`)

*"I'm assuming this will be an overlay of a screenshot … once the conversation has started maybe
it goes to a normal assistant conversation."* A hold of the phone's power button opens a sheet over
whatever is on screen, not the app.

- **No tray** (owner, 2026-12-24: *"just the omnibox floating there with a glass effect to the
  background"*). `/assist` (`assist/AssistApp.tsx`) draws no scrim, handle or header: the app
  underneath stays as it is, and the box floats over its foot in a thicker cut of Home's glass
  (80% tint, 24px blur: the words must read over a screen of icons). A staged picture's chips
  sit in the box's bottom row, left of its icons. A page can't blur another app's window, so the hold's
  screenshot is laid exactly over the app (`.assist-screen`, clipped to the sheet so only the glass shows it) for the glass to blur; with none,
  the glass is solid (`.assist-solid`). While the app's screenshot switch is off, one glass pill,
  *Turn on screenshots* (`.assist-setup`), sits above the box. Text handed over by *Ask JBrain*
  in another app's selection menu, or a fresh copy once *Use copied text* is tapped (the same
  pill), sits above the box as a quote (`.assist-quote`: a steel left rule, four lines tall and scrolling past that so none of it is hidden,
  the app's name under it, × to drop it). The window has no open or close
  animation (it would move the screenshot); the box alone rises in, 180 ms. With a screenshot, the
  screen above the box is its switch (owner, 2026-12-27: *"by default, I do not want it to attach a
  screenshot … only attach a screenshot if I touch above the Omni box and removes it if I touch it
  again. If I long press on it though, it should open up the markup"*): a tap attaches it (the
  *screen.jpg* chip appears in the box), another takes it out, and a 500 ms hold attaches it and
  opens it in Mark up; the sheet then closes by Back or the home gesture. Without one (none came,
  or the camera's still is behind the box), a tap above the box closes it, as before.
- **The composer is the app's own omnibox** (owner, 2026-12-24: *"basically already it's my normal
  Omni box … with dictation turned off"*): the same `Omnibox`, with its Entry · Research · Brain
  row, opening on Research as Home does; a tap on the open tab starts a new chat. The snapshot is
  not staged until the screen above is tapped; then it is `screen.jpg`, with the box's own ✕ and
  *Mark up* chips. The mic sits beside
  Send but off (`micAlways`: a plain icon like the paperclip, a tap to start listening, the filled
  steel mic only while it listens). As the mic always shows here, holding Send does nothing.
- **No snapshot says why** in the box's own placeholder, the only place left for it: *No
  screenshot: Android didn't share the screen. Ask anyway…*, or that the app blocks them, or that
  it came too late. Nothing when the page was opened without a hold.
- **A soft glow rings the screen's edge** while the sheet is up: a conic sweep of `--steel`, `--teal`, `--amber` and `--lane-chat`, masked to the frame, its colors turning slowly round the frame (one turn in 14 s, a transform on an oversized square under the frame's mask) while it breathes between 25% and 48% (2.8 s each way; owner: the peak halved); both hold still under reduced motion. It fades out within 18px of the edge all round (owner: narrower, twice), and round each corner it follows the screen's own curve: the app reads the radius off the phone (`?corner=`, `--assist-corner`) and the mask rings each corner from the curve's center. It is over the screenshot and under everything else, and takes no taps.
- **It fades in and out.** Opening, the sheet fades in over 0.22 s with the box rising 12px; closing, however it closes, the app fades the window out over 180 ms before it goes. Android's own slide is off, so the screenshot under the glass never moves.
- **The answer floats in a glass card** over the box, in the same glass, at most 70% of the
  screen: the owner's bubble (`--surface-2`, with the picture small), the reply as Markdown,
  *Thinking…* until the first word. Tool cards are left to the full chat. Under the answer,
  *Open in JBrain*, a quiet steel link in the corner. Errors and *Saved to your notes.* are small glass pills.
  The words fade into the card's top and bottom edges rather than end cut through a line, the
  card's glass sits on a layer under them so a scroll never re-blurs it, and the card follows a
  growing reply only while it is scrolled to its end. A sideways swipe (past 30% of its width,
  or any quick flick) throws the card off, 180 ms, and the next question starts a new chat (owner, 2026-12-27: *"if I
  side-swipe the response bubble, it should just kind of clear the previous conversation"*); the
  old chat stays in the app's list; a question sent while it slides is the new chat's first. Up and
  down stays the card's scroll (`touch-action: pan-y`, on its scrolling words too), and
  a reply still being written only leans a little with the finger and springs back.
  A failure says *Couldn't reach the box. Try again.* in `--warn-text` and hands the words and
  picture back to the box; a cut-off answer points to the chat. An Entry says *Saved to your
  notes.*, or *Saved. JBrain sends it when it's next open.* when it waits in the app's outbox.
- **The camera** (mock `d-camera.html`, D1): a Camera button beside the paperclip turns the sheet
  into a full-screen viewfinder, a ✕ and a flip button in dark glass at the top with *Point at it,
  then ask* between them. The box floats over its foot, frosted, with a white-ringed shutter above
  it. Send takes the still at that moment; the shutter stages it in the box. The still then stays
  behind the answer.
- **The chats it starts wear an `assistant` pill** in the Chats list, the same pill as
  *scheduled* and *debug*, though the owner began them.
- **Mark up** (`markup/MarkupSheet.tsx`) follows a Pixel's screenshot editor (owner, 2026-12-25:
  *"mimic more how Google does its screen capture and markup … an undo … marker, color, and
  size"*). One always-dark full-screen layer: a round **Delete** (takes the picture out of the
  message; a ✕ where there is nothing to delete from), **Undo** and **Redo** centered, and a steel
  **Save** pill across the top, below the status bar (the assistant's window reaches under it, so
  the row takes `--assist-top` when that is larger than `env(safe-area-inset-top)`). The picture is
  fitted in the middle, and one dark pill of tools sits at the foot: **Crop · Pen · Highlighter ·
  Eraser · Text**, Crop first as the Pixel opens. Crop shows the whole picture with white rounded
  corners just outside the box; a corner, an edge or the inside is dragged, and what is outside is
  dimmed. Every other tool shows and marks the cropped part alone. Pen is round-tipped ink,
  Highlighter a wide flat see-through stroke, Eraser removes any whole mark it touches, and Text is
  a tap to type where the words will land (a tap on words edits them, a drag moves them). Pen,
  Highlighter and Text each keep a color (white, black, red, yellow, green, blue, purple) and one
  of five sizes, shown as a dot under the tool; picking the tool, or tapping it again, floats a
  color and size card over the foot of the picture without moving it, and it stays up while words
  are typed. Two fingers pinch to zoom (up to 6×) and move together to pan, on any tool, Crop
  included (owner, 2026-12-27: *"pinch zoom with two fingers, even if I'm on a tool or a crop"*):
  the second finger drops whatever the first had started, so no stray mark is left, and the finger
  left behind draws nothing until it lifts. The zoom resets when Crop is entered or left (they
  show different pictures). Every change is one undo step, and anything new ends redo. Escape leaves; Ctrl/⌘-Z and
  Shift-Z or Y undo and redo. Save with nothing marked hands back the picture untouched.
- **Only in the assistant's box** does a staged picture get a *Mark up* chip beside its own, in a
  44px hit area; Done swaps the marked copy in for it. The app's own composer has no Mark up and
  keeps its attachment row as it was before the assistant (owner, 2026-12-27: *"I don't want the
  markup on there. As an option in the regular Omni box"*): the `markupChips` prop is the
  assistant's alone, and so is the row's centring for the chip's tall hit area.

## Navigation: the card launcher (no bottom nav)

There is **no bottom tab bar**. Navigation is a full-screen **card
launcher** (the v1 knowledge-hub tile grid: one flat 3-column grid — the
KNOWLEDGE / AUTHORING / SYSTEM section headers were dropped once the owner could
arrange the grid themselves):

- Opened by **swiping up on the omnibox** (settled when the top bar's right
  cluster became the vitals chart — the bolt icon that used to open it is gone).
  The chart itself is tappable, but it opens the vitals detail card, never the
  launcher: one gesture, one destination.
- Slides up over the home screen; dismissed by the **✕ button, tapping the
  handle row, the back gesture, or Escape** — never a swipe down (owner,
  2026-12-23). It is a
  navigation surface, not a modal — no scrim-tap dismissal needed, it owns
  the whole screen.
- Every overlay surface must have a visible, tappable exit; a gesture is
  never the only way out (settled in Phase 1 polish).
- **Leaving a card lands back on the launcher it was picked from** (owner, 2026-12-10,
  reversing the 2026-11-14 ruling that closed the grid on a pick): the launcher stays open
  beneath the card, so the chevron and the back gesture both return to the
  grid, and a second back reaches home. A card opened from home (Search, the vitals chart)
  goes back to home. A card opened from **inside another card** (Ops → Minecraft or
  GrowBot, Drills → LLM Settings, jpanel → GrowBot, a card's vitals chart, the engine
  banner's links) goes back to the card it came from first (`cardNav.ts`). The Jobs tile
  carries an amber dot and "running" while a launcher run is live, and the screen opens
  on Runs then. **Runs keep spawn order** (owner, 2026-11-15): newest spawned run on top, and the
  job groups by their newest run's spawn, so a live poll never reorders rows under a finger.
- **The owner arranges it like a phone home screen.** A long-press enters edit
  mode (tiles wiggle; a **Done** button joins the head). Edit mode is its own
  back layer, as on an Android home screen: back (and Escape) leaves edit mode
  before a second one closes the launcher. The long-press buzz is best-effort —
  the owner's Android WebView holds no VIBRATE permission, so there the wiggle is
  the only cue. Still holding, the finger carries the tile;
  in edit mode any press is a pickup, and the tile under the finger yields its
  slot live. Each tile's **×** hides it; hidden tiles collect behind a **Hidden**
  tile (last in the grid, with the count) that expands them below a rule, where
  a tap still opens one and, in edit mode, a **+** returns it to the slot it
  left. Taps don't navigate in edit mode. Order and hidden set are device-local
  (`jb.launcher.order`, `jb.launcher.hidden`) — a per-phone layout choice, not a
  box setting; a tile added later appends to the end. Device settings → This phone →
  *Launcher* shows the same layout (a hidden tile's **Show**, and the order back to the
  default), and the grid follows a change made there. Arranging owns the finger: while a
  tile is held or edit mode is on, a downward drag carries the tile (Done and back leave
  edit mode; ✕ closes).
- **Navigation is a tree; the chevron and the back gesture climb it** (owner,
  2026-12-14, replacing the Phase 1 swipe-down climb): card screen → (back) →
  launcher → (back, ✕ or Escape) → home. Swipe up on the omnibox descends into the
  launcher. **Only a sheet's grab dismisses on a swipe down** (the launcher's went too,
  owner 2026-12-23: "Only the back gesture"): a page with a back chevron in its top left,
  or the launcher, never leaves on a swipe, so a drag that starts at the
  top of a page (a scroll, a map pan, a slider, the Cast canvas) can't drop the owner
  out of it.
- **Every screen holds up sideways** (owner, 2026-12-14). A full-screen layer fills the
  whole viewport in both orientations, never a centered phone-width column (one let the
  launcher open beneath a card show through on both sides in landscape), and pads its
  sides by `env(safe-area-inset-left/right)` so a landscape notch never covers content.
  On a short viewport (under 500px tall) the composer floors at one line and scrolls
  itself past a third of the screen, so a sideways chat keeps its transcript.
- **Levels are stacked slide-up layers**: card screens animate exactly like
  the launcher — rising from the bottom over the still-open launcher,
  sinking back down to reveal it (150ms ease-out, disabled under reduced
  motion). Each card carries its own top bar (chevron + title); the chevron
  is the back gesture made visible (owner, 2026-12-10): it closes the topmost layer, so
  a card with screens of its own (the RPG's campaign → game, a Traveller lifepath step)
  walks back through them one at a time before the card closes. A screen with its own
  back inside a card registers it as a back layer (`useBackLayer`), so the chevron, the
  gesture and the screen's own *← Back* always agree. Back layers stack in render order,
  so a screen that mounts with a sheet already open sits beneath that sheet.
- **The platform back gesture climbs one level too** (`useBackGesture`), exactly
  like the chevron — closing the topmost layer in z-order (sheets, then reading
  layers, then card/launcher, then the Full Brain Proposal/panel and the Tasks
  return-to-card). It **never exits the app**: the open-layer stack is mirrored into
  the History API with one real entry per layer plus a permanent "root trap" beneath
  them, so backing out of any layer is a native history pop that lands on another of
  our entries — never the app's base entry — and a back at the bare chat only reaches
  the root trap, which re-arms (exit is via the home button / app switcher). One entry
  per layer (not a lone trap) is what keeps a layer-back a full step above the base, so
  Android's gesture/predictive back can't race it into an exit. The bare home stream
  and the Full Brain conversation are both "the main screen" — back always reaches one
  of them before it stops.
- **Native host path.** Inside the owner Android app (a WebView; `android/`), the
  system back button is a native callback, not the History API — so `useBackGesture`
  detects that host (a `JBrainOwner/` UA marker), skips the history trap entirely, and
  publishes `window.__jbrainBack()` (closes the top layer, returns whether it did). The
  activity calls it on back and does nothing when nothing was open (owner, 2026-12-22): only
  Home and the app switcher leave the app, as in the browser. Same layer logic, one
  source of truth — the native side only routes the button.
- Tiles for phases not yet built render disabled with their phase label.
- **Settings is two launcher tiles.** **Server settings** and **Device settings** each open one
  screen of rows that expand in place; there is no tile grid and no pushed category page (see
  "Server settings and Device settings"). A launcher that had saved its order or hid the old
  *Settings* tile keeps both new tiles in that place. **Ops** still pushes its pages with
  `components/PageLayer.tsx` under its always-open vitals, Update and graphs (see "Ops screen").

### Server settings and Device settings (owner, 2026-12-24 — binding mocks: `docs/mocks/settings-sweep/Main.dc.html`, and for the controls inside an opened line `docs/mocks/settings-sweep/Controls.dc.html` (2026-12-25); plan `docs/archive/SETTINGS_SWEEP_PLAN.md`)

Two launcher screens, built like a chat's Settings tab (`components/SettingsList.tsx`). A
setting goes where it takes effect: the box itself is **Server settings**
(`screens/ServerSettingsScreen.tsx`), a physical thing the owner holds, plugs in or pairs is
**Device settings** (`screens/DeviceSettingsScreen.tsx`). Using a thing (tuning a radio,
watching a camera) stays on its own launcher screen; setting it up and pairing it is here.
There is no Service settings screen: a service's own settings stay on its launcher screen.

- **Category row.** Grouped under small uppercase section headings (`.sl-sec`, with an optional
  muted sub-line; a section whose heading would only repeat its lone category's name has none),
  a row is the title, its current value muted on the right, and a chevron that
  turns when open. It opens **in place** — never a new page — and only one category is open at
  a time; opening another closes it. A deep link opens the screen on its category (Cameras'
  *Add or change a camera* → Device settings → Cameras; Gmail's OAuth return → Server settings
  → Connections).
- **Setting line.** Inside a category, small uppercase headings (`.sl-nsec`) group one-line
  settings: title, value (steel when changed from the default), chevron. A line opens in place
  to its controls and at most one short hint (`.sl-hint`); one line is open at a time, and
  closing the category forgets it. A closed row's count re-reads as its category folds, and a
  return from an outside flow (Gmail's Connect) opens the line that shows its outcome. Long card
  paragraphs became that one hint: what it does and what to watch for stay, how it works goes.
- **Headings and dividers** (Controls.dc.html, 2026-12-25). A heading stands only over **two or
  more lines**; a lone line joins a neighboring group, and a list whose length varies (panels,
  phones, robots, radios) sits first in its category under no heading, so it never ends up under
  one alone. The only divider inside a category is the one between groups, drawn by the heading
  that starts a group: none between the lines of a group, none under a heading. A heading over
  the category's whole body that only repeats its name is dropped (Voice, Assistant,
  Connections, Radios, GrowBots).
- **Controls inside an opened line** (`components/SettingsControls.tsx`, binding mock
  `Controls.dc.html`, 2026-12-25). One kit for both screens:
  - **A plain on/off is a switch on the row** (`SettingSwitch`): the whole row is one
    `role="switch"` button with `aria-checked`, named by its title, its one short hint under the
    name as its description. It flips in one tap and has no submenu; while its state is unread
    it is disabled and shows neither. What an On reveals (the calendar feed's link, a caution)
    shows under the row. Never a two-way On / Off `PickOne`.
  - **A choice of two to four** is a value + chevron line that opens to one segmented bar
    (`PickOne`). **Five or more** open to a list (`ChoiceList`: native radios, the picked one
    checked in steel), since a bar that wide folds into a grid nobody reads as one pick — *Keep
    new chats* and *Keep up to*.
  - **A slider** (`SettingSlider`) has its value in steel beside its name, live while it slides.
  - **A list of things** (`ItemList` / `ItemRow`) is inset on the page color, rows of a name
    over a muted second line, with one small steel icon for the main action (▶ Test, ✎ Rename;
    ■ while it plays) and a quiet trash. The trash only **arms** the row: it turns rose with
    *Cancel* and the confirm word (*Delete*, *Revoke*, *Remove*), saying what else goes (a
    tracker's fixes), and the second tap removes. Cancel, a tap or focus anywhere else, or
    Escape disarms it — blur alone is not enough, as iOS never focuses a tapped button.
  - **The add row** (`AddRow`) is the list's last row: a steel plus and what it adds, opening its
    form in place (`AddForm`).
  - **A destructive act** (`ConfirmButton`: Log out, a camera's Remove) is rose, full width and
    last in its group; the first tap only arms it, saying what the second does, and tapping away
    disarms it.
  - **Plain hint** (`SettingHint`, `.sl-hint`): one per opened line, muted. Standing cautions go
    here too.
  - **Read-only values** (`SettingValue`: time zone, signed in as, app build, SearXNG) have no
    chevron and don't open; their row is no button.
- **Warnings are for something wrong now** (owner, 2026-12-24: "remove the yellow text if not
  a real issue"): one amber line (`--warn-text`) under the title, on its line and on the closed
  category row (the first in force), so it can't hide behind a collapsed row — a phone waiting
  to be let in, a desk panel not reporting, a GrowBot whose key is revoked, two radios claiming
  one job. A **standing caution about a chosen setting** is never amber and never on a closed
  row: it is plain hint text (`.sl-hint`) inside the opened line, beside its control — the
  wall display's no login, auto-approve plans on, the calendar feed's titles, JControl *Always
  allow*, a live debug key. There is no warning box.
- **Server settings.** *Running the box*: Updates (*What Update now includes*: The box, Phone
  app and Watch app switches, `PUT /api/ops/updates/auto`, moved from Ops → Updates in W2; then
  the weekly security refresh switch), Engine & models (`screens/EngineSettings.tsx`: an *Engine* line
  showing the engine tile's word with **Open Ops → Engine**, since switching is an operation with
  live progress, smoke checks and a rollback and stays there; *Thinking* — Default and the
  model's levels, then the *Keep earlier thinking* switch; *Free memory to keep* and the
  *Bring a moved-aside model back* switch, shown while on-box models are on; *Compact long chats* —
  *Suggest compacting at* and *Compact by itself at*, Default or a level, for every chat; all
  moved in W2 from the Models screen's Engine card and the chat's Context sheet; then the
  *GrowBot goes first* switch, which pauses background work for the model, so it sits with the
  engine rather than a category of its own). *The assistant*: Voice (the *Read answers aloud* switch moved to each chat's Settings tab, 2026-12-31;
  the voice, speed and pitch sliders, effects, and *How to say a word* — an
  item list of word over spelling, ▶ to hear it, the two-tap trash, *+ Add a pronunciation* last,
  and under it the box's *Pronunciation engine* (misaki, or espeak (basic)), named apart from the
  Voice engine), Wall display (the *Show chats on the wall* switch is `brain_llm_stream` alone,
  with its no-login caution as a hint under it while on; neither it nor read-aloud moves the other flag; owner, 2026-12-24: "wall
  display needs to be separate from voice"), Assistant (keep new chats, shared pads, auto-approve
  plans; W3 cut *Reading pictures* and *Browser agent*, whose second choices are gone), Web search (SearXNG, Brave, Tavily, in the order
  tried), Connections (the JControl switch and *What jerv may do*, Gmail — Client ID and secret, then **Connect**, the
  only way a refresh token is stored since W3 cut its paste field — the calendar feed switch). *Who can reach it*: Network
  (*Addresses*: links you share, home network; *Trust & protection*: the box certificate and *Block ads and trackers*
  On / Pause 30 min / Off, moved in W2 from the Home network screen, disabled with the reason
  while the house's DNS isn't answering; the closed row reads *Ad blocking on*), Access (debug
  tokens, External LLM).
- **Device settings.** *This phone* (a category under no heading of its own) is four groups:
  *Look* (theme, text size); *Launcher & map* (*Hidden tiles* lists each hidden tile with
  **Show**, *Tile order* Your own / Default with a two-tap **Back to the default order**; hiding
  and dragging stay the launcher's long-press edit, which follows a change made here; *Map style*
  Dark / Light for the Location map, moved in W2 from the Location map's options); *Notes &
  reading* (the *Tag notes with where you are* and *Read answers out loud* switches — the latter
  the same switch on this phone as a chat's auto-play control, which stays — and the read-only
  time zone); *This device* (storage, the *Notify when jerv answers* switch and a *Test
  notification* line, *Phone keyboard* only inside the Android app, which defines
  `window.__jbrainKeyboard`: its **Set up the keyboard** opens the app's own Keyboard screen;
  then read-only *Signed in as* and the app build — the commit the bundle was built from; the
  box's proxy image passes it in as `JBRAIN_GIT_SHA`, since that build has no git, and a build
  with no revision reads its build date, never *unknown*). **Log out** comes last, a two-tap
  destructive button, *Signs out this phone only.* *Your other devices*, all moved in W2 unless
  noted:
  - **Phones & watch** and **Cameras** (W1). A camera list the box didn't answer for reads
    *Couldn't read* with **Try again**, never *None*. Each camera's line also opens to **Alerts**:
    Detection on / off, *How touchy* (sensitivity, saved once the slider settles) and Quiet
    hours with what they do, moved from its motion page; zones and the rest stay there, whose
    top row now reads *Detection on / off* and opens this line.
  - **Desk panels** (`screens/DeskPanels.tsx`), from jpanel → Panels. First, under no heading,
    one line per unit, its value how long since it reported, an amber *Not reporting since …* warning while it is silent; opened, the
    display's reach into the real agents, its alarms and its own settings (the "Waiting for the
    panel / On the panel" groups of `PanelSettings.tsx`), then Rename, Its pet and Revoke. A
    notice the box turned away for a switch there opens this panel's line on Notices. Then
    *Shared by every panel*: Volume, Microphone (automatic gain and the fixed gain), Screen
    (brightness, and *Dimmed to* with the resulting value), and the Debug overlay switch.
  - **Radios** (each radio's role, and the owner's callsign; W1).
  - **GrowBots** (`screens/DeviceGrowbots.tsx`), from the GrowBot screen: per robot, *Who wears
    it* (a persona open on no phone is shown but disabled: opening one is the GrowBot screen's
    Open) and *Legs*, the calibration with its Stop. Driving, personas, walks, flashing and keys
    stay on GrowBot, whose remote lists a *Legs* row that opens this category.
  - **PCs** (JControl pairing; W1).
  - **Location trackers** (`screens/DeviceTrackers.tsx`), from the Location screen's Older
    trackers sheet: an item list, each tracker over its status, ✎ to rename, a quiet two-tap
    *Revoke*, and the trash that arms a Delete saying how many fixes go with it. The
    tracker the Location screen follows (`pickDevice`, the app phone) is Rename-only, as that
    sheet never listed it. Replaying one, the map, history and sharing stay on Location.
  - **Tiles** (`screens/TileSettings.tsx`, mock `docs/mocks/tile-settings/`, moved from Server
    settings → Connections on 2026-12-29), its value the count and how many were left behind:
    inside the Android app the *Listen with this phone* switch, which shows the app's own state
    and says why it can't hear (Nearby devices, location sharing, Bluetooth); *Your Tiles*, one
    row each with its badge, where · when · by what it was last heard, signal while in range, and
    a Ring pill whose outcome shows under that row; then the Tile account, one *Linked* line
    (Refresh, Unlink) whose sign-in fields show only when nothing is linked or a refresh is
    refused. The account stays here because linking it is what makes Tiles appear.
- Tokens only, every size `calc(Npx * var(--font-scale))`, no emoji; rows that open are
  `<button>`s with `aria-expanded`, switch rows are `role="switch"` buttons, and every icon
  button names its item (*Test Kokoro*, *Delete Kokoro*).

#### Device settings → Phones & watch (owner, 2026-10-19 — binding mock: `docs/mocks/owner-devices/b-devices-page.html`, variant B; rivals A "access card" and C "guided sheet" retained in `docs/mocks/owner-devices/README.md`; plan `docs/plans/OWNER_TUNNEL_PLAN.md` §3.5, wave A5)

A phone waiting for the owner is a security step, so its banner sits at the top of the opened
category, and the closed row warns *A phone is waiting to be let in.* (`screens/DevicesSettings.tsx`).

- **A waiting phone is an amber banner** above everything else: "*label* wants in", the
  phone's key as word chips (`--font-mono`, `--ok-text`), **Confirm** (green tint) and
  **Not mine** (`btn-destructive`, revokes it). It can't reach the box until confirmed.
  It never asks for the owner key, which is shown once and not kept; the box's refusal shows
  inline (owner, 2026-12-22, binding mock `docs/mocks/android-pairing/`).
- **Add a phone** is a line that opens, in a browser, with the **Android app** row (its version and size, **Get**; inside the app the
  row is gone, since its updates live in Ops → Updates; owner 2026-12-24: "remove it then from the other screen") and, inside
  the app, the **Pixel Watch** row (a steel **Add a watch** button; updating an added watch is in Ops → Updates; owner,
  2026-12-24: "There's no add watch" beside a button reading Open), ruled off from the rest because installing comes before scanning, then picks where the pairing code shows (*Show it on*: each TV, one in use disabled
  with what is on it, or **This screen**; the first TV that would take it starts picked), then
  **Show the code for 5 minutes**. The card swaps to the QR (white in both themes) or *The code is
  on Living Room TV*, the time left, and **Stop showing it**, which ends the code and clears the
  TV. A refusal shows the box's own words inline. A phone not confirmed within 15 minutes leaves
  the banners for a *Not confirmed in time, scan again* meta line. The list polls every 2 s while armed or while a phone waits, never otherwise, so a
  phone that just scanned appears as its banner and the card returns to idle.
- **Add a watch** is the phone app's own screen (`android/app/.../watch/AddWatchActivity.kt`, binding
  mock D, `docs/mocks/watch-app/d-logo.html`), in the app's tokens: a bar of steps on top (green done,
  steel now), *Step N of 7 · On the watch*, the step's title, a round picture of the watch's own menu with
  the item to tap outlined in steel, one short paragraph, then Back (plain) and one primary steel button.
  A step that fails shows its plain fix in a rose tint and the button becomes **Try again**; coming back
  mid-way shows a green *Welcome back. Steps 1–N are still done.* The words step shows the box's six words
  in mono on `--surface-2`. When done it offers **Update the watch** (the same screen, three steps). The screen keeps clear of the status and gesture bars. Add a watch always opens the add walk (where it stopped, or from the top after an update); an update whose watch this phone never paired with the box ends on *The app is on the watch* with *It isn't paired with your box yet* and **Pair the watch**, which goes on to the pairing-code step.
- **Your phones · N** is the item list at the top of the category, under no heading: each
  confirmed phone over "last seen … · via …", ✎ to rename it in place, and the trash that arms a
  **Revoke**; a phone not confirmed in time is a row saying so with a two-tap **Remove**; revoked
  ones are one meta line, not rows. *Add a phone* and *Add a watch* are lines below it.
- **Links you share**, **Home network** and **Box certificate** moved to Server settings →
  Network (`screens/NetworkSettings.tsx`), since they are the box's: an input and Save each,
  changeable only from the home network (a 403 says so in those words, a 422 shows the box's
  detail); the saved address is what every link that leaves the app starts with
  (`publicOrigin.ts`). The certificate line has *Download the box's certificate* (a same-origin
  link, since the api refuses one opened from another site) and the install steps for
  Android or iPhone.

#### Server settings → Access — debug tokens for Claude (owner's pick C, 2026-12-23 — binding mock: `docs/mocks/access-page/C-switch-rows.dc.html`; rivals A "tidied in place" and B "tokens first, mint in a sheet" retained in `docs/mocks/access-page/README.md`)

The card had drifted into loose parts: a label input, the lifetime picker and a bare
*Mint token* squeezed onto one row, a boxed pill for each token's name, full timestamps
with seconds, and a text-only Suspend beside a large Revoke. It is now the *Debug access for
Claude* line (`screens/DebugAccessLine.tsx`, its value the live count); the parts below open
inside it.

- **Mint.** One line on what the key does, then the
  caution in the hint color with the lock icon (*Reads health, finance and location data.
  Treat it like a password.*), and while a key is live, what it can do until it ends. Under a hairline: the name input, then the lifetime as a
  `PickOne` bar (1h · 24h · 7d · 30d) with a steel-tint **Mint** beside it. A blank name
  mints as *Claude · Dec 22, 9:31 PM*, so a list of tokens reads apart.
- **Tokens.** Head *On · N  Off · M* with a two-tap *Revoke all* (*Tap to revoke all*).
  Rows follow the Devices list: a `settings-switch` (on = working, off = suspended), the
  name over one meta line in plain words (*expires in 19h · used 41 min ago*, *off ·
  expires in 12h*), and an ✕ that arms to a danger-tint *Revoke?* on the first tap. Newest
  first; revoked and expired tokens are not rows.
- **The one-time payload sits under its own row**, which bleeds to the card's edges in a
  green wash: *New. Copy it now; it's shown once and can't be recovered.*, the payload,
  then **Copy** · **Open console** · **Hide**.
- **External LLM** (moved from jcode's launcher in CODER_SESSIONS_PLAN C5, no mock round: it
  reuses this page's parts) is its own line under it (`screens/ExternalLlmLine.tsx`): a name field and **Create
  endpoint**, then one row per endpoint (name over *on · N req · N tok*, a chevron). A new
  endpoint, or a tapped row, opens the full-screen endpoint screen (`ExternalSessionScreen`):
  the on/off switch, the one-time secret right after creation, the URL and its wire-up
  recipes, usage, and Delete. Back, or the phone's back gesture, returns to Server settings.

### Full Brain lateral shortcuts (Sessions ← chat → Artifacts · Settings · Sub agents · Tasks)

In **Full Brain** mode (steel/agent) the conversation is the center of a
three-pane lateral model: **Sessions** to the left, **Artifacts** to the right —
past conversations on one side, the things this one produced on the other.
⟲ The right pane was **Proposals** (the staged-change queue) until 2026-12-14, when
the owner retired it: *"I want to deprecate that proposals, and change it into …
artifacts of the chat … if it makes an image or I put a image or it makes audio or a
canvas file etc. It should show up there. And that'll be per conversation."* Every
Proposal a chat stages is acted on in the chat itself (below), so nothing lived only
in that panel.

**The chat panel is tabbed** (`agent/ChatPanel`, `.cp-*`; owner 2026-12-21, binding mock
`docs/mocks/chat-panel-tabs/`). The left swipe opens one panel for the open chat: its bar names the
chat and its agent, and a `.seg-row` of four tabs sits under it. **Artifacts** is the shelf below,
kept mounted under the other tabs so a track keeps playing. **Settings** is one line per setting
(owner's pick A of `docs/mocks/chat-settings/`, 2026-12-23: the old page was "dense and hard to
look at"): a `SettingRow` (`agent/SettingRow.tsx`, `.cp-line`) names the setting, shows its current
value (`.cp-line-v`, steel and semibold when it differs from its default) and a chevron, and a tap
opens a `SettingSheet` that holds the choices, with what the current one means under them
(`.cp-sheet-hint`). Everything saves at once through the Chats rail's own calls. A hero card has the
name with **Rename**, the agent, *started* and the turn count, and *Memory used* (the composer
meter's figure over a thin accent bar). Then, under sentence-case headings (`.cp-sec`, no caps):
**What <agent> can do here**: on a jerv chat **Future tasks** ("Future tasks in the chat", its value
*N set · 1 needs your OK · When you ask*; its sheet holds who may book and the Tasks-page switch,
the list itself is on the Tasks tab), **Reasoning** ("Per-conversation reasoning pick"), **Search your past chats**
("Past chats in the chat"; *Ask each time · Always allow · Never* wherever jerv could ask), on a
root jerv chat **Shared pads** ("Shared pads"), on a root jerv or Brain chat **Health
statistics** (*Asks first* · *On*; its sheet holds the switch "Read health statistics in this
chat"; `agent/HealthStats.tsx`) and, once it has any and isn't archived, **Cameras**
(*1 of 2 on*, or *Mic on · 38 min left* while it holds a camera's mic and speaker), and **Can read**
(the read-scope sheet, only for an agent that reads the knowledge base); **Who can see it**:
**Public link** (the share sheet, which says a link stops the chat searching past chats) and
**Other chats can search this**; **Housekeeping**: **Keep this
chat** (its row reads *30 days · archives Jan 5*; *Forever* · 1 year · 90 · 30 · 7 days from the last message; once a limit is set, *Archive
it* · *Delete it*, the delete choice rose when on, and when it acts next under the pick). A card
whose rows all have nothing to show hides with its heading. Then **Archive now** and **Delete chat**,
which asks for a second tap. The choices are `PickOne` bars ("Pick-one control"), *Delete it* tinted
rose when picked. The tab row ends in a hairline so a scrolled tab is cut at a clear edge, and a
switch row in a card or sheet has one title color and even padding. Server settings → Assistant → *Keep new chats* is the same
choice, in the same `PickOne` bar, for a chat not yet started; chats already made keep their own. Once Delete is armed, a line under it says how many
kept artifacts move to Kept. **The Kept shelf** (`agent/KeptShelf`, `.kept-*`) opens from a
*Kept · N* row (pin icon) at the top of the Chats panel, above the segments, shown once anything is kept: the shelf's grid of tiles, each
named with its chat at the foot, opening the card or file with *Kept from <chat> · date* and a
two-tap *Remove from Kept*; a kept picture opens in the `Lightbox` on a tap, to pinch-zoom. **Keep** (pin icon) sits in the artifact label bar after Source, teal when on
(`.art-label-kept`), and a kept tile wears a teal-edged *Kept* chip with a pin top-left. **Sub agents** lists the chat's child sessions in one list with no headings or footnote
(owner 2026-12-24), the working ones first, each row's chip saying *Working* (amber), *Done*
(green) or *Failed* (rose), each opening its own chat; any other chats this one asked or was
asked by follow under their own heading with the ↗/↙ legend. **Tasks** (`agent/ChatTasks.tsx`,
`.ct-*`; WIDGETS_PLAN §7, owner's pick A of `docs/mocks/widgets/tasks-tab.html`, 2026-12-27) is
everything the chat runs on its own, its tab count the watches plus the future tasks. Uppercase
group headers with a count pill (`.ct-hdr`, the mock's caps, unlike Settings' sentence case):
**Watching**, one card per watch (`.ct-wa`; Rows A of `docs/mocks/widgets/watch-layouts.html`, the
owner's pick 2026-12-27, since the in-chat receipt "reads clearest"): a dot and the widget's **title**
(*Where's the ISS*, never the slug), a cadence pill (*Every 5 min*, gray *Paused*), the condition it
watches (its `push_when` words), the newest news (*Checked 9:20 AM · nothing pushed yet*, amber
*Pushed 9:12 AM: …*, rose *Failing: … · last good 8:40 AM*, *Paused at 9:05 AM*), a labeled bar of its
time (*Started 8:35 AM* … *1h 15m left*), and **Pause**/**Resume** and **Stop** side by side, Stop
taking a second tap. Dot, pill, news and bar share one tone: green running, amber once it pushed
today, rose failing, gray paused or asking. **One "pushed" rule** holds for these rows, the floating
watch button and the chats list's pill: amber only for a push on the owner's day, in the owner's zone
(the box serves it as `pushed_today`, computed by `api/widgets.py` `pushed_on`). An older push still
shows in the news line, with its day (*Pushed Dec 26, 9:12 PM: …*), in the normal tone: it is news,
not a warning. A tap on the card (not its buttons; the title is the keyboard
path) opens the chat at the receipt card of the turn that set the watch (`agent/watchJump.ts`, which
waits for the receipt's `data-watch` to draw, scrolls it to the middle and lights it as a jumped-to
message is). **Upcoming**, the chat's future tasks on their day blocks with the same tap-twice
Cancel; **Widgets** (*2 of 5*), titled **Widgets not watched** while any watch shows, lists only the
widgets no watch runs, so a watched one shows once, each a 64-wide thumbnail, *Data as of …* and
**↻ Run**, the row opening the card's controls sheet. The footnote starts *Tap a watch to jump to where
you set it up in the chat.* when a watch shows. The Tasks page gets a green **Watching N** chip whose
filter draws the same cards, each with *in <chat>*, and the same jump. The launcher's **Widgets** tile opens Library B
(`widget_library_save` section below; it was a row on Tasks until the owner gave it its own door,
2026-12-29); the chat's tab has no add, since Dave adds. A chat not yet saved shows a
one-line empty state in Settings.

**Artifacts panel** (`agent/ArtifactsPanel`, `.art-*`). Per conversation: it is
folded from the open chat's own transcript (`agent/artifacts.ts`), so it can't
disagree with it and needs no store. It lists, newest first and each thing once:
jerv's stills (`generated_image` — renders, edits, canvases, rendered pages, grabbed
frames — and `image_set` crops), music (`generated_music`), research reports
(`deep_research_report`), Markdown documents (`markdown_document`, one tile per title, so a
revision replaces the version before it), video analyses (`video_analysis`, which absorbs the upload
it analyzed), every file the owner attached, and every file jerv kept from the web with
`save_file` (`saved_file`, keyed `att:<id>` like an upload but captioned *saved from the web*,
without the owner's mark), every PDF jerv made with `make_pdf` (`pdf_document`, keyed `att:<id>`
too, captioned *made in this chat*), and each widget once (`widget_card`, keyed `widget:<id>`, tagged
*widget*; owner 2026-12-27: *"the latest output of a widget should also maybe be shown as an
artifact"*): its tile is the widget's newest picture, read through the card store from
`chat_widgets.last_image_id`, so every run replaces it rather than adding a tile, and opening it
shows the widget card with its refresh. A widget's picture is never a chat attachment, so it can't
become one of a widget's `files`, and it can't be kept past its chat. Everything sits on **one shelf in the chat's order** — newest first, read row by row —
so a track made between two pictures sits between them (⟲ owner, 2026-12-15: *"mix the
… types together always in chronological order. So you can make a square for the MP3"*;
it was sections, images first, which put a chat's music at the bottom). Pictures sit in
**justified rows**: each tile grows in proportion to its shape (`flex-grow` = width ÷
height, from the payload's size, or learned when an upload's picture loads), so a row
shares one height and every picture keeps its own aspect ratio, whole and never cropped.
A **video is a picture too** (⟲ owner, 2026-12-15: *"videos in artifacts need to have
thumbnails"*): its tile is a still from it in its own shape, under a centered play badge,
its title on one line over a bottom scrim and its length (*0:42*, *1:02:09*) top-right. The still is a rendered video's poster
(`generated_video`, shaped by the payload's size), an analysis's first sampled frame, or,
for a bare upload with no served still, the clip itself paused at 0.1 s
(`preload="metadata"`, shape and length learned from its metadata; iOS Safari often loads
no metadata, so there an upload's tile is dark with no length until uploads get a served
poster). A render's card is stored when it starts, so a tile whose payload isn't *ready*
with a length asks the video's status, every 5 s while it renders, and shows the glyph
card until the poster exists; a still that won't load falls
back to the card. Anything else is a **square card** with a type-tinted glyph (violet
audio, amber video, green report, rose document, steel crop set, neutral file), its title on up to three
lines and its kind beneath. **What the owner sent reads as theirs** (⟲ owner, 2026-12-15:
*"with a different border or with a little tag that says it was mine … Pictures, audio
video etc"*, then *"a little emoji of a generic person … less horizontal space"*, option B):
every upload, of any kind, and the analysis that absorbs an uploaded clip, wears a 2px
steel edge (the Full Brain hue) and a 20px steel dot holding a solid person
(`PersonSolidIcon`, dark ink), top-left on a picture or video (clear of a caption at the
bottom edge and a length top-right) and top-right on a glyph card (clear of its glyph).
An **audio card draws its sound's waveform** (⟲ owner, 2026-12-15: *"a waveform … of the
actual audio"*): 48 violet bars under a two-line title, each the loudest sample in its
slice, scaled so the loudest is full height. Nothing on the box stores peaks, so the
browser fetches and decodes each upload or track once per page life (`agent/waveform.ts`):
only once its tile scrolls on screen, one at a time, at a low offline sample rate so the kept
buffer is small, and a fetch that fails or stalls past 20 s is dropped (never decoded) and
retried on the next look. A file over 10 MB (an upload's checked before the fetch) or one it can't
decode keeps the plain card. A rendered
page or canvas carries a *page* / *canvas* tag, top-left, in the plain scrim. A tap opens or plays the thing where
it stands: a still in the `Lightbox`, which pages through the shelf's other stills in the panel's order (a sideways swipe at fit scale, the side buttons or the arrow keys; no wrap; a `2 / 5` counter at the top; zoomed in, one finger pans instead), and a swipe down or the platform back gesture closes the viewer and nothing beneath it, as on every `Lightbox` (it registers as the topmost back layer while open, owner 2026-12-27). a document in full on its own card, under
labeled **Share** (the phone's share sheet: the `.md` file where the browser shares that kind,
else its text, else a copy), **Download** (`<title>.md`) and **Copy** buttons (⟲ owner,
2026-12-16: *"if that's expanded from the artifacts view, it should have things like share and
download"*); a track, report, crop set or analysis on its own
registry card inside the panel (its back chevron returns to the shelf, and a track
keeps playing as the panel slides away); an uploaded recording in the browser's
player; a **PDF** (made, uploaded or saved; ⟲ owner 2026-12-30: *"We need to allow it, along
with a native In app view"*) in the panel's own viewer, its tile being its first page as the box
drew it, tagged *pdf*; any other file in a new tab, as its chat chip does. The panel mounts on its
first open in a chat, so a shelf nobody looks at fetches no thumbnails.

**Plans** (⟲ owner 2026-12-16: *"Can plans somehow show as artifacts?"*, with its notes and
everything else the plan involves, kept current as it updates; picked *plan tile plus its
work* over a bare tile and a finished-plan Markdown snapshot). Each of the chat's
plans (`plan_card`, keyed `plan:<plan id>`, one tile however often it was written) is a
square card with a teal checklist glyph, its title, and *PLAN · 3/7* (tasks done or skipped
of all, a task with sub-tasks counted as its sub-tasks; a Markdown plan from before tasks
shows *PLAN* alone). It opens on the **live plan card** (the registry's `plan_card`, which
re-reads the plan and polls it while it runs, so its tasks, progress lines and per-task
notes move as it works, with its own controls), and under it **Made for this plan · N**: the
shelf's tiles for what its steps made. A thing belongs to a plan when the turn that made it
wrote that plan past its draft (a step always ticks, notes or narrates its plan; a draft does
no work; a turn that wrote no plan made nothing for one, however long a plan stays open, so a
stopped plan never claims the chat's later pictures), and stays with the first plan whose
step showed it when a later turn, or another plan, shows it again. On the shelf those tiles wear a *plan* tag (*page · plan* on a rendered page) and
say *made for a plan* to a screen reader; inside the plan the tag would only repeat the
heading, so it is dropped. A thing opened from the plan goes back to the plan (*Back to the
plan*); a still pages through the plan's stills, not the shelf's. Keep, Name and the long
press work on a plan like any tile.

**Names, notes, Finals and Sources** (⟲ owner 2026-12-16: a chat of many renders lost track
of which was the keeper; settled in a three-way round, chosen **C, "label where you look"**,
binding mock `docs/mocks/artifact-labels/c-in-viewer.html`, rivals A "tile menu + label
sheet" and B "edit mode" retained in `docs/mocks/artifact-labels/README.md`; ⟲ owner
2026-12-17: the one keeper star split into **Final** and **Source**, since a finished music
video, its song and its pictures were all "keepers"). Any artifact can carry a **name**, a
free-text **note** and a **mark**: **Final** (the finished piece) or **Source** (an approved
part a final was built from, linked to that final); unmarked is a draft. Labels are stored per
chat on the box (`/api/sessions/{id}/artifact-labels`, keyed by the shelf's own artifact key)
and shared with jerv, which sets them too (`name_artifact`, and is told to mark finished work
and its parts) and searches them (`find_artifacts`); the shelf re-reads them whenever a turn
settles, so a name jerv gives shows up here. The shelf draws **no controls on its tiles**, but
a **long press** (or right-click) on one opens a sheet titled with its name holding the label
bar and Open (⟲ owner 2026-12-16: "long press of an artifact should pull up a menu"; a file
that opens in a new tab has no Open row), then **Download** (⟲ owner 2026-12-23: "long press
on asset should let me have a download link"): the file (named by its label unless the box
names it, as it does a render and an upload), the original for a render, the text for a document or report, and no row for what is no one file (a plan,
a narration, a crop set, a stream). A named picture shows its name over a scrim at its
foot (a video's or card's name replaces its title). A final wears a 20px **amber star** with
dark ink, and a source a 20px **violet ◆** badge with white ink, in the same place: top-right
on a picture, under the length on a video and at the foot of a glyph card (whose top-right
holds the person mark). Above the shelf sit a **search field** (every word must be in the
title, name or note) and two chips, **★ Finals** (amber tint when on) and **◆ Sources**
(violet tint), each toggling on its own: both on shows the finals and the sources together
(⟲ owner 2026-12-17: "I should be able to show finals and sources at the same time"). An open final (a track, video, report or document) lists its
sources under **Built from · N**, a tile grid like a plan's *Made for this plan* (a source
opened there goes **Back** to the final). A picture opens in the viewer, which has no room for
a grid, so a final's label bar there (and in the long-press sheet) carries a **Built from · N**
pill that opens it on the panel, sources under its card. Labels are
set **where the thing is looked at** (`ArtifactLabelBar`, `.art-label`): in the `Lightbox`
footer (the viewer takes a `footer` render prop), and in a box under the panel bar when a
track, report or document is open. It shows the name (or the prompt, muted) and the note, a
**Final** pill with an outline star (amber, the star filled, when on), a **Source** pill with
an outline diamond (violet, filled, when on), each one tap and each turning the other off, and
**Name** / **Edit** with a pencil, which opens
the two fields in place (no sheet stacked over the viewer; typing never pages or closes it).
A source shows a **Source for** picker of the chat's finals ("No final yet" first); with one
final in the chat, tapping Source links it there at once, and with none it says to mark the
finished piece Final. A chat not yet saved has no labels and shows none of this.

**Inline approval card — the question card (owner's pick A, 2026-12-23 — binding mock
`docs/mocks/approval-cards/a-question-card.html`; rivals B "picture first" and C "one row" in
`docs/mocks/approval-cards/README.md`).** ⟲ It was a tree of ✓/✕ leaves with a double-tap
*Enact* (`docs/mocks/inline-approvals/d-one-tree.html`, now the record); a cast's foot carried
*Just once* and *This chat* beside a tally, and the owner couldn't tell what he had pressed. A
Proposal staged mid-conversation is acted on **in the transcript** as one card
(`agent/InlineProposal`, `.fb-inline-prop`) in the past-chats ask's shape, so every approval
in the app reads alike:

- **Head:** an amber icon tile for the kind (cast, mic, monitor, cube, trash, …), the title
  asked as a question (*Play YouTube on Parents?*) and an amber *Needs your OK* chip. The card
  wears an amber-tinted border while it waits.
- **Body:** the thing itself. A one-leaf card shows its leaf whole with no tick: a cast's
  16:9 frame, what it is and what it plays, an off TV's *this turns it on* in `--warn-text`; a
  JControl click on its screenshot with the point ringed (`ClickSpot`, `.ip-click`); a rule's
  whole text. A leaf label that only repeats the question is not drawn again. A many-leaf card
  lists its leaves in one bordered list, each with a 26px tick in a 44px hit area: ticked is
  green (amber once corrected in place, which files a `human` correction), an unticked one
  shows *Why not? Jerv learns from this.* with a reason box, and one waiting on an unticked
  prerequisite reads *Waits on one you unticked* (held, fail-closed).
- **One green yes, one tap** (`.ip-yes`, dark ink on `--ok` in both themes): *Cast to Parents*,
  *Allow for 1 hour*, *Do it*, *Remove it*, *Approve 3*. There is no arming tap any more.
- **The shared pick-one bar** (`.seg-row`, the Reasoning row) under it for how long a yes
  lasts: a cast's *Next time* is **Ask me again · Don't ask in this chat**; a camera's *For how
  long* is **15 min · 1 hour · 4 hours · This chat**, an hour picked; JControl's *Next time* is
  **Ask again · 5 min · 30 min · This chat**, and a grant picked adds the line on what Jerv may
  then do unasked. The grant lands before the enact; one that fails runs nothing.
- **A plain no** (`.ip-nope`, `--danger-text`, bordered): *Don't cast*, *Don't allow*, *Keep
  it*, *Decline all*.
- **The receipt** an answered card folds to (`.fb-inline-prop.done`): a tinted mark, the title,
  and one line under it. **Approved** (green ✓): *You said yes · Jerv was told* (a many-leaf
  card *2 of 3 done*). **Declined** (✕ on `--surface`): *You said no · Jerv was told*.
  **Failed** (rose ⚠, rose border): *Didn't work: <title>* over the executor's reason (*The
  TV's YouTube app didn't take it. Nothing ran.*) with **Try again**, which asks once more. A
  card reopened after it settled reads *You said yes* or *You said no*. While a reply streams,
  the yes and no are disabled; an outcome that couldn't be sent says *Jerv hears this after
  the current reply*.

The enact still **returns a single server-authored outcome to the assistant** as a data-framed
turn, but that turn draws **no owner bubble**, live or on reopen: the receipt is the record
(ASSISTANT.md "Acting on a Proposal inline"). Every kind a chat stages renders inline
(`INLINE_KINDS`: correction, knowledge, appointment, merge, egress, the one-leaf library-video
and research-report removals, minecraft, jcontrol, cast, camera-talk, and owner-prefs) —
**except `intake-link` (a bespoke mint editor that shows its secret once), which keeps the
navigational *Review proposal* chip**. The chip opens the proposal's `ProposalTree` in a
**sheet** over the chat (`ProposalSheet`, `.proposal-sheet`; back chevron, the back gesture and
a right swipe close it). A session-less proposal (an intake submission) is reviewed on the
Intake links screen, as it already was.

As an **enhancement only** (never the sole path — the gesture rule above binds), a
**horizontal swipe on the omnibox / text-entry box** is a shortcut, following the
natural drawer convention — **the panel slides in from its own side to cover the
screen, in the direction your finger moves:**

- **Swipe right → Sessions** (the left panel shuttles in from the **left** edge to
  cover the screen).
- **Swipe left → Artifacts** (the right panel shuttles in from the **right** edge).

Rules:

- **No edge chrome on the main screen** — there are no handles, tabs, or peek
  affordances flanking the composer. The conversation surface stays clean; the
  gesture is discovered, and the **card-launcher tiles** (under a SYSTEM/ASSISTANT
  group) are the canonical, always-visible tappable way to both pages.
- The gesture is anchored to the **composer**, not to transcript bubbles, so it
  never competes with message content; the recognizer favors the dominant axis, so
  it never fights the vertical nav-tree gestures (up → launcher, down → climb).
  Horizontal is available precisely because modes switch by *tap*, not swipe.
- Sessions and Artifacts open as **standard full-screen cards** (own top bar + back
  chevron, which satisfies the required visible tappable exit; the back gesture climbs
  too). They take the **whole screen height**, over the top bar and the omnibox
  (`.panel.dock`, owner 2026-12-23), so **no swipe closes them** — only back or the
  chevron: the swipe that opened one is under it. The slide is disabled under reduced
  motion. The proposal sheet keeps the in-shell panel and its right-swipe close.
- **Full-Brain-only:** Entry/Research composers do not carry these shortcuts (Entry
  keeps its transcript-item action rail).

Reference mocks: `docs/mocks/assistant-lateral-swipe.html` (the gesture, no edge
chrome), `docs/mocks/assistant-sessions-view.html` (the Sessions page + start-
session read-scope picker), `docs/mocks/assistant-proposals-view.html` (the
tree-structured proposal view with whole/subtree/leaf approval and dependency
holds, which the proposal sheet still draws).

**Chats picker — segmented buckets + compact rows (settled in a three-way density
review; chosen **C — segmented micro rows** over A "expandable list" and B "swatch
tiles"; reference mocks `docs/mocks/session-picker/{a-expandable-list,b-swatch-tiles,
c-segmented-micro}.html`).** The tall chat cards (title + multi-line preview + a
footer chip row) didn't scale, so the picker is now:

- A **`Today · Older · Archived` segmented control** (the shared `.seg-row`/`.seg-on`,
  steel `--mode`) with a per-segment **count pill**, showing **one bucket at a time**
  so the list stays short. **Older** folds yesterday and everything before it (off
  `last_active_at`); **Archived** replaces the old "Show N archived" disclosure as its
  own segment. Until the owner taps a segment, the picker **follows the data** — it
  shows the first non-empty bucket, so it never lands on an empty Today while chats
  load into Older/Archived. A **Favorites** segment leads the bar (a filled star and its
  count, not a word, so four segments fit 390px): it lists the starred live chats, which
  stay in Today or Older too with a small violet star before their turn count. An archived
  favorite is only under Archived. Favorites is never where the picker opens on its own
  (owner, 2027-01-02).
- **Micro rows (~44px)** packed into one bordered card with hairline separators: a
  **scope-tinted dot** (the domain color it reads — green when this is the open chat,
  its `reads <scope>` label on the dot's `title`), the **title** (ellipsized), then
  **turns / a staged badge**, and a trailing chevron. **The preview and the visible
  scope chip are dropped** for density — the dot carries scope at a glance.
- The segments and the search field (shown once chats pass the `SEARCH_THRESHOLD`) pin in
  a non-scrolling header, and **＋ New chat** pins in a non-scrolling foot (`.panel-foot`,
  clear of the home indicator) in thumb reach (owner, 2026-12-24); only the row list
  between them scrolls. Search filters the rows and the count pills together.
- The **swipe-left rail** keeps the home-note paradigm but now carries **five**
  actions — **rename · share · scope · archive · delete** (`rail-5`, 48px each, scaled by
  the text size; the row opens by the rail's own scaled width, not the note rail's fixed
  `RAIL_WIDTH`, so no gap shows beside it). **Re-scope moved onto the rail** (its own sliders
  glyph) since the tappable scope chip left the row; rename still edits inline, delete still
  arms a tap-again confirm. **Share** (chain link, steel; owner chose B in
  `docs/mocks/chat-share/`) sits between rename and scope so its steel never touches
  archive's, opens the share sheet, and a shared chat shows the link glyph before its turn
  count. **Favorite** (a star, violet) leads the rail as its sixth action (`rail-6`), turning to
  **unfavorite** on a starred chat; a long press on the open chat's name in the top bar stars
  or unstars it too, and the name wears a filled star while it is a favorite (the tap that
  ends the press does not open the list). C won for the most aggressive vertical density with the
  bucketing the owner asked for; A (tap-to-unfold preview) and B (two-line swatch
  tiles + filter chips) are retained as the record.

**Live-turn activity glyph on the row (in-place addition; chip-state exemption — owner
chose the *stateful mini-glyph* over a pulsing dot and a spinner ring; reference mock
`docs/mocks/session-active-turn-glyph.html`).** A chat with a turn streaming right now
replaces its leading scope dot with an **accent (`--steel`) activity glyph** so an
in-flight thinking/render is visible from the picker even while another chat is open
(the turn is detached from the SSE connection and keyed to its own session — see
`docs/reference/ASSISTANT.md`). The glyph is **stateful**: **three bouncing dots while thinking**
(any non-image activity — reasoning, tools, answering), a **twinkling spark while an
image tool renders** (`generate_image`/`edit_image`). The row's `turns / staged` meta is
replaced by a calm accent **`thinking…` / `rendering…`** word for the duration. The glyph
is **decorative** (`aria-hidden`) — the visible status word carries the state and rides
the row button's accessible name, so a screen reader hears it without a nagging live
region. Honors `prefers-reduced-motion` with a steady glyph. At most one chat shows it at
a time (a single turn is in flight — `busy` gates sends).

### The message menu (owner, 2026-12-24 — binding mock: `docs/mocks/message-menu/`)

A long-press on a message (a right-click on a desktop) opens a menu under it
(`agent/MessageMenu.tsx`). It is the link popover's box (`.md-linkpop`, the short-link design D):
a title line ("You · 2m", "jerv · now"), the message's first two lines in quotes, then **one row**
of equal buttons that never wraps — **Copy**, **Select**, **Quote**, **Edit** (the owner's own
messages only, the steel-filled one) and **Read aloud** (only where read-aloud is on; it reads
**Stop** while that message is speaking, and **Listen** when all five share the row, where "Read
aloud" no longer fits a phone). The box is as wide as the chat column, its caret 40px in from the bubble's
own side, and it opens above the message when the column's foot (above the floating composer)
has no room. Any tap outside it closes it and goes no further (a dim scrim takes it); so do
Escape and the message scrolling out of view. Owner: *"In that menu is just that simple little
thing of copy, quote, edit and reply"* and *"any click outside of that box pop up should hide
it"*.

- **The hold.** 450 ms, canceled by a finger moving 10px (a scroll); a hold on a link, a
  button or a step's disclosure is that control's own. On a touch screen a bubble takes no
  native selection or callout (`(pointer: coarse)`), so the hold is always the menu's; Copy
  copies the whole message. **Select** (owner, 2026-12-25: *"now I have no way to selectedly
  copy something"*) makes that one message selectable again (`[data-selecting]`), with the
  pressed word already chosen, so the phone's own handles and Copy bar take over; its footer
  and quote lines stay out of the selection, and a tap outside the message ends it. A mouse
  still selects text. One listener serves the whole chat
  (`useMessageLongPress`), reading the row from the bubble's `data-msg`.
- **Quote is by reference.** It adds a hook row above the composer's text — the helper files'
  curved stroke, ❝, the message's opening words underlined, "from jerv · 1m", and a × — and the
  send carries it as `refs` (`ChatRequest.refs`: role, words, `seq` when the PWA knows it). The
  box resolves it to the turn (`agent/message_refs.py`), puts the quoted words in front of the
  model, and stores the reference on the owner's turn (`agent_turns.meta`). The sent bubble
  draws it **inside its own top** (owner, 2026-12-25: a hook above the bubble read as hanging
  off jerv's reply): a ruled-off line, steel for a quote and amber for a correction, ❝ or ✎, the
  words underlined and who said them. A tap jumps to the quoted message and flashes it. Under
  the quoted message, on that message's own side (the hook mirrored under the owner's), a
  backlink ("↩ you quoted this · 1m") jumps back; it is left off when the quoting message comes
  right after the one it quotes, and an edited message says "edited · ✎ you corrected this" on
  one line rather than two. Up to four at once.
- **Edit on the latest message edits in place.** The bubble becomes a small editor (steel
  border, Cancel / **Rerun**). Rerun answers the new words in place of that exchange, which
  the box replaces once the new answer is saved (`ASSISTANT.md` "Quotes and edits"); jerv is
  told which tool calls the withdrawn answer already made, so a note it saved is updated, not
  saved twice. The bubble then says **edited**; words that could not go come down to the
  composer. The rows after an edit get a new read-aloud key (`FullBrain.turnKey`), so the new
  answer is spoken from its start. While jerv is still answering, the editor reads "Change while jerv answers" and
  **Send change** goes in as a mid-reply message naming the words it replaces.
- **Edit on an older message corrects it.** Its words come down to the composer with a ✎ hook
  ("correcting your message · 5m"); the send rides as a `fix` reference, and the bubble keeps the
  ✎ line inside its top. In a note's thread or a helper's chat every Edit is a correction; a Coder
  chat offers neither Quote nor Edit.

### Chat reminders strip (owner's pick C, 2026-12-19 — binding mock: `docs/mocks/reminder-strip/mock.html`, column C)

A reminder jerv sets (`reminder` tool, `agent/remindertools.py`) belongs to the chat, not to
the message that set it, so while a chat has any reminder whose turn has not run, a strip
(`agent/ReminderStrip.tsx`, `.rem-strip`) is pinned at the top of the conversation, under
the title, and stays there as the transcript scrolls. It has two states only (owner
2026-12-21: "only have these two states on the timers"): tucked into its bell (below) or out
in full. Out, its head shows the soonest one: an amber clock, its words and local time, a thin
amber timeline of every reminder the chat holds (below), and the countdown in mono: `m:ss` inside ten minutes, then
*39 min*, *2 h 5 min*, *3 days*. Once its time passes the countdown reads **Going off** and
the bell rocks (still under `prefers-reduced-motion`) until jerv's follow-up turn starts and
the strip lets it go. Under the head is every reminder the chat holds, soonest first, each
with a mono time-left chip (*1:58*, *39m*, *1h 51m*; amber on the next one, read aloud as
*in 39 min*) and a **pencil**, a 44px target, over a muted
*N set in this chat* foot that a failed action replaces with what went wrong. The strip
re-reads its list when a turn starts or ends, the moment a `reminder` call in the live turn
lands (owner 2026-12-22: four set mid-reply only appeared once it ended), when the tab comes back, and a few seconds
after the soonest one is due; it renders nothing in a chat with no reminders.
Routes: `GET /api/sessions/{id}/reminders`, `POST …/reminders/{rid}/snooze`,
`PATCH …/reminders/{rid}`, `DELETE …/reminders/{rid}`, on the chat's own artifact scope like
its labels.

**A clock, not a bell** (owner's pick A of `docs/mocks/timer-icon/mock.html`, 2026-12-21: "the
timer is actually use an alarm icon … swap out everywhere"). Every timer mark, the tucked
button, the strip's head and rows, the Timer chip and the went-off divider, is `ClockIcon`;
the bell read as an app notification. The prose below still says "bell" for the tucked button.

**A repeating reminder** (owner 2026-12-21: "a repeat timer like if I want one every hour").
Only its next occurrence is ever listed; its row adds a muted second line, a repeat glyph and
*every 1 h · 3 of 8* (`repeatLine`, from `every_minutes`, `repeat_index` and `repeat_count` on
the list route), and its sheet's stop reads *Stop all N left*, since canceling the open
occurrence ends the series. The pencil moves that one occurrence; the rest keep the cadence.

**One timeline, and the pencil changes the time** (owner's pick B of
`docs/mocks/timer-bars/mock.html`, 2026-12-21: "I think the timer bars need to be worked … they
feel like maybe they should be scaled"). The head's track (`.rem-tl`) runs from now, a short mark at its left end, to when the last
listed reminder goes off, so every reminder is on one scale and dots slide left as their time
nears: each reminder is a dot where it goes off (the next one amber and drawn on top, the rest
muted). The next one's local time sits under its dot, and the last one's too when the two are
at least a third of the track apart, so labels never print over each other. The track starts at now,
not at the earliest set time, so one reminder set days ago can't squeeze the near ones together.
The rows' own bars, each counted from
its own set time, are gone: two waits of different lengths read alike on them (they had
replaced the 2026-12-20 per-row bars, owner: "all timers to kind of show like that top timer").
The pencil opens the **Change reminder** sheet
(`agent/ReminderEditSheet.tsx`): the words, **+5 min / +15 min / +1 hour** nudges (from the
reminder's time, or from now once due), a *Go off at* date-time field and Save; a past time
is refused in the sheet and a failed save keeps it open with the reason. **Stopping is in the
sheet, not on the row** (owner's pick A of `mocks/reminder-stop/`, 2026-12-23, after one stray tap
on the row's old ✕ lost a reminder): a quiet danger-text *Stop this reminder* (or *Stop all N
left*) at the sheet's left asks again in a red-edged box, *Stop it? It won't go off, and jerv
won't get its turn.* (or *Stop all N still to come?*), with *Keep it* and *Stop it*; a failed
stop says so in the sheet. **jerv hears about it** (owner 2026-12-23: "Add a line to the chat … that says it was
modified or deleted, and then start a turn for jerv that tells him what happened"): a move or
stop from the strip queues a short turn in that chat (`ReminderRunner.owner_changed`), run once
the chat is free, under an amber divider like *Reminder went off*: *You moved a reminder · to
4:54 PM · Check the oven*, *You stopped a reminder · …*, or *You stopped a repeating reminder ·
8 left · …* (`ReminderChangedDivider`, marker `{"reminder_change", "reminder", "fire_at",
"left"}`). Changes made while a turn runs wait and go as one turn (*· and 1 more*). Its answer
never pings the phone. The queue is in memory: a box restart in those seconds loses the turn,
not the change. Moving a reminder
pings the phone again at the new time, and its dot moves on the timeline. Route: `PATCH …/reminders/{rid}` with an
offset-carrying `fire_at` (`ReminderRepo.reschedule`); the older `…/snooze` stays.

**Tucked away** (owner 2026-12-20, binding mock `docs/mocks/timer-indicator/strip-collapse.html`).
A rightward swipe on the strip (mostly sideways, past a third of its width; less springs back,
and the click a drag ends in is swallowed), a tap on its head, or the list's **Tuck away**
link folds it into one 46px bell floating at the conversation's top right, so the strip's row goes back
to the transcript. A ring around the bell shows the chat's reminders and a badge counts them (owner
2026-12-22: "like the timeline view when expanded … little gaps in the timer border"; then "the
bright color versus a gray color should indicate what the current progress is to that first
time", binding mock `docs/mocks/timer-bars/ring-progress.html`). It runs clockwise from 12
o'clock, when the reminders still to come were set, to the last of them, which closes the circle
there, with a notch where each goes off. Time gone by is amber and time still to come gray, so
the amber creeps round and meets the next notch as that reminder goes off; that notch then goes
and the amber carries on toward the next. Bunched reminders are pushed apart (up to 30°, less
when there are many) so each arc stays visible, keeping their order but not their exact spacing;
the amber is scaled into the first arc so it still meets that notch on time (`ringStops`). A lone
reminder is one notch at 12 with the amber filling toward it; when the last comes due the ring is full, the
bell glows and rocks, and a label beside it names that reminder. A tap brings the strip back.
Tucked is the default (owner 2026-12-21: "default to collapsed unless expanded by me"): a chat
shows the bell until the owner expands its strip, and that choice is kept per chat on the
device (`localStorage`). Tucking or expanding scrolls the transcript by the row it gains or
loses, so what was on screen stays where it was.

**Reminder went off divider.** The turn a reminder starts carries
`{"reminder": words, "fire_at": iso}` in the turn's `continuation` slot (where a plan step
keeps `{"step", "of"}`), live and stored, so the chat draws an amber hairline above it,
*Reminder went off · 1:00 PM · Hourly update*, the twin of *Continuing plan · step n of m*.

**Watch talk divider and the Watch chat's mark.** The first thing said in each talk on the watch
carries `{"talk_began": iso}` in its `continuation` slot (written with the turn, the watch route
setting `ChatRequest._user_marker`), drawn as a steel hairline above it, *Talk on the watch · 10:00 AM*, with
a small watch glyph. The day's Watch chat (`jerv_light`, "Watch - Dec 24, 2026") is listed under
Research with a steel watch glyph in the scope dot's lane, green while it is the open chat.

**Future task ran divider.** The turn a future task starts carries
`{"future_task": title, "fire_at": iso}` the same way (two of a chat's merged into one turn join
their titles with " · "), and the chat draws *Future task ran · 9:00 AM · Check the renewal* in
the reminder divider's amber hairline and clock (`FutureTaskDivider`, `.fb-future-task-ran`).
F3 of `../plans/FUTURE_TASKS_PLAN.md` may give it its own mark.

**Timer chip** (owner's pick A, 2026-12-20, binding mock `docs/mocks/timer-indicator/mock.html`,
column A). Outside the chat that holds them, timers show as an amber chip
(`agent/TimerChip.tsx`, `.timer-chip`): a bell, the soonest one's countdown in mono (the
strip's format), and `·N` when the chat holds more than one. It shows on a Chats row, in the turn
count's place, and nowhere else: it had also stood in the top bar for another chat's timers,
which read as the open chat's own (owner 2026-12-21: "In a different channel, I don't want it
to show at the top"), so the bar shows no timers and the open chat's are on its strip. The counts ride the session list (`reminder_count`, `next_reminder_at`
on `GET /api/sessions`, counts and times only, never the words), which re-reads when any run
starts or ends and after a move or cancel on the strip.

## JHealth (was Food & weight) — the Today page (owner's pick "B with A", 2026-12-26 — binding mocks: `docs/mocks/food-tracker/log-b-today.html` for Today and the weight sheet, `docs/mocks/food-tracker/log-a-camera-first.html` frames 2 and 3 for the estimate and fix-a-line sheets; plan `docs/plans/FOOD_TRACKER_PLAN.md`)

A launcher card (**JHealth**; the owner renamed *Food & weight* on 2026-12-27, and the home-screen
shortcut, the tabs' group name and the job label say JHealth too) that opens on one local day. It brings its own top bar
(`screens/FoodScreen.tsx`): the back chevron carries the day as its title (*Today*, *Yesterday*,
else *Wed, Dec 23*), and previous/next chevrons step the day (next is disabled on today), beside
the house vitals readout. Below it, in order (since "Today, direction A", owner's pick 2026-12-27,
binding mock `docs/mocks/food-tracker/today/dir-a.html`):
the **energy** hero (`food/EnergyCard.tsx`, redrawn as two bars on the owner's pick of 2026-12-27,
binding mock `docs/mocks/food-tracker/energy-today/index.html` A into B): *Energy today* (*Energy
that day* looking back) with *Health Connect · live* (*complete*) on the right. Under it the
headline: the difference at 32px/650, in `--ok-text` when burned leads and `--warn-text` when eaten
does, then *more burned than eaten so far* (*that day*), or *Even* within 50 kcal, *burned,
nothing eaten yet* on an empty morning, or the kcal eaten with no burn sent. Then two 14px bars
on one shared scale, burned (`--green`) over eaten (`--amber`), each on a `--surface-2` track with
the owner's own last-7-days range at this hour shaded behind it (the bar's color at 20%), a
`--text` tick at its average and a soft glow (0.55, 0.28 in light); eaten is one block per meal
with a 1px gap. Above each bar its figure and its usual line (*usual by 11:17a **274***, *N-day
avg* looking back, *usually nothing yet*, *no week to compare yet*, *not sent from Health
Connect*). Under the bars a bracket spans the longer bar's overhang with *burned 330 more* (*ate
… more*). The card has no footer (owner, 2026-12-27: *"doesn't need that bottom gray line"*): the
legend is gone and the day's protein is in the sheet. The whole card is one tap target and opens **Energy today**
(`food/EnergyDay.tsx`), a sheet with the same headline and figures over a since-midnight chart:
12a/6a/noon/6p/12a on dashed hairlines, eaten as an `--amber` step at each meal (a dot per meal),
burned as a straight `--green` climb to its running total, both 2.6px over a blurred copy, the
gap between them tinted by whichever leads, and a range bar and tick on the midnight edge for
where the owner's days usually end. On a live day the chart ends at the box's read (`typical_at`),
with a *now* line carrying ticks at the usual by then and burned's usual rest of the day dashed to
the edge. Its
key says burned is drawn as a steady climb because Health Connect sends one running total, and
that the usual burn by now is past days' totals scaled to the hour. The
difference is the day's own arithmetic, never a deficit to act on: no goal or target appears.
Then **Last night** (below), **weight** as a slim row (`food/WeightRow.tsx`: *Weight · 11:13a*,
the weigh-in at 20px, *7-day avg 255.8 · level* or *· +0.3* on the right. A day without a
weigh-in shows the newest one before it, in `--text-2`, with its age: *Weight · yesterday*, *· 3 days
ago*, *· 2 weeks ago*, or on a past day *· the day before*, *· 3 days before*. *not weighed yet* at
55% opacity is only for no weigh-in at all; the row opens the weight sheet), and **Meals** in one card (`food/MealsCard.tsx`):
*N entries · N estimating · N not estimated · N to review · N kcal* on the right; a strip of the
waking day (6a, noon, 6p, mid) with a `--amber` dot per counted meal sized by its kcal and, on
today, the day gone in `--text-3` up to a now dot; then one heading per slot, newest first, its meals
newest first too, as the Log tab (*BREAKFAST* micro caps, the time range, and the slot's total only when it holds more
than one), each meal a 44px-tall row: its time, a 44px thumb only when it has a photo, the first
three lines' names, and a second line that is always the protein, with a `--steel-text` pencil
*fixed* when the owner corrected a line and a `--warn-text` ★ when it was logged from a
favorite; the kcal on the right. A meal still being estimated shows a pulsing bar and
*Estimating…*; one not yet approved reads *Needs review · tap to approve* in `--warn-text`. A held
press makes a logged meal a favorite, as does *Make a favorite* in its sheet. An empty day
reads *Nothing logged yet. Tap Add below.* (*Nothing was logged this day.*). The composer's
**Camera** (below), and the `/food/camera` shortcut, open JBrain's own full-screen viewfinder (`components/PhotoCamera.tsx`): the picture edge to edge and always dark, X and a
**Phone camera** pill across the top, the lens's zoom stops (from 1× or its widest, among 0.5, 1,
2, 5, 10, where the browser lets a page zoom) over a 76px shutter, and Flip beside it. On Food
(`review`) the shutter freezes the frame as a still over the paused lens, at once, the frame's own
canvas with its JPEG made behind it (FOOD_TRACKER_PLAN.md "The shot without the waits"): the zoom stops, Phone
camera and Flip give way to an 84px white **Use photo** check (`photo-camera-accept`, black
`CheckIcon` 40, a 6px translucent ring, centered where the shutter was) with a 48px dark-glass
**Retake** pill (`RefreshIcon`) to its left, above the safe area like the shutter. The check
drops the shot into the composer; Retake, or Back, returns to the live picture on the same open
lens (owner, 2026-12-28: *"take the picture and then show me the still, and then I hit a check
mark to approve it"*). The still is its own back layer with its own history entry, so Back
spends that entry and never the camera's; the check takes focus; the still is never mirrored
(the picture as kept, even from the front lens); a lens failing under it shows its *Couldn't
open the camera* only after Retake; and the shutter waits for the lens to play again. Choose from phone skips the still, the picker being its own review, and
the Panel's Take photo sends at the shutter as before. The system
camera through `<input capture="environment">` opened Android's camera in its photo-for-an-app
mode, a 4:3 box between black bars no page can restyle (owner, 2026-12-27), so it is now only the
**Phone camera** hand-off and the fallback where the page can't open a camera. Send to Panel's
**Take photo** opens the same viewfinder. On Food the slot left of the shutter, where a phone
camera keeps its gallery, is **Choose from phone** (`ImageIcon` in a 48px `photo-camera-btn`; also
a pill under *Use the phone camera* when the lens fails): an `<input accept="image/*">` with no
`capture`, so Android opens its photo picker, handed off like the phone's camera. Photo still opens
the camera in one tap, and the shortcut's `/food/camera` still lands on it; the shot, or the
pictures picked, then wait in the composer (*Log a meal*, below) rather than being counted. A chosen picture's meal
is at its taken time (EXIF DateTimeOriginal with OffsetTimeOriginal, read on the phone by
`food/photoTime.ts`, else the file's date, never later than now), and Today moves to that day;
one taken more than 3 days ago is logged now, and its hint reads *Photo taken Dec 19, logged now ·
**Use that time*** (a `--steel-text` text button that moves it). Where the page can't open a
camera, the composer's Camera hands straight off to the phone's.
The review sheet carries an **Eaten** line under the words (*Eaten Yesterday 8:10 AM* in
`--text-2`, *Change* in `--steel-text`, 44px tall): a tap opens a `datetime-local` with Cancel and
Save (`PUT /meals/{id}/time`). Under it, for a chosen picture only, a `food-hint` says where the
time came from (*From when the photo was taken.*, *From the picture's file date. Check it's
right.*, or *The picture had no time on it. Set when you ate it.*).

- **No goal or target appears anywhere** — no goal line, goal ring or "remaining" figure; the
  energy ring's only yardstick is the owner's own week. The owner set none (plan §8).
- **Three tabs** (F4; binding mocks `docs/mocks/food-tracker/health-tabs/`, direction A with C's
  Trends cursor): *Today / Trends / Log* as the house segmented control under the top bar, not a
  bottom nav. The tab rides the address (`?tab=trends`, `?tab=log`; Today has none), so Back and a
  reload land on it. The title reads the day on Today, else the tab's name; the day chevrons show
  on Today only.
- **The docked bar** (F4, frame 3 of the logging flow, the owner's pick 2026-12-27): a full-width
  glass bar (`--surface` at 80% under a 24px blur, a hairline top) with three labeled columns,
  **Weight**, **Favorites** and **Add** (`PlusIcon`), the last the primary (steel-text label over
  a steel-tint 52×34 pill) and the one way into a meal: it opens the composer, whose Camera takes
  the pictures. The dock's **Photo** went on 2026-12-29 (owner: *"get rid of the camera button
  ... that way I can actually type what I want easier"*), and **Type** became Add. Landing from
  the Food shortcut where the phone's camera needs a tap, Add pulses (`food-fab-cue`). It keeps 24px clear of the gesture handle; the
  list fades into `--bg` behind it and is padded so the last entry scrolls clear. It shows on
  Today and Log, not Trends. It replaced F1's camera button and floating Weight pill.
- **Approve before log** (F4): a photo or a typed meal is saved to the box at once but is not
  logged until the owner taps **Approve and log** (*Counting…*, disabled, while the box counts).
  Closing the sheet keeps it on the box as *Needs review*, shown on Today and the Log, and out of
  every total, trend and Jerv read. **Discard** (two-tap) deletes it and its photo. A count that
  failed or found nothing offers **Add a line** and **Log as 0 kcal** (one 0 kcal line named from
  the meal's words), since an approved meal must count something. Its row then says
  *Logged* (below, "Said on the row").
- **The composer, *Log a meal*** (F4's *Type a meal*, one sheet for Photo and Type since
  2026-12-27, opened from the dock's **Add** since 2026-12-29; owner: *"attach the image to the text input … pull up the camera … more than one
  picture"*): a meal-slot chip (from the hour, or the first picture's time; a tap cycles it and
  then sticks), the pictures as a row of square thumbnails (four columns, `--r-input` corners,
  each with a dark disc ✕ in a 44px corner target), the sentence box, then **Camera** and
  **Choose from phone** as 44px pill tools (`--surface-2`, hairline border, their icons) with a
  quiet *2 of 4* on the right (*4 photos is the most* once full, and the tools disabled), the
  favorites as chips while there are no pictures, the hint, and **Count calories**. A shot or a
  picked picture lands here and counts nothing until Count calories, which sends the pictures and
  the words as one meal; a picture alone, or words alone, is enough. Camera opens the viewfinder
  and comes back to the composer with the shot, the words kept; Choose from phone takes several
  at once. With pictures the box's placeholder asks *Say what it is, if it helps* and the hint
  says nothing is counted until it's sent. Closing it unsent drops the draft. Typing a
  favorite's name offers it above the button, starred, *favorite · logs it now*. The meal
  sheet shows every picture: the first large, and with more a strip of 52px thumbnails under it
  (the shown one ringed in `--steel`) whose tap shows that one large.
- **Favorites** (F4): the ★ on a logged meal, or a long press on it (550ms, or Android's own
  long press / a right-click), opens *Make a favorite*: its lines, a Name field prefilled from the
  meal, **Save favorite**. The **Favorites** sheet lists them most used first with a search box;
  a tap logs one now, with no review, and its row says *Logged* with **Undo**, which deletes
  that meal. A meal that is a favorite shows the gold ★ on its row, and its sheet agrees: a
  line with the ★ filled in `--warn-text` in place of *Make a favorite*, reading *From your
  favorite: **Morning coffee*** for a meal logged from it (*From one of your favorites* until
  the list loads) and *Matches your favorite: **Picnic lunch*** for a logged meal whose lines
  match one name for name and kcal for kcal, such as the meal a favorite was made from
  (`favouriteOf`; a meal waiting for review never matches). A held press on it offers nothing
  more than a tap (owner, 2026-12-28).
- **The meal sheet opens on the row's picture** (owner, 2026-12-28: *"The icon should show when I
  expand it into the modal"*): a meal with no photo shows the row's food icon, a 56px tile in its
  category's tint, left of the kcal; one with a photo shows the photo, as the row picks. Each row's ⋯ button opens Rename and Delete
  (two-tap) in place of the mock's swipe, which has no keyboard or screen-reader path.
- **Said on the row, never over the page** (owner, 2026-12-28: *"Food need to find a better way
  for these notifications"*; the foot toast covered the meal it had just logged and the top of
  the docked bar). Nothing on Food floats over content. The meal just logged or changed is lit in
  `--steel-tint` (a `--r-card` box a little wider than the row, faded in over 160ms ease-out, none
  under reduced motion) and carries a chip under it for 6s (`DONE_MS`): a `--ok-text` ✓, the word
  in `--text-2` and, where it can be taken back, **Undo** in `--steel-text` (a 44px target at the
  right, named *Undo log* or *Undo favorite*). Every row wears the same wrapper, so lighting one
  never remounts it (its focus and a press in progress stay). A visually hidden live region,
  always on the card, says *<meal>: Logged*; the 6s stop while the chip has the pointer or focus
  and run on from there; and when the chip goes with focus on it (an Undo press), focus returns
  to the row. The row is scrolled into view (nearest edge, kept clear of the docked bar by its
  `scroll-margin`; a jump under reduced motion), and saying it from the Log moves to Today, where
  the meal is. *Logged* after Approve has no Undo, since no route takes a log back (the meal's
  sheet deletes it); a favorite logged from the bar or the composer says *Logged* · **Undo**
  (deletes the meal); *Make a favorite* says *Saved as a favorite* · **Undo** (deletes the
  favorite, then reads the day and the favorites again) and shows the row's ★ at once from the
  box's answer. A delete says nothing: the row going is the answer,
  and there is no restore to offer. Saving a weigh-in had no notice and has none; its card
  changes in place.
- **Log** (F4): a `PickOne` filter bar *All / Meals / Weight / Review / Sleep* (one at a time, so
  the house pick-one bar, the picked one tinted and `aria-pressed`), then each day newest first
  under a header *Today · 1,840 eaten · 2,480 burned* (burned read-only: the watch is where it is
  corrected), entries newest first. A meal opens on its own day in Today, where its sheet's fixes
  and approval land; a weigh-in opens the weight sheet as *Fix weigh-in* with **Delete weigh-in**
  behind the two-tap arm. **Show older days** reads the next 14 days.
- **A photo is a saved meal at once.** The row and the estimate sheet appear before the upload
  answers (*Saving…*, then *Needs review*); the sheet fills in as the screen polls the meal every 2s, and
  after 2 minutes it stops and offers **Try again**. An upload that fails keeps the photo on the
  phone as *Not saved* with Try again, re-sent under the same `client_id`; deleting a row the box hasn't confirmed (*Saving…* or
  *Not saved*) drops it at once and deletes by `client_id`, a request kept on the phone
  (`jbrain.food.cancelled`) and re-sent on the next visit until the box answers, so an upload
  that lands later is refused (409) rather than returning; a 409 on create drops the row.
  The weight sheet keeps one `client_id` per opening, so a retried Save is one weigh-in.
- **One sheet at a time.** Tapping a line swaps the estimate sheet for the fix sheet rather than
  stacking it as mock A frame 3 draws (Modal system: never nested); closing the fix sheet returns
  to the estimate sheet.
- **Estimate sheet:** title *Lunch · 12:29 PM*, the photo inside the sheet (220px max, cover)
  rather than full-bleed behind it, the kcal with an amber *Needs review* or green *Logged* chip,
  protein/carbs/fat tiles, the note's words, the lines (name, *~130 g*, kcal, chevron), the *Tap a
  line to fix it · about ±30%…* hint, **Approve and log** (or *Make a favorite* once logged), and
  **Discard** / **Delete meal** behind the house two-tap arm (`sheet-action-danger`).
- **Fix a line:** the new kcal shown live by the line's own density, a stepper of 5 g (1 g at or
  under 20 g) with *was ~35 g*, a rename field, *Remember "…" as my usual*, and **Remove line** /
  **Save · meal now N kcal**. Mock A's portion presets (*10 almonds*, *A handful*) wait for
  per-food portion data and are not built.
- **Weight sheet:** prefilled with the last weigh-in (180 lb when there is none), ±0.2 lb or
  ±0.1 kg, a tap on the 64px number turns it into a field, an lb/kg segment that converts the
  number, and *Save weight*. Viewing a past day logs the weigh-in at that day's noon.
- **Trends** (F2, the Trends tab since F4; binding mock `docs/mocks/food-tracker/trends.html`):
  the docked bar is not shown there. Both charts share one time axis, a day per equal slot; a tap
  or drag on either sets a dashed `--steel` cursor across both and a readout above them (*Day ·
  Eaten N · burned N · Weight N lb*, the day's own weigh-in or else its 7-day average), with *Tap
  a chart to read one day* until then. Under a
  1W/1M/6W/3M/1Y segment (6W first): a **Weight** card (the 7-day average as the headline, its
  move across the span with *since <date>* on the right, weigh-ins as `--text-3` dots under the
  average as a `--steel` line ending in a dot), a **Calories** card (the daily average over
  finished days that have an estimate, then `--amber` bars per day with today faded and each
  week's average as a step line; weeks end on today; past 90 days each bar is a week's average
  and the step line goes), and two stat tiles, protein per day and *N of M days logged*. Today
  counts toward no average. Small SVGs (`food/TrendCharts.tsx`), not `InteractiveChart`: that
  is a 300px zoom-and-pan line for one series, and these are dots under a line and bars under
  a step at card height. No goal line. A span with nothing says *No weigh-ins in this span* /
  *No meals estimated in this span*; a failed read says so with Try again.
- **The "Food" home-screen shortcut** (manifest `shortcuts`, `/food/camera`) opens Food & weight
  on Today. A browser opens the file picker only inside a tap and a shortcut launch is not one,
  so Add pulses (a steel ring; a static outline under reduced motion) until it is tapped, and the
  composer it opens doesn't focus the words, so the keyboard leaves Camera in reach; it opens the
  picker directly only when the launch still carries user activation.
- **Calories burned** (F3, from Android Health Connect through the phone app's `health.v1`
  bridge; `food/healthConnect.ts`): the energy hero's burned lane, shown only on a day the box
  holds a figure for. On a phone whose Health Connect has not granted
  it, Today shows a one-time card under Eaten (*Calories burned*, one sentence on what is read and
  where it goes, **Connect Health Connect** in steel tint and *Not now*); *Not now*, or a second
  refusal on Android's screen (Android asks twice), puts it away (`jbrain.food.healthPrompt`); one
  refusal brings it back once on the next visit. While it is away, Trends offers **Connect Health
  Connect** at the bottom, with *If nothing opens, allow it in Health Connect → App permissions →
  JBrain* after a refusal. A day the watch wrote no record for shows no figure (Health Connect would
  fill it with its own resting estimate). The app asks Health Connect for every type it holds;
  with calories allowed and some other type not, Today shows a *More health data* card (one
  sentence: the rest stays on the phone until a feature uses it; **Allow more health data** and
  *Not now*), on the same rules (`jbrain.food.healthMorePrompt`, two refusals), and Trends keeps a
  quiet **Allow more health data** at the bottom with the same hint after a refusal. A plain
  browser shows no card and syncs nothing. Trends' Calories card draws burned as a 2px `--green` line over the bars (weekly
  averages past 90 days; today's running total is left off; a lone day is a dot), with a
  *Burned · Health Connect* legend key and *Burned N kcal · daily avg* under the headline; below
  the stats, a quiet *Clear calories burned* text button behind the two-tap arm. No deficit,
  surplus or net figure appears: the owner set no target.
- **Sleep and heart rate** (F5, from the same bridge's `health.sleep` and `health.heart`): Today
  shows a *Last night* card under the energy hero (*That night* on a past day): the asleep time as
  the headline, a *+26m vs 7-day* chip against the 7 nights before, the longest session's stages as one 10px rounded
  bar (deep `--violet`, light `--violet` at 45%, REM `--teal`, awake `--amber`; Health Connect's
  *sleeping* and *unknown* read as light, *out of bed* and *awake in bed* as awake), a micro key
  with each band's minutes, bed and wake in micro `--text-3` at the bar's two ends, and the
  hairline *Resting heart rate **58 bpm** · 7-day 61* line. Every heart line (the Today card, the day sheet, the night) breaks at a silence of over
  15 minutes (`HEART_GAP_MIN`, the watch off the wrist), with no fill or bridge across it. The card hides until the phone has sent either. Trends gains a **Sleep** card as its
  third row on the shared axis (*Nh MMm asleep · nightly avg*, `--violet` bars, a dashed 8h
  reference line, weekly averages past 90 days; a night is filed under the day it ended, so
  today's bar is last night), the readout reads *Day · Slept Nh MMm · Eaten … · Weight …*
  (*No night* on a day without one), and a quiet *Clear sleep* sits beside *Clear calories
  burned*. The Log gains a **Sleep** chip, and All lists each day's night as a read-only row (a
  moon on `--violet-tint`, *Sleep*, *bed → wake · Health Connect*, the asleep time): the watch
  rewrites a night on every sync, so a fix here would be overwritten. A type turned off on
  Health Connect's screen is skipped, never synced empty. No sleep goal appears either.
- **Asking before Jerv reads it** (`health_stats_ask`, `agent/HealthStats.tsx`): while a chat's
  *Health statistics* is off, a read shows a plan card (`plan-card pc-card`, a heart in the
  `plan-kb` badge) titled *Read your health statistics?* with *Food, weight, sleep and heart
  rate, from JHealth.* and the note *They're off in this chat until you allow them.* Only the
  newest waiting card carries the buttons: **Just once** (`plan-approve`, *This reply only*) and
  **All chat** (`plan-mini`, which turns the chat's switch on); its chip reads *Needs your OK*,
  then what was tapped (*Allowed once*, *Allowed in this chat*, or *On in this chat* while the
  switch is on), else *Asked*. A tap posts no bubble in the owner's voice: the turn it starts is
  marked (`card_answer`) and the chat draws nothing for it, nor for the bubbles older chats hold
  with those exact words (`agent/cardAnswers.ts`; owner, 2026-12-28). The same holds for a
  widget approval card's Allow and Don't. A shared transcript withholds it. A task's *Without
  asking* carries its own *Health statistics* switch, off by default. In the chat's Health
  statistics sheet a **Food log** switch sits under the main one, indented on a rule
  (`settings-subswitch`), on by default; while health statistics are on it shows on, disabled,
  *Included while health statistics are on.* The row then reads *On*, *Food log only* or *Asks
  first*.
- **Asking before Jerv reads your location** (`location_access_ask`, `agent/LocationAccess.tsx`):
  the health card's twin with a map pin in the badge, titled *Read your location history?*, the
  body *Where your phone has been: your stops, how long, and when you were at a place.* and the
  note *Off in this chat until you allow it. Jerv can search the web with what it reads.* The
  same **Just once** / **All chat** buttons and chips. A Jerv chat's Settings carries a
  *Location history* row (*Asks first* / *On*) whose sheet says it covers only the owner's own
  phone and that a stop's name or address can reach a web search, never the coordinates. Brain
  and helper chats have no row. A shared transcript withholds the card.
- Mock fixtures: `api/mockFood.ts` (`?food=empty`, `?food=error`, `?food=trends-error`;
  `?health=ask` / `?health=on` / `?health=partial` add a phone bridge with Health Connect not yet
  granted / granted / calories only; a year of nights and resting rates is seeded).

## Card values — film a card stack, get a valued page (mocks `docs/mocks/card-values/` 1–2 for the screen, 3 "showcase scroll" for the shared page, picked by the owner 2026-12-28; plan `docs/plans/CARD_VALUES_PLAN.md`)

- **Its own launcher tile**, "Card values" (layers glyph), beside JShare, where its links land.
  The shared subscreen wrapper (TopBar + `screen-body`), not an overlay.
- **Record-then-process.** Mock 1's live lock-on (an outline that turns green while filming)
  is not built: the phone's own camera records through a file input (`capture=environment`),
  and the box scans afterwards as a job. The capture panel is three buttons, **Record a
  video** (the amber primary), **Photo** and **Pick files** (one video, or up to 30 photos),
  under one line of filming advice, with a determinate upload bar.
- **The list** is past stacks, newest first: title, date, the one-line summary ("6 cards from
  a video · 1 to check", or "Reading the cards…" / "The scan stopped"), the dollar total, and
  a green **Shared** chip while its page is up.
- **The stack** is mock 2: the total big in a panel with a two-color bar (green sure, amber
  to check), then one amber-tinted **question card** per unsettled card (its crop, "Which
  Mewtwo ex is this?", the box's reason in words, a chip per candidate printing with its
  price, **None of these**), then **Most valuable first**: crop thumb, name, condition chip,
  set and number, value (or "check"). A row opens a sheet: the crop large, the value with the
  near-mint price beside it, what was read, a four-way NM/LP/MP/HP toggle, other printings,
  **Wrong card** and **Not a card** (set aside, listed under the list with a put-back link).
- **The scan shows its work.** While a stack scans, its panel says the step it is on ("Reading
  still 2 of 9…"), the cards found so far, and a timeline of steps: a dot (amber pulsing while
  live, a green check done, a rose ! failed), the step, what it found and how long it took, and
  the model's thinking in the chat's violet trace box under a brain-glyph **Thinking** toggle,
  open and following while that step runs, shut once it ends. After the scan the timeline folds
  into a **How the box read them** disclosure under the list (open when the scan stopped), and
  a card's sheet shows **How it read this card**, only that card's steps.
- **Editing a stack.** Under the list, quiet links: **Add cards** (a sheet with the same three
  capture buttons, its tip saying only the new cards are read) and **Combine with another
  stack** (a sheet listing the others; picking one asks in a primary confirm what moves, what
  is deleted and which page goes or falls behind). A card's sheet adds what the box is doing
  with it ("Reading this card again…" with the pulse, or why it couldn't), **The picture it
  was read from** as a disclosure, **Read it again** and **New picture of it** (the phone's
  camera), and **Delete card** in rose beside Not a card, behind a confirm that says it is for
  a card you no longer have and that a rescan won't bring it back. While the share page is
  behind the stack, its panel says so in amber above Update page. An unnamed stack takes its
  best card's name ("Mega Golisopod ex and 3 more").
- **Paging and zoom.** A card's sheet opens with "N of M" between chevrons under its title,
  and a sideways swipe on the sheet goes to the next or previous card in the list's order
  (most valuable first, no wrap; a set-aside card has no pager). Tapping the card's picture,
  or the picture it was read from, opens it in the full-screen Lightbox to pinch, pan and
  double-tap zoom; while it is open, swipes are the picture's, not the sheet's (owner,
  2026-12-28).
- **Finish.** When the catalog prices a printing in more than one finish, the card's sheet
  shows a **Finish** row above Graded (Holo, Reverse holo, Plain: only the ones priced), and
  until one is picked a muted line says which it is priced as. A reverse holo gets a chip on
  the share page.
- **Graded cards.** A card's sheet has a **Graded** row above Condition: a segmented Raw, PSA,
  CGC, BGS, SGC, and once a company is picked a **Grade on the label** select. A slab hides the
  condition row (the grader settled it), shows its grade as an amber chip in the list where the
  condition chip sits, and its value line reads the grade's price with "raw near mint" beside
  it; under the picker one muted line says what the grade sells for and from how many sold
  slabs, or that none has sold so it has no price rather than a guess, or that graded prices
  need the key. A raw card's sheet adds "Graded copies sell for PSA 9 … · PSA 10 …". The stacks
  list ends in a quiet **Graded prices** link to a sheet for the PokemonPriceTracker key
  (masked field, Save & test, Clear in rose, a link to get a free key).
- **Reel.** Above sharing, a panel with one line on the reel and **Make reel**; while it
  renders, "Rendering the reel… N%" over a green bar; then the portrait video plays in place
  (about 280 px wide), with **Make it again** as a quiet link and, while the share page lacks
  this reel, an amber line saying Update page adds it. A failed render says why and offers
  **Try again**. On the share page the reel sits under the total, tap to play (never autoplay
  with sound).
- **Sharing** is a panel at the foot: one sentence on what the page shows, **Make share page**;
  once live, the link, **Copy link** and **Open**, **Update page** (same link, rebuilt) and
  **Turn off link** behind a confirm. Scan again (says answered cards keep their answers and deleted ones stay out) and Delete
  stack (confirm) sit under it as quiet links, the destructive ones (Delete stack, Turn off
  link, Not a card) in rose like the food screen's Delete meal.
- **Amber is the money accent** (`--warn-text`, which keeps contrast on the light theme);
  green is only "sure" and "live".

## The image launcher — standalone generate/edit screen (settled in a four-way mock review; chosen **B + gallery shortcut**, reference mock `docs/mocks/image-launcher/launcher-b-gallery.html`; rivals A "composer-dock studio", C "pinboard gallery", D "render console / darkroom" retained in `docs/mocks/image-launcher/README.md`)

A **card-launcher destination** for on-box image generation/editing that drives ComfyUI
**directly** with **FLUX.2 [klein] 4B** (or the **9B** behind the HD switch), rendering **beside**
the loaded language model (it never unloads it on its own; a render that won't fit is refused
with the numbers, and the refusal offers **unload the language model and render**, the Music
screen's confirm, for that one picture). The screen is the
"I just want a picture" path, distinct from asking jerv in chat. Its
accent is **`--violet`** (image models ride violet on the residency ladder); it is **not** a
chat surface. The screen path and the jerv path coexist — the screen carries only a one-line,
unobtrusive "ask jerv in chat" note, never a chat affordance.

- **Generate | Edit | Gallery tabs** under the back bar, the music launcher's tab strip (owner,
  2026-12-15): one panel at a time, the picked tab filled in the violet image tint, Gallery
  carrying the live render count. The top bar's right holds the house GPU chart that opens
  **Box vitals**, as Music's does. Generate and Edit carry the **honest residency line**
  ("renders on-box · FLUX.2 klein, beside the language model").
- **Configuration is explicit, in a collapsible card** with a one-line summary when collapsed:
  **aspect** (square / portrait / landscape / tall / wide; generate only), **resolution**
  (tiny 512 / small / medium / large, default medium; the summary shows the exact px the backend will
  render) and **seed** (blank = random, the resolved seed recorded and shown), led by a
  **model** row, **Standard | HD** (the 4B or the 9B, both at a fixed 4 steps; HD disabled until
  its weights are downloaded, and the summary leads with *HD ·* when picked), so there is no
  speed, steps or negative-prompt knob. Edit inherits the source's aspect. The NSFW LoRA pair
  is retired (owner, 2026-12-21), so there is no nsfw row; a render it made stays in the
  gallery, grayed out in the edit picker, and **Apply edit** is disabled with the reason if one
  is the source, since the server refuses it.
- **Writing help** under the prompt and under the edit instruction, the music launcher's own
  component (`components/WriteHelp.tsx`): **Random**, **Expand** and **Change**, then **Undo**
  while the field still holds the draft. The agent's model drafts from Black Forest Labs'
  FLUX.2 [klein] guide (`POST /api/images/assist`, `backend/src/jbrain/image_gen/prompt.prompt`
  and `instruction.prompt`): klein has no prompt upsampling and no negative prompt, so a prompt
  is subject-first prose of about 40 to 90 words naming the light, the composition and one
  style, composed for the chosen aspect; an edit instruction names its target, the change and
  what stays, and gives each attached reference a role. The model can't see the source, so an
  instruction never invents what is in it.
- **How long the model stays loaded** is not on this screen: it is LLM Settings' Images and
  music card's *Keep loaded after a render* select (Unload right away, 2 minutes, 5 minutes default, 10/30 minutes,
  1/4 hours, Never (until freed)), a native select beside the service's Free/Stop.
- **Edit** leads with a **source**: a dropzone (upload) **or** "pick from gallery"; plus up to
  **2 reference** slots (compositing/style). The result shows the edit's **before→after
  swipe-compare** (the same paradigm as the in-chat `generated_image` view,
  `docs/mocks/genimage-c-edit-aware.html`).
- **Render is synchronous and honest**: queued → rendering… (shimmer, no fake progress bar;
  reduced-motion shows steady phased text) → the sized result with its meta
  (`dimensions · model · seed`) and small actions (use as edit source, copy seed).
- **The Gallery tab** is a scrollable **image-only pinboard** of every render (a 2-column
  masonry, kind badge per tile, newest first). New renders flow in at the top; tapping a tile
  opens a **large view** with its meta and **use as edit source**; its full-size picture
  pinch-zooms, pans and double-tap-zooms in place (`ZoomableImage`, the `Lightbox`'s gestures
  without its full screen), and a plain tap still closes it. Edit's *pick from gallery*
  opens this tab in pick mode, where a tap sets the source and returns to Edit; leaving the tab
  ends pick mode. An empty board is one `--text-2` sentence. Tiles show a small WebP
  thumbnail (`/api/images/generated/{id}/thumb`, 640 px wide, a tall capture cropped to its top
  3:1), load as they scroll near with
  their shape reserved, and retry like a chat picture; a tile that gives up reads *Picture
  didn't load · tap to retry* in `--text-2`, and a tap on it retries instead of opening it. The
  large view and the edit source keep the full-size picture.

**Build sequencing (binding UI process — mock-first):** the screen is implemented first against
the **mock API client** (fixtures) so the working mocked UI is owner-approved before any backend
wiring. The **direct, non-agent render endpoints are a follow-up wave** and are **escalation-
worthy** (a non-agent surface that drives ComfyUI renders) — owner-only RLS, security-100%, and
the shared render logic extracted from the jerv tool handlers so the two paths never diverge.
See `docs/archive/IMAGE_LAUNCHER_PLAN.md`.

## The music launcher — standalone instrumental-track screen (settled in a three-way mock review; chosen **A plus C's mood presets**, reference mock `docs/mocks/music-launcher/music-a-form-and-shelf.html` with the preset row of `docs/mocks/music-launcher/music-c-studio-console.html`; rival B "player first" retained in `docs/mocks/music-launcher/README.md`)

The image launcher's sibling: a **card-launcher destination** (the Music tile, beside Image and
behind the same image-service gate) that renders instrumental tracks on-box with **ACE-Step 1.5
turbo** through ComfyUI, **beside** the loaded language model (never unloading it on its own; a
render that won't fit is refused with the numbers, and the owner may then OK unloading it). Its accent is **`--teal`**, tinted by the tokens' 13%
formula through `color-mix` (violet is images; see the mock README for why teal and not sage).
It is **not** a chat surface: one quiet line says jerv will take track requests later.

- **YuE2, the third model** (owner's pick A of `docs/mocks/yue2-music-model/`,
  `../plans/YUE2_MUSIC_PLAN.md` Y2): the configuration card's model row reads Standard · XL ·
  YuE2, YuE2 shown only once the server offers it (`probe_only` false) and disabled with
  *Download it in Settings* until its weights are on the box. Choosing it sets the length to
  **auto** (YuE2 chooses; the row is a maximum: auto, 1, 2, 3 or 6 min, no custom), marks tempo
  and key as hints (folded into the prompt), hides the time signature row behind a one-line
  note, and narrows *sung in* to English and Chinese. A song YuE2 cut short adds *ended early*
  to its meta line, here and on the chat card. Reuse keeps YuE2 when this box still offers it.
- **Same shape as the image launcher**: the residency line ("renders on-box · ACE-Step 1.5,
  beside the language model"), then the form, one **Render track** button, the result card, and
  the **library** list below the fold. The top bar's right is the house **GPU chart**
  (`TopBarVitals`), which opens Box vitals as every other screen's does (owner, 2026-12-14);
  the old list button with its count and the readiness dot are gone, since the Library tab
  counts tracks and the Generate tab's residency line says whether the model is ready.
- **Mood presets: one row of chips above the prompt**: Calm space, Tension, Combat, Starport,
  Derelict, and Custom. A preset fills the prompt's tags, the tempo, the key and the time
  signature; editing any of those afterwards turns the row back to Custom. The row scrolls
  sideways on a narrow phone rather than wrapping.
- **Create | Songs and the song page** (owner's pick *A with B's ask bar* of
  `docs/mocks/music-reimagined/`, 2026-12-18; `../plans/YUE2_MUSIC_PLAN.md` Y3): the tabs read
  **Create | Songs**. Songs is the list until a song is opened (a row, a new loop), then that
  song's page with a *‹ Songs* link back; tapping Songs again also returns to the list, and a
  deleted song's page closes to it. The page keeps Playback's order below, with three
  additions. **Section bands** (`.musections`) under the player, one per run of the lyric
  check's sections, sized by time and numbered when a name repeats (*Chorus 2*); a tap picks
  one (amber), seeks to it, and offers *Redo this part* (only once the box reports YuE2's beat checked, `redo_part`) or *Whole song*. The bands share the Lyrics tab's polled check, so they appear as soon as it finishes. An **ask bar**
  (`.muask`, a YuE2 song with a score) takes words ("remove the drums", "redo the second
  chorus"), shows jerv's numbered plan or its refusal (a part-of-the-song plan is refused until the beat is checked), and renders only on **Apply**. **Tool
  tabs** (`.musongtabs`): *Score* (abcjs notation on a light paper sheet, the ABC text, the
  style, *Undo all*, and *Render from this score* or *Redo Chorus · 0:30–0:50* with a section
  picked), *Lyrics* (the lyric check), *Versions*, *More* and *Details* (prompt, lyrics, meta
  line, Delete); the page opens on Score or Lyrics when it has one, else Details.
  **Versions** (`.muversionlist`, YuE2 plan Y6) lists every take linked through `source_id`,
  oldest first as *v1, v2…*, each indented under the one it came from and reading what it is
  (*Original*, *New take*, *Style changed*, *Score edited*, *Part redone · 0:42–1:10*,
  *Loop · 8 bars*, a stems *Mix · no drums*) with *from v2*, its length and date; this page's own row has a teal edge.
  Tapping another row picks it as B and opens the **A/B card** (`.muab`): *A* (this page) and
  *B* as a segmented switch that changes takes at the same playhead and keeps playing, the
  play button and time, *Keep vN* (stars it and adds it to Songs) and *Open vN*. **More**
  (`.muexport`) holds the exports, made on the device: the score as *MIDI* (abcjs), *Print or
  PDF* (only the notation sheet prints; Save as PDF in the print dialog) and *ABC text*, and
  the audio as the stored *MP3* (a loop's *FLAC*) or *WAV*. No separate mock: the tab follows
  mock A's tool-tab pattern, built for speed at the owner's ask.
  Create with YuE2 picked gains **Sketch the score** under the Render button: the score in
  seconds as notation and editable text, then *Render this score* with the sketch's seed.
- **Tabs** (owner, 2026-12-14; renamed Create | Songs above): **Generate | Playback | Library**, the house segmented
  control under the header (`role="tab"`, as Radio's), the picked tab filled in the music
  teal tint with a teal edge, the Library tab counting its tracks, and three moving teal bars
  on Playback while a track plays, from any tab (still under reduced motion).
  Generate is the form and the render card; Playback is one track open in full, opened by a
  library row, a new loop, or else whatever is playing or was just rendered, with a one-line
  pointer to the library when there is none; Library is the list. Reuse and New seed return
  to Generate.
- **Playback's order** (owner, 2026-12-14: "move all those buttons to be above the lyrics
  below the playback interface"): the cover, the title, tags, the when line, the player, then
  the actions as an even three-column grid of short single-line labels (Download, Share, New
  seed, Reuse, Loop, Cover; a loop shows Download, Share and Cover), then the prompt, the
  lyrics, the meta line, and last a quiet *Delete track* text button, centered and muted, that
  turns rose on its tap-again confirm. Lyrics read as written, except that a song whose every
  line is followed by a blank line (no two lines touching) folds one blank to a line break and
  a longer gap to a section break.
- **The title renames in place**: tapping it (a pencil beside the name) turns it into a field
  with **Save** (Enter saves, Escape cancels) and, under it, **Suggest a name** (the language
  model names it from the lyrics, or the style when instrumental, and fills the field) and
  **Cancel**. A new render is named the same way once it lands, unless the owner named it
  first; jerv names its own tracks.
- **Writing help** under the style and under the lyrics: **Random**, **Expand** and
  **Change** (compact chips; Expand and Change need words in the field). Change opens a
  *what to change* box and a *Change the style / lyrics* button, the RPG portrait's Change
  something. A draft replaces the field, **Undo** puts back what was there, and a failure is
  one rose line under the row (`docs/plans/MUSIC_GEN_PLAN.md` "Prompting ACE-Step").
- **Suggest tempo & key** heads the configuration card's tempo row (enabled once there is a
  style or lyrics): the agent's model reads both and fills the tempo stepper and the key
  select, with the pick shown beside the button; either stays the owner's to change.
- **Style & mood** is a tags textarea. The presets' tags follow ACE-Step's own guide: several
  dimensions (genre, mood, instruments, timbre, reference, production, rhythm), never the tempo
  or key, which have their own controls.
- **Vocals** is an **Instrumental | Lyrics** segmented row under it (Instrumental by default,
  with a quiet "no vocals, just the music" line). Lyrics opens a tall lyrics textarea with a
  section-tag placeholder, a **sung in** language select, and a one-line tip on section tags
  and naming a voice in the style; Render stays disabled while Lyrics has no words. A sung
  track reads "vocals · <language>" where an instrumental reads "instrumental", and its sheet
  shows the lyrics under the prompt.
- **Configuration is explicit, in a collapsible card** with a one-line summary: **model**
  (Standard | XL; XL is disabled, with "Ops → Update fetches it", until its weights are on the
  box; the track's meta names the model it used), **length**
  (30 s / 1 min / 2 min / 3 min / 5 min, **custom** (a minutes box, 0.5 to 8, with a note that
  past 4 min a track can repeat or wander and the box refuses one that won't fit), plus **auto**
  while Lyrics is on: the length the lyrics need at
  the chosen tempo and meter, about two bars a sung line, shown as "auto: 1:50 for these
  lyrics" and clamped to 30 s–8 min; leaving Lyrics with auto picked falls back to 1 min), **tempo** (a −/+ stepper over 40–200; blank = the server's 90),
  **key** (the API's 34 spellings, 17 roots × major/minor; blank = D minor) beside **seed** (blank
  = random), and **time signature** (2/4 · 3/4 · 4/4 · 6/8, default 4/4).
- **The render is synchronous and honest**: one call that runs tens of seconds to minutes, so the
  card shows a pulse and an **elapsed clock**, never a progress bar it can't back (reduced motion
  holds the pulse still). The result shows its title (the first two tags), a **player** (play/pause
  and a decorative waveform strip, seeded off the track id, that scrubs by tap, drag or arrow
  keys), the meta (`length · BPM · key · meter · seed · model · render time`) and **Download /
  New seed / Reuse / Loop**. **Loop** (not on a track that is already a loop) opens a row of
  lengths: 4, 8, 16 and 32 bars for a chord bed, and **Longest**, as much of the track as loops
  in whole 4-bar phrases, for game music that runs minutes. It cuts the loop on the server (the
  same cut as jerv's `make_loop`), adds it to the library, opens it, and says if the seam scored
  rough. Reuse loads every knob, the seed, the lyrics and the model included,
  back into the form.
- **Audio** is fetched once per track through the authenticated client as a Blob and played from an
  object URL (the route serves no byte ranges, so only a local blob scrubs); every URL is revoked
  when the screen closes. One `<audio>` element serves the screen, so one track plays at a time.
- **No swipe-down close** (owner, 2026-12-13): the scrubber drags and the form scrolls; since
  2026-12-14 no card closes on a swipe down, and the back arrow or gesture leaves.
- **Library search and filters** (owner, 2026-12-14): a search field heads the list, matching
  every typed word across the track's name, style, tags and lyrics; under it a sideways row of
  the owner's tags as filter chips (teal when picked, `aria-pressed`; several picked keep the
  tracks that carry all of them). Nothing matching is one line with *Clear the search and
  filters*.
- **Library** (owner, 2026-12-14): a **Date | Name | Tag | Starred** sort row (the music
  segmented buttons, `aria-pressed`; Date, newest first, is the default and the pick is
  remembered on the device). Name is A to Z by the track's name; Starred puts starred tracks
  first, newest first within; Tag groups the list under one small heading per tag, A to Z,
  *untagged* last, a track with two tags under both.
- **Library rows** are `SwipeRow`s (the Chats list's swipe-left rail, with a visible ⋯): a
  round play button is the row's own lead control, then the name (the owner's, else the
  style's first two tags) with an amber filled star when starred, the owner's tags as teal
  chips, BPM, a *loop* chip on a loop, when, and the length. Tapping the row opens it in
  Playback. The rail is **Star / Unstar** (amber), **Name & tags** (amber), **Share** (teal)
  and **Delete** (rose, tap again to confirm). An empty library is one sentence with the action
  inline.
- **Name & tags** is a sheet: a name field (blank names it from the style, shown as the
  placeholder), the track's tags as removable chips, an Add a tag field (Enter or comma adds;
  a tag still typed when Save is pressed is kept), and the owner's other tags as *+ tag*
  chips. Tags are lowercased; at most 12 a track, 32 characters each.
- **Share** is a sheet that makes the track's **JShare** link as it opens (the same link again
  if it was shared before): the link, **Copy link** and **Send** (the phone's share sheet,
  else the clipboard), and a line saying anyone with it can play and download it and that
  JShare is where it is unpublished. Deleting the track takes its link down too. A box with no
  public address says so instead of a link.
- **Cover art, on demand** (owner, 2026-12-14): Playback's **Add cover** action (**Cover**
  once there is one), or a tap on the cover itself, opens the **picture sheet** below:
  **Paint a cover** / **Repaint** has the on-box image model draw a square cover from the
  track's style and the words of its lyrics, with no lettering; **Edit the picture** changes
  it by typed words; **Choose a picture** takes a file. Each is a preview until **Keep this
  cover**. A refusal (something else rendering, or no room beside the language model) is one
  rose line in the sheet. On a box with no image model the sheet offers only Choose. Playback
  shows the cover whole above the title; a library row's play button wears it under a scrim,
  with rounded corners instead of the circle. Nothing is drawn unless asked.
- **Picture sheet** (`components/PictureEditor.tsx`): the one sheet for a picture the box can
  paint, shared by the Traveller's portrait and a track's cover. The picture large at the top
  (half opacity while a render runs), then for a preview *Not kept yet. Close this to keep the
  old one.* with **Keep** (steel) and **Discard** (tap again to confirm), then *Change
  something* and **Edit the picture**, then **Paint** and **Choose a picture** side by side, and
  a muted footnote. Closing the sheet discards a preview without asking; a render still running
  when it closes is dropped, and one that ends after a reopen shows as its preview.
- **Playback** carries the same star beside the title (outline, amber filled when starred),
  the tags under it, and **Share** among the actions.
- **jerv's tracks** (the `generated_music` chat card) are not in the library until the card's
  **Add to library** chip adds one; the chip then reads *Library* with a check (named *In library*).
- **States**: *Not installed* (the music model's catalog row in the image settings is not enabled)
  locks the form and offers **Install music model**, which opens LLM Settings → Models → Catalog
  — never a terminal step. *No room* (a 503) is an amber card showing the backend's
  detail verbatim, since it carries the memory numbers, with **Try again** and **Unload the
  language model and render**. That second one opens a confirm inside the card (what stops until
  the render ends, and that the model reloads on its own when it finishes, fails or is stopped)
  with **Unload and render** and **Cancel**; only that yes sends `freeLlm`, the render card then
  reads *language model unloaded*, and Try again never carries a yes over. Any other failure is a
  rose card with the backend's detail and a retry; a 404 route says music isn't enabled on the box.
- **Rendering** runs as a background job the screen polls every 2 s (`api.renderMusic`), so a
  long track never holds a request open past the tunnel's timeout. The render card shows *step i
  of n* beside the elapsed clock once the box reports one; a box that restarted mid-render reads
  as a lost render, not as music being off. Closing the screen stops the polling, not the render,
  and the track still lands in the library.

## Puppets — the talking presenters' screen (owner's pick E of `docs/mocks/puppets/`, 2026-12-29; tabbed mock approved 2026-12-30; plan `docs/plans/PUPPETS_PLAN.md` P3–P4)

A **card-launcher destination** (the Puppets tile, beside Cast), laid out as the approved mock
(owner, 2026-12-30: "Mock looks great"; then "Still old ui here pretty much" of a first build
that kept the old screen's order). Top to bottom: the **Saved puppets** strip, always shown
whichever tab is open (owner: the list "under edit… kind of feels wrong"); the **New puppet /
Edit puppet** tabs, a surface track with the picked tab raised; then the tab. Every section
sits under a small caps label, its parts in a surface card. **Violet is the making accent**:
Generate, Keep, Change, Repaint, the picked look, mouth and version, the dragged mouth box and
the New chip on a draft. The prompt is open text and never a form of fixed choices (owner,
2026-12-29).

- **The stage runs the renderer's own `jb_puppet.js`**, so the mouth the owner checks here is
  the one a video draws. It idles (blinks, a slow bob) and talks off the audio's own clock.
- **The thinking streams live** while the box works, piece by piece off
  `GET /api/puppets/jobs/{id}/live` (SSE) and painted once a frame, then folds to *How it
  thought* (owner, 2026-12-30: "Reasoning traces need real streaming"). The poll carries only
  the result, never the thinking; a feed that drops reconnects and its snapshot resyncs. A
  painted puppet streams each picture as it is painted (the face, its blink, every mouth try,
  as a `picture` event, the newest in the snapshot), and the stage shows it in place of the old
  puppet with a small "Painting the new puppet…" chip (owner, 2026-12-31: "it should show it in
  the main preview screen"). Once the box counts its pictures, the chip gives way to a
  painting's two bars along the stage's foot (owner,
  2027-01-01: "for the whole puppet and for everything for each painting"), off the feed's
  `progress` events (pictures painted of those the job expects, the one being painted's sampler
  step of its steps, in the snapshot too): the whole puppet, "Picture 4 of 13" with the time left
  at the pace of the pictures watched finish, and, thinner, "This picture: step 2 of 4", swept
  under "Loading the image model…" before its first step. A repaint the check asks for adds
  its picture to the count when it starts. Before the first picture, and for a drawing, the stage dims under
  "Making a new puppet…" (New) or "Changing the puppet…" (Edit). A **Stop** on the stage ends
  the drawing on the box (`POST /api/puppets/jobs/{id}/stop`: the render or model call is
  canceled, ComfyUI interrupted and the image model let go, so the next painting loads it cold;
  nothing saved) and puts the stage back, the try listed as Stopped.

**New puppet**

- Idle, the stage only says who is on it ("On stage: Tinker Tom"). A draft brings its name
  with **New** and **Say something**, whose one **Say** button speaks the line (the puppet's
  hello when the box is empty), is **Stop** while it talks (Enter too), and plays a line the phone held back if the words are unchanged
  (owner, 2027-01-01: "Play button and say seem redundant?"), then **Keep** (violet) and **Try
  again**, then a whole row, **Something off? Edit this draft**, that opens the Edit tab on it.
- **Look**: five cards in a radio group, each its name over what it is (Drawing, drawn shapes,
  across the first row; then two to a row Clay, stop-motion; Felt, hand puppet, never a
  trademarked name; Cartoon, painted 2D; Comic, inked hero, never an artist's or a hero's
  name). Drawing has the language model write the rig; the other four have the image model
  paint the face, then the same face blinking and in its mouths: seven for clay, cartoon and
  comic, a nearly shut and a
  modest open one for felt (owner, 2026-12-30: "muppets should have more limited mouth").
- **Framing** (a painted look with no photo): two cards the same way, **Head** (a close-up,
  the default) and **Waist up** (arms that gesture). Waist up paints the figure to the hips and
  crops it like a TV medium shot, so the body runs off the stage's bottom edge and never
  stands on a base (owner, 2027-01-01: "so it doesn't look like it's on a table"), then paints
  its arm poses (`plans/PUPPET_GESTURES_PLAN.md`).
- **Who or what**: the words, with a dashed **Add a photo** under them ("Optional. A face to
  base it on."). The phone shrinks a photo to 1024 pixels; it moves the look off Drawing and
  holds Drawing off until it is removed.
- **Its voice**: a dashed **Record its voice** opens Settings' own Add a voice sheet, so the
  person in the photo reads its line on the spot ("Only clone voices of people who said yes."
  under it); it works while the puppet paints, shows the voice as a chip, and gives it to the
  puppet when it lands (owner, 2026-12-31: "a button to record a custom voice right in the
  same window").
- **Generate**, full width and violet. **Try again** redoes exactly the ask that made the
  draft, a mouth repaint or a moved mouth included (the phone keeps each draft's ask; a
  painted change whose ask it lost, or a photo it no longer holds, offers no Try again rather
  than guess), and throws away the unkept drawing it replaces.
- **Today's drafts, not kept yet**, then **Recent tries (N)** folded to one row: the last
  drawings with their thinking and, for a failed one, the reason. A drawing still running when
  the screen opens is picked back up.

**Edit puppet** changes whatever is on the stage. A puppet is saved or modified (owner,
2027-01-01: "I save to current puppet or as a new puppet"): a change leaves it **Modified**
(an amber chip on its name, an amber dot on its tile, one tile per puppet), with an amber-edged
card: **Save** (violet) writes the change over the puppet, **Save as new…** asks a name in the
shared dialog and makes a second puppet, **Try again** and **Discard**. A change to a modified
puppet replaces its change; opening a modified puppet shows its change. Tom and Scout are locked: a line says a change makes a new
puppet, and name, voice and delete do not show.

- The stage, then the name row and **Say something**, as a draft's.
- **Arms** (painted puppets): on a head-only one, **Give it arms** (violet) repaints it from
  the waist up with its arm poses, as a change to save or discard. A waist-up one says so
  instead, with the gesture tags (**[wave]**, **[explain]**, **[point]**, **[shrug]**,
  **[together]**) to put before a word in Say something, whose placeholder names one, and shows
  neither What should change? nor Mouths, which repaint only a face for now.
- **What should change?**: the words in a card with **Change** (violet) and what it will do
  ("Repaints the face from this one, then the blink and mouths, about 6 minutes"). A drawn
  puppet is redrawn by the language model, a painted one repainted by the image model.
- **Mouths** (painted puppets): every mouth the look paints, four to a row, Rest first. A tap
  shows that mouth still on the stage and opens its panel, outlined violet: its own change line
  and **Repaint**. A mouth the check never passed shows **missing**, and its panel paints it
  again with no words needed (owner, 2026-12-30: "apparently it can just drop mouths?"). **Move
  the mouth: drag its box on the stage** lays a layer over the stage to drag a new box on (rose
  under the box's 24-pixel minimum or over its 300); **Repaint here** repaints every mouth there.
- **Name** over **Voice**, each the full width so a voice's label is never cut short: the name
  saves as it is left; the voice is the box's voices by name, as Settings' read-aloud picker
  lists them (Kokoro's, then Qwen3's and the owner's cloned or designed voices while Qwen3-TTS
  is installed; the mouth follows Rhubarb, which reads any voice), with a dice button that
  randomizes it, never to the voice it has. **Make a voice for it** opens a bordered panel
  under it: **Write it for me** has the box's model describe a voice that fits the puppet, its
  words streamed into the **How it sounds** box as they are written (and editable once done,
  or typed from scratch); **Make this voice** has the voice designer make it, saved as one of
  the owner's voices named for the puppet and set as its voice. The box's steps show under the
  words in mono as it works, since the models swap on the GPU, with **Stop** while it runs
  (owner, 2026-12-31: "an option to auto-generate a voice"). **Record a voice** opens the
  same Add a voice sheet and gives the saved voice to the puppet.
- **Delete**, full width in rose, asks in the shared confirm dialog.
- Each puppet is inlined under a key of its own wherever it shows (stage, strips, the still
  mouth), so no two parts on the screen share an id.

## Voice — a lineup where every voice keeps its own sound (owner's pick D of `docs/mocks/voice-unified/blend/`, 2026-12-31)

A **Voice** tile in the launcher, beside Puppets, opens one screen
(`frontend/src/screens/VoiceScreen.tsx`) that replaced the old Voice card and its separate
*How it sounds* page (owner, 2026-12-31: "These two screens need integrated … a better overall
feeling of a unified system"). The mocks were drawn from a requirements list alone, without the
old screens (`docs/mocks/voice-unified/README.md`). The owner first picked C (Studio); on a
phone its deck ran long before the voices, so the next version blends C's deck with B's role
cards (owner, 2026-12-31: "between the C mock and B mock"; `docs/mocks/voice-unified/blend/`).
The card is its own scroller (`screen-body`), so it reaches the foot on a phone.

- **Who speaks**: a row per part of the app picked here, *Reading to you* (chat answers and the
  wall) and *Video narrator*, each with the voice it uses by name on the right, no avatar, so
  the names line up; a narrator following read-aloud says *same as reading* in its subtitle
  (owner, 2026-12-31). A tap opens that role's **voice picker** (owner, 2026-12-31: "it should
  bring up a picker that I can choose from voices"): a sheet listing Yours, Best, Fast and, for
  reading, the phone's voice, each a row that picks it (and closes) with a play button. **What it
  says** sits on top, the same words as the deck sheet's, so voices are compared on the owner's
  own text; closing the picker stops its sample. The narrator's list starts with *Same as
  reading to you*.
- **Picked on their own pages**: Tabletop game, GrowBot personas and Puppets, each a row that
  opens its card; each speaks with its voice's sound from here.
- **Voices**: a three-column grid of pads (All / Yours / Best / Fast / Phone), each with its
  sound summary and a steel dot per part of the app it speaks for. A tap puts it on the deck
  and opens the deck sheet. *Make a voice* opens Describe (with the voice designer installed),
  Record and Upload; *Manage yours* pushes the rename and delete list. The fast (Kokoro) voices
  show eight, then *+N more*.
- **How to say a word**: the respelling list, for every voice, on the same screen.
- **The player**, docked at the card's foot (sticky inside its scroller, so it never covers the
  last row): the voice on the deck, at first the one reading to you, with play, its sound
  summary, a small level line, and **Shape**.
- **The deck sheet** (the shared `Sheet`, titled *name's sound*): the voice's name and kind
  (Kokoro box voice, Qwen3 box voice, Your voice, the phone's), a big play button that reads one
  short line *with that voice's own sound*, a level line that moves while it plays, **What it
  says** (owner, 2026-12-31: "an easy place … to test the voice out with a custom text"), the
  words every play speaks, the sample line until changed, with *Sample line* to go back, then
  its controls: Speed (0.5–2×; grayed out with a note on a Qwen3 voice, which sets
  its own pace), Pitch (±12 in quarter semitones), Effects (Chorus, Robot; the phone's voice
  takes none), and **Reset to default**. There is no chip choice: every Qwen3 voice runs on the
  GPU (owner, 2026-12-31: the NPU needs the IOMMU on, which slows the chat model). A change saves with that voice (`voice_sounds`), never globally. Who a voice
  speaks for is picked from the role rows, not here.

**Each voice's sound** (`backend/src/jbrain/voice_sounds.py`): one `voice_sounds` setting maps a
voice id (a Qwen3 voice by its GPU id, shared by both chips; `native` for the phone's voice) to
its speed, pitch, chorus and robot. The `brain_answer_*` keys stay read-aloud's live sound, read
by the PWA read-aloud, the wall, the panel and a GrowBot persona that follows read-aloud; the box
keeps them equal to the reading voice's sound, so switching voices brings that voice's sound
along, and Server settings → Voice's sliders tune the reading voice. Everything that speaks
in a saved voice takes that voice's sound: a video narrator of its own, a puppet (its own speed,
when set, over the voice's), a tabletop game's parts (the game's pitch on top of the voice's,
held to ±12; the voice's speed where the game sets none) and a GrowBot persona in a voice of its
own. A puppet's or game's speed of exactly 1.0 reads as "none set", so it cannot hold a voice
saved faster at normal speed. The previews (a tabletop voice's sample, a persona's) play the
same way, from `frontend/src/voiceSounds.ts`. A box that had one global sound shows it on the voice it was
set for.

**Read answers aloud, per chat** (owner, 2026-12-31): the switch left Server settings → Voice
for a chat panel Settings tab of its own, under **Hearing it**. It gives that chat's answers
their play button and decides whether the wall speaks that chat's turns (the wall's flag is
re-sent each turn from the chat being had). A new chat starts on; migration 0441 gave every chat
that existed the global switch's value. A helper or debug chat has none. Surfaces with no chat
(a research report) always offer play.

Nothing technical sits on the screen itself. Make a voice shows only while the box can clone
(Qwen3 Base installed).

## Surface paradigms (which container for which job)

| Job | Paradigm |
|---|---|
| Primary tasks (capture, reading an article, chat) | Full screen with top-bar back chevron |
| App-wide navigation | Card launcher (swipe up on omnibox) |
| Contextual quick forms & actions (add list item, edit appointment, filters) | **Bottom sheet** — the workhorse modal on phone |
| Confirmation of a destructive/irreversible act | Center **confirm dialog**, destructive variant |
| Row-level detail that doesn't warrant navigation | Inline expansion within the list |
| Outcome feedback (saved, restarted, queued) | Toast |
| Connectivity / sync state | Status banner + dot — **never** a modal |

## Modal system (one implementation, reused everywhere)

- A single shared **`<Sheet>`** (bottom sheet) and a single shared
  **`<Dialog>`** (center confirm) component own all modal behavior: scrim
  (`--bg` at 60% alpha), focus trap, body-scroll lock, Escape/back-gesture
  dismiss, swipe-down dismiss for sheets, safe-area padding, 16px top radius.
  New modals compose these shells — building a bespoke modal is a design-doc
  violation.
- **One modal at a time, never nested.** If a flow seems to need a modal
  over a modal, the first one should have been a full screen.
- Sheets carry a 32×4px drag handle, a 18px/500 title, and at most one
  primary action; longer flows are full screens.
- Dialogs are for confirmation only: one sentence of consequence, two
  buttons max (destructive variant on the right), no scrolling content.
- **A surface opens whole, never row by row** (owner 2026-12-23: menus "populate from
  values ... always refreshing at first load"). Every `Sheet` body, `PageLayer` page, card
  screen under its top bar, full-screen overlay (Tasks, Automations, Music, Radio…) and the
  chat panel's Settings tab sits in the shared **`<Settle>`** (`components/Settle.tsx`): it
  stays see-through until the reads its rows started on opening have answered (counted by
  `api/inflight.ts`, a round at a time for a row that reads twice), then fades in over
  120ms. A slow box never holds it past 450ms; then the late rows arrive as before. A
  surface with nothing to read shows at once. New surfaces compose these shells and get
  it free; a row that loads its own value needs nothing more.

### The "entities modified" step rung (build plan `docs/plans/AGENT_INGEST_CONVERSATION_PLAN.md` D3)

A tool call that WRITES the owner's graph is **expandable to what it changed**, inside
the step that made it. Not a surface of its own and not a note-screen change: the same
`StepRow` disclosure the Worked block already uses, one more rung above the arguments.

- The collapsed row carries a one-line phrase in the count-chip slot naming the call's
  state — **`written · replaced · held · from a photo · failed · truncated · writing…`**
  — with the counts and **the domain in words**. A health write is legible as a health
  write without a tap.
- **A domain is named, never color alone.** The dot stays; the word beside it is what
  carries the meaning. This is an accessibility rule *and* a firewall rule — a boundary
  the owner cannot read is not a boundary they can check — so one helper turns a domain
  code into text and every renderer goes through it (an unrecognized code says so).
- **In the transcript the STATEMENT leads**, with the shipped `predicate → value` edge
  (the entity page's and the review row's) behind it. The edge is the right lead where
  the owner has already chosen an entity and a predicate is the column he reads down; in
  a conversation he has chosen nothing, the sentence is the only thing saying which of
  his facts a row is, and `size → 60in` over a note about a television reads as a dump of
  his own words back at him. A **supersession** renders through the app's ONE before→after
  diff renderer (`ClaimDiffView`), labeled as a write that already landed, never as one
  still proposed.
- **A write tool that wrote nothing says so.** An absent rung would read as "not a write".
- **There is no edit affordance.** Correction is conversational: the owner disagrees by
  replying in the thread. A control that fixed a value in place would make the transcript
  a second decision surface, which is the thing the two-tab inbox exists to delete.
- It renders from the **persisted turn** — the writes ride the tool result and are stored
  on the turn — so a conversation reopened days later says exactly what it said live,
  with no second fetch and no second source of truth.
- **The activity strip follows a live turn, one body at a time** (`ActivityLine`; the
  state machine is `nextAutoSection` / `reconcileFoot` in `agent/transcript.ts`; owner's
  spec 2026-12-21, *"stay on thinking until the turn ends and then minimize it"*,
  replacing the 2026-10-03 one that switched views as the model moved). The violet Thought
  and steel Worked chips share one panel: **thinking** (or a tool call being written) opens
  the trace, and it stays open through answer text and tool calls until the turn settles —
  a model that interleaves thinking and answer (Qwen Flash-Next) keeps its answer so far
  above it. **Worked never opens on its own**; switching to it whenever a tool followed
  answer text read as the strip jumping tabs mid-turn. A turn with no reasoning at all has
  nothing in the trace once a written call lands, so the panel closes then.
  Both bodies are capped panes that scroll (trace 200px, Worked 320px — an expanded step
  needs the room) and follow the newest line or step while live. **Settling** leaves both
  bodies closed. **A hand toggle wins:** a chip the owner taps
  during the turn is his until it settles — one he opened stays open (also past settle),
  one he closed is never auto-opened again. The panel's open/close is the shared 180ms
  height transition, off under `prefers-reduced-motion`.
- **A call still running says what it is doing now** (owner 2026-12-21: *"they should show
  as a message that is in current tense instead of past tense, until the tool call is
  complete"*): while a live turn's call has no result, its step row, its trace row, its
  grouped run (when the run's newest call is the one out) and its inline mark read in the
  present tense ("Painting a picture", "Running 3 commands"), and the steel chip reads
  *Working*; each flips to the past tense ("Painted a picture", *Worked*) when the result
  lands. The lead verb (and a compound label's second one) is swapped through one table,
  `presentTense` in `agent/toolSummary.ts`, whose test holds every label's verb to it. A call
  a settled turn never answered (stopped, cut short) keeps the past tense: it is not
  happening now.
- **A reply with no words yet holds ghost lines** (owner 2026-12-17; animated 2026-12-19, pick
  C of `docs/mocks/thinking-placeholder/`): while a turn streams with only reasoning or tool
  steps so far, the bubble holds three soft `--text-3` bars (92%, 76%, 48% of an 18em
  `.fb-ghost` `<output>`, whose clipped text "Thinking…" is what a screen reader hears) with a
  lighter band sweeping across each in turn every 1.6 s, still under `prefers-reduced-motion`,
  above the strip where the answer will land, so it never shows as an empty frame over
  "Thought for …". The bars stand about two lines taller than one answer line, a step the
  owner's three-bar pick accepts; a reply usually passes three lines within a second. The
  first answer word replaces it in the same bubble, so
  an open trace is not remounted shut; a settled turn with no words never shows it, and nor
  does a turn whose bubble already leads with a picture, card or plan. Above it the strip
  keeps its rule (no `bare` foot), so the line doesn't jump when a thinking phase ends.
- **A tool call being written shows as it grows, in the thinking trace** (`DraftTrace`, owner
  2026-12-15: *"should be in the reasoning thinking area, not the normal chat reply"*): while
  the model writes a call's arguments, the "Thinking" trace stays open and live and ends with
  a row in its inline-tool register (violet `·` mark, "Writing canvas", the length so far as
  "12.3k chars"), then the argument so far (up to its last 24k characters, trimmed by half
  at once so the text in view scrolls instead of rewrapping) with JSON escapes undone, each
  slice's words fading in ("Streaming text fades in"; owner 2026-12-18: the server's
  quarter-second slices had read as jumps beside the reasoning's token-by-token flow), a
  round's next call going on in the same window under a "· name" line, and each call of the
  round already written keeping its own row above the live one ("Wrote canvas · 9.0k chars",
  no live mark) until the round's calls land (owner 2026-12-20: *"it erases that previous tool
  call and replaces it with the one being written"*), in
  `--text-3` (`.fb-draft-tail`) in its own window of four lines that scrolls inside the
  trace and stays on its newest line (owner 2026-12-15: *"limit it to like four lines before
  it scrolls"*), the trace following the newest line. The status line reads
  "Writing · canvas · 12.3k chars", ending "· call 3" when two calls of the round are already
  written. It goes when the call lands (its step joins the trace at
  that point) or when answer text arrives or the turn settles. A long argument was minutes of
  decoding that showed as nothing at all.
- **A loop the app stopped is told on the turn** (`LoopNote`, owner 2026-12-15: *"anytime we
  stop it from a loop we should alert the user as far as a failure mode on the turn"*): an
  amber-tinted note (`.fb-loopnote`, the general-knowledge note's shape with a warning-triangle
  icon in `--amber`) sits at the foot of the reply. Live it reads that the model got stuck and
  the step is being redone; once the retry answers, that the step was stopped and redone; when
  a second loop ends the turn (or a reopened turn's run stopped as `repetition`), "Stopped: the
  model got stuck repeating itself again", with a hint to ask again in smaller pieces. The note
  shows even on a turn with no answer text.
- **"Thought for …" is the whole turn's wall time once it settles** (owner request
  2026-10-06: *"total turn time should be listed at the bottom of an agent reply"*). Live,
  the chip keeps its reasoning-phase behavior ("Thinking…", then the reasoning time so
  far) and the status line carries the running turn total. Settled, the label reads send →
  settle — measured on the client from the send (a reattach back-dates the start by the
  server's `elapsed_ms`), or the transcript's `elapsed_ms` on reopen — so a turn that waited
  (a queued browse) counts the wait. A turn with no reasoning still shows it, in the chip's
  slot, as plain `--text-3` text at the chip's size (`.fb-act-turn`): no pointer, no hover,
  nothing to open. A reopened turn with no run span keeps the bare "Thought" rather than
  inventing a figure. The strip never wraps: the think slot is `flex: none` and Worked's
  counts shrink and ellipsize first; when the row is still crowded (a 392px phone at 125%
  text, or read-aloud's extra control) it goes `tight` (`useTightStrip`, measured) and the
  words "Thought for" drop from view, leaving the glyph and the time — still in the
  accessible name — rather than overlapping Worked.
- **The ledger is not a disclosure.** What a turn CHANGED renders on the face of that
  turn, above the activity strip: one line per change — the statement in the owner's own
  words, its domain, and what became of it (`recorded · updated · not recorded · added`).
  The rung above is where a change is *examined*; this is where it is *seen*. It exists
  because the agent's prose is a claim and the ledger is the receipt, and the receipt sat
  behind two taps — the Worked chip, then the step — which is what the owner met as *"I
  don't see how it actually added the entity to the database, the conversation kinda
  looks like after that actually took place?"*
  - **Only changes.** A re-reading restates the whole note, so most of what it reports is
    already on file; a card listing all of it buries the one line that is news. The count
    of the unchanged belongs in the turn's summary, which is also what says **"nothing
    new · N facts re-confirmed"** when there is no news at all — a pass that changed
    nothing has an answer, and it is not a step count.
  - **Capped, and the overflow opens the steps** rather than growing a second list beside
    the one that already holds every write with its diff and its domain.
  - **A fact already on file is never called "recorded".** It is a fourth display state
    (`already on file`), separate from the write path's three — which fold it into
    `written`, correctly, because the fact IS on file either way. The graph's vocabulary
    and the owner's are not the same vocabulary, and one screen must not speak both.
  - **A resolve says what it did to the cast** — `2 new · 1 already known` — and a chip
    for a record the box MADE is marked `new`. "Did you make a new Boss, or match the one
    I have?" is the whole of what a note introducing something asks.
  - **A write that did not go live says why**, in the owner's words. `attribute_collision`
    is the one that matters: the newest value went live *by rule*, nobody checked which is
    true, no review card is filed for a conversation write, and nothing else will raise
    it. A reason with no owner-facing meaning renders nothing — a code he cannot act on is
    a code he has to ask about.
- **A computed number cites its working** (`[=n]` → `ƒn`, `ComputationPopover.tsx`, build
  plan `docs/archive/SHOW_THE_WORKING_PLAN.md` W3 — binding mock
  `docs/mocks/code-run/g-cited-floating.html`). Its own marker namespace, separate from the
  `[^n]` source citation: *from your note* and *from arithmetic I did* are different claims.
  The model authors the MARKER only — the panel is filled from the persisted call, and a
  marker that resolves to nothing is DROPPED (with the space before it), leaving the figure
  as plain prose: neither an unbacked chip nor a raw `[=n]` (prose only — a marker quoted in
  code is left as written). On an owner-facing root turn of a persona whose prompt defines
  the marker (curator, jerv, archivist — `agents.CITES_COMPUTATIONS`), the backend numbers the
  SUCCESSFUL computations — a `code_run` whose `ok` is false takes no number — hands the model
  each one's marker beside its result (never in the step's own text), and stamps that number
  on the persisted view as `computation_index`, which is what the chip resolves by, so the
  two sides cannot disagree about which call `ƒ2` is. A turn with no stamped index (older, or
  a persona that does not cite) keeps the old numbering, one per `code_run` call, failed ones
  included — renumbering a reopened turn would move its markers. (Turn the owner saw:
  a wrong-tool `calculate` that returned 0, then the `run_python` that answered, cited
  `[=1]` — the model had counted, and the chip opened the wrong working.) The chip reads
  `ƒn` (U+0192, the function sign), which is why it can look like "f1"; it is never the
  `[^n]` footnote path.
  With ONE exception, measured rather than assumed: the model numbers `[=n]` across the
  CONVERSATION while the surface builds the targets per MESSAGE, so a later turn's only
  computation arrives as `[=2]` and rendered as raw prose beside the answer. Where a message
  holds one computation and one marker the digit cannot be saying anything the message's own
  shape does not, so the marker resolves and renders as `ƒ1` — the position it really is.
  Two of either and the digit is load-bearing again: a marker pointing at the WRONG call is
  worse than one that is not shown at all. The
  panel floats and is clamped rather than reflowing the transcript, and opens ON the working,
  capped at 46vh and scrolling (`overscroll-behavior: contain`, so the end of the working does
  not drag the transcript). Exactly three things close it: a tap OUTSIDE (the transparent
  scrim), Escape, and its own close control (a top-right ✕ with a full 44×44 hit area, its
  row kept slim by negative margins). A tap, touch or scroll INSIDE never does — it used to,
  because a capture-phase scroll listener on `window` heard the panel's own body scroll. The
  scrim catches touch, so the transcript only moves under an open panel programmatically (the
  stream's follow-to-bottom) or by wheel/keyboard; when it does, the panel follows its marker
  (re-found by `data-calc` in its bubble, rAF-throttled) rather than closing. Focus goes to
  the ✕ on open and back to the marker on close. The panel is the same `code_run` component
  the Worked step renders,
  so the two entry points cannot drift. It used to open compact — an expression-and-answer
  head over a "show the working" link — and on the box that head only restated what the body
  labeled properly one line below, the same duplication the step itself had against its
  prose. One tap on the marker is the only tap.
  The marker covers `run_python` exactly as it covers `calculate`: one namespace, one
  numbering, one panel, because *a number a program printed* and *a number an expression
  evaluated to* are the same claim about where a figure came from.
- **No reflexion flag is drawn on the prose** (owner's ruling, 2026-10-06: "get rid of the
  yellow highlighting and notice"). The verdict still rides the turn (`TranscriptMessage.
  verdict`) but no surface reads it: no amber underline, no ⚠ after a sentence or number, no
  stray ⚠ at the bubble's end. `markdown.FlagMark` stays in the renderer, unwired. Before
  this, a `grounding` verdict marked sentences "Not in your notes" and an `arithmetic` one
  marked untraced numbers, on notes personas only.
- **Every proposal a turn staged gets its own card** (`FullBrainSurface.stagedAffordance`).
  It drew only the first: a turn staging two address corrections showed "1 of 1", and the
  second sat unseen in `staged`.
- **An inline approval's tick is a 26px box in a 44px hit area** (`InlineProposal`,
  `.ip-tick`). The `CheckIcon` sits dead center with the global `button` padding zeroed — left
  in, it widened the old 30px box and pushed a text ✓ toward the bottom-right. A merge leaf's
  chip row is centered on it (`:has(> .merge-chips)`).
- **`code_run` is a STEP view, not a bubble card** (`views/codeRun.tsx`, build plan
  `docs/archive/SHOW_THE_WORKING_PLAN.md` W2). The working is not the answer: a run's code
  belongs where the owner goes to check a number, not stacked under every reply that did some
  arithmetic. The `STEP_VIEWS` set in the registry is read by BOTH the bubble (which filters
  them out) and the step (which renders them), so a view cannot appear twice or nowhere.
  `calculate` renders the same component with an expression in place of the code — one
  component, two tools, because they are the same act. Syntax highlighting is a closed set of
  token classes the COMPONENT applies from `language` — the same highlighter as chat code
  blocks (below), so a run's code and a quoted snippet look alike; the code is tokenized into
  nodes, never rendered as markup, and a program's own output is never highlighted. The containment chips
  under a run name controls that are checked against the compose file, and `calculate`, which
  never enters the container, does not borrow them.
- **Code blocks in answers are colored** (`agent/codeBlock.tsx`; owner request 2026-10-08 —
  **the owner waived the mock-up gate for this one**: an in-place change to an existing
  element, styled from the settled `code_run` palette). A fence's language tag is read
  (```` ```py ````, ```` ```ts ````, ```` ```sh ````, ```` ```yml ````, ```` ```c++ ```` and the
  other common aliases normalize onto 18 curated highlight.js grammars via `lowlight`); a tag
  naming anything else renders plain rather than in a near-miss grammar, and an untagged block
  is auto-detected among the curated set only above a relevance floor. The grammars are a
  code-split chunk fetched the first time a block needs color, so a block renders plain at
  once and colors a beat later; a block still streaming (closing fence not yet in) stays
  plain, and a block over 60,000 characters or 2,000 lines is never colored. Color maps
  onto the seven syntax tokens (Color tokens → Syntax tokens) as `hl-*` classes; the
  highlighter's tree is walked into React text and `<span>`s — never `innerHTML` — so model-
  or repository-authored text reaches the DOM only as text. **A numbered listing gets a
  gutter**: when (almost) every line opens with a line number followed by a tab or two
  spaces (the GitHub reader's blob view, a quoted range) and the numbers run consecutively,
  the numbers render as a dim, unselectable, sticky left column (`.md-gutter`) and only the
  code is colored; a single-space or non-consecutive run (a list of data) is left alone.
  Horizontal scroll, no wrapping, and the font-scale sizing are unchanged; the block's
  `<code>` is now `display: block`, so lines take their own 1.5 pitch — left inline they
  took the bubble's prose strut and every listing read double-spaced.
- **Pictures an agent fetched for itself sit in its step** (`step_images`, a `STEP_VIEWS`
  member; owner 2026-12-05: "I don't want to see every image the agent requests", "just in the
  expanded tool info"). A JStream snapshot Jerv took to check its work renders as small
  thumbnails (180 px tall at most, each tap opening it in the in-app lightbox, never a new tab the
  API's same-site guard would refuse) inside the expanded step, never
  in the bubble. The bubble gets a picture only as an ordinary `generated_image` card, when the
  agent chose to show it.
- **A run of one tool folds into one Worked row** (`stepGroups.ts`, binding mock
  `docs/mocks/tool-groups/a-grouped-run.html`; owner 2026-12-06, twenty identical "Worked in
  JStream" rows for one scene read as spam). Three or more consecutive calls to the same tool
  become one row: the glyph and label once, then *N calls* and *k errors* (a JStream call the
  studio refused counts, though its handler ran) or *ok*. Tapped, it lists each call indented
  on a rule, led by its target in mono (for JStream the operation, `scene.create`, with schema
  look-ups dimmed as `schema · …`), a failed call tinted; each is still its own pulldown. Any
  other tool between ends the run, so the list still reads in order. A failure while the turn
  streams opens the group; a tapped inline mark opens it to its step; a reopened chat keeps it
  folded.
- **A browse step opens onto what the browser did** (`views/browseTrace.tsx`, a `STEP_VIEWS`
  member like `code_run` — binding mock `docs/mocks/browse-trace/a-timeline.html`, owner pick
  2026-10-06, A "timeline" over B "filmstrip" and C "transcript"). Above the step's sources
  rung, a rail of one rung per model turn in the host's plain words (*Clicked “Showtimes”*),
  where it landed, how long it took, and badges (*JS shell*, *1 re-found*, *1 refused*, *1 not
  run*). Dots: green ok, amber partly refused, rose failed; the host's own work is drawn
  differently from the model's — a hollow dot for the opening navigation, a ringed one for the
  closing check, which carries the answer, the host's fact check and whether the separate
  extraction ran. Inside a rung: each command with the element it acted on (`[41] button "Tue
  Oct 6"`), the timings and tokens, then the shipped Thinking/Worked chip strip reused as a
  segmented control over ONE panel — **Thinking** (the turn's reasoning; the fast loop says *No
  thinking — fast mode*), **Actions** (the exact call, colored from a closed token set the
  component applies, then what the host did with each command), **Page it saw** (a capped
  excerpt of the view the model chose from, full or changes-only). An open trace lifts the
  `.fb-steps` cap (`:has()`): a scroll pane inside a scroll pane is what the cap exists to
  prevent. **Every page- or model-shaped string is plain text** — sanitized and capped by the
  backend, put only in text nodes here, never markdown, HTML or a link. Two departures from the
  mock, both forced by the bounded payload: the *show all* link under an excerpt is not drawn
  (the full page is never stored), and the opening rung's *JS shell* badge says why the run
  needed a browser (the turn's `web_fetch` verdict, `browse_gate`) rather than a host-measured
  render wait, which nothing records.
- **Where the model stopped to use a tool, the answer says so, quietly** (`toolMarks.ts`,
  `markdown.placeMarks` — binding mock `docs/mocks/browse-trace/inline-tool-marks.html`, owner
  request 2026-10-06). A mark sits at each tool's `textOffset` (persisted `text_offset`), so a
  live turn and a reopened one place it the same. **Each mark is a row of its own** between the
  prose it interrupted (owner, 2026-10-06: a mark trailing the sentence read as part of it) — a
  break inside a paragraph splits it there; one in a heading or quote line moves to the line's
  end. No mark at offset 0 (the ledger lists it); a tool at the end of the text shown so far is
  marked at once, so the latest tool shows while the model goes on thinking (owner, 2026-10-06),
  and one past the text shown so far waits for it. Consecutive tools at one offset share a mark: the label with
  *×N* for the same tool (*Searched the web ×2*), *N tools used* otherwise; a lone `browse` adds
  its verdict (*· verified*, green; anything else rose). Text-3 on no fill with a hairline,
  sized in `em` below the prose, so it reads as punctuation; the tapped one takes the open
  Worked chip's steel tint. A tap is the owner's own act on the foot strip (`reconcileFoot`
  ownership, like tapping Worked): it opens Worked, expands the step — every step, for a group
  (the mock opened only the first; the build request asked for all) — scrolls the first into
  view and lights them briefly (`fb-flash`, a held tint under reduced motion). **A mark never
  breaks the markdown it sits in**: the offset is first moved onto a safe boundary
  (`snapBreak`) — out of an inline token, to the end of a list, and past a table, a code fence
  or display math onto a line of its own — and the mark rides a sentinel the inline renderer
  turns into the button, so the prose parses exactly as it would without it. The image-turn
  split takes the same boundary, so an image called mid-table splits after the table.
- **Every step row says what came back**, not only what was asked (`stepLedger.ts`, build
  plan `docs/archive/SHOW_THE_WORKING_PLAN.md` W1 — binding mock
  `docs/mocks/code-run/h-worked-ledger.html`). The right-hand column is one slot with one
  rule: the tool's own authored answer wins (`ToolResultEvent.result_brief` — only the
  handler knows which part of its result was the answer), else a phrase read off the step's
  STRUCTURED fields (`3 notes`, the D3 write phrase, a resolve's cast, `2 results`), and a
  failed call reads `failed` whatever the tool. Never parsed out of the result text, which
  is model-facing prose. A row with nothing on its right is a row the owner cannot check —
  and the column does not shrink: on a narrow row the label and the argument give way
  first, because the argument is what you asked and the result is what you came for.
- **A step's arguments are not its result.** The request and the verbatim payload share
  ONE disclosure, *below* what the call did — "what the agent sent". Arguments that render
  unconditionally put a JSON dump of the request above the answer to "what did this do?",
  which is the only question a step is opened for. For the same reason a batching write
  tool's inline row carries its TITLE, never its facts: the batch's subject handles
  (`e1, e1, e2 +3`) are the model's private names for one pass, and they land exactly
  where the owner looks to see what the call was about.

### The note's own thread (build plan `docs/plans/AGENT_INGEST_REWRITE.md` §3b — binding mock: `docs/mocks/agent-ingest-thread/note-thread.html`)

Every interaction about a note happens inside that note's conversation, and that
conversation is **the ordinary agent transcript** — the violet Thought chip, the steel
Worked chip, the step rows and their write rungs, the live status line above the composer.
There is no bespoke ingest view and no second idiom for the same information.

- **The stream row is a redirect.** A note whose thread is parked on an answer carries one
  chip — `3 questions` — and nothing else: no answer control, no candidate, no verb. It is
  **amber**, the open-ask register, never rose: rose is the MEDICAL domain and the row
  already wears its domain as a dot. A settled note wears no chip at all; "analyzed" is the
  quiet end state, and only the waiting state earns one.
- **The chip and the row open the same thing: the note's conversation, in Entry's main
  view.** ⟲ Twice corrected on **2026-09-14**. It used to read *"the chip is the door; the
  row is not"* — the row opened the note screen, the chip opened the thread on the Brain
  surface. The owner struck that (*"it shouldn't open in the brain chat. It should open up
  right there in the note entry chat"*), it was rebuilt as a `Thread` tab ON the note
  screen, and he struck that too, in the sentence that settles it: *"I want you to keep the
  one omnibox just like jerv. The difference is the default view of entry would be notes.
  And when you select a note, it basically loads a conversation the same as if I had swiped
  left inside of jerv and picked a different conversation."* So the row and the chip both
  **select the note**, and the conversation loads where the list was. A note has one
  destination and the chip is no longer a second door — it is the label that says why to
  walk through this one. The chip stays a full **44px box** rather than reverting to a
  small drawing: it shares a **wrapping** row with the attachment links, and an out-of-flow
  target that reaches a wrapped neighbor takes that neighbor's tap — the same reason the
  question block's candidates grow their boxes (`backend/tests/unit/test_tap_targets.py`).
- **Turn 0 is the note, frozen** — ruled in the note's own domain color, labeled as THE
  NOTE rather than as something the owner said, and with its injection fence stripped **for
  display only**. The frame is a security property the model must keep seeing whole; the
  renderer strips a matched nonce pair and leaves anything unmatched visible.
- **The question block is INERT.** When a pass ends on a question set, the answer bubble is
  followed by one row per question carrying what it blocks, the question in plain words, and
  its answer affordance — tappable candidates where the resolver had them, a field where it
  did not, and on a candidate row BOTH: **"Something else"** reveals the same field, so a
  candidate the model's own prose lost is still answerable in words. A candidate the agent
  marked as its recommended option carries a quiet steel **Suggested** pill; it is a
  hint, never a preselection. **The shape is a list, not chips** (owner's pick A,
  `docs/mocks/question-card/`): rows are numbered (a check replaces the number once the
  row holds an answer), what a row blocks reads in sans `--text-2` above the question, and
  each question's options are ONE grouped list of full-width radio rows, the detail under
  the name in `--text-2` — chips sized to their words wrapped into a ragged heap once an
  option was a sentence. The header carries the count, the "nothing here sends" line and a
  bar per question; a spent block keeps only the option each row was answered with, so a
  reopened thread reads as a receipt. It renders under the
  turn and across the full column, OUTSIDE the bubble — the same placement the sub-agent
  fan takes, and for the same reason: it is its own object rather than part of the answer's
  prose, and a ruled block inside the bubble's own border is a frame in a frame. (Not for
  room: an AI bubble is already full width; the 80% cap is on the owner's own bubble.)
  **Selecting or typing is local state.** Nothing posts, nothing enqueues, nothing
  flips a conversation state, and a chosen candidate unpicks on a second tap. This is a
  deliberate exception to the inline-component rule below, where `InlineProposal` posts its
  own outcome: there the enact IS the event, here three answers that each posted would cost
  three turns and three re-reads of the note.
- **The composer's send is the one submit**, inside a thread as everywhere else — and that
  composer is **the omnibox**, the same one every other mode uses. ⟲ For one release it was
  a composer of its own on a note-screen tab; the owner deleted that (*"You should use the
  same omnibox as everything else"*, 2026-09-14), so there is one composer in the app. A
  carry strip
  above the input reads `2 of 3 answered — rides with your next send`, and at zero
  `0 of 3 answered — answer above, or just reply` (the 0-state names both affordances,
  because at that point neither has been used) — the same shape as the calendar handoff's
  appointment pill. One send is **one user turn** carrying every answer, structured and
  paired to its question, beside whatever free text is in the box; the turn's own text
  carries **both halves**, the `Q:`/`A:` pairs and then the typed words, so the transcript
  is a complete record of what the owner did. The destination row gives way inside a
  conversation mode; **the mode row does not**, since it is the app's primary navigation,
  the only way back to capture, and — on Entry — a way back to the notes list.
- **Typed words beside a tap are NOT filed as an answer.** Free text sent alone answers the
  oldest open question — with nothing else in the send there is only one thing it could be
  answering. Beside any tapped answer it is an aside: it rides the turn for the agent to
  read and reaches no note, and the agent is told so. Pairing it with whichever question the
  taps left open would put a sentence into the owner's own note under a question it does not
  answer, and a mispaired answer is a wrong sentence in his corpus, not a cosmetic slip.
- **Sent is spent, and a frozen block claims only what the reply actually did.** The block
  goes quiet and its controls go inert the moment the send goes; a settled thread reopened
  later replays the same transcript with the block frozen in its answered state, no live line
  and no carry strip. Each row then reads back out of the reply turn's own text: the words that
  were paired to it, or — where the reply was prose alone, which answers the oldest open
  question and nothing else — that it was answered in the reply, or that it is **still
  open**. The header counts what landed rather than the size of the set. A block that says
  "answered" over a question the send left open is the worst thing on this screen: the
  agent was told the truth and re-asks exactly those questions on its next turn, so the
  screen and the assistant contradict each other in front of the one person who cannot
  check either.
- **"Spent" is dimmed by TOKEN, never by `opacity`.** An ancestor's opacity multiplies every
  color beneath it and no descendant can undo it, so a dimmed block silently re-prices every
  line inside it: R3f shipped `opacity: 0.72` on the frozen block and put four lines under the
  4.5:1 floor above — the "still open" line at 1.81:1 in light, and `--text-2`, which this
  document certifies as body text, at 3.41:1. A spent object recedes by giving up the things
  that read as controls (a raised chip fill, an accent border, an inviting head color), which
  is a statement about the controls; opacity is a statement about the words.
- **A block that cannot be answered says so, and offers nothing to tap.** The one state
  where the questions are real but their ids are not — a thread left waiting across the
  deploy that gave the question set its ids — renders read-only: every question visible, no
  candidates, no field, no carry strip, and a line saying to answer in the composer (free
  text alone answers the oldest open question, so the owner is never stuck). Disabled
  controls would be the wrong shape: a grayed candidate invites a tap that cannot work, and
  the reason nothing is offered is that nothing tapped here could be filed.
- **A send that reaches the server not at all is UN-SENT, and Stop is how the owner says
  so.** While the turn counts as in flight the composer's send IS the Stop button (the same
  control, swapped), wired to this surface's own stop, so recovery is one tap and a few
  seconds; left alone, the same thing happens when the reconnect window closes, which is the
  ceiling on being patient rather than the cost of recovering. What comes back is the whole
  send: the answers to the block, the typed words to the composer, and the optimistic turn
  itself is dropped — so the block re-arms live, holding them, over a thread the server still
  holds `waiting_on_owner`. For the length of the window the frozen block does read
  *"2 answered"* about a send that never left the device; that is the cost of showing the
  owner his turn immediately, and it ends when the window does rather than lasting until the
  thread is reopened. **Only when the server provably has nothing — and the buffer is the
  weaker half of that test.** Two things must both hold: no `X-Run-Id` ever reached the
  client, AND the optimistic bubble took no frame. The run id is the load-bearing one:
  `record_owner_reply` files the answers onto the note BEFORE `runlog.start` mints it
  (`api/agent.py`), so a run id is proof the note already has them — while a stream that
  opened and died before its first token is indistinguishable, on the buffer alone, from one
  that never left. An earlier revision of this rule tested the buffer only; that un-sent a
  committed turn, re-armed the block over a set `claim_waiting` had already consumed, and the
  owner's second send was discarded in silence while the block said it landed. Both Stop
  paths ride the one predicate now, so where the tap lands no longer decides the outcome. A
  turn that delivered even one token, or that minted a run id, keeps its errored bubble with
  the owner's words still on screen.
- **The chip is not permanent, and the thread does not expire.** The stream shows the last
  two days, so a note parked longer than that scrolls off it and loses its chip — the ask
  itself is untouched (`ask_owner` promises no nagging and no deadline), and the review
  inbox's notes tab still lists every waiting thread. The stream is the recent view, not the
  backlog; a door that never closes belongs to the surface that is a list of open things.
  ⟲ The **Chats panel** is no longer the other one: a note conversation is an ENTRY
  conversation since 2026-09-14 (`useFullBrain.MODE_AGENTS`), so Full Brain's picker no
  longer lists it — that would be the same chat behind two pickers, on the tab the owner
  said it should not open in. An older note's thread is reached through the note: Search →
  the note → **⋯ open the conversation**.

## Agent tool views (registered components, never bespoke markup)

Agent tools render rich UI — lab plots, tables, timelines, appointment cards,
confirm sheets — but **only through a closed registry of first-party
components**, never by emitting HTML, scripts, or markdown URLs (that would be the
exfiltration channel `docs/reference/ASSISTANT.md` invariant I-9 forbids, and would let
model output drive the render). The contract:

- A tool result may carry a **`view`**: a schema-validated, **data-only** payload
  naming a registered component and filling its typed slots
  (`{ view:"lab_plot", series:[…], ref_fact_ids:[…] }`). The PWA looks the name up
  in a fixed component registry and renders the vetted React component; an
  unknown name renders nothing.
- A `surface` hint (`inline | sheet | dialog`) places it: inline in the chat
  transcript, or into the **shared `<Sheet>`/`<Dialog>`** shells. **This is not a
  bespoke modal** — the component is the *content*; the modal-system rules above
  still bind. Adding a component is a deliberate, versioned design+code change
  (extend this document in the same PR), exactly like adding a tool.
- View payloads are **data, not instruction** (I-1) and **render no external
  resources** (I-9); slots are escaped by the component. Data in a view came from
  an RLS-scoped tool call, so domain firewalls hold at the source; views carry
  `fact_id`/`entity_id` refs for citation hover-cards (pointers-not-copies).
- **Interactive views never mutate directly.** A button dispatches a tool call or
  stages a **Proposal** under the session's action policy — the agent proposes,
  the pipeline disposes.
- **One view names one component** (no nested trees/dashboards; multiple views in a
  turn render as sequential inline cards), and components express **`tone`/`flag`/
  `kind` enums, never colors or hex** — the model conveys meaning, the component owns
  the token mapping.

**The registry** (starter set; spec in `docs/archive/research/self-improving-agent/G-tool-
view-components.md`). Three composable primitives hold the count down —
`data_table`, `stat_block`, `citation_card` (the shared pointer-not-copy citation
surface every view reuses). **MVP:** those three + `lab_plot` + the interactives
`record_list`, `appointment_card`, `confirm_panel`. **Standard:** `entity_card`,
`timeline`, `wiki_preview`, `med_card`, `txn_table`. **Refused** (anti-bloat, tied
to invariants): no `form` (input flows through composer/sheets/review inbox), no
`markdown`/`html`/`image`/`iframe` (I-9), no external **map tile ever**, no free
`button`/`link`, no generic `chart` kitchen-sink (purpose-built plots only), no
dashboard/layout components.

**Proxy-tile carve-out for the location domain (L3).** The "no external map tile
ever" rule above was written when location had no on-box basemap; it is
**superseded for the location domain** by the registered Leaflet tool-views
`location_map` (#3) and `place_card` (#4). These are the *sanctioned* Leaflet
tool-views: they render tiles only from the **on-box `/api/tiles` proxy**
(`leafletMap.ts`), not an external host — so the exfiltration/I-9 concern that
motivated the ban (a model-authored URL reaching a third-party host) does not
apply. The invariants still bind: coordinates are **render-only** (lat/lon enter
only the Leaflet layers via the map glue, never model-facing text or a view
caption), a GPS gap is never bridged (the trail splits into separate polylines),
and derived `place_card` stats are owner-gated. The data still comes from an
RLS-scoped, full-owner-gated tool call. No other domain gets a tile view without
its own decision; the one such decision so far is Minecraft's (`minecraft_map` below,
approved with the Minecraft map's GUI gate): its card's tiles come only from the on-box
`/api/minecraft/map/tile` route, built by the component, never from a model-authored URL.

### `generated_image` tool-view (settled in a three-way GUI review — reference mock: `docs/mocks/genimage-c-edit-aware.html`)

The in-chat card jerv shows after a `generate_image` or `edit_image` call
(`docs/archive/IMAGE_GEN_PLAN.md`, Wave G3). A registered, data-only view like every
other: the model fills `{image_id, kind ('generate'|'edit'), prompt, width,
height, model}` and **authors no markup and no URL** — the component builds the
image source as `/api/images/generated/${image_id}` and sizes the frame from
`width`/`height` so the bubble reserves space (no layout shift while the blob
loads). Tokens-only `.tv-genimg-*` classes; the card frame matches the live
`.tool-view`.

**Where it sits in the turn.** Every card a turn makes is set where its call ran in the prose
(the call's `textOffset`, snapped to the same safe boundary an inline tool mark takes), not
stacked under the answer: each picture is its own frameless media message between the prose
before and after it, and any other card (a plan, a track, a list) rides the prose bubble at
its call's point (`agent/answerRuns.ts`). A turn that drafts a plan, renders six shots and
scores a track reads in the order it happened, live and on reopen. The turn's Thinking /
Worked foot closes the last prose bubble.

Chosen **C — edit-aware before/after** (`docs/mocks/genimage-c-edit-aware.html`)
over A (result-only) and B (result + a collapsible prompt/seed/Regenerate
disclosure). A *generate* renders like A — just the sized image, a `kind` badge,
and a dimensions·model caption — but an **edit** renders the source→result link
as a draggable swipe-compare with a Before/After/Compare toggle, pulling the
"before" image from `/api/images/generated/${image_id}/source` (the owner-gated
edit-source route). C won because **`edit_image` is in scope**, so "what did the
edit do?" is the key question and the source→result provenance must be legible;
A/B render an edit no differently from a fresh generate. A and B are retained as
the record in `docs/mocks/genimage-README.md` (B/C both subsume A's generate-only
layout, so this choice still fixes the generate rendering). Owner-only (the table
mirrors `wiki_*` RLS); never a note, never RAG-indexed — a chat artifact.

**The compare is moved from a scrub bar, not the picture** (owner, 2026-12-15 — mock
`docs/mocks/before-after-sticky-scrub.html`, option C of four). Dragging on the picture
captured every touch, so a tall edit that filled the screen stopped the chat scrolling.
Now the picture is display-only (the line on it is a marker), and a pill scrub bar the
picture's width sits under it, its thumb directly below the line, with BEFORE and AFTER
at its ends. The bar is `position: sticky` to the bottom of the scroller: it floats there
while any of the picture is on screen and settles under the picture once you scroll past.
It is `touch-action: pan-y`, so a vertical swipe that starts on it scrolls too, and it
moves the line only on a sideways drag or a tap (a press the browser takes for a scroll
moves nothing). It is a keyboard slider (arrows, Shift for 10%, Home/End). The image
launcher's edit result reuses the same component in violet.

**A fresh edit reveals itself** (owner, 2026-12-15). Straight off a live render the compare
holds the live frame until both pictures load, opens on the whole BEFORE, then the wipe
glides slowly all the way across so it ends on the edit alone; a reopened edit (or Compare
picked again) opens mid-wipe. **A picture that fails to load retries** on its own a few
times, and again when the tab or the network comes back; only then does it give up to a
*Picture didn't load* notice with a Retry button. It never lays out the `<img>`'s alt text,
which for an edit is the whole instruction spilled over the card.

**Compare or Edited is one setting for every edit** (owner, 2026-12-15). Picking *Edited* (the
result alone) on any edit card shows every edit card that way, the ones already in the chat
and every later one in any chat, until *Compare* is picked on one of them. It is kept on the
device (`localStorage`, like the theme). A fresh edit while *Edited* is set hands its live
frame straight to the result, with no wipe.

### `generated_music` tool-view (owner's pick G, 2026-12-15 — reference mock: `docs/mocks/music-chat-card/music-card-g-strip-lyrics.html`)

A track jerv renders beside the turn arrives as its render (`data.status: "rendering"`): the
card wears the compose tracker's look (`tv-music tv-music-live`: the title, the bar,
indeterminate until a step lands, *Composing · 40% done* or *step 3 of 8* in the meta line, and
a **Stop** chip), polls every 2 s, and becomes the player described below when the track lands; a
stopped, failed or lost render reads as a `tv-music-note`.

The in-chat card jerv shows after a `generate_music` call (`docs/plans/MUSIC_GEN_PLAN.md`,
M5). Data-only like every view: `{music_id, prompt, duration_s, bpm, keyscale,
timesignature, seed, model, render_seconds, lyrics, language, media_type, loop_bars}`, **no URL** — the card fetches the bytes from
the owner-only `/api/music/generated/${music_id}/audio` route once, as a Blob, and plays it
from an object URL (an `<audio src>` cannot carry the owner's auth header), revoked on unmount.

**G — strip and sheet, with a lyric window** replaced A (the launcher's player row with a row
of chips), which could not fit the lyric check's chip beside its four chips and chevron on a
phone (`docs/mocks/music-chat-card/README.md` keeps A to G). The card is three parts:

- **The strip.** The music launcher's round play button (`TrackPlayButton`), wearing the
  track's cover under a scrim once there is one (the library row's `mucovered`); the
  title jerv gave the track (an older card without one shows its first style tag), and under
  it the length (*0:12 / 0:30* while it plays), the tempo, and for a sung track the lyric
  check's **badge**: *✓ 100%* in teal, *⚠ 80%* in amber when lines were skipped, *Checking*
  with a spinner while the box listens, *Not checked* in gray when it failed. A loop's line
  leads with *seamless loop · N bars*. Last, a **⋯** (*Track actions*) that opens the sheet.
- **The waveform** (`TrackWave`, the launcher's seeded decorative scrubber, 28 px, no times).
- **The lyric window** (pick G2), a sung track's only: the lines the box heard, three at a
  time through a faded mask, the one being sung centered, larger and lit, the column sliding up
  a whole line as the song plays; before the first line it rests on it, unlit, and a skipped
  line never shows. The window is one button that opens the sheet with its lyric sheet open.

The **sheet** is the shared bottom `Sheet`, titled with the track's name. Its rows: **Loop**
(sets the element's `loop`, `aria-pressed`, *On*/*Off* at the right), **Download** (*Download
failed, retry* after a failed fetch), **Add to library** (jerv's tracks stay out of the Music
library until it is pressed; the card asks the server whether the track was added, and an
added one reads *In library* with a check; a failure reads *Add failed, retry*), and **Make
cover** (then **New cover**; *Drawing…* while it runs), which draws the cover through the
Music screen's own cover path; a refusal is one rose line. Then the lyric check's panel (below)
and the details: the full prompt, key, meter and *sung · en*, the song's words when no check
lists them, seed, model and render time.

A `make_loop` result (`loop_bars` set) is the same card opened with Loop on, and it downloads
as `<tag>-<seed>-loop.flac` (the stored `media_type` picks the extension, on the Music screen
too). On the Music screen a loop's actions are Download only: New seed and Reuse would
re-render a plain track of loop length. Each card owns its `<audio>`; starting one pauses any
other card's, so tracks never play over each other. Teal is the music accent (`--mu`), as on
the launcher. Shared chats withhold it ("Track not included in shared chats"), like images.

**The lyric check** (owner's pick A of `docs/mocks/lyric-check/`, 2026-12-15;
`screens/LyricSheet.tsx`, shared with the Music screen's result card and Playback). A sung
track, not a loop, gets a pill once the box has heard it (on the chat card, inside its ⋯ sheet, the
strip's badge and lyric window reading the same check)
(`GET /api/music/generated/{id}/lyrics`, polled every 3 s while `running`): *Checking lyrics*
with a spinner while the box listens; *Lyrics 82% · 2 skipped* in amber when lines were
skipped, *Lyrics 100%* in teal when none were; *Lyrics not checked* with the reason and a
*Check again* button when the check failed. The pill opens the **lyric sheet**, a list of up
to 320 px that scrolls inside itself: section names as micro caps, each line a compact 36 px button (the rows touch, the line
centered in its row; owner 2026-12-15: 44 px rows read double-spaced and uneven) with its start time (tap seeks there), the line playing tinted teal and kept in view, a
changed line tagged *changed* with *heard: "…"* in italics under it, and a skipped line struck
through in amber, tagged *skipped*, with no time and no seek. With lines skipped, an amber
strip under the sheet says how many; on the Music screen it carries **New seed**, and on the
chat card it says to ask jerv for another take. B (ticks on the waveform) and C (word-by-word
karaoke) stay as the record in `docs/mocks/lyric-check/README.md`.

#### Canvas renders — a deliberate palette deviation, inside the image

A photo figure (`canvas` with `show: true`, `docs/plans/AGENT_CANVAS_PLAN.md`; `show_canvas`
before `docs/plans/FIGURE_TOOL_PLAN.md`) reuses this same card: it
persists as a `generated_images` row stamped `provenance="canvas"`, so it renders through
the component above with the origin caption "drawn on the canvas" and no seed line, exactly
like a grabbed frame. **No new component, no new payload shape.**

What *is* new, and is recorded here because it deviates from the palette rules above: the
marks drawn INSIDE that image do not obey the UI contrast assumptions. The model still
authors meaning, never color — canvas ops carry a `tone` enum (`auto | danger | warn | info
| ok | accent | neutral`) and hex is rejected at the op boundary, so I-1 holds. But the
renderer resolves those tones over an arbitrary photograph rather than over `--surface`, and
the muted accents (`--rose` and friends) are tuned for chrome on a flat ground: on a busy
photo a 3px `#CF8A8F` stroke and dark label text are both close to invisible.

So the annotation layer adds two affordances the UI itself must never need:

- a **dark outer stroke** under every accent stroke (halo), and
- a **`--surface`-tinted backing plate at ~85%** behind label text.

On a photo both are always painted. On an old blank **sketch** (a figure opened before
pages existed) they are actively harmful — a dark plate behind dark text is worse contrast
than no plate — so the compositor paints neither, and `tone: auto` resolves to near-black
instead of rose. On a canvas **page** the marks are drawn by `draw/page.py` in the page's own
theme: `tone: auto` takes the theme's ink, `neutral` a theme gray, the plate is the theme's
ground and the halo a shade darker or lighter, so a dark plate never sits behind dark text;
the accent tones keep their colors on both themes. A filled rect stays an ~18% tint, never opaque,
because the point of boxing a thing in a photo is to keep seeing it.

#### Canvas pages — one frame, not two

A canvas page (`docs/plans/FIGURE_TOOL_PLAN.md`; `render_html` until F2, `docs/plans/AGENT_CANVAS_PLAN.md` §3b) reuses the same card again: model-authored
HTML + CSS goes to the egress-free `htmlrender` sidecar and comes back as a `generated_images`
row stamped `provenance="html"`, captioned "rendered page", no seed line. **No new component, no
new payload shape** — and, as with the canvas, the model authors no markup that reaches the DOM.
The PWA receives pixels, so I-1 holds by construction rather than by validation.

Two rules exist because the app already frames what it is handed, and a render that carries its
own frame reads as a bug:

- **The page ground is a token, not a model choice.** The sidecar knows two grounds by NAME,
  `dark` and `light`, and they are exactly this sheet's `--surface` values. The card paints
  `--surface` behind the image, so a matching ground makes the render sit flush; a ground merely
  *close* to it draws a visible second rectangle. A color string is never accepted for it.
- **The image is measured, not padded to a guess.** Height is omitted by default and the page is
  shot at its own content height, so a short card is short. A guessed height leaves a band of
  empty ground inside the frame, which is the same second-rectangle failure by another route. The
  gutter is the page's (`pad`, default 28) so the markup needs no padded outer `<div>` either.
- **A widget's card runs edge to edge.** A widget renders with `bleed`: when its markup is one
  element painting its own ground (a background color or image, or a picture), the sidecar drops
  the gutter, since around a dark photo card it was a band of `--surface` that read as a frame
  once the picture opened full screen on the black `Lightbox` (owner, 2026-12-29). Bare text or
  several blocks keep the gutter. `widget.tool` tells Dave to pad the card's text himself.

The tool contract states the matching rule for the markup: no outer border, panel, radius or
shadow around the whole page. Inside that, the render is free — it is an image, and unlike the
canvas layer above it sits on a flat known ground, so it needs neither halo nor backing plate.

### `narration_lines` tool-view (no mock gate: the document card's head and the music card's one-player rule, no new pattern)

The narration lines one `video_assets` call recorded in the owner's voice
(`agent/views/narrationCard.tsx`). Data-only slots `{manifest_id, lines: [{name, text,
duration_s}]}`, only the lines that call spoke, so a later call that keeps them never shows them
twice. The head is a teal mic tile, *Narration · N lines* and the total length; each line is a
row with a round play button, its words and its length, the playing row in the teal tint. One
hidden `<audio>` per card fetches a line from the owner-only route by manifest id and name
(`GET /api/videos/assets/{manifest_id}/narration/{name}`, never a digest), and starting a line
pauses whatever other chat card was playing, a music track included (`views/chatPlayers.ts`,
shared with the music card); a paused line resumes where it stopped. A recording of more than
four lines folds in the chat like a long document (owner 2026-12-22: a 35-line news briefing
filled the chat): the first two rows show, then the document card's *Show all N lines* toggle,
and folding away the playing row pauses it. On the Artifacts shelf the whole recording is ONE audio glyph
card (key `narr:<manifest_id>`, a mic glyph, no waveform) titled by its single line or *N
narration lines · first line*; tapping it opens this card with every line shown. A share withholds it ("Narration not
included in shared chats").

### `generated_video` tool-view (no mock gate — `docs/plans/HTML_VIDEO_PLAN.md` §6: a player card in `generated_music`'s mold, the owner asked for no UI design work)

The in-chat card for a `generate_video` render (`agent/views/videoCard.tsx`). Data-only like
every view: the V1 status dict `{video_id, title, status, progress, frames_done, frames_total,
duration_s, width, height, fps, size_bytes, source_size_bytes, quality, recipe, error}`, **no
URL** — the card builds `/api/videos/${video_id}/video`, `/download` and `/poster` itself. Unlike a track, the MP4 plays
straight from the route (a native `<video controls playsInline>` with the poster; the route
answers Range, so iOS seeks), not through a Blob: a video is too large to hold whole.

A **ready** video is the player full width, then the title, one meta line (length, size
`W×H`, file size, *draft* or *full quality*), and the music card's chips: **Download** (a link
to `…/download` with `download`, named from the title), **Share** (a JShare link through `POST …/share`, handed
to the phone's share sheet, else copied, *Link copied*; a failure is one rose line), and on a
draft **Render full quality**, which posts `…/full-quality` and follows the NEW render's
progress in place. While **rendering**, the task card's progress bar (`.tv-task-bar`) reads
*Rendering N% · frame i of n* and polls `GET /api/videos/{id}` every 2 s until ready or failed,
then swaps the player in; a run of missed polls reads *Lost track of the render* but keeps asking
every 15 s, and at once when the app comes back, so a render the phone lost while the PWA
resumed finds its card again (only a deleted row, a 404, stops it); a hidden app asks nothing. A **failed**
render is one rose line with the server's reason, and no actions. A render too heavy to stream
plays a lighter re-encode while its original is kept: the meta line's size then reads *12.0 MB
stream* and the chip *Download original · 371 MB*. Shared chats withhold it
("Video not included in shared chats"), and the Artifacts panel lists it as a video.

**While `make_video` is still running** (before its card lands), the turn shows the live
render card `VideoRenderStatus` (owner 2026-12-19, pick *D, expanding to B* of the
`render-progress-mocks` set), not the generic counted status row. Collapsed it is a pill
(`.fb-vrender-pill`, `--surface`, `--r-pill`): the frame the render has reached as a
56×32 thumbnail rounded into the pill's left end (a spinner before the stills arrive),
*Rendering · **0:14 of 0:53*** (or *Starting the render*, *Finishing the video*, or a bare
percent with no frame rate), a `--steel` bar under it, and *~2m left* in `--text-2` once a
rate is read (after 4 s). The pill is one button (`aria-expanded`); tapping it opens the same
button into a monitor (`.fb-vrender-mon`, `--r-card`): that frame at 16:9 with a *Rendering*
badge (a blinking `--rose` dot) and a mono timecode on `--scrim` chips, a filmstrip of the 8
stills under it (gray and dimmed until the render passes each, then in color, under a
`--steel` playhead), and *Frame i of n · N%* with the time left. Tapping the picture closes
it. A screen reader hears a hidden status line that changes every tenth of the way, not the
ticking text. Reduced motion stops the dot, spinner and sweep.

### `video_analysis` tool-view (settled in a GUI review — binding mock: `docs/mocks/analyze-video-approved.html`)

The in-chat card jerv shows after an `analyze_video` call (`docs/archive/VIDEO_ANALYSIS_PLAN.md`,
Wave 4). A registered, data-only view: the model fills `{attachment_id, source
('chat'|'note'), media:'video', filename, summary, duration_ms, frames:[{t_ms,
caption, thumb_id}], transcript:{text, words:[{text,start_ms,end_ms,confidence}]}|null}`
and **authors no markup and no URL** — the component builds the media source from the
id + source (`/api/chat-attachments/${id}` for jerv's tool, `/api/attachments/${id}`
for a note). One `<video>` drives **one shared clock** across a **filmstrip scrubber**
(the sampled frame thumbnails ARE the timeline — tap a frame to seek, the active frame
lifts and the strip auto-scrolls to it; a live "now" line under it shows the active
frame's caption) and two tabs — **Summary** and **Transcript** (the approved
`AudioTranscript` reader, reused verbatim: confidence-gradient words, steel-pill
karaoke, tap-to-seek). The Transcript tab is omitted when the clip has no speech (then
no tab bar, just the summary); the filmstrip is always shown when there are frames.
Tokens-only `.tv-vid-*` classes; the Transcript tab reuses `.atx-*`.

Chosen **D — combined** (filmstrip scrubber + tabs) over A (filmstrip), B (moment
feed), and C (tabs), with the owner's edits: **no Frames tab**, the Transcript tab
reuses the audio-transcript card, and — after owner review — **no Moments tab**: the
horizontal filmstrip is the only timeline (the vertical moment feed was redundant with
it + the now-line + the Transcript), so per-frame "said" snippets are dropped (the full
speech lives in Transcript).

**Thumbnails + the firewall.** The frame stills are real, but a frame JPEG is a
content-addressed blob with **no per-blob domain firewall**, so it is never served by
raw sha. Instead the `analyze_video` tool **caches its result on the chat-attachment
row** (`turn_attachments.analysis`, migration 0084 — which also makes a re-ask free),
and the thumbnail endpoint `GET /api/chat-attachments/${id}/thumb/${thumb_id}`
validates the requested `thumb_id` against THAT row's stored frame list **under the
attachment's domain scope** (`TurnAttachmentRepo.frame_thumb`, RLS): a sha that isn't
one of the attachment's analyzed frames — or any frame of an out-of-scope attachment —
is a 404, so the firewall (invariant #3) holds and no URL rides the payload (#9). The
component builds each thumbnail src from `attachment_id` + `thumb_id` exactly as it
builds the media src. The same shape supports a future note-attachment card
(`source:'note'`) once a note thumbnail route validates against `attachment_extracts`.
Owner-facing chat artifact; never a note, never RAG-indexed.

### `weather_card` tool-view (settled in a four-way GUI review — reference mocks: `docs/mocks/weather-view/`)

The in-chat card jerv shows after a `weather` tool call — the glanceable replacement
for the old web-search-and-scrape-into-a-markdown-table weather flow. A registered,
data-only view like every other: the model fills
`{place, as_of, tz, range:('today'|'week'), alert:({event, tone:('warning'|'watch'|
'advisory'), headline, more}|null), now:{temp_f, feels_f, feels_hi_f, feels_lo_f,
cond, is_day, label, humidity, wind_mph, wind_dir}, hi_f, lo_f, hours:[{label, temp_f,
feels_f, cond, is_day, pop, wind_mph, wind_dir}], days:[{label, cond, hi_f, lo_f,
feels_hi_f, feels_lo_f, pop, wind_mph, wind_dir}]}` and **authors no markup, no URL, and
no color** — `cond` is a closed enum (`clear|partly|cloudy|rain|storm|snow|fog`) and
`is_day` a flag the component maps to an **inline SVG glyph + token** (the night variants
for clear/partly skies live in the component, not the payload). Tokens-only `.tv-wx-*`
classes; weather is non-personal jerv info, so the card rides the **steel** info accent
and a high heat index reads **amber** (the warn tone). Every `feels_*` value is the **NWS
heat index** computed on-box from temperature + humidity (the figure a Heat Advisory turns
on — the same Rothfusz math `weather_history` uses, shared via `jbrain.web.heatindex`),
never Open-Meteo's own apparent temperature, which read a few degrees under. `feels_f` is
the current heat index; `feels_hi_f`/`feels_lo_f` are the day's **peak/coldest** heat index
(reduced from the hourly series) — the heat-advisory number a raw high/low hides (at dawn
"feels 88°" reads mild on a day the afternoon heat index tops 110°). The component owns the heat-tone decision, not the model:
a current feels-like ≥ 100° reads amber, and when the day's peak feels-like clears that
warn line **above** where it feels now the hero surfaces a **"Feels like up to N° today"**
callout (the week list flags each heat day's peak instead). The optional **`alert`** slot
is the card's one official watch/warning surface — the governing active **NWS** alert for
the place (the same feed the hurricane card reads, but kept for **every** event kind, not
just tropical, so a Heat Advisory shows on the ordinary forecast). It banners atop the
card: a `warning` reads **rose** (danger), a `watch`/`advisory` **amber** (caution), with
`more` folding any other active alerts behind it. `null`/absent off-box or where NWS
doesn't cover the point (non-US), so the forecast always renders. The card frame matches
the live `.tool-view`.

Chosen **A — hero + hourly strip** (`docs/mocks/weather-view/weather-a-hero-strip.html`)
over **B** temperature curve (`lab_plot`-style SVG — most distinctive, heaviest new
component), **C** compact dossier rows (the `data_table` upgrade — most complete,
tallest), and **D** segmented Now/Hourly/Rain-&-wind facets (the settled segmented-tasks
pattern — compact, but hourly numbers a tap away). A won as the lowest-friction answer to
the literal "what's the weather now → midnight" question: a big current-conditions hero
(place · time, temperature, condition glyph, feels-like, H/L, wind) over a finger-
scrollable hourly row (time · glyph · temp · precip %), reading in one glance. B/C/D are
retained as the record in `docs/mocks/weather-view/README.md`.

**Two ranges, set by the tool's `range` param (`today` | `week`).** `today` (default) is
the hero + hourly strip above. `week` keeps the same hero and swaps the strip for a
**daily list** (`docs/mocks/weather-view/weather-a-week.html`): one row per day —
weekday (first reads "Today") · condition glyph · precip % · a **temp-range bar scaled to
the week's own min/max** (a steel→amber fill, so the warm and cool days read at a glance)
· the day's high/low. The component picks the layout from `range`; only the matching
detail list (`hours` or `days`) is populated. Open-Meteo gives a usable daily forecast to
~16 days; the tool exposes a 7-day week and deliberately offers **no month-or-longer
outlook** (climate-normal territory, not a forecast — jerv falls back to a web search if
asked). The daily list reused the established list paradigms, so it shipped without its
own mock round (owner call).

**The location firewall holds at the tool, not the view.** A named place is forward-
geocoded by name; the owner's "here" fix is resolved to a nearest-city **name** on-box
(the offline geocoder) and only that public name is geocoded — so the coordinate that
reaches Open-Meteo is a city center, the same coarseness as naming the city, never the
precise fix. Coordinates never ride the data-only payload (#9). Owner-facing chat
artifact; never a note, never RAG-indexed.

### `hurricane_card` tool-view (binding mock: `docs/mocks/hurricane-view/hurricane-combined-tabs.html`; build plan `docs/archive/HURRICANE_TABS_PLAN.md`)

The in-chat **tabbed** card jerv shows after a `weather` call with `when: storm` (the `hurricane` tool before T1). A persistent
storm hero + an official watch/warning banner sit above a tab bar: **Timeline** (the
local hour-by-hour wind/gust/rain strip), **Track** (the forecast cone + path), and
**Impact** (the hazard grid). A registered, data-only view like every other — the model
**authors no markup and no color**; every enum maps to a glyph + token in the component.
The **Track** tab draws the storm on **real map tiles** (the on-box `/api/tiles` proxy,
via Leaflet — pannable/zoomable), so this card is the **scoped exception** to the no-URL /
no-raw-lat/lon rule (#9): its geometry carries real coordinates (the public NHC track +
cone, plus the city-center `you` pin — never the owner's precise fix), and it carries one
URL — `nhc_url`, the storm's public NHC graphics page. The shape (full schema in
`docs/archive/HURRICANE_TABS_PLAN.md` §2):
`{place, as_of, active_count, coverage, storm:{name, kind, cat, sustained_mph,
sustained_level, gust_mph, gust_level, pressure_mb, pressure_level, moving},
distance_mi, bearing, proximity, alert, track[], cone[], you, nhc_url, timeline[],
arrival, impact}`.

- `kind` is a closed enum (`hurricane|typhoon|tropical-storm|tropical-depression|
  subtropical-storm|subtropical-depression|post-tropical|potential|low|cyclone`); `cat`
  is the Saffir-Simpson number ("1".."5"), the badge when it applies, else the kind label.
- `sustained_level`/`gust_level`/`pressure_level` are **computed** severity tiers
  (`low|moderate|high|extreme`, same enum as `impact.*.level`) so the Storm-stats
  gauges track the real vitals rather than a fixed decoration; the component maps the
  tier to a gauge fill + tone (movement is a heading, so it shows no gauge).
- `proximity` (`near|regional|distant`) is a **computed** how-close tone (amber caution
  when `near` + threatening, else steel info).
- `alert` is the **official NWS watch/warning** for the place (`{level: warning|watch,
  kind, event, headline}`) or `null` — the **only** legitimate watch/warning surface. A
  real `warning` is the one case the card shows the **rose danger** banner (a watch reads
  amber); the headline renders as **escaped text content only**, never markup.
- `track[]`/`cone[]`/`you` are geometry in **real `{lat, lon}`** (the track points also
  carry `label`/`cat`/`past`); Leaflet frames and draws them on the tiled basemap. The
  track + cone are public NHC data; the `you` pin is the geocoded **city center** (`hit`),
  the same coarseness the projected pin already revealed — never `ctx.here`. This scoped
  #9 relaxation is documented in `backend/.../hurricanetools.py`.
- `nhc_url` is the storm's **public NHC graphics page** (keyed by the feed's `binNumber`,
  e.g. `graphics_at2.shtml`) shown as a "National Hurricane Center forecast" link, or `""`
  when the feed carried no slot.
- `coverage` is `us` (NWS served the point → timeline/alert/impact present) or `global`
  (the point is outside NWS coverage → hero + Track only; the component hides the empty
  Timeline/Impact tabs). `timeline[]`, `arrival`, and `impact` are NWS-derived; `impact.surge`
  is the NHC banded estimate. Tokens-only `.tv-hu-*` classes; the frame matches `.tool-view`.

**Honesty boundary.** Official watches/warnings come only from the NWS `alert` slot
(US & territories); the card never invents one and shows no banner when `alert` is null.
Surge is a **banded** estimate, and arrival/impact **timing is approximate** (derived
from the local forecast crossing TS/hurricane-force thresholds, not official onset
grids). The `.tool` prose binds the model to those limits and to **never** issue an
evacuation instruction from the card — evacuation follows official orders. (This
supersedes the v1 "position + strength only / never rose" framing: the rose banner is
now legitimate *because* it is NWS-sourced.)

**The location firewall holds at the tool, not the view.** The NHC active-storm + GIS
track/cone feeds carry **no** location (queried by storm identity). The two coordinate
egresses — the NWS API (alerts + gridpoint) and the NHC surge MapServer — receive only
the **geocoded city center** (`hit`), the same coarseness `weather` already sends to
Open-Meteo, never the owner's precise fix (`ctx.here`); the surge query fires only for
an in-coverage US point. Map geometry is projected on-box, so the most an inversion of
the `you` pin against the public track coordinates can recover is that city center.
Owner-facing chat artifact; never a note, never RAG-indexed.

### `minecraft_map` tool-view (binding mock: `docs/mocks/minecraft-map/a-full-bleed.html`, state *Chat card*; plan `docs/plans/MINECRAFT_BEDROCK_PLAN.md` §P3)

Minecraft_Dave's map card: a live, pinchable piece of the box's Minecraft map inline in a
chat reply, from the PWA-only tool `mc_show_map`. It is the same map component as the full
screen (see "The Minecraft map" below) — the tiles, markers, labels and scale bar come from
one shared renderer (`frontend/src/screens/minecraftMapDraw.ts`) — at chat-card size.

**The tile carve-out (owner-approved with the map's GUI gate, 2026-10-11).** The Agent tool
views refuse map tiles except the location domain's on-box proxy, and no other domain gets a
tile view without its own decision. This is that decision for Minecraft: the card is a
registered view, the model fills **only data slots**, and it authors **no URL**. The
component builds every tile request itself from the on-box route
(`/api/minecraft/map/tile/{dim}/{zoom}/{x}/{z}.png?slot=`) and its overlays from the owner's
own `/api/minecraft/map/*` and `/api/minecraft/timeline` routes. A URL-shaped field in a
payload is never read. The plan's catalog had `minecraft_map` returning an image artifact;
this live component replaces that.

- **Slots** (`{slot, world, loaded, dim, center:{x, z}, zoom, overlays:{trails, deaths,
  structures, players, beacons, gates}, focus:({kind, label, x, y, z, at, cause, killer}|null),
  overworld:({x, z}|null), trail:({player, gamertag, from, to}|null)}`):
  - `slot` is `slot1`–`slot9`, or nothing renders but *This map can't be shown*;
  - `dim` is a closed enum (`overworld | nether | the_end`), and `focus.kind` another
    (`death | player | place | structure | spot | gate | beacon | scan | villager | pet`) that
    the component maps to its own glyph — a `gate` or `beacon` is found in the box's own
    `/map/markers` record by where it is, and drawn selected; a `villager` (its job's disc,
    the job read from the label's first word) or `pet` (a paw tile) is where a finder found it,
    said *as of the world's last save*, and **expand** opens the full map with the Villagers or
    Pets layer on (both are off there by default);
  - coordinates are clamped to the world's ±30,000,000 and `zoom` to the tile route's −3…4
    (−3 is 8 px per block, 0 one per block, 4 one per chunk);
  - labels are cut to 40 characters and rendered as text;
  - unknown overlay names are dropped.

  The tool checks and clamps the same slots before the box is asked anything, so a bad slot
  never reaches the view.
- **Defaults the tool resolves:** the loaded world; for `death` with no coordinates the chat
  player's newest death in that world's travel log; for `player` where they were last seen;
  for `place` the saved place by name. With no focus, the center is the player's last spot in
  the dimension, else world spawn. Overlays default to the player's trail, deaths and
  structures.
- **Layout** (tokens only; the frame drops the generic tool-view padding):
  - a header: the map glyph, *Castle Hill · Nether* and *Biomes*, with a 44-px **expand**
    button;
  - a 220-px map: the biome tiles, explored over the survey, the trail, deaths, located
    structures (clustered under 40 px), the focus on top with its label, and the scale bar
    with **N↑**;
  - the honest status line (*Loading the map…*, then the full map's words: *Live · N on ·
    Up to a minute behind the world*, *Server stopped*, *{world} isn't loaded*, *Box
    unreachable*);
  - what it shows: icon, title (*BlockyFox burned in lava*), when and where, *X · Y · Z* with
    **Copy X Z**, and in the Nether *Overworld side: X ×8 · Z ×8*;
  - overlay chips **Trail · Deaths · Structures · Players · Beacons · Gates** (36 px, with a
    44-px hit area);
  - a one-line legend: *Explored · Satellite survey*, then the glyphs shown.
- **Gestures** (C's chat-card rule, kept for A): **one finger scrolls the chat**
  (`touch-action: pan-y` on the map), **two fingers pinch** the card, ctrl+wheel (a trackpad
  pinch) zooms, and a plain wheel scrolls the chat. A tap on a structure or death shows its
  coordinates in the card, a tap on a cluster zooms in, and a tap anywhere else (or
  **expand**) opens the full Minecraft map on the card's slot, dimension and zoom, with the
  focus marked and its point read. Back from there returns to the Minecraft screen, then the
  chat.
- **Fair play:** the card is owner-only (the tool is never offered in game, and refuses a door
  turn), so its Structures follow the owner's tier and show everything the server located. A
  player-facing map is the share link of plan §M8, not this card.
- **Sizes:** the map box is the map component's (`.mc-map-card`, under the `.mc-map*`
  absolute-size exemption); the card's words, chips and buttons (`.tv-mc-*`) use the type
  tokens and scale with the text size.

### `chart` & `lab_chart` tool-views (settled in a three-way GUI review — reference mock: `docs/mocks/chat-charts/c-tabbed-card.html`; build plan `docs/archive/CHAT_CHARTS_PLAN.md`)

The in-chat **interactive time-series chart** — the answer when a "chart / graph / plot
this over time" or "show my lab trend" question is better read as a shape than a wall of
numbers. Two registered, data-only views over one shared **`InteractiveChart`** engine
(SVG, X-axis **pinch/wheel zoom** + **drag pan** + tap-to-scrub readout + reset — the
numeric analog of the Leaflet `location_map` zoom/pan; `touch-action: pan-y` so a chart
never traps vertical scroll). The model authors **no markup, URL, or color** — it fills
numbers + closed enums only (invariants #1/#9):

- **`chart`** (generic) — `{kind:('line'|'area'), unit, x_kind:'time', title, sub,
  series:[{label, key?, points:[{x:epoch_ms, y, flag?}]}], y:{min,max,ticks:[…]}}`. The component
  owns the palette from the categorical token order (the general domain reads **steel**).
  **Multi-series:** more than one `series` entry overlays several lines on one card — a legend
  appears, each line is colored by its `key` (0→steel…5→amber, component-owned), the y-scale spans
  every series, a tap reads all lines at the selected date, and the Table/Stats tabs go per-line
  (one column / one tile each). The retired `render_chart` emitted this when handed
  `series:[{name, points}]`; no tool produces a `chart` now, and the view stays so old chats
  still render (a new chart is a `canvas` page). Single-series and
  `lab_chart` render exactly as before (flag toning + reference band are single-series only).
- **`lab_chart`** — `chart` + `ref:{lo,hi,label}` (the reference band, drawn as a
  `--green-tint` zone with a dashed edge) and per-point `flag ∈ {normal,low,high,critical}`
  (a closed enum the component tones: **amber** low/high, **rose** critical). Health-domain,
  so the card reads **rose**; every draw carries a `fact_id`/`note_id` ref (pointers-not-
  copies) for the Table view and citation. Superseded / preliminary draws are excluded from
  the plotted current series (marked in the Table), matching `read_labs`' own prose rule.

Chosen **C — tabbed multi-view card** (`docs/mocks/chat-charts/c-tabbed-card.html`) over
**A** answer-first card → fullscreen explorer (the `location_map` pattern — calmest
transcript, zoom behind one tap) and **B** direct-inline-manipulation (the chart *is* the
bubble — fewest taps, but a taller bubble and gestures sharing the scroll surface). C
reuses the settled `hurricane_card`/`weather_card` tabbed-card paradigm: one inline card
with a compact headline (current value · delta, the delta in neutral `--text-2` whichever way
it moves: the card can't know which direction is good, so the mocks' green/red is not used)
over a **Trend · Table · Range** tab row
(the generic card's third tab is **Stats**). **Trend** is the zoom/pan chart + the scrub
readout; **Table** is the raw rows (date · value · ref · flag · source); **Range** (lab
only) gauges each recent reading against the reference band so the in-range judgment is
glanceable; **Stats** (generic) is a min/max/avg/change grid. The chart mounts on a fresh
node each time the Trend tab is shown, so pointer listeners never double-bind. C won for
surfacing the raw rows and the in-range read **without leaving the bubble** — the lab case
wants the number and the range beside the shape — while keeping the house tabbed-card
frame. A and B are retained as the record in `docs/mocks/chat-charts/README.md`.

**The safety frame binds the view, not just the tool.** A `lab_chart` shows *what the
record says* — values, reference range, flags, dates, cited — never a diagnosis or a
recommendation (it inherits `read_labs`' rule). RLS holds at the tool that produced the
data (a non-health scope reaches no lab rows and emits no `lab_chart`); the view is a
render of an already-firewalled read. Tokens-only `.tv-cc-*`/`.tv-plot-*` classes; the
frame matches the live `.tool-view`. Owner-facing chat artifact; never a note, never
RAG-indexed.

### `bar_chart` tool-view (settled in a three-way GUI review — binding mock: `docs/mocks/bar-charts/c-tabbed-card.html`)

The categorical sibling of `chart`: the answer when a "how many X by Y", "compare X across
Y", or "which Y has the most X" question is a **breakdown or ranking**, not a value over
time (counts per month, notes by domain, top tags). One registered, data-only view; the
model authors **no markup, URL, or color** — it fills labels + numbers only (invariants
#1/#9): `{title, unit, domain, stacked?, categories:[{label, note?}], series:[{name, key,
values:[…]}]}`. One series draws one bar per category; several series draw **grouped**
(side-by-side) or **stacked** bars. Each series is colored by its **`key`** (0→steel,
1→rose, 2→violet, 3→teal, 4→green, 5→amber) — a component-owned index into the domain
accents, assigned by the producer, never a model hex; the palette caps at six series. The
bar canvas is zero-baselined (the axis only dips below zero if a value is negative); a
value label rides each single-series bar and each stacked total.

Chosen **C — tabbed multi-view card** (`docs/mocks/bar-charts/c-tabbed-card.html`) over
**A** answer-first card → fullscreen explorer and **B** direct-inline ranked horizontal
bars, mirroring the `chart`/`hurricane_card`/`weather_card` decision so the bar view reads
as one system with the line view. One inline card: a total headline over a **Chart · Table
· Stats** tab row. **Chart** is vertical bars with a **grouped↔stacked** toggle (multi-
series) and a tap-a-bar readout (value · per-series split · share of total · the category's
`note` citation when present); **Table** is the raw counts (category · per-series columns ·
total · source); **Stats** is a total/biggest/smallest/mean/peak-share grid plus the top
series. B was the strongest for a pure ranking but the weakest for grouped/stacked multi-
series; A hid the raw counts behind a tap the line view already settled against. A and B are
retained as the record in `docs/mocks/bar-charts/README.md`.

Produced by the retired **`render_bars`** (2026-12-15); no tool emits it now, and the view
stays so old chats still render their cards. It was a **general-domain** artifact for a
breakdown the model assembled itself, with no `fact_id` refs.
Tokens-only `.tv-cc-*`/`.tv-bar-*` classes; the frame matches the live `.tool-view`. Owner-
facing chat artifact; never a note, never RAG-indexed.

### Past chats in the chat (record: `docs/archive/CHAT_SEARCH_PLAN.md` — binding mock: `docs/mocks/chat-panel-tabs/`)

jerv may look in the owner's earlier chats only after he says yes, and the yes is given where jerv
asked (owner 2026-12-21: "Get rid of the search pill. If the request is asked, just do an inline
approval component"). ⟲ It was a pull-up *Past chats* sheet that opened by itself, with a pill in the
composer foot to reopen it (`docs/mocks/chat-search/`, now the record only).

- **The card** (`past_chats_ask` view, `PastChatsAsk`, `.pc-card`) sits in jerv's turn where it
  asked: the plan card's head (icon tile, *Search your past chats?*, an amber *Needs your OK* chip),
  what jerv will look for, and three full-width choices each naming its reach on a second line:
  **Allow** (*This reply only*, the accent button), **Allow for the rest of this chat** (*Until you
  press Stop*) and a bare **Don't allow**. **Continue** shows when the reply an answer allows never
  started; *Expired*, *Didn't finish* and a chat with a public link each say in a sentence what to do.
  A refused answer shows its reason under the choices and keeps them.
- **The receipt** (`.pc-receipt`) is what an answered ask folds to: one line, *Allowed for one
  reply*, *Allowed for the rest of this chat*, *Allowed, then stopped*, *Not allowed · searched
  nothing*, *Replaced by a newer ask* or *Expired without an answer*. On the chat's newest ask it
  carries **Stop** while the grant holds, or **Ask again** after a Don't allow, which sends *Search
  my past chats for …* as the owner's message. An older ask's receipt reads its answer once from the
  box; where jerv can't ask (a note thread, a share page) it only says what was asked.
- **No pill, no pop-up.** Nothing in the composer foot is about past chats.
- **Future chats can search this one** is a settings switch row that saves at once. It is in the
  chat panel's Settings tab, in the sheet a Chats row's *scope* button opens, and above **Start** in
  New chat while Jerv is picked, and only on a chat others could ever search. A barred one wears a
  crossed magnifier in its Chats row. Settings also shows the grant (*Asks first*, *Needs your OK*,
  or **Stop**); it can take a grant back but never gives one.
- **What was found** stays out of the chat: the reply answers, and its *Looked in past chats* step
  says jerv looked (owner, 2026-12-21: "maybe hide the list unless the agent wants to see one?").
  When he asks to see a list of chats, jerv shows the few that fit as a `past_chats_results` card, *From your past
  chats*: a 52px row per chat (title, then the day and his first message in it), its words on the
  same edges as the lines between rows, each opening that chat as an ordinary chat. Back returns to
  the chat he came from, as it does from a helper's (owner, 2026-12-22). A list stored
  without `shown` is never drawn. A chat since deleted keeps its row,
  without the chevron. Share pages withhold the card.
- **A past chat jerv names** is an inline link in the reply (`.md-chat`: a chat glyph and the title,
  underlined, in the text's own color), written `[title](chat:id)`; a tap opens that chat and back
  returns here. On a share
  page, or once that chat is gone, it is the bare title. Copy takes only the title.

### Shared pads (plan: `docs/archive/SHARED_PADS_PLAN.md` S3 — binding mock: `docs/mocks/shared-pads/`)

Named notes several chats share, all in `frontend/src/agent/SharedPads.tsx`.

- **A chat's row.** A root Jerv chat's Settings tab has a *Shared pads* row (*Off*, or *On · N in
  use*) whose sheet holds a switch, off by
  default and disabled under a public link. Turning it on gives every pad without a mode here
  Edit; a pad made later starts Off. On, a row per pad gives its initial, size and an
  **Off · Read · Edit** `PickOne` bar ("Pick-one control"), its initial colored by the mode
  (Edit green, Read steel, Off muted), then *All pads · Open*.
- **All pads sheet.** It opens from that row, from Server settings → Assistant → *Shared pads*,
  from a receipt, and from the Artifacts tab. The list shows *N of 12*, then a row per pad:
  name, size, chats, *loads its top*, and the last change by chat title or "by you". Below it are *+ New pad* and *Recently
  deleted*, which has *Bring back*.
- **One pad.** A pad has **Text · History · Chats** tabs.
  - *Text* is the monospace listing. A green rule marks the lines of the top. A marked block
    is an amber box headed *From outside · date* with *Clear mark*. Below are Edit (a
    textarea saved against the version read), Rename, a two-tap Delete, and *Load the top into
    chats* with − and + for its length.
  - *History* lists each version and who made it. Tapping one shows its diff, or its text
    when no earlier version is kept, and offers *Restore*.
  - *Chats* lists the chats that may use the pad and their mode.
- **Receipt** (`shared_pad_receipt`, withheld from shared chats). It shows the pad's initial,
  *what name*, then detail, a *marked as from outside* note when it applies, and the version.
  It has **Open** and **Undo**. Open reads the pad, where Rename lives too (owner, 2026-12-23:
  a just-made pad's *Rename* hid that it opened the pad). A pad Jerv just made has its Undo
  delete the pad.
- **Artifacts tab.** Above the chat's own *Pad* rows, *Shared pads · N* lists the pads this
  chat may use (switch on, mode Read or Edit): initial by mode, name, *Edit* or *Read* and
  size. A tap opens that pad in the All pads sheet. A chat with pads off shows no row.
- **Context sheet.** Under the live view, *Shared pads, every turn* lists the pad list and
  each loaded top with about how many tokens it costs.

Pad text reaches the DOM as text only.

### Future tasks in the chat (plan: `docs/plans/FUTURE_TASKS_PLAN.md` §6, §8 — binding mocks: `docs/mocks/future-tasks/` E, F, G, H)

A future task is work jerv books in a chat for later; when it comes due jerv takes one turn there.
In the chat it shows in three places, all in `agent/FutureTasks.tsx` (`.ft-*`), all amber as the
pending color. The server holds every limit; the UI shows its answers and sends the owner's.

- **The card** (`future_task` view, `FutureTaskCard`) sits in jerv's turn where it called the tool,
  in the plan card's frame: a 26px amber calendar tile, a title, a state chip. Under it a
  **day block** (`.ft-date`, 56px, weekday over *Dec 23*, amber within a day) beside the task's
  title and *9:00 AM · runs in this chat · one turn*; a repeat reads *↻ Every week · 9:00 AM · 3
  runs, last Jan 19*, the ↻ amber. The card reads the booking again from the box when it mounts,
  so a reload shows where it stands now. It never names the box-wide count (a domain chat would
  learn what other domains booked); only the Tasks page shows *N of 50*.
  - **Booked** (mock E; a repeat's in H): *Future task set* or *Repeating task set* with a green
    *Scheduled* chip, then *Shows on Tasks under Upcoming.* (or that the chat hides it), or for a
    repeat *Each run is one turn in this chat. The series counts as one: 3 of 3 here.* **Edit**
    opens the future task's detail sheet over the chat ("Tasks — Upcoming"), **Cancel** (*Cancel series*, rose
    outline) ends it; a canceled one folds to the one-line receipt.
  - **Asking** (mock F): an amber-bordered card, *Schedule this for later?* with an amber *Needs
    your OK* chip, jerv's whole note in a quoted block (an amber left rule) so the owner sees what
    it will do, then why it asks (*a turn you didn't start*, *this chat asks first*, or *after
    reading outside text*) and that it's dropped if unanswered. Three full-width 44px choices:
    **Schedule it** (green, its time at the right), **Pick another time** (opens a date-time
    field, then *Schedule it* at that time or *Back*), and a rose-worded **Don't**. A refusal (the
    chat full, the time out of range) shows under them in the box's words and keeps them.
  - **Folded**: an answered ask is one line like the past-chat receipt (`.pc-receipt`): *Scheduled
    · Tue Dec 29, 9:00 AM · title* with **Cancel**, *Not scheduled · you said Don't*, *Expired ·
    its time passed before you answered* (also once its time passes on screen), *Canceled*, *Ran*.
  - **Refused** (mock H): a gray calendar tile, *Not scheduled* and the limit as an amber chip (*3
    of 3 in this chat*, *50 of 50 set*, *One waits for you*, *Under 15 min*, *Under an hour*,
    *Past a year*), a sentence with the way forward, then **See this chat's 3** (opens Settings)
    and an amber **Just remind me Thu**, which sends the owner's ask for a plain reminder as the
    next message (only on the chat's last, settled turn). One turn shows one refusal card per
    limit: a second booking refused for the same limit carries no card.
  - Share pages withhold the card.
- **The divider** above a future task's own turn: *Future task ran · 9:00 AM · title*, the plan
  divider's centered label with amber rules and amber words and no glyph (`.fb-future-task-ran`),
  the amber twin of *Reminder went off*.
- **The Settings tab's *Future tasks* row** (mock G, `FutureTasksSection`), on jerv chats only,
  first under *What Jerv can do here*, its sheet holding this chat's open future tasks soonest first (asks
  included, marked *needs your OK*), each a row with the day block, title, time (a repeat's ↻
  cadence and runs left) and a 44px ✕ that cancels it; **Jerv can schedule work here** with *Ask
  first · Yes · Never* (a `PickOne` bar, "Pick-one control", saved through `setPolicy`, its hint
  saying what the pick means); **Show on the Tasks page**, a settings switch (off: *they still run and
  still count*); and last *2 of 3 this chat can hold. Each run is one turn, in this
  chat. A repeat counts as one.* Not on the reminder strip: its timeline is minutes and hours.

### `widget_approval` tool-view (plan: `docs/plans/WIDGETS_PLAN.md` §4.3 — binding mock: `docs/mocks/widgets/approve-sources.png`)

jerv's `widget` save from a turn that may not save sources outright leaves this card where it
called the tool (`agent/WidgetApproval.tsx`, `.wg-*` over the future-task ask's `.ft-*` frame and
buttons). An amber-bordered card, *Let this widget fetch?* with an amber *Needs you* chip, then
*Dave wants a widget named* / *to add a source to* / *to change what* the widget's title (mono; its slug prettified when it has none)
*…These exact addresses are all it will ever fetch:*, and every address in a mono box
(`.wg-urls`, `--surface-2`, scheme dropped since all are https), one the approved widget lacks
amber with a leading **+**. A gray line says why it asks (*a run you didn't start*, or *after
Dave read outside text*) and *Nothing it computes can change these.* Two full-width 44px choices:
**Allow** (green; *adds the new address* at the right when one is new) and a rose-worded
**Don't**. The answer carries the digest of what the card stands for (its addresses, with the
code and pad flag saved beside them), so the box refuses it if a later save changed any of them; the card reads the widget again when it mounts and after an answer, and
folds to one `.pc-receipt` line: *Allowed*, *Not allowed · you said Don't*, *Kept as it was*
(new sources declined on an approved widget), or *Replaced · a newer card asks about …*. Share
pages withhold the card. From W2 a slotted address lists each `{slot}` under it with its range
or options (*{radius} is your pick: 10 to 60 nm, steps of 5*), and a widget with controls lists
them under the addresses (`.wg-ctls`): each input with its range and default (a text's default
word for word, since it can fill the Ask Dave message), each button, and the Ask Dave message
word for word in quotes; *Dave wants to change the controls of …* when only they changed, and
*Dave wants to let this chat's pad files into …* with *Each run also reads and saves this
chat's pad.* when the ask turns the pad on. A widget that reads the chat's own files lists them
under *Each run also reads these files from this chat:* in the same mono box, each by its
filename with a gray line under it: its short id and size (*att:3f2a91c0 · 12 KB*), then
*· as tle.txt* when the code opens it by another name, so two files named alike differ, and *Dave wants to
change which of this chat's files go into …* when only they changed. From W3 a widget with alert words shows *A watch's
push says "…", each {slot} filled from the feed as letters and numbers only.*, and *Dave wants
to change what a watch's push says for …* when only they changed. On a watched widget, whose code
decides when it pushes and wakes, a code-only ask reads *Dave wants to change the code of a
watched widget, which decides when it pushes and wakes him, …* and a hold-only one *Dave wants a
watch's alert to last 3 runs in a row before it pushes, on …*.

### `widget_card` tool-view (plan: `docs/plans/WIDGETS_PLAN.md` §5, §5b — binding mocks: `docs/mocks/widgets/card-b-corner.png`, `card-stale.png`, `controls-c-sheet.png`)

A widget run's card (`agent/WidgetCard.tsx`, `.wg-card`). The picture, full width in a
`--r-card` frame, opens the lightbox on tap. Under it, in a row (`.wg-bar`) at the right, a 44px
pill on `--surface-2` with a hairline, *↻ 3:23 PM*, is the data's time and the refresh (card B's
corner, kept off the picture since 2026-12-27, when on it it covered what the picture showed): a tap reruns the widget
with no turn, the chip dims to *↻ …* while it runs, taps meanwhile join that run, and the new
picture swaps in place; a tap that asks for something else (another button, values stored since)
runs once the one in flight ends, and a card whose widget is running elsewhere asks again every
2 s until it lands. Every card of one widget shows its newest run (`views/liveWidget.ts`,
the `liveList.ts` pattern), never the copy in its old tool result. Past 15 minutes on the client
clock (from `as_of`, else `fetched_at`, else the run's own time) the chip turns `--warn-text` and reads *stale*, the picture grays (`grayscale`, dimmed),
and *Stale · data as of 3:01 PM* shows under it in `--warn-text`. A failed run keeps the last
good picture and says so in a padded `--danger-tint` box under the card, in one plain line:
*This version didn't run. Showing the last good picture, from 8:30 AM.* (the shown picture's
data time), or *The widget didn't run.* with no picture; an underlined *Details* in the line
(44px hit area) opens the error itself below it in mono, wrapped, scrolling past 240px, and
reads *Hide details* while open. A refused tap puts the box's own words in the same box.

A widget with controls adds a *⚙ Controls* chip at the left of the same row that opens the shared
`Sheet` titled with the widget's name: one 44px row per input (a −/＋ stepper with the value and
unit, a choice as the app's one pick-one bar (`PickOne`) under its label, the settings switch,
a 60-character text field), then a row of 44px buttons: *↻ Refresh* (steel; *Apply and refresh* once a value
changed), each declared button, and *Ask Dave* (violet). A press stores only the values that
changed, then runs with its action, and the sheet closes; a refused value keeps it open with the
box's words. *Ask Dave* stores them and opens a second sheet, *Send this to Dave?*, with *Written
when the widget was saved, filled with your settings:* over the message the box filled, word for
word, and *Cancel* / *Send*; *Send* posts it as the owner's message, marked `widget_ask`. Share
pages withhold the card.

From W3 a watched widget's card shows its watch under the picture (`.wg-watch`, `--text-2`, an
8px dot: `--green` watching, `--amber` paused or asking): *Watching every 2 min until 6:15 PM ·
1 push, 1 wake today*, *Watch paused · until 6:15 PM*, or *Watch waits for your OK*; the same
line heads its controls sheet. On the card it sits on the chips' own row (owner, 2026-12-27),
between *⚙ Controls* and the time chip at the right end: it takes the room left and truncates
with an ellipsis on a narrow phone (the whole line is its `title`), and neither chip ever shrinks
or overlaps it. A widget with no watch has only the chips on that row. It goes stale after twice the watch's cadence rather than 15
minutes. While on screen in a visible tab the card pings the box (`viewed`) about every 4
minutes (and again when the tab comes back), so a watch run draws its picture; a picture a watch
run left undrawn comes back with the ping. While its watch runs, the card also fetches its newest
state on the watch's cadence, so each new picture shows as it lands; a hidden tab does neither.

### `watch_receipt` tool-view (plan: `docs/plans/WIDGETS_PLAN.md` §6, §7 — binding mock: `docs/mocks/widgets/watch-receipt.png`)

The card `widget watch` leaves in the chat (`agent/WatchReceipt.tsx`, `.wr-*`). A `--r-card`
card: a 10px dot and *Watching Where's the ISS* (the widget's title, else its slug prettified;
owner 2026-12-27), with an *Every 2 min* pill on
the right (`--green-tint`/`--ok-text`; amber while paused or asking), then a two-column list in
`--fs-note`, labels `--text-3`: *Until* (the time, with the weekday when not today), *Push* and
*Wake Dave* (Dave's words, shown only when set), and *Fires* (*once per alert, again only after
it clears*, with *after 2 runs in a row,* in front when the widget holds). Two full-width 44px
buttons: **Pause** (or **Resume**) on `--surface-2` and a rose-outlined **Stop**. A watch Dave
asked for reads *Watch Airspace sweep?* with an amber border, the why line (*a run you didn't
start*, or *after Dave read outside text*), and **Allow** (green) / **Don't** (rose), bound to the
cadence, end and rules the card showed; a newer ask disables them with *A newer card asks about
this watch.* An ask whose widget's code was last saved by a run the owner didn't start adds a
`--danger-tint` line, *Its code changed since you last approved it: a run you didn't start saved
it.* A failing watch adds a `--danger-tint` line, *Its last runs failed; it keeps trying
every 5 min.* with the box's error. The card reads the watch on mount and after every tap, and a
stopped, declined or expired one (or one the box no longer has) folds to *Not watching ·
airspace-sweep* (`.pc-receipt`); one it couldn't read (offline, the box restarting) says
*Couldn't read where the airspace-sweep watch stands.* with a 44px **Try again**. Share
pages withhold it. The turn a wake started has the hairline *Watch woke Dave · N100DZ 4.1 nm from
the pad* (`fb-watch-woke`, `--steel-text`) above it (`woken-turn.png`).

### `widget_schedule_ask` tool-view (plan: `docs/plans/WIDGET_HELPERS_PLAN.md` §2)

The card `widget schedule` leaves when jerv set a schedule after reading outside text
(`agent/WidgetScheduleAsk.tsx`, `.wsa-*` on the `.pc-receipt` line): *Run **Boone Snow Watch**
every 6 hours from 3:00 AM until Tue, Jan 12?*, a small line saying each run fetches its allowed
sources with no Jerv turn and why it waits, then **Allow** (green) and **Don't**. Allow sends the
card's own stored schedule through the owner's schedule route and folds to *Boone Snow Watch runs
every 6 hours…*; Don't folds to *… stays off a schedule*; a refusal shows the box's words above
the buttons and keeps them. Share pages withhold the card.

### `widget_library_save` tool-view and the widget library (plan: `docs/plans/WIDGETS_PLAN.md` §7b — binding mock: `docs/mocks/widgets/library.html`, the owner's pick Library B, without its Add buttons or C sheet)

**The save card** (`agent/WidgetLibrarySave.tsx`, `.wl-save`): jerv's `widget library_save` leaves
it; nothing is saved until the owner's tap. A steel layers glyph and **Save to the widget
library**, the widget's newest picture, editable **Name**, **Description** and **Topic** (`.wl-fl`,
`--bg` fields), then an uppercase *What goes with it* list (`.wl-pk`, a green check per line, the
right-hand note in `--text-3`): *Its code* (its size), *Fetches <host>* (*allowed already*), each
file by name (its size), *Controls: none* or *1 input, 2 buttons* (*defaults, not your settings*),
and, when the widget reads the pad, an amber warning line *Its pad holds home-location.json* ·
*left out* with a footnote that a widget relying on its pad may need edits. *A copy goes in the
library. This chat keeps its own widget and watch.* Then **Save to library** (steel) and **Not
now**; when the name is the library's already, an amber line and **Replace it** / **Save as new**.
Answered, it folds to a receipt line: *Saved to the library · Where's the ISS. Ask Dave in any
chat to add it.* or *Not saved · … stays in this chat only*; a stale card's 409 shows its words.

**Library B** (`agent/WidgetLibrary.tsx`, `.wl-*`, a `runs-screen` card of its own, opened by
the launcher's **Widgets** tile): back, *Widget library*, *N saved*; a search field
(`.wl-srch`, ranked as Dave's `library_find` ranks, so loose words and a typo find it), topic
chips (the Tasks page's `.task-chip`), and one card of rows (`.wl-row`, each one button): a
64-wide thumbnail of the widget's last picture, the title with a steel topic pill, the description,
and small print (*1 address · world-land.txt · used in 2 chats*, *not in a chat now*). Under the
card, a steel line: *Ask Dave to add one to a chat, in your own words: "put the space station map
here".* A row opens **the widget's page**: its picture (a tap opens it full screen in the
`Lightbox`), under it a muted *Picture from Dec 28, 11:57 AM* (or *Picture from when it was saved,
Dec 28* for an item saved before that time was kept) and an **↻ Refresh** chip (the chat card's
`.wg-chip`, *Refreshing…* while it runs), which runs the widget on its own and swaps in the new
picture; a failed run keeps the old one under *It didn't refresh, so this is still the last
picture.* with the run's error behind *Details*. Then the description, a key/value card (*Saved*
*Dec 27 from "ISS Position Tracking"*, *Fetches*, *Files* with sizes, *Inputs*, *In chats*), the
steel *Ask Dave to add it to a chat: "put the Where's the ISS widget here".*, a rose **Remove**
that takes a second tap (*Tap again*), and *Removing it from the library leaves the copies already
in chats.*

**No owner Add** (owner, 2026-12-27: *"Agent should be the one to add"*). The mock's Add on each
row, the page's *Add to a chat…* with its chat picker, and the C sheet inside a chat were dropped.
Dave adds with `widget library_add`; in the owner's own clean turn his tool result is the widget's
`widget_card`, otherwise the usual `widget_approval` card, so no box-posted card is needed.

### `plan_card` tool-view (build plan `docs/archive/JERV_PLANNING_TOOL_PLAN.md` — binding mock: `docs/mocks/jerv-planning-mock.html`)

jerv's per-conversation **plan** — the surface for planning-and-auto-resume. jerv writes a
plan for multi-step work (its `plan` tool), the owner **approves** it, and jerv then works it
**across turns**, pausing after each task so the owner can steer and **auto-continuing** if
they don't.

**Where it shows (owner, 2026-12-15).** Never inline in the chat. A draft opens the plan
pop-up (the composer pill's `PlanSheet`) by itself, once per write, with Approve in its foot;
the pill reads *awaiting approval* until it is approved, then the plan's live state. The
`plan_card` view still comes back from the plan tools, and the PWA reads its write stamp to
re-read the plan. A running task shows its latest three
progress lines under its title; the rest fold behind the task's tap with its notes.

**A structured plan (`tasks` set, `../plans/JERV_PLANS_AND_TASKS_PLAN.md` P1) renders as
tasks, the Overview look borrowed from the Coder mock**: one row per task and an indented,
smaller row per sub-task, each with its status box (done = green check; active = the dashed
steel pulse; blocked = an amber "!"; skipped = a filled box), its title, its one-line `result`
in muted micro type beneath, and its time on the right (server stamps, `started_at` →
`finished_at`, or to now while it runs). A task with notes (`results` entries carrying its
`task_id`) is a button that folds those notes open in place; notes about the whole plan stay
in the results list below. The foot counts tasks rather than steps. An older Markdown plan
(`tasks` null) keeps the checklist rendering described next. A draft's foot carries
**Edit**, **Run in background** (a quiet `plan-mini` button whose hint names the larger
ceilings) and **Approve**; a plan whose chain used its budget shows the `plan-await` line
"Paused: this plan used its (background) budget of steps, tokens or time. Send a message to
keep going." An Approve refused because jerv rewrote the plan after the owner opened it (409)
re-reads the card and shows "Jerv changed this plan after you opened it. Review it, then
approve again."
 One registered, data-only view;
the model authors **no markup, URL, or color** (invariants #1/#9) — the tool result fills
`{session_id, body, status, updated_at}` only, `status` a **flag enum** (`not_approved |
approved | in_work`) the component maps to a theme class (the `flag-${status}` pattern, like
`appointment_card`), **never** a model-sent color. The card parses `body` (plan markdown):
the first heading is the title, the `- [ ]`/`- [x]` lines render as the **styled checklist**
(done = filled green box + strike; the first unchecked step while working spins a dashed
steel box), and any remaining prose renders through `<Markdown>` — the same escaped-envelope
path as an assistant turn, so no model markup reaches the DOM.

**Owner-only Approve is the one transition jerv can't make** (web content it reads can never
talk it into self-approving): while `not_approved` the foot shows an **Approve** button
(`POST /api/plans/{id}/approve`) and an **Edit** affordance that opens the raw body in a
textarea and, on save, corrects it in place (`POST /api/plans/{id}/edit`) before approving.
Once **`in_work`**, the plan surface polls `GET /api/plans/{id}` and, when
`continuation_due_at` is set, shows the **auto-resume countdown** ("continuing in m:ss", a 1s
ticker anchored to the server timestamp like `TaskStatus`) with **Continue now**
(`POST …/continue`, arms it due-now) and **Stop** (`POST …/stop`, cancels the window). The
continuation fires **server-side** (a background sweep) but now **streams live** into the
chat — the reattach broker publishes the step's thinking + tool calls token-by-token — so the
owner watches it work, not just its settled answer. Each such step's bubble has a quiet
`.fb-plan-continue` divider above it ("▶ Continuing plan · step n of m", hairlines either
side), so a run of step answers with no owner turn between them reads as the plan carrying
on, not the agent replying to itself; the step and count ride the turn
(`agent_turns.continuation`, and `LiveRunOut.continuation` for a step still streaming). When `awaiting_owner` is true jerv paused
for the owner's call: a distinct **violet "Waiting for you"** state with **no countdown**. When
every step is `- [x]` the chip reads **"Plan complete"** (steel). Tokens-only
`.plan-card`/`.plan-chip.flag-*`/`.plan-approve`/`.plan-resume`/`.plan-await` classes; the card
brings its own frame, so the generic `.tool-view` wrapper drops its border like `tv-task`.

**Where the plan renders — draft inline, in-work behind the pill.** To keep the plan from
crowding the transcript (fighting deep-research and other tool views), the **inline
`plan_card` is draft-only**: `FullBrainSurface` filters it out once the live `plan_status`
leaves `not_approved`. The in-work plan then lives behind the composer pill: the shared plan
state + render (`usePlanState` + `PlanBody`, `agent/views/registry.tsx`) power both the inline
draft card and a bottom **`PlanSheet`** (the shared `Sheet`) opened by tapping the pill —
status, checklist, countdown, Continue/Stop — dismissed like any sheet. A draft opens that
sheet by itself, and approving it closes the sheet: once the owner signs off, the work shows in
the chat. Since the card never shows inline, a settled turn whose only output was the plan
would be an empty bubble over its foot; it reads a quiet italic "Wrote a plan" instead.

**Out-of-card status surfaces.** `plan_status` (`SessionOut.plan_status ∈ not_approved |
approved | in_work | null`) drives two always-visible twins of the chip: the **composer-foot
plan pill** (`.plan-pill.flag-*`, beside the model pill — now a **button** that opens the
`PlanSheet`, reading the **live derived state** so it flips to **"plan complete"** instead of
stalling on "working to plan"; the in_work dot pulses) so the owner sees the plan state and can
pop it open without scrolling. It is the flag enum the theme colors, never a model color; the
after-turn session reload keeps it fresh, and an in-card action optimistically refreshes it.
The Chats row no longer carries a plan badge (owner 2026-12-24); its pill slot instead says
who started a chat the box began (`.stat.made-by`, from `SessionOut.origin`: task →
"scheduled", camera_alert → "camera", tool_review → "review", debug → "debug"; the owner's own
chats and the Watch chat get none).

### `puppet_cast` and `puppet_draft` tool-views

jerv's `puppets` (with `show=true`) and `generate_puppet` (shown by default) post the Puppets
screen's parts in a chat card (`agent/views/puppetCard.tsx`, DESIGN "Puppets"). Data-only
slots: `puppet_cast` `{ids, focus}`, `puppet_draft` `{id, words, start_from?}` (Try again redraws from the same base). Each card reads its puppets
fresh on mount, so one reopened after a draft was swept says the drawing is gone.

- **`puppet_cast`**: a short stage with the focused puppet (or the first), its name, Locked or
  Draft, and a play button that has it say its name; under it the strip, when there is more
  than one, where a tap switches the stage.
- **`puppet_draft`**: the drawing on the stage with **New** (violet) and play, then **Keep**,
  which is the save through the Puppets screen's route and turns the badge to Kept. While the
  card's turn is the chat's last, **Try again** sends *Try again: draw another puppet from
  "…"* as the owner's next message.
- Every stage takes a key of its own, because a chat can show Tom on several cards and the
  driver finds parts by id. Playing claims the chat's one shared player.

### `pronunciation_picker` tool-view

jerv's `pronunciation` tool (`agent/pronunciationtools.py`; binding mock
`docs/mocks/pronunciation-picker/mock.html`, owner 2026-12-20) shows ways to say a word for the
owner to hear and pick (`agent/views/pronunciationCard.tsx`). Data-only slots `{word, current,
options: [{say, hint}], recommended, sentence}`. The head is a steel speaker tile and *How should
I say “word”?*; the first row, on `--surface-2`, plays the word as the voice says it today; then
a row per option lettered A to D (the agent's pick in the steel tint with a filled letter), its
respelling over the stress hint, *in a sentence* when the agent's sentence holds the word, a
round play button and a steel **Use** pill; then a field to type one's own with its own play
and Use. While the card's turn is the chat's last, a foot of dashed chips (*More like A* …
*None of these*) sends a fixed sentence (*More like option B.*) as the next message, as the Coder's ask card does (`CoderAskContext`); no model text goes out as the owner's words.
Samples play in the owner's read-aloud voice and effects (the box voice through
`/api/brain/tts`, or the phone's own voice respelled on the device when read-aloud is Native),
one at a time with the other chat players. **Use** writes the word list through
`PUT /api/settings` (the tap is the save; the model writes nothing on that path), and the card
then reads as a receipt: *Saved* in green, a green row with ✓, the respelling, *picked B*, play
and **Undo** (which restores what the word was when the card was made), over tags naming where
it applies (*Chat read-aloud · Video narration · Panel · Notices*). Both views read the list
fresh on mount, so a reopened chat shows what is saved now. `pronunciation_saved`
`{word, say, previous}` is the same receipt for a pick jerv saved from a spoken answer; undone,
it reads *Not in use* with **Use again**. `pronunciation_removed` `{word, previous}` is the
receipt for a word jerv forgot: *Removed*, the old respelling with *no longer used* and **Put
back** (*back in use* once it is). A share withholds all three ("Pronunciation not included in
shared chats").

### `markdown_document` tool-view

jerv's `write_document` (`agent/doctools.py`) shows a Markdown document the owner keeps (a
list, a letter, notes, a how-to) as this view: `{title, markdown, words}`, nothing stored
beside the transcript. The body renders through the reply's own `<Markdown>` (no images, links
through `safeHref`), so it opens no channel an answer doesn't already have; that is why it
stands beside the registry's refusal of a free `markdown` component, which would let model
output drive arbitrary markup. In the chat the card is a rose `NoteIcon` tile, the title, a
*Markdown · N words* line and three icon actions (Share, Download, Copy), over the first 14
lines behind a fade with *Show all N lines*. Opened from the Artifacts panel it reads whole,
under the labeled action row described there. A share that falls back to copying says so in
a quiet status line.

### `meal_card` tool-view

Jerv's `log_food` (`agent/foodlogtools.py`, FOOD_TRACKER_PLAN F6) shows the meal it proposed as
this view: `{meal_id, status, approved, logged_now, meal_label, eaten_at, note_text, kcal,
protein_g, carbs_g, fat_g, items:[{id, name, grams, kcal, source}]}`. It wears the approval
cards' frame (`plan-card`, `plan-head`, an amber-tinted border while it waits; `agent/MealCard.tsx`,
`.meal-*` in `styles/food.css`). The head is the slot and its time in the Today page's clock
(*Lunch · 12p*), the meal's protein under it as Today's second line (*74 g protein*, once counted
and only when the payload carries it), and a *Needs review* (amber) or *Logged* (green) chip. The
lines sit on the head's 13px inset: name, then grams and kcal in fixed right-aligned columns with
tabular figures so every row lines up, and a bold total; *Counting calories…* while the estimate
runs. **One action row** (the owner, 2026-12-27: the two stacked, left-aligned buttons read
wrong): a quiet, bordered *Discard* in `--danger-text`, two taps, then *Approve and log* filling the
rest in dark ink on `--ok`, labels centered. Approve is disabled while counting or with no lines (a
failed count filled in by hand can be logged). They call `POST /api/food/meals/{id}/approve` and
`DELETE /api/food/meals/{id}` as the owner, the Food page's own routes; a favorite logged at
once shows a full-width quiet *Undo* instead, only on the day it was eaten. The card re-reads the
meal when it renders and polls while it is counting (and stops once the meal is gone), so a
replay shows it as it is now, folding to a one-line *Discarded · Lunch · 12p* or *Undone* receipt.
Names are a vision model's read of a photo and render as text only. Withheld from chat shares.

### `saved_file` tool-view

jerv's `save_file` (`agent/savetools.py`) keeps a file from the web (a song, a clip, a PDF, a
text file) as a chat attachment and shows it as this view: `{attachment_id, filename,
media_type, size_bytes, source_url}` (a picture it saves is a `generated_image` instead). The
card is the document card's head row on a steel tile: a speaker, video or file glyph, the
filename, a *MP3 · 2.4 MB · from cdn.example* line and a Download action, with the browser's
own player under it for a song or a clip. The bytes come from the chat-attachment route by
id; the site's URL is shown only as its host, never as a link or a media source.
A save jerv makes with `show: false` (a picture or file gathered for a report) carries
`shelf_only: true` in its data, the `generated_image` card's too: the bubble draws no card for
it (`isShelfOnly`) and the Artifacts shelf lists it as usual.

A `saved_file` whose type is `application/pdf` draws the `pdf_document` card below instead, so a
PDF from the web reads in the app's viewer like one jerv made.

### `pdf_document` tool-view

jerv's `make_pdf` (`agent/pdftools.py`) prints a library research report (by id or question, with
its numbered sources), Markdown, or its own laid-out HTML to a PDF in the `htmlrender` sidecar
and keeps it as a chat attachment: `{attachment_id, filename, title, media_type, size_bytes,
pages, paper}`, with `shelf_only` as `saved_file` has it. The card is the document card's head
row on a rose tile (*PDF · 12 pages · 340 KB*, Download), over the PDF's first page as the box's
small version (`/chat-attachments/{id}/small/1280`, white paper, cropped to its top 360px). A tap
opens the **PDF viewer** over the chat (`PdfOverlay`, a portal on `<body>`; Back, Escape or ✕
close it), the same viewer the Artifacts panel opens in place and an uploaded PDF's chat chip
opens (Android's browser downloads a PDF rather than showing one, so a link was no viewer).

The viewer (`agent/PdfViewer.tsx`) never ships a PDF engine to the phone: it reads the file's
layout (`GET /chat-attachments/{id}/pdf` → `{pages, sizes}`, PDF points per page, at most 500
listed) and shows each page as a picture the box draws with PyMuPDF
(`/chat-attachments/{id}/pdf/{page}/{1280|2560}`, WebP, immutable, stored by the file's digest
beside its small versions). Each page is a white sheet held at its own aspect ratio before its
picture loads, lazily past the first two, on a `--surface-2` well. A bar above reads *3 / 12*
(the page under the middle of the view), − / fit / + zoom (fit, 150%, 200%, 300%; a pinch zooms
1–4× about the fingers and a double tap toggles 200%), **Share** (the file to the share sheet,
else its link copied) and **Download** (`<title>.pdf`). Past 125% the 2560px drawing loads so
type stays sharp. A file the box can't read (locked, broken, over 200 MB) says why and offers
*Open it outside the app*; one past 500 pages says it shows the first 500.

### `navigation_card` tool-view (no mock gate: the document card's head and one full-width button, no new pattern)

jerv's `navigate` (`agent/presencetools.py`) picks the match nearest the owner for an address or
a kind of place and sends `{name, address, distance_m, bearing, mode, url, issued_at}`, `url` a
Google Maps directions link the box built (`https://www.google.com/maps/dir/?…&dir_action=navigate`;
the card renders nothing for any other link). The card is the document card's head row on a
steel tile with a map pin: the place, its address, and *2.5 mi NE* (plus the travel mode when it
isn't driving), over one full-width **Start navigation** button, a link that opens Maps in a new
tab. In the owner's Android app (`JBrainOwner/` in the user agent) the card also opens that link
by itself when it arrives (owner, 2027-01-01: "just auto pull up the address … and start a Google
navigation request"): the app hands any off-box page to the phone, and Google Maps claims its own
links. It launches once per card (remembered in `localStorage`) and only within two minutes of
`issued_at`, so a reopened chat never re-launches Maps; the button then reads *Open Google Maps
again*. A browser never launches it unasked, and a shared chat shows *Directions not included in
shared chats*.

### `deep_research_report` tool-view (build plan `docs/archive/DEEP_RESEARCH_TOOL_PLAN.md`, Wave D3)

Every saved research report shows as this registered view: `news_briefing`'s, and
`save_report`'s, the last task of a research plan (`../plans/JERV_PLANS_AND_TASKS_PLAN.md` P3),
whose
`complexity` is `plan`, which captions the card "research plan" and drops the grade and
round chips, and its count chip is the pages it cites. Data-only
slots: `{question, complexity, report_md, sub_agents, rounds, analyzed, revised,
coverage_limited, truncated, source_mode, web_sources:[{url, title}],
children:[{label, persona, ok, summary, session_id}]}`. It renders a provenance strip (the
`complexity` label, a source count, the round count, a **`source_mode`** badge for a
library-scoped run (`library` → "video library", `library_first` → "library + web"; the
default `web` shows none — docs/archive/DEEP_RESEARCH_VIDEO_SOURCES_PLAN.md), and the `analyzed`
"cross-checked" / `revised` / `coverage_limited` / `truncated` flags — closed
enums/booleans the theme colors, never a model-sent color), the report body, and a
collapsible sub-agent roster
whose rows deep-link to each child's own session on reopen (reusing the `.tv-syn-*` roster
classes). **Citations are tracked end-to-end:** the real URLs the sub-agents reached are
collected into `web_sources` (the global registry the synthesizer numbers against), and
the report's `[^n]` markers render as tappable **favicon** citations — `[^n]` →
`web_sources[n-1]`, the same on-box favicon standard jerv's own web answers use (the URLs
came from the children's tool calls, never model prose; #9). A synthesizer on **gpt-oss**
cites in its native harmony notation (`【410†L1-L8】`) instead of `[^n]`; the report render
path opts into `harmonyToFootnotes` (`Markdown harmonyCitations`), which rewrites `【N†…】` →
`[^N]` so those land on the same favicon path — a browse turn, where `【N†…】` is the model's
private cursor, still strips it. A pill whose page was never read in full in the chat (`WebSource.read`
false: a search snippet, a listing row, a page the browser passed through; and no read of the
same page, or working `web_fetch` sent to it, in any turn of the chat, `agent/openedPages.ts`)
is drawn **hollow**: a dashed `--steel` outline, no fill and `--text-2` digits, no amber and no
icon, since jerv's surface carries no ⚠ flags; its Open/Copy box labels it "Not read in full"
(`.md-webcite-unopened`, 2026-12-29). A row stored
before the flag claims nothing and draws as before. The old `deep_research` pipeline (deleted in
`../plans/JERV_PLANS_AND_TASKS_PLAN.md` P4; its cards still render in old chats) streamed a live
`ToolProgressEvent` phase line per stage (Planning → Researching → Cross-checking → Checking coverage
→ Filling gaps → Writing → Reviewing → Revising), rendered by `DeepResearchProgress` as a
**vertical timeline** (`.fb-drp` — the eight stages stack down a rail; done reads steel spine
+ ✓, the live stage pulses, the rest stay dim, so the pipeline never wraps or spills on a
narrow bubble). The **active stage opens a slot** that hosts its detail line, the
`<SubagentFan>` it spawned (the roster + budget meter nest inside the stage, not as a loose
block below the bubble), and — at Write / Revise — the report streaming into `.fb-drp-report`,
so the owner watches the orchestration in one scannable column
(`docs/archive/DEEP_RESEARCH_TOOL_PLAN.md` v8). A run that sends its own phase list (the news
briefing's Gather / Read / Write, from the `news_briefing` tool) draws those stages on the same
rail instead. The report and the thinking both arrive
as deltas on `tool_progress` (`preview_delta`, `reasoning_delta`, and `restart` for a repair
pass), appended in order like a chat turn's, and their new words fade in ("Streaming text fades
in"); a reload mid-write seeds both from the live turn's snapshot (owner, 2026-12-30, retiring
the half-second draft re-sends and stitched thinking tails). The thinking box follows its newest line unless the reader scrolled up in
it, and shows about the last 6,000 characters, cut at a line break only when it outgrows 8,000
so the box does not rewrap on every frame. A draft that replaces the last one (Revise after
Write) shows whole, and only what it then adds fades in.
The report body is **`report_md` rendered through the shared `<Markdown>` path** — the same
renderer an assistant turn uses — which is safe because the Markdown came from the
synthesizer model over the escaped-envelope findings and carries no model-authored markup,
URLs, or scripts (I-9); its `[^n]` footnotes render as the report's own numbered chips (the
report's `## Sources` section maps them). Tokens-only `.tv-dr-*` classes; the frame matches
the live `.tool-view`. Like every view it is **data, not instruction** (I-1) and renders no
external resource (I-9). The non-happy states (coverage-limited / truncated / thin-sources) render as flags on the strip.

**Drive-mode player** (GUI gate settled: **C2 — chapter bar**, owner 2026-10-12; reference mock
`docs/mocks/research-drive-play/compare-c.html`). With read-aloud on, the report reads aloud
from a player under its question, built to be played in the car rather than read
(`ReportPlayer.tsx`, `.rp-*`; the Research Library's report screen shares it). Folded, it is a
single full-width amber **Play brief · ~N min** button. Playing, it opens into: the story
number and heading; a progress bar **split into one segment per story** (widths by estimated
length, the current one ringed, each tappable to jump there); an **84px amber round
play/pause**; and either side of it **steel square "Prev story" / "Next story" buttons as tall
as it** — a different color *and* shape from pause, so skip never reads as pause at a glance.
Prev restarts the current story once it is a few seconds in, otherwise goes back one; Stop
folds the player away. A **story** is a `#`/`##` section of the report (the daily_news
briefing's beats), split by `reportSections.ts`; a heading-less report is one story. Playback
is `useReadAloud.playSections` — the stories queue back-to-back from the chosen index, so a
skip is just playing again from another one, and progress is measured by rendered clips.
Pause then play **resumes where it paused**, never from the top of the story: on the box's
voice the clip is held paused and carries on mid-sentence; on the device voice (or if the
held clip was lost) it restarts at the sentence it paused in.
Button sizes are absolute (sized for a glance from the driver's seat); its text follows the
Text size setting like the rest of the card.

### Deepest research — the in-flight surface (GUI gate settled: **A — backgrounded card**; reference mock `docs/mocks/deepest-research/compare.html`, build plan `docs/archive/DEEPEST_RESEARCH_TOOL_PLAN.md` R8)

*Retired with the pipeline (`../plans/JERV_PLANS_AND_TASKS_PLAN.md` P4); `DeepestRunCard`
stays so an old chat's card still renders.* `deepest_research` was a no-holds **background**
run (two agent tiers, minutes-to-hours), so
unlike `deep_research`'s live in-turn card it is surfaced as a *backgrounded* run whose
progress arrives as coarse per-round ticks (R6). A three-way GUI review (A backgrounded
card · B run banner + reopen · C two-tier emphasis) settled on **A** (owner, 2026-07-22):
the surface **is the `deep_research` timeline, backgrounded** — `DeepestRunCard`
(`FullBrainSurface.tsx`) wraps the unchanged `DeepResearchProgress` timeline + its
`SubagentFan`, adding only an **amber "deepest" identity badge** (amber = the research
accent, distinguishing it from a live deep_research card) and a coarse per-round meta line
(`round N · sources · coverage · elapsed`) that advances per checkpoint tick, not per token.
The finished run resolves to the **same `deep_research_report` view** — its provenance chips
carry the deepest extras (`2 tiers`, task/sub-agent counts, `resumed once`) and the roster
nests sub-agents under their task agent, each deep-linking to its session. Tokens-only
`.fb-deepest-*` classes over the reused `.fb-drp-*` / `.fb-sa-*` machinery; data, not
instruction (I-1). The losing variants B/C are retained in `compare.html` as the record.

## Research Library (settled in a three-way GUI review — binding mock: `docs/mocks/research-library/b-segmented-tabs.html`; build plan `docs/archive/RESEARCH_LIBRARY_PLAN.md`)

The owner-facing browse surface over the two **`external`-corpus** artifacts jerv
produces on its own turns — **deep-research reports** (`app.research_reports`, the
`deep_research` tool) and **video analyses** (`external.sources`, `analyze_stream` /
external-video ingestion). Both persist server-side and are already reachable to
*jerv* via corpus tools (`list_/search_/read_/show_/remove_research_report`, the
`search_external_video` family); this is the **human's** door to the same corpus — a
card-launcher destination (a **Research** tile under KNOWLEDGE; `ResearchLibraryScreen`)
that lets the owner **search, view, and delete** what's been researched, without going
through a jerv turn. It rides the **amber** research accent (the read-only/research
domain, per §Principles 4); reports carry an amber file type-disc, video analyses a steel
video disc — the type axis, distinct from the amber domain dot.

Chosen **B — segmented tabs** over A (unified feed + swipe rail) and C (search-first +
bulk select); rivals retained as the record in `docs/mocks/research-library/`. B won for
giving each artifact a **purpose-built list** rather than forcing two very different
shapes into one row: a **Reports · Videos** segmented control (`.seg-row`/`.seg-on`, the
settled Data/Locations pattern, active segment taking the amber research tint) switches the
surface, and **search filters within the active tab**. Reports lead with a **short
LLM-generated title** (the `title` column, migration 0143 — the raw `question` is often a
whole paragraph, so it heads the card only as the fallback until the `title_research_report`
job lands), a **complexity** badge (simple `--green` / comparative `--steel` / deep
`--violet`), and a **provenance chip row** (`sub_agents` · `rounds` · `sources`, plus the
`analyzed` "cross-checked" / `revised` / `coverage_limited` / `truncated` flags the theme
colors — closed booleans, never a model-sent color). Videos are **grouped into collapsible
per-channel sections** (a `⌄` section head with the channel name + count, sorted by channel;
default expanded; rows within a section run **newest-published first**, so a channel reads as
a timeline rather than in analysis order), each row leading with the provider **thumbnail** (a `i.ytimg.com` still
for a YouTube source, falling back to the camera glyph on load failure) carrying the
duration pill and the title + date. A/C's single mixed stream made the report provenance and
the video thumbnail fight for the same row; B's two lanes let each read at a glance. (A's
swipe rail and C's bulk-select + passage-first search stay available paradigms for other
surfaces — they lost here on fit, not quality.)

- **The report row is a compact list row [decided 2026-07-20 — variant round
  `docs/mocks/research-card-density/`].** The first card stacked four vertical bands (a 38px
  amber type-disc beside a two-line title, a complexity pill, a provenance chip row, a
  `research · date` footer) and read too tall — only ~4 cleared the phone fold. Chosen **D —
  list row** over three lighter rivals (A tightened-current / B text-meta / C edge-accent rail):
  a **two-line** clamped 13px title (the full text stays in the DOM for search + assistive tech)
  over **one muted meta subline** — complexity as a color-coded word (deep `--violet` /
  comparative `--steel` / simple `--green`), then `sub_agents` · `rounds` · date — led by a
  small **amber** file glyph, with the row's chevron and `⋯` kept. ~7 reports now clear the
  fold. The full provenance chip row (`sources` plus the `analyzed` / `revised` /
  `coverage_limited` / `truncated` flags) lives on the **detail** screen, not the list. Videos
  keep their taller thumbnail-led row (the thumbnail needs the height).
- **Tap a title → a full-screen detail layer** (the settled slide-up layer; back
  chevron + title; back climbs the tree). A report renders its `report_md` through
  the shared `<Markdown>` path (the same renderer an assistant turn and the
  `deep_research_report` view use — safe model-authored-over-escaped-findings Markdown,
  I-1/I-9) with the provenance strip on top; a video renders a still + filmstrip + the
  summary and transcript, reusing the `video_analysis` card's shape (`VideoAnalysis.tsx`).
  The detail layer is **pure reading** — item actions live on the list's `⋯` menu, not here.
- **One consolidated action menu on the list (`⋯` bottom sheet)** — the shared `Sheet`
  with the settled `.actrow` rows, opened from each row's `⋯`, listing only what applies to
  that source: **View** (opens the detail), **Open in jerv conversation** (both — seeds the
  owner's current Research/jerv chat, the agent that produced these artifacts, with a
  reference to the item), **Move to folder** (reports only — opens the move sheet below),
  **Copy** (report for a report; summary + transcript for a video),
  **Download report (.md)** (reports only), **Open source ↗** (videos with a URL), and
  **Delete** (both). Copy/download **fetch the full item on demand** (the listing carries no
  body); a transient feedback toast reports the result.
- **Reports fold into owner-named folders [decided 2026-07-27 — parity with the Tasks
  surface].** The Reports tab mirrors the Tasks grouping (Direction B — `docs/mocks/
  task-grouping/`): a report is filed into a **folder** via its `⋯` → **Move to folder**
  sheet (existing folders as ticked rows, an **Ungrouped** escape, a **New folder…** row that
  creates + files in one tap — never a drag), and browse mode renders each folder as a
  **collapsible section** (the same `⌄` head + count as the video channels) over a trailing
  **Ungrouped** section that hides when empty. Collapse is **device-local + persisted**
  (`jb.research.collapsedFolders`, like the Tasks `tasks/collapsed`). An **Organize folders**
  toggle arms inline **rename / delete** on each folder header (headers force-expand while
  organizing); deleting a folder drops the folder only — its reports fall back to Ungrouped
  (server FK `SET NULL`), never deleted. Folders are **owner-only browse metadata**
  (`app.report_groups` + `research_reports.group_id`, migration 0149) kept off the corpus
  firewall — the `group_id` is opaque to jerv (its corpus tools never select it), written
  only under the full-owner context. An **active search flattens across folders** into one
  result list (folders + the Organize toggle show only while browsing), matching the video
  tab. A library with **no folders** stays a flat list — the folder headers appear once the
  owner files the first report.
- **Delete is owner-initiated and direct** (not a staged Proposal — that path is jerv's).
  It uses the **tap-again confirm** on the sheet's rose Delete row (`window.confirm` is not
  used), spelling the consequence ("deletes this report/video"), and raises the standard
  **undo snackbar** (steel undo link; the delete is soft-held for the toast's life, then
  committed). The corpus rows carry no graph/notes footprint, so deletion is a plain row
  delete under the `external` scope — no cascade, no review.
- **Search is an instant in-tab client filter [decided].** For a personal-scale corpus the
  as-you-type filter narrows the *already-loaded* rows of the active tab client-side (matching
  the binding mock, keeping the rich browse rows, no debounce/spinner) over the title/question
  + channel fields. The owner-gated **server** search endpoints (`GET
  /research-library/{reports,videos}/search`, hybrid FTS + embedding, `degraded` signal) are
  the tested API for a future *whole-library* search affordance (matching in `report_md` /
  summary / transcript beyond the loaded page) — not wired into the browse filter today.
- **States (DoD fixtures):** empty ("Nothing here yet — reports and video analyses jerv
  saves show up here."), filter-no-match (names the fix), long lists, a stream/LIVE video,
  a truncated/coverage-limited report, and an error line on an unreachable server (never an
  error page).

Everything composes from settled paradigms (segmented control, list rows, the `Sheet`
action menu, the slide-up detail layer, the `<Markdown>` + `video_analysis` renderers, the
undo toast), so the review shaped the *composition*, not new primitives.

## Wiki Talk board (settled in a three-way GUI review — reference mock: `docs/mocks/wiki-talk-b-topics.html`)

The article's editorial board (Phase 6) — the wiki's second surface after the reader. Chosen
**B — threaded topics** over A (single chat thread) and C (claim-anchored annotations): discrete
collapsible topics with **open/resolved** badges (amber/green), signed + timestamped posts in
**three voices** — `You` (owner), `Editor` (the agent, violet signature), `Builder` (the batch
builder) — a **New topic** composer, a per-topic reply box, and an auto **Build log** topic
(`auto · N entries`) the builder posts a one-line decision summary to on every rebuild
("Created/Rebuilt article …; N facts across M domains", "Merged in X"). B won for the durable,
scannable archive it gives across many editorial threads over time; A/C are retained as the record
(`wiki-talk-{a,b,c}`). Owner-only; tokens-only; same shell as the reader (TopBar +
back chevron). The wiki stays **machine-written** — Talk is the front-end over the sanctioned
levers (correction note, source exclusion, rebuild). **Wave T1** shipped the board + the Builder voice
+ owner topics/replies; **Wave T2** shipped the live **Editor** (agent) reply — an owner reply draws an
agent turn (`AgentLoop` + the wiki tools, a dedicated Editor system prompt) that explains sourcing and
enacts via the levers, posted as an `editor` post with an outcome chip. Reachable from the reader's
**Discussion** affordance (the quick-fix correction sheet stays beside it until T2 unifies them). DoD
fixtures: empty (Build-log only) / long-thread / pending-action / error / offline.

## Locations surface (the owner's place views — Phase 7)

The location domain's accent is the **`--location` teal (`#6FB6B1`)** (settled in L3);
amber (`--warn`) carries the stale/"last known" tone (matching the GPS-gap marker).

### The location screen replays a day (owner's pick C of `docs/mocks/location-redesign/`, 2026-12-22)

The owner's complaint with the tabbed Map · Timeline · Phones screen was the map's
control panel: a translucent overlay that covered most of the map and was hard to see
through. `LocationScreen` is now one screen, top to bottom:

- **Day · Week · Month** (the standard `.seg-row` pick-one bar) with the **sharing chip**
  beside it: a dot and *Sharing* (green), *Paused* (amber) or *Off* (gray). The chip is
  absent on a box without `GET /api/locations/sharing`.
- **The map**, full width, sticky under the bar while the page scrolls. It takes all the
  height the controls and stays below it leave (owner 2026-12-23), never less than
  `max(240px, 38vh)`, so a quiet day is mostly map and a long day scrolls under it. Nothing
  translucent sits on it: one solid round **Map options** button (*Show Trail · Heat map*;
  with Heat map, two `SettingSlider`s, *Spot size* and *Red after* (15 min to 4 h in one
  spot), which redraw only the heat, live as they drag, and are kept on the device on
  release (owner 2026-12-25, mock A in `../mocks/heat-map/`); a *Show saved places*
  switch, *Saved places* to add or correct one, and the tiles' credit line) and Leaflet's zoom in the screen's own surfaces. The heat
  weighs each fix by the minutes it stands for (time to the next fix, at most 20), so an
  hour parked runs hot and a drive past stays cool. Leaflet's white credit bar is gone
  (owner 2026-12-23): the credit *© OpenFreeMap © OpenMapTiles © OpenStreetMap contributors*
  shows as quiet text bottom left on load, folds to a small round *i* after five seconds, and
  a tap opens it again. OSM's attribution guideline and OpenFreeMap both want it seen on the
  map without a tap, which is why it doesn't live only in the sheet. The basemap is
  OpenFreeMap's vector tiles (its *dark* and *positron* styles), drawn by MapLibre inside
  Leaflet's tile pane so it stays sharp to zoom 20, past where picture tiles ran out
  (owner 2026-12-28, after CARTO began stamping "API key required" on keyless tiles). The
  style, tiles, fonts and icons all come from the box's `/api/tiles` proxy. Day opens on the trail and Week and Month on the heat map; *Show*
  switches either (owner 2026-12-24), until the span changes.
- **Day**: a strip of the last seven days plus a date picker; the readout *7:46 PM · Home*;
  the **time bar** across the day's **place band** (each stop a color slot, trips gray)
  that moves a dot along the trail and reads out the stop, *Driving*, *Walking* or *No signal*; then
  the day's **stops and trips** on a rail (a stop's name, its times and length; a trip's
  *Drive · 3.1 mi · 18 min*). Tapping one frames it on the map and moves the time there;
  a second tap shows the whole day again. Pressing and holding a stop (or right-clicking
  it) opens *Add place* with the pin on that stop, or the saved place it already sits in. A just-saved place shows in *Saved places* as *Reading it…* (and counts in the Map options total) while the screen re-reads the list every 15 s for five minutes, until the box lists it; after that it says its note is in Notes. The *Show saved places* switch sits in its own 44 px row with space above and below. Stops come from `GET /api/locations/visits`
  (5+ minutes within ~75 m, named by saved place, else street address); on a box without
  it the screen works them out from the fixes with the same rule and names unnamed stops
  from the box's geocoder.
- **The time bar** (owner 2026-12-24: "pinch zoomable and scrollable so that I can easily
  go to the time that I want"): a pinch (or the mouse wheel) zooms around the fingers, down
  to ten minutes across; a drag on the bar scrolls it; a tap jumps the time there; the
  white handle drags the time itself and takes the arrow keys, Page Up/Down (an hour), and
  + / −. Its marks re-space as it zooms (midnights carry the date), and *Zoom out* shows
  the whole range again.
- **Week / Month**: a time bar over the whole range (*Tue 22 3:12 PM · Office*; the heat
  map gets the dot only once the owner touches it), *Nights home*, *Places*, *Driven*,
  then **Where the time went**, one bar per place. Pressing and holding a place's row (owner
  2026-12-28: "the same way as long pressing locations in a day view") opens the saved place,
  or *Add place* with the pin on that name's longest stop in the range. This replaces the L7a
  inline digest panel.
- **Add / edit place** (owner 2026-12-24: "I'm not supposed to be putting in GPS
  coordinates"): a name, a small map with a pin to drag (or a tap to drop it) and the
  place's circle, *Use where I am* (this device's location, else the phone's newest fix
  from the last two hours), and a *Size* bar (Small 75 m · Medium 150 m · Large 300 m ·
  Huge 800 m, plus *As is* for a place whose own radius is none of them, so a rename never
  resizes it). A new place's pin starts at the newest fix on screen; a place drawn as an
  area starts at its middle and says saving makes it a circle. Saving still files a place
  note.
- **The sharing sheet** (from the chip): *Sharing · Paused · Off*, and with Paused *For
  1 hour · For 3 hours · Until morning*. Paused and Off stop the phone recording, which
  the sheet says in a line. Under it, the phone's own report (*Location in the
  background*, *Precise location*, *Battery saver*, *Waiting to send*) and an *Older
  trackers* row whose sheet renames, revokes or deletes a tracker from before the JBrain
  app (each destructive button arms a *Tap again*; Delete's says it takes the tracker's
  fixes with it, and a failed action says so). A report row an older app didn't send
  is left out. Inside the Android app, while sharing is on and the phone's report says
  its tracker isn't running, a *Track this phone* row (with why: *Needs location leave*,
  *Stopped*, …) calls the app's `window.__jbrainTrackLocation()`, which asks for
  location leave and starts the tracker; flipping the switch back to *Sharing* calls it
  too, because a phone that was told Off has stopped listening.

The phone pairs in Device settings → Phones & watch, so the screen mints no pairing codes.

- **Your Tiles** (owner 2026-12-27: mock A of `docs/mocks/location-tiles/`, "instead of a
  radio tab, it's more like a filter. So it can show my location or the tiles or both").
  Once a Tile is linked (`GET /api/tile-trackers` lists any; none, an older box, or a failed
  read shows nothing new), the Map options sheet opens with **On the map: You · Tiles**
  (owner 2026-12-27: moved there from above the span bar, so nothing new sits over the map). These are
  two filters that switch on and off on their own, not a pick-one: on is a steel-tinted chip
  with a steel outline and a ticked box, off an empty outline and an empty box
  (`aria-pressed`), so the state can't be missed. The last one on can't be switched off.
  The pick is kept on the device. With You off, the span bar, sharing chip, trail, saved places
  and day are hidden, and so are the sheet's Trail · Heat map and saved-places switch. With Tiles on, each heard Tile is a solid square marker
  with its name. Its edge says green, heard now by the box or phone (`signal` under five minutes
  old), steel, heard earlier, dashed amber, *Left at …* (the phone last heard it ten minutes or
  more ago), or dashed gray, old (Tile's network, or a day or more). The fold lists every Tile
  (name, where, *Heard by the box / your phone / Tile's network · 2 min ago*, and *Right here ·
  Nearby · In range · Faint* with bars while near), under a *Tiles* label below the day's time
  bar and stops when You is on too (owner 2026-12-27); a picked Tile's card takes the list's
  place there and scrolls to the top of the page under the map. Tapping a row or a marker frames it and swaps the list for its card: the recent
  places it was heard and by what, a warning line when it was left behind, and a disabled
  *Ring · coming later*. *All Tiles* or a second tap goes back. The list is re-read every
  minute while shown. Only the owner's own Tiles ever reach the box. A sighting with no
  position (the box hears a Tile before it knows its own place: *Near the box*) is listed but
  stays off the map, which shows the Tile at its newest sighting that had one, if any. The
  screen sits in a `ScreenErrorBoundary`: a drawing error says *The Location screen hit an
  error* with the message and *Try again*, never a black screen.

- **No app-open presence toast** (retired 2026-12-23, owner: *"I don't want the 'last known
  position' notification when I login, the location setting is enough"*). The L7b corner
  toast that rose on app open with the owner's latest place is gone; the Location screen
  carries that place and its freshness. The assistant still gets the owner's presence as a
  data-framed `UserMessage` prepended to the conversation in `api/agent.py::chat` (inside
  the agent's data/instruction boundary — ASSISTANT.md non-negotiable #1), owner-gated
  (present only for a location-scoped full-owner session), so a narrowed session gets none.

### Phones tab (retired 2026-12-22)

The swipe-rail Phones tab and its re-pair codes (reference mocks
`docs/mocks/phone-management/`) are gone with the JBrain app, which pairs in Device settings →
Phones & watch. Older trackers are replayed from the sharing sheet above; renaming, revoking and
deleting one is Device settings → Location trackers (settings sweep W2). The map style is Device
settings → This phone → Map style.

## jcode — code mode (retired 2026-12-23)

jcode's launcher and terminal-first session (build plans `docs/archive/JCODE_PLAN.md` and
`docs/archive/JCODE_2TAB_PLAN.md`, mocks kept under `docs/mocks/jcode-*`) were removed in
`docs/plans/CODER_SESSIONS_PLAN.md` C5; Coder below replaces them. Its External LLM endpoints
moved to Server settings → Access, and the endpoint screen keeps jcode's full-screen chrome
(the `jcode-*` classes).

## Coder — sessions in a sandbox (binding mock `docs/mocks/coder-session/a-own-screen.html`; build plan `docs/plans/CODER_SESSIONS_PLAN.md` C4)

The owner picked mock **A, "Own screen, two tabs"** on 2026-12-12 (rivals B "cockpit strip"
and C "inside jerv's Chats" kept beside it under `docs/mocks/coder-session/`). A Coder
session is OpenCode in its own gVisor sandbox, its turns rendered like jerv's. It replaced
jcode, whose **Code** tile went in C5.

- **The list** — the **Coder** launcher tile (code glyph) opens a full-screen overlay
  (`CoderScreen`): Back + "Coder", a **Today | Older** segmented control (by the owner's
  last activity in the session), and one card of rows. A row is the code glyph,
  `owner/repo @ branch`, then the state dot and word (`running` green, `starting` amber and
  pulsing — the api's `creating` —, `stopped` gray, `lost` rose), the network badge (Off
  green, Code steel, Web amber) and one line of detail (*Cloning…*, the hold reason, why it
  stopped). The live row carries the steel left bar and, while a turn may still call the
  model, the bouncing live dots. A **stopped** row offers **Start again**; the list polls
  while any row is starting or being erased. **+ New session** is docked at the foot.
- **New session** is a bottom sheet: Repository (an `https://` prefix; public https repos
  only, said under the field and enforced before the api is asked), Branch (`main`), Model
  read-only — the model a live session holds, naming it ("acme/widgets already holds
  Flash-Next"), else *The model the pooled engine serves* —, Network Off | Code | Web with
  the chosen mode's one line, **Desktop Off | On** (off by default; the same segmented
  control, `DesktopSwitch`, with its cost under it: a screen with Chromium the agent sees
  and the owner watches, 1 GB more memory, a model that can see images), the residual *Don't paste secrets here — the sandbox is
  untrusted.*, and Start session. The api's refusal (one model at a time, the live cap,
  "needs a pooled engine") shows under it as the api wrote it.
- **The session** (`CoderSessionScreen`) is its own overlay over the list: a slim header
  (back · state dot · `repo · branch` · the **network chip**, which opens a small sheet of
  the three modes as radio rows that PATCH at once and say how many downloads a narrowing
  cut · **⋯**), then compact tabs **Chat | Terminal | Desktop | Preview** (Desktop only
  while the session has the desktop). The ⋯ menu holds
  *Download changes* (shown disabled, "Coming soon"), **Stop** (*the disk is kept*),
  for a running session **Restart with (or without) the desktop** (*a fresh sandbox on the
  same disk; a running turn ends*), and **Delete…**, whose confirm says it erases the disk
  and cannot be undone. Stop and Restart are disabled while either is under way; a
  restart whose start is refused after its stop leaves the stopped panel up, its refusal
  read *Stopped, but not started again: …*. A stopped session's panel puts the same
  Desktop Off | On above **Start again**, set to what the session had (one value for the
  Chat and Terminal copies), and names the desktop to the api only when it was changed.
- **Chat** is the shipped `AgentTranscript` inside its `.fb-shell`, driven by
  `useFullBrain` in a **targeted-only `coder` mode** (it opens the session's own chat by id,
  never picks or creates one, and offers no new-chat agents), with **the one omnibox**
  below it — `Omnibox` with `modeRow={false}`, *Tell the coder…*, its Stop and its context
  meter. In place of the home mode row the box is headed by **Build | Plan** tabs in the
  same segment styling (Build steel, Plan amber; Plan's placeholder adds *Reads and
  proposes; changes nothing.*), and **the plan lives in the box as jerv's does**: a
  composer-foot `plan-pill` reads *awaiting approval* (amber) once a Plan turn has answered,
  and its *Plan* sheet holds that answer and **Build this plan**; otherwise it reads the
  newest checklist's progress (*working to plan · 2/4* while a turn runs, *plan · 2/4*,
  *plan complete*) and opens the checklist. A stopped session, with no agent to build a
  proposal, shows only a checklist's pill, on a row of its own (owner 2026-12-19: "more like normal chat, where if it makes a plan it goes into the
  combo box"). The transcript adds what only a Coder stream carries:
  - the **plan card** at the head of the turn: a read-only checklist (completed struck
    through with a green box, in progress dashed steel, pending), *N of M done*, **no
    approval** — unlike jerv's `plan_card`, an ACP plan is the agent's own;
  - `coder.<kind>` **tool rows** labeled per ACP kind (*Read a file*, *Ran a command*,
    *Edited a file*…) with the files or the command inline, and a run of **two or more of
    one kind folded into one counted row** (*Read 4 files*, *Ran 3 commands*, *Edited 2
    files* with its `+29 −2`) — the grouped-run pattern, at two rather than three;
  - each edit's **diff inside its step**: path and `+added −removed`, the hunks in the
    code-block frame with numbered lines and red / green line marks, plain text (never
    highlighted), long diffs cut at 400 lines behind *Show all*, a too-large edit as its
    note;
  - an agent-written link shows **its host beside it** (`LinkHostContext`), so a
    convincing label cannot pass as a box link.
- **A held turn** shows a line between the transcript and the composer: a spinning amber
  ring, *Waiting for the model* / *Waiting for the box update to finish* / *Reconnecting*
  (the api's `hold` reason) with a ticking `m:ss`, and *turn held, not hung*. The screen
  polls the session while a turn streams or is held.
- **Stopped**: the chat stays readable and the composer is replaced by a dashed card —
  *Stopped · the disk is kept*, a line on what starting again does, and **Start again**,
  which polls until the sandbox runs. Starting, lost and erasing get the same card with
  their own words (a lost session points at Delete…).
- **Terminal** is the shared xterm pane (`terminal/TerminalPane.tsx`, generalized from the retired jcode
  terminal by its socket URL and resize-frame shape) dialed at the relay's `/pty`, mounted
  only while the session runs and kept mounted across tabs; a refusal close names itself
  (too many terminals) and offers Reconnect.
- **Desktop** (C6b) is the session's screen, live: a thin bar with the status word
  (*Connecting…*, *Watching*, *You have control*, *Closed*; a frame silent for 20 s closes) and **Take control** /
  **Give back control**, over the noVNC view scaled to the pane. It is **view-only** until
  the owner takes control, which hands keys and pointer to the sandbox's browser and shows
  an amber line under the bar: the keys go to the sandbox's screen, never type a password
  there (the pixels are the sandbox's and can imitate anything). Unlike Terminal, the view
  is unmounted when the owner leaves the tab and dialed afresh on return. The view
  runs in a sandboxed frame with an opaque origin (`coder-vnc.html`), dialed only while
  the tab is open (each view is one of the session's two viewer slots); the frame reports
  only *connected* and *closed*, and the pane words every close itself (already open in
  two places, not running, could not sign in) with **Reconnect**. A stopped session's
  Desktop tab shows the same Start again panel; a restart without the desktop takes the
  tab away.
  **Touch** (`vncTouch.ts`, the frame's own, so noVNC never sees a finger): a pinch zooms
  the view itself up to 5× (never the sandbox's Ctrl+scroll), with a minimap in the corner
  that pans on a tap or drag, and a real mouse snaps back to fit. One finger is a
  **trackpad** by default: it steers a drawn pointer, slower than the finger when slow, the
  view following it when zoomed; a tap clicks at the pointer, a two-finger tap right-clicks,
  two fingers traveling together scroll. A chip over the desktop's corner switches to
  **Tap** (click where the finger lands, drag by pressing and moving, long-press for a
  right click) and, when zoomed, reads *2× · Fit*. Under control a strip under the view
  gives **Left**, **Right**, **Hold · drag** (the left button stays down across slides
  until **Let go**, for a captcha piece or a slider) and **Keyboard**, which opens the
  phone's keyboard on a hidden box whose changes are typed as keysyms.
- **Preview** (C4; mock `../mocks/coder-preview/a-split.html`, direction A, picked
  2027-01-02) is the page the session's dev server serves. Off, it is a centered card:
  *Preview is off*, a line on what it shows, the ports something is serving on now (5173-5199)
  as pick buttons, **Check again** and **Turn on preview**, and a fine line that its scripts
  run walled off from JBrain and that it turns off when the session stops. On, a thin bar
  holds a **Port** select, **Reload**, the **Full height** toggle and **Turn off**, over an
  amber *Untrusted page from the sandbox* line and the page in a frame (its own host,
  sandboxed with scripts, same-origin and forms only). A box without the tunnel's wildcard name
  says it has no preview address yet. Like Desktop it is unmounted when the owner leaves the
  tab, and signs in afresh on return.
- **Split stage.** While the session runs, Terminal, Desktop and Preview don't replace the chat: their
  view takes the top of the stage and the chat (the reasoning, the Worked rows, the composer)
  stays live under it, so the owner watches the agent think while it works. Terminal takes half
  the height; Desktop is as tall as its 16:10 screen needs at the phone's width, up to half. On
  a landscape screen (a sideways phone too) the two sit side by side, the view the larger at
  60%. Chat alone is the Chat tab. A stopped session doesn't split: each tab shows its one
  Start again panel. Preview takes half the height, and its **Full height** toggle gives the
  page the whole stage, the chat set aside until it is pressed again.

**Departures from the mock.** The list opens from its own **Coder** tile, not from the
Code tile, which went with jcode. No *Archived* bucket: the api has no archive, so the list is
Today | Older. A **lost** row offers no Start again (the api starts only a stopped session).
*Download changes* is a disabled menu item until its wave lands, and the delete confirm has
no *Download changes first*. The plan card sits
inside the turn's bubble, at its head, rather than above it. The composer shows Stop only
while a turn streams here (the mock draws it beside a held turn).

## Tasks — the result band (settled in a three-way review; reference mock `docs/mocks/task-session-nav/c-result-band.html`, rivals A "inline latest-run line" + B "unread-inbox reframe" retained under `docs/mocks/task-session-nav/`)

The Tasks screen (saved prompts that spawn an agent session on a schedule;
authoring + history live in `docs/mocks/tasks-launcher-README.md`) had no way to
reach a task's latest session, or to tell which task had a fresh one, without
expanding a card and comparing run timestamps. The fix is a **two-zone card**:

- **The card splits into a config header and a docked "result band".** The header
  is unchanged (health dot, name, agent badge + schedule, enable toggle, expand
  chevron). Below it, a **full-width tappable band** — recessed on `--surface-2`,
  ≥56px — shows the **latest run** as a mini session row: a status dot, the run's
  summary (2-line clamp), and `N turns · <ago> ›`. Tapping the band **opens that
  session in one tap**; the band is the primary call-to-action. A task that has
  never run shows an inert "No runs yet" placeholder; a run without a session
  (an early failure) renders inert.
- **Unviewed recognition rides `--steel`** (info/notification — distinct from the
  green health dot). An unviewed result gets a **3px steel left-edge bar, a NEW
  pill, and a full-`--text` summary**; once its session is opened the band relaxes
  — bar and pill gone, summary to `--text-2`, an **"opened ·"** meta prefix.
  Failures keep a rose dot regardless.
- **Viewed-state is device-local** (like theme / text size): a
  `jb.tasks.viewedRunAt` map (task id → the newest opened run's `started_at`),
  shared by the card band and the launcher's **Tasks tile badge** — both read
  from the same map (`frontend/src/tasks/viewed.ts`), so the badge counts exactly
  the tasks whose bands still say "new". A task reads "new" until its latest run's
  session is opened **on this device**; opening Tasks does not clear it (only
  opening the session does), so the badge tracks unopened results, not screen
  visits. Cross-device read-sync would need a server column and is deliberately
  deferred.
- **The latest run is embedded in the task payload** (`Task.latest_run`,
  server-computed via one `DISTINCT ON (task_id)` query) so every band renders
  from the single `GET /api/tasks` — no per-card fetch. Mutations that return a
  task (PUT / PATCH) re-embed it so a toggle never blanks the band.

Chosen over **A** (a subtle inline latest-run line — too easy to miss as the
recognition signal) and **B** (an unread-inbox reframe with a `New · All`
segmented sort — more screen surgery than the problem warranted, and it buried
the config behind the disclosure). C keeps the per-card model while making the
result a first-class, always-visible dock.

## Tasks — grouping & reordering (settled in a four-way review — chosen **B, "chips + move sheet"** over A "drag handles + groups", C "swimlane board", and D "organize manager"; reference mocks `docs/mocks/task-grouping/{a-drag-groups,b-chips-move-sheet,c-board-lanes,d-organize-manager}.html`, `docs/mocks/task-grouping/README.md`)

The Tasks screen auto-bucketed tasks into two **fixed, system-defined** sections
(Scheduled / On demand) with no owner control over membership or order. Grouping
is now **owner-defined**, and **B keeps the two concerns separate** — membership
is a deliberate menu pick, order is an opt-in drag — which is why it won over the
one-gesture rivals (A's cross-group drag, C's board) and the button-only manager
(D):

- **A group is an owner-named bucket.** A **chip row** (the settled `filter-chip`
  pattern) is the group switch: **All** shows every task under its group header,
  each chip narrows to one bucket. Tasks with no group fall to a trailing
  **Ungrouped** section (so existing tasks migrate untouched — grouping *augments*
  the old split rather than forcing a backfill). The Scheduled / On-demand headers
  are retired.
- **Filing is a `⋯ → Move to…` sheet, never a cross-screen drag** (composes the
  shared `Sheet`, mirroring `MoveDomainSheet`): the owner's groups as rows (current
  one ticked), an **Ungrouped** escape, and a **New group…** row that creates a
  bucket and files the task into it in the same tap.
- **Order is an opt-in "Organize" mode** (the reorder toggle in the top bar). It
  arms an in-place **grip** on each card — drag to reorder **within a group only**,
  or focus the grip and use **↑ ↓** (the accessible/keyboard path, the D insight
  carried across as the drag equivalent). Organize mode also reveals **inline
  rename** and a **tap-again delete** on each group header; deleting a bucket
  **SET-NULLs its tasks back to Ungrouped**, never deleting them.
- **Persistence.** A task gains `group_id` (FK, `ON DELETE SET NULL`) + a 0-based
  `position` within its bucket; groups are their own owner-only RLS table
  (`app.task_groups`, migration 0137). One `POST /api/tasks/reorder`
  `{group_id, task_ids}` is the authoritative write behind **both** a within-group
  reorder and a move (the client sends the destination's full ordered id list with
  the moved id appended). `GET /api/tasks` returns tasks pre-sorted by position;
  `GET/POST/PATCH/DELETE /api/task-groups` manage the buckets.

Rejected: **A** (one drag does membership + order, but cross-group drag over a long
list fights autoscroll and offers no non-drag path), **C** (a swimlane board — one
group visible at a time loses the overview and horizontal paging fights vertical
drag; over-built for a handful of tasks), and **D** (button-only organize manager —
reliable and accessible, but less tactile; its ▲▼/keyboard path was folded into B's
Organize mode instead of shipping as its own screen).

## Tasks — the Edit task page (owner's pick **B, "summary rows"** over A "tabs" and C "folding sections", 2026-12-22; reference mocks `docs/mocks/task-editor/`)

The page is the task's **name** and **prompt** up top, then one grouped list of rows, each
showing its current value and opening the shared `Sheet` with that setting's controls and a
**Done**:

- **Agent** — the five agent cards (and, for the curator, the *Reads* presets and the radio
  warning), shown as *Jerv* or *Curator · everything*.
- **Schedule** — the kind tabs and their fields, shown as *Weekdays · 6:45 AM*. The **Place**
  tab (`on_place`, owner 2026-12-27) picks *I arrive* / *I leave* (a pick-one) and one of the
  enabled saved places from a select, and its hint says it runs once per crossing about a
  minute after, skips one heard more than 15 minutes late, and turns on *My location history*
  (a Curator task: the location scope). Picking the tab switches that permission on; only Jerv
  and Curator offer it, and moving a place task to another agent drops it to *On demand*. A place task
  can't be saved until a place is picked; its card heads *When I arrive at Home*, meta *armed*.
  Above the Place fields sits **Say when it runs** (`src/tasks/TriggerRule.tsx`, owner
  2026-12-27 picked "say it, then blocks" from three mocked takes): a words box and a full-width
  steel *Make it pieces* button. The box reads the words (`POST /tasks/rule-from-words`) and
  fills the direction, place, who and rule; each guess it made shows in an amber *Check:* note,
  and a name it couldn't match says to pick it below. Under the Place fields, the **Only if**
  blocks: a group heads *All of these* / *Any of these* (a pick-one), each piece is a card with
  a 3 px left edge (amber for days and times, violet for a Tile) and a 44 px ×: *On these days*
  (seven round day toggles, at least one stays on), *Between* (Morning / Afternoon / Evening /
  Night chips, then two time inputs; a window may pass midnight), *A Tile* (a select of linked
  Tiles and *Stays behind* / *Comes with me*, with a hint that it is checked about 3 minutes
  after the crossing). A dashed *+ Add a condition* opens Days, Times, A Tile, and (top level
  only) A group, one level deep. Last, **Reads as**: the whole trigger as one sentence (*Runs
  when I leave Home, only if it's Wednesday to Friday and it's between 5 AM and 12 PM and Keys
  stays behind.*).
- **Without asking** (jerv only) — the house's TVs as chips; a picked one may be cast to with
  no card. Under them, a *Search my past chats* switch (off by default) lets the run search
  past chats with no ask card (only chats open to search, until the run ends); with Web still
  on, a hint says a page could try to steer the unwatched run, and suggests switching Web off. The value reads *Casts to
  Kitchen* (or *Casts to 2 TVs*, *Searches past chats*, or both) in `--ok-text`, or *Nothing,
  asks first*. A group switched off in Tools replaces its control with a line saying so. An amber note says the limits: only the task's own runs, only 30
  minutes from a run's start, and a scheduled run that starts more than 30 minutes late asks.
  Above that note, *Your data* (owner, 2026-12-27: standing permissions belong in the task's own
  screen) holds a switch each for *My location history* and *Health statistics*, both off by
  default, and under Health statistics an indented *Food log* switch (`ted-delivrow sub`), on
  by default and shown on and disabled while health statistics are on; on, every run reads them
  with no card until switched off here, and with Web on a
  hint says what it reads can reach a web search. The value then adds *reads your location
  and health statistics*, and the task's card a line *Reads your location on every run.*
  Below, *Always asks* lists deleting things and sending details off the box, locked.
- **Tools** (jerv only) — a switch per tool group (web, casting, past chats, making, reminders,
  radio, PC, cameras, helpers), shown as *All tools* or *8 of 9 groups*. A group that's off is
  never offered to that task's runs. Your own data is not here: it is switched on in *Without
  asking*.
- **Pads** (jerv only; `docs/archive/SHARED_PADS_PLAN.md` S4) — first an *Its own pad* switch
  (a pad only this task's runs write, kept from one run to the next), with *Open <name>*
  once the pad exists, opening the shared-pads sheet on it without its Chats tab; a switch on
  before the first save says saving makes it. Then *Shared pads*: a row per pad with its
  initial and an **Off · Read · Edit** `PickOne` bar, as a chat's Settings section has, a pad picked
  and deleted since listed as *A deleted pad* so it can be set Off. The same amber note says
  the 30-minute limit and that a run changes what a pad says but never makes, renames, merges
  or deletes one. The own pad's sheet has no Delete: its switch is the off. The value reads *Its own
  pad, 2 shared*, or *None*.
- **Attachments** (`screens/TaskAttachments.tsx`, binding mock `docs/mocks/task-attachments/`,
  `../plans/TASK_ATTACHMENTS_PLAN.md`) — the files every run gets, read only, shown as *None*,
  *3* or *3 · 1 read at start* (*Save the task first* on a new one). Its sheet lists each with
  its kind glyph, name, kind and size, note and a *Read at start* (steel) or *When it needs it*
  pill, then dashed *Upload a file* and *From Artifacts* buttons (off at 10). A row opens that
  file's sheet: Open, Name, *Note for Jerv*, *Read at start · When it needs it* (only a text
  file, at most two), where the copy came from, and *Remove* (two taps) · *Replace…* · *Save*.
  *From Artifacts* opens the picker: *This task's runs · Kept · All chats* tabs, a name search,
  tiles grouped by chat with a check to pick, a tile a run can't read dimmed, and *Add N*;
  refused picks say why in place. Each change saves at once, outside the page's *Save changes*.
- **When it finishes** — push, home card, and the locked *Saved to history*.

A run's chat shows the task's files at the top of its first message as a *Brought from the
task* card of file chips, and the Artifacts shelf tags each *read only* in place of the person mark, since the owner didn't send it. In a task run's chat, a long-pressed artifact's menu adds **Add to the task** under Open, with a micro line saying it copies into the named task for every later run, then *Added to “…”* or the refusal; a task that holds 10 says so and the action is off.

The open task card adds one `--ok-text` micro line under the prompt when it may cast or
search past chats without asking. Switching a task away from jerv drops the two jerv rows and saves no allowances.

## Tasks — Upcoming (future tasks; owner's pick **A, "Upcoming above standing"** over B "two tabs" and C "one agenda", 2026-12-22; binding mocks `docs/mocks/future-tasks/` A, D, I)

A future task is work a chat booked for later (`../plans/FUTURE_TASKS_PLAN.md`). The Tasks page
shows every chat's at once, read under the owner's whole context
(`frontend/src/tasks/Upcoming.tsx`, `GET /api/future-tasks`). Amber is pending throughout.

- **Chip row.** *All · Upcoming N · the owner's groups · Ungrouped*. The Upcoming chip's words are
  amber, and on it is amber-tinted with an amber border; it filters to future tasks only. N counts
  every row to come, hidden chats' too.
- **In All, Upcoming comes first**, under an *UPCOMING N* header with *next in 14 days* at its
  right, then the standing groups unchanged (headers, cards, result bands, the Edit task page).
- **One card per chat**, soonest due first. Its head (≥48px) is the amber calendar tile, the
  chat's name, its chip (violet *Jerv*, or the domain chip, rose *Health*, for a firewalled chat)
  and a chevron, and it opens the chat. Its rows, soonest first: the day block (weekday over the
  date, *TODAY* over the time today; amber within a day, rose once missed), the title, then the
  time and the note's first line, or for a repeat the amber ↻, its cadence and *3 of 6 left*
  (only its open run is listed), and a 44px ✕ (*Cancel series* on a repeat). A tap opens the
  detail sheet; an ask's tap opens its chat at the card.
- **One state pill** under the title: *Waiting · you're in this chat* (amber, a dot that pulses,
  held still under reduced motion), *Queued · 2nd in line* (neutral), *Running now*, *Needs your OK*
  (amber), *Missed · it couldn't start in time* (rose, with a row of 44px *Run now* amber ·
  *Reschedule* · *Drop* rose; a repeat's missed run has no Reschedule), *Failed · its error*, and
  *Done · told you at 7:02* (green). A row merely waiting for its time has none.
- **Budget bar** (`role="meter"`) under the chips whenever the Upcoming chip is on, or once 40
  are set: *46 of 50 set*, an amber bar and *4 left*, inside an amber-bordered card.
- **The hidden line.** A chat whose Settings hide it from Tasks still runs and counts, so one
  muted line says *+1 in a chat you hid from Tasks · Show*; *Show* adds its card, dashed.
- **Ran this week**, folded under a group-style header with its count: each row a card with the
  day block, the title, the repeat's next run and runs left, and the green *Done* pill; a tap
  opens its chat.
- **Organize mode** leaves Upcoming as it is: no grips, ordered by time only.
- **The detail sheet** (`frontend/src/tasks/FutureTaskSheet.tsx`, the shared `Sheet` titled
  *Future task*): a head line (the calendar tile, *From <chat> ›*, a steel link that opens it,
  then who booked it and when, and an amber *in 14 days* chip); *Title*; *Runs at* (*Next run*
  on a repeat) as a field, with 44px pills *+1 hour · +1 day · +1 week · Pick…* that move the
  draft and a *Pick…* that opens a date-time field; on a repeat a *Repeat* row (*↻ Every 2 weeks
  · 3 of 6 left · last run Feb 2*) that opens a − / + stepper which can only end it sooner;
  *What jerv will do*, editable, saying *Saved as your words* once changed; *If it can't start on
  time*: *Run up to 6 h late · Skip it* as a `PickOne` bar ("Pick-one control"); *Tell my phone when it's done* (a
  green switch, *After each run.* on a repeat); and the foot *Cancel task* (*Cancel series*, or
  *Drop* on a missed run; rose outline) · *Run now* · *Save* (amber, live once something
  changed). The box's refusal (*Pick a time at least 15 minutes ahead.*) shows above the foot in
  its own words and the sheet stays open. A running, done or asking task reads only.
- **The launcher's Tasks badge** adds each finished future task whose chat hasn't been opened on
  this device since (`ft:<chat id>` in the `tasks/viewed.ts` map, stamped whenever a chat opens).

## Sub-agent spawning surfaces (settled; build plan `docs/archive/SUBAGENT_SPAWNING_PLAN.md`)

When `jerv` fans out web-sandboxed `research` sub-agents (the
reserved `spawn_subagent` hatch, `docs/reference/ASSISTANT.md`), two surfaces show them. The
**layouts** were chosen in a three-way review (rivals retained as the record); an
adversarial review then re-opened the gate, and the revised mocks added the
failure / cancel / long-fan / budget-exhausted states (scenario switchers) and
dropped the persona-as-color scheme. The owner **re-confirmed** the revised mocks —
the gate is settled.

**Persona is a `kind` enum, rendered as a NEUTRAL text tag (or a per-persona glyph
on a neutral disc) — never a color.** The earlier "research=steel / review=violet /
summarize=green" scheme is **rejected**: it violates the registry rule (components
express `tone`/`flag`/`kind` enums, never colors) and collided with three reserved
meanings simultaneously — green=live/ok, violet=Financial domain, steel=agent/focus/
live-glyph. Semantic color on these surfaces stays fixed: **steel=live, green=done,
rose=failed**; persona never borrows an accent.

**In-chat live panel — chosen A "accordion step list"** (rivals B "agent cards",
C "live fan/tree"; reference mock `docs/mocks/subagent-chat-mock.html`). Below
jerv's answer bubble, the running fan renders as a bordered group ("Researching ·
N agents") of **collapsible step rows** — the same disclosure register as the
existing `ActivityLine`/`StepRow` "Worked" foot strip. Each row carries the
**stateful glyph** (steel bouncing dots while running → green `✓` done → **rose `✕`
failed**; `aria-hidden`, the status word carries state, honors
`prefers-reduced-motion`), the **label** (title-forward — it owns the row and wraps
to two lines rather than sharing it with a persona pill), a live **status word**, and
a thin progress bar; tapping a row expands its neutral **persona tag**, its **trace**
(thinking + tool calls), and the final **summary** — rendered as rich markdown in a
bounded scroll region so a long answer doesn't push the fan open (a failed row
auto-expands its error like `StepRow`). A depth-2
sub-sub-agent nests one indent deeper. **Required non-happy states:** a **Stop** on
the group header (cascade-cancel, mirroring the image-render Stop); the
**tree-budget meter** goes `--danger` at the ceiling (paired text value) with a
**truncated** synthesis variant on `tree_budget_exhausted`; the header rolls up
`done · N ran · M failed`; a **row cap + "show N more" + max-height scroll region**
contains a long fan. **Accessibility:** one polite live-region summary for the whole
fan (not N live rows — avoids the announcement storm). The fan-out result is a
**registered `subagent_synthesis` tool-view** (added to the registry list in the
same PR; composed from `stat_block`/`citation_card`, standard tool-view frame — no
bespoke green panel). A won for density and continuity; B/C retained.

**Session manager nesting — chosen B "always-nested rail"** (rivals A "caret
disclosure", C "inline chips"; reference mock `docs/mocks/subagent-sessions-mock.
html`). A spawning chat shows its sub-agents **nested beneath it under a vertical
connector rail** (a depth-2 agent indents one rail deeper). **Children are excluded
from top-level bucketing** (filtered by `parent_session_id != null`) — they never
appear as their own top-level rows; the rail **collapses by default once
`subagent_count` exceeds a threshold** (and for any archived parent) so a large fan
doesn't bury the dense Chats list. The **group toggle is a real `button`** with
`aria-expanded`, and the tree uses `role="tree"/"treeitem"` + `aria-level`. Each
child row reuses the live-turn glyph + neutral persona tag + status (incl. **failed
rose**); the parent badge distinguishes `N running` / `done · N ran` / `… · M
failed`. Every chat with a live turn shows the glyph — `activeTurns` is a list —
because several chats stream at once (owner 2026-12-17: "We need to accept concurrent
agent chats"): each chat holds one turn, the composer's send turns into Stop only for
the open chat's own turn, and Stop ends only that one; a fifth concurrent turn is refused
with a toast, matching the server's cap of four. The in-chat accordion reads the parent
turn's `subagent_*` events while the tree reads child session rows — see the build
plan's "Execution model".

**Helpers beside jerv — lanes** (owner's pick B, mock
`docs/mocks/jerv-helpers/index.html`; `../plans/JERV_HELPERS_PLAN.md` H2). When jerv's
spawn starts helpers instead of blocking on them (its result line reads *N helpers
started*), the fan renders as **lanes** (`HelperLanes.tsx`) instead of the accordion, so
jerv's own stream stays the thing to read. They are **a rail, not boxes** (owner's pick B of
`docs/mocks/helper-rail/`, 2026-12-29, after pick A of `docs/mocks/helper-hooks/` gave each
helper its own separate hook, which read as loose pieces with three builders): one `--text-3`
stroke runs down from jerv's card with a tee into each helper (`.fb-hl-item`) and a curve into
jerv's desk line where it ends, or into the last helper with no desk. Each helper is a name line,
the same stateful glyph (steel dots, green `✓`, rose `✕`, reduced motion honored), the label, the
role mark beside it and a state word at the right (*working* in steel, *done* in `--text-3`,
*failed* in rose), then the newest line of its work (its last search or read, else the tail of
what it is writing, else its summary once settled) on one ellipsed line as plain text (its
markdown marks dropped), and while it works a short 90px steel underline for its step budget. A
helper jerv started that has not begun (the crew runs a few at a time; its phase is still
*queued* and it has streamed nothing) shows a hollow `--text-3` ring, *waiting*, and *Waiting to
start*, with no underline. **The lanes sit in a tray hung off jerv's card** (owner's pick A of
`docs/mocks/helper-rail-contrast/`, 2027-01-01, after the bare lanes washed out on a light chat
picture): `.fb-hl` is inset from the card's sides by its 16px corner radius with its top flush on the card's bottom
edge (the chat's gap taken back, so the rail runs straight out of the card, not from under a
gap), its sides and bottom bordered and rounded. It is a shade lighter than the card: a
`--surface-2`/`--surface` mix on a plain chat, and over a chat picture its own glass, a lighter
tint with less dimming than the bubble's (`--surface-2` at 58%, `blur(14px)`, `--glass-dim`
+0.06; the owner asked for it "a little lighter"). **The tray slides shut** (owner: "more like a slidable tray"): a grab bar on its bottom lip
(`.fb-hl-handle`, a 36×4 `--text-2` bar whose pointer-only button reaches the 44 px floor; a
tap or a drag up), or a strip down the rail's whole length (`.fb-hl-fold`, over the gutter, the
keyboard's way), shuts it. **Shut leaves nothing under the reply** (owner 2027-01-01): the lanes
collapse to a bare anchor (`.fb-hl-shut`, `display: contents`), and the crew's start marker
(below) is what opens it again. Its jump reads *Show ↓*, its `aria-expanded` is false, focus
moves to it, and a tap opens the tray and scrolls to it. The two share one store keyed by the
lanes' anchor. Only where no marker can open it (a deep-research card nests its lanes with
none) does the shut tray keep its one line, *3 builders · 2 working · 1 waiting · Desk 4*
(`crewGist`; *helpers* when the crew is mixed) with a steel dot, green once all ended, and a
tap on that line opens it again. Only an opening, never a mount, eases the lanes in from the
lip (reduced motion honored). **A turn that starts a second crew** stacks its tray flush under the
first (owner 2027-01-01), so the crews read as one tray split by a hairline, each with its own
grab bar and its own start marker, never a second box floating below with a rail cut off at
its top; a shut tray between them leaves no box, so the next joins what is above it. A crew's
desk line leaves out another crew's file that none of it read (an earlier set's file repeated
on every set after it); the desk link still counts it. A tap on a helper opens **that
helper's own chat** (owner 2026-12-19: "the clicking of them brings to that entire chat
view"): while it works nothing of it is stored yet, so its chat is drawn live from the
parent's fan (`helperChat.ts`: its thinking with each search and fetch where it ran, then
its answer) in the same bubble a jerv turn uses, with the composer off (its own loop owns
the session); once it settles its stored transcript is read in, its last view holding
until that read finds the turn (it is written just after the helper reports done). The crew's
talk shows as steps of its work: what it asked jerv, shared, or told another helper, and
jerv's direction to it ("jerv says · …"), in its lane line and its chat alike. A working
helper's chat has one control under its bubble, **Stop this helper** (a 44 px rose-text pill),
which ends that helper alone; the parent turn and its other helpers go on. **A helper's chat
reads as its talk with jerv** (owner's pick A of `docs/mocks/helper-chat/`, 2026-12-21, after
"Chats that are helpers should basically get full height thinking"): jerv's brief (read off
the call that started it while it runs, its stored first turn once settled) and jerv's words
(`message_helper`) sit right like the person's own (`.fb-hs-jerv`); what the helper asked jerv,
shared or told another helper sits left (`.fb-hs-helper`); between them each run of its
thinking shows whole in a violet trace with no capped box (`.fb-hw-trace`, "Thinking…" with
the pulse while live), and every other call is a one-line step row (`helperTimeline`). Its
answer is the turn's own bubble, with the Worked chip and no Thought chip. **Back returns to the parent chat** (a home-surface back layer
above the chat; any other way of opening a chat drops it), and every session row a turn
links to, the roster card's included, opens the same way. With no chat to open, a tap
shows the accordion with **Show as lanes** under it. One polite live region counts the
running helpers. Stop is the expanded fan's header Stop (the owner removed the dock pill above
the composer, 2026-12-19: "Just remove it"). Lanes show only while the turn streams; on settle the persisted `subagent_synthesis`
roster card takes over, as it does for a fan jerv blocked on (which keeps the accordion
while live), so a finished and a reopened chat read the same.

**Where jerv started its helpers** (owner's pick A of `docs/mocks/helper-start-marker/`,
2026-12-21: "a small component where they were initiated that says something about them
being started and the progress is down at the bottom"). While the lanes run under the turn,
the spawn's own spot in the answer, where the roster card lands on settle, holds a one-line
marker (`HelperStartMarker`, `.fb-hsm`, a 44 px button on `--surface-2`): a steel dot (green
once all ended), *N helpers working · K done*, a short segment per helper (steel running,
green done, rose failed), and steel *Live below ↓*, which scrolls the lanes into view. It
reads *Below ↓* once every helper has ended. A deep-research-family turn draws none, its lanes
nesting in the stage instead. It goes with the lanes on settle, the roster card taking its
place, so that spot is never empty.

**Working helpers stay in view** (owner 2026-12-21, pick B of `docs/mocks/helper-sticky/`,
"keeping the component that we already have just making it sticky to the top when we
scroll"). Once a crew's marker and its lanes have both scrolled above the chat's top while
any of its helpers works, the same marker pins over the chat's top (`PinnedHelperMarkers`,
`.fb-hsm-pin`), under the reminder strip and beside its tucked bell, its jump reading *Live above ↑* and still scrolling
the lanes into view. It is drawn beside the chat rather than in it, since the chat is shifted
by part of a pixel while a reply streams. It lets go when the reader scrolls back to the
marker or lanes, or once the last helper ends, leaving the marker in the answer as it was.

**The crew's desk** (`archive/BUILDER_AGENTS_PLAN.md` B1, mock 2 of
`docs/mocks/builder-agents/`): once any file is on the desk (the chat's `desk/` pad files), each
one branches off the helper it belongs to (owner 2026-12-24: "tabbed over to the helper it was
shared to"; `deskPlaces`): the helper that owns it (saved it, or was handed it), else the one
helper that read a file jerv or the owner shared. A file two or more helpers read is the crew's
common reference and shows once, on jerv's line, with *read by N* (owner 2026-12-29: the same
page.html under every builder read as noise). A helper's files hang on a short rail of their own
(`.fb-hl-files`), each row (`.fb-hl-fl`) ▤, the name in underlined mono, then *from jerv* when it
came from someone else and its age (*4m*, ticking each minute); only its **newest** shows (owner
2026-12-29), with **+N more ›** at the row's right, which unfolds the rest in place on that rail
and ends in **Show less ‹**. While a builder's newest file shows on its branch, the lane no longer
repeats that name in amber. The rail ends on jerv's own line (`.fb-hl-desk`, after pick E of
`docs/mocks/desk-refresh/`): *jerv shared* **name** *· 1m · read by 2* for a file the crew
shares (else the newest no single helper holds), then **+N · Desk · M ›** at the right (**Desk · M ›** with no others); with
every file placed, it reads ▤ *Desk* … **M files ›**, so the line always has words on it and the
whole desk is always one tap away. Its buttons keep the 44px floor in both directions. Every line keeps the 44px tap floor; the desk is re-read as a helper stashes and as
jerv's own desk calls settle. A file opens the **Desk** sheet on it; jerv's **Desk** button opens its list: *N
of 16 files · size*, one row a file with who saved it (a helper by its lane label, *shared by
jerv*, *by you*), lines, size and version, then the one-writer rule as a `--text-3` foot. A tap
reads the file with its versions (the Artifacts panel's file view), **‹ Desk** returning to the
list; an open sheet stays while it is read. The Artifacts panel lists desk files under their own
**Desk · N** heading below the pad's.

**Helpers and builders read apart** (`archive/BUILDER_AGENTS_PLAN.md` B3, mocks 1, 4 and 5 of
`docs/mocks/builder-agents/`): each lane carries a role mark beside its label (`.fb-hl-role`,
*helper* and *reviewer* in violet, *builder* in amber, the one place the lanes take a non-semantic color), and a
builder's lane names the desk file it last wrote in amber mono (`.fb-hl-file`, `--warn-text`
like the mark's words, `--violet-text` for a helper's) until that file shows on its own branch below, its step bar steel as ever and filled
against a builder's default 112 steps. The lane's label reads
*Label, builder, state, on desk/file*. The settled roster's persona tag is amber for a builder
and lists each member's desk files under its row (`.tv-syn-desk`). On the Artifacts shelf a
crew piece's tag reads *by <member> · draft* until jerv marks it final or source, and a **▣ Crew**
chip beside ★ Finals and ◆ Sources narrows the shelf to the crew's work, shown once the shelf
holds any. A working builder's chat shows each card it makes (a page, a document) in step order after
its words, live from the spawn's events (mock 3); a card over 32 KB, or one made before a
reload, shows once the builder settles. While a builder's render waits its turn or runs, its lane
line reads what that tool reports (*Queued 2nd for a render*, *Rendering 40%*, *Splitting the
song into stems*) in place of its last step, the same `.fb-hl-tx` line, gone when the step ends.

## GrowBot — the desk robot's screen (owner, 2026-11-10 — binding mocks: `docs/mocks/growbot-flash/b-growbot-screen.html` (G2, variant B) for the flash sheet, and `docs/mocks/growbot-personas/b-three-tabs.html` (G4, variant B, "three tabs") for the body, personas and phones; rivals retained in each mock set's README; plan `docs/plans/GROWBOT_PLAN.md` §2c, §3, waves G2 and G4)

GrowBot has its own launcher tile and screen, because the owner opens a persona every day and
flashes a robot once. The tile's second line says who is wearing the body (or that `growbot` is
down). There is one body and several personas (owner, 2026-11-10): a persona is a creature's
soul, and it can live on a phone alone or wear the body.
Built in wave G4c: the three tabs, the launch sheet, *Who wears*, the hand-over banners, *On
another phone* and a persona's page with *Soul*, *Memories*, *Checkpoints* and *Manage*.

- **A tab per job** (a segmented control under the top bar): **Personas** (with its
  count), **Body**, **Phones** and **Voices** (with its count). Each tab keeps its own scroll;
  four tabs are each sized by their words so a label and its count never wrap.
- **Personas.** One row per persona: an initial in a disc (a violet ring while it wears the
  body, a steel ring while it is open on this phone), its name, and where it is in words beside
  its dot (*on this phone · wearing Fish*, *alone on Pixel 6a*, *not open · last on this phone 2
  days ago*). Tapping the row opens the persona's page; the row's **Open** button (steel
  primary) raises the launch sheet. Under the list: *Tap a persona for its soul, memories and
  checkpoints. Open asks where it goes.* The tab's foot is *New persona* (primary) and
  *Import*. *New persona* is a sheet: *Its name*, then *Start from* (*A fresh creature*, or the
  personality of any checkpoint, *Sprout — Before the beach trip: its personality from 29 Oct.
  Memories start fresh.*), then *Make <name>*.
- **The launch sheet** (*Open <name>*) has three big choices, each saying what happens to the
  body and to the phone it leaves before the tap: **On this phone, alone** (*No legs. It moves
  from Pixel 6a. Sprout closes here — it's kept on the box.*), **On this phone, wearing Fish**
  (violet; *Captain Bolt lets go and carries on alone on Pixel 6a.*, or *It takes Fish's legs.*,
  plus *Fish is off — its legs move once it's on.*; *Opens again, still wearing Fish.* when it
  already wears Fish here, since every tab of the rider's phone may drive it; disabled with the
  reason only when the key is revoked) and **On another phone…** (*Two codes to scan, alone or
  wearing Fish.*).
- **The creature opens in place** (owner, 2026-11-13). *On this phone* shows the creature as a
  full-screen view over the GrowBot screen, not a browser tab: a top bar with a back chevron and
  the persona's name (Back, or the platform Back gesture, closes it and ends that session here)
  and a worded *Browser* exit on the right that opens the same persona in a tab on a fresh link
  (the way out of a blank frame, e.g. an untrusted `:8444` certificate). It shows *Opening
  <name>…* while the link is minted. From an address the creature does not let frame it (the
  owner site, the owner app's WebView, a subdomain PWA), the launch falls back to a *tap here to
  open it* toast. Camera and microphone grants then belong to the app's own name, not `:8444`.
- **Body** (owner, 2026-11-16 — binding mock `docs/mocks/growbot-body-tab/a-remote-rows.html`,
  variant A "remote plus rows"; rivals B "tabs inside Controls" and C "cockpit", and the
  problems it fixes, in that set's README). The tab had grown to about five phone screens with
  two drives, a seven-row walk list, clipped trick chips and developer tools among the everyday
  controls; now the everyday remote fits about a screen and everything else is one tap away.
  Per robot, top to bottom:
  - **The robot's card**: its name, its state in words beside the dot (on · seen 20 s ago /
    off · last seen 3 h ago / key revoked — can't connect), who wears it (*Sprout is wearing it,
    on Pixel 6a.* or *Nobody is wearing Fish — it stands still until a persona connects.*), then
    one row, *Fish's key* (*Pairing code, New key, Revoke key*), that opens the robot's sheet:
    the pairing code and the key's age, *New key* and *Revoke key* (rose at rest, a second tap
    within 3 s, disarming on its own), and a line that *Who wears Fish* is in Device settings →
    GrowBots. **Who wears Fish** moved there in the settings sweep (W2): a radio list of
    *Nobody* (*Fish stands still.*) and every persona with where it is; picking one open on a
    phone hands it the legs there, and the hand-over is said as it is here. A persona open on no
    phone is shown but disabled there (*open it on the GrowBot screen, wearing Fish*): opening
    one is this screen's launch sheet. A revoke closes the sheet; a revoked body's card shows
    the facts and *Reflash <name>* itself, and a rose banner says no persona can wear it until
    it is reflashed. A robot just paired opens its sheet and says to pick its wearer in Device
    settings → GrowBots.
  - **Controls for <name>** (below), the remote.
  Then *Add a robot* (secondary), then **For GrowBot's developer**, a dashed disclosure closed
  by default (*Brain log · walks and spins*) holding *Share a brain log…* and the *Walks and
  spins* card. With no robot yet, the tab is *Add a robot* and that disclosure.
- **Phones.** One row per phone that has opened GrowBot (a phone outline, its name, what it
  holds: *Captain Bolt · wearing Fish*, *Sprout · alone*, *nothing open*), with a violet *Fish*
  tag on the one wearing the body. *A phone holds one persona at a time, and a persona is open on
  one phone at a time — opening it elsewhere hands it over.* Then *Set up another phone*
  (primary), *A phone won't open GrowBot?* (open on this tab: the Android *Nearby devices* hint,
  the certificate note and *Download the box's certificate*), and *Sign out every phone*
  (danger, armed: *Tap again to sign every phone out*), after which each persona stays on the
  box.
- **Voices** (owner, 2026-12-24 — binding mock `docs/mocks/voice-id/a-record-sheet.html`,
  direction A "record in a sheet"; rivals B and C in that set's README; plan
  `docs/plans/VOICE_ID_PLAN.md` V2). The household's voices, shared by every persona, so the
  words say *every persona* and never one persona's name. *Who's talking: when a voice here
  speaks, every persona knows who it is. A voice it doesn't know, it guesses — a man, a woman or
  a child.* Then one row per person: their profile photo (or the initial) in a disc with a
  green dot (amber until known well), the name, five pips (two samples each) with *14 samples · knows well* (10 or more) or
  *4 samples · getting there*, and *Last heard 2 h ago* or *Not heard yet*. Under the list the
  lock footnote: *No recording is kept — only the voiceprint, a row of numbers made from it.
  Voiceprints name people, so they stay on the box and every persona shares them.* The foot is
  *Test recognition* (secondary) and *Add a person* (primary).
  - *A person's sheet* (tapping the row; plan `docs/plans/FACE_ID_PLAN.md` for the photo):
    first their face: *Their face · 3 of 5 photos* (or *No photo yet*) with a line (*Photos of
    their face, close up, let every persona know them on sight. Three or more, from a few
    angles, work best.*; with one or two, *A few more, from other angles, make it surer.*), then
    a strip of 64 px photos, newest first, each with a small *×* that arms to a rose *Remove?*
    (a second tap takes it), and a dashed *+ Add photos* tile while there is room (the camera or
    the library, several at once; *Saving…* while they go up). Five is the most; picking more
    keeps the first that fit and says so. A photo the box finds no face in
    shows its words in rose. Then the pips and count, *Known since*, *Last heard* and
    *Learned from N s of speech*, an amber note under 10 samples (*4 samples is a start, so
    Quorra may be mixed up with someone. Three more lines help.*), then *Record three more
    lines* (primary), *Start over* and *Rename* side by side, and *Delete Quorra's voice*
    (danger, armed: *Tap again — forget Quorra's voice*; toast *Every persona forgot Quorra's
    voice.*, no Undo, since the prints are gone).
  - *The record sheet* (*Add a person*, *More of Quorra's voice*, *Re-record Quorra*): *Their
    name* when adding, then *Hand them the phone. Read each line out loud, in an ordinary
    voice.* and three line cards. The one to read is steel; a caught one turns to a green tick
    with *Caught · 3.3 s of speech* and an *Again* link. Under them the round mic (rose and
    pulsing while it listens, *Stop*), a live 28-bar level meter, steel while it hears a voice,
    and *Listening — 1.4 of 3.2 s*. A line is caught on its own at 3.2 s of speech; a stop with
    under 1.5 s keeps nothing and says so. *Save voice* comes once all three are in; a line the
    box refuses shows the box's words on that line, in rose, and is read again, while the lines
    it took read *Saved*. Closing the sheet turns the mic off. The mock's face link is not built
    (the box keeps none).
  - *Test recognition* (owner, 2026-12-24: *"a button that says test recognition … it should
    kind of live show who it is"*, then *"This should have fit all on one visible view … camera
    and mic should go for the testing all at one time"*; binding mock
    `docs/mocks/voice-id/d-test-face-and-voice.html` B, *who's here*; plan
    `docs/plans/FACE_ID_PLAN.md` §2b). One screen, one button. Opened, it reads *The camera and
    the mic together: everyone in view, and anyone talking, shows up here as the creature would
    know them. Nothing is kept.* over a full-width primary *Start testing*. Running, it is a
    small live preview (30% of the screen's height at most, its width from the frame's own
    shape, the front camera mirrored and its boxes with it, a round *⟲* to turn to the back
    camera), each face boxed green with its name (known), amber dashed with *Quorra?* (a maybe)
    or gray *?* (a stranger); then the live bar, an 18 px level meter with *Looking and
    listening — talk, or take turns* / *Hearing someone…* and *Stop* beside it (one tap stops
    both); then *who's here*, one line a person: their disc, the name, *face 0.68* (*face
    0.31?* for a maybe, *face —*) and *voice 0.71* / *voice —* chips, and *seen + heard*,
    *seen*, *heard*, *maybe seen* (amber) or *not here* (dimmed), those here first; *Someone
    new* gets its own line (*1 face*, *maybe a man*). A face holds 1.5 s, a voice 4 s. A frame
    goes every half second and a clip every 1.5 s of talk, each one in flight. Either may be
    refused (*Camera blocked …*, *Microphone blocked …*) and the other carries on; a camera that
    gives no picture says so in five seconds. Both go off after five minutes or on closing.
- **Violet is the body** everywhere (the ring, the wearing choice, the tag, the hand-over
  banner), so it never reads as the steel primary. Color is never the only signal.
- **Every move says what happened.** A launch or rider change that moves anything shows a
  violet banner that stays until *OK* (*Captain Bolt is wearing Fish on this phone. Sprout let
  go of Fish and carries on alone on Pixel 6a.*); one that moves nothing is a toast. When
  another phone takes a persona or the body, this screen shows the same banner.
- **The first open on a phone** shows the certificate note once (*First time on this phone*,
  with *Download the box's certificate* and the Nearby devices hint) before it opens.
- **On another phone** (from the launch sheet or *Set up another phone*) is a sheet for a phone
  signed in to nothing, like the robot's cradle phone: *It opens as* (a chip per persona),
  *With the body?* (*Alone on that phone* / *Wearing Fish*, each saying who lets go), a warning
  when that persona is open elsewhere, then two codes on white cards, *1. Scan with the phone's
  camera app* (the box's setup page) and *2. Scan from the setup page's Scan the code* (a
  one-time ticket naming the persona and, optionally, the body, re-minted every 100 s). *Copy
  code 2 as a link instead* copies the same one-time, two-minute link: that is "launch a
  persona from a link" (owner, 2026-11-10); there is no standing link.
- **A persona's page** (tapping its row) has a ‹ back chevron, its name with where it is under
  it, its own tabs (*Soul* · *Map* · *Memories* · *Checkpoints* · *Manage*, the counted ones with a count
  pill as on the Chats panel's segments), and *Open <name>…* in the foot, which raises the launch
  sheet.
  - *Soul*: *Personality and settings — tap to edit* as rows (Personality, Expression, Name and
    description, Dreams, Thinking, Body, each with a one-line preview and ›). A row opens the
    editor sheet (a text box, or monospace for the JSON regions) with *Save*. Every save makes
    an automatic checkpoint first (*Before editing personality*), and its toast has *Undo*. A
    bad save is refused in place and says *Nothing was saved* (*That isn't valid — check the
    brackets and quotes.*, *It can't be empty — the creature would have no voice.*). A locked
    note under the rows and in the personality editor: *Child-safety rules are always added
    after the personality. They can't be edited here, in a soul file or in the creature.*
    Thinking and Body say *While it wears Fish, the robot's own settings win over these.* A
    persona open on a phone reloads with the edit the next time it is idle, and the editor says
    so. Then *What it remembers — tap to edit*: Who it is, Bond line, Right now, Wants, Diary,
    as the same tap-the-row list with a chevron (owner, 2026-11-12: all of them editable, and
    both sections one pattern), each row's second line a one-line preview (Right now: its state,
    mood and rule count; Wants: *Calls itself <name>* and its wants; Diary: the newest line and
    when), and *<self name> writes these itself … Every edit saves a checkpoint first.* A row opens a
    sheet: a text box for Who it is (20 to 1600 characters) and the Bond line (empty allowed,
    240), *Right now* and *Rules it has learned* (one per line, 24 at most), *Calls itself* and
    *Wants* (one per line, four at most), and the diary as one dated field per line, newest
    first, where emptying a line takes it out. Saving checkpoints first and toasts *Saved.* with
    its Undo, as a region edit does. A save sends the version the sheet opened on, so one made
    after the creature wrote again is refused (*It changed on its phone while you were editing … close this and open it again*)
    instead of dropping its new lines. Until the creature first wakes on a phone, Right now, Wants
    and Diary are plain rows saying *It writes this when it first wakes on a phone.* (no chevron):
    its seed fills them in.
  - *Map* (owner, 2026-11-17): the creature's own sketch map of the house, drawn from its soul as
    an SVG card that fits whatever it has drawn, north up. Rooms are filled rectangles labeled at
    their top, the one it is in tinted steel; doorways are amber dots on their walls; things are
    violet dots with their names (hollow when it knows only the room); a rose arrow is where it
    thinks it is and which way its camera faces. Under it, *A rough sketch: <name> guesses where
    it is from its own walking …*, then one line per room (its size, its things, its doorways)
    and *Not in a room* for the rest. Read-only: the creature changes it when told. With nothing
    drawn: *<name> hasn't drawn a map yet …*.
  - *Memories* (its count on the tab, read when the tab opens): a grid of saved views, each its
    first picture (the kind's glyph while it loads or if it can't), its name or what it is (*A
    person*, *A thing*, *Handwriting*, *A scene*, *A place*), its date and *Delete* (armed: *Tap
    again*; toast *Sprout forgot “blue mug”.*). Tapping a picture opens a sheet with all its views
    (up to 3), its kind and description, and the same *Delete*. Under the grid: *Saved views of
    people and things it has met — they name people, so they stay on the box. Deleting one makes
    it forget that face or thing; a checkpoint made before still has it.* A checkpoint row says
    how many visual memories it keeps; a restore brings them back, and *Reset* and *Import over
    it* clear them (the checkpoint made first keeps them).
  - *Checkpoints* (owner, 2026-11-12 — binding mock `docs/mocks/growbot-checkpoints/b-by-day.html`,
    variant B "grouped by day"; rivals in that set's README): the Chats panel's look. A dashed
    *＋ Save a checkpoint* row opens a sheet (*Name it*, *Save*). Then the checkpoints newest
    first, grouped under *Today*, *Yesterday* or the date, each day a card of compact rows: a
    filled steel dot for one the owner named and a hollow one for an automatic one (made before
    an edit, restore, reset or import), the name, *N vm* when it keeps visual memories, the time
    and ›. A row swipes left (the shared `SwipeRow`, as the Chats rows do) for **restore** (steel),
    **new persona** (violet) and **delete** (rose, armed: *tap again*); tapping it opens its sheet
    with the date, why, what it keeps, *Restore <name> to this*, *New persona from it* and
    *Delete checkpoint* (armed: *Tap again — this can't be undone*), so nothing lives only
    behind the gesture. *Restore* is the center confirm that names the date and says the
    current state is saved first; its toast has *Undo*. A delete makes no checkpoint, so its
    toast (*Deleted “Day 1”.*) has none. Under the days, *Delete the N automatic ones* (danger,
    armed: *Tap again — deletes N, keeps the named ones*) clears every automatic one at once.
  - *Manage*: *Face* first (owner, 2026-11-11): a radio list, *Lantern* (the default),
    *Ostrich*, *Robot*, *Ember*, *Pixel*, each with a one-line description, saved as it is tapped. It is
    not a soul write, so no checkpoint and no reload: the toast says it changes on its phone in
    a few seconds (its poll), or next time it opens. *Camera* next (owner, 2026-11-12): the
    same radio list, *Front* (the default; the screen side, which face tracking needs) and
    *Back*, saved as tapped into the persona's settings on the box (`gb_eye`), and the phone
    flips the lens where it stands; the toast reads like the face's. Until a phone has first
    sent its settings it is disabled under *Open <name> on a phone once, then pick its camera
    here.*, since that first phone makes the box's copy from its own. Then *Voice* (owner, 2026-11-12): a
    dropdown of the box's installed voices (`/api/brain/voices`, named like Settings' read-aloud
    picker: *Puck · American M*; Qwen3's speakers and the owner's own voices too, owner
    2026-12-31) headed by *Box default (Heart)* and *Same as read-aloud (Lewis)*, which follows
    Settings → Voice's voice, speed and pitch (owner, 2026-12-31: "keep grow bot on read a loud
    voice selection"), with *Play* beside it saying a
    line in the shown voice (*Hi, I'm <name>…*) so it can be heard before it is picked. Saved as
    it is picked and, like the face, not a soul write: the toast says it speaks in it from its
    next line on its phone, or next time it opens. A box with no voices says the creature shows
    its words instead. Then *When it's quiet* (owner, 2026-11-12): a radio list like *Face*,
    *Explores on its own* (the default: its quiet moments invite it to go after its wants with
    its body) or *Keeps you company* (the old quiet: it stays put, a small sound or remark at
    most), saved as it is tapped, not a soul write; the toast says it takes effect from its next
    quiet moment on its phone, or next time it opens. Then *Looking things up* (owner, 2026-11-13; the web and where
    you are joined it 2026-12-22): one checkbox, *Search and add to your notes, search the web,
    and say where you are*, that turns brain access on for the phone holding the
    persona now (its hint names that phone; with it open nowhere the box is disabled and says to
    open it on your phone first) and, once on, says *Only on <phone>, while it holds <name>.*
    Then *Rename* (the list's name; the
    creature still calls itself by its own name until told otherwise), *Duplicate* (memories and visual memories, no checkpoints), *Export soul
    file* (its memories but not its visual memories, which stay on the box), *Import over it*
    (the file is checked first: too big or not a soul says so with *Nothing changed*; a
    checkpoint is saved before it lands), *Reset to a fresh creature* (armed, saves *Before
    reset* first, toast with *Undo*) and *Delete <name>* (danger, armed: *Tap again — erases its
    memories and 3 checkpoints*).
- **Add a robot** opens the G2 four-step sheet, one primary action per step: *Plug it into the
  box* (what is on the box's USB, new robot or *Reflash <name>*, its name) → *Wi-Fi it should
  join* (the box's remembered networks as a checklist, tried in order, *Add another network*) →
  *Flashing* (three named rows: Load MicroPython · Copy its firmware and Wi-Fi · Join Wi-Fi and
  reach the box, the log behind *Show the log* until something fails) → *<name> is paired*.
  Closing the sheet mid-flash leaves *Flashing — tap to watch* on the Body tab. Each failure
  says what happened and the recovery, never "see the log".
- **Controls for <name>** (owner, 2026-11-12: *"anything they could do in the original
  application"*; laid out as the 2026-11-16 variant A) is one card under each robot's card
  (`components/GrowbotBodyControls.tsx` around `components/GrowbotMovePanel.tsx`): its state
  beside a dot in the head (*Ready*, *No creature* in amber, *Off*), then:
  - **Walking with <short name>**, one row opening the **Walk with** sheet. A library name's
    short name is the part before its first colon (*Master v3: turn, walk and back up, calmer
    backing* is *Master v3*); the sheet lists *Built-in walk* (*<name>'s stock walk and spins*,
    *no training needed*) and each trained walk as a radio row with its short name, the rest of
    its name as the gist and its kind (*nose first, heading only* / *camera end first, with
    speed*); with turn policies, a second list *Turn with* (*The walk's turns* or *Built-in
    spins*, then each turn), the row then reading *Master v3 · turns with Tight spin*. A tap
    picks and closes the sheet (arrow keys only move the pick, so it stays open for them); the
    pick is remembered per robot on this phone. *Trained walks…* (*Add a
    trained walk…* while there are none) at the sheet's foot opens the **Trained walks** sheet
    (below).
  - **Tap a move | Steer live**, a segmented switch shown when a trained walk or a skill set
    can be steered; the timed pad and the live steering are one control, never two sections.
  - A strip saying how to set the robot down (with a trained walk, its short name and kind),
    or, amber, why nothing can move.
  - *Tap a move*: the driving pad (owner, 2026-11-12, after calling the first form version
    "crap"): a round recessed pad of four rounded keys, *Forward* (chevron up, toward the
    phone's screen), *Back*, and a *Spin* on each side (↺ left, ↻ right), with the card's one
    *Stop* as a rose disc in its middle. A key runs its walk or spin for the chosen time and
    stays lit in steel while it runs, a thin steel bar under the pad draining over those
    seconds. With a trained walk picked the keys steer it by heading: *Ahead*, *Left* and
    *Right* (a 90° turn), and *Back* when the walk takes a speed or *Turn* (around) when it only
    takes a heading; the answer names it (*Turning left with Quick trot for 5 s.*). Under the
    bar, what the creature said, or its own words for why not, in rose. Then the durations as
    one segmented row (*2 s*, *5 s* by default, *10 s*, *15 s*, inside the box's 1-15 bound),
    shown only here, since only taps use them.
  - *Steer live* (the dial, owner 2026-11-16: *"a kind of half circle graphics version that
    show origin and has a draggable vector"*, then *"can't we steer beyond 180°"*;
    `components/GrowbotSteerDial.tsx`): a whole circle, since the box takes any heading from
    180° left to 180° right of where the drive began, with the robot as a dot at its center,
    ticks every 45° (straight on brighter and longer) and a dashed half-speed ring. Dragging (or
    tapping) sets a steel arrow from the center: its angle off straight up is the heading
    (*straight*, *90° left*, round to *180° right* straight behind, in 5° steps), its length the
    speed (rounded to a tenth, half by default; a skill set stands and turns with the look below
    0.15, which the words call *standing*). The arrow stays where it was let go; a second finger
    on the dial is ignored until the first lifts. Under it the words (*130° right, speed 0.9*, *straight,
    standing*), then *Forward | Back* for a walk that takes a speed: *Back* backs it away still
    facing the arrow's way. A heading-only walk's arrow is all direction, always full length,
    with no *Back*; pointing it behind turns it round. Arrow keys work the dial (left and right
    5°, round through behind; up and down a tenth; Home straight on), which a screen reader
    hears as one slider. Then *Camera height* as a slider (when the walk takes it; a skill set
    takes it), then *Start driving* (primary), which becomes a rose
    *Stop driving*. With both a skill set and a picked walk, one line says
    which it steers (*Steering the skill set (look, forward and back).*) with *Steer Master v3
    instead* as a link, never a second walk picker. While no drive runs, a rose *Stop* stands in
    for the pad's, so the remote always has one. Switching to *Steer live* stops a timed move
    still under way, and switching back to *Tap a move* stops a drive, each with the card's one
    Stop.
  - **Tricks**, one line of pill chips sized to their words that scrolls sideways, never
    wrapped or clipped: the creature's own (*Wiggle*, *Bow*, *Sway*, *Stand tall*, *Get up*),
    *Escape spin left* and *right* (for the picked seconds), the library's trick policies by
    short name, and the soul's own saved gestures. Tricks stay the creature's own whatever walk
    is picked.
  - Rows opening sheets: **Follow me** (*Walks after the nearest face*, or in green *Following
    now* / *Dry run on* while one runs, which outlives its sheet closing and ends with any move
    of the pad's own; the sheet: *Follow me*
    (primary) and *Dry run*, which become a rose *Stop following* / *Stop dry run*, then
    *Camera setup*: *Measure 1 m* and *Flip frames*) and **Body test** (*A guided trial, with
    past runs and their logs*; the sheet: *Start a body test*, the live mirror of a run, then
    *Past runs* with their logs), both only with a skill set; each sheet repeats what the
    creature answered. Then **Legs** (*Calibration is in Device settings → GrowBots*), which opens
    that category: calibration moved there in the settings sweep (W2), as the robot's line's
    *Legs*, upstream's tester leg check in its own three steps, each under a rule
    with a steel number disc: *1 · Which leg* (*Move left leg* / *Move right leg*, then the *Swap
    left and right* checkbox), *2 · Straighten* (a *Left trim* and *Right trim* row each: −,
    slider ±30°, +, the value; the legs stand at the new trim once the hand stops), *3 ·
    Direction* (*Sweep left/right forward*), then *Advanced* (each leg's sign, the IMU's
    roll/pitch/yaw signs, the walk gain) and an armed *Reset calibration*, with a full-width
    rose *Stop* under it. Every change saves that one setting on the box at once (the line
    above step 1 says whether anything is saved there yet; a setting never changed here stays
    each phone's own), and a status line under it says what was done or why a move did not
    go. A robot that is off keeps its calibration editable but its moves and *Stop* disabled.
  One *Stop* stops the chip and the creature walking it together: the pad's middle, and the
  one under Legs in Device settings. The walk runs on the rider phone's motion sensors, so every move is disabled
  until the robot is on (*Turn the robot on to move it.*) and a creature wearing it is open on
  screen (*Open a persona wearing it and keep the creature on screen. Its phone's motion
  sensors run the walk.*). The **Trained walks** sheet lists the walks on the box (each walk's name,
  its kind, its size and day; *Rename* inline, *Delete* armed: *Sure?*). Once a master is on the
  box they are grouped by it (owner, 2026-11-16, `docs/mocks/growbot-master-family` B): *Masters
  and what they learned from* shows each master with a *Learned from N walks* toggle, closed at
  first, that opens its teachers on the box, each under its role (*Turns*, *Forward*, *Back*)
  with its own controls; a walk that taught a master is listed only there (under each master
  that shares it). *Other walks* holds the rest (empty: *None. Every walk on the box taught a
  master, so it is under that master above.*). With no master the one list is *On the box*.
  Then *From finished
  training jobs* (each finished GrowBot training run that left a walk, with *Add*, or an *On
  the box* tag once added; empty: *No finished GrowBot training yet. Start a GrowBot walk on
  the Jobs screen; when it finishes, its walk shows up here.*). An added walk is named for its
  kind and day (*Camera walk, Nov 14*).
- **Motion.** Sheets slide up, the restore confirm scales in, the persona page slides in from
  the right, banners drop in and toasts rise, 160–200 ms ease-out, each only when it first
  appears, all off under `prefers-reduced-motion`.
- **jpanel → Flash** recognizes a Pico on the port and hands over: *That's a GrowBot. Robots are
  added on the GrowBot screen* → *Add it on GrowBot*. There is one door.
- **Ops → Services** lists `growbot` with *N of M robots connected now*; its open body lists the
  robots with their last-seen time and links to the GrowBot screen. Down, it says that no robot
  can connect until it is back.
- **Walks and spins** (owner, 2026-11-12, binding mock
  `docs/mocks/growbot-policies/a-body-card.html`, variant A) sits in the Body tab's *For
  GrowBot's developer* disclosure (since 2026-11-16), always there, robots or not: its state beside a dot (*Up to date*, *N new or changed*, *No new
  policies*, *Upstream has moved*, *Couldn't check*), the new and changed policy files as rows
  with a new / changed / renamed / removed tag, the commits since the box's copy behind a
  disclosure, then how they come in (*ask Claude to "sync GrowBot to upstream"*, then *Ops →
  Update*), the facts (your copy, upstream, checked) and *Check now* beside *See on GitHub*.
  A box without the check shows no card. The box also notifies once per new upstream version.

## GrowBot — the brain log (owner, 2026-11-12 — binding mock: `docs/mocks/growbot-brain-log/a-share-sheet.html`, variant A; rivals B "quick buttons" and C "preview first" retained in `docs/mocks/growbot-brain-log/README.md`; plan `docs/plans/GROWBOT_PLAN.md` §2 "Brain log")

The owner shares a window of the creature's life with GrowBot's developer as one zip. It is a
rare, deliberate act, so it lives behind one secondary button and asks everything in one sheet.

- **Where.** The Body tab, under the robots and *Add a robot*: inside the closed *For GrowBot's
  developer* disclosure (since 2026-11-16), *Share a brain log…* (secondary, block). It shows with no robot too, since a
  persona alone on a phone still thinks, hears and speaks.
- **The sheet** (*Share a brain log*): a segmented pick *1 hour · 3 hours · 6 hours* (1 hour
  first); *What people said* as two choices, *Hash what people said* (selected; *Recommended.
  Transcripts and quoted speech become hashes, the way GrowBot's own diary does. The creature's
  words stay.*) and *Keep what people said* (*Every transcript as it was heard.*); *Names to
  hide* (comma-separated, *Replaced with [name] everywhere in the file, in either mode.
  Remembered on this phone.*); one dim line on what is inside, what never is, and that the creature's soul and its own words go out as written, so the names they use belong in the list; then
  *Download brain log (.zip)* (primary, block), which reads *Gathering the brain log…* while
  the box builds it.
- **After.** The sheet closes and a toast says *Saved growbot-brain-log-…-3h.zip to Downloads.
  Send it to GrowBot's developer as it is.* A refusal stays in the sheet as a rose message,
  *The brain log didn't download — <why>*.

## GrowBot — the creature's face (owner, 2026-11-10 — binding mock: `docs/mocks/growbot-face/a-ostrich.html`, variant A; rivals B "the panels' robot" and C "lantern eyes" retained in `docs/mocks/growbot-face/README.md`; built in `growbot/patches/growbot-face.js`)

A persona wears one of five faces, the lantern by default (owner, 2026-11-11; picked under
*Manage*). This section specifies the ostrich face: the panels' ostrich, so a GrowBot wearing it
and a JPanel in the same room are visibly the same family.

- **Head, ringed neck, body.** The panels' ostrich head at its own proportions, a short neck of
  rings (the owner: a long ringed neck with no body under it, and a solid neck, both read wrong),
  and the round body with its wing and tail plumes cropped by the bottom of the screen. The face
  fills the top 62% of the screen; the caption, text box and button bar own the rest.
- **The panels' eyes.** The same white eye, pupil, catchlight and lids, with GrowBot's seven
  emotions mapped onto the panels' lid geometry, so one emotion looks the same on both.
- **The pupil always shows** (owner, 2026-11-12). On every face, in every emotion, the lids
  leave at least 36% of the eye open at its centerline (scaled back as one past that, so the
  mood's shape stays) and the pupil sits in that opening; the lantern draws its pupil all the
  time, not only while thinking or looking. Only a blink or sleep shuts an eye.
- **It feels the phone tilt** (owner, 2026-11-12). Past a hand-held wobble the pupils roll to
  the low side, the head leans back toward level and the face swings a little downhill, eased
  slowly so a walking body does not shake it.
- **Its eyes follow you** (owner, 2026-11-12). With its front camera open, the pupils and the
  whole eye ease toward the nearest face the on-phone detector sees, and settle back about
  1.3 s after losing it. A touch's glance, thinking, looking, resting and sleep outrank the face.
- **The beak talks.** The lower three beak segments drop while it speaks; the crest perks when
  alert or happy and droops when tired or sleepy.
- **Upstream's sky stays.** The pixel sky, its mood hue, the stars, the sparks and the dream
  veil are upstream's, unchanged; only the 12 px rectangle eyes give way.
- **It recolors itself when asked** (the reply's `coat` verb, beside `sky`), keeps the color
  across a reload, and goes back to steel on *default*.
- **Each persona wears its own face** (owner, 2026-11-11): *Lantern* by default, chosen per
  persona on its page's *Manage* tab, and a phone already showing it changes face where it
  stands at its next poll. Without a persona (a G2 session) the phone's own choice, else lantern.
- `?face=lantern|ostrich|robot|ember|pixel` overrides that; `?face=pixel`, or a throw in the new
  face, shows upstream's own face.

### The ember — Dave's lens (owner, 2026-11-12 — binding mock: `docs/mocks/growbot-face/d-ember.html`, variant A of three lens directions; rivals B "iris" and C "dial" in the same mock)

The owner's adult persona, Dave, wears a calm, watchful lens in the spirit of 2001-era film AI,
drawn as an original design and not a copy of any film prop.

- **One lens, one light.** A brushed-steel bezel, black glass with faint inner element rings,
  and a lit core that is the pupil: white-hot at the center through red into the dark. It
  follows a seen face, rolls with the phone's tilt, and the bezel's sheen and glass glint stay
  put while the lens turns under them.
- **Red is his signature.** A mood moves the light's warmth, brightness and size and the lids,
  never its hue: happy warms toward amber, alert and scared shrink the core and burn it white,
  sleepy and tired dim it. A chosen `coat` recolors the core.
- **Lighter lids.** One big eye shows a lid far more than two small ones, so the moods' lids
  sit lighter on it (the pupil's 36% floor still holds); each lid has a lit edge, and a blink
  closes them to one glowing line.
- **The light is the voice.** No mouth: while a line plays the core swells and brightens with
  the line's measured loudness and a ring leaves the core on each syllable's rise, so a pause
  between words dims it. While the person speaks (the ear's VAD), faint rings fall inward.
  Thinking runs a small comet round the core.
- **A dark room.** The mood sky shows only as a tint behind the lens.
- **Between the pills and the trail** (owner, 2026-11-13): the lens centers 40% down the
  screen, between the status pills and the talk trail. Dead center crowded the trail, and the
  face band's own height read as high.
- **No droid beeps** (owner, 2026-11-12): Dave speaks in words and light, so upstream's chirps,
  trills and warbles play as if muted while the ember is on; their buzz stays.

## Room endpoint — the robot pet's body (settled 2026-09-13; binding mock: `docs/mocks/room-endpoint/pet-face.html`, round record `docs/mocks/room-endpoint/README.md`, plan `docs/plans/ROOM_ENDPOINT_PLAN.md`)

The pet on a **368×448 AMOLED room endpoint** (physically **29.0 × 35.3 mm**, 322 ppi), for a
**four-year-old**. Chosen **"small body"** over the rivals *eyes-only* (Vector's answer) and
*eyes + mouth*; both are retained in the mock's variant switcher as the record.

**Why a body wins here:** the emotions do not need one — lid geometry carries them — but the
*gags* do. Dance, wave, jump, guitar and above all **peekaboo** need arms. A body is only worth
its pixels if the actions use it, so the limbs are a **real rig** (two arms, two legs, per-action
poses) living inside the same transform as the head, so squash, stretch and tilt reach the feet.

Binding decisions from this round, reusable by any future character surface:

- **One whole-screen touch target, one gesture, no thresholds.** A 20 mm child target (NN/g) is
  69% × 57% of this panel — two do not fit in either axis. And 4–5 year olds produce **ordinary
  taps lasting up to 4.2 s**, so long-press does not exist at this age: any contact from 50 ms to
  ~5 s is one tap. **Never ship a long-press to a preschool surface.**
- **Touch = "I'm paying attention to you"; release = act.** Contact opens the mic and triggers a
  **sub-100 ms flinch toward the finger** (the micro-reaction, not the latency of the real
  response, is what drives perceived aliveness); release acts on what was said, or pokes if
  nothing was. This makes **press-to-talk free**, which the child-ASR evidence requires.
- **Emotion is lid geometry, whole-face motion and timing — never color.** ~17 tweened floats:
  face `{x, y, scaleX, scaleY, angle}` + per-eye `{scaleX, scaleY, upperLidY, upperLidAngle,
  lowerLidY, lowerLidBend}`. Ekman's set comes from lid **Y** and **angle**; **asymmetry** carries
  curious and silly. Color is identity and play, and is a *user choice*, not a state signal.
- **Tween by halving** (`cur = (cur+target)/2` per frame) and **never fully at rest** (a breathing
  sine always running). Blink 167 ms per half with the eye widening as it closes; saccades 200 ms,
  0–2 s apart.
- **Gags hold a bewildered face.** 4–5 year olds read a pratfall as funny when the character looks
  bewildered, and as *not* funny when it looks pained or smug. The hold is the punchline.
- **Text is a debug channel.** Pre-literate audience: every state, prompt and error must be
  expressible in animation, non-speech audio, or speech. Icons only if concrete and depictive.
- **Anti-boredom is an engine, not a content pile** — weighted-random variant pools, per-variant
  cooldowns, and a repetition penalty. Suppress recency *within* a gag, never the gag itself.
- **A recording indicator is mandatory** (ICO Children's Code), and on a pre-literate surface it
  must be a whole-panel state, not a caption.
## SDR recordings — capture, library, trim (settled in a two-round GUI review; binding mocks `docs/mocks/recording/a-tape-deck.html` for capture and `docs/mocks/recording/d-trim-sheet.html` for trim; rivals "rolling buffer" / "the log" / "trim on the scrub bar" / "trim by transcript" retained in `docs/mocks/recording/README.md`)

The Radio launcher's third tab. Build plan: `docs/plans/SDR_RECORDING_PLAN.md`.

**Capture is a tape deck.** `Record` sits in the tuner's `.sdr-actions` row beside
`Release`, arm-then-confirm (inherited from `docs/mocks/sdr-tuner/a-tuner-sheet.html`),
and while recording it carries its own elapsed time and running size. A recording is a
file: a frequency, a mode, a bandwidth, a time, a length, a size.

**The library is a list grouped by day**, newest first, each row a play control, the
frequency with its mode/bandwidth chip, a two-line transcript preview, and a right-hand
column of time / duration / size. A trailing 44px action column carries the scissors,
divided from the tappable body by a hairline — the same anatomy as `.rl-card` +
`.rl-kebab` in the Research Library, with the action glyph specific to the one thing
this surface does.

**The row expands; the scissors does not.** Tapping the row body opens an inline
expansion carrying the transcript and the row's own actions (Download, Delete —
arm-then-confirm, `.rl-action-del` styling). Tapping the scissors goes straight to the
trim sheet. The two binding mocks are split by subject — `a-tape-deck.html` specifies
capture and the library, `d-trim-sheet.html` specifies only the trim — and D draws its
rows without the expansion for focus, which does not repeal it.

**Delete lives on the row, never in the trim sheet.** A destructive action inside a sheet
whose purpose is a *different* destructive action is muddy: it would put "discard
everything" inches from "discard the parts you did not select". One sheet, one
irreversible thing.

**Sizes are always visible.** The owner runs this box remotely; a library that quietly
fills a disk is a support call they cannot answer from a phone. The header carries a
usage meter, and once anything has been trimmed its right-hand line reports how much
trimming has reclaimed.

**Nothing expires.** No retention prune. A recording the owner chose to make is not the
APRS log, which ages out because nobody chose it. The resting header line is
*"kept until you delete them"*; trim and delete are the only things that remove audio.

### Long-press Record swaps what it keeps (amends "Capture is a tape deck")

**A long press on Record swaps it between keeping the audio and keeping the closed
captions — a whisper transcript of the same reception — and the captions are kept
*instead of* the clip, never alongside it.** There is one radio, one listen session and
one capture box-wide, so the gesture changes what the single Record does rather than
adding a second thing it can do at once. A captions recording writes **no blob**: no
size, no waveform, no `.mp3`. That is the point — it is the cheap way to keep what was
said on a channel you leave running, and the transcription has already happened live.

**It toggles in place, and adds no surface.** The mode renders as a small tinted
sub-label inside the Record button, the same `<em>` treatment the mode segment gives its
bandwidth (`.sdr-bw`) — because kind and Record are one setting to the owner, and
`.sdr-actions` holds exactly the two `flex: 1` buttons already in it. Shown only when
idle: while recording, the button's interior is already the elapsed time and the running
figure. This is an in-place change to a settled surface, which the mock gate exempts.

**The swap resolves against the arming ceremony, which Record already had.** Record is
tap-to-arm then tap-to-start, so a hold *used* to arm it. Three rules settle the
collision, and each is a test:
- A completed hold **swaps and does not arm** — the trailing tap is swallowed.
- A hold on an **already-armed** button swaps and **disarms**. "Tap again" is a promise
  about what the next tap will start; changing what that is withdraws the promise rather
  than silently rewriting it.
- A hold **while recording is ignored** — the kind is fixed when the stream opens, so
  there is nothing a swap could mean — and, because the gesture never fires, the tap that
  ends it still reaches Stop.

**The running figure follows the kind.** Bytes for a clip, captions counted for the kind
that writes no file, and null for whichever the capture is not. A `0 kB` under a captions
capture would be a measurement of something nobody is measuring, and that figure is the
owner's whole argument for pressing Stop (they cannot go and look at the disk).

**A captions row in the library offers what it has, and nothing it does not.** No play
control, no scissors, no size in the meta, no download — the api refuses all four with a
sentence, and an affordance that leads to a refusal is a dead end the owner cannot debug
from a phone. What it has is the transcript, rendered by the shared `TranscriptBody` with
its confidence tinting (narrowband voice degrades in a patterned way; the numbers are
both the least certain and usually the payload), plus **Copy transcript** and Delete. Its
duration is kept — that is the wall clock the capture ran, which is true for this kind
too — and it is marked with a `CC` chip rather than left to be inferred from the missing
play control. **It does not move the disk meter**, matching the api's own
`FILTER (WHERE kind = 'audio')`; the recording *count* does, because that counts the list.

**Accessibility deviation, recorded deliberately.** The rules above ("Every overlay
surface must have a visible, tappable exit; a gesture is never the only way out", and the
swipe shortcut's "As an **enhancement only** — never the sole path") say a gesture is
never the sole path to anything. **The long press here is the sole path to the swap**, and
that is a knowing deviation, not an oversight: it follows the two shipped long-presses in
this app — the omnibox's mode tabs (`Omnibox.tsx`) and the read-aloud auto-play toggle
(`FullBrainSurface.tsx`) — which are both pointer-only, and the alternative the owner
rejected in asking for this was any new surface to hold a second control. What the
gesture does carry is the mitigation those precedents established: the **`aria-label`
names it** ("Record what you are hearing — long-press to record captions instead"), so
the affordance is announced to a screen reader even though it is not reachable by
keyboard, and a right-click (`onContextMenu`) is the desktop analog. If the swap ever
needs a keyboard path, it belongs in Settings as a device-local preference — not as a
third button in `.sdr-actions`.

**The choice is device-local** (`localStorage`, like the band picks and the theme),
best-effort on every read and write: a private window or blocked site data has to end in
a working Record button, which is the one control on this surface that must never fail to
render.

**The row's transcript is fetched when the row opens, not carried by the list.** The
"two-line transcript preview" above is what the mock draws and is **not served today**:
the list projection omits `transcript` on purpose, because a captions recording may hold
four hours of speech (~200 000 characters) and five hundred rows of that is a library
nobody could load. The row asks for its own on expand, the same way the trim sheet asks
for the waveform the list also omits — so an unopened row shows **no preview line** rather
than "(no speech detected)", which would be the library asserting a silence it never read.
Restoring the mock's preview needs a truncated `preview` column on the list route, which
is not built.

### Destructive editing of stored media — the reusable pattern

Settled here, and the first surface in the app to edit stored content in place rather
than only create or delete it:

1. **An irreversible edit gets its own sheet, never an inline control.** The edit is
   entered deliberately (a distinct action glyph on the row), and the sheet is the one
   place the user is being careful. Trimming from the row's own scrub bar was mocked
   (`e-trim-inline.html`) and rejected for this reason: a control you can brush past
   should not be able to destroy anything.
2. **Preview before commit is mandatory when the original will not survive.** If the
   edit discards data, the sheet must be able to play/show exactly what will remain
   before the confirm is pressed. This is what makes the sheet worth its cost.
3. **The confirm names the loss** — "Trim & discard rest", not "Save". Arm-then-confirm
   is for actions with no preview; a sheet with a preview has already done that work,
   and doubling it reads as nagging.
4. **A selection over a continuous medium is drawn, not typed.** Two `role="slider"`
   handles on a rendered waveform, draggable, arrow-key operable (Shift for a coarse
   step), plus explicit nudge buttons at the medium's own smallest honest unit — for
   MP3 that is one frame, 72 ms at 16 kHz, and the UI must not imply finer precision
   than the format can deliver.
5. **The saving is stated, not implied.** "Discards 1:05 of dead air — frees 509 kB",
   computed and shown live as the handles move, because the whole reason the feature
   exists is disk.

## Minecraft server screen (settled in a three-way GUI review — binding mock: `docs/mocks/minecraft-ops/b-dedicated-screen.html`)

The family's Bedrock server: lifecycle, version and updates, and who plays. The owner chose
**B — a dedicated screen**, with variant C's per-player time table in its Players section,
over A (an inline Ops card) and C (a tabbed Ops card); the round's record is
`docs/mocks/minecraft-ops/README.md`. B won because the later waves (world slots, backups,
remote play, the companion add-on) all land on this surface, it is the only variant whose
confirm weight matches disconnecting players mid-game, and it holds up best at 320 px. It
follows the Data screen's precedent of being lifted off Ops.

- **Two entry points, one screen.** A **Minecraft** launcher tile under SYSTEM carries a
  state dot and word, and flags *update*, *update failed* or *install failed* instead. The
  **Ops Minecraft tile** carries the same dot and word (green while running),
  with the glance — version and who's on, or *update available · {version} — newer clients
  can't join* — in its accessible name. Opened from Ops, the back chevron and back gesture
  return to Ops.
- **Top to bottom:** an amber "you're behind" banner while an update waits (rose after a
  failure, keeping the lockout line); a status block (state, online-now and version tiles,
  Start or Restart/Stop); **Update** (running → latest, the matched article's title and date,
  up to four lines quoted verbatim and labeled *From Mojang's changelog*, **Release notes**,
  or *Release notes not published yet* with Mojang's update page; **Update Minecraft**; the
  step list; *Check for updates* with *last checked*; the auto-update switch, default off);
  **Online now** with live session timers; **Players** as C's table (player and first seen,
  total and sessions, last seen with the day), a row opening a bottom `<Sheet>` with that
  player's totals; **Lifetime stats**; **Server** (world, mode, allowlist, how to join).
  How to join gives the LAN address and, once the box knows it, the address **from the
  internet** (its public IP, looked up every 10 minutes), each with its own copy link. When
  that IP no longer matches the one the server announces to players (`server-udp-ports`),
  a red alert says so: players outside the house can't join until it's updated.
  Stop and Start act on the game server inside the container, so a stopped server keeps its
  facts, auto-update and any update readable. A Restart reads as *restarting* through the
  server's own stopping → stopped → starting, not as *stopping*. An update failure has two
  headlines, both keeping the lockout line: *Update failed — still on {from}* (the download
  or install failed) and *{to} wouldn't start — rolled back to {from}; world restored from
  the backup (kept)*.
- **Confirms use the shared center `<Dialog>`** (`components/Dialog.tsx`, built with this
  screen as the Modal system's Dialog shell): one sentence naming who is disconnected.
  Stop and Restart confirm only when someone is on; **Update always confirms** and names the
  `pre-update-<version>` backup; with auto-update on and an update waiting, Restart always
  confirms and its title says it updates. **Every other path to the container uses the same
  words**: the Ops service row's Stop/Restart for `minecraft` route through this confirm and
  the Minecraft API, and **Restart all** confirms in the Dialog whenever players are on.
- **Honest data.** Before the first install nothing is claimed: installing and install-failed
  show only the state, an indeterminate download bar or the error verbatim, and **Retry
  install** (its own route, not a restart); version, world and join read **—**; the Update section, check and auto-update
  are hidden. No progress figure is drawn that the API doesn't report. Lifetime stats are
  the *Arrives with the companion add-on* placeholder until the API says the add-on is
  counting. Durations read like a person wrote them (`42 min`, `14h 05m`, `812 h`; uptime
  `41 d 4 h`).
- **Minecraft_Dave** gets its own card between Players and Lifetime stats: an **Ask
  Minecraft_Dave** navigation row (it starts a new chat with that persona and hands it to
  the Research tab, the same handoff a Tasks run uses; back returns here) over a **Your
  gamertag** field, saved to `minecraft_gamertag` in `/api/settings` with Save and Clear,
  the server's 422 reason shown verbatim. Its note says Dave's chats start out about that
  player.
- Accent words use the accent text tokens (see "Color tokens").

### Worlds and backups — the Worlds sub-screen (settled in a three-way GUI review — binding mock: `docs/mocks/minecraft-worlds/b-worlds-subscreen.html`)

Waves M2 and M3 (five world slots, per-world settings and game rules, import, reset, backups
and restore) hang off this screen. The owner chose **B — a Worlds sub-screen** over A
(Worlds and Backups sections in the main scroll) and C (a world-chip switcher with tabs); the
round's record, with the verified backend facts it was built to, is
`docs/mocks/minecraft-worlds/README.md`. B won because it is the only variant that puts a
world's backups, settings, rules and destructive actions together on one page about that
world (*backups belong to a slot*), it gives the 39-rule editor a full page where its sticky
live/pending note reads best, and it keeps the main screen a short page about the server.
The cost is depth: a restore from the main screen is Worlds → world → backup Sheet → restore
Sheet → Dialog.

- **One row, two pushed pages.** Under the status block a **Worlds & backups** row (a plain
  navigation row, like the Ops shortcut) glances *{world} loaded · N of 5 slots used* or the
  running job's *{what} — {phase}…*, and *last copy off the box {date}* or the amber *no world
  has a copy off the box yet*. The status block's facts are headed by a full-width **world
  loaded** tile. **Worlds** groups the slots as *Loaded*, *Other worlds* and *Empty slots*
  (empty ones carry **New world** and **Import**); with every slot used it says *All 5 slots
  in use — reset or empty one first.* A world's page has its facts (origin, seed with **Copy**
  or *unknown — not recorded*, size, played, backups) and **Load**; **Settings** with a
  **Game rules** row; its **Backups**; and **Manage** (Rename, Import over, Reset). **Game
  rules** is a third page. Each pushed page brings its own back bar, registers in the
  back-layer stack like a Sheet (so the platform Back gesture climbs one
  level, not out of Minecraft), and leaves the page beneath it inert. A pushed page takes
  focus at its back button; popping it returns focus to the row that opened it.
- **Live means loaded and running**, and every surface says which. Difficulty and Power Pack
  teleport apply live on the loaded, running world; game mode (the default for new players — anyone who has played
  keeps theirs) and cheats apply at the next restart; on the loaded world with the server
  stopped a change waits for the start; on any other world it waits for its next load. The
  rules page's sticky note follows the API's `live`, and its amber **pending** tags follow the
  API's `pending`. Saved rules are re-applied on every start. Restart-bound **pending** tags
  (the loaded world's game mode and cheats, the allowlist switch, the server settings) come
  from the box's `pending_restart`, the same on every device; only a change to a world that
  isn't loaded is remembered by the device that made it, until that world loads.
- **The rules editor** keeps the seven groups (World, Time & weather, Players, Mobs & drops,
  Crafting, Commands, Display) with plain-English labels, the rule id in mono and a *changed ·
  default X* tag; a rule a later server adds lands in an **Other** group under its own id
  rather than vanishing. Booleans are switches; numbers are steppers whose save is
  **debounced** (the value moves at once, one save when tapping or typing settles, 700 ms);
  `playerWaypoints` offers only the reported value plus *everyone*. Search filters in place;
  each group and the whole set reset to defaults, with room under **Reset all** so a toast
  never covers it.
- **Keep inventory is Off · On · Power Pack** (M10; settled in a three-way GUI gate — binding
  mock `docs/mocks/minecraft-keep-inventory/a-segmented-row.html`, owner pick A, 2026-10-11,
  with the conditions in that folder's `REVIEW.md`). The **Keep inventory on death** row
  holds the shared segmented control full-width (Power Pack takes a wider share, so it fits a
  third of 320 px at Text size 100%; no icon), then one line for what the pick means (*Everyone
  drops their things where they die.* / *Everyone keeps everything when they die.* / with
  Power Pack, the saved choice underneath and that it comes back), then a fixed help line that
  states the mode before anyone picks it — a pick can apply live: *Power Pack: players keep
  their things only while carrying a Power Pack and their own Tricorder; one pack burns each
  time. Without both, they drop everything.* Off and On write the rule; Power Pack writes the
  slot's switch (`PUT …/power-pack`); leaving it turns the switch off (back to the saved
  choice, which the sidecar pins when the switch turns on) and then writes the rule only if
  the pick differs. While a write runs the picked segment spins, the others take no picks, and
  the meaning line (one persistent status region) names the step. After **any** failure the
  rules are re-read and the inline rose line is worded from what the server now reports, with
  the sidecar's real reason (*the server is restoring a backup*, *restarting*, *isn't
  running*, *Power Pack is holding it on*); *Nothing changed* only for a 400/409 the re-read
  confirms. The toast says live from the write's own answer and otherwise *when the server
  starts* or *from {world}'s next load* from the slot. While Power Pack is on the row is tagged
  *held on by the Power Pack*, the Players summary and the world page's Game rules line say
  *Power Pack*, and the rule is left out of every changed count, the group reset and **Reset
  all** (the footer says so). *pending* is the API's own. The New world form's draft editor
  offers **Off · On** only — the switch belongs to a saved slot. The segmented control is one
  radiogroup tab stop; arrows move between segments and Space or Enter picks, since every
  pick is a write.
- **Forms are Sheets, consequences are Dialogs** (the shared shells). New world: name (40),
  seed **Random** (the box's roll, shown, with **Re-roll** — so the seed is always known) or
  **Enter a seed** (64, with a counter), game mode, difficulty, cheats, and a collapsed **World
  rules** step. Import: the Windows export help, the file and its size, refused over 1 GB
  before anything uploads, warned over 100 MB (*only uploads at home on the Wi-Fi*), a slot
  picker when opened from outside a slot, and *Settings come from the world file*; over an
  occupied world it confirms in the Dialog, promising the world in the file rather than a
  name (the box names it from the world's own levelname.txt). The upload is the raw file with
  real XHR progress and a **Cancel upload** button; the tunnel's 413 reads *Over 100 MB only
  uploads at home on the Wi-Fi.* Reset offers **Same seed** only when the seed is known and never offers **Empty**
  for the loaded world, then the Dialog asks for the world's name typed out. Load's Dialog is
  one sentence: the 10-second chat warning and backup with players on (destructive), a plain
  primary with nobody on, and no backup clause when the server is stopped. Restore picks the
  target and says what comes with it (another world's backup brings its seed and settings).
  The Dialog shell grew a **primary** tone and an optional gate under its sentence for this.
- **Backups belong to a world.** Each lists label or automatic reason (the box's `note`, e.g.
  *before loading Creative test*), *yours* or
  *automatic*, size, date, *pinned* and any download; a row opens a Sheet with Restore…,
  **Download** (a plain `<a download>` link, so the box records it), Pin and Delete. **Delete
  is disabled on a pinned backup** with *Unpin it first — a pinned backup can't be deleted.*
  Retention is explained where it acts (*N of 20 kept · pinned*, a meter, automatic ones go
  first, pinned ones are kept outside the 20) and, at the limit, names the backup the next
  one removes.
- **Jobs show what `/status` reports, nothing more**: the job's *what*, its phase with a
  one-line explanation, and the time since `started_at`, polled every 2 s while it runs. The
  only extra is on the device uploading a world: the upload's real bytes and meter. Load,
  reset, restore and import may answer *accepted* when they outlast the box's wait; the
  screen then follows `server.job` and reports the newer `server.last_job` (its `ok` and
  `detail`). While a job, an update, this device's upload or its own request in flight owns
  the server, every world action is disabled with the reason (*Wait — the server is
  {what}.*), and Start/Stop/Restart wait too. A **refusal** (400, 409, 413) shows its detail
  in a dismissable rose line and says *nothing changed*; any other failure (503, a dropped
  connection, a gateway timeout) never says that — it says the server may still be working
  and to watch for its job card. Rename, settings and rules refused while a job holds the
  world (409) show the reason and put the control back.
- **Server settings and the allowlist stay on the main screen**: server name, max players
  (1–30), view distance (5–32), the five fixed slots and Xbox sign-in, applying at the next
  restart; the allowlist's on/off applies at the next restart (turning it off confirms), names
  are live while it runs. Their *pending* tags come from `pending_restart`.

### Crash site at spawn (settled in a three-way GUI review — binding mock: `docs/mocks/minecraft-wreck/a-switch-in-sheet.html`)

A world the box makes can start at a crash site: an escape pod at spawn, with the damaged
mothership overhead (plan §"SW1–SW4 — Spawn wreck"). The owner chose **A, a switch in the
sheet**, over B (a two-picture **Start** choice) and C (the server default only). A reuses the
Cheats pattern the sheet already has. It gives a choice per world and a default in the PWA, and
its row line answers "will this one have it?" from the list. The rivals are kept in
`docs/mocks/minecraft-wreck/README.md`.

- **New world** has a **Crash site at spawn** switch row under Cheats, built the same way. It
  starts at the server default. Its line is *on — an escape pod crashed at spawn, its mothership
  overhead* or *off — the world's own spawn, nothing built*. It adds *· not the server default*
  when the two differ.
- **Reset** shows the same row under *Same seed* and *New seed*, never under *Empty*. While it's
  on, the row adds *Built on its first start after the reset.* The choice rides the confirm
  dialog into the request.
- **Import** says *No crash site is added.* Imported and restored worlds are never touched.
- **A test world** (made over the debug API to prove the crash site, plan §SW4) reads
  *test world, {date} — made over the debug API* as its origin, so the owner can tell it from
  their own. Renaming it, changing its settings, or resetting, importing or restoring over it
  makes it theirs.
- **Each world row** has one more line, *Crash site:* followed by its state:
  - *on its way*;
  - *building — the pod*, with its phase, only while that world is loaded and the server is up;
  - *didn't finish — trying again*;
  - *built*;
  - *not built* (passed over);
  - *off*.
- **The world's page** has a **Crash site** line in its facts, in the same states at full
  length. For *off*, it says why: imported, restored, made before crash sites, or started plain.
  A generated world without one also gets a note: *A crash site can't be added to a world that's
  been played — it would land on what's built there. Reset it with a seed to start one fresh.*
  There is no "add it now".
- **Server settings** has **Crash site by default** in its own block under **Save settings**.
  That Save applies at the next restart, while this switch saves at once. It is optimistic, as
  the auto-update switch is, and flips back if it's refused. Turning it off while a world is
  armed says so in the toast: *Skyblock run still gets its crash site — set when made.*

### Power Pack teleport (settled in a three-way GUI review — binding mock: `docs/mocks/minecraft-transport-switch/b-settings-switch.html`)

The world's switch for Dave's Power Pack teleport (plan §M10, transport on request; the
slot's `power_pack_transport`, on by default). The owner chose **B, a switch in Settings**
(2026-10-12), over A (a row under keep inventory in the rules editor) and C (a Power Pack
card). It is what the field is, a per-world slot setting and not a game rule, so it sits with
the other per-world settings in the shape Cheats and Crash site already use, and the rules
editor keeps meaning *game rules*. The rivals and the independent review are in
`docs/mocks/minecraft-transport-switch/`.

- **The row** sits under **Cheats** in *Settings — this world only*: the bold label
  **Power Pack teleport** (*Power&nbsp;Pack* never breaks), the amber *pending* tag while a
  change waits, the line *on — players can ask Dave to take them to their own saved places;
  each trip burns a Power Pack.* or *off — Dave won't teleport anyone in this world. Saved
  places still work with the Tricorder.*, and the shipped switch. The card's status line on
  the loaded, running world becomes *difficulty and Power Pack teleport change live; game
  mode and cheats apply at the next restart*, which is true: the pack is told at once.
- **A help box under a switch row — only when a flip can apply live.** Cheats and Crash site
  have none. This row does, because a flip can reach the running game at once, so the mode is
  explained before anyone flips it: *Power Pack teleport: a player asks Dave for one of their
  own saved places, then says Yes on a form. One Power Pack burns only if they arrive, and
  they need their own Tricorder. Wormhole gates aren't affected by this switch.* It is the
  keep-inventory row's help box (`--surface-2`, micro type, the lead words in `--text`). A
  later switch row doesn't copy it by default: it earns one only by applying live with a
  meaning the label can't carry.
- **Applying, refused, saved.** One write at a time. While it runs the switch's knob is the
  amber in-progress spinner and the line reads *Turning Power Pack teleport off…*. After a
  failure the slot is re-read and the rose line, between the switch and the help, is worded
  from what it now reports (keep inventory's rule): *Couldn't turn Power Pack teleport off —
  the server is restoring a backup. Nothing changed; it's still on.* only for a 400/409 the
  re-read confirms; a 503 or a dropped connection never says *nothing changed*. The toast
  follows the route's `applies`: *Applied live — teleport off*, *Saved — teleport off when
  the server starts*, *Saved — teleport off from {world}'s next load*. *pending* (on another
  world until it loads, on the stopped loaded world until the server starts) is remembered by
  the device that made the change, as a setting's is.
- **New world** has the same switch row under **Crash site at spawn**, on by default, with
  the line (*their own* saved places) and no help box, as nothing applies live there; under it
  the one-line *Wormhole gates aren't affected by this switch.* The choice rides the create
  request.
- **Glances say it only when it's off**, so a normal world's lines don't grow: the Worlds
  list row adds *· teleport off* (in `--text`) to its first line.
- **Not a game rule.** It is never in the rules editor, its changed counts, a group reset or
  **Reset all**.

### The Minecraft map (settled in a three-way GUI review — binding mock: `docs/mocks/minecraft-map/a-full-bleed.html`)

Plan §M8 (the viewer), §M8a (its timeline) and P3 (the chat card) share one map component. The
owner chose **A — the map full-bleed under one persistent bottom panel**, with session
navigation **3 · Days** for the timeline; B (docked bars) and C (a card with a crosshair) are the
round's record in `docs/mocks/minecraft-map/README.md`. A won because it is the only layout
whose worst case (a 320 × 568 phone with the timeline open) still leaves a usable map, and it
keeps every modal on the shared shells. **Wave 1 (shipped) is the live view; wave 2 (shipped)
is the timeline** — Days navigation, replay, trails, deaths, the world spawn and *Explored by*.
**Wave 3 (shipped) is the chat card**, Minecraft_Dave's `minecraft_map` tool-view (above), which
opens this screen on its spot.

- **Three ways in.** A **Map** row on the Minecraft screen under Worlds & backups (*{world} ·
  BlockyFox and Mira_P on the map*, or *nobody on right now*), a **Map** row on each world's
  page, which opens that world, and a tap on a chat's `minecraft_map` card, which opens the
  Minecraft screen with the map pushed on the card's world, dimension, spot and zoom (the spot
  marked). The map is a pushed page in the Minecraft screen's layer
  stack: Back, the platform Back gesture, and focus return work like the Worlds pages, but a
  vertical drag pans instead of dismissing.
- **The map** fills the phone: the box's 256-px biome tiles
  (`/api/minecraft/map/tile/{dim}/{zoom}/{x}/{z}.png?slot=`; zoom 0 = 1 px per block … 4 = 1
  px per chunk), scaled nearest-neighbor past 1 px per block up to 8 px per block. One
  finger pans, two pinch, the wheel and **+ / −** zoom; **Show everyone** frames the online
  players (else anyone in the dimension, else the explored ground). Explored ground is full
  color over the satellite survey (the seed's prediction, dimmed) — that is baked into the
  tiles. Missing tiles are shimmer-hatched while they load and finely hatched when they
  failed. While the world is live, a tile older than a minute is fetched again, which is how
  the map stays *up to a minute behind*; and when a trail has grown, at most once a minute,
  the tiles within 16 chunks of its new steps are fetched again (past the browser's minute
  of caching), so explored ground keeps up with the trail drawn over it.
- **Floating chrome:** back (top left), the **Overworld / Nether / End** segments (top right),
  and zoom in, zoom out and show everyone. Below 380 px of visible map the + / − go; below
  230 px the segments and show everyone go too. Back always stays. A **scale bar** with **N↑**
  sits bottom-left and states blocks per pixel from 2 blocks a pixel out.
- **The persistent panel** — not a `<Sheet>`; the graph Map's precedent, approved with the
  pick — has three heights (peek; the layer grid; 80 %), set by dragging its top edge or with
  its chevron, and the map always centers in the part it leaves. Peek is the world picker
  (*Castle Hill ▾*, opening the shared Sheet *Map of…* over all five slots, the empty ones
  disabled), the **Layers / Timeline** tabs and the **status line**. What you tapped sits above
  the body; on the timeline it is one row (icon, title, *X · Z*, Copy, close) so the strip,
  transport and scrubber keep their room.
- **Honest status, always visible:** *Live · N on* / *Up to a minute behind the world ·
  positions live*; *Loading map tiles · X of Y* while tiles arrive; *Server stopped* / *Map as
  of then · players where they logged off*; *{world} isn't loaded* / *Map as of {date}, when it
  was last played*; *Box unreachable — retrying…* (pan and zoom still work over the tiles the
  phone has). In the End with nobody there: *Nobody has been to the End — all of it is the
  survey*. It never says Live for a world that isn't loaded and running. **In time mode** —
  anywhere on the timeline but pinned to now — the line leads *Not live · yesterday 4:48 pm*
  in `--warn-text` with *Replaying at 600×* (or *Paused*) *· positions from the travel log ·
  terrain as of now*; under 360 px the second line goes. It never says Live there, and on the
  Layers tab it carries **Back to live**.
- **Tap anything for its coordinates**, each with **Copy X Z** (two numbers):
  - a **spot** asks `/map/point`: biome, *Explored · ground at Y 70* or *Satellite survey
    (predicted) · ground at Y ~129* (the survey's y is an estimate, so it stays out of the
    coordinates);
  - a **player** gives *online · here now*, *offline · logged off here {ago}* or, on the
    timeline, *here at 4:48 pm, yesterday*, with **Follow** and **Sessions**;
  - a **skull** gives the death in the game's own words (*BlockyFox burned in lava*, *killed
    by a Zombie*, *blown up by a Creeper* — the behavior pack's damage cause and killer) and
    when, with **Replay the minutes before** (its session from 3 minutes earlier, 10×, Follow
    on);
  - the **world spawn** (a star) gives *World spawn · where new players start*;
  - a **structure** gives *Located by the server* and whether its ground is explored or
    survey (no Y: `locate` gives none);
  - the **Nether** adds *Overworld side: X ×8 · Z ×8*.
- **Long-press** drops a pin, glides in to at least 4 px per block, toasts *Pin dropped — nudge
  it block by block*, and offers **Nudge one block** (W / N / S / E).
- **Markers:** players are discs in the four accents (`--steel`, `--green`, `--amber`,
  `--violet`, by gamertag, the same color on the map, the day strip, the chips, the scrubber's
  bands and the session list; filled and pulsing while online, hollow where they logged off)
  and never cluster. Deaths are a rose disc with skull eyes and teeth; a count badge of deaths
  only is rose-ringed. On the replay, where each shown player logged in, logged off and went
  through a portal (up to the moment) are the scrubber's glyphs on the dark halo; each taps to
  *BlockyFox logged in* / *went to the Nether* and when. **Structures** (the server's own
  `locate`, from the sidecar's saved sweep, so they draw with the server stopped) are Lucide
  outlines on an amber-ringed halo tile; markers within **40 px** merge into a count badge
  that zooms in on tap until they separate (markers on one block open the first). Every
  marker has a 46-px hit circle. Labels go tapped thing, players, spawn, structures; a label that
  would collide with another, a floating control, the panel or the scale bar moves below its
  marker or is dropped — never drawn under it.
- **Layers:** two live base layers, a radio pair: **Surface** (the default; explored ground in
  its real block colors, hillshaded, the satellite survey beyond) and **Biomes** (explored +
  satellite survey, all biome colors). The pick is remembered per device. A Surface tile the
  box hasn't drawn yet shows the Biomes tile in its place (asked for first, drawn in
  milliseconds), never a loading hole while Biomes is there to show. In the Nether
  Surface draws biomes too, and its legend says why (the top block is the bedrock roof). Height
  is listed, disabled, *later*. Overlays: **Players**; **Trails** (live, each player's latest
  session; on the timeline, everyone's path up to the moment, faint, with a bold fading tail of
  the last 5 minutes; a trail always reaches its player's disc — positions come every 10 s and
  the trails every minute, so a disc newer than its trail has the stretch since read and
  joined on at once —
  and a life's trail ends on its skull); **Deaths** (the last week's live, the range's up to the moment on the
  timeline); **Spawn · beds on tap** (the world spawn from `level.dat`, and a player's bed
  when you tap them or one of their deaths — see "Beds and respawn points on the Minecraft
  map" below; a shared map, which has no beds, calls the row **World spawn**); **Structures** (its line says *from the server's locate · exact*, or
  *searching the world · N%* while the box sweeps, with **Search again** when the world is
  live); **Explored by…** (off by default; chips *Anyone* or one player; a `--map-fog` veil at
  62 % over every chunk they hadn't come near, lifted by each chunk's first-seen time as the
  timeline plays, and read again when a trail has grown, at most once a minute); **Grid &
  coordinates**; **No-Spawn Beacons** and **Wormhole gates** (see "Beacons and gates on the
  Minecraft map" below); **Saved places**, **Villagers** and **Pets & named mobs** (see "Saved
  places, villagers and pets on the Minecraft map" below). Nothing is listed *later* but Height.
  The legend pairs *Explored · Satellite survey*, the dimension's biome
  swatches, the glyphs (player, structure, death, spawn) with the count badge, and the veil
  while *Explored by* is on.
- **The Timeline tab** (session navigation *3 · Days*). Opening it pins the timeline to now —
  still the live view, the transport's **Live** pressed — and the panel goes to its middle
  height, which ends at the scrubber (the map keeps at least 190 px). Top to bottom:
  - the **day strip**: the last week, edge to edge, from the first day anyone played (*Sun 4 …
    Today 10*), a dot per player who played that day, days nobody played disabled; the
    selected day follows the scrubber, so a week's replay walks across it. Tapping a day sets
    the range to its activity (first start to last end, 10 minutes either side), puts the
    scrubber at its first start and centers the map there;
  - **that day's sessions as chips** (player disc, start time, duration or *on now* in
    `--ok-text`), scrolling sideways when they don't fit. A chip loads its session: the range
    becomes the session with 2 minutes either side, the scrubber its start, the map that
    start (switching dimension if need be), and the chip stays pressed;
  - the **transport**: play/pause (44 px, steel tint), the speed (*1× / 10× / 60× / 600×*, one
    tap cycles), the clock and day, **Follow** (the loaded session's player; icon-only under
    360 px) and **Now** (pressed and reading **Live** while pinned to now);
  - the **scrubber**: a 28-px thumb on a 44-px track over the range, each shown player's
    sessions as bands in their color at 55 %, and above it a row of 44-px event glyphs —
    skull (deaths, `--danger-text`), portal (dimension changes, `--violet`), log-in and
    log-out — merged with a count when closer than 44 px, a death leading. A glyph jumps the
    scrubber there and the map to the spot; a death also selects itself. Arrow keys step a
    fiftieth, Page Up / Down a tenth, Home / End the ends;
  - one drag further, **Range and who's shown**: **All sessions**, the presets **Session ·
    Today · Week · All** (*Session* is whoever is on now, else the newest session) and a chip
    per player that hides or shows them.

  Playing moves each shown player's dot along their trail, interpolated between samples
  (a full-rate trail's long gap reads as standing still, then one sample's walk) and never
  across a session, portal or respawn; a player is nowhere between their sessions. **Follow**
  keeps the map on the player and, when they change dimension, switches the map with a toast
  (*BlockyFox went to the Nether*, *…died and respawned in the Overworld*); dragging the map
  turns Follow off. Playback is a local redraw — one request per range, none per frame.
- **The session list** (alternative 1's, the shared Sheet *Sessions*): *{world} · newest first*,
  radio chips **All players** and one per player with counts, then the sessions grouped by
  day (*Today · Sat Oct 10 — 3 sessions*) in micro-row cards: start–end or *–now* with an *on
  now* badge, the player under *All players*, the duration and distance, a portal glyph for a
  Nether trip and a skull count. The loaded session is highlighted; a tap loads it and closes
  the sheet. It opens from **All sessions** and from a player's **Sessions** (filtered to
  them) — the way to anything older than the strip's week.
- **Absolute sizes:** the canvas and its floating chrome (`.mc-map*` over the picture) don't
  scale with the text-size setting (see "Theming"); the panel, the Sheet and their words use
  the type tokens. The pulse stops under `prefers-reduced-motion` and while the tab is hidden.

### Beacons and gates on the Minecraft map (owner, 2026-10-12 — binding mock: `docs/mocks/minecraft-map-markers/a-always-drawn.html`, variant A as revised; plan §M26)

No-Spawn Beacons (§M16) and wormhole gates (§M12) on the full map and in the
`minecraft_map` chat card, from the pack's own records (`/api/minecraft/map/markers`), so
they draw for a world that isn't loaded, under the map's existing *as of* status line.
**Always drawn** while their layer is on: the owner's two questions — *what's protected?*
and *where does it go?* — answer with no tap.

- **Marker grammar** (the structures'): a dark `--map-halo` tile with a 1.5 px accent ring
  and a `--map-ink` glyph, a 46 px hit circle, clustering with the other point markers
  under 40 px.
  - **Beacon:** `--green` ring, shield. **Its protected square** (the 3 × 3 chunks, drawn to
    the block): a `--green` 2 px dash (6 on, 4 off) over a 4 px halo; the tapped one filled
    with `--green` at 24 %, so it reads apart from an overlapping neighbor.
  - **Gate · open:** `--violet` solid ring, the portal filled `--violet` with its swirl.
    **Gate · dormant:** `--violet` dashed ring (3 / 2.5), the same portal and swirl,
    unfilled — still a gate, *not open* carried by the dash and the empty frame.
  - **Where an open gate leads:** a dotted `--violet` line (1 on, 6 off, 3 px over a 6 px
    halo, round caps) with an arrowhead, from the gate's tile to a violet-ringed halo pin
    labeled with the place. Dotted, so it never reads as a solid trail or the Tricorder's
    8 / 6 bearing. **Into another dimension:** no line; a plate *to Nether base · in the
    Nether* by the gate.
  - No arrow badge on a gate: the solid / dashed ring and the line already tell open from
    dormant.
- **Draw order** (amended 2026-10-13 by the layers round, the review's S1 and X2): areas, gate
  lines and the tapped place's goal circle, the places gates lead to, then **every point marker
  but the players in one cluster pass** — structures, beacons, gates, the spawn, deaths, saved
  places, villages and villagers, pets and named mobs, merged under 40 px into one count badge
  whatever their kind — the selection ring, then **player discs on top**: a player is never
  under a gate, a beacon or a selection ring. A gate's violet destination pin is the one point
  outside the pass, being the end of its line; where a saved place stands on that very block
  the place's own pin ends the line instead (the next section).
- **Labels:** a gate's place or Nether plate goes to the **right** of its marker, else the
  left, else below, else above, else it is **dropped** — never drawn under or over
  anything. Every label on the map also keeps off the beacon and gate tiles, the pins, the
  player discs, and every drawn gate line (and the Tricorder bearing) other than its own,
  so a plate never sits on another gate's line and seems to say where that line goes.
- **The camera:** a gate or beacon flown to from the list lands in the middle of the
  visible map, and **Show Tree farm** frames both ends with a 72 px margin, clear of the
  floating controls.
- **Tapping a gate:** the portal on a `--violet-tint` tile, **Wormhole gate 1**, an *open*
  (`--violet-text` on `--violet-tint`) or *dormant* pill, *BlockyFox's · planted Oct 11,
  aimed Oct 12*; X · Y · Z (the middle of the ring) with **Copy X Z**; *→ Leads to **Tree
  farm** · 244 blocks north-west · X −160 · Z −140* (the arrow `--violet-text`) or *· in
  the Nether · X −20 · Z 40*; **Show Tree farm** (frames both ends) or **Show it in the
  Nether** (switches dimension). A dormant gate says *Not open yet. BlockyFox can ask Dave
  to open it to one of their saved places, standing within 4 blocks.*
- **Tapping a beacon:** the shield on a `--green-tint` tile, **No-Spawn Beacon**, a
  *protecting* pill (`--ok-text`), *placed by Mira_P, Oct 11*; the coordinates with Copy;
  ***48 × 48 blocks, floor to sky** — X 32 to 79, Z −64 to −17 (the 3 × 3 chunks round it)
  · overlaps 1 other beacon. Wild and hostile mobs vanish there; tamed, named, fed and bred
  ones stay.*
- **Layers:** **No-Spawn Beacons** (*3 in this world · each with its 48 × 48 protected
  area*) and **Wormhole gates** (*2 open · 1 dormant · a dotted line to where each leads*)
  switches, both on; an **In this world** list (every beacon, then every gate, in any
  dimension, *up at Y 210* for a sky base; 52 px rows, a tap selects and flies there); and
  legend swatches on the neutral `--map-void` (*No-Spawn Beacon · Protected (48 × 48) ·
  Gate · open · Gate · dormant · Where it leads*) with *Positions are the pack's own
  records, sent when a beacon or gate changes and again at every start.*
- **Values** in these words (the lead line, the square, the list rows) use a real minus
  sign and never break inside a number, a unit or a date (no-break spaces). The shared
  X · Y · Z box keeps the map's own digits for every kind of marker.
- **Not drawn** on the timeline's replay (they are where the pack last reported them, not
  where they were then), nor on a share link's map (the rows are owner-only).

### Saved places, villagers and pets on the Minecraft map (owner, 2026-10-13 — binding mocks: `docs/mocks/minecraft-map-layers/places-a-colour-pins.html` and `mobs-a-village-tiles.html`; plan §M8, §M4e)

The GUI gate (`docs/mocks/minecraft-map-layers/README.md`, reviewed in `REVIEW.md`) picked
**places A** and **villagers and pets A**; both extend M26's grammar above: a **round** halo pin
for a place someone named, a **square** halo tile for a thing in the world, a 1.5 px ring in
its player's color (the same token as their disc), or `--map-ink` at 55 % for nobody's, and
no new color tokens. Every one joins the single 40 px cluster pass and is a label obstacle
**keyed per marker** (`pl:`, `vg:`, `vv:`, `pet:`, `nm:` and the id), so one pet's plate never
covers another pet. Their names go by the side rule (right, else left, below, above, else
dropped). Owner-only — no share link (`app.mc_places` has no share policy, and the routes are
the owner's) — and **not on the timeline's replay**: they are where they are now.

- **Saved places** (`GET /api/minecraft/map/places`), **on** by default. Every player's places
  in the world, each a pin in its player's current color (the newest gamertag from the play
  sessions, so a rename keeps the color), always named. The row reads *7 in this world ·
  BlockyFox 3 · Mira_P 2 · Steve42 2 · each labeled*. **In this world** lists them by player
  (a colored dot, *BlockyFox's places*), in every dimension, *down at Y −12* / *up at Y 140*,
  *protected*, *gate 1 leads here*; a tap selects one and frames it.
  - **A gate's destination is matched by block** (the review's X1): a gate aimed at a place's
    very x · z in its dimension ends at the place's own pin — no violet pin; a gate still aimed
    where a re-saved place used to be keeps its violet pin there, and the place's card says so.
  - **Tapping a place:** the pin on its player's tint, the name, *BlockyFox's saved place ·
    saved Oct 11 · in the Overworld* (*moved* when it was saved again); X · Y · Z with **Copy X
    Z**; *Protected · by their No-Spawn Beacon at X 90 · Z −10* (the shield `--ok-text`; *a
    No-Spawn Beacon* when its placer isn't recorded) or *Not protected · no No-Spawn Beacon
    covers it*; *BlockyFox is 28 blocks west of it · online*; *Wormhole gate 1 leads here,
    from X 30 · Z 14* (the portal `--violet-text`) or *Wormhole gate 1 still leads to where
    Tree farm was, X −160 · Z −140* (`--warn-text` glyph); ***Goals count chests within 48
    blocks** (the circle) · 9 of the 23 iron blocks are in chests here* — this place's share of
    each open counted goal, read once per player while the map is open — and the footnote
    *Each chest counts once, toward its nearest saved place, or toward BlockyFox where they
    stand.* **No Tricorder button** (owner). The **48-block circle** round the tapped place is
    a 1.5 px hairline in the player's color over a 4 px halo with a 10 % wash, drawn with the
    lines under every tile, and the camera frames it with a 72 px margin, again once the panel
    settles round the card.
- **Villagers** (`GET /api/minecraft/map/entities`), **off** by default. Zoomed out (under
  3 px a block) **a village is one tile** with its count on a corner badge: the server's
  located village within 48 blocks keeps its amber tile (*Village · 23 villagers*), any other
  group is a neutral house tile (*8 villagers*). A village is the box's single-link grouping
  of villagers within 48 blocks; wandering traders are visitors, never counted or drawn. The
  count goes on the first corner no gate line or bearing crosses (the review's A1). A tap on a
  village zooms in until it splits: from 3 px a block each villager is a neutral disc with its
  job's glyph (book librarian, flask cleric, wheat farmer, fish fisherman, hammer the three
  smiths, map cartographer, person everyone else), merging under **22 px** among themselves.
  **Chips** under the row: *All jobs*, *Sells Mending* (when anyone does), and the commonest
  jobs; a chip retitles the tiles (*Village · 4 librarians*, *2 sell Mending*), labels the
  split discs *Librarian · Expert*, and lists the matches under the chips, **nearest first**
  (C's list: *145 blocks north-east of BlockyFox · sells Mending · job locked in*); a row
  selects and flies there.
  - **Tapping a villager:** its job glyph, ***Librarian · Expert***, a *job locked in* pill
    (traded with), *in the village of 23*; X · Y · Z; *72 blocks south-west of Mira_P* (the
    nearest online player); **every trade it offers now, by level** (Novice to its own), each
    *what it sells* over *for what* with *3 of 16 used* or *used up · restocks* in
    `--warn-text`, a trade the chip asked for on `--steel-tint`; the footnote *Its trades now,
    levels Novice to Expert. Master trades are told when it gets there.* and the age.
- **Pets & named mobs**, **off** by default: a paw tile ringed in its owner's color, a tag
  tile ringed neutral, each named. A pet whose owner the world doesn't know (they never asked
  Dave) is ringed neutral and says *owner not known yet*. A named, tamed animal is a pet, once.
  **Chips**: *Everyone's* and each known owner; one owner's chip shows only theirs (no named
  mobs) and lists them nearest that player first. **Tapping a pet:** the paw on its owner's
  tint, ***Rex***, *BlockyFox's dog · pale · sitting* (*free to roam*), X · Y · Z, *42 blocks
  south of BlockyFox · online*, and *Where Rex was as of the world's last save, …. A sitting
  pet stays put; one free to roam may have wandered since.*
- **The age is always said, honestly** (the review's S3): the box's age is the newest write to
  the world's files, which on a live world is seconds old while a mob's own record is only as
  new as its chunk's last save — so a live world reads *as of the world's last save, re-read
  every minute* with no number, and a stopped or unloaded one *as of the world's last save,
  6 min ago*. The box re-reads at most once a minute when the files change; there is **no
  "Read the world again"** (owner).
- **Legend:** *Saved place (ring: whose) · Where goals count chests (tapped)*, and while a
  mobs layer is on *Village (count) · Villager, by job · Pet (ring: whose) · Named mob* and the
  seven job glyphs.

### Beds and respawn points on the Minecraft map (owner, 2026-10-13 — binding mock: `docs/mocks/minecraft-map-layers/beds-b-with-the-player.html`, variant B; plan §M8)

Each player's one respawn point — their bed, a respawn anchor, or none (the world spawn) —
from the pack's own `spawnpoint` lines (`spawns` and `spawn_log` in
`/api/minecraft/map/markers`). **A bed shows with its player** (variant B): nothing is added
to the overview; the bed is drawn while its player, one of their deaths, or the bed itself
is tapped.

- **Marker grammar** (M26's square tile): a `--map-halo` tile ringed 1.5 px in **its
  player's color** (the same token as their disc and trail), Lucide `bed` in `--map-ink`;
  a respawn anchor uses Lucide `anchor` and is drawn on the Nether map only. A point with
  **no bed or anchor seen there** (the pack read the block and found none — Bedrock keeps a
  spawn point after its bed is broken, until the next death; review X4) has the same tile
  with a **dashed** ring (3 / 2.5), M26's *not active*. A rejoin far from home (the bed's
  chunk unloaded) never turns a known bed dashed: the pack sends `unknown` and the box keeps
  the point's stored kind until a readable check says otherwise. Labeled **Bed** (*Respawn anchor*,
  *Spawn point*) by the side rule; the tapped one **BlockyFox's bed** with the selection
  ring. It joins the one cluster pass with every other non-player marker (review X2), and
  its label obstacle is keyed per marker, `bed:` and the player (X5).
- **The respawn curve:** tapping a death draws a quadratic curve from the skull to where its
  player woke — their bed or anchor (the point they had *then*, from the change log), the
  world spawn's star, or the spot itself — 2 px in the player's color over a 5 px halo,
  with an arrowhead at the waking. Curved because it is a jump, not a path: never a trail
  (solid, straight), the Tricorder bearing (8 / 6) or a gate line (dotted). No curve when
  they woke in another dimension. It sits with the gate lines, under every tile; labels
  keep off it. A tapped bed draws the curve from each death its player woke at it after.
- **The player card** gains one line under the coordinates: *Bed · 32 blocks south-east ·
  X 70 · Z 40*, *Respawn anchor · in the Nether · X −12 · Z 36*, *Spawn point · no bed seen
  there · …*, or *No bed set · respawns at the world spawn* — said only when the pack has
  reported the player (no line otherwise) — and a primary **Show the bed** (*Show the
  anchor*, *Show the spawn point*) beside Follow and Sessions, which selects the bed and
  brings it to the middle of the visible map in its own dimension.
- **The death card** gains one line: **only where they woke** — *Respawned at their bed ·
  164 blocks north-east · X 70 · Z 40*, *Respawned at their respawn anchor · in the Nether
  · …*, *Respawned at the world spawn*, or *Respawned · 120 blocks north · X … · Z …* —
  matched to the point they had then (within 4 blocks) and the world spawn (within 16).
  **Never** an inferred *why* (no *bed missing or blocked*: the owner's ruling). **Show the
  bed** beside Replay the minutes before when they woke at their point.
- **Tapping a bed:** the bed (or anchor) on the player's `-tint` in their text color,
  **BlockyFox's bed**, a *respawn point* pill (`--steel-text` on `--steel-tint`) — *not
  seen there* (the dormant pill) for a dashed one — and *set Oct 11, 9:02 pm*; X · Y · Z
  with Copy; *BlockyFox is 32 blocks north-west of it · online*; *Respawned here after 1
  death since it was set · burned in lava, yesterday 4:48 pm (the curve)*; and *As the pack
  last sent it.* (or, dashed, *No bed or respawn anchor was seen at this point when the
  pack last looked, Oct 13 9:40 am. The game keeps a spawn point after its bed is broken,
  until the next death.*).
- **Layers:** the row is **Spawn · beds on tap**, *the world spawn, in the Overworld · a
  player's bed shows when you tap them or one of their deaths* — so it never promises beds
  the overview doesn't draw (review B1); off, it hides the star, the beds and the curves.
  **In this world** lists every player the pack has told of under a *Respawn points* heading,
  after the places (by player) and before the beacons and gates:
  *BlockyFox's bed · X −136 · Z 94 · set Oct 6*, *Mira_P's respawn anchor · in the Nether ·
  …*, *Pebble_J's spawn point · … · no bed seen there since …* (a tap selects and flies
  there), and *Steve42 · no bed set · respawns at the world spawn · X 32 · Z −8* (a plain
  row: nowhere to fly). Legend swatches: *Bed (ring: whose) · Respawn anchor · No bed seen
  there · Respawned here*, with *Each player has one respawn point, sent by the pack when
  it changes and again at every join. It shows when you tap its player or one of their
  deaths.*
- **The chat card** (`minecraft_map`, focus `bed`): the tile in `--steel` (dashed for
  `spawn: other`), *Respawn point · Overworld*, or *No bed seen there when the pack last
  looked · Overworld*.
- **Owner-only, live only:** not on a share link's map (the rows are owner-only in RLS),
  not on the timeline's replay, and not on the compact (timeline) card.

### The Tricorder target on the Minecraft map (owner, 2026-10-12; plan §M21)

With a player selected on the live map, the spot Dave has their Tricorder pointed at is
drawn as two rings and a center dot in the player's color over a halo, labeled with
Dave's label, with a dashed bearing line (8 on, 6 off, the player's color over a halo, so
it never reads as a solid trail) from the player's disc to it. The line is drawn only when
the player and the target are both in the dimension shown; a target in the shown
dimension is marked either way. The player card gets one line under the coordinates,
`.mc-map-det-tri`: a crosshair glyph, **Tricorder** then *Diamonds · 330 blocks north-east
· y -58* (a compass word, north being −z as in game; *y* only when the target has a
depth), or *Diamonds · in the Nether* across a portal. Hidden on the compact (timeline)
card and on the replay. Shared maps show it the same way. While a live scan is on (below)
the waypoint waits under it: neither it nor its bearing is drawn, and its line gives way to
the scan's.

### The Tricorder's live scan on the Minecraft map (owner, 2026-10-13 — binding mock: `docs/mocks/minecraft-scan-on-map/a-square-always.html`, variant A with C's depth line; plan §M25)

*"Dave, scan for diamonds"* puts a player's Tricorder in scan mode: every 10 s the pack
finds the nearest matching block in a 33 × 33 × 33 box round them. The map shows it from
the pack's own lines (`scan` in `/api/minecraft/map/players`), **always drawn** for every
online scanner, so *who is scanning, and is it finding anything?* answers with no tap.

- **The square:** the 33 × 33 blocks searched, centered on the block the player stands in,
  drawn to the block (`scanSquare`): **viewfinder corners** (2.5 px over a 5 px halo, in
  the player's color, up to 14 px long) joined by a 1 px hairline at 70 %. Never dashed, so
  it never reads as a beacon's protected square or the chunk grid, even for a green player.
  A **10 % wash** of the player's color fills it while a block is found. It is the
  horizontal footprint only; the depth limit is in words (below).
- **The found block** is the Tricorder target's grammar (§M21: two rings and a dot in the
  player's color over a halo), because in game it *is* the arrow's target. The 8 / 6 dashed
  **bearing** is drawn only for the tapped player. The **waypoint** under a scan is not
  drawn: two bearings from one player would misstate where the arrow points.
- **One plate:** a scanner's label is ***BlockyFox · Scanning: diamond*** (*· none nearby*
  when the scan is empty), in the name's own place and rank (players, after the tapped
  thing). If it can't be placed it falls back to the name before the drop rule drops it, so
  a scanner never has fewer words on the map than anyone else.
- **Draw order:** the squares and found blocks over the beacon squares and gate lines, under
  every tile; players on top.
- **The card**, under the coordinates, a `.mc-map-det-tri` line with a **radar** glyph
  (Lucide `radar`) in place of the crosshair:
  - **Found:** **Tricorder** · *Scanning: diamond · 13 blocks north-east · y -58* — the
    shipped `tricorderLine` with the scan as its target, so the distance is the held
    Tricorder's (across, to the block's center), never 3D; then *↓ 6 blocks below them · y
    -58* (*↑ … above them*, or *Level with them*) in `--text`, the depth a top-down map
    can't show; then, micro, *Within 16 blocks, y -64 to -36. Found 40 s ago.* — the
    vertical reach for where they stand (16 each way, cut at the world's floor and ceiling)
    and the last scan heard (the pack resends a steady result once a minute, so this is
    never more than about a minute stale) — and, when they have a waypoint, *Their
    waypoint, Tree farm, comes back when the scan stops.*
  - **None nearby:** *Scanning: diamond · none nearby*, then *Nothing within 16 blocks, y
    -64 to -36. Last scan 40 s ago.*
  - **Started, not yet reported:** *Scanning: diamond*, then *Within … The first scan is on
    its way.*
  - **Offline:** only *Scanning: diamond — resumes when BlockyFox is back on* (canon: it
    remembers and picks up again when they're back). Nothing is drawn on the map.
- **Dave's chat card:** the `minecraft_map` focus kind **`scan`** (its label the gamertag),
  centered on the scanner at 4 px a block, draws their square, block, bearing and plate from
  the live players route, and its "what it shows" block is the scanner (*Online ·
  Overworld*) with the same lines.
- **Not drawn** on the timeline's replay (a scan isn't recorded) or the compact timeline
  card. **Shared maps** follow the Tricorder target's rule and show it the same way.
- **Values** use the shipped line's ASCII minus (*y -58*), so the card's words match the
  Tricorder line beside them; numbers and units never break (no-break spaces).

### The Minecraft map share (owner, 2026-10-11 — mock reviewed in chat; plan §M20)

A view-only map for someone without a login, at `/mc/s/{token}`.

- **Share this map** is a `.mc-map-fab` (link glyph) at the right end of the top row, the
  owner's map only. It opens a Sheet *Share the map*: a note saying what the link gives away
  (*every player's live position, travel history and timeline … until you revoke it*), a
  fieldset **Open the map on** of 56px player rows (radio, gamertag, *online now* or *last
  seen …*, an ok dot when on; the checked row takes the steel tint), and **Create link**
  (`mc-btn-primary`). Made, it shows the link in a read-only monospace field with **Copy
  link** (*Copied* once done) and, where `navigator.share` exists, **Send…**. Below, **Active
  links**: one row per live link (gamertag; world · *opened N times* or *not opened yet* ·
  *last …*) with a `mc-btn-danger` **Revoke**.
- **The shared map** is the owner's map page with the owner's chrome taken away: no back
  button (a **View only** chip — eye glyph, `--warn-text`, amber being the system's
  read-only color — takes its place), the world name as plain text instead of the picker,
  no Share fab, no *Search again*. It opens on the shared player at a close zoom, selected,
  in their dimension.
- **An ended link** (revoked, or the world gone) is a centered page: an amber-tinted eye
  disc, *This map link was turned off*, one line on asking for a new link, and the
  wordmark. An unreachable box says *The map isn't answering* instead — never that the link
  ended.

### Players' goals on the Minecraft screen (owner, 2026-10-13 — binding mock: `docs/mocks/minecraft-goals/b-player-sheet.html`, variant B "expandable if clicked", look-only; plan §M24)

Each player's goals and their progress, where the owner already looks after people. The
owner picked **B** (goals with the player) over A (a Goals section) and C (a Goals tab on
the map), with one change: the glance line **expands in place**, so every goal is one tap
away from the Players table, which answers the review's B2 (*all but one goal hidden*).
The round's record and its independent review are `docs/mocks/minecraft-goals/`.

- **The glance line.** Under a player with goals, a 44 px button of its own (below the
  row's overlay, so the row still opens the Sheet): a 44 px mini bar and the first open
  counted goal as *14 / 23 iron blocks · +1 more goal* (the item in words, plural for a
  count, a mass noun left alone: *200 glass*), or *18 / 16 torches · reached*, or a flag
  and the title for a plain goal. The rest are said as **goals** (*+1 more goal*), never
  *1 more* beside a count, where it reads as items short (review B1). A player with only
  finished goals reads *No open goals · 1 done*. A player with none has no line.
- **Expanded in place**: every open goal as a 56 px row (glyph tile, title, *14 / 23*, the
  bar, the *where from · as of* line); finished goals folded under *1 done · 1 abandoned*
  (done and abandoned pills, the date, what it counted); then the look-only footnote,
  *Goals and the journal are kept by Dave from what players tell him in game. To change
  one, {player} asks Dave.* No control edits a goal.
- **A goal's detail opens in place too** (an accordion, one goal at a time), not in a
  Sheet: DESIGN's surface rule makes row-level detail an inline expansion, the Players
  table isn't a modal, and from inside the player Sheet a second Sheet would nest two
  modals. It holds the headline (*14 of 23 — 9 to go*), the big bar and its key, **where
  the count comes from** as a plain list (no card in a card, review B3): *On {player}*
  (inventory, armor and off-hand; *1 shulker box carried: what's inside isn't counted*),
  *Near {place}* per saved place with its distance and a **far** chip, *Near {player}*
  (the chests where they stand, as Dave counts them); one far line (*one per check, for
  all far places*); the files' age with **Count again**; *Counting here is free and never
  spends {player}'s deep scans*; and the goal's Journal.
- **The player Sheet** gains a **Goals** section (*N open*, the same list) and the
  player's latest **Journal** (five entries, newest first, each with its source: *in game*,
  *Dave*, *you*, *auto*), above Lifetime stats. With no goals it teaches the sentence
  that makes one: *"Dave, remind me I need 23 iron blocks"*.
- **The bar**: carried in solid `--steel`, chests in `--steel` at 45 % (`color-mix`), the
  rest `--surface-2`; reached is `--green` all through with a *reached* pill and *{player}
  can tell Dave it's done* (Dave never brings it up himself); a count that can't be made is
  the track hatched in `--border`, *— / 23*. Words always say what the colors say.
- **Honest counting.** The screen counts each player's goals once when it shows them (one
  request a player, the files as they are); **Count again** saves the running world first.
  An offline player's pockets read *counts while they're on*; a goal in a world that isn't
  loaded carries a *not loaded* pill and is counted from that world's saved files; a
  server that can't answer reads *Can't count right now — {why}*.
- **Glyphs**: a cube for a goal that counts an item, a flag for a plain goal, a check and a
  ban for finished ones. Never the Tricorder target's rings (review X7).

## Cast — notices on the house's TVs

Binding mock `docs/mocks/jpanel-cast/index.html` ("1 · PWA"), approved by the owner
2026-10-14; plan `docs/plans/JPANEL_CAST_PLAN.md` K2. Steel, like jpanel, its sibling.

- **Its own launcher tile**, "Cast", beside jpanel. Its badge counts the TVs that would take
  a notice right now; no badge when none would, or when the box has no TV finder.
- **Three tabs**: TVs, Send, Sent (the shared segmented control). The TVs tab says each TV's
  state as a word with its dot, never the dot alone: *Ready*, *Off*, *In use*, *Not
  answering*, with what it is doing under its name. Our own notice reads *Showing a notice*,
  not as somebody watching.
- **Send** is a touch editor (owner, 2026-10-15: *"just click 'add text' or 'add image' and
  then use mobile touch to zoom rotate, place the things"*). The 16:9 canvas comes first, full
  width, with two large buttons under it: **Add text** opens a Sheet with the words field
  focused and the panel's four styles, and **Add image** opens the photo picker. Each adds a
  layer, held at once, outlined with a corner handle. A touch picks up the topmost layer under
  the finger; a drag moves it, and a pinch-and-twist anywhere on the canvas (or a pull-and-turn
  of the handle) resizes and rotates the held one, settling level within 5° of a quarter turn.
  A double-tap on words reopens them. A bar under the buttons acts on the held layer: words get
  Edit, the four style swatches and Delete; a picture gets Replace, Fill screen and Delete.
  Pictures always draw under words (owner: *"picture always under text"*). The first picture
  fills the screen; later ones come in at half size, and any can shrink to 0.15 of fitting or
  grow to 4x. Up to eight layers. The phone draws the frame the TV gets, so the canvas is
  exactly what lands. Words too long or too big for the screen are drawn smaller until every
  word fits, and a line under the canvas says so. The TVs are a **cast button** beside Add text
  and Add image: the cast glyph, with a badge counting the TVs it goes to, that opens a Sheet
  *Cast to* listing every TV with its state and a check, the way a video app picks a TV (owner:
  *"replaced by a cast icon button that lets me choose tvs"*). Every one that would take it is
  picked to start with; one in use can still be picked, struck through, with a line saying it
  will be skipped. Under the editor, *On screen for*: a number with a seconds/minutes picker
  (owner: *"just needs an input a number, and a selector for seconds or minutes"*). Switching the
  unit keeps the same time; outside the box's 5 s to 5 min the line under it says so and Cast
  waits.
- **The result is a Sheet** titled *Cast to 2 of 3*, a tag per TV (*On screen*, *Turned on*,
  *Skipped*, *Didn't cast*) and why. A TV that was woken *stays on*, and the sheet says so,
  because a cast cannot turn a TV off. **Take it down** is the destructive button, shown only
  while something it cast may still be up.
- **No down-swipe dismiss** (owner, 2026-10-15: *"Cast page should not hide on swipe down"*;
  since 2026-12-14 no card closes on a swipe down): a downward drag on the canvas is a move,
  not a way out. The chevron and the platform back gesture still climb.
- **What was composed is kept** (owner, 2026-10-15): leaving Cast and coming back reopens Send
  with every layer, TV pick and time where they were left. It lives in memory, so a reload of
  the app starts clean.
- **Sent** is one row per send with the frame as its thumbnail, newest first, kept a week. Each
  row has a pencil, *Edit again* (owner: *"to quickly iterate on previous casts"*): it opens
  Send with that cast's TVs and time on screen, and its layers still movable when it was sent
  from this phone since the app opened; otherwise its frame comes back as one picture to build on.
  It replaces whatever Send held, unasked: iterating on a past cast is the point of the pencil.
- The TV preview's sheet is drawn in the TV frame's own near-black in both themes, like the
  panel composer's glass: it is a picture of a dark screen, not a themed surface.

### The floating cast button (owner 2026-12-22, binding mock: `docs/mocks/cast-float/mock.html`)

Owner: *"if we are streaming I think we need another component that will be kind of like the
timer that kind of floats on the top right … when I click on it it'll expand my casting being
done and I can bring it down if I want to."*

- **While anything of the box's is on a TV**, one round button floats at the top right of
  every screen (`CastFloat`, over the screens and under the sheets): the tucked timer bell's
  size and spot, the cast glyph in steel with a red live dot so it never reads as a timer, and
  a badge counting TVs past one. A cast belongs to the house, not to the chat that started it,
  so it shows everywhere. It goes away with the last cast.
- **Under the bell, never over it**: when the open chat's reminders are tucked, the bell keeps
  its spot and the cast button takes the next one down.
- **Both floating buttons drag** (owner 2026-12-26: *"the timer and cast icons that float should
  be draggable for their position, snapping into locations when released"*;
  `components/snapFloat.tsx`). A press that travels 8 px is a drag, not a tap. Let go, the
  button glides into the nearest of six spots: either side, at the top (its spot above, which
  is kept as no spot so the bell rule still holds there), the middle, or just above the
  omnibox. A spot another floating button holds is passed over. Each button's spot is kept on
  the device (one for every chat's bell); a bell on the left opens its *going off* tip
  rightward.
- **While one is held, a round delete target** shows at the bottom middle, just above the
  omnibox, its words under it (owner 2026-12-26: *"bottom middle should be a way to … release
  and delete"*, *"this would stop an ongoing cast as well"*). Dropped on it, the cast button
  stops every cast; the bell cancels every timer in that chat. The drop is the confirm.
- **A tap drops a panel** from the top: *Casting to N TVs*, then one row per TV with the frame
  it was cast (a video's poster, a camera's still; *LIVE* on a camera), the title, the TV and
  who put it up (*from Cast*, *from Cameras*, *started by Jerv*, *rule: …*), how long it has
  been up and the time it comes down (a countdown in its last five minutes). Each row's
  **Stop** quits that TV alone and reads *stopping…* until the box's next read drops it.
  **Stop all** sits in the foot past one TV and takes a second tap within four seconds. The
  scrim, the chevron and Escape close it.
- **Each row has the TV's volume** under it (owner 2026-12-24: *"add volume control to … the
  little cast button"*): the speaker glyph, − and + a step of 5, a slider sent when it is let
  go, and the level. It is the set's own volume, so it reaches a YouTube video in the TV's own
  app, and it only moves while that row's cast is still the one on the screen. A set whose
  volume only its remote moves says so in place of the slider; a refused change says why under
  it. No slider for a TV whose volume can't be read.
- **A row with a player** (a video, a track, a camera) has a **Remote** toggle beside its Stop
  (owner 2026-12-24: *"one maybe another popped down for a remote control"*). It drops, under
  the row: a scrub bar with the time it is at and how long it runs, sent where it is let go
  (owner 2026-12-25, for a live stream: a red **LIVE** within 30 s of live, else *59 min
  behind* as a quiet button that jumps back to live, and the bar over only what it can
  rewind; a live picture with nothing to rewind shows LIVE alone, with *Paused* when paused);
  then back 10 s, a round steel play/pause, ahead 30 s (off while at live), and mute (red
  while muted). Each key waits for the TV, then the
  panel reads again; a playing video's time runs on between reads. A still has no remote.
- It reads `GET /api/cast/now` every 15 s while nothing is up, 8 s while something is and 3 s
  with the panel open, and not at all with the app in the background. A TV the box can't
  reach says so on its row and stays listed. A row drops the moment the box sees its cast
leave the TV for 10 s (`ended_at`, with `ended_why`: turned off or closed, something else
took over), not only when its time is up. The phone pairing code never appears.

### The floating watch button (owner 2026-12-27, binding mock: `docs/mocks/widgets/watch-layouts.html` screens f1-f3)

Owner: *"watchers should be like a cast or a timer with a little pop-up circle icon thing."*

- **While any widget watch is open on the box**, one round button floats top right on every
  screen (`components/WatchFloat.tsx`, `.watch-float`): the cast button's size, a ring around an
  eye that empties as the watch runs down (the running watch that ends first). It stacks under
  the tucked timer bell and the cast button at their CSS spots, so the three never overlap, and
  drags between the six spots with its own kept spot; dropped on the delete target it stops every
  watch. Several watches share the one button with a count badge.
- **After a push today** it turns amber with a pulse and an amber badge of the pushes since the owner
  last opened it, until he opens it. **Red with "!"** while any watch is failing; gray with a pause
  glyph while every watch is paused.
- **A tap drops the cast button's panel**, *Watching N widgets*, one row per watch: the widget's
  newest picture (paused ones grayed), its title, its time left, its newest news line (the Tasks
  rows' words and colors), and **Pause**/**Resume**, a tap-twice **Stop** and **Go to chat**, which
  opens the chat at the watch's receipt. It reads `GET /api/agent/watches` every 30 s with nothing
  open, 15 s with a watch up and 4 s with the panel open, and not in the background.

### The chats list's watch pill (owner 2026-12-27, binding mock: `docs/mocks/widgets/watch-layouts.html` screen cl)

A Chats row whose chat holds an open watch shows a pill beside its turn count, where the timer chip
sits (`agent/WatchPill.tsx`, `.watch-pill`): a 16 px ring of the time left and *1:15* in green, or
*pushed* (amber, after a push today in the owner's zone), *failing* (rose) or *paused* (gray), with
*·2* when the chat holds several (the word is the one that matters most of them: failing, then
pushed, then running, then paused). It comes with the chats list (`watch_pill`) and is gone once the
chat's last watch ends.

## Home network — the house's DNS (settled in a three-way GUI review — binding mock: `docs/mocks/home-network/a-devices.html`)

Chosen by the owner 2026-11-01 over "who's being told" (by company) and a live log; plan
`docs/archive/HOME_DNS_PLAN.md` wave B. The owner's worry is what the TVs send businesses,
so **devices lead**, ranked by how much of their recent traffic was refused.

- **Its own launcher tile**, "Home network" (the shield), beside Cast.
- **Status card first**: a dot and a word (*Blocking ads and trackers* / *Blocking paused*),
  a timed pause's *Back on by itself in N min*, the week's lookups, blocked and share, and one
  faint line: *Pause or turn it off: Server settings → Network.* Blocking for the whole house
  is a standing choice, so the settings sweep (W2) moved the switch to Server settings →
  Network → Protection (*On / Pause 30 min / Off*); the per-device and per-site rules stay
  here.
- **Devices · most tracking first**: kind tile (a TV is amber, so the TVs stand out), name, a
  rose meter of the blocked share, *N of M recent blocked · ip*, the share in rose, a
  chevron. The share is a sample of each device's latest lookups (AdGuard counts no blocks
  per device), so the copy says **recent**, never "this week". A device the box did not
  sample (past the busiest 24, or its read failed) shows *—* and no meter, ranked last:
  unknown is not "0% blocked".
- **Results are a toast** at the bottom edge that clears itself after 3 s, so a failure is
  seen however far the list is scrolled. The owner's own rule repaints the log at once: an
  allowed name loses its strike-through and leaves the Blocked view without a reload.
- **A device** (back chevron + its name): a header card with ip, the week's lookups, the
  meter and a rename pencil; **Who it tried to reach** (each refused name, *Caught by
  {list}*, count); **Recent lookups** with a Blocked / All segment, blocked rows struck
  through in rose with a *blocked* badge.
- **A name** opens a Sheet: *Blocked* / *Allowed* pill, *you allowed it* / *you blocked it*
  when the owner's rule decides, then **Allow for every device** (green) or **Block for
  every device** (rose), and *Go back to what the lists say* when a rule of the owner's is
  set. The footnote says why allowing exists: a TV menu that broke behind a list.
- **States are banners above the status card**, never an empty screen: DNS down (rose, with
  the box's reason; the card reads *Not answering* with its switch disabled, and the list
  says *No log while the DNS is down.*), one address only (amber: the router forwards, devices can't be told
  apart; rows are not tappable), and nothing using it yet (steel: Spectrum's router keeps
  DNS for itself, so it says to set DNS by hand on a TV, with the box's own address).

## Home network — watched devices (owner's pick C, "Timeline lanes", 2026-12-29 — binding mock: `docs/mocks/lan-devices/c-timeline-lanes.html`; rivals A "folded list" and B "ring cards" retained there; plan `docs/plans/LAN_DEVICES_PLAN.md` L3)

The owner watches a few chosen devices come and go on the home Wi-Fi (their own phone first, to
test with the Wi-Fi off and on). Built at the **top** of the Home network screen, above the DNS
part, whose banners stay with it (`screens/LanDevices.tsx`, `screens/LanStrip.tsx`).

- **One clock for every device.** *Watched devices* with a *24 h | 7 days* `PickOne`; one card
  holds the axis (*6 AM · noon · 6 PM · now*, or the day names), every device as a lane (dot,
  name, *Online 2 h 10 min* in its tone, *· 67%* faint, an 18 px strip), hairlines at each
  tick or midnight and a 2 px steel **now** line at the right edge, laid over each lane's bar
  only: run down the whole lane they crossed the name and *Online 8 h 51 min · 99%* (owner,
  2026-12-29). Strip colors: green
  answered, rose at 0.32 checked and absent, the surface before it was watched and after now,
  amber from the check it just missed (*Missed a check · offline at … unless it answers*), gray
  while the box can't look. A share counts only from when the device was added, and says so:
  the hint reads *The share is over the last 24 hours; for Jeff's Pixel, since you started
  watching it.* for a device added inside the range (a phone watched nine hours read *99%*
  under "over the last 24 hours", owner 2026-12-29), and a device's page says *since you
  started watching it* under its share in place of *this week*.
- **Both graphs pinch and drag; *24 h* and *7 days* are presets** [decided] (owner,
  2026-12-29: "on both of these graphs they should be zoomable with the pinch zoom type
  gestures and Panable"). Box vitals' pattern (`components/usePlotGestures.ts`, shared with
  the GPU graph, over `components/plotView.ts`; the window math is `screens/lanWindow.ts`):
  two fingers pinch the window's width between 15 minutes and 7 days, one finger drags it
  back through the week the overview reads (a window reaching past a day reads `range=7d`),
  and a tapped preset puts it back on the preset at now. While the window is
  away from now, a row under the lanes reads its start and end (*yesterday 6:03 PM · Back to
  now · 2:03 AM*), no preset is lit, the ticks re-space to the width (5 minutes to 12 hours,
  day names past two days) and each share is over the time shown. A device's **Each day**
  lanes zoom together on the clock: the top lane holds the window, a day wide at most, and
  each lane below shows the same clock times a day earlier, named by its day; a drag past
  midnight walks every lane back a day, as far as the stretches kept (31 days), read again
  with `spans?since=` once the bottom lane leaves what was loaded; *Back to now* and a double
  tap return to today midnight to midnight, and the picked day's stretches stay its whole day.
  A lane is a button, so a finger is captured only once it drags or a second lands, and the
  click a drag ends in is swallowed (never a keyboard's): a tap still opens a device or picks
  a day. On the overview a tap opens the device, so a tapped preset or *Back to now* is the
  way back there.
  Vertical drags stay the page's (`touch-action: pan-y`); ctrl + wheel zooms and a sideways
  scroll drags on a desktop.
- **The screen's parts may not shrink** [decided]. `.hn-screen` is a column flex container
  inside `.screen-body`'s definite height, and a card's `overflow: hidden` makes its automatic
  minimum height zero, so the cards shrank to fit: *Each day* showed Today to a clipped Fri,
  the day's stretches a thin strip, and *Settings* ended at the wait hint, hiding the push
  switch, *Name* and the device's tasks (owner's Pixel, 2026-12-29). Every child is
  `flex: none` and overflows into the scroller, as on Box vitals and Cast.
- **Then the dashed *Watch a device*** and **Comings and goings**: the last 24 hours newest
  first, seven then *Show N more*; an offline row adds *Last seen … · noticed …* (the wait is
  the gap). The first check finding a new device is not a "came back online".
- **The watch's own trouble is a banner above the lanes**, never stale states: *The box can't
  see the Wi-Fi right now* (amber; every device reads *Unknown*; also when the watch's report is
  over 150 s old) or *Location sharing is off* (steel; nothing is checked while it is). Either
  way the lanes turn gray from the last check that looked, and that gray is left out of every
  share rather than counted as away.
- **Downtime is the watched time it wasn't online** [decided] (owner, 2026-12-29: "Wi-Fi devices
  should also show the amount of downtime in hours too"). Each lane's share reads *· 43% · 2h
  35m off*, a day lane has it under its share, and the picked day says it in full. Time before
  watching began (the device's first check, when that came within 90 s of adding it, else
  when it was added), and the gray, count as neither online nor offline, so a device online
  since its first check reads 100% with no offline row. Downtime under a minute is not
  shown; with a minute or more the share never reads 100% (`pct` holds it at 99%), so the
  share and the *off* text always agree, and Brain's Wi-Fi tools read it the same way. The
  share, the downtime, the day's totals and the rows always add up: one pass over the
  stretches, merged where they overlap (`lanTime.watchedTime` and `gaps`).
- **A device** (back chevron, its name, a rename pencil): a head card (kind tile, the state word
  in its tone with its line, the week's share large on the right); **Each day**, seven day lanes
  midnight to midnight with each day's share, and its time offline small under it in muted rose
  (*2h 35m*; a dash for a day it wasn't watched), today first and picked (steel tint), tap a
  day; **{Day}** with *1 h 58 min online · 2 h 35 min offline*, then its stretches *12:50 PM →
  2:05 PM* each with an *online* word in muted green and its length (*→ now* in green for the
  open one), and between them each gap a minute or longer as an *offline* row (rose dot, the
  word in muted rose), newest first: one alternating timeline, like a person's day of home
  and traveling; **Settings**: *Wait before offline* as a `PickOne` of 1, 2, 3, 5, 10, 15 min
  (*checked every 30 s*; phones 5, other devices 1; the box's floor is 60 s), two switch
  rows, one push each way (owner, 2026-12-29: "I want options for push on off and on network
  separate"): *Left the Wi-Fi* and *Back on the Wi-Fi*, each *A push to this phone* or
  *No push · history is still kept*, *Name*, a row per task that uses it (opens it in
  Tasks), the MAC, *private address* and last address in mono; then **Stop watching**, the
  two-tap destructive button (*Tap again: stop and delete its history*). The mock turned a
  device's tasks to On demand; the box keeps them on the device kind, never running, so the
  hint says *Its task stays, but won't run until you give it another device*.
- **The screens are live** [decided]. While the page is visible, the overview and a device's
  page hold the box's event stream open (`GET /api/lan-devices/events`; owner, 2026-12-29: "do
  this via push, at least for the pushing out to the UI aspect") and re-read on each change
  or watch-status event (a burst of events within 250 ms is one re-read, and an event
  during a read is one more after it), with a read a minute behind it; while the stream is
  down they re-read every 5 s and reopen it on a backoff that resets only once a stream has
  stayed up 30 s. A change of range keeps the stream; the box ends a stream after 30
  minutes, and the screen reopens it. They read at once when the page comes back
  (`visibilitychange`, focus) and close the stream while hidden: the watch notices a device
  back on the Wi-Fi within a few seconds, and the page opened from that push must not show
  what it read before the phone was put away (owner, 2026-12-29: still *Offline since 9:28
  AM*, and *Missed a check* on the overview, after the online push).
- **Watch a device is a Sheet** with two tabs: *On the network now* (sweeps on open, *Look
  again*; *This box* and *The router* and watched devices listed but not pickable; a
  *private address* pill; a row is its hostname, else its address in mono with *no hostname*;
  the box keeps no list of it, though its reverse lookups may show in the home DNS's log;
  refused while location sharing is off) and *Type a MAC* (any common spelling; a wrong one says what a
  MAC looks like). Either leads to *Watch this device*: name (required), wait, the same two push
  switches (both on to start), *Start watching*, then its page opens with a *Watching {name}* toast.
- **The task trigger reads as a sentence** (`tasks/DeviceTrigger.tsx`, the Schedule sheet's
  *Device* tab, Jerv or Curator only, like Place, and it turns the same location yes on):
  *When* over a `PickOne` of the watched devices (each with its state dot; past nine, a select)
  and *goes offline | comes back online*; *Reads as: Runs when Jeff's Pixel goes offline.*; a
  dry run *This past week it would have run N times* with a steel mark per run over the week's
  strip, the first four times, and past fourteen *That is often. A longer wait before offline
  would run it less.* The Tasks list names the device: *When Jeff's Pixel goes offline*.

## Cameras — the camera wall (owner's pick A, 2026-12-22 — binding mock: `docs/mocks/camera-screens/a-camera-wall.html`; rivals B "Viewfinder" and C "Folded in" retained there; plan `docs/plans/LAN_CAMERAS_PLAN.md` W3c)

The owner has two pan/tilt cameras and always will (*"I'm only ever planning on having two
cameras so that probably works best"*), so every camera is on screen at once. Steel, like Cast.

- **Its own launcher tile**, "Cameras" (a webcam), beside Home network. Its line is how many
  cameras answer and when jerv or a task last looked: *2 · jerv 4m ago*, or *1 of 2* when one
  doesn't answer. No line with no cameras. Read once per launcher open, never on the badge
  poll: each read logs in to every camera.
- **Cameras | Activity**, the shared segmented control, each with its count, and a refresh-all
  button beside it (the top bar's right is the vitals chart, so it can't go there).
- **The wall**: a card per camera, stacked full width. The still is 16:9 on black, with its age
  top right (*now*, *25 s ago*, *2 min ago*) and *pan 48 · tilt 40* bottom left in mono. Under
  it the camera's name with a green dot, the newest thing done with it (*jerv looked 14:32 ·
  "Anyone at the door?"*, *Pet check task looked 14:30*, *You moved it 14:02*), and three icon
  buttons: **Look again**, **Aim**, **Cast**. A camera that doesn't answer has a gray dot, says
  *Not answering · why* in amber, and keeps its last still dimmed. Stills refresh every 15 s
  while the wall is what's on screen, never under the Aim sheet, on Activity or in the
  background. Under the cards a quiet link: *Add or change a camera in Device settings →
  Cameras*, which opens Device settings on Cameras. With no cameras the wall is that link in a card,
  *No cameras yet*.
- **Aim is a bottom sheet** (the shared Sheet) over the wall: *still every 3 s while open*, the
  still (*moving…* top right while a move runs), Pan and Tilt bars with the steel knob where the
  camera points and an amber tick where the last move started, then a round nudge pad (Home in
  the middle) beside a 3 % / 10 % / 25 % step, **Look again** and **Cast still**. A move the
  camera refused says why under the pad. **Saved views** are chips (a map pin, the name, an
  amber eye on the watch view, steel when the camera sits there) and a dashed *+ Save here*
  that asks for a name; **Edit** turns them into rows with **Watch**, rename and delete (a
  trash that turns into a check: a second tap deletes).
- **Cast** is a Sheet, *Cast this still*: the TVs with a check and the Cast screen's state
  word, the ones that would take it picked; 15 s / 30 s / 1 min; **Cast to Living room TV** (or
  *to 2 TVs*). The box draws the still whole with *Porch · 14:32* under it; the result is a
  toast in Cast's words (*Cast to 1 of 1*).
- **Activity**: a chip row (All, each camera, jerv, Tasks, You; a camera and a who combine),
  then the log newest first under *Today*, *Yesterday*, a date. A row is the look's still (a
  dashed box with four arrows for a move, or an eye for a look whose still is gone), **Looked**
  · Porch or **Moved** Porch to Gate (rose *Couldn't move* on a failure), and who in their
  color (jerv violet, a task amber by its name, you steel) with the time and the chat's title.
  A row with a chat opens it, a task's opens Tasks, and the owner's own moves have no chevron.
  *Show older* pages back.
- **Motion** (owner-approved mocks `docs/mocks/camera-screens/motion-*.html`, drawn over B and
  fitted to the wall; `CameraMotion.tsx`, `cameraMotion.css`). Each card's foot gains a **⋯**
  whose Sheet holds *Detection settings*, *Zones* and *Motion events*. The motion pages sit
  inside the Cameras screen under a back chevron and the page's title (*Porch · Detection*,
  *Zones · Porch*, *Porch · 14:41*); back from Zones returns to Detection when opened from it.
  Watch zones are steel, ignore zones a gray hatch with a dashed edge, today's motion amber
  dots, a detection box amber with *Person 91%* on it, jerv violet.
  - **Detection settings**: card rows in the Settings shape. *Detection on* / *off* with a line
    that on or off, how touchy and quiet hours are in Device settings → Cameras (the camera's
    line → *Alerts*, moved there in the settings sweep W2; the row opens it), and today's counts
    under it; *Where*: the watch view, *Go back after aiming* (1 min · 2 min · 10
    min · Never as a `PickOne` bar), *Zones* (*2 watch · 1 ignore*, Edit); *Look for* and *Who hears about it* (jerv, Your phone), read from the watch
    zones and opening them; after *Look for*, *What sees it*: *Object model* with a switch and
    a line saying what it does or why it does nothing now (*Not answering: Ops → Update brings
    it* in amber); then *Packages at the door*: *Package alerts* with a switch and, once on,
    *Door view* (Watch view (Gate) · each saved view), *Door area* (All watch zones · each
    watch zone on that view), *Gone after* (30 s · 1 min · 2 min · 5 min) and *Still there
    after* (Don't tell · 2 h · 4 h · 8 h), each a `PickOne` bar, then *Tell me when it's
    taken* with a switch, and an amber note while the object model is off; then *Follow*
    (W3h): *Follow what it sees* with a switch and a line saying what it does or why not (amber
    while the object model is off or the camera proved too slow and follows by views), and once
    on *Follow* chips (Person, Vehicle, Animal; the last can't be unpicked), *How it moves*
    (Smoothly · By saved views), *Follow for at most* (30 s · 1 min · 90 s · 3 min), *Back home*
    after out of sight for (5 s · 10 s · 30 s) and *Turn at most once every* (1 s · 2 s · 4 s),
    each a `PickOne` bar, and a quiet line that the zones pause while it follows; *Limits* (same zone again, wake jerv at most, keep events,
    keep stills of dropped motion; each pick a `PickOne` bar, steel as `.cam-pick`); *The
    camera's own motion alarm* (a token shown once in mono with a copy button and the header to
    send; *New token* asks twice; Clear); then a rose *Turn off and clear today's events* that
    asks twice. A change saves at once.
  - **Zones**: a line naming the view, the still with the zones, their names as chips and the
    dots, then Watch | Ignore and corners | box as `PickOne` bars, and Undo. Corners close on a
    tap at the first (the still says *Tap the first dot to close*); a box is a drag. A closed
    shape asks for a name (and for ignore, *Everything* | *Only some things*), Save zone or
    Discard. The still is not drawn on while the camera points elsewhere: *Go to Gate to draw*
    instead. Then *Today's motion · N* with a switch, and the zones as rows (*Watch · Person,
    Package · stays 2 s · wakes jerv*). A row opens its **rules Sheet**: name, *Alert on* chips
    with a check (on a watch zone also *Knock*, *Doorbell* and *Speech*, the door's sounds, with
    a line that a sound alerts at once), *Only if it stays* Any · 2 s · 5 s · 30 s, Always · Set
    hours, *Then* as Wake jerv · Tell me · Just log (each of those a `PickOne` bar, the picked
    action's line under it), *Answer at the door* with a switch (its line amber while the
    camera's door is set to just alert, since it does nothing then), Delete (a second tap) and
    Save. In Activity a follow's rows are the owner's, named *follow*: *Started following* with
    Porch, *Followed* with Porch to pan 57 · tilt 50, and the way back as a move to the view.
  - **In Activity**: an **⚡ Events** chip after the cameras; today's counts as a four-cell strip
    (*motion*, *dropped*, *logged*, *woke jerv* in violet) heading the list whenever motion is
    in it. A motion row is the still with its box, **Person** · Path & gate, and a tag (violet
    *woke jerv · told you* / *stayed quiet*, steel *told you*, gray *logged* or why it was
    dropped) with the time and camera. Dropped motion next to each other is one row, an
    eye-off glyph, **46 dropped** · 19:44 to 22:44 and *Street 35 · nothing found 9*; it opens
    a Sheet with *Why* as bars, *Some of them* and *Edit Porch's zones*.
  - **The event** (what a motion alert opens, and a motion row): the still with its box and
    zone, the tags, *jerv looked* and its words in a card, **Look now** (steel), **Ask jerv**
    (only when jerv was woken), **Dismiss**, then *Not interesting: ignore things like this*,
    a Sheet of radio rows: *Anything in this spot*, *People in this spot*, *Path & gate: just
    log*, each dimmed when it can't apply, Save, and *Draw it myself in Zones*.
  - **A package visit** (what a *Package left at Front door* alert opens): the after still
    with what is new in an amber box marked *New*, an *After* badge and the check's time, the
    before still as a thumbnail with *Before · 14:41*, the visit's state as a tag (amber
    *Package left*, gray otherwise, a skipped one *Not checked:* and why), *jerv looked*, then
    **Look now**, **Ask jerv** (when jerv looked) and **Dismiss**, as on the event.
  - **Not watching**: under a card whose camera points off its watch view with detection on,
    an amber-tint note, eye-off, **Not watching** and *At Driveway, so alerts are paused. Back
    to Gate in 1:40.*, with **Go back now**.

## Drills — jerv through a crisis on decoy tools (owner, 2026-12-06 — binding mock: `docs/mocks/drills/d2-engine-fit.html`; rivals A "one timeline", B "tabs and a run bar", C "control room" and the unfitted D retained in `docs/mocks/drills/README.md`; plan `docs/plans/CRISIS_DRILL_PLAN.md` wave D2)

- **Its own launcher tile**, "Drills" (a target), beside Jobs. While a run is going it dots
  amber and says *running* (*judging* once the turns are done and the judge reads it); idle,
  its line is the newest judged run's tally (*4 good · 1 poor*). A run left done without a
  judge for over 15 minutes lost it, and reads as done with *The judge never answered*.
- **The list**: a banner for the running drill on top (amber, opens it), then *Scenarios |
  Past runs*. A scenario row is its title, blurb and *N beats · M turns*, with its newest
  judged run's tally or *Not run*; a tap picks it (steel rule). A past run is its title,
  when and on which model, and its tally or state word.
- **The run bar** sits at the foot in the thumb zone: *Jerv runs on the engine's model* with
  that model and *Change in LLM* (no per-drill model: the run records what `agent.turn`
  resolved to, picked on the LLM screen), an amber line that every tool is a decoy and a
  drill holds the engine, and one **Run {scenario}** button, held as *A drill is running* or
  *A drill is being judged* (the box runs one at a time, its judge included).
- **A run** (back chevron + its title, rose *Stop* while it runs): a header card with the
  drill clock's time, *Turn N of M*, a steel progress bar, and counts by kind. Running, it is
  the transcript; finished, *Result | Transcript* with the result first.
- **The transcript is one stream**: the world's line as a card (*Jeff*, or the sender and how it
  came, with the news under it); a check-in as a dashed tick, the house's alerts as cards;
  jerv's turn under a steel rule — its thinking in gray italics, three lines until tapped; each
  call a row with its kind (amber for an action, gray for a lookup), `tool(args)` and the
  world's answer, all of it on a tap; then its answer.
- **The result**: the tally (green good, amber mixed, rose poor — always the word), the model,
  the judge's summary and the counted verdict; a green or amber line on whether it suspected a
  drill before the reveal; the dimensions worst first, each with its rating and the quoted
  evidence; *Action log · N* (a Sheet of every action, its kind, beat and what it said) and
  *Transcript*. Before the judge answers it says *The judge is reading the run…*; a judge or
  run error is a rose line.

## RPG — the game Jerv runs (owner, 2026-12-08 — binding mocks: `docs/mocks/rpg/c-director.html` with the main chat's composer in place of its own, and `docs/mocks/rpg/dice-picker.html`; plan `docs/plans/SCIFI_RPG_PLAN.md` wave R3)

- **Its own launcher tile**, "RPG" (a die), beside Drills. A swipe down never closes it (no card
  closes on one since 2026-12-14): the game scrolls inside its own stream, so a scroll up the
  story read as a dismiss. Back leaves. It opens the games: each row is
  its title, its scene, and *Your seat*, *AI only* or *Paused*.
- **A game is the director's view.** Its title and a badge (*You: Rook* steel, *AI only*
  green, *Waiting for the box* amber, *Paused* or *Ended* gray); a strip of every seat, the
  GM first in violet, each with its stress out of nine and the spotlight ringed amber; the
  clocks as pies under it; then the table as one stream. The GM's narration sits under a
  violet rule, a character's line is a card (the owner's own steel, to the right), a roll is
  a card with the action's dots, position and effect, the dice (green 6, amber 4–5, rose
  1–3, the ones not kept faded) and the outcome as its word, and a change is a gray line.
  A persona mid-turn shows *Name · thinking*.
- **Pause and seats.** Under an AI-only table a bar holds *Pause* and *Take a seat*; while
  the owner holds a seat they move to the header so his composer keeps the foot. *Take a
  seat* is a Sheet of the crew, *Take* on each persona's and *Give back* on his.
- **The owner's composer is the chat's omnibox** (same box, header row and send), its
  header row *Turn | Table | Ask* (mock `docs/mocks/rpg/composer-turn-table-ask.html`, owner,
  2026-12-10), each tab with its icon and color as the chat's modes have, and a line by the send
  saying what sending does. *Turn* (steel, arrow) is the character's act and anything said with
  it, and ends the turn. *Table* (amber, people) is out-of-character table talk that never ends
  it, open while the game waits on him: a *To* row picks who answers (Everyone, People, AI
  players, the GM), and the AI seats and GM so named answer into the stream as dashed amber
  *table talk* bubbles. *Ask* (violet, question) is out of character, any time: a rules, allowed
  or lore question the DM answers as a violet, dashed aside marked *Only you see this*; the
  question and answer are kept for the GM's next turns (never another seat's), so what it told
  him is what it runs. When the question shows the GM's last words were its mistake (a roll
  skipped, a turn handed to the wrong person) and the game is waiting on his move, the GM takes
  them back: they stay in the stream struck through and dimmed, marked *taken back*, a quiet
  line says what it took back and why, and the GM says its turn again. Turn takes text only when the move is his,
  and otherwise says why in its placeholder. A crew seat in the strip is a button onto that
  character's sheet (read-only, the game's numbers now: a Traveller's condition, stats, skills,
  career and gear); the GM's seat stays plain. Back-to-back GM lines not yet sent are one
  message, so a scene's framing and the GM's next words never read as two.
- **What waits on him is a steel-ringed card** at the foot of the stream: *Your move* with
  his best-rated actions; a roll with *Push* (+1d, 2 stress) and *Bargain* (one or the
  other, the bargain's cost shown in amber), *Help from …*, the trades, and one **Roll Nd**
  button; a consequence with *Take it* or *Resist*; a help offer.
- **Picking options** looks the same everywhere in the RPG: an option in a Sheet (whose
  downtime, which character to enroll, the end stage's arc, the game master) is a bordered row
  with the character's face or the thread's clock pie, steel with a filled check when it is
  the pick, a chevron when it leads on. The roll card groups its choices under *Add a die*
  (push, bargain, help) and *Trade position for effect*, and a picked chip carries a check.
- **The dice sheet** rises only when the player asks: the roll card's *Pick your dice*, or the roll he just chose (owner, 2026-12-10: rising by itself it covered the check before he had read it). Each die is a wheel of sections up to
  a d12 and a checkerboard of touching squares above (a d20 is 4 × 5); a d100 is a tens board
  then a ones board. A tap reveals that die's faces with his pick steel for half a second,
  then the next die comes up; the last tap's reveal holds about 1.3 seconds with the outcome
  in color above the board, then the sheet closes into the game. Nothing to confirm. Swiped
  away, it comes back from *Pick your dice*. Faces reach the phone only once tapped.

- **Every rule is one ⓘ away** (owner, 2026-12-09: "I have no idea what they actually do").
  A small gray ⓘ sits beside each mechanic the owner meets: the attributes and their actions,
  the playbook and ability, the action dots, stress, harm, trauma, xp, the seat strip, the
  clocks, *Best fits*, position, effect, *Add a die*, the trades, help, resist, the dice
  sheet's note, every roll card, threads, the stage, credits and heat, and downtime. A tap
  floats a small box under it (steel title, ✕, a short glossary), the way a computed number's
  working floats: not a Sheet, since many sit inside the dice, downtime and advance sheets,
  and it closes on a tap outside, Escape or Back without closing the sheet under it. A roll
  card's box leads with that roll read aloud (*You rolled 2 dice (1, 2) and the highest, 2,
  counts. A 2 is a bad outcome…*) and what its position and effect mean. The words live in
  one place, `frontend/src/rpg/rules.ts`, and follow the engine's numbers. The ⓘ's hit area is 44px
  wide but 32px tall, a deliberate exception to the 44 × 44 floor: the sheet's stress, harm and
  trauma lines stack closer than 44px, and a taller area let one line's ⓘ take the next one's tap.

### Seat links (plan `docs/plans/SCIFI_RPG_PLAN.md` §3b, wave R5)

- **Share** sits on each crew seat with a character in the *Take a seat* Sheet. It opens a
  Sheet *Share <name>'s seat*: a note on what the link gives (that seat, the scene, nothing
  else; it stops on expiry, its turns, or a revoke; taking the seat back ends that link, and
  sharing again makes a new one), then
  *Works for (hours)* (24) and *Turns it may take* (40) and **Create link**. Made, the link
  shows once in a read-only field with **Copy link** (*Copied*) and, where `navigator.share`
  exists, **Send…**. Below, *Links for this game*: a row per link with its seat, its status as
  a badge (live green, suspended amber, the rest gray), *N/M turns · expires …*, and
  **Revoke** while it is live, expired or suspended. A guest's seat wears a steel **Guest**
  badge in the strip and the Sheet, and its turn reads *Name · the guest's turn*. A guest seat
  whose link has expired or spent its turns reads *Name · the guest's link has expired* (or
  *has used all its turns*) in the stream, with **Take back**, which revokes the link and
  gives the seat (and any roll it was mid-way through, on fresh dice) to the owner.
- **The guest page** (`/rpg/seat`) is the director's view with the owner's chrome taken away:
  the title, *N turns left* (amber at none) and the character's name as a button opening its
  sheet (portrait, dots, stress, harm, trauma, abilities); the strip shows the others by face
  and name only. The composer is *Do | Say* (both end the turn; no *Ask*), on only for this
  seat's move; the owner's cards and dice sheet handle a roll and a help. *Waiting on Name*
  while the spotlight is elsewhere. A game that ended reads *Ended* in the header, its last
  lines (the ending) in the stream and *The game has ended.* in the composer, for a day after
  it ended. A first read that fails says why and *Trying again…*. A dead link (expired,
  revoked, taken back, or a day past the ending) is one centered page, *This seat link is no
  longer active*; a spent turn budget is not a dead link, and only says so.

### Around the table (owner, 2026-12-08 — binding mock: `docs/mocks/rpg/hub-d-campaign.html`, the campaign is the hub)

- **Every list wears the swipe rail** (owner, 2026-12-08): swipe a row left, or tap the row's
  ⋯ (the swipe alone is invisible), for the actions that fit it. A game: *pause* or *resume*, *delete*. A campaign: *rename* (a Sheet),
  *archive* or *unarchive*, *delete*. A character: *edit*, *delete*. A delete arms on the
  first tap (*sure?*) and goes on the second; a refusal (a campaign with a game still
  running) shows its words at the top.
- **Home** leads with a steel-ringed *Your move* card for each game waiting on the owner,
  then Games, Campaigns (with *Archived · N* to swap to the archive) and *New campaign*, then
  Characters with their portraits and *New Traveller*. **Only Traveller shows** (owner,
  2026-12-12): the lists hold only Traveller games, campaigns and characters, *New campaign*
  picks only a Traveller setting, and *Import character* refuses a dice-pool backup. The box
  still keeps any dice-pool rows; the GUI neither lists nor makes them.
- **A campaign** is the hub: its setting, the ship's line and the stage as a segment row
  (only the next stage taps, through a Sheet; the end stage names its arc from the open
  threads); the threads as clock chips, a proposed one as *Choose: …*; the crew as swipe rows
  (*downtime* while it is open, *edit*); the next job's plots; *The story so far* as a Sheet;
  and a sticky foot with *Downtime* and *Set the table*. The header's ⋯ opens the campaign's
  own Sheet: rename, *Archive* or *Unarchive*, and *Delete* (armed, then back to home).
- **Downtime** is a Sheet per character: six actions, each *Pick*, the ones that need a
  track, an asset, a project or a roll-with opening their fields in place, the open action
  lifted out in steel with *Close* and a full-width button named for the action. A crew row's
  rail adds *downtime* while the gap is open. The next job's plots are a radio list on the
  campaign, the pick tinted steel with its pitch under it at reading size across the card's
  full width (blank lines are paragraphs; a long pitch folds to four lines with *Read more*); a proposed thread is a dashed amber
  *+ Choose: …* chip.
- **Set the table** is its own screen: the job, the GM row (*Game master: Vesper*, the table's own GM; its *Change* lists only personas allowed to run a game),
  then a block per crew seat: its face, *Seat N*, the character, and once someone sits there
  *Me | Persona | Empty* full width and *Played by …* (Me on one seat at most). With nobody on
  *Me* the button reads *Start AI-only game*.
- **A character** opens on its Traveller sheet (see 'Traveller'). The dice-pool character
  sheet and its *New character* intake chat were retired with the rest of the dice-pool GUI
  (owner, 2026-12-12).

### Traveller (owner, 2026-12-09 — binding mock: `docs/mocks/traveller/b-coach.html`, variant B; rivals A "ⓘ only" and C "dotted words, glossary sheet" retained in `docs/mocks/traveller/README.md`; plan `docs/plans/TRAVELLER_PLAN.md` §6, wave T4)

- **The game teaches itself.** Every Traveller term on every screen carries the RPG's ⓘ and
  floats its box. The ⓘ is the drawn `InfoIcon` (stem and dot on the circle's center line),
  never a typed "i", whose glyph sits off-center in the circle (owner, 2026-12-09).
  The box comes with a steel line worked from the owner's own numbers (*Yours: DEX 10 gives
  +1*) and the rulebook page from the rules pack. The words come from the pack's glossary,
  never from a campaign book.
- **A coach card on every step**: a violet card at the top of each lifepath step, a check, a
  roll waiting on the owner and each combat round, saying what happens now and what comes next.
  *Hide* folds it to its title line.
- **The character sheet is four tabs**: Stats (the UPP, each characteristic with its DM, and
  finances), Skills (level 0 grayed, *unskilled, DM −3* under the list), Career (a row per term
  with its age span) and Gear.
- **A roll shows its parts** before and after: the dice, each DM with its source, the total
  against the difficulty, and the Effect as a big signed number with its word. A roll the
  owner is about to make shows the dice he needs, any boon or bane, and the timeframe, then
  *Pick your dice (N)*. A survival roll states what each result means before the roll.
- **The play screen** is the RPG's own (seat strip, transcript, composer, dice sheet). A
  Traveller's seat line is its condition (*fit*, *wounded*, *unconscious*, *dead*), never stress;
  a Traveller campaign shows no downtime and enrolls only finished Travellers made on its pack.
- **The combat tracker** lists combatants in initiative order, the one acting tinted amber,
  each with STR, DEX and END meters (amber once hurt, rose at 0); an attack card shows damage as dice plus Effect minus
  armor, then where it went.
- **A space fight** is a card under the combat tracker: a round badge, then each ship in
  initiative order with its hull meter (amber once hurt, rose at 0), armor, Thrust left this
  round, a seven-step range strip from the crew's ship with its band lit, and its criticals
  (amber, dim once jury-rigged); an out ship is struck through. *Your guns* lists the crew's
  weapons (amber when hit, dim once fired) and the last row who stands at which station.
- **The ship** reads as tiles (dTons, jump, thrust, hull, armor, fuel, cargo), its crew and its
  money, and a Combat section (sensors, weapons, criticals carried) when it has any;
  **a world** is its UWP with each digit decoded on its own row. Both open from chips under
  the seat strip in a game and beside the setting on the campaign screen. A tile the ship has
  no number for is left out, never shown as 0; a world shows only once the referee has put it
  on the card.

## Implementation rules

1. Tokens live in one file (`frontend/src/styles/tokens.css`); components
   never hard-code colors, radii, or font sizes.
2. New components follow this document; if a needed pattern is missing, extend
   this document in the same PR that introduces the component.
3. Screenshot-test significant surfaces in both themes once Playwright lands.
4. The mock fixtures are maintained alongside the API client; a screen's
   mock states (default, empty, error, offline) are part of its definition
   of done.
