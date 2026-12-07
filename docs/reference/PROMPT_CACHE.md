# The jerv prompt cache

> **Status:** Living · **Last verified:** 2026-12-06 — compaction suggests, then forces, at per-window levels

How the interactive agent's ~30k-token prefix is kept ready, what it costs when it is not,
and — the part that did not exist until 2026-09-18 — how to tell which of those is happening.

The design narrative and both post-mortems live in `backend/src/jbrain/llm/kv_prefix.py`'s
module docstring, which is the authority on WHY each rule is shaped the way it is. This doc
is the map: the three layers, the identity that ties them together, the operator surface, and
the numbers measured on the box.

## The problem

A jerv turn's prompt opens with a persona + tool-schema prefix that does not change between
turns. On this box that prefix is **30,546 tokens** (a 30,095-character persona and 45 tool
schemas). Processing it from cold is the single longest silence the box produces.

## Three layers, each covering the one below

| Layer | Holds the prefix in | Survives | Costs when it misses |
|---|---|---|---|
| llama.cpp slot + `--cache-reuse` | a server slot (RAM) | nothing — a restart or an eviction clears it | full prefill |
| `WarmKeeper` | the same slot, re-primed | a gateway restart, not an api restart | one prime |
| `KvPrefixStore` | a file under `/models/.kvslots/` | restarts, evictions, updates | one prefill, once |

`--cache-ram` is deliberately **0** (`llama_swap_config.py`): upstream's in-RAM prompt cache
would make an evicted slot cheap to recover, but it costs 16 GB of the pool this box has
frozen on three times. The disk store is the replacement, paid in disk instead of memory.

## Identity — the thing that makes a file reusable

A saved slot is only meaningful to a prompt that begins with the same tokens, so every file
is named by a fingerprint over the inputs that decide those tokens:

- the **launch line** (`-c`, `-np`, every server flag, the model path) — minus `--port`,
  which is only the model's index in the installed set
- the **system prompt** text
- the **tool schemas**, serialized in sorted order
- the **reasoning effort**, because the template renders it into the leading tokens

Anything that moves one of those is a different prefix and gets a different file. Two things
deliberately stay OUT: the GGUF's bytes and the rendered date. The date is handled at the
template layer instead — `deploy/chat-templates/gpt-oss-120b.jinja` moves harmony's
`Current date` to the *tail* of the developer block, so midnight does not invalidate the
prefix. That vendored template exists for that one reason and applies to gpt-oss only.

Known gaps, with reasons, in `../archive/PROMPT_CACHE_HARDENING_PLAN.md`: the chat template's
*content* and the llama-server build are not in the fingerprint, because neither is reachable
from a synchronous hash.

## Eligibility

Not every model can restore a slot. Plain attention models can. A **recurrent** model cannot
— the restore path clears the context checkpoints that are its only prefix-reuse mechanism —
and an **external-draft speculative** entry carries draft state no slot file captures. The
qwen3.8 MTP hybrids are admitted only when the owner's Fast-Qwen-loads patch setting is on,
because the patched engine supplies the checkpoint restore the stock server lacks.

**Flash-Next** (a hybrid, catalog `kv_restore_needs_patch`) is admitted because its image
builds the checkpoint-sidecar patch in (`deploy/patches/0001`, `PATCH_RESTORE_CHECKPOINT=1`
since F4) — and the store proves it on every save: the patched server writes a `.ckpt` sidecar
beside each slot file, so a save without one removes the file and takes the model out of the
disk layer until the next api start (`patch_absent` in the state read). A file without its
sidecar is never restored.

