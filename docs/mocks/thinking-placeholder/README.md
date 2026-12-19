# GUI gate: an animated "Thinking…" placeholder

> **Status:** Plan · **Last verified:** 2026-12-19 — **Decided 2026-12-19: C, ghost lines**, built as `.fb-ghost` (DESIGN.md "The activity strip follows a live turn"); the others are kept as the rivals. Six mocks for the line that holds a live reply's place while the model is still only reasoning (owner 2026-12-19: *"The 'thinking...' here in the main chat reply that gets replaced with output, needs to be replaced with some kind of animation, give me some mock up to choose from"*). Today it is a static `--text-3` italic "Thinking…" (`.fb-answer-pending`, `frontend/src/agent/FullBrainSurface.tsx`).

`index.html` shows every option in a dark and a light bubble over the real foot strip. *Hold*
freezes on the placeholder; *Full cycle* plays reasoning, then the answer streaming in with the
shipped word fade, then settled. Every option has a still fallback under Reduce Motion.

| Mock | Idea |
|---|---|
| A · Pulse dots | Three grey dots rise and brighten in turn; no words. |
| B · Shimmer word | Today's greyed italic word with a lighter band sweeping through it. |
| C · Ghost lines | Three soft skeleton bars where the answer will land, a slow sweep across them. |
| D · Orbit | A small violet spinner (the thinking chip's color) beside the greyed word. |
| E · Wave | Five thin violet bars rippling like the voice meter; no words. |
| F · Writing caret | A breathing steel caret where the first word lands, which then rides the streaming answer. |
