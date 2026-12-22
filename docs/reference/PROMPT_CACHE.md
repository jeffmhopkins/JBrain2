# The jerv prompt cache

> **Status:** Living · **Last verified:** 2026-12-22 — **Gufo is the only on-box engine** (`../plans/GUFO_ONLY_ENGINE_PLAN.md`): the sections on the pooled engine (slots, slot files, the restore gate, Flash-Next's and the standard engine's disk prefixes) describe retired engines whose code W2 of that plan deletes; Gufo's own caches are what serve. Prior: on Gufo the keeper reads the chats the owner replied in last again after an engine restart, while the box is idle (`warm_keeper._reread_chats`). Prior: on Gufo a RAM cache of a size the owner picks (10 GiB by default) holds a checkpoint for the chats they replied in last, and for nothing else (patch 0011's `cache_ram`), so a Stop mid-answer has a point to go back to; a stopped turn and a watched clip now replay exactly (§"A follow-up is an exact extension"). Prior: on Gufo the disk tier holds the keeper's primed prefixes only, and the owner's chats keep their sessions ahead of automated work (patch 0010's `cache_sacrificial`). Prior: each call on Gufo keeps Gufo's own cache verdict (`model_calls.cache_trace`: hit or miss, why, how far the prompt matched), read turn by turn from `GET /api/debug/llm/cache-trace`, and `GET /api/debug/llm/gufo-cache-log` parses Gufo's checkpoint log lines. Prior: on Gufo the keeper resends jerv's prime every ten idle minutes, since Gufo's own cache drops it. Prior: the Context sheet on Gufo reads Gufo's own pool and cache gauges and every stream from the model-call record, and its prefix cache measured 96.5% reuse. Prior: on Gufo a plan step in a chat with the owner's photo or clip runs inside the chat too, the pictures anchored at their turns by the same build /chat uses, so the follow-up after the plan extends the steps instead of reading them fresh. Prior: `watch_video` is primed for a model that watches a span as pictures (a Gufo model whose engine refused a clip), as its turns offer it. Prior: on Gufo a plan step runs inside its chat (the chat's own replayed prompt, its blocks after it, recorded exactly), so the owner's next message extends the steps instead of reading their work fresh: four steps on their own brief had left ~70k tokens the chat had never read, 35 s before the follow-up's first token. Prior: none of the three layers apply on the Gufo engine, which keeps its own RAM prefix cache and takes no slot pins (`../plans/GUFO_ENGINE_PLAN.md` G2). Prior: the plan block carries only the newest notes that fit its 8,000-character record cap, so a plan chat's turns are recorded (unless the task list alone is past the cap): its notes had outgrown the cap, so every answer to a question card re-read the turn that asked it. Prior: the approved-plan block is recorded with its turn and replayed in place: a long plan turn's follow-up had re-read the whole chat from zero (176k tokens) because the dropped block diverged before the slot's oldest checkpoint. Prior: the prime hides `watch_video` (`toolregistry.VIDEO_ONLY`) on a model without video, as every turn does, and a plan step offers it exactly when /chat would: since the video tools landed, every turn on Qwen4 sent one tool fewer than the primed prefix, so each new chat and each plan step re-read the whole ~50k prefix (`identity_drift`, `changed: ["tools"]`, 23 times in an evening). Prior: a picture a tool showed the model (a generated image, `check_video`'s stills, a JControl screenshot) is kept by digest and shown again on the next turn, so a follow-up extends the prompt instead of re-reading from that turn's first picture. Prior: the RPG table's GM and seat calls extend a kept chat instead of rebuilding one message, so they reuse their whole last prompt. Prior: earlier images and clips no longer age out of a time window; they stay until a context-scaled cap, cut in chunks. Prior: every chat persona's prefix is saved unless named as an exception, any prefix agent turns read cold twice is learned, primed and saved, and the disk budget defaults to 100 GiB. Prior: the Traveller rules persona's prefix, rulebook included, is primed and saved like the archivist's, so a new rules chat restores it instead of re-reading the book. Prior: an on-request tool (`jcontrol`, `jstream`) a chat reveals is appended after every other tool, so a chat that names JControl extends the warm prefix instead of re-reading all of it. Prior: the owner sets the compaction levels from the Context sheet, whose prompt fill now moves live. Prior: a picture a tool returns rides its turn only, so the next turn re-reads from its first one. Prior: compaction suggests, then forces, at per-window levels. Prior: slot claims carry ids (a worker's renewed while its call runs), a tended slot yields to its returning conversation, and the worker's guard refreshes its view before each erase (S1a review). Prior: twenty floating slots and the slot map (warm slot pool S1a) replace the role-pinned slots and the chat pair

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