**The restore gate.** On Flash-Next nothing is restored — no role prefix, no conversation —
until `POST /api/debug/llm/slot-probe` has **passed** (next-token probabilities within tolerance, restore
effective, and the save's checkpoint sidecar present) against the server running now. The
probe writes its verdict as `restore-gate.json` beside the slot files, keyed by a fingerprint
of the launch line (minus `--port`) and the llama.cpp build from `/props`; a new image or launch
line reads as `awaiting_probe` until the probe runs again, and a failed probe keeps restores off.
Saves are not gated. The state read and Ops show `awaiting_probe | passed | failed`.

**The keeper runs the probe itself** (`llm/slot_probe.AutoGateProbe`, 2026-12-05). Every image
update moves the build, so every update put the gate back to `awaiting_probe` and turned the
whole disk layer off until someone ran the probe from a console; one update in 2026-12 did
exactly that, silently. Now the warm keeper's settled tick runs the same probe (29k synthetic
tokens, the size the hand-run probes used) when the gate awaits one for a readable build, no
slot is processing and the chat has been quiet 45 s — before that tick's restores, so a pass
lets it restore at once. It uses the two non-chat slots cheapest to lose (small prompts and
browse, 7 and 8 — never a chat slot or the GrowBot creature's). A pass is recorded exactly as
a hand-run pass is (`"auto": true` in `restore-gate.json`). A failure is NOT recorded — a
request landing in a probe slot mid-run fails it for reasons that say nothing about the build —
so the gate stays `awaiting_probe` and the keeper tries again 30 minutes later, three times per
build per api start; after that the hand-run probe decides. It also waits for the catalog's
own slot layout (an older server's "last two" would be a chat slot), holds the run's cells
through the pool guard on both probe slots (`gate_auto_probe_no_room` when they do not fit), gives up after 7
minutes, and records nothing if the server changed under it or a hand-run verdict landed meanwhile. Hand-run and automatic probes
never overlap (a second hand-run answers 409), and every run deletes `debug-slot-probe.bin` and
its sidecar afterwards: a request that landed in a probe slot mid-run would otherwise sit on
disk outside Postgres. The counters say which:
`gate_auto_probe_passed`, `gate_auto_probe_failed`, `gate_auto_probe_error`, `gate_auto_probe_no_room` (counted only) and `gate_auto_probe_unrecorded`.
The api writes that file, so each `.kvslots/<model>` folder must be the api's: the root
model sync re-owns the folders it creates (`deploy/local-models-sync.sh` `own_kvslots`, on every
sync), because a root-owned folder made a passing probe record nothing and left the gate shut.

## On Flash-Next: one prefix per role, and conversation files (F4)

Flash-Next serves eleven role-pinned slots over one shared KV pool
(`../plans/FLASH_NEXT_ENGINE_PLAN.md` §4a), so the store works per **role**:

- jerv's prime is saved from a chat slot and restored into the chat slots (the chat pair,
  below). The keeper also restores the
  same file into the **scheduled-task** slot (2) when it is empty — scheduled turns send jerv's
  persona, tools and effort, so it is their identity too. Ingest, research, browse and the pet
  are not primed: their stable prefixes are a few hundred tokens or do not exist. Any role's
  turn still restores into its own slot on demand if a file of its identity exists. The browse
  slot, 8, is the ninth and newest: its cache matters only within a run, where the sub-agent's
  strictly append-only prompt lets the end-of-prompt checkpoint cover each step
  (`../plans/BROWSER_AGENT_PLAN.md` B1). It was appended so slots 0-7 kept their ids — but NOT
  their saved files: `-np` is in the fingerprint and the restore gate's key, so going to nine
  slots orphaned every prefix and conversation file and put the gate back to awaiting the
  probe. Prefixes re-save on the next prime; restores resume once `POST /llm/slot-probe` passes.
- A restore goes into the role's own slot only while that slot is idle and **empty**, never
  over an occupied one — the chat pair's re-warm below is one exception, the scheduled slot
  (next bullet) the other — and only when the
  restored tokens fit the pool — judged by the router's
  pool guard under its own lock, with its pending calls, so a restore can never push the pool
  past its cells under a busy request (a full pool fails every busy request). The guard also
  charges what a restore put in a slot that never ran a request (`/slots` reports no size for
  one) until a request uses it or the guard erases it, and tells the store when it does.
- **The scheduled slot takes turns** (2026-12-05). Scheduled tasks as any agent, jerv's plan
  continuations and the daily briefing share slot 2, so a plan's first step usually found the
  previous task there, and the restore declined to overwrite it: the step re-read jerv's whole
  ~44k-token prompt. The store now remembers which identity last ran in (or was restored into)
  that slot, and a turn of a DIFFERENT identity that has a saved prefix erases the slot and
  restores its own (`restored_over_other`, ~2 s) — the turn would have overwritten the slot
  anyway. Only the router does this, for the request about to run (`for_turn`); never the
  keeper's tick, which would wipe a running task's cache between its tool rounds, never over the same identity (the engine's
  own cache serves that better), never over a slot this process cannot account for (after a
  restart). A turn of another identity there also retires the slot's restored-but-unused memo:
  it overwrote that restore, and the memo used to block the next plan step's restore.
  `kv_prefix.SHARED_IDENTITY_ROLES` names the roles this applies to; research is not one, since
  it overflows into the workshop slot.
- Memos and drift are per (model, role). A restored-but-unused slot is not restored again until
  a request uses it, the model reloads, or this process's pool guard erases it. (The worker's
  guard can erase it unseen; that role's next turn then pays one prefill and resets the memo.)
- Every save deletes the old `.ckpt` sidecar first, so a sidecar after the save proves the
  running build is patched; a patch-gated role prefix is re-saved once per api start for the
  same reason, even when its file exists.
- No save leaves the models volume with less than 20 GiB free, or less than twice the file
  about to be written (`save_skipped_low_disk`); saves and prunes run one at a time.

### The chat pair: the latest chat, and a warm prefix (2026-10-06)

jerv's chat has TWO slots, 0 and 9 (`KvPool.chat_pair`), because one was not enough: measured
on the box, every new chat re-prefilled the whole ~47k-token jerv prompt (~2 min, the owner's
"Reading your prompt 38%") — the hybrid reuses a cached prefix only from a context checkpoint,
a chat of eight or more model calls evicts the one at the persona boundary (eight checkpoints,
oldest first), and the store would not restore over the occupied slot. Now:

- **One slot holds the most recent conversation**, the other **only jerv's prefix, warm**. The
  router asks the store which slot a chat turn goes to (`pick_chat_role`) by its `chat_key`
  (the session id, in RAM only — every chat has one, Brain chats included): the slot holding
  that chat's live cache, else the warm one. A new chat, an older chat returning, or a request
  naming no chat never lands on the latest chat's slot.
- **Re-warm.** When a chat lands on the warm slot, the slot it left (the previous chat) is due:
  the store wakes the keeper, whose tick saves that slot's conversation first (when conversation
  files are on), then erases it through the pool guard and restores jerv's prefix file with its
  sidecar — only while the slot is idle, no request was just routed to it, the gate is open, the
  sidecar exists and the pool guard reserves the cells — and only once the chat has been quiet
  10 s, because the wake comes between the new chat's tool rounds, when `/slots` reads idle. A
  slot no restore can serve (no file, the gate not passed) is primed by the keeper instead,
  after 45 s of quiet, never while a chat slot is busy; the prime claims its slot, and the
  router drops it at dispatch if a chat took the slot meanwhile.
