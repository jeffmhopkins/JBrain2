# Question card — three looks for the question block

> **Status:** GUI gate **settled on A** (owner, 2026-12-17) and **built** in
> `frontend/src/agent/QuestionBlock.tsx`. Kept as the record of the choice; the component
> is the spec.

The block an `ask_owner` turn ends on had grown hard to read: chips sized to their words
wrapped into a ragged heap once an option was a sentence, the "blocks" line and each
option's detail were grey mono, and the foot repeated the header. Three looks, each in the
app's tokens, dark and light, over the owner's own music-video ask:

- **A · Option list** (`a-option-list.html`) — numbered questions; each question's options
  as one grouped list of full-width radio rows with the detail in sans; the count and the
  "nothing here sends" line in the header; a spent block keeps only what was answered.
  **Picked.**
- **B · One at a time** (`b-one-at-a-time.html`) — a stepper: one question fills the card,
  answered ones shrink to a one-line receipt with Change.
- **C · Tidy chips** (`c-tidy-chips.html`) — today's chips in an even two-column grid.

The same screenshot showed "Both good" and "go ahead as-is" as two options: the model wrote
its options as a semicolon list and the parser split the commas inside them too. Fixed in
the same change — `ask_owner` takes `candidates` as a list (one entry per option), and the
PWA's `splitCandidates` treats a top-level semicolon as the only separator once a list uses
one.

The pages read the live `frontend/src/styles/tokens.css`; `frame.css` is the phone frame
only.