**None of these layers apply on the Gufo engine** (`../plans/GUFO_ENGINE_PLAN.md` G2). Gufo hands
out its own sessions and keeps its own prefix cache, so its entry has `pins_slots=False`: no
request carries `id_slot`, the gateway refuses a slot save, restore, erase or probe on it, and
every slot-work path (the keeper's per-slot tending, the conversation files, the slot probe)
reads `local_catalog.slot_pool_of`, which is None there. What stands in is Gufo's own cache,
set up the way the owner asked on 2026-12-21 (`llm/gufo_cache.py`):

- **A RAM cache for the checkpoints of the chats the owner replied in** (Qwen4:
  `--cache-ram-bytes`; owner, 2026-12-22). A chat lives in its session between turns, and an exact
  extension continues it there. But the model is recurrent, so a session cannot step back: a Stop
  while it thinks or writes leaves the session holding a reply the next message does not carry.
  Gufo checkpoints each prompt before its reply starts and keeps that when the reply is cancelled,
  so the next message restores it and reads only what follows. The owner picks the size in Gufo's
  settings on the engine Sheet (`PUT /settings/llm/local-models/{id}/cache-ram`, and the debug
  twin): off, 5, 10 (the default) or 16 GiB, which hold a chat of about 350k, 700k or 1.15M tokens
  at the q8 K/V types and little over half that at f16 (a token's K/V row plus ~60 MB, with Gufo
  giving checkpoints ~89% of the budget: `local_catalog.checkpoint_tokens`). It is booked on top of the load, and a change reloads the
  model. A larger chat gets none past that length.
  **Who gets one:** the chat the owner replied in last, always; other chats they replied in while
  they fit beside it, latest reply first; nothing else (`gufo_cache.keeps_checkpoint`, sized by the
  router's estimate as a call starts, since a stopped call never reports its prompt). A chat that
  no longer fits stops adding checkpoints, but Gufo drops the ones already held by its own order,
  least recently used first, so among the others the reply order is best effort. Every other
  call (helpers, scheduled tasks, one-offs, primes, load warms, relays) says `cache_ram: false`, our patch
  0011, which keeps its checkpoints out of the RAM cache but leaves its live session warm. (A prime still
  stages its ~60 MB on the way to disk there; with the cache full it takes only a checkpoint that a
  newer one of the same chat covers, and otherwise skips its own.) A plan
  step or a reminder inside a chat the owner replied in counts as that chat. The replies are
  remembered in the api process, and after a restart read back from the stored runs. A chat's
  own checkpoints share their rows, and its superseded ones leave before another chat's newest.
  One that outgrows the cache keeps the deepest checkpoint it has (patch 0012), so a Stop there
  re-reads what came after it and not the whole chat.
  The GrowBot creature's conversation counts as one of these chats (owner, 2026-12-22): the read-ahead
  its page sends while someone talks to it is its reply, and `api/growbot_llm.py` sets the field itself
  (`gufo_cache.keeps_creature`), over what a relay gets. His greeting when someone taps Wake counts too (the
  page marks its streamed turns for a minute with `x-gb-woke`). His own remarks, and the one-token seal after
  every reply, never move him ahead of a chat. A replay of a logged turn and a dream the sidecar runs
  keep none. By its template's rules Gufo marks no boundary at the end of the history for the seal, so
  a read-ahead resumes from an earlier checkpoint and re-reads the newest exchanges: 150 to 2,100 tokens a
  call, 0.2 to 1.1 s, on the box (2026-12-22, was all 28,000 and 11 s).
  From 2026-12-21 to 22 the cache was off, its 16 GiB given to the pool, and every such Stop read
  the whole chat again. (Flash-Next on Gufo keeps its small fixed RAM cache and has no disk tier.)
- **A re-read after an engine restart** (owner, 2026-12-22: "keep as much as we can in the cache").
  An update, or a change of a load setting, drops every session and RAM checkpoint; the next message
  in a 535k-token chat then waited 4 min 17 s. So once jerv's prefix is primed the keeper sends the
  last request of the chats the owner replied in again for one token
  (`warm_keeper._reread_chats`, `agent/chat_reread.py`): the latest reply first, then others from the
  last three days, only those whose checkpoints fit the RAM cache together (the latest always), once
  the owner has asked the model nothing for a minute and nothing else runs there. The prompt is the
  chat's replayed history up to its last reply, because Gufo checkpoints a prompt at its end and the
  next turn goes on from there. The turn's tools and effort come from its run's `call_stamp`,
  whose `on_request` names the on-request tools it was offered. A message from the owner cancels the
  re-read at once (`gufo_cache.owner_waiting`); Gufo keeps what it had read, and the keeper takes the
  rest up when the owner is quiet again. An unload by the api (a render's) or an engine switch stops it
  too, nothing else is primed in its place, and a cut stream is not asked again, which would load the
  model back beside a render. The chat read
  first is the one Gufo would drop first if the estimate of what fits were too generous. A chat due for compaction, or last run on another model, is
  left alone. Nothing goes to disk. Not yet measured on the box.
- **A disk tier for prefixes only** (`--cache-disk`, 32 GiB, on the `gufo_cache` volume). Every
  request says `cache_persist: false` except the keeper's primes (`gufo_cache.priming()`), so only
  prefixes are written: jerv's, resent every ten minutes while Gufo is idle
  (`warm_keeper.SELF_CACHED_REPRIME_S`), and each other chat persona's once per api start, after
  ten minutes with nothing from the owner (`warm_keeper._prime_self_cached_prefixes`,
  `gufo_cache.owner_quiet_s`, `warm_keeper.self_cache_prefix_primed`). Learned prefixes don't
  apply: they come from slot claims, which Gufo never takes.
  A new chat restores its persona's prefix from disk instead of re-reading it. The relays
  (external, jcode, GrowBot) are forced off disk too (`cache_persist: false`).
- **The owner's chats keep their sessions longest.** When a request needs room Gufo reclaims idle
  sessions' state; our patch 0010 adds `cache_sacrificial`, and every call made outside the
  owner's chats, games and Coder sessions (scheduled tasks, background jobs and their
  sub-agents, the keeper's primes; `gufo_cache.sacrificial`, read from `model_calls.about`) sends
  it, so those sessions, and empty ones, are taken before any session holding a chat. A chat's
  own sub-agents keep theirs. Within each group Gufo's existing order applies (covered work and
  shallow frontiers first, then least recently used).

The api log's `warm_keeper.self_cache_refreshed` says whether each jerv resend found it cached
(`missed`). `GET
/api/debug/llm/slot-pin-leaks` counts any pinned or slot-action request that reached it
(expected zero).

**Why a Gufo turn read its prompt fresh.** Gufo reports a verdict on every response
(`usage.gufo`), which `cache_verdict.from_usage` keeps on the call's row (`cache_trace`, migration
0335): `cache_hit`, the `cache_miss_reason` (`no_checkpoint`, `no_compatible_boundary`,
`prefix_changed`, `input_changed`, `disabled`), `cache_common_prefix_tokens` (how far the prompt
agreed with something cached) and `cache_checkpoint_tokens` (the deepest boundary it could resume
from), with restore bytes and time. `GET /api/debug/llm/cache-trace` lists each conversation's
turns with them and totals fresh tokens by reason: a miss whose common prefix is most of the
prompt is an evicted checkpoint; one whose common prefix is short is a prompt that changed early,
the same `identity_drift` the pooled engine's counters name. Gufo's own log adds which tier served
each request (`event=acquire reuse=live|ram|disk|none`) and every RAM checkpoint it admitted or
dropped and why (`event=retention`); `GET /api/debug/llm/gufo-cache-log` parses the gateway's
last 100 KB of them (skipped and refused captures included); the `--log-level debug` extra arg
adds shared-prefix waits and disk-step refusals, at the cost of per-request lines that crowd the
buffer. Each verdict also says which tier served the call (`reuse`: live session, RAM
checkpoint, disk or none) and how deep each tier held the prompt (`deepest_*_tokens`).

What the Context sheet shows there comes from Gufo itself and from the box's record of its model
calls, since its `/slots` reads 0 for an idle session and names no caller: the pool's held and
idle bytes (`gufo_shared_state_charged_bytes` / `_reclaimable_bytes`; an idle session keeps its
prompt in the shared block until a request needs the room), the lifetime share of prompt tokens
its prefix cache served (`gufo_prefix_cache_hits_total` over `_queries_total`), and each stream
that ran on it in the last hour with its last prompt and cached share (`model_calls.streams`).
Measured on the box 2026-12-20: 96.5% of 34M prompt tokens came from cache, and with three
helpers settled the pool held 17.5 of 20 GB, nearly all of it idle. The SSD store's files there
are all the Pooled and Standard engines' leftovers, which no Gufo chat reads.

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

**On-request tools go last.** The warm prefix is primed with `toolregistry.ON_REQUEST`
(`jcontrol`, `jstream`) hidden, and a chat whose owner names one reveals it. `schemas_for` sorts
those after every other tool, so a reveal leaves every ordinary tool's position, and the prefix
through them, unchanged. Sorted in among the rest
(as until 2026-12-09), a revealed `jcontrol` diverged mid-list, ahead of every context checkpoint
the hybrid engine had, and each chat that asked for JControl re-read the whole prefix (about a
minute of "Reading your prompt"). The gain needs the chat to land in jerv's warm slot: a disk
restore is still keyed on the turn's exact tool set, so a JControl chat placed elsewhere (the
warm slot busy, or just after an api restart) finds no file and still reads the prefix cold.