- **Another persona's new chat (the archivist, 2026-10-31).** The warm slot holds jerv's prefix,
  and the archivist's prompt differs from it at the first token, so every new archivist chat
  used to re-read its whole persona and Gmail tool set (roughly 8k tokens by character count; at
  the hybrid's measured prefill rate, most of a minute) — the "session start is never cached"
  the owner saw. Now the keeper primes each
  persona in `agent/priming.DISK_PRIMED_PERSONAS` once into the warm slot, saves it as a role
  prefix file (prompt and schemas only, no owner data — the same as jerv's), and hands the slot
  straight back for jerv's re-warm; it waits for ten minutes of chat quiet (the prime holds the
  warm slot for its whole prefill) and an idle pair, and tries each identity once per api start. A new archivist chat routed to the warm
  slot then restores its own prefix there before its request (`restored_on_switch`, ~2 s): the
  request would overwrite that slot anyway, and jerv's prefix comes back to the slot the
  previous chat leaves. Only a chat request does this — a background re-warm never replaces a
  warm prefix — and only when the store knows which prefix the warm slot holds. Personas whose
  system prompt carries per-chat text (the note persona, Minecraft_Dave) or whose tools follow
  the session's scopes (the curator) are not on the list.
- **Never erased:** the latest chat, the warm prefix (save the case above), a slot whose own chat is the incoming one,
  or — after an api restart — any slot while this process does not know where the latest chat
  is (it would otherwise guess, and might wipe the owner's live conversation).
- The pool guard frees the warm slot before the latest chat's, whichever id holds which: the
  first comes back from disk in ~2 s, the second only by re-reading the conversation. The
  worker's guard has no store to ask, so it keeps the chat slot with the larger cache last.

The chat slots also carry **conversation files** (`llm/kv_conversation.py`, toggle
*Keep chats on disk*, default ON) — for **research-type chats only**. A slot file holds the
conversation's token ids on disk, outside Postgres, where the domain firewalls (health, finance,
location) cannot reach it, so a chat gets one only when it cannot hold firewalled or private
data:

- its persona reads no knowledge base and holds no mail tools (jerv and the other
  `reads_knowledge_base=False` agents; never the curator, never the archivist);
- its session names no domain but `general` (an unknown domain counts as firewalled) and no
  subject — and never did: a chat re-scoped away from a firewalled domain (or one with a
  subject) is recorded at the re-scope in the owner setting `llm_kv_conversation_excluded_sessions`
  and stays off disk for good, since its history can carry what the old scope let it read;
- no location, mail or records tool (`current_location`, `where_was_i`, `weather`, `gmail_*`,
  `read_labs`, … — `kv_conversation.EXCLUDED_TOOLS`) has run in ANY of its turns. The chat reads
  that off the transcript before each turn; a turn that runs one deletes the conversation's
  files at once and it is never saved again.

**The GrowBot creature's slot (10) also keeps a conversation file** (owner, 2026-11-19: "when
that slot has sat there inactive ... disk cache that KV, and just hard load it from the hard
drive next time it looks"). The creature relay forwards no tools, but **brain access**
(`api/growbot_brain.py`) lets his page look up the owner's notes in every domain and put the
hits in his prompt, where they stay in his history. Asked whether to save his conversation
"even after he has looked up your notes", the owner chose "Save it anyway" (2026-11-19): so
this is the one conversation file that may hold firewalled text (health, finance, location), on the box
disk outside Postgres, under the same toggle and budget, and deleted with the rest when the
toggle goes off. Its key is a hash of the creature's system text
(`growbot/prefix.py` `conversation_key`), so a changed persona or prompt is a different file.
The creature lane saves it itself, a little over 10 minutes after his last turn
(`ConversationSaver`; the keeper's tick saves only while it tends jerv's own local model,
which the creature's engine need not be). A turn's claim counts the whole prompt the slot
holds, read and reused (`prompt_n + cache_n`: the page streams without usage). A turn after
more than 5 quiet minutes restores it before the prefix-only restore. When the store has no
claim on slot 10 it restores only into an empty one (`only_into_empty`): after an api restart
the engine survived, a slot holding anything holds his live conversation, newer than the file
and, after a dream, possibly shorter. A slot the store knew held another persona's
conversation is saved and then taken. The lane's save holds the creature's lock, so no turn
starts between its slot read and its write, and a turn never cancels a save under way. A
restore that outlives its 60 s bound gets no prefix restore after it, which would overwrite
the conversation still arriving. A debug replay drops the claim, never saves.

**Brain/curator chats never get a conversation file.** Role prefix files hold only the system
prompt and tool schemas, no owner data, and are unaffected. Deleting a chat, or changing its
scope, deletes its files (`forget_conversation`); turning the toggle off deletes them all. None
of these can be undone by a save already under way: a forgotten conversation is marked before
its files are deleted, a clear bumps an epoch every earlier claim carries, and every save checks
both under the same lock the deletion takes — including a claim made by a turn that was still
streaming when the chat was deleted. A restore's pool cells are reserved in the pool guard's own
locked decision and held while the file streams, so no placement can count them free. One window stays open: a save interrupted after llama-server wrote the slot file but before
the store wrote its claim (the api cancelled or killed mid-save) leaves a conversation file with
no `.meta`. It can never be restored — a file without a readable claim is never trusted — and
it is the first thing the budget evicts; any forget or clear also deletes it, since a claimless
conversation file cannot say whose it is.

When another conversation, the keeper's prime or a re-warm is about to take a chat slot, the
conversation it holds is saved first — only if `/slots` still reads as that conversation's cache (between its
last prompt and prompt + answer) and the server saves exactly that many tokens. The save streams
outside the store's main lock. A conversation idle for 10 minutes is saved by the keeper's tick.
When a conversation speaks again and neither chat slot holds it, its file is restored into the
slot it was routed to (the warm one) before the request on **identity alone** — same conversation key, same base identity (launch line, persona,
tools, effort). The store compares no messages: a follow-up is built to extend the last prompt
exactly (below), but a compaction, a model change or an older turn without a record still moves
it, so llama-server compares TOKENS after the
restore and re-evaluates from the first divergence, reusing up to the nearest context checkpoint
before it — a restore is never wrong, only more or less useful. How useful is **measured**: the
first request after a restore reports `cached_tokens`, judged a hit (at least half the restored
tokens reused), partial (at least 4,096) or miss. A conversation whose restores miss three times
in a row loses its file and is not saved again until the api restarts. A request that another
interactive request superseded never claims the slot. File names are hashes, and the `.meta`
claim holds only the key's hash, the base identity, counts and the miss streak.

Both kinds share the **disk budget** (default 40 GiB, Ops → *Prompt cache disk*), which is
**per engine**: Flash-Next's files and the standard engine's are each held to it separately,
so one engine's parked prefixes never evict the other's (owner, 2026-10-05; `store.by_engine`
in the state read). Within an engine every conversation file is evicted before any role
prefix, oldest first. A Flash-Next 29k-token prefix
is ~0.55 GiB; a conversation file grows with its length from there. A **retired** model's
folder (in `RETIRED_IDS` and gone from the catalog) has every file deleted at the next prune, budget
or not: nothing can load that model, and as the standard engine's its files sat under an
allowance nothing would push past (owner, 2026-12-05: 61.6 GB read against 40). The prune also
runs when a prime finds its prefix already on disk, not only after a write, so a box that saves
nothing new still trims.

Each role prefix carries a small **`.about`** file beside it (model, role, slot, effort, tool
count, and the first 600 characters of its system prompt), written on save and backfilled the
next time an older file's prefix is primed. It is description only: nothing restores from it.
It is billed to its slot file and goes with it. The composer's Context sheet (Disk cache tab,
`GET /sessions/{id}/context`) lists every file with it and each engine's share of the budget.

