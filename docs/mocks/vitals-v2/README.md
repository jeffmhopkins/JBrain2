# Box vitals v2 — the GUI gate

The reimagined Box vitals screen (owner, 2026-12-13: "make sure every call that comes in
says what it is and what it's doing", and ranges past 15 minutes). Three directions, each
three phones; open a file directly, no build step, and hover the graphs.

**Chosen: `a-timeline.html` plus the Speed tab from `c-ledger.html`** (phone 3), with
prefill speed shown beside decode speed everywhere a call's speed is. Build plan:
`docs/archive/BOX_VITALS_V2_PLAN.md`; the design reasoning lands in
`docs/reference/DESIGN.md` under "Vitals detail" with wave V2.

| Mock | Direction | Outcome |
|---|---|---|
| `a-timeline.html` | Who's using the GPU: the graph stacked by feature, one list of calls (what · where · why, live speed and tokens), ranges 15m to 7d | **Chosen** |
| `c-ledger.html` | Ledger: totals and a ranked "who used it" list first, drill down, and a Speed tab | Its **Speed tab** is taken into A |
| `b-lanes.html` | Lanes: one row per chat, campaign, session or job on the time axis | Rejected |

`shared.css` is the design tokens lifted from `frontend/src/styles/tokens.css`;
`vitals.css` and `vitals.js` are mock chrome and a deterministic fake morning.
