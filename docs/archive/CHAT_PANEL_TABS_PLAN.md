# A chat's panel, tabbed: Artifacts, Settings, Sub agents

> **Status:** Shipped 2026-12 · migrations 0340, 0343 · **Superseded-by:** — (the panel, retention, Keep and the Kept shelf are Living in `../reference/DESIGN.md`)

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

### W3 — the Keep tag and the Kept shelf

Jeff (2026-12-22): deleting a chat deletes its artifacts, ★ Finals included, and a separate tag
saves one past its chat. He picked **Keep** (a pin icon, shown as *Kept*). Separate from ★ Final,
so an artifact can carry either or both; only the owner adds or removes it; a kept artifact moves
to the library when its chat is deleted, by hand or by the sweep; the delete prompt says how many
artifacts are being kept. The library is **one Kept shelf** at the top of the Chats list (the
coordinator's pick of the two offered, 2026-12-22, easy to move later).

#### W3a — the tag and the shelf ✅

- **The tag:** `artifact_labels.kept` (migration 0343), set by **📌 Keep** in the label bar
  beside ☆ Final / ◇ Source, wherever the bar shows (viewer, card, long-press menu). A kept tile
  wears a teal *📌 Kept* chip. Only the owner's label route writes it; jerv's `name_artifact` has
  no such field, and the tag alone never reaches jerv's per-turn label note. Three kinds can't take
  it yet, because each reads something that goes with the chat: a narration (the chat's
  manifest), a plan card (the chat's plan row) and a crop set (its source picture).
- **The store:** `app.kept_artifacts`, standing alone with no tie to the chat or to where the
  shelf is drawn: the card the chat showed (`view`), the label, the chat's title, and for an
  upload, a saved file or an uploaded video's analysis its blob (registered in `blob_refs`), shown
  from that copy. Stamped with the thing's own domain (the upload's, else the label's), so a chat
  re-scoped since moves nothing across the `has_domain_scope` firewall
  (`tests/integration/test_kept_artifacts_rls.py`). One copy per (chat, key), and a file is only
  taken from this chat or its crew.
- **Saving:** `KeptArtifactRepo.save_from_chat` runs before the chat is deleted, in the Delete
  route and in the retention sweep (which takes the copy off again if the chat was kept in the
  meantime, or the delete failed). A copy that fails raises, so nothing kept is deleted unsaved. A crew member's kept
  work is found in its transcript.
- **The shelf:** *📌 Kept · N* under ＋ New chat once anything is kept (`agent/KeptShelf.tsx`),
  tiles labelled with the chat they came from; a tap opens the card (a document whole) or the
  file, with a two-tap *Remove from Kept*. Routes: `GET /api/kept`, `GET /api/kept/{id}/file`,
  `DELETE /api/kept/{id}`, owner only.
- **The delete prompt:** the Settings tab's *Tap again to delete* says how many kept artifacts
  move to Kept, or suggests tagging one first.

#### W3b — a deleted chat's media goes with it ✅

Documents, reports, plans and uploads already go with their chat. Pictures, tracks and videos it
made have rows of their own (`generated_images`, `generated_music`, `generated_videos`) that
outlive it, and show in the Image gallery and Videos. `agent/chat_media.ChatMediaReaper` deletes
the ones the chat and its crew made when the chat goes, unless tagged Keep, filed in the Music
library, or shown in another chat's turns or on the Kept shelf. It reads its plan while the chat
stands (the Keep tags and the crew go with it) and applies it only once the delete has
succeeded, in the Delete route and the retention sweep alike. A running render is stopped first,
a track's or video's JShare link goes as a one-off delete's does, and each blob is unlinked
through `blob_refs.free_unreferenced`, so bytes anything else holds stay
(`tests/integration/test_chat_media_pg.py`).

- **Only from now on:** a chat deleted before W3b left its media behind, and nothing sweeps
  those up (coordinator, 2026-12-22: deleting files for good needs the owner's word). That
  leftover is carried in `ROADMAP.md`.
- **The prompt:** `GET /api/sessions/{id}/delete-preview` gives the counts, and the armed Delete
  says them: "1 kept artifact moves to Kept. 3 pictures and 1 track go with it for good."
