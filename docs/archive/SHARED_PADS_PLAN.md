# Shared pads: notes that outlast a chat, for the chats the owner allows

> **Status:** Shipped 2026-12-23 · **Last verified:** 2026-12-23 — S4 built (`agent/task_pads.py`, migration `0364_task_shared_pads`, the Edit task page's *Pads* row); S3 built (`frontend/src/agent/SharedPads.tsx`, the owner's `POST /api/shared-pads/{id}/undo`); S2 built (migration `0360_shared_pad_marks`, `agent/sharedpadtools.py`, `models/pad_marks.py`); S1 built (migration `0356_shared_pads`, `models/shared_pads.py`, `api/shared_pads.py`); task pads stored from S1 (owner 2026-12-22) · **Waves:** S1✅ S2✅ S3✅ S4✅

Jeff (2026-12-22): "cross session artifact shelf … accessed by any session if it's allowed,
serves as memory for all the sessions … maybe only as a pad though? Or multiple named pads …
I want to default to a session not having access to this memory unless I specifically turn it
on in the session settings." The binding mock is `../mocks/shared-pads/` (ten screens).
Code paths are relative to `backend/src/jbrain/` unless they say otherwise.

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
| 2 | Text or files too | **Text only, for now.** A pad line may link an artifact by key (`img:`, `music:`, `genvideo:`, `att:`), which opens from the pad view. A shared file shelf may come later as its own plan. |
| 3 | What Jerv may do unasked | **Jerv runs the pads**: edits lines, makes, renames, merges, tidies and deletes pads without a card. Every change is a version with a receipt and Undo; a deleted pad waits 30 days in Recently deleted. |
| 4 | Text from outside | **The box marks source blocks.** Jerv writes its own processed summary at once; the box marks whatever a chat writes once it has read outside text as a source block, which Jerv cannot remove and the owner clears with a tap. |
| 5 | What loads each turn | **The pad list plus a marked top**: names, sizes and last change for the pads the chat may use, plus the first lines of any pad marked to load, at most 1,500 tokens a pad. |
| 6 | Tasks and helpers | **Tasks opt in, helpers never.** A scheduled task gets pads only from its own allowances, off by default. Helpers and builders never hold a pad tool. |
| 6b | A task's own pad | **One pad per scheduled task**, carried between its runs, off until the owner turns it on for that task, the pad tools offered only then (owner 2026-12-22: "scheduled tasks should also have a single pad … a toggle that we turn on or off"). Stored as a `shared_pads` row with `task_id`: never counted in the 12, never given to a chat. S4 builds its run grant, routes and the Edit task page's toggle. |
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
  on, the chat is a Jerv chat whose `domain_scopes` are empty (the default) or exactly
  `{general}`, and it has no public link.
- Marks live per version: `shared_pad_versions.marks` holds that version's marked line spans,
  each with its source kind, the URLs or names it came from, the writing chat, when, and
  whether the owner cleared it. Marks are not in the text, so Jerv can neither forge nor close
  one ("Source blocks" says how they move).
