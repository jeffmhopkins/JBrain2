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

Gufo keeps its own prompt cache, and nothing here can see whether that cache still holds jerv's
prefix, so a settled tick
sends the prime again every `SELF_CACHED_REPRIME_S` while the engine is idle. It also reads the
chats the owner replied in last again after the engine has restarted (`_reread_chats`), since that
drops every chat it held. jerv light's prefix (the watch's spoken turn, `agent.voice_turn` in the
voice role) is sent on the same cadence (`_refresh_voice`), so a talk's first answer starts warm.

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
    voice_prime_inputs,
)
from jbrain.agent.toolregistry import ToolRegistry
from jbrain.llm import cache_capture, gufo_cache, gufo_disk, local_catalog
from jbrain.llm.local_gateway import LocalGatewayClient
from jbrain.llm.router import VOICE_TURN_EFFORT, VOICE_TURN_TASK, LlmRouter
from jbrain.llm.slot_roles import VOICE_ROLE, WARM_ROLE, SlotRole
from jbrain.llm.types import LlmTool, LlmTurn, UserMessage
from jbrain.settings_store import RENDER_HOLD_NAME

log = structlog.get_logger()


# The names the owner's SSD view gives jerv's and jerv light's starting prompts; a persona's is
# its agent id.
JERV_PROMPT = "jerv"
VOICE_PROMPT = "jerv light (voice)"

# The task the prime routes as — the interactive chat turn (jerv). Priming as this exact task
# is what makes the primed prefix (model, effort, tools) match a real turn's, so the reuse lands.
AGENT_TURN_TASK = "agent.turn"

