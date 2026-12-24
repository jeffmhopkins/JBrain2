# The message menu — mock

Owner-approved on 2026-12-24 (the Jbrain project thread "Add Edit, Copy, Quote to chat
messages"). Binding for `frontend/src/agent/MessageMenu.tsx`; the spec is
`docs/reference/DESIGN.md` "The message menu".

- `Main.dc.html` — the interactive mock: long-press any message for the menu, Quote fills the
  composer's hook rows, Edit on your latest message edits in place and reruns, Edit on an older
  one becomes a correction. A design-canvas source file (Claude Artifacts' `.dc.html` format):
  open it through the published artifact, not straight in a browser.
- `MenuYours.dc.html`, `MenuJerv.dc.html` — the same screen with the menu open on one of your
  messages and on one of jerv's, the one-row layout the owner asked to see ("make sure that the
  menu fits within a one row version").
- `built-*.png` — the shipped feature in mock dev (`npm run dev:mock`), 412 px wide.

Owner rulings folded in: the menu looks like the link popover and stays one row (Copy, Quote,
Edit on your own messages only, Read aloud); a quote is by reference and drawn the way a
helper's files hook off jerv's card; any tap outside the box closes it.
