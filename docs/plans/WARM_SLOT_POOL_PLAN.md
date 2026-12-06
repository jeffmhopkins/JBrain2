# Warm slot pool: 20 slots, a warm prefix per role, conversations kept oldest-first

> **Status:** Scheduled · **Last verified:** 2026-12-06 · **Waves:** S1◻️ S2◻️ S3◻️

The owner asked on 2026-12-06 to stop treating the pooled engine's slots as eleven fixed
roles. In his words: increase slots to 20; "as soon as we start a conversation in one of the
dedicated slots, it pre-warms another slot with that same prefix"; keep the slots that hold
real conversations "until they either chronologically phase out, or until we start a dedicated
slot and it doesn't have enough free KV", then "force release chronologically until we have
enough". The goal he named: "have the most warm conversations take good use of the 2 million
pool". He agreed (same day) to two refinements: room is freed for the incoming turn, not a
whole role cap, and only roles with one stable prefix are pre-warmed.

This generalises the chat pair (`slot_roles.KvPool.chat_pair`, `kv_prefix.pick_chat_role`),
which already does exactly this for jerv with two slots: one holds the latest conversation,
the other the bare prefix kept warm, and they swap jobs. Here every role gets that behaviour,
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
  (`FLASH_ENGINE_QWEN4_MTP_PLAN.md` Q4) accepts fewer drafts as sequences rise. The point of
  20 slots is that more conversations stay warm, not that more run at once.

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
clears the save floor (`warm_keeper.py`, `DISK_RESTORED_ROLES`). Scheduled, research, browse,
jcode/Coder and small vary their prefix per caller, so they get no standing warm slot: their
calls start in a free or reclaimed slot and the router's per-identity restore applies.

**Freeing cells.** When a projected turn would overrun the pool (`kv_pool_guard`), idle slots
are freed in this order until the turn fits: conversation slots oldest-first by last use, then
warm slots by `eviction_rank`. Busy slots are never touched (unchanged). The turn's own
projection decides how much, never the role's cap: on Qwen4 the caps add up to several times
the pool.

**Idle timeout.** A conversation slot idle longer than the owner's timeout (default 30
minutes, set in the PWA) is saved if dirty and erased by the keeper's settled tick, beside
`save_idle_conversation`. Warm slots never time out.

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

- **S1 — backend (one PR).** `KvPool` separates slot count (20) from roles; a `SlotMap` in the
  store with the three states and the placement rule; the chat pair folded into it (jerv
  becomes the first stable-prefix role, `pick_chat_role` retired); guard eviction order
  rewritten as above; idle timeout in the keeper with a settings key and a debug-API setter;
  worker placement through the api; `-np 20`; footprint and descriptions; the Context view's
  slot rows carry state, role, key-owner and last-used. Tests replace the fixed-id ones.
- **S2 — PWA (GUI gate).** The Context sheet's Live slots tab and the LLM settings pool sheet
  for 20 floating slots, from the mock the owner picks in `../mocks/warm-slot-pool/`, plus the
  timeout control.
- **S3 — Coder sessions on their own slots.** Coder completions name their session as the
  key (`CODER_SESSIONS_PLAN.md` C2 pins them all to the jcode role and erases between
  sessions; with keys they stop evicting each other). Lands with or after C2.

## 5. On-box checks (debug API, no terminal)

After S1's update: `/slots` shows 20; the residency footprint rose by about the booked
checkpoint memory and no more; a chat's first turn lands in a warm jerv slot and a second
warm jerv slot appears within ~15 s; a second chat started meanwhile lands in that one; an
idle conversation slot is gone after the timeout; a large research turn frees the oldest
conversation slots first and leaves jerv's warm slot.
