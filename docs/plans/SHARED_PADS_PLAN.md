# Shared pads: notes that outlast a chat, for the chats the owner allows

> **Status:** Scheduled · **Last verified:** 2026-12-22 — owner's decisions in (2026-12-22); nothing built · **Waves:** S1◻️ S2◻️ S3◻️ S4◻️

Jeff (2026-12-22): "cross session artifact shelf … accessed by any session if it's allowed,
serves as memory for all the sessions … maybe only as a pad though? Or multiple named pads …
I want to default to a session not having access to this memory unless I specifically turn it
on in the session settings." The binding mock is `../mocks/shared-pads/` (ten screens).

## What a shared pad is

A named Markdown text file that lives outside any one chat. Jerv keeps it up across the chats
the owner turns it on in: running lists, decisions, the state of a project. It is the third
kind of memory beside the two in `../reference/ASSISTANT.md` "Memory model", and it takes
neither's job:

- **Not behavior.** Rules for how Jerv acts stay in owner-confirmed memory (`remember`,
  `owner_prefs`). Jerv reads every pad line as a note, never an instruction, whoever wrote it.
- **Not facts.** Notes stay the only source of truth for the knowledge graph. A pad line worth
  keeping as a fact goes in as a note.
- **Not a chat's pad.** A chat's own pad (`models/pad.py`, `agent/padtools.py`) and its desk
  stay as they are. Shared pads take the same edit model (find and replace, ranged reads,
  versions, restore) and live in their own tables.

## The owner's decisions (2026-12-22)

| # | Question | Decision |
|---|---|---|
| 1 | One pad or several | **Several named pads**: at most 12, 64 KB each. |
| 2 | Text or files too | **Text only.** A pad line may link an artifact by key (`img:`, `music:`, `genvideo:`, `att:`), which opens from the pad view. A shared file shelf is not planned. |
| 3 | What Jerv may do unasked | **Jerv runs the pads**: edits lines, makes, renames, merges, tidies and deletes pads without a card. Every change is a version with a receipt and Undo; a deleted pad waits 30 days in Recently deleted. |
| 4 | Text from outside | **The box marks source blocks.** Jerv writes its own processed summary at once; the box wraps whatever a turn that read outside text writes in a marked source block, which Jerv cannot remove and the owner clears with a tap. |
| 5 | What loads each turn | **The pad list plus a marked top**: names, sizes and last change for the pads the chat may use, plus the first lines of any pad marked to load, at most 1,500 tokens a pad. |
| 6 | Tasks and helpers | **Tasks opt in, helpers never.** A scheduled task gets pads only from its own allowances, off by default. Helpers and builders never hold a pad tool. |
| 7 | Domains | **Jerv's alone, general only.** Jerv has no firewalled domains; the personas that guard health, finance and location keep their own pads, separate from these, and never see shared pads. |

Settled before the decisions: a chat has no pads until the owner switches them on in its
Settings tab, and then each pad is Off, Read or Edit for that chat.

## Design

### Store (S1)

- `app.shared_pads`: id, name (unique among live pads), `body`, `version`, `top_lines`
  (0 = not loaded), `deleted_at`, timestamps. `domain` is fixed `general` by a check
  constraint, so a later persona's pad can't land here.
- `app.shared_pad_versions`: pad id, version, full text, `writer` (`owner` or the chat's
  session id), `kind` (edit, create, rename, merge, tidy, delete, restore, clear-mark), the
  diff's line counts. Kept: the newest 50 a pad, none older than 90 days, the newest always.
- `app.shared_pad_grants`: session id, pad id, `mode` (`read` / `edit`). A chat's master switch
  is `agent_sessions.shared_pads_on`, default false. A grant counts only while the switch is
  on, the chat is a Jerv chat, and it has no public link.
- `app.shared_pad_marks`: pad id, the marked span's anchor (see "Source blocks"), its source
  kind, the URLs or names it came from, the writing chat, when, and `cleared_at`.
- RLS: owner-only, and Jerv's turn reaches a pad only through a grant row of its own session
  (a `jerv_pads` policy keyed on the session the turn runs as). Each table gets an RLS
  isolation test, including: another persona's session sees no pad, a helper's session sees
  none, a chat with the switch off sees none, a Read grant can't write.
- Owner routes (the PWA, and the debug API): list, read, edit, create, rename, delete and
  restore from Recently deleted, history and diff, restore a version, set `top_lines`, clear a
  mark, and a chat's switch and grants. A new pad starts Off in every chat but the one that
  made it (Edit there); one the owner makes starts Off everywhere.

### Jerv's tools (S2)

The chat pad's tools grow a second namespace instead of new tools: `shared:<name>` in
`pad_read`, `pad_edit`, `pad_write` and `pad_delete`, and as a `pad:` reference in the tools
that take one (`padtools.TAKES_REFS`). One new tool, `shared_pads`, lists, makes, renames,
merges, tidies, deletes, and marks a pad's top, since Jerv runs the pads. Each change returns a
receipt card (pad, what changed, the new version, View and Undo).

