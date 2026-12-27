# JHealth Today tab — three directions

> **Status:** Picked **A · Balance ring** (owner, 2026-12-27: "Today tab a"); built in `frontend/src/food/EnergyCard.tsx`, `MealsCard.tsx`, `WeightRow.tsx` and `SleepCard.tsx` (plan `docs/plans/FOOD_TRACKER_PLAN.md`, "Today, direction A"). B and C are kept as the rejected rivals. The ring hero was later replaced by two bars that open a since-midnight chart (`../energy-today/`, owner's pick 2026-12-27); the rest of A stands.

One honest-data difference from the mock: the box has no hourly burn (Health Connect sends it one total a day), so "usual by now" for burned is each past day's total scaled to the hour, and the hero's footnote says so ("burned scaled to the hour").

Open `index.html`: frame 1 of each direction side by side, with a picker for all five frames of each one. Each `dir-*.html` stands alone and shows 5 phone frames at 412x915: (1) the owner's 11:17 AM day, (2) a full day at 9:05 PM with four meal slots and one photo, (3) 6:40 AM with nothing eaten and no weigh-in, (4) Thu Dec 24, complete, (5) frame 1 in light. Tap a meal (sheet stub), the night (night stub) or the tabs. Add `?only=N` to show one frame, or `?tall=1` to grow the phones so you see the whole page.

Shared rules across all three:
- No goals or targets. Every comparison is against the owner's own last 7 days. On a live day that means the same hour on each of those days ("usual by 11:17a").
- Meals in the same slot sit under one heading, with the time range and the slot total.
- A thumbnail shows only when the entry has a photo. (Since built: an entry with no photo shows a food icon in its place, DESIGN.md "Food icons".)
- The second line under a meal always means protein. "Fixed by you" is now a pencil mark, not a different subtitle.
- Sleep uses the app's current stage bar exactly as `SleepCard.tsx` and `food.css` draw it: every stage segment (nothing merged), the same colours, and the key with minutes. That follows owner feedback: "I like the sleep bar".

- **A · Balance ring** (`dir-a.html`): the hero is eaten and burned as two glowing arcs on one scale. Each arc has your usual-by-now range shaded behind it and a tick at your average, with the difference in the middle. Sleep is the stage bar, with resting heart rate underneath as the app does now. Weight is a slim row. Meals are one card with a day strip.
- **B · Day ribbon** (`dir-b.html`): **no boxed cards at all**. It's an open page: sections are split by space and a hairline, and the glow sits on the page background. One time axis. At the top, a since-midnight chart puts eaten and burned against your usual-day bands. Below it, a glowing ribbon runs from waking to now, thicker where you burned faster. It carries the night (as the stage bar, under "Woke"), the meals, active stretches, the weigh-in and now, all in order.
- **C · Tiles + glow sparklines** (`dir-c.html`): a dashboard. Energy spans the top with usual-by-now range bars. Sleep is a wide tile with the stage bar and a 7-night sparkline. Weight and resting heart rate tiles each draw a 7-day glow band, with today as the end dot.

**Recommendation: A, or B if the cards are what bother him.** A fixes the core problem best: the hero is the one thing that stands out, and eaten vs burned finally appears against each other and against a usual day, all in the first screen. B is the most novel, but it gets long on a full day and tells the story twice (once in the chart, once in the ribbon). C sits closest to Trends visually, but its tiles bring back the "every card weighs the same" problem. The owner said he's "not sure on the cards", which makes B the strongest alternative: it's the cardless one, and its since-midnight chart is the closest match to Trends.

`index.png` and `dir-*-frame1.png` are 2x renders for a quick look.