One consequence worth knowing before you touch Settings: raising a hybrid's slot count to 2
strips `--spec-type`, which withholds `--slot-save-path`, which turns the disk layer off for
that model. Correct, and the screen now says so.

## A follow-up is an exact extension of the last prompt (2026-10-07)

**The rule:** on the local route, the first request of a chat's next turn must begin with
exactly the tokens of the previous turn's LAST request — same system prompt, same tools, and
every earlier message rendered identically — followed only by the previous answer and the new
turn's own messages. Anything else is a divergence, and where it falls decides the cost: a
hybrid model (Flash-Next) reuses its cache only from a context checkpoint at or before the first
differing token, and it keeps eight checkpoints per slot, all taken during the last turn's own
model calls. A divergence anywhere inside the previous turn therefore lands before every one of
them, and the engine re-reads the whole conversation.

Measured on the box: a 16-call research turn grew the chat's prompt from 47k to 113.5k tokens;
the follow-up, correctly routed to the slot holding that chat, re-processed all ~117k (five
minutes of "Reading your prompt"). The causes, every one of them now closed:

| What diverged | Where | Now |
|---|---|---|
| Earlier turns' thinking | the adapter sent `reasoning_content` and `preserve_thinking=false` only for the turn in flight, so a step rendered WITH its thinking during its turn and WITHOUT it on the next | every step this model thought replays its thinking (`types.replayed_steps`), `preserve_thinking=true` is sent explicitly |
| The turn's own blocks | the `now` block, unnamed-chat line, presence, resume / artifact / report / plan blocks, the model hint and attachment text sat before the turn's message; the next turn rebuilt history from the bare text | recorded with the turn (`wire.input`) and replayed in place, after the image anchor where there was one — except presence, the plan and the resume (below) |
| Round boundaries | rounds were regrouped by prose offset, so two rounds with no prose between them replayed as one | each round recorded (`wire.rounds`) |
| Tool-call arguments | re-serialized from the JSONB copy, whose object keys Postgres reorders | kept as the exact serialized string |
| Tool results | replayed without the model-only `[=n]` citation line, and cut at 16k characters | summary + recorded suffix, uncut |
| The previous answer | replayed as prose | replayed with its own thinking (`wire.final`), so even the generated tokens can be reused |

