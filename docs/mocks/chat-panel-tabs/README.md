# A chat's panel, tabbed: Artifacts · Settings · Sub agents

> **Status:** Settled · **Last verified:** 2026-12-22 — owner approved ("Looks great", 2026-12-21)

The binding mock for `docs/archive/CHAT_PANEL_TABS_PLAN.md`. `gen.py` builds `mock.html` over the
real tokens (`tokens.css`). Round one had a *Chat* tab, a *Crew* tab and an amber pill that showed
only while jerv asked; the owner renamed the tabs *Settings* and *Sub agents*, removed the pill in
every state, and asked for the ask to be an inline approval card (2026-12-21).

- **1 · Artifacts:** the shelf as it was, under the tab row; the chat's name moves into the bar.
- **2-3 · Settings:** the chat's name and facts, read scope, public link, both past-chat search
  settings, retention (*Keep this chat*, W2), context, Archive now and Delete chat. Items marked NEW
  are W2.
- **4 · Sub agents:** the chat's helpers and builders, Working above Done.
- **5-7 · Asking inline:** the approval card under jerv's reply, then its receipt after
  Allow for the rest of this chat (with Stop) or Don't allow (with Ask again).

The past-chats sheet and pill this replaces are `../chat-search/` (record only).

One thing changed after the mock (Jeff, 2026-12-21, on the built search: "maybe hide the list unless
the agent wants to see one?"): no results card follows an approval. jerv's reply answers and links the
chats it names; a card of chats shows only when jerv picks some to show (`DESIGN.md` "Past chats in
the chat").
