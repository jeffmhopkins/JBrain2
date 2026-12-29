# Talking puppets — the Puppets screen and puppets in a video

> **Status:** Decided: E, one screen with a Generate button (owner, 2026-12-29) · **Last verified:** 2026-12-29

The GUI gate for `docs/plans/PUPPETS_PLAN.md`. Phones at 412 × 915 in dark and light, using the
design tokens; the puppets are drawn live by `engine.js` and idle when the page loads.

- `e-generate.html` — **E · One screen (picked)**: the current puppet on top, a prompt box with
  **Generate** under it, **Keep** or **Try again** on a result, and the saved puppets in a strip.
  Tom and Scout are locked. The mock fills the result from fixed settings; the real generator draws
  the whole character from the owner's words (plan §2–§3).
- `d-video.html` — Jerv adding Tinker Tom as a presenter in chat, the video card naming him, and the
  picker card `puppets show=true` posts when no presenter was named. Its tool list predates mock E;
  the plan's §4 is the current one.

A four-screen direction (a library, a test screen and a tabbed editor) was mocked first and not
picked ("This is a little different than I thought"). The narration clip the mocks lip-sync to is
not checked in, so the play buttons are silent here.

`engine.js` and `studio.js` are mock code only; the real puppet helper is `jb_puppet.js` (plan §1).
