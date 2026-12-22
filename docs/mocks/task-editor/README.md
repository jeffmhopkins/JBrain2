# Tasks — the Edit task page — three layouts

> **Status:** Living · **Last verified:** 2026-12-22 — the owner picked **B, summary rows** (2026-12-22).

The old Edit task page stacked every control on one scroll, with five full agent cards taking
most of a screen for a choice that rarely changes, and the schedule and delivery pushed below
it. Adding "what may this task do without asking" and "which tools may it use" made that worse,
so the owner asked to rethink the whole page.

- `layouts.html` — the three layouts side by side: **A** tabs (What, When, Allowed, After),
  **B** summary rows (name and prompt, then one row per setting showing its value, each opening
  a sheet), **C** folding sections. **B is binding.**
- `without-asking.html` — the first pass at the settings themselves: *Without asking*, *Always
  asks*, *If something still needs me*, and the tool groups. Shipped from it: casting to picked
  TVs, the always-asks list and the tool groups. Not yet: past-chat search, appointments and
  *If something still needs me*. PC typing was dropped: its card also guards Windows-key
  shortcuts, which a run that read the web could be steered into.

Both pages use `tokens.css`, the app's tokens copied verbatim.
