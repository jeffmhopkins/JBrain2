# Shared pads: mocks

> **Status:** Living · **Last verified:** 2026-12-22 — the owner's seven decisions are in (2026-12-22)

The mocks for `../../archive/SHARED_PADS_PLAN.md`. `mock.html` is self-contained (the app's
tokens from `frontend/src/styles/tokens.css` are inlined) and pages through ten phone screens
with Back and Next; the two PNGs are its render. Every pad, chat, price and name in them is
made up.

1. A chat's Settings tab with the new **Shared pads** section, off (the default).
2. Switched on: each pad Off, Read or Edit for this chat, and a link to all pads.
3. Jerv reads a range of a pad, edits it, and the receipt names the pad with View and Undo.
4. A reply that read the web: Jerv saves its own summary at once, and the box marks it as a
   `:::from web` source block that Jerv cannot remove (the chat keeps marking from then on).
5. Jerv makes a new pad on its own; the receipt offers Rename and Undo.
6. All pads: size, how many chats use each, the last change and who made it.
7. One pad: its text (the owner may edit), the marked top that loads into chats, and a
   source block with **Clear mark**.
8. History: every version stamped with the chat (or the owner), a diff, and Restore.
9. Two chats at once: an edit whose lines changed under it is refused, and Jerv reads again.
10. The context sheet: what pads cost a turn (the pad list and marked tops), and what was read.

Decided by the owner (2026-12-22): several named pads; text only; Jerv runs the pads (edits,
makes, renames, merges, tidies and deletes without asking, each change versioned with Undo);
the box, not Jerv, marks what a chat writes to a pad once it has read outside text; each turn loads the pad
list plus marked tops; scheduled tasks opt in and helpers never; pads are Jerv's alone and
general only, separate from the other personas' pads.