**Every runtime-hidden tool is hidden in the prime too.** `priming.prime_inputs` hides what
`AgentLoop._hidden` hides for the model it primes: the model-gated crop tool, the on-request
tools, and `VIDEO_ONLY` (`watch_video`) unless the model sees and watches video
(`local_catalog.watches_video`: it takes a clip, or watches a span as pictures)
(`test_priming.py` checks the two agree for every catalog model). `LoopTurnExecutor` (plan
steps, scheduled tasks) sets `see_tool_videos` as /chat does. A tool hidden in one and not the
other is a divergence ~40 tokens into the tool block on every turn, which the counters show as
`identity_drift` with `changed: ["tools"]`.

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
lets it restore at once. It claims two slots the slot map can spare (free ones, else the
oldest idle conversations — never a warm prefix) and tends them until it ends. A pass is recorded exactly as
a hand-run pass is (`"auto": true` in `restore-gate.json`). A failure is NOT recorded — a
request landing in a probe slot mid-run fails it for reasons that say nothing about the build —
so the gate stays `awaiting_probe` and the keeper tries again 30 minutes later, three times per
build per api start; after that the hand-run probe decides. It also waits for the catalog's
own slot layout (an older server would wrap a slot id onto another slot), holds the run's cells
through the pool guard on both probe slots (`gate_auto_probe_no_room` when they do not fit), gives up after 7
minutes, and records nothing if the server changed under it or a hand-run verdict landed meanwhile. Hand-run and automatic probes
never overlap (a second hand-run answers 409), and every run deletes `debug-slot-probe.bin` and
its sidecar afterwards: a request that landed in a probe slot mid-run would otherwise sit on
disk outside Postgres. The counters say which:
`gate_auto_probe_passed`, `gate_auto_probe_failed`, `gate_auto_probe_error`, `gate_auto_probe_no_room` (counted only) and `gate_auto_probe_unrecorded`.
The api writes that file, so each `.kvslots/<model>` folder must be the api's: the root
model sync re-owns the folders it creates (`deploy/local-models-sync.sh` `own_kvslots`, on every
sync), because a root-owned folder made a passing probe record nothing and left the gate shut.