The record is `agent_turns.wire` (`TranscriptAccumulator.wire`, fed by the loop's `on_round`),
replayed by `agent/history_replay.build(exact=True)` — only when the turn routes to the local
provider; a cloud provider keeps the prose replay it has always had. It is kept for jerv only
(the persona whose history replays), capped in size, and read only by the replay (a plain
transcript reopen defers the column). A turn stored without a
usable record (older turns, the buffered reflexion path, a round cut mid-dispatch) replays from
its prose, and so diverges once.

**The ONE deliberate divergence is compaction — rare and deep.** When the boundary
(`agent_sessions.replay_floor_seq`) moves, the turns it passes re-render compact (stubbed
results, no thinking, bare question) and that turn's prompt re-reads from the oldest of them —
nearly the whole chat. Measured on the box (2026-10-08): a 176k-token chat moved its floor and
the next call re-read 99,160 tokens from zero, ~5½ minutes. The R1 marks (64k of replayed bulk,
compacting to 48k) left only 16k between them, so a page-heavy chat paid that every couple of
research turns. The exact path therefore measures the **whole prompt, in real tokens**, against
the turn's context window (the slot cap, `router.context_window`) at three levels
(`history_replay.compact_levels`, owner 2026-12-06): past **suggest** the Context sheet offers
*Compact now*, past **force** the next turn compacts by itself, and either trims to **keep**.
They are 60% / 80% / 50% of the window, held to 384k / 512k / 192k: a 262,144 Flash-Next chat
slot suggests at ~157k, forces at ~209.7k and keeps ~131k (one re-read per ~80k tokens of
growth instead of per ~16k); Qwen4's 1M chat slot suggests at 384k, forces at 512k and keeps
the newest 192k. Measured on the box (2026-12-06, `scripts/haystack-bench.py`): Qwen4 recalled
every needle at 64k to ~1.02M, so prefill speed sets the keep level, not recall. Prefill of
each 64k step falls with depth: ~610 tok/s from the start, ~430 by 130k, ~300 by 260k, ~245 by
320k, ~210 by 450k, ~170 by 700k, ~135 by 950k. A 256k keep re-reads in ~9-11 min, past the
local call's 600 s read timeout; 192k takes ~6-7. *Compact now* rides the owner's next message (`ChatRequest.compact`) and
trims to keep from any size above it (Jerv chats only). The PWA's meter turns amber at suggest and red at force
(`frontend/src/agent/compaction.ts` mirrors the rule; both sides pin the same values).
`scripts/haystack-bench.py` measures recall and prefill at growing sizes on the box, the
evidence for moving these levels.

*Real counts.* Each recorded turn keeps its last model call's engine-reported size
(`wire.usage`: the prompt it read and what it wrote, off the call's `usage`). The newest turn
with a count anchors the size; what came after it — later turns stored without one, results
that call never read (a turn that ended on calls), and the owner's new message — is estimated
from characters at the chat's **own** ratio: the estimated characters of that same render over
its real tokens, clamped to 2.5–4.5 (`MEASURED_CHARS_PER_TOKEN`), so a code- or JSON-heavy chat
is not undercounted. The cut converts each stubbed turn's bulk at that ratio too. A pasted
document or an image on the new message is not in the estimate; everything already in the
history is, by the count. A chat with no count yet (turns stored before it was recorded) falls
back to a fixed overhead for the system prompt, tools and the turn's own blocks
(`EXACT_OVERHEAD_TOKENS`, 48k: measured 43.6k for jerv, rounded up) plus every turn's prose,
arguments, stubs and kept bulk at 4 characters a token. Everything comes from stored rows, so
the boundary cannot drift on its own.

*Backstop.* If the newest turn ended `full` — it overflowed (`context_overflow`), or its last
prompt came within 32k tokens of the window (`FULL_HEADROOM_TOKENS`) — the next render compacts
to 50% whatever the size, and that turn replays the prose way with its results cut: replayed
whole, every follow-up would overflow and the chat could never answer.

*Small windows.* When the fixed overhead alone is past half the window (a 32k or 64k local
model), the whole-prompt rule would compact on every turn, so the exact path keeps the stepped
64k/48k bulk rule there. The cloud (prose) path keeps 64k/48k on results alone.

The newest turn with tool RESULTS, and everything after it, is never compacted — keyed on
results, so a "thanks" after a research turn (which has bulk of its own: its `now` block, its
thinking) cannot stub the research it thanks — unless keeping it would leave less than a
quarter of the loop's per-call output cap (`OUTPUT_ROOM_TOKENS`, `TURN_MAX_TOKENS // 4`) of
the window to answer in: that render is past the slot cap and would overflow the moment it
was sent. The turn whose render moved the floor sends `history_compacted` before its first
model call, and the PWA's status line reads *Compacting **a long chat**…* through that first
read instead of *Reading your prompt…*.

**Never recorded, so the replay diverges where they were (one re-read of that turn):** the
owner's presence line (location-domain data must not outlive its scope in a transcript column
outside that firewall — and a session holding `location` never gets a conversation file, so it
never reaches disk either), the approved-plan block and the unclaimed-analysis resume (standing
instructions that would otherwise keep replaying after the plan is revoked or the analysis
claimed, a copy per turn). The artifact and research-report pointer blocks are recorded.

**Still divergent, by nature:** a change of model, effort, persona, tools or scope (a different
prefix altogether); an image anchor leaving its recency window (the turn's own anchor stops
being re-inserted); media that rode a turn's final message (PDF pages, carried images — no
bytes are kept to replay them); a plan continuation turn, which runs on its own minimal prompt;
and a round the router ran without its replayed thinking because the thinking alone would have
overflowed the slot (`llm.reasoning_replay_dropped`).

