# A chat's panel, tabbed: Artifacts, Settings, Sub agents

> **Status:** In progress · **Last verified:** 2026-12-22 — W1 and W2 built (the tabs, Settings, Sub agents, the inline past-chats approval, retention and *Never*); W3 is the Keep tag · **Waves:** W1✅ W2✅ W3◻️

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
  fill, **Keep this chat** (W2), **Never** for past-chat search (W2), Archive now and Delete chat
  (a second tap deletes).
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

### W2 — retention and *Never* (backend + Settings) ✅

- **Keep this chat:** per chat, *Forever* (the default, and what every existing chat gets, so
  nothing is archived or deleted until the owner sets a policy) or 1 year, 90, 30 or 7 days counted
  from the later of the last message and when the clock last restarted (`kept_from`: setting a
  limit, or unarchiving), then **Archive it** or **Delete it**; the tab shows when it next acts. So
  a 7-day limit on a chat idle a year counts from the tap, an unarchived chat isn't archived again
  within the hour, and choosing Forever forgets a Delete so a later limit starts from Archive. Settings → Assistant → *Keep new chats* sets the default a new chat starts with;
  chats that already exist keep theirs. Migration 0340 adds `agent_sessions.retention_days` /
  `retention_action` / `kept_from` with CHECKs holding them to those choices; the existing owner policy covers
  them (`tests/integration/test_chat_retention_pg.py` proves a non-owner sees nothing to sweep).
- **The sweep** (`agent/chat_retention.py`) runs hourly as a lifespan task under the owner's
  context. It archives, or deletes through the same repo call as the Chats rail's Delete and forgets
  the chat's SSD prompt cache as that route does, and logs what it did. A sub agent has no clock of
  its own: it goes when its parent is deleted. A chat with a reminder still to go off waits for it.
- **Never:** `agent_sessions.past_chats_never`. The Settings tab shows *Ask each time · Never*
  wherever jerv could ask (`could_search_chats`); a Never ends every open ask (a grant, one
  waiting, a one-reply Allow mid-search) in the same write under the chat's lock, `may_ask` reads it, and the database's
  `chat_search_ask_check` refuses a new ask in a Never chat whatever the app does.

### W3 — the Keep tag ◻️

Jeff (2026-12-22): deleting a chat deletes its artifacts, ★ Finals included, and a separate tag
saves one past its chat. He picked **Keep** (a pin icon, shown as *Kept*). Separate from ★ Final,
so an artifact can carry either or both; only the owner adds or removes it; a kept artifact moves
to the library when its chat is deleted, by hand or by the sweep; the delete prompt says how many
artifacts are being kept.