## On the pooled engine: one prefix per role, floating slots, conversation files (F4)

The pooled engine (Flash-Next, Qwen4) serves **twenty floating slots** over one shared KV pool
(`../plans/WARM_SLOT_POOL_PLAN.md`, S1a, 2026-12-06; before it, eleven slots each pinned to one
role). No slot belongs to a role. The api's disk store keeps a **slot map**
(`llm/slot_map.py`) saying what each slot holds, and it is the only placer: the worker asks it
over the internal network (`llm/slot_broker.py`, a bearer derived from the supervisor token)
and sends the call unpinned when the api cannot be reached. Each slot is:

- **free** — nothing anyone needs (erased, never used, a one-shot's leftovers, or — after an
  api restart — content this process knows nothing about);
- **warm** — a role's bare prefix, ready for that role's next call;
- **conversation** — one conversation key's live context (today the chat's session id), with
  its role and when it was last used.

**Placing a call** (role R, key K; `SlotMap.place`): the slot already holding K's
conversation; else an idle warm slot of R (a keyed call claims it as its conversation, and a
stable-prefix R is due a **re-warm**; a keyless call just runs there); else an idle free slot,
known-empty first and unknown content last; else the oldest idle conversation slot, whose
conversation is saved first when dirty; else every slot is busy and the call waits
(`DEFAULT_WAIT_S`, chat `INTERACTIVE_WAIT_S`), then fails transiently. Rules 2-4 skip a slot a
fresh `/slots` read (under 5 s, the guard's own) shows processing. Each placement is a claim
with its own id, and a release, renewal or erase report names it — an unknown or lapsed id is
ignored, so a late release (one from before an api restart) never ends another call's claim.
The api's own claims last until the call's `finally`; a worker's lapses
`BROKERED_CLAIM_TTL_S` (2 min) after it was placed or last renewed, and the worker's broker
renews every claim it holds each 30 s while its calls run. Rule 1 hands a returning
conversation its slot even while the keeper tends it (saving it to release or reclaim it);
the tender re-checks after each await and backs off once the slot is claimed or used again.
This is what the chat pair (2026-10-06, slots 0 and 9) did for jerv alone, now for every role
over every slot.

- **Stable-prefix roles** (`KvPool.stable`): jerv's chat, ingest, scheduled, workshop, the pet
  and GrowBot. When a conversation claims one's warm slot, the store wakes the keeper, whose
  tick restores that role's prefix file (with its sidecar) into another slot — an idle free one
  whose content is known, else the oldest idle conversation, saved first — once jerv's chat has
  been quiet 10 s (the wake comes between tool rounds, when `/slots` reads idle). A role no
  restore can serve (no file, the gate not passed) is primed by the keeper instead, after 45 s
  of quiet, never while a jerv slot is busy; the prime is pinned to the slot the store claimed
  for it, and the router drops it at dispatch if a call took the slot meanwhile. The keeper
  primes and re-warms jerv; it re-warms scheduled from jerv's own file
  (`warm_keeper.DISK_RESTORED_ROLES`: plan steps and the daily briefing send jerv's prompt
  from the worker, which runs no router restore of its own). The others get their warm slot
  from their first keyless call, which leaves its prompt there.
- **The keeper never guesses.** After an api restart every slot reads as unknown content (the
  engine may still hold a conversation from before): the keeper's re-warms and primes go only
  to a slot a `/slots` read shows empty, or one this process has since seen used. A turn the
  map places in such a slot overwrites it anyway, so the router may restore there first.
- A restore goes into the call's own slot only while it is idle and either **empty** or
  holding content the call would overwrite anyway (`SlotMap.replaceable`): free content (known
  leftovers in the background; unknown content only for the turn placed there), a
  conversation claimed over stale content and not yet used, or a warm prefix of a different
  known identity — the last two only for the router's own turn, never the keeper's tick. A
  conversation that has run is never replaced. Every restore fits the pool first — judged by
  the pool guard under its own lock, with its pending calls — so it can never push the pool
  past its cells under a busy request (a full pool fails every busy request). The guard also
  charges what a restore put in a slot that never ran a request (`/slots` reports no size for
  one) until a request uses it or the guard erases it, and tells the store when it does.
- **Freeing cells** (`kv_pool_guard`): when a projected turn would overrun the pool, idle slots
  go in the map's order (`SlotMap.eviction_order`) until the turn fits — free slots that still
  hold something, then conversations oldest-first by last use, then warm slots by role
  `eviction_rank` (jerv's last). Claimed and tended slots are never offered; busy ones never
  erased. The turn's own projection decides how much, never a role's cap. A busy slot is
  charged its occupant's cap (the largest role cap when the map does not know). The worker's
  guard gets the order and caps with each placement and asks the api for them afresh right
  before each erase, so a slot the api placed a call in meanwhile is spared; an erase takes
  only that slot out of its order, and a failed refresh keeps the last one. With no view at
  all (before its first placement) it frees the smaller cache first.
- **Idle timeout** (owner setting `llm_slot_idle_timeout_min`, default 12 hours, 6 to 24; `PUT
  /api/settings` and `PUT /api/debug/llm/kv-prefix/slot-idle-timeout`): the keeper's settled
  tick saves (when dirty) and erases every conversation slot idle longer, oldest first, through
  the guard's idle check. Warm slots never time out.
- **Scheduled turns take turns in their warm slot** (2026-12-05). Scheduled tasks as any agent,
  jerv's plan continuations and the daily briefing share the scheduled role, so a plan's first
  step usually found the previous task there. The store remembers which identity last ran in
  (or was restored into) a slot, and a turn of a DIFFERENT identity that has a saved prefix
  erases it and restores its own (`restored_over_other`, ~2 s) — the turn would have
  overwritten the slot anyway. Only the router does this, for the request about to run
  (`for_turn`); never over the same identity, never over a slot this process cannot account
  for. A turn of another identity there also retires the slot's restored-but-unused memo.
  `kv_prefix.SHARED_IDENTITY_ROLES` names the roles this applies to.
- **Another persona's new chat (the archivist, 2026-10-31).** jerv's warm prefix differs from
  the archivist's prompt at the first token, so the keeper primes each persona in
  `agent/priming.DISK_PRIMED_PERSONAS` once into a known-free slot (never a conversation's:
  with none free it waits for a later tick), saves it as a role prefix file
  (prompt and schemas only, no owner data — the same as jerv's) and frees the slot; it waits for
  ten minutes of chat quiet and jerv's warm slot, and tries each identity once per api start. A
  new archivist chat placed in jerv's warm slot then restores its own prefix there before its
  request (`restored_on_switch`, ~2 s), and jerv is re-warmed elsewhere. Personas whose system
  prompt carries per-chat text (the note persona, Minecraft_Dave) or whose tools follow the
  session's scopes (the curator) are not on the list. A persona is primed with the tools of a
  turn the owner types (`agent_for_owner_reply`), the turn a new chat opens with.
- **The Traveller rules persona (2026-12-12).** Its prompt ends with the rulebook, whole when it
  fits half the window, the same for every chat on one model, so it is on the list too: the
  keeper builds that prompt through `priming.persona_prompts` (the default agent.turn window, the
  owner's books, and the same `rpgtools.RulesPrompt` the chat turn reads, cached until the
  books' listing or the window changes). Before this each new rules chat re-read the whole book
  from cold, which on a book that fits Qwen4's window is minutes. This file holds the owner's
  rulebook text, on the box's own disk beside the conversation files. A book that can't be read
  skips the persona for that tick rather than saving the fallback line; a re-uploaded book or
  another window is a new identity and is primed again. Known gap: the superseded file stays,
  and as a role prefix it outlives every conversation file under the store's byte budget, so a
  few book versions could crowd saved chats out first; rare (a book is uploaded once), and the
  fix belongs in `_prune_to_budget`'s order. Persona primes that fail are retried up to
  `PERSONA_PRIME_TRIES` times per identity per api start, since the rulebook's long prefill is
  the likeliest to hit the call timeout once.
- **Every persona, and every prefix that keeps coming back (2026-12-12).** The rules persona was
  missed because the list was hand-kept. `DISK_PRIMED_PERSONAS` is now derived: every persona
  the owner can pick that runs in the agent loop and reads no knowledge base (today the
  archivist, the teacher, jmolt's observer and the rules persona), minus `NOT_DISK_PRIMED`,
  which names each exception with its reason (jerv: its own warm slot; the curator: tools follow
  scopes; Minecraft_Dave: per-chat prompt; jmolt: a nightly lane, never a chat). A test holds
  every owner persona to one side or the other, so a new persona is saved unless someone writes
  down why not. Past the personas the store learns: each local agent turn reports its system,
  tools, effort and how much the engine reused (`note_prefix_seen`), and a prefix of at least
  the store's 4096-token floor read from cold `REUSE_COLD_STARTS` (2) times becomes a candidate
  (`reused_prefixes`, 16 kept in memory, not-yet-ready ones dropped first). Only the roles in
  `kv_prefix.LEARNED_ROLES` (research, scheduled, browse) are learned, because a file holds the
  system prompt: the chat role's personas are the list above and a per-chat prompt is the
  conversation layer's (under `cache_allowed`), and the workshop's note conversations carry the
  owner's standing instructions, kept off disk like any knowledge-base persona's. The keeper's
  own primes are never counted, and a prime that comes in under the floor marks its prefix too
  small for the rest of the process. The keeper primes candidates after
  the personas, the same way (one a quiet tick, a free slot, once per identity), at the effort
  those turns sent, and saves them; any turn of that identity then restores the file into the
  slot it was placed in. That covers the research fan's sub-agents, the RPG table's GM and seat
  prompts, scheduled tasks and the browse agent, and whatever comes next in those roles. A
  follow-up off its own slot's cache is not cold and never counts, so one chat's own prompt is
  not saved by being talked to. A prefix sent with no effort is skipped while the agent task
  resolves one, since the prime would render a prompt those turns never sent.
- **What still is not saved (scrub, 2026-12-12).** Note conversations (workshop role, by
  choice: their prompt holds the owner's standing instructions). Calls outside the agent task: ingest
  (~400-500-token prefixes, under the floor), the pet, titles and triage (small), wiki,
  video summaries and guided intake (per-item prompts) and jcode (its own prompts). And
  conversation files only exist for the chat role: the RPG table's per-game GM and seat chats
  and the drill worlds run in the research and scheduled roles, so their saved prefix comes back
  but their history is re-read when their slot was reclaimed.
- **The RPG table keeps its chats running (2026-12-15).** Each GM and seat call used to send one
  rebuilt message (story, then sheet, then ask), so the next call's new story lines diverged where
  the old sheet began, after every checkpoint: in game 11 every referee turn reused only its
  24.7k learned prefix and every seat call only 1.5k. `RpgRunner._chat` now keeps each key's
  messages (in memory, the 48 most recent) and sends the next call as the kept chat plus one
  message with the story lines since and the current sheet, an exact extension; a retry keeps
  the nudge it was answered after. It starts over when the prompt or the tools change, when the
  story is no longer an extension (a fold, a rewind), after the GM takes its words back, when a
  turn is cut off before its save (pause, reseat, error), when
  its last message went unanswered, or past 60k characters of growth.
- **Slot count and saved files.** `-np` is in the fingerprint and the restore gate's key, so
  each change of the slot count (8 → 9 → 11 → 20) orphans every saved prefix and conversation
  file once and puts the gate back to awaiting its probe; prefixes re-save on the next prime,
  and restores resume once the keeper's automatic probe (or `POST /llm/slot-probe`) passes.
  More slots are not more speed: what a slot costs is its context checkpoints' host memory,
  booked in the residency footprint (`local_catalog`).
- Memos are per (model, slot) and drift per (model, role). A restored-but-unused slot is not
  restored again until a request uses it, the model reloads, or a pool guard erases it (the
  worker's guard reports its erases to the api's map).
- Every save deletes the old `.ckpt` sidecar first, so a sidecar after the save proves the
  running build is patched; a patch-gated role prefix is re-saved once per api start for the
  same reason, even when its file exists.
- No save leaves the models volume with less than 20 GiB free, or less than twice the file
  about to be written (`save_skipped_low_disk`); saves and prunes run one at a time.

jerv's conversation slots also carry **conversation files** (`llm/kv_conversation.py`, toggle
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

**The GrowBot creature's warm slot also keeps a conversation file** (owner, 2026-11-19: "when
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
claim on his slot it restores only into an empty one (`only_into_empty`): after an api restart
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
the store wrote its claim (the api canceled or killed mid-save) leaves a conversation file with
no `.meta`. It can never be restored — a file without a readable claim is never trusted — and
it is the first thing the budget evicts; any forget or clear also deletes it, since a claimless
conversation file cannot say whose it is.

When another conversation, the keeper's prime, a re-warm or the idle timeout is about to take
a conversation slot, the conversation it holds is saved first — only if `/slots` still reads as that conversation's cache (between its
last prompt and prompt + answer) and the server saves exactly that many tokens. The save streams
outside the store's main lock. A conversation idle for 10 minutes is saved by the keeper's tick.
When a conversation speaks again and no slot holds it, its file is restored into the slot it
was placed in (jerv's warm one, a free one, or the oldest idle conversation's) before the request on **identity alone** — same conversation key, same base identity (launch line, persona,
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

Both kinds share the **disk budget** (default 100 GiB since 2026-12-12, was 40; Ops → *Prompt cache disk*), which is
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
| The turn's own blocks | the `now` block, unnamed-chat line, presence, resume / artifact / report / plan blocks, the model hint and attachment text sat before the turn's message; the next turn rebuilt history from the bare text | recorded with the turn (`wire.input`) and replayed in place, after the image anchor where there was one — except presence and the resume (below); the plan is recorded since 2026-12-17 |
| Round boundaries | rounds were regrouped by prose offset, so two rounds with no prose between them replayed as one | each round recorded (`wire.rounds`) |
| Tool-call arguments | re-serialized from the JSONB copy, whose object keys Postgres reorders | kept as the exact serialized string |
| Tool results | replayed without the model-only `[=n]` citation line, and cut at 16k characters | summary + recorded suffix, uncut |
| The previous answer | replayed as prose | replayed with its own thinking (`wire.final`), so even the generated tokens can be reused |

The record is `agent_turns.wire` (`TranscriptAccumulator.wire`, fed by the loop's `on_round`),
replayed by `agent/history_replay.build(exact=True)` — only when the turn routes to the local
provider; a cloud provider keeps the prose replay it has always had. It is kept for jerv only
(the persona whose history replays), capped in size, and read only by the replay (a plain
transcript reopen defers the column). A turn stored without a
usable record (older turns, the buffered reflexion path) replays from its prose, and so diverges
once.

**A Stop during a tool call keeps the record (2026-12-21).** The engine already holds every call
the cut round made. The loop reports the round as its calls start (`on_calls`,
`TranscriptAccumulator.open_round`), so the record keeps all of them; the running call answers
"(interrupted)", and `wire.cut` names the calls that never started, which answer the same.
Before that, one finished result in a cut round dropped the whole turn's record. Measured on the
box: a Stop during `watch_video`, with `name_artifact` already done beside it, made the next
message re-read 539k of a 603k-token chat (5.9 min). A Stop while the model is
thinking or writing records no final round, so the next message diverges there: on Gufo it
restores the checkpoint its RAM cache took before that reply (above), and with none held it
re-reads the whole chat. Not yet measured on the box at this budget; with the old 16 GiB cache, 5
of the 7 stopped chat calls found in the log resumed within a few tokens.

**A picture a tool returned is replayed too (2026-12-15).** A tool's `ToolOutput.images` (a
generated image, `check_video`'s stills, a JControl screenshot) ride its result as one user
message after the round's `tool` messages. Until 2026-12-15 they were not recorded, so the next
turn replayed the result's text alone and its prompt diverged at that turn's FIRST such result.
Measured on the box (the Twin Pizzas chat): a 12-step video turn with 7 generated images and
4 stills ended at 107k tokens; the follow-up's prompt came out 23k shorter, diverged at the
turn's first image, found no context checkpoint that early (the slot keeps only its newest
eight) and re-read ~84k tokens from zero. Now the loop reports each result's pictures with its
round (`RoundRecord.images`), the record names them by sha256 (`wire.images`, call id →
`[{media_type, sha}]`), the api puts the bytes in the blob store as the turn is saved
(`blob_refs` lists the column), and the exact replay reads them back (`history_replay.
image_digests`, `build(images=…)`) and shows them again, byte for byte. Only on the exact path,
only to a route that can see, and only for turns at or after the replay floor: a compacted turn
replays stubs and no pictures, which is part of that one deliberate re-read. A picture that
cannot be read (a pruned blob) drops its result's whole set, so that turn diverges once as it
used to. Compaction sizes the prompt with them: each replayed picture counts as
`history_replay.PICTURE_TOKENS` (2,048) beside the turn's characters, so the measured ratio is
not skewed and a compacted turn takes its pictures off the estimate. A cloud route never
replays exactly, so its turns' pictures are neither stored nor named. **Retention:** these
bytes now outlive their turn in the blob store, like a chat attachment's; deleting the chat
deletes the record that names them, and nothing sweeps the store yet (`blob_refs` is a guard,
not a refcount). A JControl screenshot is the owner's own screen, kept on the box's disk.

**A clip a tool returned is replayed the same way (2026-12-21).** `watch_video`'s clip (or its
pictures, on an engine that takes no clip) used to be shown for its own turn only. On the box a
21k-token clip was missing from the follow-up's prompt, which re-read 518k tokens (5.6 min).
`RoundRecord.videos` and `wire.videos` (`{media_type, sha, seconds}`) now keep it, for a route
that takes video, and compaction counts each merged frame pair as one picture. A chat also
compacts when its pictures and clips, booked at the router's 4,096-token ceiling each, would be
refused as past the window. Replayed media stops at `chat_replay.MAX_REPLAYED_MEDIA_BYTES`,
under the engine's request size, and past it the oldest go in halves. These clips do not count against the turn's own
watching budget.

**The ONE deliberate divergence is compaction — rare and deep.** When the boundary
(`agent_sessions.replay_floor_seq`) moves, the turns it passes re-render compact (stubbed
results, no thinking, bare question) and that turn's prompt re-reads from the oldest of them —
nearly the whole chat. Measured on the box (2026-10-08): a 176k-token chat moved its floor and
the next call re-read 99,160 tokens from zero, ~5½ minutes. The R1 marks (64k of replayed bulk,
compacting to 48k) left only 16k between them, so a page-heavy chat paid that every couple of
research turns. The exact path therefore measures the **whole prompt, in real tokens**, against
the turn's context window (the cap of the role the turn runs as, `router.context_window`) at three levels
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

*The owner's own levels* (owner, 2026-12-09). The Context sheet's compaction card sets
**suggest** and **force** directly (settings `llm_compact_suggest_tokens` /
`llm_compact_force_tokens`, 128k..4M tokens, 0 back to the default; `CompactOverride`). Every
jerv turn and the sheet read them through `compact_levels(window, override)`: force is held under
95% of the window, a lowered force trims to at most half of itself (so a compaction always lands
well under the next one, though never under the fixed prompt overhead), and suggest
sits between keep and force. The composer meter tints at the same levels
(`compaction.ts` mirrors the clamps; it re-reads the settings each time the sheet closes). The card's fill is live: the larger of the stream's own interactive-slot
count and the engine's fill of this chat's conversation slot, the server's settled figure only
when neither has one (a first turn read 0 until it settled).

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
never reaches disk either) and the unclaimed-analysis resume (a standing instruction that would
otherwise keep replaying after the analysis is claimed). The artifact and research-report pointer
blocks are recorded, and so, since 2026-12-17, is the approved-plan block. Measured on the box
(the pig-mud video chat): a 58-step plan turn grew the chat from 69k to 175k tokens; its follow-up
dropped that turn's plan block, diverged at ~69k, found no context checkpoint that early (the
slot's newest eight all sat past ~97k) and re-read all 176k from token 0, ~5½ minutes. Each
turn now replays the plan block it was sent, and the current turn's own block (the plan's state
now, which says it is the one in force) comes after those copies; a plan back in draft sends
`PLAN_NOT_IN_FORCE_BLOCK` instead, saying the copies in earlier turns are history. Every copy rides each
later turn, so the block is held to `PLAN_RECORD_MAX_CHARS` (8,000): it carries the task list
and only the newest notes that fit (`plantools.plan_feed_text`), naming how many it left out
for `plan`'s read (the `read_plan` tool before T1). Until 2026-12-17 it sent every note and left a block over the cap unrecorded;
in the Replicant video chat the notes ran to ~14k characters, so no turn's plan was recorded
and each answer to a question card diverged at the start of the turn that asked it, re-reading
24.8k of 95k tokens from the last checkpoint before it. A block still over the cap (a task list
alone that long) is sent unrecorded. Compaction drops them with the rest of a stubbed
turn's blocks.

**Still divergent, by nature:** a change of model, effort, persona, tools or scope (a different
prefix altogether); a carried image or clip cut by its context-scaled cap (oldest first, in
chunks of a quarter of the cap, so once per chunk rather than every turn); media that rode a turn's final message (PDF pages, carried images — no
bytes are kept to replay them); a plan continuation turn on a slot-pinning engine, or in a chat
whose owner picture the replay cannot place at its turn, which runs on its own minimal prompt
(see below); and a
round the router ran without its replayed thinking because the thinking alone would have
overflowed the slot (`llm.reasoning_replay_dropped`).

**Plan steps on Gufo run inside their chat** (`agent/continuation.InChatSteps`, 2026-12-19). A step
on its own brief (the plan, the chat's recent work cut short, the seed) is a prompt the chat never
sees, so the owner's first message after a plan read every step's work for the first time:
measured on the box, four steps of a video plan left ~70k tokens that took 35 s before the reply
started, with the chat's first 112k still cached. Where the engine caches by content (a local
route that takes no slot pins), a step instead sends the chat's exact replay
(`agent/chat_replay.py`, the same build /chat uses) followed by its own blocks (the plan in force,
held to `PLAN_RECORD_MAX_CHARS` as a chat turn's is, the clock, the seed), and is recorded with
those blocks as its input; the next turn then replays it exactly. Its size becomes the chat's meter
headline. The brief stays where running inside would cost more or differ: a slot-pinning engine,
where the step would re-read the chat into the scheduled slot every step; a chat with an owner
picture the replay cannot place at its turn, which /chat shows on its own last message instead; a
chat whose last owner turn
ran on a per-chat model or effort pick (its run stamp says so); and a chat whose owner named
JStream or JControl, whose tools /chat then offers but an unattended step must never be (JStream's
confirm waits for a later turn, which a step would be). The owner's earlier pictures and clips are
anchored at their turns by the one build /chat also uses (`chat_replay.carried_media`), so a step
in a photo chat sends /chat's prompt through every picture (2026-12-20): until then a photo kept
every step on its brief, and in the toy squirrel chat one step's brief read 51k tokens cold (28 s)
and the owner's next question waited 15 s reading the last two steps' 25k.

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

The often-repeated "~60 s prefill" is the low end of that range, not its center.

## Operating it, with no terminal

The owner's two knobs are in the PWA, Ops → Server update: **Keep chats on disk** (the
conversation cache) and **Prompt cache disk** (the budget). Both apply at once, and neither
reaches Gufo.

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