**Check it without a terminal:** `GET /api/debug/llm/kv-prefix` → `turn_reuse` lists the last 40
agent-turn calls on the local engine with `input_tokens`, `cached_tokens` (llama-server's
`prompt_tokens_details.cached_tokens`, else its `timings.cache_n`) and `reprocessed`. A
follow-up's first call should re-process roughly its own new messages plus the previous answer;
a `reprocessed` near `input_tokens` is a divergence. The same two figures ride every
`llm.converse` / `llm.converse_stream` log line.

## What it is worth (measured on the box, 2026-09-18)

| | |
|---|---|
| Cold load, prompt tokens **processed** | **11** of 30,546 |
| Reuse rate on a warm prime | **1.0** |
| Restore | **94 ms** page-cache-warm, 547 ms cold off NVMe |
| Full prefill, for comparison | 118 s measured; 204 s contended; ~220 s at a 262k window |
| Slot file | ~1.1 GB plus a `.ckpt` sidecar |

The often-repeated "~60 s prefill" is the low end of that range, not its centre.

## Operating it, with no terminal

The owner's two knobs are in the PWA, Ops → Server update: **Keep chats on disk** (the
conversation cache) and **Prompt cache disk** (the budget). Both apply at once.

Everything else is the owner debug API (`runbooks/DEBUG_ACCESS.md` has the full reference):

