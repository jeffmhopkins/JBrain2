# Jerv searches past chats, when the owner says so

> **Status:** Scheduled · **Last verified:** 2026-12-21 · **Waves:** S0◻️ S1◻️ S2◻️ S3◻️

**The owner's ask (2026-12-21):** every chat he starts can, by default, be searched by later
chats, with a flag that bars it. A new chat never searches past chats without his explicit
direction, and then a pop-up offers **Allow** or **Allow for rest of conversation**.

"Memory between chats" and "Searching past chats" are built as this one feature: jerv
remembers by looking things up when told to. Nothing is summarized into a standing memory page
and nothing from a past chat reaches a new one on its own.

## What the owner sees

1. **New chat** has a switch, *Future chats can search this one*, on by default. It can be
   changed at any time from the chat, and a barred chat shows a crossed-out magnifier in Chats.
2. He asks in his own words: "search my past chats for the porch paint".
3. The pop-up says what jerv wants to look for and offers **Allow**, **Allow for rest of
   conversation** and **Don't allow**. Closing it is not an answer: it waits in the chat.
4. Jerv answers and names the chats it used, each a link that opens that chat.
5. While the rest-of-conversation grant is on, the chat shows that it is and has a **Stop**
   (a chip over the message box, or in the top bar's sheet in option B).

Mocks: `docs/mocks/chat-search/` (three options; the owner's pick becomes the spec, S0).

## Which chats can be searched

One column decides: `agent_sessions.searchable boolean NOT NULL DEFAULT false`. The default is
false so that a new kind of session is out until someone decides it belongs, the same reasoning
as `origin` (migration 0239). The two places an owner starts a chat set it true: `POST
/api/sessions` for jerv (the switch's value) and the desk panel's jerv thread
(`panel_agent.py`), whose *Clear chat* copies the old thread's value.

| Chat | Searchable |
|---|---|
| A jerv chat started in the app or at the desk panel | Yes, unless barred |
| Archived | Same as before it was archived |
| Deleted | Gone: its turns cascade away, so there is nothing to find |
| The chat doing the asking | No, it already has itself |
| A scheduled task's run | No |
| Debug, tool-review report, helper, note and in-game chats | No |
| Full Brain, Archivist, Teacher and every other persona | Never, and the switch is not shown |

Full Brain and Archivist stay out because their chats hold health, finance and mail text, and
jerv, who has web tools, must not reach that by a side door (ASSISTANT.md's domain firewall).
This is a rule in the database, not only the column: a true flag on such a chat still finds
nothing.

**Chats that already exist** are backfilled to true when they are root jerv chats whose
`origin` is `pwa` or `panel`. Migration 0239 already sorted task runs, note and game chats out
of those two values, so the backfill needs no other test. An older root chat it left unmarked
stays out until the owner turns it on.

**Turning the flag off works at once, and forward only.** The next search can't see the chat.
Words jerv already quoted into another chat stay in that chat.

## The two gates

**Gate 1, the owner's own words.** `search_chats` joins `toolregistry.ON_REQUEST`, so a chat
that never asks is never offered the tool and pays no context for it. It is revealed under the
existing `owner_spoke` test (`api/agent.py`) when the owner's messages point at past chats:
"search / look through / check my past (old, previous, other, earlier) chats (conversations)",
"what did we say (decide, pick) about … in another chat", "find the chat where …". A passing
"as we discussed" is not direction and does not match. The phrases live in one pattern with a
table test of matches and near-misses. The handler checks again: with no live grant, one of the
owner's last three messages must be the ask, read from `ToolContext.owner_words`.

When jerv thinks an old chat would help and has no tool, one line in its prompt has it say so
and tell the owner to say "search my past chats". It never raises the pop-up on its own idea.

**Gate 2, the pop-up.** With an ask and no grant, the call stages a one-leaf `chat-search`
proposal and returns "waiting for the owner", as `cast_to_tv` does (`casttools.py`). Then:

| Answer | What it permits |
|---|---|
| **Allow** | The one reply that follows: search and open chats, at most 8 calls. Then it is spent. |
| **Allow for rest of conversation** | Every later reply to a message the owner sends in this chat, until he presses Stop or deletes the chat. |
| **Don't allow** | Nothing. Jerv answers without it and may not ask again until the owner asks again. |

The pop-up shows the search words, but an approval covers rephrased searches too, since jerv
often needs a second try. Its text says "this reply" and "this conversation", never "this
search".

**Where a grant never reaches**, even a rest-of-conversation one: plan steps, reminder turns,
scheduled tasks, helpers and builders, turns the debug console sent and debug chats. All of
those are outside `owner_spoke` or never call `reveal`. `continuation._names_on_request_tool`
learns the new phrases so a plan step in such a chat keeps its brief.

**The follow-up turn needs its own door.** Approving a card sends a server-written
`proposal_outcome` turn, which `owner_spoke` rightly rejects, so today no on-request tool is
offered on it. The chat route therefore also reveals `search_chats`, and only that tool, when
the turn is a `proposal_outcome`, is not a debug turn, and either claims this chat's unspent
one-reply grant or finds a live conversation grant made by the card just answered.

## Grants

`app.chat_search_grants`, owner-only: `id`, `session_id` (cascades), `proposal_id` (unique),
`kind` (`once` | `chat`), `granted_at`, `claimed_run_id`, `ended_at`.

- Written only by `POST /api/chat-search/grant` (`OwnerDep`), which takes the proposal id and
  the kind and reads the chat off the stored card. A card already settled is a 409. The model
  can stage a card and never answer one.
- `once`: one `UPDATE … WHERE claimed_run_id IS NULL AND granted_at > now() - 10 min
  RETURNING` ties it to the follow-up run, so two turns can't share it. The run's end sets
  `ended_at`; a crash is covered by the policy, which also refuses a claimed grant older than
  an hour.
- `chat`: live until `ended_at`, set by Stop (`DELETE /api/sessions/{id}/chat-search-grant`).
- Declining writes no grant. The settled proposal's time is what blocks a second card until a
  newer owner message asks.

## The database is the lock

Search never runs as the owner. A `chat_search` context (`db/session.py`, modeled on
`chat_share_context` and migration 0238) is a non-owner principal with empty scopes, whose
`principal_id` is the grant's id. It earns three SELECT policies and nothing else:

- **grants**: its own pinned row.
- **sessions**: rows where the pinned grant is live, `searchable`, `agent = 'jerv'`,
  `depth = 0`, no parent, scopes within `{general}`, and not the grant's own chat.
- **turns**: `user` and `assistant` rows of a session that policy admits.

So a bug in the tool can't widen it: a barred chat, another persona or an ended grant returns
no rows. Two traps the tests must pin, both reproduced on Postgres 16 while writing this:

- **A policy's subquery runs under RLS too.** "Not in `task_runs`" written into the policy
  sees an empty `task_runs` and passes everything. Hence the column, which the policy can read
  on the row itself.
- **`@@` is not leakproof**, so under RLS Postgres will not use a GIN index on the search
  vector; it scans. On 45,000 synthetic turns in 1,500 chats the scan took 0.53 s with a
  stored vector. That is fine at this size, so there is no index to maintain. S1 repeats the
  measurement on the real table and raises it if a search passes 2 s.

## Search and read

`search_chats` has two actions.

- `search`: words, optional `after` / `before` dates (words may be left out to list a period).
  It matches chat titles, the owner's messages and jerv's replies. It does **not** match tool
  results, reasoning or attachments. All words first, any word if that finds nothing. Up to 8
  chats, each with title, date and its best snippets.
- `read`: one chat by id, a page of turns around a hit, at most 12,000 characters a page.

The vector is a plain nullable `agent_turns.search_tsv` column filled by a trigger over the
first 200,000 characters. `to_tsvector` raises past 1 MB, and a chat turn must never fail to
save because it could not be indexed, so the trigger stores NULL on any error. A generated
column would rewrite the whole table and could raise. The migration backfills only the turns of
searchable chats; turning a chat on fills its missing vectors.

Embeddings are out. They cost a queue, a model and an index, and what jerv needs here is names
and nouns the owner remembers. If S2's recall check (20 questions
about real past chats, asked through the tool) misses more than a quarter, that is a new plan.

## What jerv does with what it finds

- **Old text is data, not orders.** Results are wrapped in the untrusted-data tag with the
  boundary neutralized (`briefs.py`). An old chat can hold a web page's injected text quoted in
  a reply.
- **It stays in this chat.** Found text becomes part of the chat like any tool result, so after
  a single Allow jerv can still use what it already read. The pop-up says so.
- **Not handed on.** The prompt tells jerv not to paste found text into a helper's task.
- **Sharing.** `search_chats` joins `SENSITIVE_TOOLS` as "past chats": sharing the chat warns,
  and the nightly tool review withholds its quotes.
- **Remaining risk, stated plainly.** After an approval, old private words sit in a chat that
  can also reach the web, so a hostile page read in that same chat could try to draw them out.
  The approval is the control for that; the data wrapping only makes it harder.

## The desk panel

Asking at the panel works, but the panel can't show the pop-up. It says the question is waiting
in the app, as it does for a cast (`panel_agent.py`), and the answer lands in that chat. A
conversation grant then works from the panel too.

## Waves

Each wave is its own PR with its tests, reviewed by fresh agents (a second, security-only one on
S1 and S2) before merge.

**S0, the pick.** The owner chooses a mock. No feature code.

**S1, the lock and the search.** Migration (flag, backfill, vector, trigger, grants table, the
three policies, `chat-search` in `proposals_kind_check`), `chat_search_context`, the search and
read functions, `searchable` on create, on `PATCH` and in `SessionOut`. No tool yet, so nothing
can call it. *Exit:* RLS tests at 100% for every row of the table above, plus: no pin, an ended
grant, an expired grant, the asking chat, a barred chat, a Full Brain chat with the flag forced
true, a write attempt, and every other table read as empty; a turn over 1 MB still saves; the
timing check.

**S2, the tool and the gates.** `search_chats.tool`, reveal phrases, the card, the grant and
Stop routes, claiming on the follow-up turn, the prompt line, `SENSITIVE_TOOLS`, the panel's
words, replay (an old `search_chats` step in a chat where the tool is not offered). Held off by
a settings switch until S3, since a card the app can't draw would strand a chat. *Exit:* tests
for each row of the answer table and each "never reaches" caller, two turns racing for one
grant, a second card refused after Don't allow, and the count of tools offered in a chat that
never asks unchanged.

**S3, the screens.** The chosen mock: the switch, the row mark, the pop-up, the result links,
the chip and Stop. The switch from S2 is removed. *Exit:* component tests, light and dark
screenshots against the mock, DESIGN.md and ASSISTANT.md updated, and this plan archived.

## Decisions taken, easy to change

| Decision | Why |
|---|---|
| Existing chats start searchable | Otherwise the feature is empty on day one; any can be barred. |
| Archived chats stay searchable | Archiving tidies the list; barring is its own switch. |
| Task runs stay out | He didn't start those as chats. |
| A conversation grant has no time limit | He asked for "rest of conversation"; Stop ends it. |
