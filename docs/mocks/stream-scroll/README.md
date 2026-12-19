# GUI gate: following fast streaming text by the pixel

> **Status:** Plan · **Last verified:** 2026-12-19 — **Decided 2026-12-19: C, by the pixel** (`c-by-pixel.html`), with the fade at 400 ms, is the binding spec, built as `frontend/src/footFollow.ts` (DESIGN.md "Motion"); A and B are kept as the rivals. Three mocks for how the chat view follows a streaming reply, so a wrapped line no longer jumps the view a whole line at a time (owner 2026-12-19: "at like 80+tok/s vertical line pushes is choppy... Maybe we need slower fade in and scroll by pixel vs by whole line?").

Today `AgentTranscript` snaps the conversation to its foot (`snapToFoot`, `scrollTop =
scrollHeight`) on every delta, and the thinking trace and other live boxes do the same, so each
wrapped line moves the view by one line height in one frame. Each mock streams the same fake
Gufo turn with the shipped word fade (`../stream-fade/`) into a phone using the concept and a
phone using today's snap side by side. Controls set the speed (40 to 400 tok/s), the delivery
cadence and the fade length (240 ms as shipped, 400 or 600 ms). The HUD reports the biggest
scroll step in one frame for both phones and whether the newest line is ever cut off at the
bottom. A reader scrolling up still lets go of the follow in all three.

| Mock | Idea | Trade-off |
|---|---|---|
| `a-glide.html` | Ease toward the foot (about a 110 ms time constant) instead of snapping. | Smallest change; each wrap is still a distinct short glide, and at high speed the glides blend into a climb. |
| `b-drift.html` | Rise at the speed the text grows, like a teleprompter, gently correcting toward the foot. | The most even motion on a steady stream; the newest line can trail up to a line after a burst, settling when the stream ends. |
| `c-by-pixel.html` | Scroll by how far the newest line is written, plus one line of runway, so a line rises one line-height over its own writing time. | No jump at a wrap at all and continuous motion within a line; needs the last line's position read each frame and a line of space under live text. |
