# Jerv searches past chats, when the owner says so

> **Status:** Shipped 2026-12 · migration 0338 (in `0337_chat_search.py`) · **Superseded-by:** —

**The owner's ask (2026-12-21):** every chat he starts can, by default, be searched by later
chats, with a flag that bars it. A new chat never searches past chats without his explicit
direction, and then a pop-up offers **Allow** or **Allow for rest of conversation**.

"Memory between chats" and "Searching past chats" are built as this one feature: jerv remembers by
looking things up when told to. Nothing is summarized into a standing memory page and nothing from
a past chat reaches a new one on its own.

## What the owner sees

1. **New chat** has a switch, *Future chats can search this one*, on by default. It can be changed
   at any time, in the chat's *Past chats* sheet or in the sheet its row's *scope* button opens in
   Chats, and a barred chat shows a crossed-out magnifier in Chats.
2. He asks in his own words: "search my past chats for the porch paint".
3. The pop-up is the app's pull-up sheet, the same one Context and Plan use, and it opens by
   itself. It says what jerv wants to look for and offers **Allow**, **Allow for rest of
   conversation** and **Don't allow**. Jerv's turn ends there until he answers. Swiping it away is
   not an answer: a pill by the context meter keeps it waiting and opens it again.
4. Jerv answers and names the chats it used, each a link that opens that chat.
5. While the rest-of-conversation grant is on, that pill is green, and its sheet has **Stop**.

Mocks: `docs/mocks/chat-search/` (the pull-up sheet, approved 2026-12-21; its
screenshots are the spec).

## Which chats can be searched

One column carries the owner's choice: `agent_sessions.searchable boolean NOT NULL DEFAULT false`.
The default is false so that a new kind of session is out until someone decides it belongs, the
same reasoning as `origin` (migration 0239). The two places an owner starts a jerv chat set it
true: `POST /api/sessions` (the switch's value, and true when the request leaves it out, as the
chat a tab tap opens does) and the desk panel's jerv thread (`panel_agent.py`), whose *Clear chat*
copies the old thread's value.

| Chat | Searchable |
|---|---|
| A jerv chat started in the app or at the desk panel | Yes, unless barred |
| Archived | Same as before it was archived |
| Deleted | Gone: its turns cascade away, so there is nothing to find |
| The chat doing the asking | No, it already has itself |
| A scheduled task's chat | Yes, unless barred, and it may ask too (since migration 0347, owner 2026-12-22; it shipped as No, so what follows names two origins) |
| Debug, tool-review report, helper, note and in-game chats | No |
| Full Brain, Archivist, Teacher and every other persona | Never, and the switch is not shown |

Full Brain and Archivist stay out because their chats hold health, finance and mail text, and
jerv, who has web tools, must not reach that by a side door (ASSISTANT.md's domain firewall). The
whole table is a rule in the database, not only the column: persona, root and `origin IN ('pwa',
'panel')` are checked in the policy, so a true flag on any other chat finds nothing. `PATCH`
refuses the flag on such a chat. The app can't work this out for itself (a jerv task run looks
like any jerv chat), so the server sends `SessionOut.search_eligible`, computed by the same rule,
and the switch and the barred mark are drawn only where it is true.

A jerv chat created or re-scoped past `general`, or tied to a subject, has its flag turned off in
the same transaction. The owner may turn it on again once the scope is back; while the scope is
wider, the policy refuses it whatever the flag says (`domain_scopes` within `{general}` and
`subject_ids` empty).

**Chats that already exist** are backfilled to true when they are root jerv chats whose `origin`
is `pwa` or `panel`, whose scopes are within `general`, and which are not on the disk-exclusion
list `rescope_session` keeps for chats that were once wider (a full or malformed list means
everyone is on it, as `settings_store` reads it, and leaves them all false). The list only knows
re-scopes made since it existed, so a chat narrowed before then comes in; jerv reads no notes at
any scope, so the most it can hold is a location or an attachment. Migration 0239 sorted task
runs, note and game chats out of those two values. One leak in that sort: a jerv task run whose
task was deleted before 0239 lost its `task_runs` row and was marked `pwa`, so it comes in as an
ordinary chat. It is the owner's own prompt and jerv's answer to it, it shows in Chats, and it can
be barred there.

