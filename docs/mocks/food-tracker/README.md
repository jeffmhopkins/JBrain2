# Food and weight tracker: three ways to log, plus trends

> **Status:** Living, the owner picked B with A on 2026-12-26 (Today page from B, camera and fix-a-line sheet from A); the plan is `docs/plans/FOOD_TRACKER_PLAN.md` · **Last verified:** 2026-12-27

Mocks for the food and weight tracker recommended in the plan. Phones are 412 × 915
(Pixel 10 Pro) using the app's tokens, copied verbatim into `tokens.css`. The plate photos are from
Google's Nutrition5k set (CC BY 4.0), the same plates used to test the box's vision model. No goal
or calorie target is shown because none has been chosen.

- `log-a-camera-first.html`: **A · Camera first.** The Food shortcut opens the camera. The estimate slides up already saved, and you tap a line to fix it and tick "Remember".
- `log-b-today.html`: **B · Today page first.** The day's total, the morning weight and the meals as photos, with a camera button and a Weight button that opens a one-number sheet.
- `log-c-jerv.html`: **C · Through Jerv.** You send a photo in chat or from the power-button sheet and get a meal card back. Weight is spoken to the watch.
- `trends.html`: **Trends**, the same in all three. It shows a weight line with a 7-day average, calorie bars with weekly averages, and Jerv answering with the chart.

`*.png` files are 2× renders (`NODE_PATH=$(npm root -g) node render.js <this folder> <name>…`; set `W=1800` for A).
`food.css` and `food.js` hold the shared mock code.

`health-tabs/` holds the next round, picked 2026-12-27: the three tabs (Today, Trends, Log), the
docked bar, and approve-before-log with favourites (plan waves F4 and F5).

`trends-graphs/` holds the Trends redesign, picked 2026-12-27: **A, glow bands** (option B range
capsules and C focus were the others), and the night sheet with a lane per sleep stage (plan wave
F7). `mock.html` is interactive on a phone: pinch, drag, hold, double-tap.

`today/` holds the Today tab's redesign, picked 2026-12-27: **A, the balance ring** (B day ribbon
and C tiles were the others). Eaten and burned as two arcs over the owner's own usual-by-now
range, the sleep card's stage bar unchanged, weight as a slim row, and the meals in one card by
slot with a day strip.
