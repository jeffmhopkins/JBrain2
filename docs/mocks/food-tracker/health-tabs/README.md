# Food & weight as a small health app: three tabs, the docked bar, approve before log

> **Status:** Living, binding for `docs/plans/FOOD_TRACKER_PLAN.md` waves F4 and F5. The owner picked direction A "stacked cards" with C's Trends cursor, and the docked bar (option 3 of the logging flow), on 2026-12-27 · **Last verified:** 2026-12-27

Phones are 412 × 915 (Pixel 10 Pro) using the app's tokens (`../tokens.css`); the plate photos
are the Nutrition5k ones in `../img/` (CC BY 4.0). Both pages work in a browser: tap tabs, spans,
filters and rows to open their sheets. All numbers and dates are invented (365 days ending
2026-12-27). Nothing shows a goal or target, because the owner set none.

- `dir-a-cards.html`: **the three tabs, direction A · Stacked cards.** The tabs are the house
  segmented control under the title (`docs/reference/DESIGN.md`), not a bottom nav.
  - **Today** is F1's Food screen with two cards on top: last night's sleep (time asleep and the
    stages bar), and calories eaten against burned. A resting heart rate line can sit under them.
  - **Trends** stacks sleep, calories (eaten and burned) and weight on one time axis.
  - **Log** is every entry grouped by day, under filter chips; tap an entry to fix or delete it.
- `logging-flow.html`: **logging a meal.** The owner's words: "I would either take a picture or
  type what the food is. It would count the calories and present it to me. If I approve, I can log
  it. Once it's logged, I can hit the little button or long press on it to make it a favorite, and
  once it's a favorite, I can name it and it saves it for easy addition later."
  - **Frame 3, the docked bar, is the pick:** four labelled columns, Photo, Type, Favourites and
    Weight. Frames 1 and 2 (the omnibox bar and the four-way pill) are the options he passed over.
  - The other frames are binding as drawn: Type a meal, Review (edit a line, Discard or Approve and
    log), Photo (the review fills in under the photo; a closed sheet leaves the meal on Today as
    *Needs review*), Make a favourite, and Favourites.

Two things are not drawn and come from the owner's choices since: the Trends **tap cursor and
readout** (Day / Slept / Eaten · burned / Weight) taken from direction C, and the **resting heart
rate** line, which F5 fills.

`*.png` are 2× renders of the pages, made from `..` (the folder above) with
`W=1800 NODE_PATH=$(npm root -g) node render.js health-tabs/ dir-a-cards` (`W=1420` for
`logging-flow`). `health.css`, `health.js` and `page.js` hold the shared mock code. Directions B
(tiles) and C (timeline), and the first round of bottom-bar treatments, were not kept here.
