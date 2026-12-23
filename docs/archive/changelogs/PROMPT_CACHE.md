# PROMPT_CACHE — what changed when, up to 2026-12-22

> **Status:** Superseded by git history · 2026-12 — this was the running log in the header of
> `../../reference/PROMPT_CACHE.md`, moved here whole and in its order (newest first). It records
> past edits: where the two disagree, that doc is right.

**A task with tool groups switched off re-reads the tool block** (accepted; see "Every runtime-hidden tool is hidden in the prime too").

Prior: **The slot-file store is deleted** (`../../plans/GUFO_ONLY_ENGINE_PLAN.md` W2): `kv_prefix`, `kv_conversation`, `kv_pool_guard`, `slot_map`, `slot_broker`, `slot_probe` and `pin_audit` are gone with their debug routes and the owner's *Keep chats on disk* and *Prompt cache disk* settings; the intro, §"Operating it", §"Known gaps" and §"Where the code is" now describe Gufo alone, and the slot-file sections are kept as history.

Prior: **Gufo is the only on-box engine** (`../../plans/GUFO_ONLY_ENGINE_PLAN.md`): the sections on the pooled engine (slots, slot files, the restore gate, Flash-Next's and the standard engine's disk prefixes) describe retired engines whose code W2 of that plan deletes; Gufo's own caches are what serve.

Prior: on Gufo the keeper reads the chats the owner replied in last again after an engine restart, while the box is idle (`warm_keeper._reread_chats`).

Prior: on Gufo a RAM cache of a size the owner picks (10 GiB by default) holds a checkpoint for the chats they replied in last, and for nothing else (patch 0011's `cache_ram`), so a Stop mid-answer has a point to go back to; a stopped turn and a watched clip now replay exactly (§"A follow-up is an exact extension").

Prior: on Gufo the disk tier holds the keeper's primed prefixes only, and the owner's chats keep their sessions ahead of automated work (patch 0010's `cache_sacrificial`).

Prior: each call on Gufo keeps Gufo's own cache verdict (`model_calls.cache_trace`: hit or miss, why, how far the prompt matched), read turn by turn from `GET /api/debug/llm/cache-trace`, and `GET /api/debug/llm/gufo-cache-log` parses Gufo's checkpoint log lines.

Prior: on Gufo the keeper resends jerv's prime every ten idle minutes, since Gufo's own cache drops it.

Prior: the Context sheet on Gufo reads Gufo's own pool and cache gauges and every stream from the model-call record, and its prefix cache measured 96.5% reuse.

Prior: on Gufo a plan step in a chat with the owner's photo or clip runs inside the chat too, the pictures anchored at their turns by the same build /chat uses, so the follow-up after the plan extends the steps instead of reading them fresh.

Prior: `watch_video` is primed for a model that watches a span as pictures (a Gufo model whose engine refused a clip), as its turns offer it.

Prior: on Gufo a plan step runs inside its chat (the chat's own replayed prompt, its blocks after it, recorded exactly), so the owner's next message extends the steps instead of reading their work fresh: four steps on their own brief had left ~70k tokens the chat had never read, 35 s before the follow-up's first token.

Prior: none of the three layers apply on the Gufo engine, which keeps its own RAM prefix cache and takes no slot pins (`../../plans/GUFO_ENGINE_PLAN.md` G2).

Prior: the plan block carries only the newest notes that fit its 8,000-character record cap, so a plan chat's turns are recorded (unless the task list alone is past the cap): its notes had outgrown the cap, so every answer to a question card re-read the turn that asked it.

Prior: the approved-plan block is recorded with its turn and replayed in place: a long plan turn's follow-up had re-read the whole chat from zero (176k tokens) because the dropped block diverged before the slot's oldest checkpoint.

Prior: the prime hides `watch_video` (`toolregistry.VIDEO_ONLY`) on a model without video, as every turn does, and a plan step offers it exactly when /chat would: since the video tools landed, every turn on Qwen4 sent one tool fewer than the primed prefix, so each new chat and each plan step re-read the whole ~50k prefix (`identity_drift`, `changed: ["tools"]`, 23 times in an evening).

Prior: a picture a tool showed the model (a generated image, `check_video`'s stills, a JControl screenshot) is kept by digest and shown again on the next turn, so a follow-up extends the prompt instead of re-reading from that turn's first picture.

Prior: the RPG table's GM and seat calls extend a kept chat instead of rebuilding one message, so they reuse their whole last prompt.

Prior: earlier images and clips no longer age out of a time window; they stay until a context-scaled cap, cut in chunks.

Prior: every chat persona's prefix is saved unless named as an exception, any prefix agent turns read cold twice is learned, primed and saved, and the disk budget defaults to 100 GiB.

Prior: the Traveller rules persona's prefix, rulebook included, is primed and saved like the archivist's, so a new rules chat restores it instead of re-reading the book.

Prior: an on-request tool (`jcontrol`, `jstream`) a chat reveals is appended after every other tool, so a chat that names JControl extends the warm prefix instead of re-reading all of it.

Prior: the owner sets the compaction levels from the Context sheet, whose prompt fill now moves live.

Prior: a picture a tool returns rides its turn only, so the next turn re-reads from its first one.

Prior: compaction suggests, then forces, at per-window levels.

Prior: slot claims carry ids (a worker's renewed while its call runs), a tended slot yields to its returning conversation, and the worker's guard refreshes its view before each erase (S1a review).

Prior: twenty floating slots and the slot map (warm slot pool S1a) replace the role-pinned slots and the chat pair
