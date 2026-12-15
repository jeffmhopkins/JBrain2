# Box vitals speed lines — the GUI gate

The owner, 2026-12-15: "Instead of having a speed as a separate tab here with the weird
dotted bar graph, let's do two lines on the main bar graph, that are token speed for
pre-fill and token generation." Three variants, side by side in `variants.html` (open it
directly, no build step).

**Chosen: C, "lines lead, bars recede"** (owner, 2026-12-15). The design reasoning lands in
`docs/reference/DESIGN.md` under "Vitals detail".

| Variant | Direction | Outcome |
|---|---|---|
| C | Bars dim, both lines each on its own scale, the newest speed as a chip at the right edge, the Speed tab's medians as one row under the graph | **Chosen** |
| A | One log-scale right axis (10 · 100 · 1k t/s), a dot per call | Rejected |
| B | Twin scales labeled in each line's color on the same gridlines, a step per call | Rejected |

The build draws one point per graph column (the mean of the calls that ran in it, weighted
by time) rather than the mock's step per call: a busy box runs a call every few seconds,
and a step per call drew a saw of spikes.
