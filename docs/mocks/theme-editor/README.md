# Theme presets, custom colors and chat backgrounds: three directions

> **Status:** Picked: A, Gallery and color list (owner, 2026-12-27); built, colors and backgrounds · **Last verified:** 2026-12-27

Every theme becomes a preset: today's Dark, Dark+ and Light, three new starters (Black,
Midnight, Paper) and your own. A theme is twelve colors (Background, Cards, Raised, Lines,
Text, Secondary text, Faint text, Accent, Good, Warning, Danger, jerv). Tints, light-theme
word colors, the scrim and syntax colors are worked out from those twelve, so a theme can't
half-apply. Changing a built-in theme leaves it alone and offers *Save as new*. Readability
checks show next to the colors. *Follow phone* stays, with a dark pick and a light pick.

A theme can carry a chat background: one picture or a set. Each new conversation gets the
next picture and keeps it. A Darkness slider lays the theme's background color over the
picture. Add your own photo, or generate from one idea with a count of 1, 4 or 10 (made on the
box at the phone's screen size, filling in while you keep chatting). *New pictures every
night* keeps the idea and a count on the theme and makes a fresh set from a 2 AM workflow.
Chats already opened keep their picture, and a failed night keeps today's set.

As built (`docs/reference/DESIGN.md` "Theming"), the Background sheet unfolds in place under
the theme (settings never open a sheet), and the nightly run is at 2:30 AM rather than 2 AM, to
stay clear of the 2:13 wiki jobs.

- `a-gallery.html`: **A · Gallery and color list.** Theme cards with a live slice of the app,
  then the chat background, then the twelve colors as a grouped list; each opens the picker.
- `b-live.html`: **B · Edit on the screen.** The chat screen pinned at the top; tap any part
  of it to change that color. Background strip and Darkness under it, swatch grid below.
- `c-dials.html`: **C · A few dials, then every color.** The picture as the hero, four dials
  (Darkness, Edges, Warmth, Accent) that make a whole theme, and *Every color* for the twelve.

All three share the picker sheet (shade square, hue, hex, this theme's colors, checks), the
Background sheet and the Generate sheet. `*.png` are 2× pictures (`node render.js <dir> <name>…`);
`img/` holds stand-in pictures drawn for the mock, not real generations.