- `GET /api/debug/llm/kv-prefix` — **the question "is it working?"**. Counters for every
  outcome since the api started, a hit/miss `summary`, per-model state (`file_present`,
  `restored_unused`, `cold_no_file`, `no_disk_layer`, `ineligible`) resolved against what is
  actually on disk, per-role rows and conversation state on Flash-Next, disk usage against the
  budget, and llama-server's own reuse ratio.
- `POST /api/debug/llm/local-models/{id}/prime` — run the real prime and time it. `reuse_rate`
  near 1.0 proves a restore landed; `elapsed_ms` alone only implies it.
- `DELETE /api/debug/llm/kv-prefix` — clear the store, or one model's files.
- `PUT /api/debug/llm/kv-prefix/budget?gb=N` — the disk allowance, 2..500 GiB, live.
- `PUT /api/debug/llm/kv-prefix/conversations?enabled=` — the conversation cache, live.
- `POST /api/debug/llm/slot-probe` — save a slot, restore it into another, compare next-token
  probabilities within a tolerance (0.01 by default — in probability, because a
  same-slot re-read already moves deep-tail logprobs by over a nat); `passed` and `sidecar`
  are Flash-Next's F4 gate. The keeper runs it after an update on its own (above); run it by
  hand when `gate_auto_probe_failed` shows up three times.