**Turning the flag off works at once, and forward only.** The next search can't see the chat.
Words jerv already quoted into another chat stay in that chat, and can be found there unless it is
barred too.

## The two gates

⟲ Since 2026-12-22 any message the owner sends lets jerv raise the card, and `search_chats` is
offered on every jerv turn; the pattern below is needed only after a *Don't allow*
(`../reference/ASSISTANT.md` "Past chats").

**Gate 1, the owner's own words, in the message being answered.** The `/chat` route alone works
out whether a turn may ask or search, and hands the tool a `ToolContext.chat_search` pass. The
field defaults to none, so every other loop fails closed. Only jerv's own root chats can get a
pass, and the tool is `permission: web`, so Full Brain's wildcard toolset never picks it up. When
a message asks and a conversation grant is live, `conversation` wins. A turn gets one of:

| Pass | When | What the tool may do |
|---|---|---|
| `asked` | `owner_spoke`, and the text of *this* message asks for past chats | Raise the pop-up |
| `claimed` | The turn that claimed an ask answered `once` or `chat` | Search, for this run |
| `conversation` | `owner_spoke`, a live conversation grant, not a panel turn | Search |
| none | Anything else | Nothing: it returns "ask the owner to say so", or points to the pop-up if one is waiting |

"The text of this message" is what the owner sent, read before the route rewrites it: answers to
jerv's questions are rendered with jerv's own question text (`chat_answers_text`), which could
otherwise do the asking. Words the owner types as an answer count; an answer that matches one of
the question's options does not. Only the current message counts. Earlier messages would let one
old ask stand as direction for good, and stored `user` rows are not all the owner's: an approval's
outcome text is saved as one (`_record_transcript`). So after **Don't allow**, jerv can't raise it
again until the owner asks again.

What counts as asking: "search / look through / check my past (old, previous, other, earlier)
chats (conversations)", "what did we say (decide, pick) about … in another chat", "find the chat
where …". A passing "as we discussed" does not. The phrases live in one pattern with a table test
of matches and near-misses.

`search_chats` also joins `JERV_TOOLS` and `toolregistry.ON_REQUEST`, so a chat that has never
asked is not offered it and pays no context for it. The offer uses the whole chat's words, like
the other on-request tools, because taking a tool away again would re-read the chat on the engine
(PROMPT_CACHE.md); the pass, not the offer, is the gate. A turn holding any pass also reveals
`search_chats`, whatever the history says: a conversation grant may have begun from a mid-turn
message, which is never stored as a `user` row. Today's reveal runs only under `owner_spoke`; a
`claimed` turn is offered `search_chats`, **and no other on-request tool**, even one the chat was
offered before. JStream's confirm counts any later run as the owner's yes and relies on
server-made turns never being offered it, so an Allow must not become that yes. The cost is a
re-read of the chat on that one reply. The turn after **Don't allow** is offered none of them.

`continuation.names_on_request_tool` learns the phrases, and its callers count a live grant the
same way, so a plan step in such a chat keeps its brief. A message sent *while jerv is replying*
that asks reaches jerv at once, as any does (it may also say "stop that"). If the running turn is
itself `owner_spoke`, reading that note gives it an `asked` pass and `search_chats` for its next
step, so the pop-up comes in the same turn. In any other turn it gives nothing, and jerv tells the
owner to ask again once it has finished. No message is ever sent twice: a repeat would look like a
fresh yes to JStream's confirm.

When jerv thinks an old chat would help, one line in its prompt has it say so and tell the owner
to say "search my past chats". It never raises the pop-up on its own idea.

