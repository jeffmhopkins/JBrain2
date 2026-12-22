"""WarmKeeper — keep the interactive agent's local model resident AND primed, so the first
jerv message after a restart/update is instant instead of paying a cold weight-load + a
cold persona+tools prefill (the "slow first token" on a big local model).

Nothing else brings the agent.turn model back after a boot: residency's `schedule_restore`
only undoes same-process transient displacements (its keep-hot set is empty on a fresh boot),
and an on-demand turn's load is bare — it warms the inference path but does NOT prime the
persona/tools prefix. This reconciler fills that gap. It runs on boot and on an interval, so
it self-heals after an app restart, an update (a fresh container), OR a standalone gateway
(llama-swap) restart the app's process never saw.

It primes by issuing a throwaway turn down the SAME path a real turn takes — `router.converse`
with jerv's persona + tools + the agent.turn effort — so the primed KV prefix is byte-identical
to what a real turn sends (a hand-built warm on a side path drifts and the reuse silently
misses). That call also loads the model on demand through residency, so a single prime both
resides and warms it. Two subtleties it handles:

  - **Hidden-set flips.** The primed tool set depends on the model-gated hidden set (the
    canvas pair is withheld from an unqualified model). A prime taken with one hidden set
    no longer matches a real turn once it changes — a mismatch that defeats the reuse. So
    the keeper keys its "already primed" state on (model, hidden-set) and RE-PRIMES when
    the hidden set changes.
  - **Resident ≠ primed.** If something else loaded the model cold first, "resident" doesn't
    mean the jerv prefix is in the cache. The keeper still primes a resident-but-unprimed model
    once; it no-ops only after it has primed the current (model, hidden) — so a real jerv turn's
    growing conversation KV is never clobbered by a redundant re-prime.

On a POOLED model (Flash-Next, Qwen4) the slots float (docs/plans/WARM_SLOT_POOL_PLAN.md) and
the disk store's slot map says which holds what. The keeper keeps jerv's bare prefix WARM in
some slot: its prime goes to a slot the store hands it (`KvPrefixStore.claim_for_prime`), pinned
exactly. Once a chat claims that warm slot as its conversation, the store wakes the keeper, whose
tick re-warms jerv in another slot (`KvPrefixStore.rewarm`: a free slot, else the oldest idle
conversation, saved first; the file restored there). When no restore can serve — no file for this
identity yet, or the restore gate still awaiting its probe — it primes that slot instead, but only
while no jerv slot is busy, so the background prefill never runs under the owner's turn. Each
settled tick also keeps jerv's file restored in a warm slot of the scheduled role (plan steps and
the daily briefing send jerv's prompt from the worker), saves idle conversations, and frees
conversation slots idle past the owner's timeout (`release_idle_conversations`). Restores only,
never a second prime: a ~60 s prefill right after a load competed with the owner's first turn,
which is why F3a dropped role priming.

On an engine that keeps its own prompt cache (Gufo, `pins_slots=False`) there are no slots to
tend and nothing here can see whether that cache still holds jerv's prefix, so a settled tick
sends the prime again every `SELF_CACHED_REPRIME_S` while the engine is idle. It also reads the
chats the owner replied in last again after the engine has restarted (`_reread_chats`), since that
drops every chat it held.

Best-effort throughout: a down gateway, a full box, the code-mode hold, or a failed prime is
logged and retried on the next tick, never raised into boot or a turn.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Collection

import structlog

from jbrain import model_calls
from jbrain.agent.chat_reread import ChatPrompt, ChatRereads, RecentChat
from jbrain.agent.priming import (
    DISK_PRIMED_PERSONAS,
    RUNTIME_PROMPT_PERSONAS,
    PersonaPrompt,
    jerv_prime_inputs,
    prime_inputs,
)
from jbrain.agent.toolregistry import ToolRegistry
from jbrain.llm import cache_capture, gufo_cache, local_catalog
from jbrain.llm import engine as engines
from jbrain.llm import kv_prefix as kv_prefix_mod
from jbrain.llm.kv_prefix import ChatSlotTakenError, KvPrefixStore
from jbrain.llm.local_gateway import LocalGatewayClient
from jbrain.llm.router import LlmRouter
from jbrain.llm.slot_probe import AutoGateProbe
from jbrain.llm.slot_roles import WARM_ROLE, SlotRole, exact_pin
from jbrain.llm.types import LlmTool, LlmTurn, UserMessage
from jbrain.settings_store import RENDER_HOLD_NAME

log = structlog.get_logger()


# The task the prime routes as — the interactive chat turn (jerv). Priming as this exact task
# is what makes the primed prefix (model, effort, tools) match a real turn's, so the reuse lands.
AGENT_TURN_TASK = "agent.turn"

# Pooled roles, beyond jerv's, that the keeper keeps a warm slot of with jerv's saved prefix
# restored. Only roles whose calls send jerv's prefix at the agent task's effort (so the same
# file is their own identity): scheduled tasks and plan continuations (tasks/runner.py), which run
# in the worker, where no router restore happens. Left out, as decided: ingest and the pet send
# ~400-500-token prefixes, under the store's 4096-token floor and under a second of prefill, and
# warm their slot by running; research has no stable prefix (each sub-agent's persona and the
# fan's plan differ); jcode, workshop and small prompts own or vary their prompts. Their turns
# still restore into their slot on demand if a file of their identity ever exists.
DISK_RESTORED_ROLES: tuple[SlotRole, ...] = (SlotRole.SCHEDULED,)

# How long the chat must be quiet before the keeper primes another persona's prefix into a free
# slot to save it. Far past a re-warm prime's `PRIME_QUIET_S`: that prime is what the owner's
# next chat needs, while this one is a ~minute of background prefill sharing the GPU for a chat
# that may never come. Ten idle minutes says the owner has stepped away.
PERSONA_PRIME_QUIET_S = 600.0
# A persona prime that fails is tried this many times per identity per api start.
PERSONA_PRIME_TRIES = 3
# How often jerv's prefix is sent again on an engine that keeps its own prompt cache (Gufo).
# Nothing here can see that cache, and it drops checkpoints as other chats and helpers fill it,
# so a prime sent once after a load went stale and the next new chat re-read the whole ~50k
# prompt in the foreground (owner, 2026-12-20). A resend that still hits costs a restore and a
# token; one that misses puts the prefix back while the box is idle instead of under a turn.
SELF_CACHED_REPRIME_S = 600.0
# How long the owner must have asked the model nothing before a chat of theirs is read again after
# an engine restart. Short, since it is their next message that is saved the wait, and one sent
# while it runs stops it at once (`gufo_cache.owner_waiting`).
REREAD_QUIET_S = 60.0
# A chat whose re-read fails is tried this many times per api start.
REREAD_TRIES = 3


class WarmKeeper:
    def __init__(
        self,
        *,
        gateway: LocalGatewayClient,
        registry: ToolRegistry,
        router: LlmRouter,
        hold_loader: Callable[[], Awaitable[Collection[str]]],
        auto_restore_loader: Callable[[], Awaitable[bool]] | None = None,
        kv_prefix: KvPrefixStore | None = None,
        gate_probe: AutoGateProbe | None = None,
        persona_prompt: PersonaPrompt | None = None,
        chats: ChatRereads | None = None,
        interval_ready: float = 60.0,
        interval_wait: float = 5.0,
    ):
        self._gateway = gateway
        self._registry = registry
        # The router owns routing precedence (env pin, DB override, local gate) AND residency
        # admission, so the keeper asks it which model agent.turn resolves to and primes THROUGH
        # it — a re-route moves the kept-hot model automatically and the prime path matches a turn.
        self._router = router
        self._hold_loader = hold_loader
        # The operator's "automatically reload models" switch. The keeper is the SECOND
        # auto-load path on this box — residency restore is the other — and it used to ignore
        # this setting entirely, so turning it off stopped restores while the keeper went on
        # reloading the primary model every interval_wait seconds. An operator who switches
        # auto-reload off and watches a 68 GiB model reappear within five seconds has been
        # told something untrue by the UI. It gates LOADING only: a model already resident is
        # still kept primed, because holding a warm prefix costs nothing and is not a load.
        self._auto_restore_loader = auto_restore_loader
        # The disk layer under the prime (jbrain.llm.kv_prefix): restore before priming so
        # the prime is a ~1 s cache hit instead of a ~60 s prefill, save after priming so
        # the next boot can do the same. Optional — unwired keeps the prior behavior.
        self._kv_prefix = kv_prefix
        # Runs the restore-gate probe after an update reset the gate (llm/slot_probe.py), so
        # the disk layer does not stay off until someone opens a console. None = never.
        self._gate_probe = gate_probe
        # A persona whose chat prompt carries runtime text (the Traveller rulebook) is primed
        # with that text, or its saved prefix would never match a chat. None = profile prompts.
        self._persona_prompt = persona_prompt
        # The chats to read again after an engine restart, and what is left of them: None until
        # they are loaded, and again whenever the engine is found to have lost its cache.
        self._chats = chats
        self._chats_left: list[RecentChat] | None = None
        # Kept when the cache is lost: a chat whose read takes the engine down must not be tried
        # forever.
        self._chat_failures: dict[str, int] = {}
        # The model they are read on.
        self._chats_of: str | None = None
        # When the engine last lost its cache, as far as this process saw (monotonic).
        self._cache_lost_at = float("-inf")
        # What we last successfully primed: (served_model, hidden-tool-set, reasoning effort).
        # None until primed (or after the model is found evicted). Re-prime when this no longer
        # matches the desired.
        #
        # The EFFORT is in here because it is in the rendered prompt — gpt-oss's harmony
        # template writes a literal "Reasoning: <level>" into the leading tokens — and so in
        # the store's fingerprint. Without it, changing the agent task's effort in Settings
        # left `want == self._primed`, the keeper took its settled branch forever, no prime
        # ran, no file was ever saved under the new identity, and every interactive turn
        # re-prefilled the whole prefix until a restart. The store's own comment named that
        # hazard and fixed only the fingerprint half of it.
        self._primed: tuple[str, frozenset[str], str | None] | None = None
        # Two cadences: retry EAGERLY (interval_wait) while a target is wanted but not yet primed
        # — the boot window where the gateway is still coming up, so the prime lands
        # seconds after it's reachable, not a full steady-interval later. Once primed (or
        # nothing to do), fall back to the slow steady poll (interval_ready) that only exists to
        # catch a later gateway-only restart or a hidden-set flip.
        self._interval_ready = interval_ready
        self._interval_wait = interval_wait
        # Set by `note_prefix_lost` to cut the sleep short. Without it the edge trigger was
        # only half an edge: residency reported the loss immediately and the keeper then slept
        # out the rest of its interval before acting. Its main production caller is the
        # end-of-turn restore, so it fires just after the owner finished a message — which
        # makes the next message, inside that same minute, the one that pays the prefill the
        # hook exists to prevent.
        self._wake = asyncio.Event()
        # Consecutive failed ticks, for the backoff below. A prime that fails for a persistent
        # reason used to retry at the eager 5 s cadence forever — three settings reads, a
        # /running GET, an admission that can EVICT to fit, and a log line every five seconds,
        # on a box whose owner reads those logs through a debug console.
        self._failures = 0
        # Bumped on every prime attempt. `_primed` is only written by the attempt that still
        # owns the current generation, so a `note_prefix_lost` arriving DURING a prime is no
        # longer overwritten by that prime's completion — a 60-200 s window in which the model
        # could be evicted and bare-reloaded, leaving it resident, cold, and marked primed.
        self._generation = 0
        # (served model, fingerprint) of each other persona's prefix this process has primed
        # for its disk file (`_tend_personas`), whatever came of it: one background prefill
        # per identity per api life, never a retry loop against a save that keeps failing.
        self._persona_tried: set[tuple[str, str]] = set()
        self._persona_failures: dict[tuple[str, str], int] = {}
        # When jerv's prefix last reached an engine that keeps its own cache (monotonic).
        self._self_cached_at = float("-inf")
        if kv_prefix is not None:
            # A chat claiming jerv's warm slot leaves jerv to re-warm: tick now.
            kv_prefix.add_rewarm_listener(self._on_rewarm_due)

    async def _auto_restore_allowed(self) -> bool:
        """Default OPEN when unwired (no loader) or on a settings read failure: this gate only
        suppresses a convenience reload, and a box that silently stopped keeping its model warm
        because a settings query hiccupped would be a worse failure than one extra load."""
        if self._auto_restore_loader is None:
            return True
        try:
            return await self._auto_restore_loader()
        except Exception:  # noqa: BLE001 — a settings hiccup must not wedge the keeper
            return True

    def note_prefix_lost(self, served_model: str) -> None:
        """Forget the primed memo for `served_model` — registered with the residency
        coordinator, which calls it on an eviction or a bare restore-load.

        The memo alone is not enough: it is only invalidated when a tick OBSERVES the model
        missing from the gateway, so an evict+restore that both complete between ticks leaves
        it stale and the next jerv turn pays a cold prefill in the foreground. This is the
        edge-triggered half of that invalidation."""
        if self._primed is not None and self._primed[0] == served_model:
            self._primed = None
        if self._chats_of in (None, served_model):
            self._note_chats_lost()
        # Invalidate any prime currently in flight: it was priming a slot that no longer
        # exists, and letting it record success would re-assert the memo this just cleared.
        self._generation += 1
        self._wake.set()

    def _note_chats_lost(self) -> None:
        self._chats_left = None
        self._cache_lost_at = time.monotonic()

    async def reconcile_once(self) -> bool:
        """Bring the target model to resident+primed if it isn't already. Returns True when
        SETTLED (nothing to keep warm, or resident and primed with the current tool set), False
        when a target is wanted but not yet primed (gateway down / no room / prime failed) — the
        run loop reads that as 'retry soon'."""
        served = await self._router.primary_local_served_model()
        if served is None:
            return True  # local hosting off — nothing to keep warm
        if await self._held_elsewhere(served):
            return True  # code mode or a render owns the box; never load outside its hold
        try:
            running = await self._gateway.running()
        except Exception:  # noqa: BLE001 — running() already swallows, but be defensive
            running = set()
        cold = served not in running
        if cold:
            self._primed = None  # evicted (or never loaded) → the cache no longer holds our prime
            self._note_chats_lost()
            # Auto-restore governs the standard gateway, where reloading one model can evict
            # another. Flash-Next is the only model on its engine — nothing to evict, and every
            # local task runs on it — so it is kept loaded whatever that switch says (owner,
            # 2026-10-03: "defaulted to having Flash loaded").
            sole_engine = local_catalog.engine_of(served) != engines.STANDARD
            if not sole_engine and not await self._auto_restore_allowed():
                # Off: the operator asked for nothing to be loaded behind their back. SETTLED,
                # not "retry soon" — returning False here would spin the eager 5s cadence
                # forever against a switch that is never going to flip on its own.
                return True
        # Pass the SERVED model: the canvas pair is model-gated, and `jerv_prime_inputs`
        # with no model hides it — so on a canvas-capable model the keeper would prime a
        # prefix WITHOUT tools a real turn sends, the reuse would miss from the tools block
        # onward, and the memo below would record that miss as success. The manual Load path
        # already passes it (api/llm_settings.gateway_load); this closes the gap.
        system, tools, hidden = await jerv_prime_inputs(self._registry, served)
        # The effort the prime's turn will carry — part of the rendered prompt and so part
        # of the disk cache's identity (see kv_prefix._fingerprint). Resolved the same way
        # the prime's converse below resolves it; a resolution hiccup degrades to None,
        # which at worst keys the file under the wrong effort and costs one prefill.
        effort: str | None = None
        if self._kv_prefix is not None:
            try:
                effort = await self._router.effective_reasoning_effort(AGENT_TURN_TASK)
            except Exception:  # noqa: BLE001 — identity input only, never wedge the keeper
                log.warning("warm_keeper.effort_resolve_failed", model=served, exc_info=True)
        want = (served, hidden, effort)
        if served in running and self._primed == want:
            # Primed as far as the memo knows — but the memo cannot see a slot being
            # overwritten by traffic (a single-slot configuration loses the prefix to any
            # background task). The store CAN, by reading /slots, and puts it back from
            # disk off-turn — one cheap read per tick when nothing is wrong.
            if self._kv_prefix is not None:
                await self._open_gate(served)
                if self._pooled(served):
                    if not await self._tend_warm(served, system, tools, effort):
                        return False
                    await self._tend_personas(served, effort)
                else:
                    try:
                        await self._kv_prefix.restore_if_lost(
                            served, system, tools, reasoning_effort=effort, role=WARM_ROLE
                        )
                    except Exception:  # noqa: BLE001 — the disk layer must never wedge it
                        log.warning("warm_keeper.kv_restore_failed", model=served, exc_info=True)
                if local_catalog.slot_pool_of(served) is not None:
                    await self._tend_pooled_roles(served, system, tools, effort)
            if not local_catalog.pins_slots(served):
                await self._refresh_self_cached(served, system, tools)
                if await self._reread_chats(served):
                    await self._prime_self_cached_prefixes(served, effort)
            return True  # already primed with the current tool set — leave any live conversation be
        # Bring the WEIGHTS up before priming, when the model is cold.
        #
        # There used to be a disk KV-slot restore here, ahead of the prime. It is gone: it never
        # worked on either family this box serves. On a HYBRID (the Qwen3.8 27B entries) the
        # restore path calls `prompt.clear()`, wiping the context checkpoints that are a
        # recurrent model's only prefix-reuse mechanism, so it was inert by construction. On
        # gpt-oss it restored 400s and 2 KB files of whatever background traffic held the single
        # slot. Residency plus this prime are what actually keep the first message fast, and
        # they do it without a ~2 GB file per model on a volume only the deploy could prune.
        #
        # Admission FIRST, through the same coordinator a routed completion goes through — and
        # in the wired configuration that is already the load: `ensure_room` takes the slow path
        # for a non-resident target and calls `gateway.load` itself. So we re-read residency
        # afterwards and only load explicitly if the model is still cold (no coordinator wired).
        #
        # Loading unconditionally here was a DOUBLE load. The second one re-runs
        # `refuse_if_no_device_room` against a post-load sample — the model's own footprint is
        # already subtracted from free GTT — so it demands roughly twice the footprint plus the
        # headroom floor and raises on a box that is perfectly healthy. That lands a spurious
        # "refusing to load rather than risk freezing the host" in the exact log an operator
        # reads while investigating hard-locks, and in the narrow case where the pre-flight
        # passes and the watchdog then trips, its abort UNLOADS the model we just loaded.
        #
        # Whichever path brings it up, it comes up WITHOUT a warm system/tools, so no persona
        # prefill happens here — that is the point, since prefilling would spend the cost the
        # restore exists to avoid.
        #
        # Best-effort: on failure fall through to the prime, which is exactly the old behavior.
        if cold:
            try:
                # Load what residency ADMITTED: an engine switch between the two reads remaps it.
                admitted = await self._router.admit_local_load(served) or served
                if admitted not in await self._gateway.running():
                    await self._gateway.load(admitted)
            except Exception as exc:  # noqa: BLE001 — no room / gateway down: the prime retries
                log.info("warm_keeper.preload_failed", model=served, error=str(exc))
        # The disk layer's moment: with the weights up but the prefix cold, a valid saved
        # slot turns the prime below into a ~1 s cache hit. Best-effort — a miss just
        # means the prime pays the prefill, which is exactly the old behavior. (This is
        # v2 of a removed idea; the module docstring of `kv_prefix` carries the post-mortem
        # of v1 and the verification rules that answer it.)
        # On a pool the prime goes to a slot the store hands over — jerv's own warm slot when
        # it has one, else a free one or the oldest idle conversation — pinned there exactly.
        role = WARM_ROLE
        slot: int | None = None
        store = self._kv_prefix
        if store is not None and self._pooled(served):
            slot = await store.claim_for_prime(served, role, reuse_warm=True)
            if slot is None:
                return False  # every slot busy: the next tick tries again
        try:
            return await self._prime_and_save(served, system, tools, effort, want, role, slot)
        finally:
            if store is not None and slot is not None:
                store.release_prime(served, slot)

    async def _prime_and_save(
        self,
        served: str,
        system: str,
        tools: list[LlmTool],
        effort: str | None,
        want: tuple[str, frozenset[str], str | None],
        role: SlotRole,
        slot: int | None,
    ) -> bool:
        """The cold path's restore, prime and save into `slot` (None off a pool)."""
        if self._kv_prefix is not None:
            # On a pool the restore is a background one: it never waits on a busy slot.
            try:
                await self._kv_prefix.restore_if_lost(
                    served,
                    system,
                    tools,
                    reasoning_effort=effort,
                    role=role,
                    slot=slot,
                    background=slot is not None,
                )
            except Exception:  # noqa: BLE001 — the disk layer must never wedge the keeper
                log.warning("warm_keeper.kv_restore_failed", model=served, exc_info=True)
        # Prime down the real turn path: resolves agent.turn's model+effort, admits through
        # residency (loading the model if needed), and prefills the exact persona+tools prefix a
        # real turn reuses. max_tokens=1 — we want the prefill in cache, not the output.
        #
        # The generation is read BEFORE the await and compared after. A cold prime takes
        # 60-200 s, and `note_prefix_lost` firing inside that window used to be erased by this
        # prime's own completion re-asserting `_primed` — leaving the model resident, cold, and
        # believed primed, which is the exact state that hook exists to prevent.
        generation = self._generation
        # On a pooled model the prime is pinned to the claimed slot. No other role is primed —
        # their stable prefixes are a few hundred tokens, or a long prefill nobody is waiting
        # on that would compete with the owner's first turn after boot.
        try:
            prime_turn = await self._prime(served, system, tools, role, slot)
        except ChatSlotTakenError:
            return False  # a call took the slot: the next tick picks a target again
        if prime_turn is None:
            return False
        if generation != self._generation:
            # The slot we primed was dropped while we were priming. Say nothing about being
            # primed, and let the next tick start over — the save below is skipped too,
            # because the token count it would key on describes a slot that is gone.
            log.info("warm_keeper.prime_superseded", model=served)
            return False
        self._primed = want
        self._self_cached_at = time.monotonic()
        # Persist what was just primed, in the same breath — the only moment the slot
        # provably holds exactly this prefix, identified by the prime's own token count.
        if self._kv_prefix is not None:
            try:
                await self._kv_prefix.save_after_prime(
                    served,
                    system,
                    tools,
                    prime_turn.usage.input_tokens,
                    reasoning_effort=effort,
                    role=role,
                    slot=slot,
                )
            except Exception:  # noqa: BLE001 — a failed save costs a future restore, nothing now
                log.warning("warm_keeper.kv_save_failed", model=served, exc_info=True)
        log.info(
            "warm_keeper.primed",
            model=served,
            tool_count=len(tools),
            hidden=sorted(want[1]),
            slot=slot,
        )
        return True

    async def _held_elsewhere(self, served: str) -> bool:
        try:
            held = set(await self._hold_loader() or ())
        except Exception:  # noqa: BLE001 — a settings read hiccup must not wedge the keeper
            held = set()
        return bool(held) and (served not in held or RENDER_HOLD_NAME in held)

    async def _open_gate(self, served: str) -> None:
        """Run the restore-gate probe when an update has left it awaiting one — before the
        pooled tending below, so a pass lets this same tick restore."""
        if self._gate_probe is None:
            return
        try:
            verdict = await self._gate_probe.maybe_run(served)
        except Exception:  # noqa: BLE001 — the disk layer must never wedge the keeper
            log.warning("warm_keeper.gate_probe_failed", model=served, exc_info=True)
            return
        if verdict is not None:
            log.info("warm_keeper.gate_probe", model=served, verdict=verdict)

    async def _refresh_self_cached(self, served: str, system: str, tools: list[LlmTool]) -> None:
        """Send jerv's prefix again on an engine that keeps its own prompt cache, at most every
        `SELF_CACHED_REPRIME_S` and only while `/slots` shows no request running there. A turn
        between tool rounds reads idle too, and Gufo gives no quiet clock to wait on; that costs
        little, because a live chat keeps the shared prefix fresh, so the resend is a hit."""
        if time.monotonic() - self._self_cached_at < SELF_CACHED_REPRIME_S:
            return
        if await self._engine_busy(served):
            return
        self._self_cached_at = time.monotonic()
        turn = await self._prime(served, system, tools, WARM_ROLE, None)
        if turn is None:
            return
        usage = turn.usage
        log.info(
            "warm_keeper.self_cache_refreshed",
            model=served,
            input_tokens=usage.input_tokens,
            cached_tokens=usage.cached_tokens,
            # A miss is the cache having dropped jerv's prefix: this resend just put it back.
            missed=usage.cached_tokens < usage.input_tokens // 2,
        )

    async def _reread_chats(self, served: str) -> bool:
        """Read the chats the owner replied in last again after the engine lost them, the latest
        reply first and only those whose checkpoint fits, once the owner is quiet and the engine
        idle. A chat the owner has replied in since was read by its own turn. False when it stopped
        with chats left, because the owner or a render wants the box, or a read failed and is
        to be tried again: nothing else may be sent then."""
        if self._chats is None:
            return True
        try:
            if self._chats_left is None:
                recent = await self._chats.recent()
                gufo_cache.remember_chats([(chat.id, chat.tokens) for chat in recent])
                self._chats_left = recent
                self._chats_of = served
        except Exception:  # noqa: BLE001 — a chat then waits on its own next turn, as before
            log.warning("warm_keeper.chats_unread", model=served, exc_info=True)
            return True
        while left := self._chats_left:
            chat = left[0]
            if (
                gufo_cache.replied_since(chat.id, self._cache_lost_at)
                or self._chat_failures.get(chat.id, 0) >= REREAD_TRIES
                or not gufo_cache.chat_fits(chat.id, served)
            ):
                left.pop(0)
                continue
            if gufo_cache.owner_idle_s(served) < REREAD_QUIET_S or await self._engine_busy(served):
                return False
            try:
                prompt = await self._chats.prompt(chat.id, served)
            except Exception:  # noqa: BLE001 — one unreadable chat must not stop the others
                log.warning("warm_keeper.chat_unbuilt", chat=chat.id, exc_info=True)
                prompt = None
            if prompt is None:
                log.info("warm_keeper.chat_reread_skipped", model=served, chat=chat.id)
                left.pop(0)
                continue
            # Both can have changed over the reads before this chat and the build of its prompt.
            if await self._held_elsewhere(served) or await self._engine_busy(served):
                return False
            # Last, with nothing awaited between it and the send: once that has begun, a message
            # from the owner stops it.
            if gufo_cache.owner_idle_s(served) < REREAD_QUIET_S:
                return False
            if not await self._reread(served, chat, prompt):
                return False
            # A loss reported meanwhile started a new list.
            if self._chats_left is left:
                left.pop(0)
        return True

    async def _reread(self, served: str, chat: RecentChat, prompt: ChatPrompt) -> bool:
        """Send one chat's last request again for a single token. False when it was stopped for
        the owner, or failed and is to be tried again."""
        with (
            gufo_cache.rereading(),
            model_calls.about(
                activity=model_calls.CHAT,
                kind="Chat",
                subject=chat.title,
                ref=f"chat:{chat.id}",
                purpose="Reading this chat again after a restart, so your next message is quick",
            ),
        ):
            # The task copies the scope at creation.
            task = asyncio.create_task(
                self._router.converse(
                    AGENT_TURN_TASK,
                    system=prompt.system,
                    messages=prompt.messages,
                    tools=prompt.tools,
                    max_tokens=1,
                    effort_override=prompt.effort,
                    slot_role=SlotRole.INTERACTIVE,
                )
            )
        gufo_cache.reread_running(task)
        try:
            # Not awaited itself: its cancellation, the owner's doing, must not end the keeper.
            await asyncio.wait({task})
        finally:
            gufo_cache.reread_running(None)
            if not task.done():
                task.cancel()
        if task.cancelled():
            log.info("warm_keeper.chat_reread_yielded", model=served, chat=chat.id)
            return False
        error = task.exception()
        if error is not None:
            tries = self._chat_failures.get(chat.id, 0) + 1
            self._chat_failures[chat.id] = tries
            log.info("warm_keeper.chat_reread_failed", model=served, chat=chat.id, error=str(error))
            return tries >= REREAD_TRIES
        usage = task.result().usage
        log.info(
            "warm_keeper.chat_reread",
            model=served,
            chat=chat.id,
            input_tokens=usage.input_tokens,
            cached_tokens=usage.cached_tokens,
        )
        return True

    async def _prime_self_cached_prefixes(self, served: str, effort: str | None) -> None:
        """On an engine with its own disk tier (Gufo), send each prefix the pooled engine would
        save as a file once per api start, inside `gufo_cache.priming()`, so its checkpoint
        lands on Gufo's disk and a new chat of that persona restores it instead of re-reading
        it. On Gufo that is every chat persona: learned prefixes come from slot claims, which a
        self-caching engine never makes. Gufo's disk survives restarts, so after the first
        start each send is a restore. At most one per tick, once the owner has asked the model
        nothing for `PERSONA_PRIME_QUIET_S` (a chat's tool rounds leave `/slots` idle between
        them) and no request runs; a failed prime is retried `PERSONA_PRIME_TRIES` times."""
        entry = local_catalog.get_by_served(served)
        if entry is None or entry.cache_disk_gb <= 0:
            return  # no disk tier: a prime would only hold an idle session
        async for label, system, tools, want_effort, override in self._prefixes_to_save(
            served, effort
        ):
            key = (served, cache_capture.prefix_key(served, system, tools, None, want_effort))
            if key in self._persona_tried:
                continue
            if (
                await self._held_elsewhere(served)
                or await self._engine_busy(served)
                or gufo_cache.owner_idle_s(served) < PERSONA_PRIME_QUIET_S
            ):
                return
            turn = await self._prime(served, system, tools, WARM_ROLE, None, override)
            if turn is None:
                self._persona_failures[key] = self._persona_failures.get(key, 0) + 1
                if self._persona_failures[key] < PERSONA_PRIME_TRIES:
                    return
            self._persona_tried.add(key)
            log.info(
                "warm_keeper.self_cache_prefix_primed",
                model=served,
                agent=label,
                input_tokens=turn.usage.input_tokens if turn else None,
                cached_tokens=turn.usage.cached_tokens if turn else None,
            )
            return

    async def _engine_busy(self, served: str) -> bool:
        """Whether any request is running on `served`, or `/slots` cannot say."""
        try:
            slots = await self._gateway.slots(served)
        except Exception:  # noqa: BLE001 — unreadable reads as busy: no blind prefill
            return True
        return any(isinstance(s, dict) and s.get("is_processing") for s in slots)

    def _pooled(self, served: str) -> bool:
        return self._kv_prefix is not None and local_catalog.slot_pool_of(served) is not None

    def _on_rewarm_due(self, _served: str) -> None:
        """A chat claimed jerv's warm slot: tick now (nothing is due yet — the chat is
        mid-turn) and again once each quiet window can have passed, so jerv is re-warmed, or
        primed, soon after the owner stops rather than a whole interval later."""
        self._wake.set()
        with contextlib.suppress(RuntimeError):  # no running loop: the steady tick covers it
            loop = asyncio.get_running_loop()
            for quiet in (kv_prefix_mod.REWARM_QUIET_S, kv_prefix_mod.PRIME_QUIET_S):
                loop.call_later(quiet + 1.0, self._wake.set)

    async def _prime(
        self,
        served: str,
        system: str,
        tools: list[LlmTool],
        role: SlotRole,
        slot: int | None,
        effort: str | None = None,
    ) -> LlmTurn | None:
        """One prime turn as `role` — into exactly `slot` on a pool, which the caller claimed
        (`claim_for_prime`); the router refuses to send it if a call took the slot meanwhile or
        jerv's chat stopped being quiet (`ChatSlotTakenError`, re-raised). None on any other
        failure."""
        try:
            with gufo_cache.priming():
                return await self._router.converse(
                    AGENT_TURN_TASK,
                    system=system,
                    messages=[UserMessage(text="warmup")],
                    tools=tools,
                    max_tokens=1,
                    # Only a learned prefix names one: the effort its turns sent is in its
                    # prompt.
                    effort_override=effort,
                    **exact_pin(role, slot),
                )
        except ChatSlotTakenError:
            log.info("warm_keeper.prime_skipped_slot_taken", model=served, slot=slot)
            raise
        except Exception as exc:  # noqa: BLE001 — gateway down/cold/no-room: retry, never raise
            log.info("warm_keeper.prime_failed", model=served, slot=slot, error=str(exc))
            return None

    async def _tend_warm(
        self, served: str, system: str, tools: list[LlmTool], effort: str | None
    ) -> bool:
        """Keep jerv's prefix warm in some slot: re-warm it from disk when a chat claimed the
        warm slot, and prime a slot when no restore can serve. False when such a prime failed
        (the tick retries soon). The owner's turn comes first: a prime waits until the chat
        has been quiet `PRIME_QUIET_S` and no jerv slot is processing — a turn between tool
        rounds reads idle on `/slots`, which is why the quiet clock, not `/slots`, is the gate
        — and the router checks again right before sending it."""
        store = self._kv_prefix
        if store is None:
            return True
        try:
            unservable = await store.rewarm(
                served, WARM_ROLE, system, tools, reasoning_effort=effort
            )
        except Exception:  # noqa: BLE001 — the disk layer must never wedge the keeper
            log.warning("warm_keeper.kv_rewarm_failed", model=served, exc_info=True)
            return True
        if not unservable:
            return True
        if store.chat_quiet_s(served) < kv_prefix_mod.PRIME_QUIET_S:
            return True
        if await self._chat_busy(served):
            return True
        slot = await store.claim_for_prime(served, WARM_ROLE)
        if slot is None:
            return True
        generation = self._generation
        try:
            turn = await self._prime(served, system, tools, WARM_ROLE, slot)
            if turn is None:
                return False
            if generation != self._generation:
                return False
            try:
                await store.save_after_prime(
                    served,
                    system,
                    tools,
                    turn.usage.input_tokens,
                    reasoning_effort=effort,
                    role=WARM_ROLE,
                    slot=slot,
                )
            except Exception:  # noqa: BLE001 — a failed save costs a future restore, nothing now
                log.warning("warm_keeper.kv_save_failed", model=served, exc_info=True)
            log.info("warm_keeper.warm_primed", model=served, slot=slot)
            return True
        except ChatSlotTakenError:
            return True  # a call got there first; the next quiet tick tries again
        finally:
            store.release_prime(served, slot)

    async def _tend_personas(self, served: str, effort: str | None) -> None:
        """Prime one prefix that has no file yet into a free slot and save it, then hand the
        slot back, so the next turn that sends it restores it instead of re-reading it: first
        the chat personas (`DISK_PRIMED_PERSONAS`), whose new chats would otherwise re-read
        persona and tools (~a minute for the archivist's), then any prefix agent turns keep
        reading from cold (`KvPrefixStore.reused_prefixes`: research sub-agents, the RPG table,
        scheduled tasks, whatever comes next). Only once jerv is warm, the chat quiet
        `PERSONA_PRIME_QUIET_S` and no jerv slot busy. At most one per tick, once per identity
        (a failed prime up to `PERSONA_PRIME_TRIES` times)."""
        store = self._kv_prefix
        if store is None or store.warm_slot(served, WARM_ROLE) is None:
            return
        if store.chat_quiet_s(served) < PERSONA_PRIME_QUIET_S:
            return
        async for label, system, tools, want_effort, override in self._prefixes_to_save(
            served, effort
        ):
            try:
                fingerprint = store.identity_of(served, system, tools, want_effort)
                if fingerprint is None:
                    continue
                if (served, fingerprint) in self._persona_tried:
                    # Relearned after its one try (a failed save, a pruned file): dropped, or
                    # a full set of tried ones would evict every new candidate on arrival.
                    store.forget_prefix(served, fingerprint)
                    continue
                if await store.has_prefix_file(served, system, tools, want_effort):
                    self._persona_tried.add((served, fingerprint))
                    store.forget_prefix(served, fingerprint)
                    continue
            except Exception:  # noqa: BLE001 — the disk layer must never wedge the keeper
                log.warning("warm_keeper.persona_inputs_failed", model=served, agent=label)
                continue
            if await self._chat_busy(served):
                return
            # A known-free slot only: this prime is a convenience for a later turn and must
            # never cost a conversation its slot. None free: the next tick tries again.
            slot = await store.claim_for_prime(served, WARM_ROLE, free_only=True)
            if slot is None:
                return
            generation = self._generation
            try:
                turn = await self._prime(served, system, tools, WARM_ROLE, slot, override)
            except ChatSlotTakenError:
                return  # a call got there first; the next quiet tick tries again
            finally:
                store.release_prime(served, slot)
            # A failed prime is tried again on a later tick, a few times: the rulebook's is a
            # long prefill, likelier than most to hit the call timeout once.
            key = (served, fingerprint)
            if turn is None:
                self._persona_failures[key] = self._persona_failures.get(key, 0) + 1
                if self._persona_failures[key] < PERSONA_PRIME_TRIES:
                    return
            self._persona_tried.add(key)
            small = turn is not None and turn.usage.input_tokens < kv_prefix_mod.MIN_PREFIX_TOKENS
            store.forget_prefix(served, fingerprint, too_small=small)
            if turn is not None and generation == self._generation:
                try:
                    # Not jerv's warm slot: the slot goes back to free once saved.
                    await store.save_after_prime(
                        served,
                        system,
                        tools,
                        turn.usage.input_tokens,
                        reasoning_effort=want_effort,
                        role=WARM_ROLE,
                        slot=slot,
                        warm=False,
                    )
                except Exception:  # noqa: BLE001 — a failed save costs a future restore
                    log.warning("warm_keeper.kv_save_failed", model=served, agent=label)
                log.info("warm_keeper.persona_primed", model=served, agent=label, slot=slot)
            return

    async def _prefixes_to_save(
        self, served: str, effort: str | None
    ) -> AsyncIterator[tuple[str, str, list[LlmTool], str | None, str | None]]:
        """(label, system, tools, the effort it is saved under, the effort to prime it at) for
        each prefix `_tend_personas` may save, personas first. A persona primes at the agent
        task's own effort, as its chats do. A learned prefix is primed at the effort its turns
        sent; one sent with none is skipped while the agent task resolves an effort, since the
        prime would render a prompt its turns never send."""
        for agent in DISK_PRIMED_PERSONAS:
            if self._persona_prompt is None and agent in RUNTIME_PROMPT_PERSONAS:
                continue
            try:
                system, tools, _hidden = await prime_inputs(self._registry, served, agent)
                if self._persona_prompt is not None:
                    built = await self._persona_prompt(agent, system)
                    if built is None:
                        continue
                    system = built
            except Exception:  # noqa: BLE001 — the disk layer must never wedge the keeper
                log.warning("warm_keeper.persona_inputs_failed", model=served, agent=agent)
                continue
            yield agent, system, tools, effort, None
        store = self._kv_prefix
        if store is None:
            return
        for found in store.reused_prefixes(served):
            if found.reasoning_effort is None and effort is not None:
                continue
            label = f"reused:{found.role}:{found.fingerprint[:12]}"
            tools = list(found.tools)
            yield label, found.system, tools, found.reasoning_effort, found.reasoning_effort

    async def _chat_busy(self, served: str) -> bool:
        """Whether a slot holding jerv's chat is processing or claimed — or `/slots` cannot
        say."""
        store = self._kv_prefix
        if store is None or local_catalog.slot_pool_of(served) is None:
            return False
        if store.chat_quiet_s(served) == 0.0:
            return True
        wanted = set(store.slots_of(served, WARM_ROLE))
        if not wanted:
            return False
        try:
            slots = await self._gateway.slots(served)
        except Exception:  # noqa: BLE001 — unreadable reads as busy: no blind prefill
            return True
        return any(
            isinstance(s, dict) and s.get("id") in wanted and s.get("is_processing") for s in slots
        )

    async def _tend_pooled_roles(
        self, served: str, system: str, tools: list[LlmTool], effort: str | None
    ) -> None:
        """The settled tick's pooled work: jerv's file restored into a warm slot of each
        `DISK_RESTORED_ROLES` role that has none, an idle conversation to disk, and every
        conversation slot idle past the owner's timeout freed. Every step is the store's own
        guarded best effort."""
        store = self._kv_prefix
        if store is None:
            return
        for role in DISK_RESTORED_ROLES:
            try:
                await store.rewarm(
                    served, role, system, tools, reasoning_effort=effort, quiet=False
                )
            except Exception:  # noqa: BLE001 — the disk layer must never wedge the keeper
                log.warning("warm_keeper.kv_role_restore_failed", model=served, role=role)
        try:
            await store.save_idle_conversation(served)
        except Exception:  # noqa: BLE001
            log.warning("warm_keeper.kv_conversation_save_failed", model=served, exc_info=True)
        try:
            await store.release_idle_conversations(served)
        except Exception:  # noqa: BLE001
            log.warning("warm_keeper.kv_idle_release_failed", model=served, exc_info=True)

    def _retry_delay(self) -> float:
        """The eager interval, doubled per consecutive failure, capped at the steady one.

        A prime that fails for a PERSISTENT reason — a gateway that will not come up, a model
        that cannot fit — used to retry at the eager cadence forever: ~17k log lines a day, and
        each attempt runs an admission that can EVICT to fit, so the keeper and the worker
        could trade the same 68 GB model back and forth every five seconds. Backoff makes a
        transient failure cost nothing extra and a permanent one cost almost nothing at all."""
        delay = self._interval_wait * (2 ** min(self._failures, 8))
        return min(delay, self._interval_ready)

    async def run(self) -> None:
        """The reconcile loop: settle, then sleep — short while still trying to reach a wanted
        model (boot / gateway restart / hidden-set flip), long once primed, and backing off
        while it keeps failing. A dropped prefix cuts the sleep short. Runs until canceled."""
        while True:
            settled = True
            try:
                settled = await self.reconcile_once()
            except Exception:  # noqa: BLE001 — one bad tick must never kill the keeper
                log.warning("warm_keeper.tick_failed", exc_info=True)
                settled = False
            self._failures = 0 if settled else self._failures + 1
            delay = self._interval_ready if settled else self._retry_delay()
            # Wait for the delay OR for a reported loss, whichever comes first. The hook's
            # main caller is the end-of-turn restore, so it fires just after the owner sends a
            # message — and sleeping out the rest of the interval is what made their NEXT
            # message pay the prefill the hook was added to prevent.
            self._wake.clear()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=delay)