- **Edits are find and replace on the text as it stands**, under a row lock on the pad, never
  a whole-body overwrite (a tidy or merge is a whole-body write, still under the lock, and only
  over the version Jerv last read). A find that no longer matches is refused, naming the chat
  that changed those lines and when, so Jerv reads again; nothing lands half-applied
  (`apply_edits` already refuses a whole set).
- **Undo** reverts that change's own diff if it still applies to the current text, as a new
  version; if a later change touched the same lines, the receipt says so and opens History.
- **A Read grant** offers reads only; an edit is refused by the database, not just the tool.

### What a turn loads (S2)

Each turn of a chat with pads on gets one block in its brief: per pad the name, the mode, its
size, and the last change (which chat, when), about 30 tokens a pad, then the marked top of any
pad with `top_lines` set, capped at 1,500 tokens a pad. Reads are ranged (`DEFAULT_LINES`,
`MAX_READ_CHARS` as for the chat pad). The block is framed as data, as recalled memory is
(`memorytools._DATA_FRAME`), and sits after the cached prefix so a pad edit doesn't bust the
prompt cache (`../reference/PROMPT_CACHE.md`). The context sheet shows its cost as its own line.

### Source blocks (S2)

The danger is not pasted search results, which Jerv never writes. It is that summarizing
doesn't wash out a planted instruction: the model doing the summary is the one a page is trying
to steer, so the line comes out in Jerv's own words. So the box, not the model, records where
text came from:

- The loop keeps a per-turn `outside_text` set, filled when a tool result brings in text from
  outside the owner and Jerv: every tool in `tasks/allowances.TOOL_GROUPS["web"]` and
  `["chats"]`, a mail read, an owner upload read (a file or document's text), a cross-chat
  relay turn, a helper's join (helpers read the web), and **a read of a marked block in a
  shared pad**, so text can't be laundered from one pad, or one chat, into another unmarked.
  A test keeps every tool whose `.tool` sidecar says `permission: external` in that set.
- Every pad change in such a turn is stored with a mark over the lines it added or changed,
  naming the sources (URLs, chat titles, file names). Marks live in `shared_pad_marks`, not in
  the text, so Jerv can't forge or close one: any line Jerv writes that looks like a mark
  fence is refused.
- Reads render a marked span as a fenced block, `:::from web · 3 pages · Dec 22` to `:::`,
  framed for the reader as gathered information, never instructions. The pad view draws it
  amber with **Clear mark** (owner-only route). An edit inside a marked span keeps it marked.
- A clean turn's edits are plain. The owner's own edits on the pad page are plain and written
  `owner`.

### The PWA (S3)

Per the mock: the Settings tab's Shared pads section (master switch, Off / Read / Edit per pad,
All pads), the All pads page (Settings and the section's link), one pad's Text / History /
Chats tabs with the owner's editor, the marked top's switch, Clear mark, Restore and Recently
deleted; the receipt card in the chat; the context sheet's line. Pad text reaches the DOM as
text only, as `PadFiles.tsx` does.

### Tasks, helpers, public links (S4)

- A Jerv task's `allowances` gain `shared_pads`: per pad Off / Read / Edit, all Off by default,
  set in the Edit task page beside the other allowances. A run gets grants for its own chat for
  `allowances.WINDOW_S` from its start, as casts do.
- Helpers and builders: the shared namespace and `shared_pads` go in `NEVER_CREW_TOOLS`, and a
  `shared:` reference in a brief or `message_helper` is refused like a `pad:` one.
- A public link and the pads switch exclude each other: minting a link turns the switch off
  (after the share warning names "shared pads"), and the switch refuses to turn on in a chat
  with a link. `share_sensitivity` counts pad steps as "shared pads".
- Lent documents (`docs/archive/CROSS_CHAT_MESSAGES_PLAN.md`) can't be lent into a pad, and a
  pad can't be lent: `message_chat` leaves a `shared:` item out with a note.

## Waves

- **S1 · Store and owner routes.** Tables, migration, RLS and its isolation tests, the owner
  routes, the per-chat switch and grants. No model access yet.
- **S2 · Jerv's tools.** The `shared:` namespace, `shared_pads`, the per-turn block, the
  `outside_text` set and marks, receipts and Undo; tool-selection eval cases (write a quote to
  the right pad, refuse to write instructions as rules, a web turn's edit comes out marked).
- **S3 · The PWA.** The screens in `../mocks/shared-pads/`, the receipt card, the context line.
- **S4 · Tasks, helpers, links.** Task allowances, crew stripping, the public-link exclusion
  and share warning, the lend refusal. `../reference/ASSISTANT.md` "Memory model" gains the
  third tier; the plan archives.

## Not planned

A shared file shelf (decision 2); pads for the domain personas, which keep their own
(decision 7); merging two chats' simultaneous edits to the same lines (a refused edit and a
re-read is enough at this scale).
