# Jerv asks another chat — one chat sends a past chat a message, and the reply comes back

> **Status:** Shipped 2026-12-22 · **Last verified:** 2026-12-22 · **Waves:** X1✅ X2✅ X3✅ X4✅ X5a✅ X5b✅ · **Superseded-by:** —

The owner asked on 2026-12-21, right after past-chat search found the chat that made the Dec 20
Starship launch card: "can you ask that chat to build me a new card for the launch? And then it
sends that agent a message. And then we can have cross agent communication. It would show up in
the sub agent tab, but instead of sub agent, it's under a 'other chat' group or something?"
Mocks: `../mocks/cross-chat/`. The owner then decided:

- **Panel option A.** An "Other chats" group in the Sub agents tab, beside the sub agents.
- **Every send needs an OK**, with the same two choices past-chat search offers: *Allow once*
  (this message only; the next one asks again) or *Allow for rest of chat* (later messages to
  that chat go out without asking, until Stop).
- **One hop.** The chat that is asked can answer, and ask a question back, but it cannot message a
  third chat.
- **A busy chat reads the message at its next tool step**, "the same way when I send a message
  while it's working" (`agent/owner_notes.py`). If no tool step comes before its reply ends, the
  message starts the chat's next turn.
- **Artifacts pass as links, each read-only or editable** (2026-12-21): "a symbolic link. But
  maybe when an agent sends that link, it can send it as read or as editable. I can see
  sometimes where an agent wants to pass information but not provide an editable artifact" (§5a).

Paths below are relative to `docs/`; code paths are relative to `backend/src/jbrain/`.

## 1. Why a message and not a search

`search_chats` (`archive/CHAT_SEARCH_PLAN.md`) reads a past chat's words. It cannot use that
chat's *context*: the files it made, the choices behind them, the prompt cache that already holds
it. Asking the Dec 20 chat for a new card gets a card in the same layout from the chat that knows
the layout, at the cost of its cached prefix and nothing more. A search followed by a rebuild in
the asking chat pays to re-learn all of it.

## 2. What the owner sees

1. He asks in his own words: "ask that chat to …", "tell the launch card chat …", "send that
   chat …". Jerv drafts the message and shows it on an approval card in the chat: the target
   chat as a link, the exact text (editable), *It can read this message, not the rest of this
   chat*, any artifacts going with it as thumbnails, each marked **Read only** or **Can edit**
   as jerv set it in the call (the owner can flip it or drop one, but only has to approve), and **Allow once**, **Allow for rest of chat**,
   **Cancel**.
2. Sent, the card becomes a live card: the other chat's steps as they happen, **Open that chat**,
   **Show message**. This chat stays free to talk to.
3. The reply comes back as its own card (what the other chat said and made, with **Open card**
   and **Open that chat**), and jerv sums it up in a short server-started turn.
4. In the other chat, the request is a violet **From another chat** bubble naming the sending
   chat and how it was sent: *you OK'd it* after a card, or *sent under your standing OK, not
   reviewed* under a grant (§4). It is never shown as the owner's message.
5. If the other chat asks a question back, it shows in the *asking* chat as a question card, and
   the owner answers there.
6. Both chats list the exchange in the Sub agents tab's **Other chats** group: ↗ chats this one
   asked, ↙ chats that asked this one, each with its state and a tap to the message.

## 3. Which chats can be messaged

The same eligibility as search, both ways, so nothing crosses a firewall:

