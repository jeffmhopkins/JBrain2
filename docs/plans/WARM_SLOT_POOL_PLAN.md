# Warm slot pool: 20 slots, a warm prefix per role, conversations kept oldest-first

> **Status:** Superseded 2026-12-22 (kept in place — still cited by `slot_roles.py` and `PROMPT_CACHE.md`) · **Superseded-by:** `GUFO_ONLY_ENGINE_PLAN.md`

The slot map, broker and pool guard this plan built were deleted with the llama.cpp engines
(`GUFO_ONLY_ENGINE_PLAN.md` W2): Gufo's sessions float and nothing places a slot. S1b and S3 are
dropped, not carried. The role caps of §1 live on in `slot_roles`.

The owner asked on 2026-12-06 to stop treating the pooled engine's slots as eleven fixed
roles. In his words: increase slots to 20; "as soon as we start a conversation in one of the
dedicated slots, it pre-warms another slot with that same prefix"; keep the slots that hold
real conversations "until they either chronologically phase out, or until we start a dedicated
slot and it doesn't have enough free KV", then "force release chronologically until we have
enough". The goal he named: "have the most warm conversations take good use of the 2 million
pool". He agreed (same day) to two refinements: room is freed for the incoming turn, not a
whole role cap, and only roles with one stable prefix are pre-warmed.

This generalizes the chat pair (`slot_roles.KvPool.chat_pair`, `kv_prefix.pick_chat_role`),
which already does exactly this for jerv with two slots: one holds the latest conversation,
the other the bare prefix kept warm, and they swap jobs. Here every role gets that behavior,
over a shared set of 20 slots.

## 1. What llama-server allows, and what it costs

- **The slot count is fixed at launch** (`-np`). Nothing adds a slot at runtime, so "spawning"
  a slot means using one of the 20 that already exist. Going from 11 to 20 is one engine
  restart, through Ops → Update. `-np` is in the F4 fingerprint (`kv_prefix._fingerprint`), so
  every saved prefix and conversation file is orphaned once and re-saves itself; the restore
  gate returns to awaiting its probe.
- **A slot reserves no KV.** The pool is one `--kv-unified` set of cells (2M on Qwen4, 512k on
  Flash-Next); a slot grows into free cells. What a slot does cost is host memory for its
  context checkpoints, lazily: 16 x 0.07 GB on Qwen4 and 8 x 0.11 GB on Flash-Next, about
  1 GB a slot. Nine more slots book about 10 GB more footprint in the residency ledger
  (`local_catalog`), which the Coder sandboxes' 16 GB budget (`CODER_SESSIONS_PLAN.md` §3)
  shares. Admission is on the device figure, which does not move.
- **More slots are not more speed.** Turns decoding together share the GPU, and speculation
  (`../archive/FLASH_ENGINE_QWEN4_MTP_PLAN.md` Q4) accepts fewer drafts as sequences rise. The point of
  20 slots is that more conversations stay warm, not that more run at once.

**On the box, 2026-12-07: 20 slots do not load on Qwen4** (superseded by the measurements below: Qwen4 serves 14). The first update to serve `-np 20`
aborted Qwen4's 2M pool at load with "pre-allocated tensor (cache_idx_k_l3) in a buffer (Vulkan0)
that cannot run the operation (SET_ROWS)", the sparse-attention indexer's Vulkan buffer limit that
a 3M pool also hits at 11 slots. So `slot_roles.POOL_SLOTS` is back to 11 and everything else in
this plan stands: the slots still float, keep warm prefixes and release oldest-first. A larger
count is to be measured on the box (a load at 12, 14, 16 through the debug console) before it is
raised; "20" below reads as "the pool's slot count".

