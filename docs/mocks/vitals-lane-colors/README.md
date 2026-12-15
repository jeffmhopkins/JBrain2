# Box vitals lane colors — palette options

> **Status:** Living · **Last verified:** 2026-12-15

Three palettes for the Box vitals GPU graph's six lanes, drawn on one mock window
(`options.html`, rendered as `options.png`). The owner found the muted accents "kind of mush
together" and asked that chat, background jobs, images and music be the most different.

- **A — Bold primaries**: blue, yellow, red, green. Loudest; red and green blur for
  red-green color blindness.
- **B — Soft**: pastels near the app's muted accents. Games and jobs sit close.
- **C — Light/dark ladder** [chosen, owner 2026-12-15]: deep blue, pale lime, magenta,
  cyan, orange, violet. Steps brightness as well as hue; every pair passes the color-blind
  and normal-vision separation checks.

The shipped values, dark and light, are the `--lane-*` table in
`docs/reference/DESIGN.md` "Vitals lane colors".
