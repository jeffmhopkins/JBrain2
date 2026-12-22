# Search past chats: GUI gate

> **Status:** Superseded · **Last verified:** 2026-12-22 — the sheet and pill gave way to an inline approval card (`../chat-panel-tabs/`, owner 2026-12-21); kept as the record

The mock for `docs/archive/CHAT_SEARCH_PLAN.md` (S0). The first round was three hand-drawn options;
the owner picked the pull-up sheet and asked for it to match the app and to work like the Context
and Plan sheets (2026-12-21). This round is a throwaway copy of the real app with the feature
wired in over its mock backend. The screenshots are the binding spec for S3 (approved
2026-12-21). `prototype.diff.txt` is what the copy changed, for reference only: its state is
faked in the browser, and S3 is built from the plan.

- **The ask** (`ask-dark.png`, `ask-light.png`): the shared `Sheet`, titled *Past chats*, with the
  Plan sheet's card. It opens by itself once when jerv asks. Swiping it away answers nothing, and
  the pill reopens it.
- **The pill** in the composer's foot, beside the context meter, on every jerv chat that can ask.
  In this order: amber *search?* while an ask waits (`waiting.png`); green *past chats* while the
  rest-of-conversation grant is on (`answer.png`); crossed out when the chat is `search_eligible`
  and barred; otherwise a plain magnifier.
- **The same sheet, opened from the pill** (`allowed.png`, `barred-sheet.png`): the grant with
  **Stop**, or how to ask. The switch *Future chats can search this one* is there only where the
  server says `search_eligible`.
- **The results card** (`answer.png`): each row opens that chat as a normal chat. Since 2026-12-21 it shows
  only when jerv picks chats to show, with each chat's first message under its title.
- **Chats** (`chats.png`, `scope.png`): a crossed magnifier marks a barred chat, only
  where it is `search_eligible`. The swipe rail is unchanged; the sheet its *scope* button opens gains the switch, which saves at once, where the
  chat is `search_eligible`.
- **New chat** (`newchat.png`): the switch above **Start**, only while Jerv is picked.

Not drawn, and the same card in the same sheet: *Allowed* with **Continue** (the reply never
started), *Expired, ask again*, and jerv's words when the chat has a public link. The pill crossed
out is not in a screenshot either; it uses the same icon as the row's mark.
