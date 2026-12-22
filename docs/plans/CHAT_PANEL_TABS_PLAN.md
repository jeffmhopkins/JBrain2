# A chat's panel, tabbed: Artifacts, Settings, Sub agents

> **Status:** In progress · **Last verified:** 2026-12-22 — W1 built (the tabs, Settings, Sub agents, the inline past-chats approval, the pill gone); W2 is retention and the *Never* search choice · **Waves:** W1✅ W2◻️

Jeff (2026-12-21): "I don't like the search button. I think I want the swipe left artifact screen
to actually be tabbed: artifacts, chat settings, (maybe something else). In chat settings we can
set chat retention policy, searchable settings, etc." Then, on the mock: "I like the tabs with
crew, but just call them sub agents. Get rid of the search pill. If the request is asked, just do
an inline approval component", and "chat tab should probably just be settings". He approved the
result ("Looks great"). The binding mock is `docs/mocks/chat-panel-tabs/`.

## What the owner sees

- **The left swipe opens the chat's panel**, titled with the chat's name and agent, over three tabs:
  **Artifacts** (the shelf, unchanged), **Settings** and **Sub agents**.
- **Settings** gathers what was spread over the Chats rail and the composer: the name with Rename,
  when it started and its turns, what it can read (curator only), its public link, *Future chats
  can search this one*, whether jerv may search past chats here (with Stop on a grant), the context
  fill, Archive now and Delete chat (a second tap deletes). W2 adds **Keep this chat** and **Never**.
- **Sub agents** lists the helpers and builders the chat started, Working above Done or Failed; a
  tap opens that sub agent's own chat.
- **No search pill and no pop-up.** When jerv asks to search past chats, the ask is a card in the
  chat where it asked, with Allow, Allow for the rest of this chat and Don't allow. Once answered it
  folds to a one-line receipt, with Stop (while a grant holds) or Ask again (after a Don't allow).

## Waves

### W1 — the panel and the inline approval (frontend only) ✅

`agent/ChatPanel.tsx` (tabs, Settings, Sub agents); `ArtifactsPanel` gains `bare` so the tab row's
bar names the chat; `PastChats.tsx` loses the pill and the sheet and gains `PastChatsAsk`, the
`past_chats_ask` view, fed by `PastChatsContext` from the home screen; the ask's
view is drawn where it asked. Every Settings control calls what the Chats rail already calls, so no route changes.
Sub agents reads the session list's children (`parent_session_id`), the same rows the shelf's crew
read keys on.

### W2 — retention and *Never* (backend + Settings) ◻️

- **Keep this chat:** per chat, *Forever* (the default, and what every existing chat gets, so
  nothing is archived or deleted until the owner sets a policy) or 1 year, 90, 30 or 7 days counted
  from the last message, then **Archive it** or **Delete it**. A default for new chats in Settings →
  Assistant. A daily workflow-engine job applies it under the owner's RLS context and logs each chat
  it acts on to the run log. A migration adds the columns with an RLS isolation test.
- **Never:** a per-chat switch that stops jerv asking to search past chats from this chat (the
  server's `may_ask` reads it), beside the existing grant.
- **Open:** the mock's *Keep ★ Finals when the chat is deleted* needs a home for a final whose chat
  is gone; it waits on that decision rather than landing half-built.