- Both chats are jerv root chats (`agent = 'jerv'`, `depth = 0`, no parent), with an `origin` of `pwa`,
  `panel` or `task` (a scheduled task's chat, since migration 0347), scopes within `{general}` and no subject (`session.search_eligible`).
- Both chats are `searchable` (*Future chats can search this one*). A chat the owner barred from
  search is barred from messages too, either way: a chat once scoped past `general` is closed to
  search for good, so what it read must not be written into a chat search can find (review of
  X1, 2026-12-22).
- Neither chat has a live public link. A link shows every later turn, so the message or the reply
  would be published. Checked at the ask, the answer and the delivery, under the session row lock
  `chat_shares.mint_share` already takes; minting a link while a message is in flight is refused
  the way it is while a search runs. **After** a relay, both chats carry the other's words, so
  `relay` and `relay_reply` turns count in `chat_shares.sensitivity_reasons` (as `search_chats`
  does through `SENSITIVE_TOOLS`) and a later link warns or refuses the same way; a share
  visitor's context never opens an artifact the shelf only references from another chat.
- Not itself, and not a chat that is in a relay as the asked side (one hop, §6).

**The database enforces it, not Python alone** (non-negotiable 3), the way search does
(`chat_search_ask_check` and the `chat_search` context, migration `0337_chat_search`):

- A `chat_relay_check` trigger (`SECURITY DEFINER`, since it reads `agent_sessions`) refuses a
  `chat_relays` row whose two chats fail the rule. A policy would recurse; a trigger does not.
- The rule is checked again **at delivery and when the reply is stored**, under the same session
  row locks, so a chat re-scoped past `general`, made unsearchable or given a link while a
  message is in flight fails the relay (`failed`, the card says why) instead of carrying
  anything across.
- Delivery and the reply are written under a pinned `chat_relay` context (non-owner, empty
  scopes, `principal_id` the relay's id). Its SELECT policies, and WITH CHECK policies on the
  turn inserts, admit only the two chats of its relay, only while they pass the rule, and only
  while the relay is live: approved (`answer IN ('once', 'chat')`) or an `ask_back` whose parent
  is live (§6), and in `sent`, `read` or `replying`. Pinning a declined, lapsed, taken-back,
  failed or `replied` relay admits nothing, and a bug in the route can't read or write a third
  chat. The row turns `replied` in the same transaction as, and after, the `relay_reply` insert
  into the asking chat, so that last write is still admitted.
- Both tables get a restrictive jmolt deny, as `chat_search_asks` does, since jmolt runs as the
  owner and must never answer a draft or hold a grant.

A wider rule (a health chat asking a health chat) is a later decision; widening it is a change
to the rule, its trigger and their tests, not to the routes.

## 4. The gates

⟲ Since 2026-12-22 `message_chat` is offered on every jerv turn, and the turn's pass alone gates it
(a turn started by a relay has none, so there it refuses). Any message the owner sends, or his
Allow for a past-chat search, lets jerv draft a message, always on its card; the pattern below
only decides whether a standing OK may skip the card.

**Gate 1, the owner's words in this message.** As with search, the `/chat` route alone decides
that a turn may draft a message, from the text the owner sent: a pattern for "ask / tell /
message / send … that chat / the other chat / the <title> chat", with a table test of matches and
near-misses. The route hands the tool a `ToolContext.chat_message` pass; the field defaults to
none, so every other loop fails closed. `message_chat` is an on-request tool
(`toolregistry.ON_REQUEST`), revealed only by a turn holding a pass, so a chat that never asks
pays no context for it.

**Gate 2, the approval card.** With the pass, `message_chat(to, text)` records the draft, returns
the card as its view and ends the turn (`ToolOutput.halt` with `AWAITING_OWNER`, as
`search_chats` does, with the same "collect your helpers first" rule). Jerv never sends on its own
idea: one prompt line has it offer ("I could ask that chat") and wait for the owner to say so.

| Answer | What it permits |
|---|---|
| **Allow once** | This one message, as shown or as the owner edited it, delivered by one claimed run within 10 minutes (search's `CLAIM_WITHIN`); unclaimed, it lapses. The next message asks again. |
| **Allow for rest of chat** | This message, and later ones from this chat **to that same chat**, sent without a card, until Stop. |
| **Cancel** | Nothing. Jerv carries on without it. |

A grant is per pair (this chat → that chat), so allowing the launch-card chat does not let jerv
message any other chat unasked. Stop is on the receipt and in the Chat tab beside the search
grant. Every grant from or to a chat ends when that chat gets a public link (`mint_share`
already ends search grants there, `chat_shares.end_grants`), is made unsearchable, is re-scoped
past `general` or is given a subject. An ended grant never comes back; the owner allows again.

A message sent under a grant had no card, so the owner never read it. Its bubble in the other
chat says **sent under your standing OK, not reviewed** instead of *you OK'd it*, and the asking
chat shows its text on the receipt. That matters because jerv may write it after reading a web
page or mail; the other chat still runs with its own approvals, and both sides are general-scope.

**A relayed word never earns a send.** The moment a turn reads a relay note or a reply at a tool
step (§5), its `chat_message` pass is gone for the rest of the run, even under a grant, so text
from another chat can't make jerv send anything. And a turn sends at most 2 messages in all.

**Where no pass is ever given:** plan steps, reminders, scheduled tasks, helpers and builders,
debug-console turns, any card's outcome turn, and every turn the relay itself starts (§5, §6).

## 5. Delivery

**Tables** (owner-only RLS, `session_id`s cascade; each gets its isolation test):

- `app.chat_relays`: `id`, `from_session_id`, `to_session_id`, `words` (as approved), `asked_at`,
  `answer` (null | `once` | `chat` | `no`), `answered_at`, `sent_by` (`card` | `grant` |
  `ask_back`, which picks the bubble's label), `claimed_run_id` (the one run that delivers an
  Allow once; a claim older than 10 minutes is refused and the row goes `lapsed`), `state`
  (`waiting` → `sent` → `read` → `replying` → `replied`, or `lapsed` | `failed` | `taken_back`),
  `read_run_id`, `reply_run_id`, `reply_text`, and `parent_relay_id` for a question back (§6).
- `app.chat_relay_grants`: `from_session_id`, `to_session_id`, `granted_at`, `ended_at`; one live
  row per pair (partial unique index).

`POST /api/chat-relays/{id}/answer` is the only writer of an answer (one transaction, row locked,
409 on a replaced or already-answered draft, the same answer twice is a success). `GET` gives the
cards their state after a reload or on another device.

**Into the other chat.** On an answer that sends:

- **It is idle:** the server starts a turn there, a fourth server-composed shape beside
  `proposal_outcome`, `deferred_outcome` and `chat_search_ask` (`ChatRequest.chat_relay`, added everywhere the other three are read: `owner_authored`
(`api/agent.py`) and the outcome branches that skip the plan reset and compose the model's
text):
  `owner_authored` false, the text written by the server from the stored row, and stored as a
  `relay` turn the app renders as the violet bubble. It runs headless through the live-turn
  broker (`agent/live_turn.py`), as a plan continuation does, so opening the chat attaches to it.
- **It is mid-reply:** the message joins that turn's inbox and rides in on its next tool result,
  like a message the owner sends mid-reply. But it is **not** the owner's voice, so it cannot use
  `OwnerInbox` and its `MARKER`: it rides in under its own header, framed as information from
  another chat, the way helper news is (`loop._helper_inbox_note`), and `defang_owner_marker`
  runs over it. The row goes `read` with the run that took it. If the turn ends with it unread,
  the settle path (beside `maybe_schedule_continuation`) starts the idle-case turn instead. It is
  never delivered twice.

The other chat runs with its own scopes, tools and approvals. Anything there that needs the owner
(a plan, a send, a purchase) halts to the owner in that chat as usual, and the asking chat's live
card says "waiting on you in that chat", with a link.

**Back to the asking chat.** When the reading turn ends, its final text and the artifacts it made
are stored on the row (`replied`), and the asking chat gets a server-started `relay_reply` turn,
delivered the same two ways (idle: a new turn; busy: at its next tool step). Jerv sums it up
there. The reply is the other chat's words, never the owner's, on both paths: it carries the same
non-owner header, `defang_owner_marker` runs over it (it may quote a web page), and replay renders
stored `relay` and `relay_reply` turns as information, never as `user` rows in the owner's
voice. What the reading turn made rides back as links (§5a). A reading
turn that fails or says nothing marks the row `failed`, and the card says so with **Open that
chat**.

**Take back** is offered while the row is `sent` and not yet `read`.

## 5a. Passing artifacts

An artifact never moves or copies between chats. It stays on the shelf of the chat that made
it, with its provenance, and the other chat gets a **link**: a grant by artifact key, in the
shape of the builder plan's `handover` (`archive/BUILDER_AGENTS_PLAN.md` §4.3), consulted by every
by-id resolver and never parsed out of the message's text.

- **Going out:** `message_chat(to, text, items=[{key, mode, why}])`. Jerv picks the files and
  sets each one's mode in the call, with a few words on why (*the card needs editing; the photo
  is only a reference*), so the card arrives filled in and the owner only taps Allow (owner,
  2026-12-21: "all I have to do is approve"). Flipping a mode or dropping a file on the card is
  there but never needed. The prompt tells jerv to pick Read only unless the other chat has to
  change the file itself. The card shows each item, so the owner approves the files with the
  words, and only items on the approved row cross. Only
  the sending chat's own items can go (made there, by jerv or by one of its own builders, or
  uploaded there), never one it was itself lent, so an item takes one hop like a message does.
  For the same reason a lent item can't be handed to the receiving chat's own helpers or
  builders (`handover`, `desk_share`); they work from what jerv there makes of it. Under a grant (no card), items may go only
  as **Read only**, and the receipt lists them. An **upload** of the owner's always needs a card:
  a send under a grant that lists one stops for the card like a first send does.
- **Coming back:** what the reading turn made (it or its builders) is linked back to the asking
  chat as **Can edit** (it was made for that chat), or Read only for a kind that doesn't keep
  versions yet. The other chat may also hand back an earlier artifact it made
  itself with `reply_items=[key]`, Read only, listed on the reply card; never an upload and never
  an item it was lent.
- **Read only:** the chat can view it, quote it and build from it. Anything it makes from it is
  a new artifact of its own, as a builder's version of a library song is; the original never
  changes.
- **Can edit:** the chat may also write a new version of the original, and the maker's shelf
  shows it as *edited by <chat>*. An edit never destroys: today a canvas scene is overwritten in
  place (`tool_artifacts.remember`, and its ops include `delete` and `clear`) and a newer
  `write_document` replaces the older, so X5 first keeps the prior version for each kind it
  offers. Until a kind keeps versions, it can only go Read only, and the card says so.
- **What a link governs.** Library items (images, music, videos) already resolve by id for any
  of the owner's root jerv chats (`get_by_prefix`, owner-only RLS); the builder plan narrows
  that for children only (§4.3), and this plan does not change it for root chats. A link is what
  makes a **chat-scoped** item (a canvas page, a document, a saved file, an upload) readable from
  another chat, and it is the only way any item becomes editable from another chat.
- **Unlink.** Stop ends a grant's future sends; it does not take back what was lent. Each linked
  tile, and the relay's row in Other chats, has **Unlink**, which ends that link for good. A link
  whose chats fail §3 (a link minted, a re-scope) is not ended but stops resolving at once, by the
  per-read check below, and resolves again only if both chats pass again, the same rule as the
  message itself.
- **On the shelf:** a linked item shows on the receiving chat's shelf with a ↙ *from <chat>*
  tag and its mode, and a tap opens the original. Deleting the maker chat, or the original,
  leaves a "no longer available" tile, never a dangling read.
- **Tables:** `app.chat_relay_items` (`relay_id`, `artifact_key`, `direction` out | back,
  `mode` read | edit), owner-only RLS with its isolation test and the jmolt deny. Every by-id
  resolver admits a key from another chat only through a row here whose relay was approved and
  whose two chats still pass §3, re-checked at each read, so a chat moved out of `general`
  stops resolving what it was lent. A share visitor's context never resolves a linked item.

## 6. One hop, and questions back

- A turn started by, or holding, a relay gets no `message_chat` pass (⟲ §4), and
  `chat_relays` refuses a row whose `from_session_id` is the asked side of a live relay (a
  trigger, since a policy that reads relays from relays would recurse). The same trigger refuses
  a new relay from B to A while A → B is live, so two chats can't ping-pong. Its one exception,
  enforced in the same trigger, is an `ask_back` row: `parent_relay_id` set, the parent live,
  `to_session_id` equal to the parent's `from_session_id`, and fewer than 3 for that parent, so
  `parent_relay_id` can never reach a third chat.
- The asked chat may ask a question back with `ask_back(question, options)`: a row with
  `parent_relay_id`, shown in the **asking** chat as a question card, answered by the owner there,
  and delivered back the same way as §5. At most 3 per relay. Answering it is the owner's word,
  so it needs no second approval. `ask_back` halts B's reading turn (`AWAITING_OWNER`) and the
  parent stays `read`, so it is still live while the question waits; the owner's answer starts
  B's next turn on the same relay, and only the turn that ends without asking writes the reply
  and moves the parent to `replying`.

## 7. The panel and the inline link

- **Other chats** in the Sub agents tab (option A): `GET /api/sessions/{id}/relays` returns both
  directions, newest first, with state and step progress. Built on the tabbed panel the "Build
  tabbed artifacts and chat settings" work is landing; X3 waits for it.
- **The inline past-chat link** (being built with past-chat search's results) gains **Ask this
  chat** on its card and its long-press. It does not send: it puts "Ask *<chat>* to " into the
  composer, so the owner's own words are still what opens Gate 1.
- **Debug API** (`runbooks/DEBUG_ACCESS.md`): read-only `GET /api/debug/chat-relays` with rows and
  states, so a stuck relay can be diagnosed with no terminal.

## 8. Waves

| Wave | What lands |
|---|---|
| **X1** | Tables, RLS and isolation tests; the eligibility rule; Gate 1's pattern; `message_chat`; the approval card and answer route; delivery to an **idle** chat as a `relay` turn, with the violet bubble. A busy target waits: the message stays `sent` and starts its turn once that chat's reply ends. Take back while it waits. Built: see "X1 as built" below. |
| **X2** | Delivery at the next tool step for a busy chat; the settle fallback; the reply back as a `relay_reply` turn; the live card's steps; Take back. Built: see "X2 as built" below. |
| **X3** | The **Other chats** group on both sides, **Ask this chat** on the inline link, the debug route. Built: see "X3 as built" below. |
| **X4** | `ask_back` questions and the one-hop trigger's full test matrix. Built: see "X4 as built" below. |
| **X5a** | Linked artifacts (§5a), **Read only**: `chat_relay_items`, `message_chat`'s `items`, the card's list (drop one before Allow), the other chat's brief and its by-id file reads, what the reading turn made linked back with the reply, and the ↙ **Linked from other chats** shelf with Unlink. Built: see "X5a as built" below. |
| **X5b** | **Can edit**, for documents: the mode in the call and the toggle on the card, `edit_linked`, the new version landing in the chat that holds it, *edited by <chat>*, and Can edit for a document that comes back. Built: see "X5b as built" below. |

### X1 as built (2026-12-22)

Where X1 differs from the design above, the code is the record and these are the reasons:

- **Files.** Migration `0342_chat_relays`; `agent/chat_relays.py` (the store), `agent/chat_message_pass.py`
  (Gate 1), `agent/chatrelaytools.py` and `tools/message_chat.tool`, `agent/relay_turns.py` (the
  runner), `api/chat_relays.py`, and `frontend/src/agent/ChatMessage.tsx` (card and bubble).
- **The rule lives in a trigger, re-run at every step.** `app.chat_relay_pair_ok` is the
  eligibility rule of §3. A `BEFORE INSERT OR UPDATE` trigger runs it whenever a row is
  `waiting`, `sent` or `read`, so a chat that gained a public link, a scope or a subject, or was
  closed to search after the draft, fails at the answer and again at delivery (the row goes
  `failed`). The triggers run as the invoker, not `SECURITY DEFINER`: every caller is the owner on
  an RLS-scoped session, which can already read both chats. The same trigger holds the hop rule:
  a chat that was asked something, or that the target already asked, cannot ask.
- **The database holds the card-or-grant rule too.** A row is born `waiting`, or `sent` by
  `grant` with the pair's grant live (read `FOR SHARE`, so a Stop committing at the same moment
  wins); only a card answer moves `waiting` to `sent`, and the hop rule runs again then. A change
  to a chat (scope, subject, search, agent, origin) that fails the rule ends its grants in the
  same write, so a grant can't wait out a re-scope and come back.
- **No claim window.** Answering moves the row to `sent` in the same transaction; the delivery
  runner claims it (`sent` → `read`, naming the run its turn opens) once, so nothing lapses. A
  message waiting on a busy chat waits as long as the chat stays busy. A turn cut off by a
  shutdown settles its message `failed`, and each tick fails any message whose run is no longer
  running (a crash), so none reads Working, or bars a link, for good.
- **Delivery is a runner, not a `ChatRequest` shape.** `RelayRunner` ticks every 5 s, like the
  reminder runner (`agent/reminder_turns.py`): one message per chat at a time, none while that
  chat has a live turn or jerv's night hold is on, under the same global cap. Its turn reads a
  brief of the chat's recent turns plus the message, framed as a system event from another chat
  (`FEED_TAG source="another-chat"`, `defang_owner_marker` over it), and never holds a pass, so it
  cannot send on. It is stored with a `relay` marker the app draws as the violet bubble.
- **No reply back yet.** The asking chat's card follows the row
  (`Waiting for it`, `Working`, `Replied`, `Didn't get through`) and links to the other chat; the
  reply turn back is X2. A grant send still needs the turn's pass, a spoken request always gets
  the card, and a turn sends at most 2.
- **Public links.** A chat cannot get a public link while it has a message on its way
  (`chat_shares.mint_share` refuses with the past-chats 409), and minting one ends every grant
  from or to it. "Another chat" is among what a share would show for a chat that holds a
  message from another (read off its own turns, so it outlives the sending chat) and for one whose
  `message_chat` card names another.

### X2 as built (2026-12-22)

- **Files.** Migration `0344_chat_relay_replies` (the reply columns and a trigger that names
  every move), `agent/relay_notes.py` (the shape a live turn reads), `RelayInbox` and the reply
  turn in `agent/relay_turns.py`, and the `relay_take` hook on `AgentLoop.run_stream`.
- **Mid-reply.** The owner's `/chat` turn in a jerv root chat gets a `relay_take`. At each tool
  round that another round follows (the owner-note rule), it claims what came in for this chat
  (a message sent to it, or the reply to one it sent; at most three a step) for its own run, and
  the notes ride the newest result as data under their own header (`FEED_TAG
  source="another-chat"` or `"another-chat-reply"`, defanged), never the owner's marker. The
  step keeps them on `owner_notes` with a `relay` field, so the app draws them as the other
  chat's bubble where they were read. Once a turn has read one, its `chat_message` pass is
  closed for the rest of the turn (`READ_ONE`). Plan steps, reminders and relay turns get no
  `relay_take`; a message for a chat busy with one of those waits for it to end.
- **The settle fallback is the runner.** Nothing is pushed at a turn's end: a message left `sent`
  is started by the next tick once the chat is free, and a claimed message whose run has ended
  is closed by `ChatRelays.finish` on the next tick, however that run ran. The run's last
  assistant text is the reply (`reply_state = 'due'`); a run that errored or said nothing fails
  the message; a claim whose run never opened goes back to `sent` (it is read again, not lost).
- **The reply back** is the same two ways: a `relay_reply` turn in the asking chat when it is
  idle (framed as the other chat's answer, unreviewed, data), or at the asking chat's next tool
  step when it is busy. The reply is checked against the rule again when it is read.
- **The trigger names every move** (Low 2 of the X1 review): `waiting → replaced | declined |
  sent (card)`, `sent → read | taken_back | failed`, `read → sent | done | failed`, a reply
  `due → read → done`, and a message never changes its two chats.
- **The card** follows the other chat's tool steps (`GET /api/chat-relays/{id}` reads them off
  the reading run's `run_steps`), then shows its reply and whether the reply has come back.
- **Gate 1** also opens on "let the other chat know", "get that chat to" and "have the chat
  from yesterday" (Low 1).
- **From the X2 review.** Tool output can't write a relay note's header or its feed source
  (`relay_notes.defang_relay_header`, beside the owner-marker defang), and neither can a reply.
  A reply is kept only while the two chats pass the rule, and a refused one is off the card. A
  stranded claim the rule now refuses fails rather than stalling every chat's tick, and one
  claim that breaks mid-step can't hide another already claimed. A reply on its way, a
  `relay_reply` turn and a message read mid-reply all hold or warn a public link like a
  message does, and the trigger's hop rule counts a reply being read.
- **Accepted for now.** When the owner's own turn reads a message mid-reply, its final answer
  (to him, in that chat) is the reply, since both chats already pass the general-and-searchable
  rule; X3's reply tool can narrow it. A turn that sent first under a standing OK may still read
  a message later in the same turn (one hop holds per message, not per turn).

### X3 as built (2026-12-22)

- **Other chats** is a group in the Sub agents tab (option A), below the sub agents, with the
  tab's count including it. It reads `GET /api/chat-relays?chat=<id>` (every message the chat
  sent or was sent, newest first, a replaced card left out) when the panel opens, when a turn
  starts or ends, and every 5 s while one is on its way: ↗ for a chat this one asked, ↙ for one that asked it, the words, the day and the state
  (Needs your OK, Sent, Working, Answered, Failed…). A tap opens that chat. The plan's
  `/api/sessions/{id}/relays` became a query on the relays route, so every relay read stays in
  one owner-only router.
- **Ask this chat** is on the inline chat link's long-press (or right-click) menu, beside Open,
  and as a button beside each chat on a results card. Neither sends: each puts `Ask that chat
  ("<title>") to ` in the composer (`openChat.askThisChat`), which Gate 1's pattern matches
  whatever the title's length, so the owner's own words are still what lets jerv draft it. It
  is never offered for the chat that is open.
- **The debug route** is `GET /api/debug/chat-relays[?state=&limit=]` (`api/debug_chat_relays.py`,
  `runbooks/DEBUG_ACCESS.md`): every chat's messages with their states and runs, words and
  reply clipped.

### X4 as built (2026-12-22)

Where X4 differs from §6, the code is the record and these are the reasons:

- **Files.** Migration `0347_chat_relay_questions` (the table, its RLS and jmolt deny, a trigger),
  `agent/relay_questions.py` (the store), `ask_back` in `agent/chatrelaytools.py` and
  `tools/ask_back.tool`, the runner's half in `agent/relay_turns.py`, and the question card
  (`QuestionCard` in `frontend/src/agent/ChatMessage.tsx`).
- **A question is its own row, not a message.** §6 had it as a `chat_relays` row with
  `parent_relay_id`, which needed an exception in the hop rule. A row in
  `chat_relay_questions` under its message can't reach a third chat by construction and leaves
  the hop rule as it was. The trigger holds the rest: a question is asked only by the run
  reading its message (`asked_run_id` equals the message's `read_run_id`, while it is `read`),
  one open at a time and 3 per message; it moves `waiting` → `answered` (his words, or `passed`)
  → `delivered`, or `failed`; nothing about it changes after it is asked but its answer, once.
  Asking, showing, answering and delivery each need both chats to pass the rule then. No
  question is deleted (the app's role has no DELETE on the table): one goes only with its
  message, so none can be removed to let a message close or to ask a fourth.
- **Only the runner's own reading turn may ask.** It gets an `AskBackPass` (the message and its
  run); no other loop makes one, so a message the owner's live turn picks up at a step can't halt
  his work there, and a reply turn can't ask. The tool ends the turn (`AWAITING_OWNER`).
- **The message stays read.** `finish` leaves a message with an open question alone while the two
  chats pass, so no reply goes back from the turn that asked. When they stop passing it closes,
  failed, and each tick fails what is left of its questions. A question he leaves for 2 days
  (`WAIT_DAYS`) goes on without him, as his pass would, so the asked chat isn't held from
  messaging, and neither chat from a public link, for good.
- **Where he answers.** The next tick puts the question in the chat that sent the message, once
  that chat is free, as a turn of its own (`continuation.relay_question`) whose stored text is a
  fixed line in jerv's voice, never the asked chat's words, so they reach its model only as the
  card's data. Like a reply turn (X2), it becomes the chat's last turn, so a card of jerv's still
  waiting there (an `ask_owner` question, a plan to approve) can no longer be answered there. The
  message's own card there shows it too, with *Asks you something*; the asked chat's `ask_back`
  step shows the same card. He taps a choice, writes his own, or **Go on without**
  (`POST /api/chat-relays/{id}/questions/{qid}/answer`). Either chat can take the answer; both
  are his.
- **His answer starts the asked chat's next turn on the same message**: the claim names the new
  run on the message and delivers the question in one write, under the message's row lock, so
  two claims can't both deliver it. Its brief carries every question and answer so far, as data,
  and its bubble says what he answered. A turn that ends without asking writes the reply as
  before; a run that never opened hands the message back to be read again, answers included,
  and only by the runner: a live turn of that chat leaves a message he answered questions on.
- **Shares.** A question shown in a chat counts as another chat's words for a public link, as the
  message and its reply do, and a shared chat's JSON carries neither the question nor his answer
  (`api/chat_share.py`), as its screen says.

### X5a as built (2026-12-22)

- **Files.** Migration `0346_chat_relay_items` (the table, its RLS and jmolt deny, a trigger and
  `app.chat_relay_link_ok`), `agent/relay_items.py` (the shelf check, a lent document's words,
  what a run made), the item methods on `ChatRelays`, `message_chat` v2.
- **Only the sender's own shelf lends.** `items` are matched against the sending chat's shelf
  (its things and its crew's, as the panel shows them): images, tracks, recordings, made videos,
  documents, reports and files. A plan, a crop set or a video's analysis stays. At most 6. A key
  not on the shelf is left out and the call says so. So is a helper's document or file (it lives
  in the helper's session, which the other chat's readers don't reach; a helper's image goes). The
  trigger refuses an item the chat was itself lent (one hop for things too), and the call leaves
  such an item out with a note rather than sink the message. A document or report is keyed by its
  title, not an id, and its words are only ever read from the chat that holds it, so a chat's own
  document under a title it was also lent (its revision, say) is its own to lend or send back.
- **What the owner approved never changes.** The trigger lets an item join only a card still
  waiting, or the very write that sends a message under a grant; one coming back joins only while
  the message is read, before its reply is in. After that the only change is Unlink, once, and
  nothing on an answered card is deleted.
- **Read only, everywhere.** `mode: edit` is accepted in the call but goes read only, and the
  call tells jerv; the database refuses `edit` from any writer (X5b lifts it for a document). The owner's upload
  always shows the card, even under Allow for rest of chat. The card lists each item, Read only,
  with ✕ to take one off before Allow (`answer`'s `drop`, in the same write as the OK).
- **A link is consulted, never parsed from words.** `app.chat_relay_link_ok(chat, key)` admits a
  key only through a live row: going out once the message is sent, coming back once the reply is
  in, not unlinked, and both chats passing the rule now. Every by-id read of another chat's
  upload or saved file asks it (`chat_images.resolve_source`, which every picture tool uses, and
  `run_python`'s `artifacts`), at each read; a crew member's read never takes a lent file. Library
  images, tracks and videos already resolve for any root chat and are unchanged.
- **The other chat reads them** as a list in its brief or mid-turn note, data like the message:
  each item's title and kind, an id-keyed item's key (a document's key is its title, so it never
  shows raw), and a lent document's or report's words as the maker chat holds them now (8000
  characters each, 16000 for the whole brief). Those words are a copy in the reading turn, as
  the message's words are: ending the link later stops the file, not what was already read.
- **Coming back**, what the runner's own reading run made (never an upload) is linked to the
  asking chat before the message closes, so no turn reads the reply without its links, and its
  reply brief lists it the same way. A message the owner's own live turn picked up mid-turn
  sends nothing back: that run holds the owner's work too. The card shows both lists.
- **On the shelf**, the receiving chat's Artifacts tab has **Linked from other chats**
  (`GET /api/chat-relays/linked?chat=`): each with ↙ and its maker chat, Read only, a tap opening
  that chat, **Unlink** (`POST /api/chat-relays/items/{id}/unlink`, for good, ending every live
  link of that thing from that chat into this one), one tile however many messages lent it, and *no longer
  available* while the two chats fail the rule.

Each wave is a PR with its tests (real Postgres, LLM faked), the security paths (both gates, the
eligibility rule, public-link refusal, the hop rule, the voice of the delivered note) at 100%.

### X5b as built (2026-12-22)

- **Documents only.** A `write_document` document already keeps every version: each write is its
  own step in its chat, and the shelf shows the newest under its title. So an edit from another
  chat is one more version there, never an overwrite, and no new store was needed. A canvas page
  isn't linkable at all yet, and a report, an image, a track, a video and a file stay Read only:
  none keeps its earlier versions, so the database refuses `edit` for anything but a `doc:` key
  (migration `0350_chat_item_edits`).
- **Going out**, jerv sets `mode: edit` on a document in `message_chat` (v3), and the owner can flip
  it on the card before Allow (`answer`'s `modes`, in the same write as his OK). Can edit always
  shows the card, like an upload: under a grant the database refuses an edit link. **Coming back**,
  a document the reading run made goes Can edit, as it was made for the chat that asked, but only
  on a message the owner OK'd on its card; under a grant it comes back Read only, so no chain of
  grants ends in a write.
- **The edit.** `edit_linked(title, markdown, note)` (on request: offered on the owner's own turn in
  a chat that holds a live Can edit link, and on a relay turn only when that very message or reply
  lent a document to edit, so a turn reading one chat's words is never offered a write into a
  third) writes `app.chat_item_edits`, which the database admits only through a live
  Can edit link from the chat that holds the document to the one writing, at most 5 waiting for one
  chat. The editing chat shows the new version as a document card naming where it lives, kept off
  its own shelf.
- **Where it lands.** The runner places it once the chat that holds the document is free, as a turn
  of its own (`continuation.relay_edit`) with a `write_document` step under the same title, in the
  one write that marks it placed, which the database refuses unless the link is still live (an
  Unlink, or either chat leaving the rule, fails it instead). The violet bubble names the chat that
  wrote it, the card says *edited by <chat>*, and the version before stays in the chat above.
- **Its words never reach the holding chat's model.** The turn's text and its step's replayed result
  are fixed lines; the new text is the card's data only. So that chat's jerv is told to ask the
  owner what changed before revising the document again, or it would write over the edit from what
  it last wrote. A chat holding such a version counts as holding another chat's words for a public
  link, and a shared chat's JSON carries neither the version nor its note. Nor is it ever read on:
  while a document's newest version is another chat's, `relay_items.content` gives no words for it
  and `message_chat` leaves it out with a note, since lending it would be a second hop, until the
  holding chat writes it again itself.
- **Handing back what it already has (built 2026-12-22, after the owner asked a chat to "send
  you one reference image of the pigs"):** the plan's `reply_items=[key]` was never built, so
  only what the reading turn made could come back. It is now the `link_back` tool, offered only
  on a turn reading a message (with `ask_back`, at depth 0): it names keys off that chat's own
  shelf, up to the item cap, and they go back Read only with the reply. Never an upload, an item
  it was lent, or a document whose newest version is another chat's. An `img:` key that comes
  back is used in the asking chat by its id, as a reference picture. Under a grant (no card), the other chat's
  words can so pull back older read-only items with no owner OK, as `message_chat` can send them
  under a grant; what it hands back comes first within the cap, and anything over it is named as
  staying.
- **Not built:** telling the editing chat when an edit was refused as it landed (it shows only on
  the holding chat's side, by never arriving), and Can edit for kinds that don't keep versions.

## 9. Decisions taken, easy to change

- The other chat sees only the approved message, not a summary of the asking chat.
- Grants are per pair of chats, not "any chat from this one".
- Results stay on the shelf of the chat that made them, linked from the asker's (owner,
  2026-12-21: links, not copies).
- Going out, jerv sets each item's mode in the call, Read only when it names none; coming back, what was made for the asker is Can edit
  where its kind keeps versions (a document, as built).
- General-scope chats only, both sides, until the owner asks for more.
