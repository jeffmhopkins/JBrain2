# Coder — the Preview tab

> **Status:** A picked (2027-01-02), the binding spec · **Last verified:** 2027-01-02

Plan `docs/plans/CODER_SESSIONS_PLAN.md`, wave C4 (the Preview tab and its hardening). The
security design is the plan's; these mocks settle only how the tab looks and is driven. Built
from `gen.py` over `../coder-session/shared.css`, `../coder-session/coder.css` and
`preview.css`; the PNGs are the pages rendered at 2×.

| File | Direction |
|---|---|
| `a-split.html` | **Chosen, built as `PreviewPane`.** **Split, like Desktop.** The page on top, the chat below; a bar picks the port (only listening ones), reloads, goes full height, turns it off. |
| `b-full.html` | **Whole tab, chat in a strip.** The page fills the tab; a strip shows what the coder is doing, and tapping it raises the chat as a sheet. |
| `c-sizes.html` | **Split, with page sizes.** A, plus Phone / Tablet / Wide widths scaled to fit. Not built; a possible follow-up. |

All three share: off until turned on per session (and off at stop), the "Untrusted page from
the sandbox" banner, the ports found listening in 5173–5199, and the "sandbox" label on
agent-written preview links.
