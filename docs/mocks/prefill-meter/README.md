# Live prefill in the context meter: GUI gate

Owner's ask (2026-12-21): while a long prompt is being read, the composer's context meter
should show that read live instead of jumping straight to the full prompt. `mock.html` draws
three takes (A fill in place, B the meter takes over the status line, C the bar becomes the
read's progress bar); `mock-35.png` is all three at 35%.

**Picked: C, without the word** (owner 2026-12-21: "C, but don't put the 'reading' the dotted
line is enough"). Built in `components/Omnibox.tsx` (`ContextMeter`, `prefillProgress`):

- While the open chat's own prompt is being read, the bar is a dotted lane (the new part of
  the prompt) with a fill for how much of it is read, eased over each one-second report.
- The label is the counts and percent only, *59k/168k · 35%*, from `prompt_tokens`,
  `cached_tokens` and `read_tokens` on the vitals `loading` row Gufo sends (PR 2516); the chat's
  own row is picked with `loadForChat`, which also searches `others`. The cached prefix is left out: it is
  most of the prompt on most turns, so a bar over the whole prompt would sit nearly full.
- The Pooled engine sends no counts, so its label is the box's own percent alone.
- At the first token the meter goes back to used/window.

Not built from the mock: C's hidden status line. The *Reading your prompt…* line above the
composer stays, since it names what is being read and the turn's timer.