# How long the owner must have asked the model nothing before the keeper primes another persona's
# prefix to Gufo's disk: a ~minute of background prefill sharing the GPU for a chat that may
# never come. Ten idle minutes says the owner has stepped away.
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
        # The EFFORT is in here because it is in the rendered prompt. Without it, changing the
        # agent task's effort in Settings left `want == self._primed`, the keeper took its
        # settled branch forever and no prime ran under the new effort.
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
        # (served model, prefix key) of each other persona's prefix this process has primed
        # for Gufo's disk (`_prime_self_cached_prefixes`), whatever came of it: one background
        # prefill per identity per api life, never a retry loop against a prime that keeps
        # failing.
        self._persona_tried: set[tuple[str, str]] = set()
        self._persona_failures: dict[tuple[str, str], int] = {}
        # When jerv's prefix last reached an engine that keeps its own cache (monotonic).
        self._self_cached_at = float("-inf")
        # When jerv light's prefix last did (`_refresh_voice`).
        self._voice_at = float("-inf")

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
        self._voice_at = float("-inf")
        # Invalidate any prime currently in flight: it was priming a cache that no longer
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
            self._voice_at = float("-inf")
            # Gufo serves one model and every local task runs on it, so it is kept loaded
            # whatever the auto-reload switch says (owner, 2026-10-03: "defaulted to having
            # Flash loaded").
        # Pass the SERVED model: the canvas pair is model-gated, and `jerv_prime_inputs`
        # with no model hides it — so on a canvas-capable model the keeper would prime a
        # prefix WITHOUT tools a real turn sends, the reuse would miss from the tools block
        # onward, and the memo below would record that miss as success. The manual Load path
        # already passes it (api/llm_settings.gateway_load); this closes the gap.
        system, tools, hidden = await jerv_prime_inputs(self._registry, served)
        # The effort the prime's turn will carry — part of the rendered prompt, and so of the
        # prefix Gufo caches. Resolved the same way the prime's converse below resolves it; a
        # resolution hiccup degrades to None, which at worst costs one prefill.
        effort: str | None = None
        try:
            effort = await self._router.effective_reasoning_effort(AGENT_TURN_TASK)
        except Exception:  # noqa: BLE001 — identity input only, never wedge the keeper
            log.warning("warm_keeper.effort_resolve_failed", model=served, exc_info=True)
        want = (served, hidden, effort)
        if served in running and self._primed == want:
            await self._refresh_self_cached(served, system, tools)
            # The owner's own chats are read back first: the voice prefix is short, and its
            # file on Gufo's disk restores in a moment meanwhile.
            if await self._reread_chats(served):
                await self._refresh_voice(served)
                await self._prime_self_cached_prefixes(served, effort)
            return True  # already primed with the current tool set — leave any live conversation be
        # Bring the WEIGHTS up before priming, when the model is cold.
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
        # Whichever path brings it up, it comes up WITHOUT a warm system/tools: the prime below
        # is what reads them.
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
        return await self._prime_cold(served, system, tools, want)

    async def _prime_cold(
        self,
        served: str,
        system: str,
        tools: list[LlmTool],
        want: tuple[str, frozenset[str], str | None],
    ) -> bool:
        """The cold path's prime of jerv's prefix."""
        # Prime down the real turn path: resolves agent.turn's model+effort, admits through
        # residency (loading the model if needed), and prefills the exact persona+tools prefix a
        # real turn reuses. max_tokens=1 — we want the prefill in cache, not the output.
        #
        # The generation is read BEFORE the await and compared after. A cold prime takes
        # 60-200 s, and `note_prefix_lost` firing inside that window used to be erased by this
        # prime's own completion re-asserting `_primed` — leaving the model resident, cold, and
        # believed primed, which is the exact state that hook exists to prevent.
        generation = self._generation
        prime_turn = await self._prime(served, system, tools, WARM_ROLE, name=JERV_PROMPT)
        if prime_turn is None:
            return False
        if generation != self._generation:
            # The cache we primed was dropped while we were priming. Say nothing about being
            # primed, and let the next tick start over.
            log.info("warm_keeper.prime_superseded", model=served)
            return False
        self._primed = want
        self._self_cached_at = time.monotonic()
        log.info(
            "warm_keeper.primed",
            model=served,
            tool_count=len(tools),
            hidden=sorted(want[1]),
        )
        return True

    async def _held_elsewhere(self, served: str) -> bool:
        try:
            held = set(await self._hold_loader() or ())
        except Exception:  # noqa: BLE001 — a settings read hiccup must not wedge the keeper
            held = set()
        return bool(held) and (served not in held or RENDER_HOLD_NAME in held)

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
        turn = await self._prime(served, system, tools, WARM_ROLE, name=JERV_PROMPT)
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

    async def _refresh_voice(self, served: str) -> None:
        """Send jerv light's prefix as its spoken turn does (`agent.voice_turn`, the voice role,
        its own level), on the same cadence and idle rule as jerv's. A talk on the watch wants
        its first word in about two seconds, so its prefix is kept in Gufo's cache rather than
        read cold at the first tap; it is a short prompt with three tools, so a resend that
        hits costs a restore and a token. Waits for the owner to be quiet for
        `REREAD_QUIET_S`. Primed inside `gufo_cache.priming()`, so it also
        lands on Gufo's disk and survives an engine restart."""
        if time.monotonic() - self._voice_at < SELF_CACHED_REPRIME_S:
            return
        # Unlike jerv's resend, never under a turn the owner waits on: `/slots` reads idle
        # between a chat's tool rounds, and a talk on the watch keeps this prefix warm itself.
        if gufo_cache.owner_idle_s(served) < REREAD_QUIET_S or await self._engine_busy(served):
            return
        try:
            system, tools, _hidden = await voice_prime_inputs(self._registry, served)
        except Exception:  # noqa: BLE001 — never wedge the keeper over the watch's prefix
            log.warning("warm_keeper.voice_inputs_failed", model=served, exc_info=True)
            return
        self._voice_at = time.monotonic()
        turn = await self._prime(
            served,
            system,
            tools,
            VOICE_ROLE,
            VOICE_TURN_EFFORT,
            task=VOICE_TURN_TASK,
            name=VOICE_PROMPT,
        )
        if turn is None:
            # Tried again on the next tick rather than in ten minutes.
            self._voice_at = float("-inf")
            return
        log.info(
            "warm_keeper.voice_primed",
            model=served,
            input_tokens=turn.usage.input_tokens,
            cached_tokens=turn.usage.cached_tokens,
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
        """Send each chat persona's prefix once per api start, inside `gufo_cache.priming()`, so
        its checkpoint lands on Gufo's disk and a new chat of that persona restores it instead of
        re-reading it. Gufo's disk survives restarts, so after the first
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
            turn = await self._prime(served, system, tools, WARM_ROLE, override, name=label)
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

    async def _prime(
        self,
        served: str,
        system: str,
        tools: list[LlmTool],
        role: SlotRole,
        effort: str | None = None,
        *,
        task: str = AGENT_TURN_TASK,
        name: str,
    ) -> LlmTurn | None:
        """One prime turn of `task` as `role`, or None on any failure. `name` is the prompt's,
        as the owner's SSD view lists it (`llm/gufo_disk.py` reads the call's record)."""
        try:
            with (
                gufo_cache.priming(),
                model_calls.about(subject=name, purpose=gufo_disk.PRIME_PURPOSE),
            ):
                return await self._router.converse(
                    task,
                    system=system,
                    messages=[UserMessage(text="warmup")],
                    tools=tools,
                    max_tokens=1,
                    # Only a learned prefix names one: the effort its turns sent is in its
                    # prompt.
                    effort_override=effort,
                    slot_role=role,
                )
        except Exception as exc:  # noqa: BLE001 — gateway down/cold/no-room: retry, never raise
            log.info("warm_keeper.prime_failed", model=served, error=str(exc))
            return None

    async def _prefixes_to_save(
        self, served: str, effort: str | None
    ) -> AsyncIterator[tuple[str, str, list[LlmTool], str | None, str | None]]:
        """(label, system, tools, the effort it is saved under, the effort to prime it at) for
        each chat persona's prefix (`DISK_PRIMED_PERSONAS`). A persona primes at the agent task's
        own effort, as its chats do."""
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
