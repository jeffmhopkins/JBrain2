# JHealth Today: the energy hero, three new takes

> **Status:** Picked **A · Two bars**, with a tap opening **B · Through the day** (owner, 2026-12-27: *"I like that A goes into B"*); built in `frontend/src/food/EnergyCard.tsx` (A) and `EnergyDay.tsx` (B). C is kept as the rejected rival. This replaces the balance ring of `../today/dir-a.html`.

The owner, 2026-12-27, on the ring: *"I want like three different more mock-ups of a different take on this I don't really like this one."* Open `index.html`: one column per direction, each in five states (his 4:17 PM screenshot, with burned corrected to Google Health's 1,931 because the box read high; 9:05 PM with a logged week; 6:40 AM before food; a finished past day; the evening in light). Add `?only=N` to show one state. Same rules as the ring: no goals, only his own last 7 days, and burned scaled to the hour.

- **A · Two bars**: burned over eaten as two bars on one scale, eaten split by meal, the gap bracketed and said in words, each bar over its usual range with a tick at its average.
- **B · Through the day**: since midnight, eaten as a step at each meal, burned as a climb to its running total, the gap tinted by who's ahead, and burned's usual rest of the day dashed to where his days end.
- **C · This week**: today beside the six days before it as column pairs, each day's gap on top and the week's total underneath.

Two honest-data differences in the build: B's dotted "your usual eating" curve is left out (the box has no hourly eaten profile for the week, only the total by now, so the built sheet marks that as a tick on the now line), and B's burned line is a straight climb because Health Connect sends one running total, which the sheet says.

`index.png` is a 1x render.