- **RLS, default deny.** Postgres can't tell a Jerv turn from its helper today: both run as the
  owner, and `SessionContext.gucs` (`db/session.py`) carries no session id. So S1 adds two GUCs,
  `app.agent_session_id` and `app.agent_role` (`jerv`, `helper`, `builder`, `task`, or another
  persona's name), set by the loop's scoped session for each turn and empty everywhere else.
  The pad tables get a RESTRICTIVE policy: an agent context reaches a pad only through a grant
  joined in USING on `app.agent_session_id`, with `app.agent_role` in (`jerv`, `task`), and the
  switch, persona, scope and no-public-link conditions checked by one SECURITY DEFINER function
  (`app.shared_pad_ok(session, pad, want_edit)`); WITH CHECK requires an `edit` grant. An empty
  or unset GUC means no pad, everywhere: the owner routes set an explicit
  `app.agent_role = 'owner'`, and only that context sees every pad, so an agent path that
  builds its own `SessionContext` without the new fields (`read_context`, `spawn`'s
  `owner_ctx`) sees none.
- **What an agent context may write.** None has INSERT or UPDATE on `shared_pad_grants` or on
  `agent_sessions.shared_pads_on`; only the owner routes (and a task run's start, S4, through
  its own SECURITY DEFINER function) change them. Jerv makes a pad through SECURITY DEFINER
  `app.shared_pad_create(name)`, which writes the pad and that chat's Edit grant in one step
  and nothing else; a merge or delete needs an Edit grant on every pad it touches. `deny_jmolt` is added as on the chat pad (migration `0323`). Each table gets an RLS
  isolation test: another persona's session, a helper, a chat with the switch off, a chat with
  a public link, a chat scoped past `general`, a Read grant writing, an agent context writing a
  grant, and an owner context without the `owner` marker, all refused.
- Owner routes (the PWA, and the debug API): list, read, edit, create, rename, delete and
  restore from Recently deleted, history and diff, restore a version, set `top_lines`, clear a
  mark, and a chat's switch and grants. A new pad starts Off in every chat but the one that
  made it (Edit there); one the owner makes starts Off everywhere.

As built (S1): the role values are `owner` and `jerv` (a task's run is a `jerv` chat too; S4 adds no role); the SECURITY
DEFINER checks are `app.shared_pad_ok`, `app.shared_pad_create`, and triggers for the 12-pad cap
(`shared_pads_cap`), the switch (`shared_pads_switch_check`: only the `owner` role turns it on,
only on a chat that may hold pads), a share link (`shared_pads_link_check`) and a task pad's
grant (`shared_pad_grant_check`). The owner routes are `/api/shared-pads` (list, create, read
with `version` / `diff`, edit with `base_version`, rename and top, delete and undelete,
versions, restore, chats) and `/api/sessions/{id}/shared-pads` (the switch, and a pad's mode).
Each version names `owner` or the writing chat's id.

### Jerv's tools (S2)

The chat pad's tools take a second kind of name instead of new tools: a `name` argument of
`shared:<pad>` (its own pattern beside `models/pad.NAME`, which has no colon) in `pad_read`,
`pad_edit`, `pad_write` and `pad_delete`. As a reference in another tool's argument it is
`shared:<pad>` too, like `desk:`, and only in the tools that build an artifact from text
(`canvas`, `write_document`, the video, image and music makers, `save_report`,
`name_artifact`); `update_task`, `plan`, `reminder` and `run_python` refuse it, so a pad line
never becomes a task prompt, a plan step or a script's input, and `run_python`'s `pad: true`
never reaches shared pads. An expanded reference counts as a read (it marks the chat as a read
of a marked span would), and a `pad_write` into a shared pad whose content is a `pad:` or
`desk:` reference takes that file's provenance (below). One new tool, `shared_pads`, lists, makes, renames,
merges, tidies, deletes, and marks a pad's top, since Jerv runs the pads. Each change returns a
receipt card (pad, what changed, the new version, View and Undo).

- **Edits are find and replace on the text as it stands**, under a row lock on the pad, never
  a whole-body overwrite (a tidy or merge is a whole-body write, still under the lock, and only
  over the version Jerv last read). A find that no longer matches is refused, naming the chat
  that changed those lines and when, so Jerv reads again; nothing lands half-applied
  (`apply_edits` already refuses a whole set).
- **Undo** reverts that change's own diff if it still applies to the current text, as a new
  version, so other chats' later edits stay; if a later change touched the same lines, the
  receipt says so and opens History.
- **Helpers never reach them.** `NEVER_CREW_TOOLS` is a set of tool names and helpers hold
  the pad tools for the desk, so the refusal is in the pad code: `helper_scope` and
  `builder_scope` refuse a `shared:` name, `with_pad_refs` refuses one whenever `ctx.helper` is
  set, and the database refuses `app.agent_role` `helper` or `builder` regardless.
- **A Read grant** offers reads only; an edit is refused by the database, not just the tool.

### What a turn loads (S2)

Each turn of a chat with pads on gets one block in its brief: per pad the name, the mode, its
size, and the last change (which chat, when), about 30 tokens a pad, then the marked top of any
pad with `top_lines` set, capped at 1,500 tokens a pad. Reads are ranged (`DEFAULT_LINES`,
`MAX_READ_CHARS` as for the chat pad). The block is framed as data, as recalled memory is
(`memorytools._DATA_FRAME`). Like a turn's other per-turn blocks it is recorded with that turn
and replayed in place on later turns (`../reference/PROMPT_CACHE.md`), so a pad edit never
busts the cached prefix. A marked span is never part of a loaded top: the top shows
`[marked block from the web, read the pad to see it]` in its place, so loading a top never
marks a chat and a marked top can't ride into every turn unread. The context sheet shows its cost as its own line.

### Source blocks (S2)

The danger is not pasted search results, which Jerv never writes. It is that summarizing
doesn't wash out a planted instruction: the model doing the summary is the one a page is trying
to steer, so the line comes out in Jerv's own words. So the box, not the model, records where
text came from:

- **The mark follows the chat, not the turn.** A web page read in one turn is replayed in the
  next turn's history, then folded into a compaction summary, so a per-turn flag would let the
  next turn write it unmarked. So the box keeps `agent_sessions.outside_text_at`: set the first
  time outside text enters the chat and never cleared. Every shared-pad change from a chat with
  it set is marked. Most working chats will mark; the mark costs nothing but the owner's tap,
  and that tap is the point.
- **Fail closed.** Every tool result sets it unless the tool is on an explicit clean list in
  code (`OUTSIDE_TEXT_CLEAN`: the clock, `calculate`, `prefs_read`, reminders, an unmarked
  shared-pad read, a read of a chat-pad version without the `outside_text` flag, and the like). A test keeps every registered tool in exactly one of the
  clean list and the default, so a new browser, mail, radio, camera, Minecraft or PC tool marks
  without anyone remembering to add it. Turns that start from outside text set it too: a
  cross-chat relay turn, a helper's join, a read of a lent document or another chat's report
  (`read_artifact`), `recall` and `memory_read` episodes (which summarize past chats that read
  the web), a note or upload's text, and a read of a marked span in a shared pad, so text can't
  be laundered from one pad, or one chat, into another unmarked. The owner's own typed words
  don't set it.
- **The chat's own pad and desk carry provenance.** `chat_pad_versions` gains an
  `outside_text` flag, set when the version was written in a chat with `outside_text_at` set or
  by a helper. A shared-pad write from such a file (by reference or after reading it) is marked.
  The reverse, a marked shared-pad span copied into a chat pad file, sets the flag there.
- **How marks move.** A version's marks are line spans. A find-and-replace inside a marked span
  keeps the span marked and grows it to cover the replacement; one that touches its edge joins
  it. A whole-body write (a tidy or merge) from a marked chat marks every line it changed; from
  a clean chat it keeps every span whose lines survive, and lines rewritten from a marked span
  stay marked, matched by diff. A merge brings each source pad's marks. Undo and Restore bring
  back that version's marks, so restoring a version from before a Clear mark brings it back.
- Reads render a marked span as a fenced block, `:::from web · 3 pages · Dec 22` to `:::`,
  framed for the reader as gathered information, never instructions. The pad view draws it
  amber with **Clear mark** (owner-only route). Any line Jerv writes that looks like a fence is
  refused.
- A clean chat's edits are plain. The owner's own edits on the pad page are plain and written
  `owner`.

As built (S2): migration `0360_shared_pad_marks` adds `agent_sessions.outside_text_at` (a
trigger keeps it once set) and replaces `shared_pad_version_check`: a non-owner version may
carry marks now, a `rename`/`top`/`delete`/`undelete` must keep the marks it had, only the
owner writes `clear_mark`, and a `create`/`edit`/`merge`/`tidy` from a chat with the flag set
that adds a non-blank line must carry marks. `shared_pad_create` marks every line of a pad a
flagged chat makes. The code is `models/pad_marks.py` (carrying marks by line diff, fences,
the top's placeholder), `agent/sharedpadtools.py` (the `shared:` handlers, `shared_pads` with
`list` / `rename` / `top` / `merge` / `undo`, the receipt view `shared_pad_receipt`, the turn's
block), `agent/shared_pad_pass.py` (the turn's pass) and `agent/outside_text.py` (the clean
list). `/chat` builds the pass (`api/agent._shared_pad_pass`); reminder, relay and task turns
get none in S2, so `shared:` names refuse there (S4 gives task runs theirs). The owner gains
`POST /api/shared-pads/{id}/clear-mark` and a read's `marks`. Where it differs from the text
above:

- **The flag's backstop is the transcript.** Every loop records its turns through
  `AgentTranscript`, so `record_exchange` / `record_answer` set the flag when a recorded step's
  tool is not clean (or carries another chat's message), and on an explicit `outside` for a
  relay turn, an attached file or a finished analysis. In a `/chat` turn the pass also sets it
  as each result arrives, before any later write.
- **No `outside_text` column on chat-pad versions.** A helper (or builder) exists only through
  `spawn_subagent` and the crew tools, none of them clean, so a chat whose pad a helper wrote is
  already flagged; the chat's own pad tools are on the clean list.
- **Insertions join a mark only inside it** (both neighbours marked), not at its edge, so a
  clean chat's line appended after a source block stays plain.
- **Undo** is its own kind, `undo`, and like a restore it may add only lines some kept version
  held.
- **A chat that read outside text can't rename a pad** (the database refuses any change of
  the name from such a chat, whatever the version's kind, and a version kind that keeps the
  text must keep it): a name
  shows unfenced in every sharing chat's brief. It may still make one, which the owner sees
  before granting it anywhere.
- **One line is one line.** Every line break but a newline in what Jerv writes becomes a space,
  and reads show them so, since a reader could take a `\u2028` for a line of its own and see a
  fence the box never drew; the repo stores every writer's text so. No writer, the owner
  included, may add a line starting `:::`.
- **Tool-selection eval cases are not written:** `backend/evals/` has no Jerv tool-selection
  corpus to add them to. The cases the plan names are pinned deterministically instead
  (`tests/integration/test_shared_pad_tools_pg.py`, `tests/unit/test_pad_marks.py`).

### The PWA (S3)

Per the mock: the Settings tab's Shared pads section (master switch, Off / Read / Edit per pad,
All pads), the All pads page (Settings and the section's link), one pad's Text / History /
Chats tabs with the owner's editor, the marked top's switch, Clear mark, Restore and Recently
deleted; the receipt card in the chat; the context sheet's line. Pad text reaches the DOM as
text only, as `PadFiles.tsx` does.

As built (S3): `frontend/src/agent/SharedPads.tsx` holds every screen. The chat's section
(`SharedPadsSection`) shows in a root Jerv chat's Settings tab; the All pads sheet
(`SharedPadsSheet`) opens from it, from Settings → Assistant, and from a receipt's View; the
receipt card is the registered view `shared_pad_receipt` (withheld from a shared chat); the
Context sheet's lines are `PadContextLines`. `api/mockSharedPads.ts` serves the mock's pads
to `npm run dev:mock`. Where it differs from the text above:

- **A receipt's Undo is the owner's own route**, `POST /api/shared-pads/{id}/undo`, the same
  one-version undo Jerv's `shared_pads action=undo` makes, so later chats' changes stay.
- **History and the list name a chat by its title** (`writer_title`, `last_writer_title`, read
  by `SharedPadRepo.writer_titles`); a chat deleted since reads "A deleted chat".
- **The Context sheet's figures are estimates**: the pad list at a fixed size a row, and each
  top at four characters a token of the text the turn loads (`top_chars` on the chat's
  section), since the block is built per turn and not stored.
- **The top's length** is set with − and + beside its switch (1 to 40 lines); the switch
  turns it on at three.
- **A made pad's receipt** offers Rename (opening the pad) in place of View, and its Undo
  deletes the pad, which Recently deleted keeps.
- **Left out of the mock:** the switch's *On since* time, the Context sheet's *Read in this chat* group and a *Shared pads* segment in
  its meter (the box records neither per turn).

### Tasks, helpers, public links (S4)

- A Jerv task's `allowances` gain `shared_pads`: per pad Off / Read / Edit, all Off by default,
  set in the Edit task page beside the other allowances (`allowances.validate` refuses unknown
  keys, so its list grows). A run with any set turns its own chat's switch on and writes grants
  for `allowances.WINDOW_S` from its start, as casts do; when the window ends the grants lapse
  and, unless the owner switched it on himself since, the switch goes back off. A task whose
  `web` group is on marks like any other chat.
- Helpers and builders: `shared_pads` goes in `NEVER_CREW_TOOLS`; a `shared:` name is refused by
  the pad code (S2), and a `shared:` reference in a brief or `message_helper` is refused like a
  `pad:` one.
- A public link and the pads switch exclude each other, in the database, as past-chat search
  does (`agent/chat_search_asks.py`): a chat with the switch on can't mint a link until the
  owner turns it off, and the switch refuses to turn on in a chat with a link.
  `share_sensitivity` counts pad steps left in past turns as "shared pads".
- Lent documents (`../archive/CROSS_CHAT_MESSAGES_PLAN.md`) can't be lent into a pad, and a
  pad can't be lent: `message_chat` leaves a `shared:` item out with a note. Reading a lent
  document marks the chat, as above.

As built (S4): `tasks/allowances.py` holds `shared_pads` (pad id → `read` / `edit`, at most
12) and `task_pad` (the task's own pad on); `validate` refuses anything else, `parse` drops
it, and a task that uses no pads has the `shared_pads` tool hidden. An edit keeps each key
the app leaves out, so an app from before a key can't wipe it. A Jerv run opens them through
`agent/task_pads.py`: the run's chat gets its switch on and a grant per live pad that lapses
`WINDOW_S` from the run's start (`shared_pad_grants.expires_at`, migration
`0364_task_shared_pads`; the owner's own picks carry none and never lapse). The task's own pad
is no grant: `shared_pad_ok` gives it to the chat of a run of that task begun in the last 30
minutes, with its switch on, while the task has `task_pad` on, so turning it off ends access at
once and keeps its text. The run's turn gets the pass `/chat` builds and the pads brief, where
the own pad reads as `shared:task`.

A run is unattended, so it only changes what pads say: the tools refuse it deleting, renaming
or merging any pad, and the database refuses its chat making one (`shared_pad_made_check`,
whose grant would otherwise never lapse) and renaming or deleting the task's pad
(`shared_pad_task_check`). When the run ends, whatever ended it, its switch goes off (shielded
from a second cancel) and its lapsing grants are deleted, so a chat opened from the run later
holds nothing until the owner turns it on; this replaces the "unless the owner switched it on
himself since" above. Should the box stop mid-run, the grants still lapse and the own pad
still closes at half an hour.

`agent_sessions.shared_pads_at` records that a chat's switch was ever on (a trigger keeps it),
and a public share of that chat warns "shared pads" even once the switch is off: a pad's top
reaches each turn with no step to point at. `share_sensitivity` also counts a pad tool step
named `shared:`. The pad is made empty when the task is first saved with its switch on (and
brought back if the owner had deleted it, since a task has one pad), so the owner can open it
before a run; `GET /api/tasks/{id}/pad` returns it, and its text, history and restore are the
shared-pad routes by id. The Edit task page gains a *Pads* row: its own pad's switch and an
*Open* for it (no Chats tab, since no chat holds it, and no Delete: its switch is the off),
and an Off / Read / Edit `PickOne` per shared pad, a pad deleted since still listed so it can
be set Off. Helpers were already stripped (`NEVER_CREW_TOOLS`) and the public-link exclusion
was in S1's policy and trigger. Pads are not shelf items, so `message_chat` has nothing to
lend, and a `shared:` name in a helper's brief is text the helper cannot resolve. In a run with
its own pad, `shared:task` is that pad, so a shared pad named "task" is out of the run's reach;
pad grants take no late-start skip, since a pad has no effect outside the box.

## Waves

- **S1 ✅ · Store and owner routes.** Tables, migration, the agent GUCs, RLS and its isolation tests, the owner
  routes, the per-chat switch and grants. No model access yet.
- **S2 ✅ · Jerv's tools.** The `shared:` names, `shared_pads`, the per-turn block, the
  chat-level outside-text flag, the clean list and its test, chat-pad provenance, marks, receipts and Undo; tool-selection eval cases (write a quote to
  the right pad, refuse to write instructions as rules, a web turn's edit comes out marked).
- **S3 ✅ · The PWA.** The screens in `../mocks/shared-pads/`, the receipt card, the context line.
- **S4 ✅ · Tasks, helpers, links.** Task allowances, crew stripping, the public-link exclusion
  and share warning, the lend refusal. `../reference/ASSISTANT.md` "Memory model" gains the
  third tier; the plan archives.

## Not planned

A shared file shelf, for now (decision 2); pads for the domain personas, which keep their own
(decision 7); merging two chats' simultaneous edits to the same lines (a refused edit and a
re-read is enough at this scale).