The measuring is a debug-console call, not a release: Qwen4's `KvPool.slot_choices` (12, 14, 16,
20, 25) are served through the parallel-slots route, and its `trial_cells` add 2.5M and 3M to the
2M pool through the context-window route (never offered in the PWA's picker); null on either
reverts. The load charge books each trial slot's host checkpoints; Qwen4's per-slot recurrent
state (~0.07 GiB) stays inside its fixed runtime overhead, measured at eleven, so a 25-slot trial
is priced about 1 GiB light. A trial count only adds slots
past the eleven the router places in (`layout_matches` takes it, since no placed id can wrap), so
it answers "does it load", and a count that loads is adopted by raising `POOL_SLOTS`.

**Measured, 2026-12-07** (debug console, the Q8 engram build): 2M x 11, 2M x 14 (87 GB GTT) and
2.5M x 11 (94 GB) load; 2M x 16, 2M x 20, 3M x 11 and 3M x 20 abort with the same SET_ROWS error.
The limit is cells times slots, somewhere between 28M and 32M, so 3M with 20 is out of reach on
this driver. The owner took 2M x 14 (`slot_roles.QWEN4_POOL_SLOTS`); Flash-Next stays at 11. Qwen4's trial sizes are dropped (2.5M x 14 and 3M x 14 are past the limit), and its slot trials are 16, 20 and 25.

## 2. The model

Each of the 20 slots is in one of three states, kept by the api's `KvPrefixStore`:

| State | Holds | Released |
|---|---|---|
| **warm** | a role's bare prefix (fingerprint known), ready for a new conversation | last, in role `eviction_rank` order, only when nothing else frees enough |
| **conversation** | one conversation key's live context, with its role and last-used time | idle past the timeout, or oldest-first when the pool needs cells |
| **free** | nothing (erased, or never used since load) | — |

**Conversation key.** A call that continues something names a key: the chat session id
(today's `chat_key`), GrowBot's conversation, a scheduled task's run id, a research or
browse sub-agent's run id, a Coder session id. A call with no key (ingest, small prompts, the
pet, titles, probes) is a one-shot: it runs in its role's warm slot as today and never claims
it.

**Placing a call** (role R, key K), under the pool guard's lock:

1. A slot already holding K takes it.
2. Else a **warm** slot of R is claimed: it becomes K's conversation slot, and R is queued for
   re-warm.
3. Else a **free** slot is used cold (the router's existing `restore_if_lost` puts R's prefix
   file in first when one exists).
4. Else the **oldest idle conversation slot** is saved (if dirty, the existing conversation
   file path) and erased, and used as in 3.
5. Else every slot is busy: wait as today (`DEFAULT_WAIT_S`, chat `INTERACTIVE_WAIT_S`).

**Re-warm.** For a stable-prefix role whose warm slot was claimed, the warm keeper restores
R's prefix file (~2 s) into a free slot, or failing that the oldest idle conversation slot.
Stable-prefix roles: jerv (chat), GrowBot, workshop, ingest and the pet where their prefix
clears the save floor (`warm_keeper.py`, `DISK_RESTORED_ROLES`). Research, browse, jcode/Coder
and small vary their prefix per caller, so they get no standing warm slot: their calls start in
a free or reclaimed slot and the router's per-identity restore applies.

*As built (S1a):* **scheduled stays a stable-prefix role**, and the keeper re-warms jerv's own
file into a scheduled warm slot. Plan steps and the daily briefing send jerv's prompt from the
worker, which has no store and so runs no restore before its turns; without a standing warm
slot every plan step would re-read jerv's ~44k-token prompt. Scheduled's other identities
take turns in that slot exactly as before (`restored_over_other`). The keeper re-warms only
jerv and scheduled from disk; ingest, workshop, the pet and GrowBot get their warm slot from
their first keyless call, which leaves its prompt there. Two more as-built rules: the role
overflow (pet → small, research → workshop) is gone — a busy slot of a role is simply another
slot, and the map places the call elsewhere; and after an api restart every slot reads as
**unknown content**, which the keeper's re-warms and primes never pick or erase until a
`/slots` read shows the slot empty (a turn placed there may still overwrite it).

*As built (S1a review fixes, 2026-12-06):* every placement is a **claim with an id**; a
release, renewal or erase report names it, and an unknown or lapsed id is ignored, so a worker
release from before an api restart cannot end another call's claim. The api's own claims have
no TTL (released in a `finally`); a worker's lapse two minutes after placement unless renewed,
and the broker renews them all every 30 s while its calls run (a fixed long TTL would have to
outlast the longest generation and would hold a dead worker's slot as long). Placement skips a
slot a fresh `/slots` read shows processing. Rule 1 hands a returning conversation its slot
even while the keeper tends it; the tender (idle release, a re-warm reclaiming it) re-checks
after each await, and once more under the guard's lock right before the erase, and backs off.
The keeper's persona primes take only a known-free slot. The worker's guard keeps its view
across an erase (dropping only that slot) and fetches it afresh from the api (`POST
/internal/llm/slots/view`) before each erase, so a slot the api placed a call in meanwhile is
spared. Warm slots are never "this chat" in the Context view.

**Freeing cells.** When a projected turn would overrun the pool (`kv_pool_guard`), idle slots
are freed in this order until the turn fits: conversation slots oldest-first by last use, then
warm slots by `eviction_rank`. Busy slots are never touched (unchanged). The turn's own
projection decides how much, never the role's cap: on Qwen4 the caps add up to several times
the pool.

**Idle timeout.** A conversation slot idle longer than the owner's timeout (default 12
hours, settable from 6 to 24, owner 2026-12-06) is saved if dirty and erased by the keeper's settled tick, beside
`save_idle_conversation`. Warm slots never time out. *As built (S1a):* the setting is
`llm_slot_idle_timeout_min` (360..1440) on `GET/PUT /api/settings` and `PUT
/api/debug/llm/kv-prefix/slot-idle-timeout`; the PWA control is the Context sheet's (S2).

**Caps follow the occupant.** A slot's cap is its current role's cap, so the compaction levels
of PR 1988 (`history_replay.compact_levels`, per window) read the same window whichever slot a
chat lands in.

## 3. One slot map for two processes

The api holds the store; the worker has its own guard and no store (`worker.py`), and today's
pinning only works because both agree on a fixed role→slot table. With floating slots that
table is gone, so the api becomes the only placer: the worker asks the api for a placement
over the internal network (an internal route on `internal_api_url`, authenticated with the
supervisor token as `gateway_regen.request_regen` already is) and releases it when the call ends. If the api cannot be reached the worker
call goes unpinned (llama-server picks by prefix), the same fallback a layout mismatch uses.

## 4. Waves

- **S1a — backend: the floating pool (one PR) ✅.** `KvPool` separates slot count (20) from
  roles; `llm/slot_map.py` with the three states and placement rules 1-5, kept by the store;
  the chat pair and `interactive_alt` folded into it (`pick_chat_role` retired); guard
  eviction order from the map's `SlotView` (the worker's from the broker's last placement);
  re-warm by the keeper; idle timeout in the keeper with a settings key and a debug-API
  setter; worker placement through the api (`llm/slot_broker.py`, `POST
  /internal/llm/slots/{place,release,renew,view,erased}`, unpinned when unreachable); `-np 20`; footprint
  (8 checkpoints x 20 slots) and descriptions; the Context view's rows one per slot with
  state, owner and last-used; the settings pool sheet keeps its per-role rows (new fields
  only) for S2. Keyed placement covers jerv's chats (`chat_key`); every other caller places
  keyless.
- **S1b — backend: keys for every continuing caller.** Scheduled tasks, research and browse
  sub-agents name their run id as the conversation key, and the GrowBot relay names its
  conversation, so each keeps its own slot across rounds instead of sharing its role's warm
  slot; the worker's broker already carries the key.
- **S2 — PWA (GUI gate) ✅.** The Context sheet's Live slots tab and the LLM settings pool sheet
  for 20 floating slots, from the owner's pick, `../mocks/warm-slot-pool/c-queue.html` (the release queue), plus the
  timeout control. *As built:* the context route's pool adds `idle_timeout_s` (the store's
  live value), the server clock `now`, and each conversation slot's chat `title` (one RLS-scoped
  query for every conversation key, on each poll); a conversation slot reads `busy` while a
  call claims it or a tender works on it as well as while llama-server decodes in it, since
  the timeout never releases it then; a slot with no last use since the api started leads
  the queue (the box counts it oldest) with no clock; the control writes `llm_slot_idle_timeout_min` through `PUT
  /api/settings`. The pool sheet keeps its per-role rows, reading `n_slots`, `warm_slot` and
  `slots_held`.
- **S3 — Coder sessions on their own slots.** Coder completions name their session as the
  key (`CODER_SESSIONS_PLAN.md` C2 pins them all to the jcode role and erases between
  sessions; with keys they stop evicting each other). Lands with or after C2.

## 5. On-box checks (debug API, no terminal)

After S1's update: `/slots` shows 20; the residency footprint rose by about the booked
checkpoint memory and no more; a chat's first turn lands in a warm jerv slot and a second
warm jerv slot appears within ~15 s; a second chat started meanwhile lands in that one; an
idle conversation slot is gone after the timeout; a large research turn frees the oldest
conversation slots first and leaves jerv's warm slot.