A miss writes no vitals row: most were the keeper skipping a slot in use, shown as a red
"missed" every five minutes while nothing was wrong (owner, 2026-10-08). The debug read is
where misses show.

**Read the counters before believing anything else.** This feature shipped inert twice — once
on a read-only mount, once on a flag/eligibility split — and both times the reason it survived
was that a healthy store and a dead one produced identical output: no rows at all.

## Known gaps

Carried deliberately out of the 2026-09 hardening (`../archive/PROMPT_CACHE_HARDENING_PLAN.md`
has each one's full reasoning). None is silent any more — the counters and the state read will
show you when one bites.

- **The chat template's CONTENT and the llama-server build are not in the fingerprint.** Ship
  an edited `.jinja` under an unchanged path, or repin the engine, and a stale file still
  matches. Fail-soft — a wrong restore trips the `n_restored` check and the file is deleted —
  except on the FIRST restore after a boot, which adopts whatever count comes back with no
  comparison, and that is exactly when a stale file is most likely. Neither input is reachable
  from a synchronous hash: the template lives on the gateway container, the build only over
  HTTP.
- **A per-conversation model or effort pick has no save path.** The fingerprint moves with it
  (correctly), but only the keeper and the load-time warm ever save, and both use the STORED
  effort. So a conversation pinned to a non-default effort re-prefills every turn, forever.
- **Residency evicts biggest-first**, and the interactive model is usually the biggest — so it
  is the first victim, including mid-turn when a vision tool needs room. Protecting it means
  refusing loads that fit today: a budget policy decision, not a cache fix.
- **`n_keep` is 0 and context shift is unconfigured.** Measured, not assumed. If shift ever
  engages on an overrun, nothing pins the prefix head — and the slot still reports a large
  `n_prompt_tokens` afterwards, so the restore gate would read "something prefix-sized is
  cached" and decline. Silent and self-concealing if it ever fires.
- **There is no slot pinning on the standard engine.** A second slot buys one dissimilar
  request of headroom, not immunity; see `llm/llama_swap_config.py`'s `-np` comment for what
  llama.cpp actually does. Flash-Next pins every call to its role's slot.
- **Conversation restores are unmeasured on the box** until F4's on-box sitting: whether the
  previous answer's re-render leaves a checkpoint close enough to the divergence to be worth
  the restore is a measurement, not a guarantee.

## Where the code is

| | |
|---|---|
| `llm/kv_prefix.py` | the disk store: fingerprint, save gate, restore gate, per-role slots, conversations, LRU budget |
| `llm/kv_conversation.py` | conversation file names, claims, the privacy rule, the restore decision and its judging |
| `llm/warm_keeper.py` | the keep-warm loop: prime, re-prime, the edge triggers |
| `llm/slot_probe.py` | the slot save/restore probe, the gate verdict it records, and the keeper's automatic run |
| `agent/priming.py` | the prime's (system, tools) — the same call a real turn makes |
| `agent/history_replay.py`, `agent/transcript_accumulator.py` | the exact replay of earlier turns, and the per-turn record it reads (`agent_turns.wire`) |
| `llm/llama_swap_config.py` | `--slot-save-path`, `-np`, `--cache-reuse`, `-cram` |
| `llm/router.py` | restore-before-dispatch, and the post-turn identity note |
| `api/llm_settings.py`, `api/debug.py` | the operator surface above |
