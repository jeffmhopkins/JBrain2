# Artifact labels — names, notes and keepers on the Artifacts shelf

> **Status:** Settled · **Last verified:** 2026-12-16 — owner picked **C**.

Three variants of how the owner names, notes and keeps a chat's artifacts (owner, 2026-12-16:
a chat with many renders lost track of which was the keeper). All three share the shelf's
names, amber keeper stars and a search field with a ★ Keepers chip; they differ in where a
label is set. `gen.py` builds the pages over the real tokens (`tokens.css`).

- **A · Tile menu + label sheet** (`a-tile-menu.html`): a ⋯ on every tile opens a Name / Note
  / Keeper sheet. Rejected: a small target on every tile, and the shelf gets busier.
- **B · Edit mode** (`b-edit-mode.html`): a pencil switches the shelf to an edit mode with a
  one-tap star on every tile; a tap there opens the sheet. Rejected: a mode to enter and leave.
- **C · Label where you look** (`c-in-viewer.html`) — **chosen**: tiles stay clean; ☆ Keep and
  ✎ Name sit in the full-screen viewer's footer and on an opened card, where the owner
  decides something is a keeper.

Built as described in `docs/reference/DESIGN.md` "Full Brain lateral shortcuts".