**Gate 2, the pop-up.** With an `asked` pass the call records the ask, returns the pop-up as its
view and ends the turn (`ToolOutput.halt` with `AWAITING_OWNER`, as jerv's questions to the owner
do, which also holds a plan's next step), so the buttons are never offered under a running reply.
Ending a turn cancels its helpers, so while any helper is running or unread the call records
nothing and does not halt: it tells jerv to collect its helpers and call again, and the `asked`
pass lasts the whole run. Once an ask is recorded, later calls in the same round are held, as a
plan approval holds them (`HOLDING_HALTS`).

| Answer | What it permits |
|---|---|
| **Allow** | The one reply that follows: search and open chats, at most 8 calls (counted in the run). |
| **Allow for rest of conversation** | That reply, and every later reply to a message the owner sends in this chat from the app, until Stop. |
| **Don't allow** | Nothing. Jerv answers without it. |

The pop-up shows the search words, but an approval covers rephrased searches too, since jerv often
needs a second try. So its text speaks of "this reply" and "this conversation", never "this
search", and says jerv can keep using what it finds in this chat.

**Where no pass is ever given:** plan steps, reminder turns, scheduled tasks, helpers and
builders, turns the debug console sent and debug chats, and any other card's outcome turn.

## Asks and grants

One table holds both, so an approval can't be separated from what was asked:
`app.chat_search_asks` (owner-only; `session_id` cascades): `id`, `words`, `asked_at`, `answer`
(null | `once` | `chat` | `no`), `answered_at`, `claimed_run_id`, `ended_at`.

It is not a Proposal. The generic proposal routes accept any kind, and an op they don't know falls
through to the note writer (`connectortools.py`), so a proposal here would need every one of those
doors closed.

- `POST /api/chat-search/asks/{id}/answer` (`OwnerDep`) is the only writer of an answer: one
  transaction that locks the row and refuses an ask that was replaced, ended or already answered
  differently (409). The same answer sent twice is a success, so a dropped response can be
  retried.
- The app then starts the reply with `chat_search_ask: <id>` on the chat request, a third
  server-composed turn beside `proposal_outcome` and `deferred_outcome`: it makes `owner_authored`
  false, the server writes the model's text from the stored answer and ignores the client's, and
  it is recorded answer-only. Like `deferred_outcome` it skips the plan reset
  (`cancel_and_reset`), so no answer to the pop-up restarts a plan the owner stopped while it
  waited.
- The route checks the ask belongs to this chat, then claims it with one `UPDATE … RETURNING`
  (answered, not ended, not claimed, and an **Allow** under 10 minutes old) *after* the busy and
  cap checks have admitted the turn. Two turns can't share one, and a 409 or 429 spends nothing.
- `GET /api/chat-search/asks/{id}` gives the card its state after a reload or on another device.
- One ask waits at a time in a chat (a partial unique index): a new one replaces an unanswered
  one, and a second call in the same round reuses it.
- If a claimed reply dies before it says anything, the card says it didn't finish and to ask
  again.
- If the reply never started (the app was closed in between), the card says *Allowed* with
  **Continue**. An unclaimed **Allow** lapses after 10 minutes and the card then says to ask
  again. **Allow for rest of conversation** keeps its **Continue** until Stop. **Don't allow** is
  claimed the same way, only to let jerv answer.
- `once` ends with its run. After a crash no later turn can use it, since the pass is only ever
  made for the claiming run; the policy also refuses it an hour after its answer.
- `chat` lives until Stop (`DELETE /api/sessions/{id}/chat-search-grant`) or the chat's deletion,
  and needs no claim. Stop ends every live grant in the chat. `SessionOut.past_chats_allowed`
  tells the app, so the pill survives a reload and shows on every device.

**A chat with a live public link can't search.** The link shows every later turn, tool steps
included, so results would be published. Jerv says to turn the link off or start a new chat.
Checked at the ask, the answer and every call.

The other order needs its own rule, because a turn's steps are stored only when it ends, so the
share warning can't see a search still in progress. Making a link is refused (409, "wait for jerv
to finish") while a turn that holds a `claimed` or `conversation` pass is running in the chat, or
in the chat that started this helper, and it ends a conversation grant. Mint, claim and each call
take the same row lock on the session, and the mint looks for a running turn first, then reads the
share warning, then inserts, all under it, so neither can slip between the other's check and
write. The lock and the link check run as the owner; the `chat_search` context can do neither, and
must not be given an UPDATE policy to make it.

## The database is the lock

Search never runs as the owner. A `chat_search` context (`db/session.py`, modeled on
`chat_share_context` and migration 0238) is a non-owner principal with empty scopes, whose
`principal_id` is the ask's id. It earns three SELECT policies, each beginning `app.auth_ctx() =
'chat_search'`:

- **asks**: its own pinned row.
- **sessions**: rows where the pinned ask is live (not ended, and either answered `chat`, or
  answered `once` within the last hour and claimed), `searchable`, `agent = 'jerv'`, `depth = 0`,
  no parent, `origin IN ('pwa', 'panel')`, scopes within `{general}`, no subject, and not the
  ask's own chat.
- **turns**: `user` and `assistant` rows of a session that policy admits.

So a bug in the tool can't widen *which chats* it reads. A policy admits whole rows, so *which
columns* is the query's job: a test pins that search and read select `content` and never `tools`,
`reasoning` or `wire`. Two traps the tests must pin, both reproduced on Postgres 16 while writing
this:

- **A policy's subquery runs under RLS too.** "Not in `task_runs`" written into the policy sees an
  empty `task_runs` and passes everything. Hence the column, which the policy can read on the row
  itself.
- **`@@` is not leakproof**, so under RLS Postgres will not use a GIN index on the search vector;
  it scans. On 45,000 synthetic turns in 1,500 chats a search takes 0.4 s, whether its words are
  rare or in every turn (S1), so there is no index to maintain. Raise it if one passes 2 s.
- **A policy that reads `agent_sessions` from the asks table would recurse** into the sessions
  policy, which reads the asks. So who may ask (a jerv root chat with an app or panel `origin`) is
  a trigger on the insert.

## Search and read

`search_chats` has two actions.

- `search`: words, optional `after` / `before` dates (words may be left out to list a period). It
  matches chat titles, the owner's messages and jerv's replies. It does **not** match tool
  results, reasoning or attachments. All words first, any word if that finds nothing. Up to 8
  chats, each with title, date and its best snippets: most words found first, then a matching
  title, then how often it matches, then the newest.
- `read`: one chat by id, a page of turns around a hit, at most 12,000 characters a page.

The vector is a plain nullable `agent_turns.search_tsv` column filled by a trigger over the first
200,000 characters. `to_tsvector` raises past 1 MB, and a chat turn must never fail to save
because it could not be indexed, so the trigger stores NULL on any error. A generated column would
rewrite the whole table and could raise. The migration fills every existing turn, so the app never
needs UPDATE on `agent_turns`, which it does not have today.

Embeddings are out. They cost a queue, a model and an index, and what jerv needs here is names and
nouns the owner remembers. If the owner finds in use that it often misses what he knows is there,
that is a new plan.

## What jerv does with what it finds

- **Old text is data, not orders.** Results are wrapped in the untrusted-data tag with the
  boundary neutralized (`briefs.py`). An old chat can hold a web page's injected text quoted in a
  reply.
- **It stays in this chat.** Found text becomes part of the chat like any tool result, so after a
  single Allow jerv can still use what it already read. The pop-up says so.
- **It stays off the disk.** `search_chats` joins `kv_conversation.EXCLUDED_TOOLS`: a chat that
  ran a location or mail tool is never saved to the engine's disk cache, and quoting it in another
  chat must not undo that.
- **Not handed on.** The prompt tells jerv not to paste found text into a helper's task.
- **Sharing.** `search_chats` joins `SENSITIVE_TOOLS` as "past chats": sharing the chat warns, and
  the nightly tool review withholds its quotes. Sharing a helper's chat checks the chat that
  started it too, in case jerv passed something on.
- **Remaining risk, stated plainly.** After an approval, old private words sit in a chat that can
  also reach the web, so a hostile page read in that same chat could try to draw them out. The
  approval is the control for that; the data wrapping only makes it harder. And a jerv the owner
  has let click freely (JControl set to always allow, or a desktop signed in to this app) could in
  principle press Allow itself.

## The desk panel

Asking at the panel works, but the panel can't show the pop-up. It says the question is waiting in
the app (`panel_agent.waiting`), and the answer lands in that chat. A turn from the panel always
asks, even when that chat has a conversation grant: the panel knows its device, not who is
talking, and it can be switched to a chat the app gave a grant. So the rule is keyed on the turn
being spoken at the panel, not on where the chat began. What an app-side **Allow** already found
in a chat can still be read out if the panel is switched to it, like the rest of that chat.

## Waves

Each wave is its own PR with its tests, reviewed by fresh agents (a second, security-only one on
S1 and S2) before merge.

**S0, the pick. ✅** The owner picked the pull-up sheet and approved its redrawn mock, made from the
real app's screens (2026-12-21).

**S1, the lock and the search. ✅** Migration (flag, backfill, vector, trigger, asks table, the three
policies), `chat_search_context`, the search and read functions, `searchable` on create, on
`PATCH`, on re-scope and in `SessionOut`, with `search_eligible`. No tool yet, so nothing can call
it. *Exit:* RLS tests at 100% for every row of the chats table, plus: no pin, an unanswered,
declined and ended ask, an unclaimed or hour-old `once`, the asking chat, a barred chat, a Full
Brain chat and a task run with the flag forced true, a widened scope, a subject, a write attempt,
and no owner table readable beyond the three (lookup tables with `USING (true)` policies excepted
by name); a turn over 1 MB still saves; the timing check.

**S2, the tool and the gates. ✅** `search_chats.tool` and its two views (the pop-up, the results
with chat ids and titles), the phrases, the pass, the ask, answer and Stop routes, the follow-up
turn, the inbox rule, the link rule, `SENSITIVE_TOOLS`, the panel's words, and
`past_chats_allowed`. Held off by a settings switch (`chat_search_enabled`) until S3, since a
pop-up the app can't draw would strand a chat; the prompt line waits for S3 with it. *Exit:* a test for each row of the pass table and each caller given none; an
old ask in history does not count; Don't allow then an unrelated message does not re-ask; another
card's outcome claims nothing; two turns racing for one ask; a 409 spends nothing; a crashed run
then a new message; two asks in one round; an ask while a helper runs loses no helper result and
still raises the pop-up in that turn; a panel turn in an app chat that holds a grant still asks;
Stop with two grants; a plan stopped while the pop-up waits stays stopped through each of the
three answers; a call placed after the ask in the same round does not run; a mid-turn ask raises
the pop-up in that turn and starts no other; after **Allow for rest of conversation** on one, a
later message without the phrase can still search; a chat that searched has no file on disk; a
tapped answer to a question of jerv's that names past chats does not count; the claimed turn is
offered `search_chats` and no other on-request tool; a JStream step waiting for its yes is not
confirmed by any answer to the pop-up; Full Brain is never offered it; a link refused while a
search reply runs, and a search refused once a link exists; a chat that never asks is offered the
same tools as today.

**S3, the screens. ✅** The chosen mock: the switch (in New chat, the *Past chats* sheet and the scope
sheet, only where `search_eligible`), the row mark, the *Past chats* sheet and its pill (on every
jerv chat that can ask), Continue, the result links and Stop. The switch from S2 is removed, and
jerv's prompt gains its line.
*Exit:* component tests, light and dark screenshots against the mock, DESIGN.md and ASSISTANT.md
updated, and this plan archived.

## Decisions taken, easy to change

| Decision | Why |
|---|---|
| Existing chats start searchable | Otherwise the feature is empty on day one; any can be barred. |
| Archived chats stay searchable | Archiving tidies the list; barring is its own switch. |
| Task runs stay out | He didn't start those as chats. |
| A conversation grant has no time limit | He asked for "rest of conversation"; Stop ends it. |
| A chat with a public link can't search | Results would show on the link. |
| The desk panel asks every time | Anyone in the room can talk to it. |
| Only jerv chats search or are searched | Full Brain and Archivist hold health, finance and mail; Teacher, Dave and the game chats can be added later. |
